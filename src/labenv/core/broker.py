"""High-level Env Broker facade unifying Registry, uv Engine, Resolver, Locks, and Runner."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from labenv.core.config import Settings
from labenv.core.errors import (
    AppNotFoundError,
    ConsentRequiredError,
    ResourceBusyError,
    ValidationError,
)
from labenv.core.locks import ActiveProcessTracker, ResourceLockManager
from labenv.core.manifest import discover_extension, discover_target
from labenv.core.models import (
    AppRecord,
    ClaimSource,
    CwdPolicy,
    DependencyPlan,
    EnvRecord,
    ExtensionRecord,
    RunResult,
)
from labenv.core.paths import (
    DataPaths,
    assert_isolated_from_self_runtime,
    canonicalize_path,
    is_windows_platform,
    venv_bin_dir,
    venv_python_path,
)
from labenv.core.process_runner import (
    CancellationToken,
    OutputCallback,
    build_isolated_env,
    run_streaming_process,
)
from labenv.core.registry import Registry
from labenv.core.resolver import PackageResolver
from labenv.core.updater import ControlledUpdater, GitHubReleaseClient
from labenv.core.uv_engine import UvEngine
from labenv.core.validators import suggest_kebab_id, validate_kebab_id


class LabEnvBroker:
    """Unified pure-Python facade for LabEnv environment and micro-app governance."""

    def __init__(
        self,
        *,
        data_root: Path | str | None = None,
        uv_binary: Path | str | None = None,
        github_client: GitHubReleaseClient | None = None,
        self_update_spawner: Callable[..., Any] | None = None,
    ) -> None:
        self.paths = DataPaths.resolve(data_root)
        self.paths.ensure_layout()
        self.settings = Settings.load(self.paths.settings_json)
        self.registry = Registry(self.paths.registry_db)
        self.locks = ResourceLockManager(self.paths.locks_dir)
        self.active_processes = ActiveProcessTracker(self.paths.locks_dir)
        self.uv = UvEngine(
            uv_binary=uv_binary or self.settings.uv_binary_path,
            managed_bin_dir=self.paths.bin_dir,
            tools_uv_dir=self.paths.tools_uv_dir,
            default_index_url=self.settings.pypi_index_url,
        )
        self.resolver = PackageResolver(self.registry, self.uv, self.locks)
        self.updater = ControlledUpdater(
            paths=self.paths,
            settings=self.settings,
            registry=self.registry,
            locks=self.locks,
            active_processes=self.active_processes,
            resolver=self.resolver,
            github=github_client,
            self_update_spawner=self_update_spawner,
        )
        self.uv.offline = self.settings.offline_mode

    def set_offline_mode(self, flag: bool, *, persist: bool = False) -> None:
        """Toggle explicit offline mode: uv gets --offline and GitHub is never contacted."""
        self.settings.offline_mode = bool(flag)
        self.uv.offline = bool(flag)
        if persist:
            self.settings.save(self.paths.settings_json)

    def merge_environments(
        self,
        source_env_id: str,
        target_env_id: str,
        *,
        delete_source: bool = False,
        allow_drift: bool = False,
        extra_uv_args: Sequence[str] = (),
        on_output: OutputCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ):
        """Safely merge source_env_id into target_env_id via env_ops.merge_environments."""
        from labenv.core.env_ops import merge_environments as _merge_envs

        return _merge_envs(
            self,
            source_env_id,
            target_env_id,
            delete_source=delete_source,
            allow_drift=allow_drift,
            extra_uv_args=extra_uv_args,
            on_output=on_output,
            cancel_token=cancel_token,
        )

    def remove_environment(
        self,
        env_id: str,
        *,
        delete_files: bool = False,
        unbind_apps: bool = False,
    ):
        """Safely remove an environment from LabEnv (and optionally delete its directory)."""
        from labenv.core.env_ops import remove_environment as _remove_env

        return _remove_env(
            self,
            env_id,
            delete_files=delete_files,
            unbind_apps=unbind_apps,
        )

    # ------------------------------------------------------------------
    # Centralized Virtual Environment Lifecycle
    # ------------------------------------------------------------------

    def create_environment(
        self,
        env_id: str,
        *,
        display_name: str | None = None,
        python: str | None = None,
        on_output: OutputCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> EnvRecord:
        validated_id = validate_kebab_id(env_id, field_name="env_id")
        venv_path = assert_isolated_from_self_runtime(self.paths.env_dir_for(validated_id))
        target_python = python or self.settings.default_python_version

        with self.locks.env_lock(validated_id):
            detected_version = self.uv.create_venv(
                venv_path,
                python=target_python,
                on_output=on_output,
                cancel_token=cancel_token,
            )
            return self.registry.register_environment(
                env_id=validated_id,
                venv_path=venv_path,
                python_version=detected_version,
                display_name=display_name or validated_id,
                is_managed=True,
                enforce_self_isolation=True,
            )

    def adopt_environment(
        self,
        env_id: str,
        venv_path: Path | str,
        *,
        display_name: str | None = None,
    ) -> EnvRecord:
        """Adopt an existing external virtual environment while enforcing physical self-isolation."""
        validated_id = validate_kebab_id(env_id, field_name="env_id")
        canonical_venv = assert_isolated_from_self_runtime(venv_path)
        if not (canonical_venv / "pyvenv.cfg").is_file():
            raise ValidationError(
                f"Path '{canonical_venv}' is not a valid PEP 405 virtual environment "
                "(missing pyvenv.cfg)."
            )
        py_exe = venv_python_path(canonical_venv)
        if not py_exe.is_file():
            raise ValidationError(f"Virtual environment interpreter not found at '{py_exe}'.")

        detected_version = self.uv.detect_python_version(py_exe)
        return self.registry.register_environment(
            env_id=validated_id,
            venv_path=canonical_venv,
            python_version=detected_version,
            display_name=display_name or validated_id,
            is_managed=False,
            enforce_self_isolation=True,
        )

    # ------------------------------------------------------------------
    # Logical Micro-App & Extension Binding
    # ------------------------------------------------------------------

    def bind_target(
        self,
        target_path: Path | str,
        *,
        env_id: str,
        app_id: str | None = None,
        display_name: str | None = None,
        cwd_policy: CwdPolicy | None = None,
        extra_dependencies: Iterable[str] = (),
        optional_groups: Sequence[str] = (),
        sync_dependencies: bool = False,
        allow_drift: bool = False,
        extra_uv_args: Sequence[str] = (),
        on_output: OutputCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> tuple[AppRecord, bool, DependencyPlan | None]:
        """Bind a Tier 1/2/3 micro-app (including zero-modification single .py scripts) to env_id."""
        discovered = discover_target(target_path)
        effective_app_id = validate_kebab_id(
            app_id or discovered.app_id or suggest_kebab_id(discovered.display_name),
            field_name="app_id",
        )
        effective_cwd: CwdPolicy = cwd_policy or discovered.cwd_policy
        effective_name = display_name or discovered.display_name or effective_app_id

        opt_specs: list[str] = []
        for raw_grp in optional_groups:
            grp = raw_grp.strip()
            if not grp:
                continue
            if grp not in discovered.optional_dependencies:
                raise ValidationError(
                    f"Unknown optional dependency group '{grp}' for target '{target_path}'."
                )
            opt_specs.extend(discovered.optional_dependencies[grp])

        combined_deps = list(
            dict.fromkeys([*discovered.dependencies, *opt_specs, *extra_dependencies])
        )
        dep_source: ClaimSource = (
            discovered.dependency_source
            if discovered.dependencies
            else ("manual" if combined_deps else discovered.dependency_source)
        )

        # Verify environment exists & remains isolated before binding.
        env_rec = self.registry.get_environment(env_id)
        assert_isolated_from_self_runtime(env_rec.venv_path)

        plan: DependencyPlan | None = None
        if sync_dependencies and combined_deps:
            # Gate conflicts BEFORE registering claims or mutating site-packages!
            plan = self.resolver.plan_transfer(
                env_id,
                incoming_owner=("app", effective_app_id),
                incoming_specs=combined_deps,
                incoming_source=dep_source,
                extra_uv_args=extra_uv_args,
            )

        app_rec, created = self.registry.bind_app(
            app_id=effective_app_id,
            install_root=discovered.install_root,
            entry_type=discovered.entry_type,
            entry_target=discovered.entry_target,
            env_id=env_id,
            is_single_file=discovered.is_single_file,
            display_name=effective_name,
            cwd_policy=effective_cwd,
            installed_version=discovered.version,
            integration_tier=discovered.integration_tier,
            github_repo=discovered.github_repo,
            consent_status="approved",
            preserve_paths=discovered.preserve_paths,
            healthcheck_args=discovered.healthcheck_args,
        )

        if sync_dependencies and combined_deps:
            plan = self.resolver.apply_transfer(
                env_id,
                incoming_owner=("app", app_rec.app_id),
                incoming_specs=combined_deps,
                incoming_source=dep_source,
                allow_drift=allow_drift,
                extra_uv_args=extra_uv_args,
                on_output=on_output,
                cancel_token=cancel_token,
            )
        elif combined_deps:
            self.registry.replace_owner_claims(
                env_id=env_id,
                owner_type="app",
                owner_id=app_rec.app_id,
                specifiers=combined_deps,
                source=dep_source,
            )

        return app_rec, created, plan

    def get_app_optional_dependencies(self, app_id: str) -> dict[str, tuple[str, ...]]:
        """Read declared optional_dependencies groups from a bound app's target path."""
        app = self.registry.get_app(app_id)
        if any(
            (app.install_root / name).is_file()
            for name in ("labenv.manifest.json", "pyproject.toml")
        ):
            target = app.install_root
        elif app.entry_type == "script" and (app.install_root / app.entry_target).is_file():
            target = app.install_root / app.entry_target
        else:
            target = app.install_root
        if not target.exists():
            return {}
        try:
            disc = discover_target(target)
        except Exception:
            return {}
        return {k: tuple(v) for k, v in disc.optional_dependencies.items()}

    def install_optional_dependencies(
        self,
        app_id: str,
        groups: Sequence[str],
        *,
        allow_drift: bool = False,
        extra_uv_args: Sequence[str] = (),
        on_output: OutputCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> DependencyPlan:
        """Merge selected optional_dependencies groups with existing app claims and install safely."""
        app = self.registry.get_app(app_id)
        cleaned_groups = list(dict.fromkeys(g.strip() for g in groups if g and g.strip()))
        if not cleaned_groups:
            raise ValidationError("At least one optional dependency group must be specified.")
        opt_map = self.get_app_optional_dependencies(app_id)
        selected_specs: list[str] = []
        for grp in cleaned_groups:
            if grp not in opt_map:
                raise ValidationError(
                    f"Unknown optional dependency group '{grp}' for app '{app_id}'."
                )
            selected_specs.extend(opt_map[grp])

        existing = [
            c
            for c in self.registry.list_claims(env_id=app.env_id, owner_id=app.app_id)
            if c.owner_type == "app"
        ]
        merged_specs = list(dict.fromkeys([*(c.specifier for c in existing), *selected_specs]))
        dep_source: ClaimSource = existing[0].source if existing else "manual"
        return self.resolver.apply_transfer(
            app.env_id,
            incoming_owner=("app", app.app_id),
            incoming_specs=merged_specs,
            incoming_source=dep_source,
            allow_drift=allow_drift,
            extra_uv_args=extra_uv_args,
            on_output=on_output,
            cancel_token=cancel_token,
        )

    def relocate_app(self, app_id: str, new_target_path: Path | str) -> AppRecord:
        """Relocate an existing logical app_id after rename/move/refactor without losing bindings."""
        discovered = discover_target(new_target_path)
        if discovered.app_id is not None and discovered.app_id != app_id:
            raise ValidationError(
                f"Target manifest declares app_id '{discovered.app_id}', which does not match "
                f"relocation target '{app_id}'."
            )
        with self.locks.app_lock(app_id):
            if self.active_processes.is_app_running(app_id):
                raise ResourceBusyError(
                    f"Cannot relocate app '{app_id}' while an instance is actively running."
                )
            updated = self.registry.relocate_app(
                app_id,
                discovered.install_root,
                is_single_file=discovered.is_single_file,
                entry_type=discovered.entry_type,
                entry_target=discovered.entry_target,
                installed_version=discovered.version,
                integration_tier=discovered.integration_tier,
            )
            if discovered.dependencies:
                self.registry.replace_owner_claims(
                    env_id=updated.env_id,
                    owner_type="app",
                    owner_id=updated.app_id,
                    specifiers=discovered.dependencies,
                    source=discovered.dependency_source,
                )
            return updated

    def bind_extension(
        self,
        ext_dir: Path | str,
        *,
        env_id: str | None = None,
        sync_dependencies: bool = False,
        allow_drift: bool = False,
        extra_uv_args: Sequence[str] = (),
        on_output: OutputCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> tuple[ExtensionRecord, bool, DependencyPlan | None]:
        """Bind an extension and force its dependencies into the parent app's virtual environment."""
        discovered = discover_extension(ext_dir)
        target_env_id = env_id
        if discovered.parent_app_id is not None:
            parent_app = self.registry.get_app(discovered.parent_app_id)
            target_env_id = parent_app.env_id
        if target_env_id is None:
            raise ValidationError(
                f"Extension '{discovered.ext_id}' has no parent_app_id; an explicit env_id is required."
            )

        plan: DependencyPlan | None = None
        if sync_dependencies and discovered.dependencies:
            # Verify joint compatibility with parent app & sibling extensions BEFORE binding.
            plan = self.resolver.plan_transfer(
                target_env_id,
                incoming_owner=("extension", discovered.ext_id),
                incoming_specs=discovered.dependencies,
                incoming_source="manifest",
                extra_uv_args=extra_uv_args,
            )

        ext_rec, created = self.registry.bind_extension(
            ext_id=discovered.ext_id,
            parent_app_id=discovered.parent_app_id,
            display_name=discovered.display_name,
            install_root=discovered.install_root,
            entry_target=discovered.entry_target,
            env_id=target_env_id,
            installed_version=discovered.version,
            github_repo=discovered.github_repo,
            enabled=True,
        )

        if sync_dependencies and discovered.dependencies:
            plan = self.resolver.apply_transfer(
                target_env_id,
                incoming_owner=("extension", ext_rec.ext_id),
                incoming_specs=discovered.dependencies,
                incoming_source="manifest",
                allow_drift=allow_drift,
                extra_uv_args=extra_uv_args,
                on_output=on_output,
                cancel_token=cancel_token,
            )
        elif discovered.dependencies:
            self.registry.replace_owner_claims(
                env_id=target_env_id,
                owner_type="extension",
                owner_id=ext_rec.ext_id,
                specifiers=discovered.dependencies,
                source="manifest",
            )

        return ext_rec, created, plan

    # ------------------------------------------------------------------
    # Universal Launch & Automated Environment Routing (Env Broker)
    # ------------------------------------------------------------------

    def resolve_app(self, app_id_or_path: str | Path) -> AppRecord:
        """Resolve an app by logical kebab-case app_id OR by bound filesystem path."""
        raw = str(app_id_or_path)
        try:
            return self.registry.get_app(raw)
        except AppNotFoundError:
            pass

        candidate_path = canonicalize_path(raw)
        found = self.registry.find_app_by_path(candidate_path)
        if found is not None:
            return found

        if candidate_path.exists():
            raise ConsentRequiredError(
                f"Target '{candidate_path}' is not bound or approved in LabEnv. "
                "Bind it first using `labenv bind` or the LabEnv GUI before routing execution."
            )
        raise AppNotFoundError(
            f"No bound micro-app matches '{app_id_or_path}' by app_id or path."
        )

    def _build_entry_command(self, app: AppRecord, env_rec: EnvRecord, args: Sequence[str]) -> list[str]:
        py_exe = venv_python_path(env_rec.venv_path)
        if not py_exe.is_file():
            raise ValidationError(
                f"Interpreter missing for environment '{env_rec.env_id}' at '{py_exe}'."
            )

        if app.entry_type == "script":
            script_path = app.install_root / app.entry_target
            if not script_path.is_file():
                raise ValidationError(
                    f"Bound script entrypoint missing for '{app.app_id}': '{script_path}'."
                )
            return [str(py_exe), str(script_path), *args]

        if app.entry_type == "module":
            return [str(py_exe), "-m", app.entry_target, *args]

        if app.entry_type == "console_script":
            bin_dir = venv_bin_dir(env_rec.venv_path)
            script_name = app.entry_target
            candidate = bin_dir / script_name
            if is_windows_platform() and not candidate.exists():
                candidate = bin_dir / f"{script_name}.exe"
            if not candidate.is_file():
                raise ValidationError(
                    f"Console script '{app.entry_target}' not found in '{bin_dir}'."
                )
            return [str(candidate), *args]

        raise ValidationError(f"Unsupported entry_type: {app.entry_type}")

    def run_app(
        self,
        app_id_or_path: str | Path,
        *,
        args: Sequence[str] = (),
        caller_cwd: Path | str | None = None,
        on_stdout: OutputCallback | None = None,
        on_stderr: OutputCallback | None = None,
        cancel_token: CancellationToken | None = None,
        timeout: float | None = None,
    ) -> RunResult:
        """Route and execute a bound micro-app from any working directory without local .venv."""
        app = self.resolve_app(app_id_or_path)
        if app.consent_status != "approved":
            raise ConsentRequiredError(
                f"Micro-app '{app.app_id}' consent status is '{app.consent_status}'. "
                "Execution is blocked until approved in LabEnv."
            )

        env_rec = self.registry.get_environment(app.env_id)
        assert_isolated_from_self_runtime(env_rec.venv_path)

        if env_rec.status == "mutating" or self.locks.is_env_locked(env_rec.env_id):
            raise ResourceBusyError(
                f"Environment '{env_rec.env_id}' is currently synchronizing packages. "
                "Retry launching once the operation completes."
            )

        effective_caller_cwd = (
            canonicalize_path(caller_cwd) if caller_cwd is not None else Path.cwd()
        )
        effective_cwd = (
            app.install_root if app.cwd_policy == "app_root" else effective_caller_cwd
        )
        if not effective_cwd.is_dir():
            raise ValidationError(f"Execution working directory does not exist: '{effective_cwd}'.")

        app_data_dir = self.paths.app_data_for(app.app_id, create=True)
        enabled_exts = self.registry.list_extensions(parent_app_id=app.app_id, only_enabled=True)
        ext_paths = [ext.install_root for ext in enabled_exts]

        extra_env: dict[str, str] = {}
        if app.entry_type == "module":
            sep = ";" if is_windows_platform() else ":"
            module_roots = []
            src_dir = app.install_root / "src"
            if src_dir.is_dir():
                module_roots.append(str(src_dir))
            module_roots.append(str(app.install_root))
            extra_env["PYTHONPATH"] = sep.join(module_roots)

        cmd = self._build_entry_command(app, env_rec, args)
        child_env = build_isolated_env(
            env_rec.venv_path,
            app_id=app.app_id,
            env_id=env_rec.env_id,
            app_root=app.install_root,
            app_data_dir=app_data_dir,
            extension_paths=ext_paths,
            extra_env=extra_env or None,
        )

        # Hold OS-backed active-process lock tied to the active code slot for the entire run.
        with self.active_processes.track(app.app_id, slot_path=app.install_root):
            return run_streaming_process(
                cmd,
                cwd=effective_cwd,
                env=child_env,
                app_id=app.app_id,
                env_id=env_rec.env_id,
                on_stdout=on_stdout,
                on_stderr=on_stderr,
                cancel_token=cancel_token,
                timeout=timeout,
            )

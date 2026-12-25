"""Plain-language auto-provisioner and deterministic (group_name, group_key) environment grouping.

Zero Qt imports. Never persists or logs plaintext `env_group_key`.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Sequence

from labenv.core.advisor import ScriptAnalysis, analyze_script
from labenv.core.errors import EnvNotFoundError, ValidationError
from labenv.core.manifest import discover_target
from labenv.core.models import AppRecord, CwdPolicy, DependencyPlan, DiscoveredManifest
from labenv.core.process_runner import CancellationToken, OutputCallback
from labenv.core.validators import parse_requirement_spec, suggest_kebab_id, validate_kebab_id

EnvMode = Literal["existing", "isolated_new", "group_key"]


def compute_env_group_id(group_name: str, group_key: str) -> str:
    """Compute a deterministic kebab-case env_id from (group_name, group_key).

    Uses SHA-256 over `f"{validated_name}\\0{group_key}"` truncated to 8 hex chars.
    The plaintext `group_key` is never stored in SQLite, settings.json, or logs.
    """
    validated = validate_kebab_id(group_name, field_name="env_group")
    if not isinstance(group_key, str) or not group_key:
        raise ValidationError("env_group_key must be a non-empty string.")
    digest = hashlib.sha256(f"{validated}\0{group_key}".encode("utf-8")).hexdigest()[:8]
    # Keep total length <= 64 chars: "grp-" (4) + prefix (<= 51) + "-" (1) + digest (8)
    prefix = validated[:51].rstrip("-") or "g"
    return f"grp-{prefix}-{digest}"


@dataclass(frozen=True)
class ProvisionPlan:
    target_path: Path
    discovered: DiscoveredManifest
    analysis: ScriptAnalysis | None
    app_id: str
    display_name: str
    env_mode: EnvMode
    recommended_env_id: str
    env_exists: bool
    python_version: str
    declared_dependencies: tuple[str, ...]
    inferred_dependencies: tuple[str, ...]
    env_group: str | None = None

    @property
    def all_dependencies(self) -> tuple[str, ...]:
        seen: dict[str, str] = {}
        for raw in (*self.declared_dependencies, *self.inferred_dependencies):
            try:
                norm, clean = parse_requirement_spec(raw)
                seen.setdefault(norm, clean)
            except Exception:
                continue
        return tuple(seen.values())


def _existing_env_ids(broker) -> set[str]:
    return {env.env_id for env in broker.registry.list_environments()}


def plan_auto_provision(
    broker,
    target_path: Path | str,
    *,
    app_id: str | None = None,
    display_name: str | None = None,
    existing_env_id: str | None = None,
    env_group: str | None = None,
    env_group_key: str | None = None,
    python_version: str | None = None,
    include_inferred_deps: bool = True,
) -> ProvisionPlan:
    """Inspect a micro-app target and produce a plain-language provisioning plan."""
    disc = discover_target(target_path)
    resolved_app_id = validate_kebab_id(
        app_id or disc.app_id or suggest_kebab_id(disc.display_name),
        field_name="app_id",
    )
    resolved_name = (display_name or disc.display_name or resolved_app_id).strip()

    analysis: ScriptAnalysis | None = None
    entry_file = (
        Path(target_path)
        if disc.is_single_file
        else (disc.install_root / disc.entry_target if disc.entry_type == "script" else None)
    )
    if entry_file is not None and entry_file.is_file() and entry_file.suffix.lower() == ".py":
        analysis = analyze_script(entry_file, project_root=disc.install_root)

    effective_group = env_group if env_group is not None else disc.env_group
    effective_key = env_group_key if env_group_key is not None else disc.env_group_key

    existing_ids = _existing_env_ids(broker)
    if effective_group and effective_key:
        env_mode: EnvMode = "group_key"
        rec_env_id = compute_env_group_id(effective_group, effective_key)
    elif existing_env_id:
        env_mode = "existing"
        rec_env_id = validate_kebab_id(existing_env_id, field_name="env_id")
    else:
        env_mode = "isolated_new"
        rec_env_id = validate_kebab_id(f"env-{resolved_app_id}"[:64].rstrip("-"), field_name="env_id")

    inferred = (
        analysis.inferred_packages
        if (analysis is not None and include_inferred_deps and not disc.dependencies)
        else ()
    )

    return ProvisionPlan(
        target_path=Path(target_path),
        discovered=disc,
        analysis=analysis,
        app_id=resolved_app_id,
        display_name=resolved_name,
        env_mode=env_mode,
        recommended_env_id=rec_env_id,
        env_exists=(rec_env_id in existing_ids),
        python_version=python_version or broker.settings.default_python_version,
        declared_dependencies=disc.dependencies,
        inferred_dependencies=inferred,
        env_group=validate_kebab_id(effective_group, field_name="env_group") if effective_group else None,
    )


def execute_auto_provision(
    broker,
    plan: ProvisionPlan,
    *,
    cwd_policy: CwdPolicy | None = None,
    extra_dependencies: Sequence[str] = (),
    sync_dependencies: bool = True,
    allow_drift: bool = False,
    extra_uv_args: Sequence[str] = (),
    on_output: OutputCallback | None = None,
    cancel_token: CancellationToken | None = None,
) -> tuple[AppRecord, bool, DependencyPlan | None]:
    """Create the target venv if missing, then bind & sync the micro-app."""
    if not plan.env_exists:
        if plan.env_mode == "existing":
            raise EnvNotFoundError(f"Selected environment '{plan.recommended_env_id}' does not exist.")
        display = (
            f"Group: {plan.env_group}"
            if (plan.env_mode == "group_key" and plan.env_group)
            else plan.display_name
        )
        broker.create_environment(
            plan.recommended_env_id,
            display_name=display,
            python=plan.python_version,
            on_output=on_output,
            cancel_token=cancel_token,
        )

    merged_extra: list[str] = list(plan.inferred_dependencies)
    merged_extra.extend(extra_dependencies)
    return broker.bind_target(
        plan.target_path,
        env_id=plan.recommended_env_id,
        app_id=plan.app_id,
        display_name=plan.display_name,
        cwd_policy=cwd_policy,
        extra_dependencies=merged_extra,
        sync_dependencies=sync_dependencies,
        allow_drift=allow_drift,
        extra_uv_args=extra_uv_args,
        on_output=on_output,
        cancel_token=cancel_token,
    )

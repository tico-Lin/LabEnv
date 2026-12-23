"""MVVM ViewModel for centralized environments and 3-tier package governance."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QObject, Signal

from labenv.core.broker import LabEnvBroker
from labenv.core.errors import DependencyConflictError, VersionDriftConfirmationRequired
from labenv.core.models import HostPythonInfo
from labenv.ui.viewmodels.task_runner import AsyncTaskRunner, TaskContext


class EnvsViewModel(QObject):
    """Manages environments, 3-tier package inspection, and conflict-gated transfers."""

    envs_changed = Signal(list)  # list[EnvRecord]
    env_packages_loaded = Signal(str, list)  # env_id, list[InstalledPackage]
    app_claims_loaded = Signal(str, list)  # app_id, list[AppRequirementStatus]
    host_pythons_loaded = Signal(list)  # list[HostPythonInfo]
    host_packages_loaded = Signal(str, list)  # python_path_str, list[InstalledPackage]
    conflict_detected = Signal(object, str)  # DependencyConflictError, report
    drift_confirmation_needed = Signal(object, str)  # VersionDriftConfirmationRequired, env_id
    status_message = Signal(str)
    error_occurred = Signal(str)

    def __init__(
        self,
        broker: LabEnvBroker,
        task_runner: AsyncTaskRunner,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.broker = broker
        self.tasks = task_runner

    def refresh_envs(self) -> None:
        self.envs_changed.emit(self.broker.registry.list_environments())

    def create_environment(
        self,
        env_id: str,
        *,
        display_name: str | None = None,
        python: str | None = None,
    ) -> str:
        def _work(ctx: TaskContext):
            return self.broker.create_environment(
                env_id,
                display_name=display_name,
                python=python,
                on_output=ctx.stdout_callback(),
                cancel_token=ctx.cancel_token,
            )

        def _on_ok(env_rec) -> None:
            self.status_message.emit(
                f"Created isolated environment '{env_rec.env_id}' (Python {env_rec.python_version})."
            )
            self.refresh_envs()

        return self.tasks.submit(
            f"Create venv '{env_id}'",
            _work,
            on_success=_on_ok,
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def adopt_environment(self, env_id: str, venv_path: Path, display_name: str | None = None) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.adopt_environment(env_id, venv_path, display_name=display_name)

        def _on_ok(env_rec) -> None:
            self.status_message.emit(f"Adopted environment '{env_rec.env_id}'.")
            self.refresh_envs()

        return self.tasks.submit(
            f"Adopt venv '{env_id}'",
            _work,
            on_success=_on_ok,
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def load_env_packages(self, env_id: str) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.resolver.inspect_environment_packages(env_id)

        return self.tasks.submit(
            f"Inspect packages in '{env_id}'",
            _work,
            on_success=lambda pkgs: self.env_packages_loaded.emit(env_id, pkgs),
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def load_app_claims(self, app_id: str) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.resolver.inspect_app_requirements(app_id)

        return self.tasks.submit(
            f"Audit requirements for '{app_id}'",
            _work,
            on_success=lambda stats: self.app_claims_loaded.emit(app_id, stats),
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def load_host_pythons(self) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.resolver.inspect_host_pythons()

        return self.tasks.submit(
            "Scan host Python interpreters (read-only)",
            _work,
            on_success=lambda items: self.host_pythons_loaded.emit(items),
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def load_host_packages(self, host_info: HostPythonInfo) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.resolver.inspect_host_packages(host_info)

        return self.tasks.submit(
            f"Inspect host packages ({host_info.version})",
            _work,
            on_success=lambda pkgs: self.host_packages_loaded.emit(str(host_info.path), pkgs),
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def sync_environment(
        self,
        env_id: str,
        *,
        allow_drift: bool = False,
        extra_uv_args: Sequence[str] = (),
    ) -> str:
        def _work(ctx: TaskContext):
            return self.broker.resolver.apply_transfer(
                env_id,
                allow_drift=allow_drift,
                extra_uv_args=extra_uv_args,
                on_output=ctx.stdout_callback(),
                cancel_token=ctx.cancel_token,
            )

        def _on_ok(plan) -> None:
            if plan.is_noop:
                self.status_message.emit(f"Environment '{env_id}' already satisfies all claims.")
            else:
                self.status_message.emit(
                    f"Synchronized '{env_id}' ({len(plan.changes)} package changes)."
                )
            self.load_env_packages(env_id)

        def _on_err(exc: Exception) -> None:
            if isinstance(exc, DependencyConflictError):
                report = self.broker.resolver.format_conflict_report(exc)
                self.conflict_detected.emit(exc, report)
            elif isinstance(exc, VersionDriftConfirmationRequired):
                self.drift_confirmation_needed.emit(exc, env_id)
            else:
                self.error_occurred.emit(str(exc))

        return self.tasks.submit(
            f"Sync dependencies for '{env_id}'",
            _work,
            on_success=_on_ok,
            on_error=_on_err,
        )

"""MVVM ViewModel for centralized environments and 3-tier package governance."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QObject, Signal

from labenv.core.broker import LabEnvBroker
from labenv.core.errors import DependencyConflictError, VersionDriftConfirmationRequired
from labenv.core.models import HostPythonInfo
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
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
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.broker = broker
        self.tasks = task_runner
        self._i18n = coerce_i18n(i18n)

    def _t(self, key: str, **kwargs: object) -> str:
        return self._i18n.t(key, **kwargs)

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
                self._t(
                    "vm.status.created_env",
                    env_id=env_rec.env_id,
                    version=env_rec.python_version,
                )
            )
            self.refresh_envs()

        return self.tasks.submit(
            self._t("vm.task.create_env", env_id=env_id),
            _work,
            on_success=_on_ok,
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def adopt_environment(self, env_id: str, venv_path: Path, display_name: str | None = None) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.adopt_environment(env_id, venv_path, display_name=display_name)

        def _on_ok(env_rec) -> None:
            self.status_message.emit(self._t("vm.status.adopted_env", env_id=env_rec.env_id))
            self.refresh_envs()

        return self.tasks.submit(
            self._t("vm.task.adopt_env", env_id=env_id),
            _work,
            on_success=_on_ok,
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def load_env_packages(self, env_id: str) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.resolver.inspect_environment_packages(env_id)

        return self.tasks.submit(
            self._t("vm.task.inspect_env_pkgs", env_id=env_id),
            _work,
            on_success=lambda pkgs: self.env_packages_loaded.emit(env_id, pkgs),
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def load_app_claims(self, app_id: str) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.resolver.inspect_app_requirements(app_id)

        return self.tasks.submit(
            self._t("vm.task.audit_claims", app_id=app_id),
            _work,
            on_success=lambda stats: self.app_claims_loaded.emit(app_id, stats),
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def load_host_pythons(self) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.resolver.inspect_host_pythons()

        return self.tasks.submit(
            self._t("vm.task.scan_host"),
            _work,
            on_success=lambda items: self.host_pythons_loaded.emit(items),
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def load_host_packages(self, host_info: HostPythonInfo) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.resolver.inspect_host_packages(host_info)

        return self.tasks.submit(
            self._t("vm.task.inspect_host_pkgs", version=host_info.version),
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
                self.status_message.emit(self._t("vm.status.env_noop", env_id=env_id))
            else:
                self.status_message.emit(
                    self._t("vm.status.env_synced", env_id=env_id, count=len(plan.changes))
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
            self._t("vm.task.sync_env", env_id=env_id),
            _work,
            on_success=_on_ok,
            on_error=_on_err,
        )

    def merge_environments(
        self,
        source_env_id: str,
        target_env_id: str,
        *,
        delete_source: bool = False,
        allow_drift: bool = False,
    ) -> str:
        def _work(ctx: TaskContext):
            return self.broker.merge_environments(
                source_env_id,
                target_env_id,
                delete_source=delete_source,
                allow_drift=allow_drift,
                on_output=ctx.stdout_callback(),
                cancel_token=ctx.cancel_token,
            )

        def _on_ok(res) -> None:
            self.status_message.emit(
                self._t(
                    "merge.done",
                    source=res.source_env_id,
                    target=res.target_env_id,
                    apps=res.apps_moved,
                    pkgs=res.packages_changed,
                )
            )
            self.refresh_envs()

        def _on_err(exc: Exception) -> None:
            if isinstance(exc, DependencyConflictError):
                report = self.broker.resolver.format_conflict_report(exc)
                self.conflict_detected.emit(exc, report)
            elif isinstance(exc, VersionDriftConfirmationRequired):
                self.drift_confirmation_needed.emit(exc, target_env_id)
            else:
                self.error_occurred.emit(str(exc))

        return self.tasks.submit(
            self._t("merge.title"),
            _work,
            on_success=_on_ok,
            on_error=_on_err,
        )

    def remove_environment(
        self,
        env_id: str,
        *,
        delete_files: bool = False,
        unbind_apps: bool = False,
    ) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.remove_environment(
                env_id,
                delete_files=delete_files,
                unbind_apps=unbind_apps,
            )

        def _on_ok(res) -> None:
            self.status_message.emit(
                self._t(
                    "vm.status.removed_env",
                    env_id=res.env_id,
                    files_deleted=str(res.files_deleted).lower(),
                )
            )
            self.refresh_envs()

        return self.tasks.submit(
            self._t("vm.task.remove_env", env_id=env_id),
            _work,
            on_success=_on_ok,
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

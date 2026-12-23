"""MVVM ViewModel for logical micro-apps and extensions."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QObject, Signal

from labenv.core.broker import LabEnvBroker
from labenv.core.errors import (
    DependencyConflictError,
    DuplicateAppError,
    VersionDriftConfirmationRequired,
)
from labenv.core.models import CwdPolicy
from labenv.ui.viewmodels.task_runner import AsyncTaskRunner, TaskContext


class AppsViewModel(QObject):
    """Coordinates logical app/extension state and async launch/bind/relocate commands."""

    apps_changed = Signal(list)  # list[AppRecord]
    extensions_changed = Signal(list)  # list[ExtensionRecord]
    duplicate_app_detected = Signal(object, Path)  # DuplicateAppError, incoming_target_path
    conflict_detected = Signal(object, str)  # DependencyConflictError, report_text
    drift_confirmation_needed = Signal(object, dict)  # VersionDriftConfirmationRequired, retry_kwargs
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

    def refresh(self) -> None:
        apps = self.broker.registry.list_apps()
        exts = self.broker.registry.list_extensions()
        self.apps_changed.emit(apps)
        self.extensions_changed.emit(exts)

    def bind_target(
        self,
        target_path: Path,
        *,
        env_id: str,
        app_id: str | None = None,
        display_name: str | None = None,
        cwd_policy: CwdPolicy | None = None,
        extra_dependencies: Sequence[str] = (),
        sync_dependencies: bool = True,
        allow_drift: bool = False,
        extra_uv_args: Sequence[str] = (),
    ) -> str:
        retry_kwargs = {
            "target_path": target_path,
            "env_id": env_id,
            "app_id": app_id,
            "display_name": display_name,
            "cwd_policy": cwd_policy,
            "extra_dependencies": tuple(extra_dependencies),
            "sync_dependencies": sync_dependencies,
            "extra_uv_args": tuple(extra_uv_args),
        }

        def _work(ctx: TaskContext):
            return self.broker.bind_target(
                target_path,
                env_id=env_id,
                app_id=app_id,
                display_name=display_name,
                cwd_policy=cwd_policy,
                extra_dependencies=extra_dependencies,
                sync_dependencies=sync_dependencies,
                allow_drift=allow_drift,
                extra_uv_args=extra_uv_args,
                on_output=ctx.stdout_callback(),
                cancel_token=ctx.cancel_token,
            )

        def _on_ok(res) -> None:
            app_rec, created, _plan = res
            verb = "Bound" if created else "Reused existing binding for"
            self.status_message.emit(f"{verb} '{app_rec.app_id}' -> env '{app_rec.env_id}'.")
            self.refresh()

        def _on_err(exc: Exception) -> None:
            if isinstance(exc, DuplicateAppError):
                self.duplicate_app_detected.emit(exc, target_path)
            elif isinstance(exc, DependencyConflictError):
                report = self.broker.resolver.format_conflict_report(exc)
                self.conflict_detected.emit(exc, report)
            elif isinstance(exc, VersionDriftConfirmationRequired):
                self.drift_confirmation_needed.emit(exc, retry_kwargs)
            else:
                self.error_occurred.emit(str(exc))

        return self.tasks.submit(
            f"Bind micro-app ({app_id or target_path.name})",
            _work,
            on_success=_on_ok,
            on_error=_on_err,
        )

    def relocate_app(self, app_id: str, new_target_path: Path) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.relocate_app(app_id, new_target_path)

        def _on_ok(app_rec) -> None:
            self.status_message.emit(f"Relocated '{app_rec.app_id}' -> {app_rec.install_root}")
            self.refresh()

        return self.tasks.submit(
            f"Relocate '{app_id}'",
            _work,
            on_success=_on_ok,
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def unbind_app(self, app_id: str) -> None:
        try:
            self.broker.registry.unbind_app(app_id)
            self.status_message.emit(f"Unbound micro-app '{app_id}'.")
            self.refresh()
        except Exception as exc:
            self.error_occurred.emit(str(exc))

    def bind_extension(
        self,
        ext_dir: Path,
        *,
        sync_dependencies: bool = True,
        allow_drift: bool = False,
        extra_uv_args: Sequence[str] = (),
    ) -> str:
        def _work(ctx: TaskContext):
            return self.broker.bind_extension(
                ext_dir,
                sync_dependencies=sync_dependencies,
                allow_drift=allow_drift,
                extra_uv_args=extra_uv_args,
                on_output=ctx.stdout_callback(),
                cancel_token=ctx.cancel_token,
            )

        def _on_ok(res) -> None:
            ext_rec, _, _ = res
            self.status_message.emit(
                f"Mounted extension '{ext_rec.ext_id}' into env '{ext_rec.env_id}'."
            )
            self.refresh()

        def _on_err(exc: Exception) -> None:
            if isinstance(exc, DependencyConflictError):
                report = self.broker.resolver.format_conflict_report(exc)
                self.conflict_detected.emit(exc, report)
            else:
                self.error_occurred.emit(str(exc))

        return self.tasks.submit(
            f"Mount extension ({ext_dir.name})",
            _work,
            on_success=_on_ok,
            on_error=_on_err,
        )

    def launch_app(
        self,
        app_id: str,
        *,
        args: Sequence[str] = (),
        caller_cwd: Path | None = None,
    ) -> str:
        def _work(ctx: TaskContext):
            return self.broker.run_app(
                app_id,
                args=args,
                caller_cwd=caller_cwd,
                on_stdout=ctx.stdout_callback(),
                on_stderr=ctx.stderr_callback(),
                cancel_token=ctx.cancel_token,
            )

        def _on_ok(run_res) -> None:
            if run_res.cancelled:
                self.status_message.emit(f"Cancelled '{app_id}'.")
            else:
                self.status_message.emit(
                    f"'{app_id}' exited with code {run_res.returncode} "
                    f"({run_res.duration_seconds:.2f}s)."
                )

        return self.tasks.submit(
            f"Run '{app_id}'",
            _work,
            on_success=_on_ok,
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

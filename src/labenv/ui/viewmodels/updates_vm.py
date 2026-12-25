"""MVVM ViewModel for GitHub 3-tier controlled updates (Manager / Extensions / Apps)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from PySide6.QtCore import QObject, Signal

from labenv import __version__
from labenv.core.broker import LabEnvBroker
from labenv.core.models import (
    StagedUpdateProposal,
    UpdateApplyResult,
    UpdateCheckResult,
    UpdateConsent,
    UpdateTargetType,
)
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.viewmodels.task_runner import AsyncTaskRunner, TaskContext


@dataclass(frozen=True)
class UpdateTargetRow:
    target_type: UpdateTargetType
    target_id: str
    display_name: str
    current_version: str | None
    github_repo: str | None


class UpdatesViewModel(QObject):
    """Coordinates 3-tier GitHub update checks, staged verification, consent, apply, and rollback."""

    targets_changed = Signal(list)  # list[UpdateTargetRow]
    check_completed = Signal(object)  # UpdateCheckResult
    proposal_ready = Signal(object)  # StagedUpdateProposal
    update_applied = Signal(object)  # UpdateApplyResult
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
        self._last_checks: dict[tuple[UpdateTargetType, str], UpdateCheckResult] = {}

    def _t(self, key: str, **kwargs: object) -> str:
        return self._i18n.t(key, **kwargs)

    def refresh_targets(self) -> list[UpdateTargetRow]:
        rows: list[UpdateTargetRow] = [
            UpdateTargetRow(
                target_type="manager",
                target_id="labenv-manager",
                display_name="LabEnv Manager",
                current_version=__version__,
                github_repo=self.broker.settings.manager_github_repo,
            )
        ]
        for ext in self.broker.registry.list_extensions():
            rows.append(
                UpdateTargetRow(
                    target_type="extension",
                    target_id=ext.ext_id,
                    display_name=ext.display_name,
                    current_version=ext.installed_version,
                    github_repo=ext.github_repo,
                )
            )
        for app in self.broker.registry.list_apps():
            rows.append(
                UpdateTargetRow(
                    target_type="app",
                    target_id=app.app_id,
                    display_name=app.display_name,
                    current_version=app.installed_version,
                    github_repo=app.github_repo,
                )
            )
        self.targets_changed.emit(rows)
        return rows

    def get_last_check(
        self, target_type: UpdateTargetType, target_id: str
    ) -> UpdateCheckResult | None:
        return self._last_checks.get((target_type, target_id))

    def check_target(
        self,
        target_type: UpdateTargetType,
        target_id: str,
        *,
        force: bool = False,
    ) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.updater.check_update(target_type, target_id, force=force)

        def _on_ok(res: UpdateCheckResult) -> None:
            self._last_checks[(res.target_type, res.target_id)] = res
            self.check_completed.emit(res)
            self.status_message.emit(
                self._t(
                    "vm.status.checked_update",
                    target_type=self._t(f"target_type.{res.target_type}"),
                    target_id=res.target_id,
                    status=self._t(f"update_status.{res.status}"),
                )
            )

        return self.tasks.submit(
            self._t(
                "vm.task.check_update",
                target_type=self._t(f"target_type.{target_type}"),
                target_id=target_id,
            ),
            _work,
            on_success=_on_ok,
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def check_all(self, *, force: bool = False) -> list[str]:
        task_ids: list[str] = []
        for row in self.refresh_targets():
            if row.github_repo:
                task_ids.append(
                    self.check_target(row.target_type, row.target_id, force=force)
                )
        return task_ids

    def stage_update(
        self,
        check: UpdateCheckResult,
        *,
        download_consent: bool,
        allow_unverified_checksum: bool = False,
        extra_uv_args: Sequence[str] = (),
    ) -> str:
        def _work(ctx: TaskContext):
            def _progress(written: int, total: int | None) -> None:
                if total and total > 0:
                    pct = int(written * 100 / total)
                    if pct in (25, 50, 75, 100):
                        ctx.log(f"[DOWNLOAD {pct}%] {written}/{total} bytes\n")

            return self.broker.updater.stage_and_inspect_update(
                check,
                download_consent=download_consent,
                allow_unverified_checksum=allow_unverified_checksum,
                extra_uv_args=extra_uv_args,
                cancel_token=ctx.cancel_token,
                on_progress=_progress,
            )

        return self.tasks.submit(
            self._t(
                "vm.task.stage_update",
                target_id=check.target_id,
                version=check.latest_version or "",
            ),
            _work,
            on_success=lambda proposal: self.proposal_ready.emit(proposal),
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def apply_update(
        self,
        proposal: StagedUpdateProposal,
        consent: UpdateConsent,
        *,
        extra_uv_args: Sequence[str] = (),
    ) -> str:
        def _work(ctx: TaskContext):
            return self.broker.updater.apply_staged_update(
                proposal,
                consent=consent,
                extra_uv_args=extra_uv_args,
                on_output=ctx.stdout_callback(),
                cancel_token=ctx.cancel_token,
                defer_manager_switch=(proposal.target_type == "manager"),
            )

        def _on_ok(res: UpdateApplyResult) -> None:
            self.status_message.emit(
                self._t(
                    "vm.status.updated",
                    target_type=self._t(f"target_type.{res.target_type}"),
                    target_id=res.target_id,
                    version=res.new_version,
                )
            )
            self.refresh_targets()
            self.update_applied.emit(res)

        return self.tasks.submit(
            self._t(
                "vm.task.apply_update",
                target_id=proposal.target_id,
                version=proposal.new_version,
            ),
            _work,
            on_success=_on_ok,
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def discard_proposal(self, proposal: StagedUpdateProposal) -> None:
        self.broker.updater.discard_staged_update(proposal)
        self.status_message.emit(self._t("vm.status.discarded", target_id=proposal.target_id))

    def rollback_target(self, target_type: UpdateTargetType, target_id: str) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.updater.rollback_update(target_type, target_id)

        def _on_ok(res: UpdateApplyResult) -> None:
            self.status_message.emit(
                self._t(
                    "vm.status.rolled_back",
                    target_type=self._t(f"target_type.{res.target_type}"),
                    target_id=res.target_id,
                    version=res.new_version,
                )
            )
            self.refresh_targets()
            self.update_applied.emit(res)

        return self.tasks.submit(
            self._t(
                "vm.task.rollback_update",
                target_type=self._t(f"target_type.{target_type}"),
                target_id=target_id,
            ),
            _work,
            on_success=_on_ok,
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def prune_target(self, target_type: UpdateTargetType, target_id: str) -> str:
        def _work(_ctx: TaskContext):
            return self.broker.updater.prune_old_slots(target_type, target_id)

        def _on_ok(res) -> None:
            pruned, deferred, _warns = res
            self.status_message.emit(
                self._t("vm.status.pruned", pruned=len(pruned), deferred=len(deferred))
            )

        return self.tasks.submit(
            self._t("vm.task.prune_slots", target_id=target_id),
            _work,
            on_success=_on_ok,
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

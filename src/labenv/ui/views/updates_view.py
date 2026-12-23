"""GitHub 3-Tier Controlled Update Center view (Manager / Extensions / Micro-Apps)."""

from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from labenv.core.models import (
    StagedUpdateProposal,
    UpdateApplyResult,
    UpdateCheckResult,
    UpdateTargetType,
)
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.viewmodels.updates_vm import UpdatesViewModel, UpdateTargetRow
from labenv.ui.views.dialogs.consent_update_dialog import (
    ConsentUpdateDialog,
    DownloadConsentDialog,
)


class UpdatesView(QWidget):
    """Presents 3-tier update status and enforces strict two-gate consent before applying."""

    def __init__(
        self,
        vm: UpdatesViewModel,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.vm = vm
        self._tokens = tokens
        self._rows: list[UpdateTargetRow] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        top = QHBoxLayout()
        title = QLabel("3-Tier Controlled Updates (GitHub)")
        title.setObjectName("PageTitle")
        top.addWidget(title)
        top.addStretch(1)

        self.check_all_btn = QPushButton("Check All Updates")
        self.check_all_btn.setObjectName("PrimaryButton")
        self.check_all_btn.clicked.connect(lambda: self.vm.check_all(force=False))
        top.addWidget(self.check_all_btn)

        self.force_check_btn = QPushButton("Force Check Selected")
        self.force_check_btn.setEnabled(False)
        self.force_check_btn.clicked.connect(self._force_check_selected)
        top.addWidget(self.force_check_btn)
        root.addLayout(top)

        hint = QLabel(
            "Workflow: Check Version (ETag) -> Review Changelog & Consent -> Download & Verify SHA-256 "
            "-> Dependency Dry-Run & Final Approval -> Pure-Pointer A/B Switch."
        )
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Tier", "Target ID", "Current", "Latest", "Status", "SHA-256 Source", "GitHub Repo"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        root.addWidget(self.table, 1)

        actions = QHBoxLayout()
        self.review_update_btn = QPushButton("Review & Update...")
        self.review_update_btn.setObjectName("PrimaryButton")
        self.review_update_btn.setEnabled(False)
        self.review_update_btn.clicked.connect(self._review_and_stage_selected)
        actions.addWidget(self.review_update_btn)

        self.rollback_btn = QPushButton("Rollback Previous Slot")
        self.rollback_btn.setEnabled(False)
        self.rollback_btn.clicked.connect(self._rollback_selected)
        actions.addWidget(self.rollback_btn)

        self.prune_btn = QPushButton("Prune Idle Old Slots")
        self.prune_btn.setEnabled(False)
        self.prune_btn.clicked.connect(self._prune_selected)
        actions.addWidget(self.prune_btn)
        actions.addStretch(1)
        root.addLayout(actions)

        self.vm.targets_changed.connect(self._on_targets_changed)
        self.vm.check_completed.connect(self._on_check_completed)
        self.vm.proposal_ready.connect(self._on_proposal_ready)
        self.vm.update_applied.connect(self._on_update_applied)

        self.apply_theme(tokens)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        sz = QSize(15, 15)
        self.check_all_btn.setIcon(make_svg_icon("refresh", tokens.accent_text))
        self.check_all_btn.setIconSize(sz)
        self.force_check_btn.setIcon(make_svg_icon("refresh", tokens.text_secondary))
        self.force_check_btn.setIconSize(sz)
        self.review_update_btn.setIcon(make_svg_icon("download", tokens.accent_text))
        self.review_update_btn.setIconSize(sz)
        self.rollback_btn.setIcon(make_svg_icon("rollback", tokens.text_secondary))
        self.rollback_btn.setIconSize(sz)
        self.prune_btn.setIcon(make_svg_icon("trash", tokens.text_secondary))
        self.prune_btn.setIconSize(sz)

    def _on_targets_changed(self, rows: list[UpdateTargetRow]) -> None:
        self._rows = rows
        self._render_table()

    def _render_table(self) -> None:
        self.table.setRowCount(len(self._rows))
        for idx, row in enumerate(self._rows):
            chk = self.vm.get_last_check(row.target_type, row.target_id)
            self.table.setItem(idx, 0, QTableWidgetItem(row.target_type.upper()))
            self.table.setItem(idx, 1, QTableWidgetItem(row.target_id))
            self.table.setItem(idx, 2, QTableWidgetItem(row.current_version or "-"))
            self.table.setItem(idx, 3, QTableWidgetItem(chk.latest_version if chk and chk.latest_version else "-"))
            status_text = chk.status.upper() if chk else ("NOT CHECKED" if row.github_repo else "NO REPO")
            self.table.setItem(idx, 4, QTableWidgetItem(status_text))
            cs_text = (
                "Verified source" if (chk and chk.has_checksum_source) else ("None" if chk else "-")
            )
            self.table.setItem(idx, 5, QTableWidgetItem(cs_text))
            self.table.setItem(idx, 6, QTableWidgetItem(row.github_repo or "-"))
        self._on_selection_changed()

    def _on_check_completed(self, _res: UpdateCheckResult) -> None:
        self._render_table()

    def _selected_target(self) -> tuple[UpdateTargetType, str] | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        r = rows[0].row()
        if 0 <= r < len(self._rows):
            item = self._rows[r]
            return item.target_type, item.target_id
        return None

    def _on_selection_changed(self) -> None:
        sel = self._selected_target()
        has_sel = sel is not None
        self.force_check_btn.setEnabled(has_sel)
        self.rollback_btn.setEnabled(has_sel)
        self.prune_btn.setEnabled(has_sel)
        can_update = False
        if sel is not None:
            chk = self.vm.get_last_check(*sel)
            can_update = bool(chk and chk.status == "update_available" and chk.asset is not None)
        self.review_update_btn.setEnabled(can_update)

    def _force_check_selected(self) -> None:
        sel = self._selected_target()
        if sel:
            self.vm.check_target(sel[0], sel[1], force=True)

    def _review_and_stage_selected(self) -> None:
        sel = self._selected_target()
        if not sel:
            return
        chk = self.vm.get_last_check(*sel)
        if chk is None:
            return
        dlg = DownloadConsentDialog(
            chk,
            self._tokens,
            require_sha256=self.vm.broker.settings.require_sha256_for_updates,
            parent=self,
        )
        if dlg.exec() == DownloadConsentDialog.DialogCode.Accepted:
            self.vm.stage_update(
                chk,
                download_consent=True,
                allow_unverified_checksum=dlg.allow_unverified_checksum,
            )

    def _on_proposal_ready(self, proposal: StagedUpdateProposal) -> None:
        dlg = ConsentUpdateDialog(proposal, self._tokens, parent=self)
        if dlg.exec() == ConsentUpdateDialog.DialogCode.Accepted:
            self.vm.apply_update(proposal, dlg.build_consent())
        else:
            self.vm.discard_proposal(proposal)

    def _on_update_applied(self, res: UpdateApplyResult) -> None:
        if res.warnings:
            QMessageBox.warning(
                self,
                "Update Completed with Notes",
                "\n".join(res.warnings),
            )

    def _rollback_selected(self) -> None:
        sel = self._selected_target()
        if not sel:
            return
        ans = QMessageBox.question(
            self,
            "Confirm Rollback",
            f"Roll back {sel[0]}:{sel[1]} to its previous preserved release slot?",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.vm.rollback_target(sel[0], sel[1])

    def _prune_selected(self) -> None:
        sel = self._selected_target()
        if sel:
            self.vm.prune_target(sel[0], sel[1])

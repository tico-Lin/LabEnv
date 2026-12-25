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
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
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
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.vm = vm
        self._tokens = tokens
        self._i18n = coerce_i18n(i18n)
        self._rows: list[UpdateTargetRow] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        top = QHBoxLayout()
        self.title_lbl = QLabel()
        self.title_lbl.setObjectName("PageTitle")
        top.addWidget(self.title_lbl)
        top.addStretch(1)

        self.check_all_btn = QPushButton()
        self.check_all_btn.setObjectName("PrimaryButton")
        self.check_all_btn.clicked.connect(lambda: self.vm.check_all(force=False))
        top.addWidget(self.check_all_btn)

        self.force_check_btn = QPushButton()
        self.force_check_btn.setEnabled(False)
        self.force_check_btn.clicked.connect(self._force_check_selected)
        top.addWidget(self.force_check_btn)
        root.addLayout(top)

        self.hint_lbl = QLabel()
        self.hint_lbl.setObjectName("MutedLabel")
        self.hint_lbl.setWordWrap(True)
        root.addWidget(self.hint_lbl)

        self.table = QTableWidget(0, 7)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        root.addWidget(self.table, 1)

        actions = QHBoxLayout()
        self.review_update_btn = QPushButton()
        self.review_update_btn.setObjectName("PrimaryButton")
        self.review_update_btn.setEnabled(False)
        self.review_update_btn.clicked.connect(self._review_and_stage_selected)
        actions.addWidget(self.review_update_btn)

        self.rollback_btn = QPushButton()
        self.rollback_btn.setEnabled(False)
        self.rollback_btn.clicked.connect(self._rollback_selected)
        actions.addWidget(self.rollback_btn)

        self.prune_btn = QPushButton()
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
        self.retranslate_ui()

    def _t(self, key: str, **kwargs: object) -> str:
        return self._i18n.t(key, **kwargs)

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

    def set_advanced_mode(self, enabled: bool) -> None:
        self.rollback_btn.setVisible(enabled)
        self.prune_btn.setVisible(enabled)
        self.force_check_btn.setVisible(enabled)

    def retranslate_ui(self) -> None:
        self.title_lbl.setText(self._t("updates.title"))
        self.check_all_btn.setText(self._t("updates.check_all_btn"))
        self.force_check_btn.setText(self._t("updates.force_check_btn"))
        self.hint_lbl.setText(self._t("updates.workflow_hint"))
        self.table.setHorizontalHeaderLabels(
            [
                self._t("updates.col.tier"),
                self._t("updates.col.target_id"),
                self._t("updates.col.current"),
                self._t("updates.col.latest"),
                self._t("updates.col.status"),
                self._t("updates.col.checksum"),
                self._t("updates.col.repo"),
            ]
        )
        self.review_update_btn.setText(self._t("updates.review_btn"))
        self.rollback_btn.setText(self._t("updates.rollback_btn"))
        self.prune_btn.setText(self._t("updates.prune_btn"))
        self._render_table()

    def _on_targets_changed(self, rows: list[UpdateTargetRow]) -> None:
        self._rows = rows
        self._render_table()

    def _render_table(self) -> None:
        prev_sel = self._selected_target()
        self.table.setRowCount(len(self._rows))
        reselect_row = -1
        for idx, row in enumerate(self._rows):
            chk = self.vm.get_last_check(row.target_type, row.target_id)
            self.table.setItem(idx, 0, QTableWidgetItem(self._t(f"target_type.{row.target_type}")))
            self.table.setItem(idx, 1, QTableWidgetItem(row.target_id))
            self.table.setItem(idx, 2, QTableWidgetItem(row.current_version or "-"))
            self.table.setItem(idx, 3, QTableWidgetItem(chk.latest_version if chk and chk.latest_version else "-"))
            status_key = (
                f"update_status.{chk.status}"
                if chk
                else ("update_status.not_checked" if row.github_repo else "update_status.no_repo")
            )
            self.table.setItem(idx, 4, QTableWidgetItem(self._t(status_key)))
            cs_text = (
                self._t("updates.checksum_verified_source")
                if (chk and chk.has_checksum_source)
                else (self._t("updates.checksum_none") if chk else "-")
            )
            self.table.setItem(idx, 5, QTableWidgetItem(cs_text))
            self.table.setItem(idx, 6, QTableWidgetItem(row.github_repo or "-"))
            if prev_sel and (row.target_type, row.target_id) == prev_sel:
                reselect_row = idx
        if reselect_row >= 0:
            self.table.selectRow(reselect_row)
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
            i18n=self._i18n,
            parent=self,
        )
        if dlg.exec() == DownloadConsentDialog.DialogCode.Accepted:
            self.vm.stage_update(
                chk,
                download_consent=True,
                allow_unverified_checksum=dlg.allow_unverified_checksum,
            )

    def _on_proposal_ready(self, proposal: StagedUpdateProposal) -> None:
        dlg = ConsentUpdateDialog(proposal, self._tokens, i18n=self._i18n, parent=self)
        if dlg.exec() == ConsentUpdateDialog.DialogCode.Accepted:
            self.vm.apply_update(proposal, dlg.build_consent())
        else:
            self.vm.discard_proposal(proposal)

    def _on_update_applied(self, res: UpdateApplyResult) -> None:
        if res.warnings:
            QMessageBox.warning(
                self,
                self._t("updates.warnings_title"),
                "\n".join(res.warnings),
            )

    def _rollback_selected(self) -> None:
        sel = self._selected_target()
        if not sel:
            return
        ans = QMessageBox.question(
            self,
            self._t("updates.rollback_title"),
            self._t(
                "updates.rollback_body",
                target_type=self._t(f"target_type.{sel[0]}"),
                target_id=sel[1],
            ),
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.vm.rollback_target(sel[0], sel[1])

    def _prune_selected(self) -> None:
        sel = self._selected_target()
        if sel:
            self.vm.prune_target(sel[0], sel[1])

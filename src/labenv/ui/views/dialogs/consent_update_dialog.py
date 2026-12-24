"""Mandatory GitHub Update Consent dialogs (Pre-Download + Staged Verify & Dep Pre-Check)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from labenv.core.models import StagedUpdateProposal, UpdateCheckResult, UpdateConsent
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens


class DownloadConsentDialog(QDialog):
    """Gate 1: Shows changelog & version summary and asks explicit consent BEFORE downloading."""

    def __init__(
        self,
        check: UpdateCheckResult,
        tokens: ThemeTokens,
        *,
        require_sha256: bool = True,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        t = coerce_i18n(i18n).t
        self.setWindowTitle(t("dialog.download.title", target_id=check.target_id))
        self.setMinimumSize(540, 380)
        self._check = check
        self._require_sha256 = require_sha256

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        header = QLabel(
            t(
                "dialog.download.header",
                target_type=t(f"target_type.{check.target_type}"),
                target_id=check.target_id,
                current=check.current_version or t("dialog.download.unversioned"),
                latest=check.latest_version or "-",
            )
        )
        header.setObjectName("SectionTitle")
        layout.addWidget(header)

        asset_name = check.asset.name if check.asset else t("dialog.download.no_asset")
        checksum_status = (
            t("dialog.download.checksum_ok")
            if check.has_checksum_source
            else t("dialog.download.checksum_missing")
        )
        meta_lbl = QLabel(t("dialog.download.meta", asset=asset_name, integrity=checksum_status))
        meta_lbl.setObjectName("MutedLabel")
        layout.addWidget(meta_lbl)

        notes_lbl = QLabel(t("dialog.download.notes_header"))
        notes_lbl.setObjectName("SectionTitle")
        layout.addWidget(notes_lbl)

        self.notes_view = QPlainTextEdit()
        self.notes_view.setReadOnly(True)
        self.notes_view.setPlainText(check.release_notes or t("dialog.download.no_notes"))
        layout.addWidget(self.notes_view, 1)

        self.unverified_check = QCheckBox(t("dialog.download.unverified_check"))
        self.unverified_check.setVisible(not check.has_checksum_source and require_sha256)
        self.unverified_check.toggled.connect(self._update_button_state)
        layout.addWidget(self.unverified_check)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton(t("common.cancel"))
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        self.download_btn = QPushButton(t("dialog.download.ok_btn"))
        self.download_btn.setObjectName("PrimaryButton")
        self.download_btn.setIcon(make_svg_icon("download", tokens.accent_text))
        self.download_btn.clicked.connect(self.accept)
        btns.addWidget(self.download_btn)
        layout.addLayout(btns)

        self._update_button_state()

    @property
    def allow_unverified_checksum(self) -> bool:
        return self.unverified_check.isChecked()

    def _update_button_state(self) -> None:
        if self._check.asset is None:
            self.download_btn.setEnabled(False)
            return
        if not self._check.has_checksum_source and self._require_sha256:
            self.download_btn.setEnabled(self.unverified_check.isChecked())
        else:
            self.download_btn.setEnabled(True)


class ConsentUpdateDialog(QDialog):
    """Gate 2: Final review of SHA-256 verification + Stage 3.1 dependency pre-check before apply."""

    def __init__(
        self,
        proposal: StagedUpdateProposal,
        tokens: ThemeTokens,
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        t = coerce_i18n(i18n).t
        self.setWindowTitle(t("dialog.consent.title", target_id=proposal.target_id))
        self.setMinimumSize(620, 480)
        self.proposal = proposal

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Header & SHA-256 Integrity Banner
        banner = QFrame()
        banner.setObjectName("AlertBanner")
        if proposal.has_dependency_conflict:
            level = "danger"
            icon_name, icon_color = "alert", tokens.danger
            summary = t(
                "dialog.consent.conflict_summary",
                target_id=proposal.target_id,
                current=proposal.current_version or "-",
                new_version=proposal.new_version,
            )
        elif proposal.sha256_verified:
            level = "success"
            icon_name, icon_color = "shield", tokens.success
            summary = t(
                "dialog.consent.verified_summary",
                asset=proposal.asset_name,
                digest=proposal.sha256_hex[:24],
                current=proposal.current_version or "-",
                new_version=proposal.new_version,
            )
        else:
            level = "warning"
            icon_name, icon_color = "alert", tokens.warning
            summary = t(
                "dialog.consent.unverified_summary",
                asset=proposal.asset_name,
                digest=proposal.sha256_hex[:24],
            )

        banner.setProperty("level", level)
        b_lay = QHBoxLayout(banner)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(make_svg_icon(icon_name, icon_color).pixmap(22, 22))
        b_lay.addWidget(icon_lbl)
        summary_lbl = QLabel(summary)
        summary_lbl.setWordWrap(True)
        b_lay.addWidget(summary_lbl, 1)
        layout.addWidget(banner)

        # Changelog preview
        notes_lbl = QLabel(t("dialog.consent.notes_header"))
        notes_lbl.setObjectName("SectionTitle")
        layout.addWidget(notes_lbl)

        self.notes_view = QPlainTextEdit()
        self.notes_view.setReadOnly(True)
        self.notes_view.setPlainText(proposal.release_notes or t("dialog.download.no_notes"))
        self.notes_view.setMaximumHeight(110)
        layout.addWidget(self.notes_view)

        # Stage 3.1 Linked Dependency Pre-Check Section
        dep_lbl = QLabel(t("dialog.consent.dep_header"))
        dep_lbl.setObjectName("SectionTitle")
        layout.addWidget(dep_lbl)

        self.conflict_view = QPlainTextEdit()
        self.conflict_view.setReadOnly(True)
        self.conflict_view.setVisible(proposal.has_dependency_conflict)
        if proposal.dependency_conflict_report:
            self.conflict_view.setPlainText(proposal.dependency_conflict_report)
        layout.addWidget(self.conflict_view)

        changes = proposal.dependency_plan.changes if proposal.dependency_plan else ()
        self.dep_table = QTableWidget(len(changes), 4)
        self.dep_table.setHorizontalHeaderLabels(
            [
                t("dialog.consent.col.package"),
                t("dialog.consent.col.action"),
                t("dialog.consent.col.current"),
                t("dialog.consent.col.new"),
            ]
        )
        self.dep_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.dep_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.dep_table.setAlternatingRowColors(True)
        self.dep_table.setVisible(not proposal.has_dependency_conflict and len(changes) > 0)
        for i, ch in enumerate(changes):
            self.dep_table.setItem(i, 0, QTableWidgetItem(ch.name))
            self.dep_table.setItem(i, 1, QTableWidgetItem(t(f"action.{ch.action}")))
            self.dep_table.setItem(i, 2, QTableWidgetItem(ch.old_version or "-"))
            self.dep_table.setItem(i, 3, QTableWidgetItem(ch.new_version or "-"))
        layout.addWidget(self.dep_table, 1)

        self.no_dep_label = QLabel(t("dialog.consent.no_deps"))
        self.no_dep_label.setObjectName("MutedLabel")
        self.no_dep_label.setVisible(
            not proposal.has_dependency_conflict and len(changes) == 0
        )
        layout.addWidget(self.no_dep_label)

        # Explicit consent checkboxes
        self.dep_change_check = QCheckBox(t("dialog.consent.dep_change_check"))
        self.dep_change_check.setVisible(
            not proposal.has_dependency_conflict and proposal.has_dependency_changes
        )
        self.dep_change_check.toggled.connect(self._update_apply_enabled)
        layout.addWidget(self.dep_change_check)

        self.dep_drift_check = QCheckBox(t("dialog.consent.dep_drift_check"))
        self.dep_drift_check.setVisible(
            not proposal.has_dependency_conflict and proposal.has_dependency_drift
        )
        self.dep_drift_check.toggled.connect(self._update_apply_enabled)
        layout.addWidget(self.dep_drift_check)

        self.unverified_check = QCheckBox(t("dialog.consent.unverified_check"))
        self.unverified_check.setVisible(not proposal.sha256_verified)
        self.unverified_check.toggled.connect(self._update_apply_enabled)
        layout.addWidget(self.unverified_check)

        note = QLabel(t("dialog.consent.rollback_note"))
        note.setObjectName("MutedLabel")
        note.setWordWrap(True)
        layout.addWidget(note)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.discard_btn = QPushButton(t("dialog.consent.decline_btn"))
        self.discard_btn.clicked.connect(self.reject)
        btns.addWidget(self.discard_btn)

        self.apply_btn = QPushButton(t("dialog.consent.apply_btn"))
        self.apply_btn.setObjectName("PrimaryButton")
        self.apply_btn.setIcon(make_svg_icon("check", tokens.accent_text))
        self.apply_btn.clicked.connect(self.accept)
        btns.addWidget(self.apply_btn)
        layout.addLayout(btns)

        self._update_apply_enabled()

    def _update_apply_enabled(self) -> None:
        if self.proposal.has_dependency_conflict:
            self.apply_btn.setEnabled(False)
            return
        if self.proposal.has_dependency_changes and not self.dep_change_check.isChecked():
            self.apply_btn.setEnabled(False)
            return
        if self.proposal.has_dependency_drift and not self.dep_drift_check.isChecked():
            self.apply_btn.setEnabled(False)
            return
        if not self.proposal.sha256_verified and not self.unverified_check.isChecked():
            self.apply_btn.setEnabled(False)
            return
        self.apply_btn.setEnabled(True)

    def build_consent(self) -> UpdateConsent:
        return UpdateConsent(
            tx_id=self.proposal.tx_id,
            approved=True,
            approve_dependency_changes=self.dep_change_check.isChecked()
            or not self.proposal.has_dependency_changes,
            approve_dependency_drift=self.dep_drift_check.isChecked()
            or not self.proposal.has_dependency_drift,
            allow_unverified_checksum=self.unverified_check.isChecked(),
        )

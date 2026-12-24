"""Blocking Dependency Conflict and Version Drift Confirmation dialogs."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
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

from labenv.core.errors import DependencyConflictError
from labenv.core.models import DependencyPlan
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens


class ConflictDialog(QDialog):
    """Presents a hard-blocked dependency conflict with owner provenance and solver output."""

    def __init__(
        self,
        error: DependencyConflictError,
        report_text: str,
        tokens: ThemeTokens,
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        t = coerce_i18n(i18n).t
        self.setWindowTitle(t("dialog.conflict.title"))
        self.setMinimumSize(620, 440)
        self.isolate_env_requested = False

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        banner = QFrame()
        banner.setObjectName("AlertBanner")
        banner.setProperty("level", "danger")
        b_lay = QHBoxLayout(banner)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(make_svg_icon("alert", tokens.danger).pixmap(22, 22))
        b_lay.addWidget(icon_lbl)
        title = QLabel(t("dialog.conflict.banner", env_id=error.env_id))
        title.setWordWrap(True)
        b_lay.addWidget(title, 1)
        layout.addWidget(banner)

        # Provenance table of active + incoming claims
        claims_lbl = QLabel(t("dialog.conflict.claims_header"))
        claims_lbl.setObjectName("SectionTitle")
        layout.addWidget(claims_lbl)

        self.claims_table = QTableWidget(len(error.joint_claims), 3)
        self.claims_table.setHorizontalHeaderLabels(
            [
                t("dialog.conflict.col.package"),
                t("dialog.conflict.col.owner"),
                t("dialog.conflict.col.specifier"),
            ]
        )
        self.claims_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.claims_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.claims_table.setAlternatingRowColors(True)

        for row_idx, claim in enumerate(error.joint_claims):
            self.claims_table.setItem(row_idx, 0, QTableWidgetItem(claim.normalized_name))
            self.claims_table.setItem(
                row_idx, 1, QTableWidgetItem(f"{claim.owner_type}:{claim.owner_id}")
            )
            self.claims_table.setItem(row_idx, 2, QTableWidgetItem(claim.specifier))
        layout.addWidget(self.claims_table, 1)

        diag_lbl = QLabel(t("dialog.conflict.diag_header"))
        diag_lbl.setObjectName("SectionTitle")
        layout.addWidget(diag_lbl)

        self.diag_edit = QPlainTextEdit()
        self.diag_edit.setReadOnly(True)
        self.diag_edit.setPlainText(report_text or error.solver_output or str(error))
        self.diag_edit.setMaximumHeight(140)
        layout.addWidget(self.diag_edit)

        btns = QHBoxLayout()
        self.isolate_btn = QPushButton(t("dialog.conflict.isolate_btn"))
        self.isolate_btn.setIcon(make_svg_icon("layers", tokens.accent))
        self.isolate_btn.clicked.connect(self._request_isolate)
        btns.addWidget(self.isolate_btn)
        btns.addStretch(1)

        close_btn = QPushButton(t("common.close"))
        close_btn.setObjectName("PrimaryButton")
        close_btn.clicked.connect(self.reject)
        btns.addWidget(close_btn)
        layout.addLayout(btns)

    def _request_isolate(self) -> None:
        self.isolate_env_requested = True
        self.accept()


class VersionDriftDialog(QDialog):
    """Explicit confirmation gate before upgrading/downgrading existing packages in a venv."""

    def __init__(
        self,
        plan: DependencyPlan,
        tokens: ThemeTokens,
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        t = coerce_i18n(i18n).t
        self.setWindowTitle(t("dialog.drift.title"))
        self.setMinimumSize(560, 360)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        banner = QFrame()
        banner.setObjectName("AlertBanner")
        banner.setProperty("level", "warning")
        b_lay = QHBoxLayout(banner)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(make_svg_icon("shield", tokens.warning).pixmap(22, 22))
        b_lay.addWidget(icon_lbl)
        msg = QLabel(t("dialog.drift.banner", env_id=plan.env_id))
        msg.setWordWrap(True)
        b_lay.addWidget(msg, 1)
        layout.addWidget(banner)

        self.diff_table = QTableWidget(len(plan.changes), 4)
        self.diff_table.setHorizontalHeaderLabels(
            [
                t("dialog.drift.col.package"),
                t("dialog.drift.col.action"),
                t("dialog.drift.col.current"),
                t("dialog.drift.col.target"),
            ]
        )
        self.diff_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.diff_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.diff_table.setAlternatingRowColors(True)

        for idx, ch in enumerate(plan.changes):
            self.diff_table.setItem(idx, 0, QTableWidgetItem(ch.name))
            self.diff_table.setItem(idx, 1, QTableWidgetItem(t(f"action.{ch.action}")))
            self.diff_table.setItem(idx, 2, QTableWidgetItem(ch.old_version or "-"))
            self.diff_table.setItem(idx, 3, QTableWidgetItem(ch.new_version or "-"))
        layout.addWidget(self.diff_table, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton(t("common.cancel"))
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        self.approve_btn = QPushButton(t("dialog.drift.approve_btn"))
        self.approve_btn.setObjectName("PrimaryButton")
        self.approve_btn.clicked.connect(self.accept)
        btns.addWidget(self.approve_btn)
        layout.addLayout(btns)

"""Shared system Python package panel (checkable 3-column table + one-shot admin actions)."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from labenv.core.elevated import (
    is_protected_core_package, run_elevated_package_action, run_system_package_batch_uninstall,
)
from labenv.core.models import InstalledPackage
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.views.dialogs.elevated_pkg_dialog import ElevatedErrorDialog, ElevatedPackageDialog


class SystemPackagePanel(QWidget):
    """Reusable panel for inspecting and managing Global/User-site Python packages."""

    status_message, error_occurred, packages_changed = Signal(str), Signal(str), Signal()

    def __init__(self, broker, task_runner, tokens: ThemeTokens, *, i18n: LanguageManager | I18nCatalog | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._broker, self._tasks, self._tokens, self._i18n = broker, task_runner, tokens, coerce_i18n(i18n)
        self._python_path: Path | None = None
        self._manageable = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        hdr = QHBoxLayout()
        self.target_lbl = QLabel()
        self.target_lbl.setObjectName("MutedLabel")
        self.elevated_btn = QPushButton()
        self.elevated_btn.setEnabled(False)
        self.elevated_btn.clicked.connect(self.open_elevated_dialog)
        hdr.addWidget(self.target_lbl, 1)
        hdr.addWidget(self.elevated_btn)
        lay.addLayout(hdr)

        self.batch_bar = QWidget()
        b_lay = QHBoxLayout(self.batch_bar)
        b_lay.setContentsMargins(0, 0, 0, 0)
        self.select_third_party_btn, self.clear_sel_btn = QPushButton(), QPushButton()
        self.batch_remove_btn = QPushButton()
        self.batch_remove_btn.setObjectName("DangerButton")
        self.batch_remove_btn.setEnabled(False)
        self.select_third_party_btn.clicked.connect(self.select_third_party_packages)
        self.clear_sel_btn.clicked.connect(self.clear_selection)
        self.batch_remove_btn.clicked.connect(self.open_batch_remove_dialog)
        b_lay.addWidget(self.select_third_party_btn)
        b_lay.addWidget(self.clear_sel_btn)
        b_lay.addStretch(1)
        b_lay.addWidget(self.batch_remove_btn)
        lay.addWidget(self.batch_bar)

        self.pkg_table = QTableWidget(0, 3)
        self.pkg_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.pkg_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.pkg_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.pkg_table.setAlternatingRowColors(True)
        self.pkg_table.itemChanged.connect(lambda _it: self._update_batch_state())
        lay.addWidget(self.pkg_table, 1)
        self.apply_theme(tokens)
        self.retranslate_ui()

    def _t(self, key: str, **kw: object) -> str:
        return self._i18n.t(key, **kw)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        for btn, color in ((self.elevated_btn, tokens.warning), (self.batch_remove_btn, tokens.danger)):
            btn.setIcon(make_svg_icon("shield", color))
            btn.setIconSize(QSize(15, 15))

    def retranslate_ui(self) -> None:
        self.elevated_btn.setText(self._t("elevated.btn"))
        self.select_third_party_btn.setText(self._t("elevated.select_3p_btn"))
        self.clear_sel_btn.setText(self._t("elevated.clear_sel_btn"))
        self.pkg_table.setHorizontalHeaderLabels([self._t("envs.host_col.name"), self._t("envs.host_col.version"), self._t("envs.host_col.scope")])
        if self._python_path is None:
            self.target_lbl.setText(self._t("sys_panel.select_hint"))
        self._retranslate_scopes()
        self._update_batch_state()

    def set_target(self, python_path: Path | None, *, label: str = "", manageable: bool = True) -> None:
        self._python_path = python_path
        self._manageable = bool(python_path is not None and manageable)
        self.target_lbl.setText(label or (str(python_path) if python_path else self._t("sys_panel.select_hint")))
        self.target_lbl.setToolTip(str(python_path) if python_path else "")
        self.elevated_btn.setEnabled(self._manageable)
        self.batch_bar.setVisible(self._manageable)
        self._update_batch_state()

    def set_packages(self, pkgs: Sequence[InstalledPackage | dict]) -> None:
        self.pkg_table.blockSignals(True)
        self.pkg_table.setRowCount(len(pkgs))
        for row, pkg in enumerate(pkgs):
            name, ver, scope = (
                (str(pkg.get("name", "")), str(pkg.get("version", "")), str(pkg.get("scope") or "global"))
                if isinstance(pkg, dict) else (pkg.name, pkg.version, pkg.scope or "global")
            )
            item = QTableWidgetItem(name)
            flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            if self._manageable:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
                item.setCheckState(Qt.CheckState.Unchecked)
            item.setFlags(flags)
            item.setData(Qt.ItemDataRole.UserRole, scope)
            item.setToolTip(name)
            self.pkg_table.setItem(row, 0, item)
            self.pkg_table.setItem(row, 1, QTableWidgetItem(ver))
            self.pkg_table.setItem(row, 2, QTableWidgetItem(self._scope_label(scope)))
        self.pkg_table.blockSignals(False)
        self._update_batch_state()

    def _scope_label(self, scope: str) -> str:
        return self._t("pkg.scope.user_site" if scope == "user_site" else "pkg.scope.global")

    def _retranslate_scopes(self) -> None:
        self.pkg_table.blockSignals(True)
        for row in range(self.pkg_table.rowCount()):
            if (it := self.pkg_table.item(row, 0)) is not None:
                self.pkg_table.setItem(row, 2, QTableWidgetItem(self._scope_label(str(it.data(Qt.ItemDataRole.UserRole) or "global"))))
        self.pkg_table.blockSignals(False)

    def checked_packages(self) -> list[tuple[str, str]]:
        return [
            (it.text(), str(it.data(Qt.ItemDataRole.UserRole) or "global"))
            for row in range(self.pkg_table.rowCount())
            if (it := self.pkg_table.item(row, 0)) is not None and it.checkState() == Qt.CheckState.Checked
        ]

    def _update_batch_state(self) -> None:
        count = len(self.checked_packages())
        self.batch_remove_btn.setText(self._t("elevated.batch_remove_btn", count=count))
        self.batch_remove_btn.setEnabled(self._manageable and count > 0)
        self.select_third_party_btn.setEnabled(self._manageable and self.pkg_table.rowCount() > 0)
        self.clear_sel_btn.setEnabled(self._manageable and count > 0)

    def _set_checks(self, only_third_party: bool | None) -> None:
        self.pkg_table.blockSignals(True)
        for row in range(self.pkg_table.rowCount()):
            if (it := self.pkg_table.item(row, 0)) is not None:
                checked = False if only_third_party is None else not is_protected_core_package(it.text())
                it.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self.pkg_table.blockSignals(False)
        self._update_batch_state()

    def select_third_party_packages(self) -> None:
        self._set_checks(True)

    def clear_selection(self) -> None:
        self._set_checks(None)

    def _handle_result(self, res, success_msg: str) -> None:
        if res.cancelled:
            self.status_message.emit(self._t("elevated.cancelled"))
        elif res.succeeded:
            self.status_message.emit(success_msg)
            self.packages_changed.emit()
        else:
            self.error_occurred.emit(self._t("elevated.failed", message=res.message))
            ElevatedErrorDialog(res, self._tokens, i18n=self._i18n, parent=self).exec()

    def _run_dialog(self, dlg: ElevatedPackageDialog, worker_fn, ok_msg_fn) -> None:
        if dlg.exec() != ElevatedPackageDialog.DialogCode.Accepted:
            return
        req = dlg.build_request()
        self._tasks.submit(
            self._t("elevated.title"), lambda _ctx: worker_fn(req),
            on_success=lambda res: self._handle_result(res, ok_msg_fn(req)),
            on_error=lambda e: self.error_occurred.emit(str(e)),
        )

    def open_batch_remove_dialog(self) -> None:
        if not self._manageable or self._python_path is None or not (checked := self.checked_packages()):
            return
        dlg = ElevatedPackageDialog(self._python_path, self._tokens, initial_action="uninstall", batch_packages=checked, i18n=self._i18n, parent=self)
        self._run_dialog(dlg, lambda r: run_system_package_batch_uninstall(self._broker.uv.uv_binary, r.python_path, global_packages=r.global_packages, user_site_packages=r.user_site_packages, allow_break_system_packages=r.allow_break_system_packages, allow_protected_packages=r.allow_protected_packages, offline=bool(self._broker.settings.offline_mode)), lambda r: self._t("elevated.batch_removed", count=len(r.packages)))

    def open_elevated_dialog(self) -> None:
        if not self._manageable or self._python_path is None:
            return
        rows = self.pkg_table.selectionModel().selectedRows()
        sel = self.pkg_table.item(rows[0].row(), 0).text() if rows and self.pkg_table.item(rows[0].row(), 0) else ""
        dlg = ElevatedPackageDialog(self._python_path, self._tokens, initial_package=sel, i18n=self._i18n, parent=self)
        self._run_dialog(dlg, lambda r: run_elevated_package_action(self._broker.uv.uv_binary, r.python_path, r.action, r.packages, allow_break_system_packages=r.allow_break_system_packages, allow_protected_packages=r.allow_protected_packages, offline=bool(self._broker.settings.offline_mode)), lambda r: self._t("elevated.succeeded", action=r.action, packages=", ".join(r.packages)))

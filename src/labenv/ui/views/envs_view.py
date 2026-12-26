"""Centralized Virtual Environments and 3-Tier Package Governance view."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from labenv.core.elevated import (
    is_protected_core_package,
    run_elevated_package_action,
    run_system_package_batch_uninstall,
)
from labenv.core.errors import (
    DependencyConflictError,
    EnvNotFoundError,
    VersionDriftConfirmationRequired,
)
from labenv.core.models import (
    AppRequirementStatus,
    EnvRecord,
    HostPythonInfo,
    InstalledPackage,
)
from labenv.core.validators import validate_kebab_id
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.viewmodels.envs_vm import EnvsViewModel
from labenv.ui.views.dialogs.conflict_dialog import ConflictDialog, VersionDriftDialog
from labenv.ui.views.dialogs.elevated_pkg_dialog import (
    ElevatedErrorDialog,
    ElevatedPackageDialog,
)
from labenv.ui.views.dialogs.merge_envs_dialog import MergeEnvsDialog
from labenv.ui.views.dialogs.remove_env_dialog import RemoveEnvDialog
from labenv.ui.views.dialogs.scan_dialog import ScanDialog


class _CreateEnvDialog(QDialog):
    def __init__(
        self,
        default_python: str,
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._i18n = coerce_i18n(i18n)
        self.setWindowTitle(self._i18n.t("dialog.create_env.title"))
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)

        form = QFormLayout()
        self.id_edit = QLineEdit()
        self.id_edit.setPlaceholderText(self._i18n.t("dialog.create_env.env_id_placeholder"))
        self.id_edit.textChanged.connect(self._validate)
        form.addRow(self._i18n.t("dialog.create_env.env_id"), self.id_edit)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(self._i18n.t("dialog.create_env.display_name_placeholder"))
        form.addRow(self._i18n.t("dialog.create_env.display_name"), self.name_edit)

        self.python_edit = QLineEdit(default_python)
        form.addRow(self._i18n.t("dialog.create_env.python"), self.python_edit)
        lay.addLayout(form)

        self.hint = QLabel(self._i18n.t("dialog.create_env.hint"))
        self.hint.setObjectName("MutedLabel")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton(self._i18n.t("common.cancel"))
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)

        self.ok_btn = QPushButton(self._i18n.t("dialog.create_env.ok_create"))
        self.ok_btn.setObjectName("PrimaryButton")
        self.ok_btn.setEnabled(False)
        self.ok_btn.clicked.connect(self.accept)
        btns.addWidget(self.ok_btn)
        lay.addLayout(btns)

    def _validate(self) -> None:
        try:
            validate_kebab_id(self.id_edit.text(), field_name="env_id")
            self.ok_btn.setEnabled(True)
            self.hint.setText(self._i18n.t("dialog.create_env.valid_id"))
        except Exception as exc:
            self.ok_btn.setEnabled(False)
            self.hint.setText(str(exc))


class EnvsView(QWidget):
    """Manages centralized venvs and 3-tier package inspection (Venv / App Claims / Host)."""

    def __init__(
        self,
        vm: EnvsViewModel,
        tokens: ThemeTokens,
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.vm = vm
        self._tokens = tokens
        self._i18n = coerce_i18n(i18n)
        self._envs: list[EnvRecord] = []
        self._venv_pkgs: list[InstalledPackage] = []
        self._app_claims: list[AppRequirementStatus] = []
        self._host_pythons: list[HostPythonInfo] = []
        self._host_pkgs: list[InstalledPackage] = []
        self._scan_dialog: ScanDialog | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        # Header & controls
        top = QHBoxLayout()
        self.title_lbl = QLabel()
        self.title_lbl.setObjectName("PageTitle")
        top.addWidget(self.title_lbl)
        top.addStretch(1)

        self.create_btn = QPushButton()
        self.create_btn.setObjectName("PrimaryButton")
        self.create_btn.clicked.connect(self.open_create_env_dialog)
        top.addWidget(self.create_btn)

        self.adopt_btn = QPushButton()
        self.adopt_btn.clicked.connect(self._adopt_env_dialog)
        top.addWidget(self.adopt_btn)

        self.sync_btn = QPushButton()
        self.sync_btn.setEnabled(False)
        self.sync_btn.clicked.connect(self._sync_selected_env)
        top.addWidget(self.sync_btn)

        self.merge_btn = QPushButton()
        self.merge_btn.clicked.connect(self.open_merge_dialog)
        top.addWidget(self.merge_btn)

        self.remove_btn = QPushButton()
        self.remove_btn.setObjectName("DangerButton")
        self.remove_btn.setEnabled(False)
        self.remove_btn.clicked.connect(self.open_remove_env_dialog)
        top.addWidget(self.remove_btn)

        self.scan_btn = QPushButton()
        self.scan_btn.clicked.connect(self.open_scan_dialog)
        top.addWidget(self.scan_btn)

        self.refresh_btn = QPushButton()
        self.refresh_btn.clicked.connect(self.vm.refresh_envs)
        top.addWidget(self.refresh_btn)
        root.addLayout(top)

        # Managed Envs Table
        self.envs_table = QTableWidget(0, 5)
        self.envs_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.envs_table.horizontalHeader().setStretchLastSection(True)
        self.envs_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.envs_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.envs_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.envs_table.setAlternatingRowColors(True)
        self.envs_table.itemSelectionChanged.connect(self._on_env_selected)
        root.addWidget(self.envs_table, 2)

        # 3-Tier Package Inventory Tabs
        self.tabs = QTabWidget()

        # Tab 1: Managed Virtual Environment Packages
        tab_venv = QWidget()
        tv_lay = QVBoxLayout(tab_venv)
        self.venv_pkg_table = QTableWidget(0, 4)
        self.venv_pkg_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.venv_pkg_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.venv_pkg_table.setAlternatingRowColors(True)
        tv_lay.addWidget(self.venv_pkg_table)
        self.tabs.addTab(tab_venv, "")

        # Tab 2: Mounted App & Extension Claims
        tab_claims = QWidget()
        tc_lay = QVBoxLayout(tab_claims)
        claim_bar = QHBoxLayout()
        self.claim_inspect_lbl = QLabel()
        claim_bar.addWidget(self.claim_inspect_lbl)
        self.claim_app_combo = QComboBox()
        self.claim_app_combo.setMinimumWidth(200)
        claim_bar.addWidget(self.claim_app_combo)
        self.audit_app_btn = QPushButton()
        self.audit_app_btn.clicked.connect(self._audit_selected_app_claims)
        claim_bar.addWidget(self.audit_app_btn)
        claim_bar.addStretch(1)
        tc_lay.addLayout(claim_bar)

        self.claims_table = QTableWidget(0, 5)
        self.claims_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.claims_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.claims_table.setAlternatingRowColors(True)
        tc_lay.addWidget(self.claims_table)
        self.tabs.addTab(tab_claims, "")

        # Tab 3: Host / Global Python (One-Shot Elevated Action Only)
        tab_host = QWidget()
        th_lay = QVBoxLayout(tab_host)
        host_bar = QHBoxLayout()
        self.scan_host_btn = QPushButton()
        self.scan_host_btn.clicked.connect(self.vm.load_host_pythons)
        host_bar.addWidget(self.scan_host_btn)

        self.host_combo = QComboBox()
        self.host_combo.setMinimumWidth(280)
        self.host_combo.currentIndexChanged.connect(self._on_host_python_changed)
        host_bar.addWidget(self.host_combo, 1)

        self.host_elevated_btn = QPushButton()
        self.host_elevated_btn.setEnabled(False)
        self.host_elevated_btn.clicked.connect(self.open_host_elevated_dialog)
        host_bar.addWidget(self.host_elevated_btn)
        th_lay.addLayout(host_bar)

        host_batch_bar = QHBoxLayout()
        self.host_select_third_party_btn = QPushButton()
        self.host_select_third_party_btn.clicked.connect(self.select_host_third_party_packages)
        host_batch_bar.addWidget(self.host_select_third_party_btn)

        self.host_clear_sel_btn = QPushButton()
        self.host_clear_sel_btn.clicked.connect(self.clear_host_package_selection)
        host_batch_bar.addWidget(self.host_clear_sel_btn)

        host_batch_bar.addStretch(1)

        self.host_batch_remove_btn = QPushButton()
        self.host_batch_remove_btn.setEnabled(False)
        self.host_batch_remove_btn.clicked.connect(self.open_host_batch_remove_dialog)
        host_batch_bar.addWidget(self.host_batch_remove_btn)
        th_lay.addLayout(host_batch_bar)

        self.host_pkg_table = QTableWidget(0, 3)
        self.host_pkg_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.host_pkg_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.host_pkg_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.host_pkg_table.setAlternatingRowColors(True)
        self.host_pkg_table.itemChanged.connect(lambda _item: self._update_host_batch_state())
        th_lay.addWidget(self.host_pkg_table)
        self.tabs.addTab(tab_host, "")

        root.addWidget(self.tabs, 3)

        # Wire VM signals
        self.vm.envs_changed.connect(self._on_envs_changed)
        self.vm.env_packages_loaded.connect(self._on_env_packages_loaded)
        self.vm.app_claims_loaded.connect(self._on_app_claims_loaded)
        self.vm.host_pythons_loaded.connect(self._on_host_pythons_loaded)
        self.vm.host_packages_loaded.connect(self._on_host_packages_loaded)
        self.vm.conflict_detected.connect(self._on_conflict_detected)
        self.vm.drift_confirmation_needed.connect(self._on_drift_needed)

        self.apply_theme(tokens)
        self.retranslate_ui()

    def _t(self, key: str, **kwargs: object) -> str:
        return self._i18n.t(key, **kwargs)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        sz = QSize(15, 15)
        self.create_btn.setIcon(make_svg_icon("plus", tokens.accent_text))
        self.create_btn.setIconSize(sz)
        self.adopt_btn.setIcon(make_svg_icon("folder", tokens.text_secondary))
        self.adopt_btn.setIconSize(sz)
        self.sync_btn.setIcon(make_svg_icon("refresh", tokens.text_secondary))
        self.sync_btn.setIconSize(sz)
        self.merge_btn.setIcon(make_svg_icon("layers", tokens.text_secondary))
        self.merge_btn.setIconSize(sz)
        self.remove_btn.setIcon(make_svg_icon("trash", tokens.accent_text))
        self.remove_btn.setIconSize(sz)
        self.refresh_btn.setIcon(make_svg_icon("refresh", tokens.text_secondary))
        self.refresh_btn.setIconSize(sz)
        self.scan_btn.setIcon(make_svg_icon("layers", tokens.text_secondary))
        self.scan_btn.setIconSize(sz)
        self.host_elevated_btn.setIcon(make_svg_icon("shield", tokens.warning))
        self.host_elevated_btn.setIconSize(sz)
        self.host_batch_remove_btn.setIcon(make_svg_icon("shield", tokens.danger))
        self.host_batch_remove_btn.setIconSize(sz)
        if self._scan_dialog is not None:
            self._scan_dialog.apply_theme(tokens)

    def set_advanced_mode(self, enabled: bool) -> None:
        # Keep package tabs visible in Simple mode so users can inspect installed packages directly.
        self.tabs.setVisible(True)
        self.merge_btn.setVisible(enabled)
        self.envs_table.setColumnHidden(3, not enabled)

    def retranslate_ui(self) -> None:
        self.title_lbl.setText(self._t("envs.title"))
        self.create_btn.setText(self._t("envs.create_btn"))
        self.adopt_btn.setText(self._t("envs.adopt_btn"))
        self.sync_btn.setText(self._t("envs.sync_btn"))
        self.merge_btn.setText(self._t("envs.merge_btn"))
        self.remove_btn.setText(self._t("envs.remove_btn"))
        self.refresh_btn.setText(self._t("common.refresh"))
        self.scan_btn.setText(self._t("envs.scan_btn"))
        self.host_elevated_btn.setText(self._t("elevated.btn"))
        self.host_select_third_party_btn.setText(self._t("elevated.select_3p_btn"))
        self.host_clear_sel_btn.setText(self._t("elevated.clear_sel_btn"))
        if self._scan_dialog is not None:
            self._scan_dialog.retranslate_ui()
        self.envs_table.setHorizontalHeaderLabels(
            [
                self._t("envs.col.env_id"),
                self._t("envs.col.python"),
                self._t("envs.col.status"),
                self._t("envs.col.managed"),
                self._t("envs.col.path"),
            ]
        )
        self.tabs.setTabText(0, self._t("envs.tab.venv_pkgs"))
        self.tabs.setTabText(1, self._t("envs.tab.claims"))
        self.tabs.setTabText(2, self._t("envs.tab.host"))
        self.venv_pkg_table.setHorizontalHeaderLabels(
            [
                self._t("envs.pkg_col.name"),
                self._t("envs.pkg_col.version"),
                self._t("envs.pkg_col.role"),
                self._t("envs.pkg_col.claimed_by"),
            ]
        )
        self.claim_inspect_lbl.setText(self._t("envs.claims_inspect_label"))
        self.audit_app_btn.setText(self._t("envs.claims_audit_btn"))
        self.claims_table.setHorizontalHeaderLabels(
            [
                self._t("envs.claims_col.package"),
                self._t("envs.claims_col.specifier"),
                self._t("envs.claims_col.owner"),
                self._t("envs.claims_col.installed"),
                self._t("envs.claims_col.status"),
            ]
        )
        self.scan_host_btn.setText(self._t("envs.scan_host_btn"))
        self.host_pkg_table.setHorizontalHeaderLabels(
            [
                self._t("envs.host_col.name"),
                self._t("envs.host_col.version"),
                self._t("envs.host_col.scope"),
            ]
        )
        self._render_envs()
        self._render_env_packages()
        self._render_app_claims()
        self._render_host_combo()
        self._retranslate_host_scope_cells()
        self._update_host_batch_state()

    def refresh_app_selector(self) -> None:
        prev = self.claim_app_combo.currentData()
        self.claim_app_combo.clear()
        for app in self.vm.broker.registry.list_apps():
            self.claim_app_combo.addItem(f"{app.app_id} ({app.env_id})", app.app_id)
        if prev is not None:
            idx = self.claim_app_combo.findData(prev)
            if idx >= 0:
                self.claim_app_combo.setCurrentIndex(idx)

    def selected_env_id(self) -> str | None:
        rows = self.envs_table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.envs_table.item(rows[0].row(), 0)
        return item.text() if item else None

    def _on_envs_changed(self, envs: list[EnvRecord]) -> None:
        self._envs = envs
        self._render_envs()
        self.refresh_app_selector()

    def _render_envs(self) -> None:
        prev_env = self.selected_env_id()
        self.envs_table.setRowCount(len(self._envs))
        reselect_row = -1
        for row, env in enumerate(self._envs):
            self.envs_table.setItem(row, 0, QTableWidgetItem(env.env_id))
            self.envs_table.setItem(row, 1, QTableWidgetItem(env.python_version))
            self.envs_table.setItem(row, 2, QTableWidgetItem(self._t(f"env_status.{env.status}")))
            managed_key = "env.managed_centralized" if env.is_managed else "env.managed_adopted"
            self.envs_table.setItem(row, 3, QTableWidgetItem(self._t(managed_key)))
            self.envs_table.setItem(row, 4, QTableWidgetItem(str(env.venv_path)))
            if prev_env and env.env_id == prev_env:
                reselect_row = row
        if reselect_row >= 0:
            self.envs_table.selectRow(reselect_row)

    def _on_env_selected(self) -> None:
        env_id = self.selected_env_id()
        self.sync_btn.setEnabled(env_id is not None)
        self.remove_btn.setEnabled(env_id is not None)
        if env_id:
            self.vm.load_env_packages(env_id)

    def _on_env_packages_loaded(self, _env_id: str, pkgs: list[InstalledPackage]) -> None:
        self._venv_pkgs = pkgs
        self._render_env_packages()

    def _render_env_packages(self) -> None:
        self.venv_pkg_table.setRowCount(len(self._venv_pkgs))
        for row, pkg in enumerate(self._venv_pkgs):
            self.venv_pkg_table.setItem(row, 0, QTableWidgetItem(pkg.name))
            self.venv_pkg_table.setItem(row, 1, QTableWidgetItem(pkg.version))
            self.venv_pkg_table.setItem(row, 2, QTableWidgetItem(self._t(f"role.{pkg.role}")))
            self.venv_pkg_table.setItem(
                row, 3, QTableWidgetItem(", ".join(pkg.claimed_by) if pkg.claimed_by else "-")
            )

    def _audit_selected_app_claims(self) -> None:
        app_id = self.claim_app_combo.currentData()
        if app_id:
            self.vm.load_app_claims(str(app_id))

    def _on_app_claims_loaded(self, _app_id: str, stats: list[AppRequirementStatus]) -> None:
        self._app_claims = stats
        self._render_app_claims()

    def _render_app_claims(self) -> None:
        self.claims_table.setRowCount(len(self._app_claims))
        for row, st in enumerate(self._app_claims):
            self.claims_table.setItem(row, 0, QTableWidgetItem(st.normalized_name))
            self.claims_table.setItem(row, 1, QTableWidgetItem(st.specifier))
            self.claims_table.setItem(row, 2, QTableWidgetItem(st.owner_label))
            self.claims_table.setItem(row, 3, QTableWidgetItem(st.installed_version or "-"))
            self.claims_table.setItem(row, 4, QTableWidgetItem(self._t(f"req_status.{st.status}")))

    def _render_host_combo(self) -> None:
        prev_idx = self.host_combo.currentIndex()
        self.host_combo.blockSignals(True)
        self.host_combo.clear()
        for info in self._host_pythons:
            self.host_combo.addItem(
                self._t("envs.host_item", version=info.version, path=info.path), info
            )
        if 0 <= prev_idx < len(self._host_pythons):
            self.host_combo.setCurrentIndex(prev_idx)
        self.host_combo.blockSignals(False)
        self.host_elevated_btn.setEnabled(bool(self._host_pythons))

    def _on_host_pythons_loaded(self, items: list[HostPythonInfo]) -> None:
        self._host_pythons = items
        self._render_host_combo()
        if items:
            self.vm.load_host_packages(items[0])

    def _on_host_python_changed(self, idx: int) -> None:
        self.host_elevated_btn.setEnabled(0 <= idx < len(self._host_pythons))
        if 0 <= idx < len(self._host_pythons):
            self.vm.load_host_packages(self._host_pythons[idx])

    def _scope_label(self, scope: str) -> str:
        return self._t("pkg.scope.user_site" if scope == "user_site" else "pkg.scope.global")

    def _retranslate_host_scope_cells(self) -> None:
        self.host_pkg_table.blockSignals(True)
        for row in range(self.host_pkg_table.rowCount()):
            name_item = self.host_pkg_table.item(row, 0)
            if name_item is None:
                continue
            scope = str(name_item.data(Qt.ItemDataRole.UserRole) or "global")
            self.host_pkg_table.setItem(row, 2, QTableWidgetItem(self._scope_label(scope)))
        self.host_pkg_table.blockSignals(False)

    def _checked_host_packages(self) -> list[tuple[str, str]]:
        checked: list[tuple[str, str]] = []
        for row in range(self.host_pkg_table.rowCount()):
            item = self.host_pkg_table.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                scope = str(item.data(Qt.ItemDataRole.UserRole) or "global")
                checked.append((item.text(), scope))
        return checked

    def _update_host_batch_state(self) -> None:
        count = len(self._checked_host_packages())
        self.host_batch_remove_btn.setText(self._t("elevated.batch_remove_btn", count=count))
        has_host = 0 <= self.host_combo.currentIndex() < len(self._host_pythons)
        self.host_batch_remove_btn.setEnabled(has_host and count > 0)

    def select_host_third_party_packages(self) -> None:
        self.host_pkg_table.blockSignals(True)
        for row in range(self.host_pkg_table.rowCount()):
            item = self.host_pkg_table.item(row, 0)
            if item is None:
                continue
            state = (
                Qt.CheckState.Unchecked
                if is_protected_core_package(item.text())
                else Qt.CheckState.Checked
            )
            item.setCheckState(state)
        self.host_pkg_table.blockSignals(False)
        self._update_host_batch_state()

    def clear_host_package_selection(self) -> None:
        self.host_pkg_table.blockSignals(True)
        for row in range(self.host_pkg_table.rowCount()):
            item = self.host_pkg_table.item(row, 0)
            if item is not None:
                item.setCheckState(Qt.CheckState.Unchecked)
        self.host_pkg_table.blockSignals(False)
        self._update_host_batch_state()

    def _on_host_packages_loaded(self, _path: str, pkgs: list[InstalledPackage]) -> None:
        self._host_pkgs = pkgs
        self.host_pkg_table.blockSignals(True)
        self.host_pkg_table.setRowCount(len(pkgs))
        for row, pkg in enumerate(pkgs):
            scope = pkg.scope or "global"
            name_item = QTableWidgetItem(pkg.name)
            name_item.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable
            )
            name_item.setCheckState(Qt.CheckState.Unchecked)
            name_item.setData(Qt.ItemDataRole.UserRole, scope)
            self.host_pkg_table.setItem(row, 0, name_item)
            self.host_pkg_table.setItem(row, 1, QTableWidgetItem(pkg.version))
            self.host_pkg_table.setItem(row, 2, QTableWidgetItem(self._scope_label(scope)))
        self.host_pkg_table.blockSignals(False)
        self._update_host_batch_state()

    def open_host_batch_remove_dialog(self) -> None:
        idx = self.host_combo.currentIndex()
        if not (0 <= idx < len(self._host_pythons)):
            return
        checked = self._checked_host_packages()
        if not checked:
            return
        info = self._host_pythons[idx]
        dlg = ElevatedPackageDialog(
            info.path,
            self._tokens,
            initial_action="uninstall",
            batch_packages=checked,
            i18n=self._i18n,
            parent=self,
        )
        if dlg.exec() != ElevatedPackageDialog.DialogCode.Accepted:
            return
        req = dlg.build_request()

        def _work(_ctx):
            return run_system_package_batch_uninstall(
                self.vm.broker.uv.uv_binary,
                req.python_path,
                global_packages=req.global_packages,
                user_site_packages=req.user_site_packages,
                allow_break_system_packages=req.allow_break_system_packages,
                allow_protected_packages=req.allow_protected_packages,
                offline=bool(self.vm.broker.settings.offline_mode),
            )

        def _ok(res) -> None:
            if res.cancelled:
                self.vm.status_message.emit(self._t("elevated.cancelled"))
            elif res.succeeded:
                self.vm.status_message.emit(
                    self._t("elevated.batch_removed", count=len(req.packages))
                )
                self.vm.load_host_packages(info)
            else:
                self.vm.error_occurred.emit(self._t("elevated.failed", message=res.message))
                ElevatedErrorDialog(res, self._tokens, i18n=self._i18n, parent=self).exec()

        self.vm.tasks.submit(
            self._t("elevated.title"),
            _work,
            on_success=_ok,
            on_error=lambda e: self.vm.error_occurred.emit(str(e)),
        )

    def open_host_elevated_dialog(self) -> None:
        idx = self.host_combo.currentIndex()
        if not (0 <= idx < len(self._host_pythons)):
            return
        info = self._host_pythons[idx]
        selected_pkg = ""
        rows = self.host_pkg_table.selectionModel().selectedRows()
        if rows:
            item = self.host_pkg_table.item(rows[0].row(), 0)
            if item:
                selected_pkg = item.text()
        dlg = ElevatedPackageDialog(
            info.path,
            self._tokens,
            initial_package=selected_pkg,
            i18n=self._i18n,
            parent=self,
        )
        if dlg.exec() != ElevatedPackageDialog.DialogCode.Accepted:
            return
        req = dlg.build_request()

        def _work(_ctx):
            return run_elevated_package_action(
                self.vm.broker.uv.uv_binary,
                req.python_path,
                req.action,
                req.packages,
                allow_break_system_packages=req.allow_break_system_packages,
                allow_protected_packages=req.allow_protected_packages,
                offline=bool(self.vm.broker.settings.offline_mode),
            )

        def _ok(res) -> None:
            if res.cancelled:
                self.vm.status_message.emit(self._t("elevated.cancelled"))
            elif res.succeeded:
                self.vm.status_message.emit(
                    self._t(
                        "elevated.succeeded",
                        action=req.action,
                        packages=", ".join(req.packages),
                    )
                )
                self.vm.load_host_packages(info)
            else:
                self.vm.error_occurred.emit(self._t("elevated.failed", message=res.message))
                ElevatedErrorDialog(res, self._tokens, i18n=self._i18n, parent=self).exec()

        self.vm.tasks.submit(
            self._t("elevated.title"),
            _work,
            on_success=_ok,
            on_error=lambda e: self.vm.error_occurred.emit(str(e)),
        )

    def open_merge_dialog(self) -> None:
        envs = self.vm.broker.registry.list_environments()
        if len(envs) < 2:
            QMessageBox.information(self, self._t("merge.title"), self._t("merge.need_two"))
            return
        dlg = MergeEnvsDialog(
            envs,
            self._tokens,
            initial_source=self.selected_env_id(),
            i18n=self._i18n,
            parent=self,
        )
        if dlg.exec() == MergeEnvsDialog.DialogCode.Accepted:
            req = dlg.build_request()
            self.vm.merge_environments(
                req.source_env_id,
                req.target_env_id,
                delete_source=req.delete_source,
            )

    def open_remove_env_dialog(self) -> None:
        env_id = self.selected_env_id()
        if not env_id:
            return
        try:
            env = self.vm.broker.registry.get_environment(env_id)
        except EnvNotFoundError:
            return
        bound_apps = [a for a in self.vm.broker.registry.list_apps() if a.env_id == env_id]
        bound_exts = [e for e in self.vm.broker.registry.list_extensions() if e.env_id == env_id]
        dlg = RemoveEnvDialog(
            env,
            bound_apps,
            bound_exts,
            self._tokens,
            i18n=self._i18n,
            parent=self,
        )
        if dlg.exec() == RemoveEnvDialog.DialogCode.Accepted:
            req = dlg.build_request()
            self.vm.remove_environment(
                req.env_id,
                delete_files=req.delete_files,
                unbind_apps=req.unbind_apps,
            )

    def open_create_env_dialog(self) -> None:
        dlg = _CreateEnvDialog(
            self.vm.broker.settings.default_python_version, i18n=self._i18n, parent=self
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.vm.create_environment(
                dlg.id_edit.text().strip(),
                display_name=dlg.name_edit.text().strip() or None,
                python=dlg.python_edit.text().strip() or None,
            )

    def open_scan_dialog(self) -> ScanDialog:
        dlg = ScanDialog(
            self.vm.broker,
            tokens=self._tokens,
            i18n=self._i18n,
            on_adopted=self.vm.refresh_envs,
            parent=self,
        )
        self._scan_dialog = dlg
        dlg.finished.connect(lambda _r: setattr(self, "_scan_dialog", None))
        dlg.open()
        return dlg

    def _adopt_env_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, self._t("envs.pick_adopt_title"))
        if not folder:
            return
        dlg = _CreateEnvDialog(
            self.vm.broker.settings.default_python_version, i18n=self._i18n, parent=self
        )
        dlg.setWindowTitle(self._t("dialog.create_env.adopt_title"))
        dlg.python_edit.setEnabled(False)
        dlg.ok_btn.setText(self._t("dialog.create_env.ok_adopt"))
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.vm.adopt_environment(
                dlg.id_edit.text().strip(),
                Path(folder),
                display_name=dlg.name_edit.text().strip() or None,
            )

    def _sync_selected_env(self) -> None:
        env_id = self.selected_env_id()
        if env_id:
            self.vm.sync_environment(env_id, allow_drift=False)

    def _on_conflict_detected(self, err: DependencyConflictError, report: str) -> None:
        dlg = ConflictDialog(err, report, self._tokens, i18n=self._i18n, parent=self)
        if dlg.exec() == ConflictDialog.DialogCode.Accepted and dlg.isolate_env_requested:
            self.open_create_env_dialog()

    def _on_drift_needed(self, err: VersionDriftConfirmationRequired, env_id: str) -> None:
        dlg = VersionDriftDialog(err.plan, self._tokens, i18n=self._i18n, parent=self)
        if dlg.exec() == VersionDriftDialog.DialogCode.Accepted:
            self.vm.sync_environment(env_id, allow_drift=True)

"""Centralized Virtual Environments and 3-Tier Package Governance view."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from labenv.core.errors import DependencyConflictError, VersionDriftConfirmationRequired
from labenv.core.models import (
    AppRequirementStatus,
    EnvRecord,
    HostPythonInfo,
    InstalledPackage,
)
from labenv.core.validators import validate_kebab_id
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.viewmodels.envs_vm import EnvsViewModel
from labenv.ui.views.dialogs.conflict_dialog import ConflictDialog, VersionDriftDialog


class _CreateEnvDialog(QDialog):
    def __init__(self, default_python: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Create Isolated Virtual Environment")
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)

        form = QFormLayout()
        self.id_edit = QLineEdit()
        self.id_edit.setPlaceholderText("kebab-case (e.g. science-py312)")
        self.id_edit.textChanged.connect(self._validate)
        form.addRow("Env ID:", self.id_edit)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Optional display name")
        form.addRow("Display Name:", self.name_edit)

        self.python_edit = QLineEdit(default_python)
        form.addRow("Python Version:", self.python_edit)
        lay.addLayout(form)

        self.hint = QLabel("Physically isolated from LabEnv manager runtime and host site-packages.")
        self.hint.setObjectName("MutedLabel")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)

        self.ok_btn = QPushButton("Create Venv")
        self.ok_btn.setObjectName("PrimaryButton")
        self.ok_btn.setEnabled(False)
        self.ok_btn.clicked.connect(self.accept)
        btns.addWidget(self.ok_btn)
        lay.addLayout(btns)

    def _validate(self) -> None:
        try:
            validate_kebab_id(self.id_edit.text(), field_name="env_id")
            self.ok_btn.setEnabled(True)
            self.hint.setText("Valid kebab-case environment ID.")
        except Exception as exc:
            self.ok_btn.setEnabled(False)
            self.hint.setText(str(exc))


class EnvsView(QWidget):
    """Manages centralized venvs and 3-tier package inspection (Venv / App Claims / Host)."""

    def __init__(
        self,
        vm: EnvsViewModel,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.vm = vm
        self._tokens = tokens
        self._envs: list[EnvRecord] = []
        self._host_pythons: list[HostPythonInfo] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        # Header & controls
        top = QHBoxLayout()
        title = QLabel("Environments & 3-Tier Package Governance")
        title.setObjectName("PageTitle")
        top.addWidget(title)
        top.addStretch(1)

        self.create_btn = QPushButton("Create Venv")
        self.create_btn.setObjectName("PrimaryButton")
        self.create_btn.clicked.connect(self.open_create_env_dialog)
        top.addWidget(self.create_btn)

        self.adopt_btn = QPushButton("Adopt Venv")
        self.adopt_btn.clicked.connect(self._adopt_env_dialog)
        top.addWidget(self.adopt_btn)

        self.sync_btn = QPushButton("Sync Dependencies")
        self.sync_btn.setEnabled(False)
        self.sync_btn.clicked.connect(self._sync_selected_env)
        top.addWidget(self.sync_btn)

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.vm.refresh_envs)
        top.addWidget(self.refresh_btn)
        root.addLayout(top)

        # Managed Envs Table
        self.envs_table = QTableWidget(0, 5)
        self.envs_table.setHorizontalHeaderLabels(
            ["Env ID", "Python", "Status", "Managed", "Venv Path"]
        )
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
        self.venv_pkg_table.setHorizontalHeaderLabels(
            ["Package", "Version", "Governance Role", "Claimed By"]
        )
        self.venv_pkg_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.venv_pkg_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.venv_pkg_table.setAlternatingRowColors(True)
        tv_lay.addWidget(self.venv_pkg_table)
        self.tabs.addTab(tab_venv, "Venv Packages (Tier 2)")

        # Tab 2: Mounted App & Extension Claims
        tab_claims = QWidget()
        tc_lay = QVBoxLayout(tab_claims)
        claim_bar = QHBoxLayout()
        claim_bar.addWidget(QLabel("Inspect Micro-App:"))
        self.claim_app_combo = QComboBox()
        self.claim_app_combo.setMinimumWidth(200)
        claim_bar.addWidget(self.claim_app_combo)
        self.audit_app_btn = QPushButton("Audit Claims")
        self.audit_app_btn.clicked.connect(self._audit_selected_app_claims)
        claim_bar.addWidget(self.audit_app_btn)
        claim_bar.addStretch(1)
        tc_lay.addLayout(claim_bar)

        self.claims_table = QTableWidget(0, 5)
        self.claims_table.setHorizontalHeaderLabels(
            ["Package", "Specifier", "Owner", "Installed", "Status"]
        )
        self.claims_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.claims_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.claims_table.setAlternatingRowColors(True)
        tc_lay.addWidget(self.claims_table)
        self.tabs.addTab(tab_claims, "App & Extension Claims (Tier 3)")

        # Tab 3: Host / Global Python (Strictly Read-Only)
        tab_host = QWidget()
        th_lay = QVBoxLayout(tab_host)
        host_bar = QHBoxLayout()
        self.scan_host_btn = QPushButton("Scan Host Pythons (Read-Only)")
        self.scan_host_btn.clicked.connect(self.vm.load_host_pythons)
        host_bar.addWidget(self.scan_host_btn)

        self.host_combo = QComboBox()
        self.host_combo.setMinimumWidth(280)
        self.host_combo.currentIndexChanged.connect(self._on_host_python_changed)
        host_bar.addWidget(self.host_combo, 1)
        th_lay.addLayout(host_bar)

        self.host_pkg_table = QTableWidget(0, 2)
        self.host_pkg_table.setHorizontalHeaderLabels(["Host Package", "Version"])
        self.host_pkg_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.host_pkg_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.host_pkg_table.setAlternatingRowColors(True)
        th_lay.addWidget(self.host_pkg_table)
        self.tabs.addTab(tab_host, "Host Global Python (Tier 1 - Read-Only)")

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

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        sz = QSize(15, 15)
        self.create_btn.setIcon(make_svg_icon("plus", tokens.accent_text))
        self.create_btn.setIconSize(sz)
        self.adopt_btn.setIcon(make_svg_icon("folder", tokens.text_secondary))
        self.adopt_btn.setIconSize(sz)
        self.sync_btn.setIcon(make_svg_icon("refresh", tokens.text_secondary))
        self.sync_btn.setIconSize(sz)
        self.refresh_btn.setIcon(make_svg_icon("refresh", tokens.text_secondary))
        self.refresh_btn.setIconSize(sz)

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
        self.envs_table.setRowCount(len(envs))
        for row, env in enumerate(envs):
            self.envs_table.setItem(row, 0, QTableWidgetItem(env.env_id))
            self.envs_table.setItem(row, 1, QTableWidgetItem(env.python_version))
            self.envs_table.setItem(row, 2, QTableWidgetItem(env.status.upper()))
            self.envs_table.setItem(row, 3, QTableWidgetItem("Centralized" if env.is_managed else "Adopted"))
            self.envs_table.setItem(row, 4, QTableWidgetItem(str(env.venv_path)))
        self.refresh_app_selector()

    def _on_env_selected(self) -> None:
        env_id = self.selected_env_id()
        self.sync_btn.setEnabled(env_id is not None)
        if env_id:
            self.vm.load_env_packages(env_id)

    def _on_env_packages_loaded(self, _env_id: str, pkgs: list[InstalledPackage]) -> None:
        self.venv_pkg_table.setRowCount(len(pkgs))
        for row, pkg in enumerate(pkgs):
            self.venv_pkg_table.setItem(row, 0, QTableWidgetItem(pkg.name))
            self.venv_pkg_table.setItem(row, 1, QTableWidgetItem(pkg.version))
            self.venv_pkg_table.setItem(row, 2, QTableWidgetItem(pkg.role.upper()))
            self.venv_pkg_table.setItem(
                row, 3, QTableWidgetItem(", ".join(pkg.claimed_by) if pkg.claimed_by else "-")
            )

    def _audit_selected_app_claims(self) -> None:
        app_id = self.claim_app_combo.currentData()
        if app_id:
            self.vm.load_app_claims(str(app_id))

    def _on_app_claims_loaded(self, _app_id: str, stats: list[AppRequirementStatus]) -> None:
        self.claims_table.setRowCount(len(stats))
        for row, st in enumerate(stats):
            self.claims_table.setItem(row, 0, QTableWidgetItem(st.normalized_name))
            self.claims_table.setItem(row, 1, QTableWidgetItem(st.specifier))
            self.claims_table.setItem(row, 2, QTableWidgetItem(st.owner_label))
            self.claims_table.setItem(row, 3, QTableWidgetItem(st.installed_version or "-"))
            self.claims_table.setItem(row, 4, QTableWidgetItem(st.status.upper()))

    def _on_host_pythons_loaded(self, items: list[HostPythonInfo]) -> None:
        self._host_pythons = items
        self.host_combo.blockSignals(True)
        self.host_combo.clear()
        for info in items:
            self.host_combo.addItem(f"Python {info.version} - {info.path}", info)
        self.host_combo.blockSignals(False)
        if items:
            self.vm.load_host_packages(items[0])

    def _on_host_python_changed(self, idx: int) -> None:
        if 0 <= idx < len(self._host_pythons):
            self.vm.load_host_packages(self._host_pythons[idx])

    def _on_host_packages_loaded(self, _path: str, pkgs: list[InstalledPackage]) -> None:
        self.host_pkg_table.setRowCount(len(pkgs))
        for row, pkg in enumerate(pkgs):
            self.host_pkg_table.setItem(row, 0, QTableWidgetItem(pkg.name))
            self.host_pkg_table.setItem(row, 1, QTableWidgetItem(pkg.version))

    def open_create_env_dialog(self) -> None:
        dlg = _CreateEnvDialog(self.vm.broker.settings.default_python_version, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.vm.create_environment(
                dlg.id_edit.text().strip(),
                display_name=dlg.name_edit.text().strip() or None,
                python=dlg.python_edit.text().strip() or None,
            )

    def _adopt_env_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Existing Virtual Environment Directory")
        if not folder:
            return
        dlg = _CreateEnvDialog(self.vm.broker.settings.default_python_version, parent=self)
        dlg.setWindowTitle("Adopt Existing Virtual Environment")
        dlg.python_edit.setEnabled(False)
        dlg.ok_btn.setText("Adopt Venv")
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
        dlg = ConflictDialog(err, report, self._tokens, parent=self)
        if dlg.exec() == ConflictDialog.DialogCode.Accepted and dlg.isolate_env_requested:
            self.open_create_env_dialog()

    def _on_drift_needed(self, err: VersionDriftConfirmationRequired, env_id: str) -> None:
        dlg = VersionDriftDialog(err.plan, self._tokens, parent=self)
        if dlg.exec() == VersionDriftDialog.DialogCode.Accepted:
            self.vm.sync_environment(env_id, allow_drift=True)

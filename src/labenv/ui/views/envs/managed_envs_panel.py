"""Master-Detail panel for managed and imported LabEnv virtual environments."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QSplitter,
    QStackedWidget, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from labenv.core.errors import DependencyConflictError, EnvNotFoundError, VersionDriftConfirmationRequired
from labenv.core.models import EnvRecord, InstalledPackage
from labenv.core.validators import validate_kebab_id
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.viewmodels.envs_vm import EnvsViewModel
from labenv.ui.views.dialogs.conflict_dialog import ConflictDialog, VersionDriftDialog
from labenv.ui.views.dialogs.merge_envs_dialog import MergeEnvsDialog
from labenv.ui.views.dialogs.remove_env_dialog import RemoveEnvDialog
from labenv.ui.widgets.empty_state import EmptyStateWidget


class _CreateEnvDialog(QDialog):
    def __init__(self, default_python: str, *, i18n: LanguageManager | I18nCatalog | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._i18n = coerce_i18n(i18n)
        self.setWindowTitle(self._i18n.t("dialog.create_env.title"))
        self.setMinimumWidth(420)
        lay, form = QVBoxLayout(self), QFormLayout()
        self.id_edit, self.name_edit, self.python_edit = QLineEdit(), QLineEdit(), QLineEdit(default_python)
        self.id_edit.setPlaceholderText(self._i18n.t("dialog.create_env.env_id_placeholder"))
        self.name_edit.setPlaceholderText(self._i18n.t("dialog.create_env.display_name_placeholder"))
        self.id_edit.textChanged.connect(self._validate)
        form.addRow(self._i18n.t("dialog.create_env.env_id"), self.id_edit)
        form.addRow(self._i18n.t("dialog.create_env.display_name"), self.name_edit)
        form.addRow(self._i18n.t("dialog.create_env.python"), self.python_edit)
        lay.addLayout(form)
        self.hint = QLabel(self._i18n.t("dialog.create_env.hint"))
        self.hint.setObjectName("MutedLabel")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        btns, cancel = QHBoxLayout(), QPushButton(self._i18n.t("common.cancel"))
        btns.addStretch(1)
        cancel.clicked.connect(self.reject)
        self.ok_btn = QPushButton(self._i18n.t("dialog.create_env.ok_create"))
        self.ok_btn.setObjectName("PrimaryButton")
        self.ok_btn.setEnabled(False)
        self.ok_btn.clicked.connect(self.accept)
        btns.addWidget(cancel)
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


class ManagedEnvsPanel(QWidget):
    """Master-Detail panel for creating, importing, inspecting, syncing, merging, and removing envs."""

    def __init__(self, vm: EnvsViewModel, tokens: ThemeTokens, *, i18n: LanguageManager | I18nCatalog | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.vm, self._tokens, self._i18n = vm, tokens, coerce_i18n(i18n)
        self._envs: list[EnvRecord] = []
        self._venv_pkgs: list[InstalledPackage] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        bar = QHBoxLayout()
        self.create_btn, self.adopt_btn, self.refresh_btn = QPushButton(), QPushButton(), QPushButton()
        self.create_btn.setObjectName("PrimaryButton")
        self.create_btn.clicked.connect(self.open_create_env_dialog)
        self.adopt_btn.clicked.connect(self._adopt_env_dialog)
        self.refresh_btn.clicked.connect(self.vm.refresh_envs)
        for b in (self.create_btn, self.adopt_btn, self.refresh_btn):
            bar.addWidget(b)
        bar.addStretch(1)
        root.addLayout(bar)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.left_stack = QStackedWidget()
        self.left_empty = EmptyStateWidget("layers", tokens)
        self.left_empty.action_clicked.connect(self.open_create_env_dialog)
        self.left_stack.addWidget(self.left_empty)

        self.envs_table = QTableWidget(0, 3)
        self.envs_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.envs_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.envs_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.envs_table.setAlternatingRowColors(True)
        hdr = self.envs_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.envs_table.itemSelectionChanged.connect(self._on_env_selected)
        self.left_stack.addWidget(self.envs_table)
        splitter.addWidget(self.left_stack)

        self.detail_stack = QStackedWidget()
        self.detail_empty = EmptyStateWidget("layers", tokens)
        self.detail_stack.addWidget(self.detail_empty)

        detail_card = QFrame()
        detail_card.setObjectName("Card")
        d_lay = QVBoxLayout(detail_card)
        d_lay.setContentsMargins(14, 12, 14, 12)
        d_lay.setSpacing(8)
        self.detail_title_lbl = QLabel()
        self.detail_title_lbl.setObjectName("SectionTitle")
        self.detail_path_lbl = QLabel()
        self.detail_path_lbl.setObjectName("MutedLabel")
        self.detail_path_lbl.setWordWrap(True)
        self.detail_path_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        d_lay.addWidget(self.detail_title_lbl)
        d_lay.addWidget(self.detail_path_lbl)

        act = QHBoxLayout()
        self.sync_btn, self.merge_btn, self.remove_btn = QPushButton(), QPushButton(), QPushButton()
        self.remove_btn.setObjectName("DangerButton")
        self.remove_btn.setEnabled(False)
        self.sync_btn.clicked.connect(self._sync_selected_env)
        self.merge_btn.clicked.connect(self.open_merge_dialog)
        self.remove_btn.clicked.connect(self.open_remove_env_dialog)
        act.addWidget(self.sync_btn)
        act.addWidget(self.merge_btn)
        act.addStretch(1)
        act.addWidget(self.remove_btn)
        d_lay.addLayout(act)

        self.tabs = QTabWidget()
        self.venv_pkg_table, self.bound_apps_table = QTableWidget(0, 4), QTableWidget(0, 3)
        for tbl in (self.venv_pkg_table, self.bound_apps_table):
            tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            tbl.setAlternatingRowColors(True)
        self.tabs.addTab(self.venv_pkg_table, "")
        self.tabs.addTab(self.bound_apps_table, "")
        d_lay.addWidget(self.tabs, 1)
        self.detail_stack.addWidget(detail_card)
        splitter.addWidget(self.detail_stack)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        root.addWidget(splitter, 1)

        self.vm.envs_changed.connect(self._on_envs_changed)
        self.vm.env_packages_loaded.connect(self._on_env_packages_loaded)
        self.vm.conflict_detected.connect(self._on_conflict_detected)
        self.vm.drift_confirmation_needed.connect(self._on_drift_needed)
        self.apply_theme(tokens)
        self.retranslate_ui()

    def _t(self, key: str, **kw: object) -> str:
        return self._i18n.t(key, **kw)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        for btn, ic, col in (
            (self.create_btn, "plus", tokens.accent_text), (self.adopt_btn, "folder", tokens.text_secondary),
            (self.refresh_btn, "refresh", tokens.text_secondary), (self.sync_btn, "refresh", tokens.text_secondary),
            (self.merge_btn, "layers", tokens.text_secondary), (self.remove_btn, "trash", tokens.danger),
        ):
            btn.setIcon(make_svg_icon(ic, col))
            btn.setIconSize(QSize(15, 15))
        self.left_empty.apply_theme(tokens)
        self.detail_empty.apply_theme(tokens)

    def retranslate_ui(self) -> None:
        self.create_btn.setText(self._t("envs.create_btn"))
        self.adopt_btn.setText(self._t("envs.adopt_btn"))
        self.refresh_btn.setText(self._t("common.refresh"))
        self.sync_btn.setText(self._t("envs.sync_btn"))
        self.merge_btn.setText(self._t("envs.merge_btn"))
        self.remove_btn.setText(self._t("envs.remove_btn"))
        self.left_empty.set_content(self._t("envs.empty.title"), self._t("envs.empty.desc"), self._t("envs.create_btn"))
        self.detail_empty.set_content(self._t("envs.detail_empty.title"), self._t("envs.detail_empty.desc"))
        self.envs_table.setHorizontalHeaderLabels([self._t("envs.col.env_id"), self._t("envs.col.python"), self._t("envs.col.status")])
        self.tabs.setTabText(0, self._t("envs.tab.venv_pkgs"))
        self.tabs.setTabText(1, self._t("envs.tab.bound_apps"))
        self.venv_pkg_table.setHorizontalHeaderLabels([self._t("envs.pkg_col.name"), self._t("envs.pkg_col.version"), self._t("envs.pkg_col.role"), self._t("envs.pkg_col.claimed_by")])
        self.bound_apps_table.setHorizontalHeaderLabels([self._t("apps.col.app_id"), self._t("apps.col.display_name"), self._t("apps.col.version")])
        self._render_envs()
        self._render_env_packages()

    def selected_env_id(self) -> str | None:
        rows = self.envs_table.selectionModel().selectedRows()
        return it.text() if rows and (it := self.envs_table.item(rows[0].row(), 0)) else None

    def _on_envs_changed(self, envs: list[EnvRecord]) -> None:
        self._envs = envs
        self._render_envs()

    def _render_envs(self) -> None:
        self.left_stack.setCurrentIndex(1 if self._envs else 0)
        prev, reselect = self.selected_env_id(), -1
        self.envs_table.setRowCount(len(self._envs))
        for row, env in enumerate(self._envs):
            it = QTableWidgetItem(env.env_id)
            it.setToolTip(f"{env.env_id} — {env.venv_path}")
            self.envs_table.setItem(row, 0, it)
            self.envs_table.setItem(row, 1, QTableWidgetItem(env.python_version))
            self.envs_table.setItem(row, 2, QTableWidgetItem(self._t(f"env_status.{env.status}")))
            if prev and env.env_id == prev:
                reselect = row
        self.envs_table.selectRow(reselect) if reselect >= 0 else self._on_env_selected()

    def _on_env_selected(self) -> None:
        env = next((e for e in self._envs if e.env_id == self.selected_env_id()), None)
        self.sync_btn.setEnabled(env is not None)
        self.remove_btn.setEnabled(env is not None)
        if env is None:
            self.detail_stack.setCurrentIndex(0)
            return
        self.detail_stack.setCurrentIndex(1)
        m_lbl = self._t("env.managed_centralized" if env.is_managed else "env.managed_adopted")
        self.detail_title_lbl.setText(f"{env.env_id}  ·  Python {env.python_version} ({m_lbl})")
        self.detail_path_lbl.setText(str(env.venv_path))
        self.detail_path_lbl.setToolTip(str(env.venv_path))
        apps = [a for a in self.vm.broker.registry.list_apps() if a.env_id == env.env_id]
        self.bound_apps_table.setRowCount(len(apps))
        for row, a in enumerate(apps):
            self.bound_apps_table.setItem(row, 0, QTableWidgetItem(a.app_id))
            self.bound_apps_table.setItem(row, 1, QTableWidgetItem(a.display_name))
            self.bound_apps_table.setItem(row, 2, QTableWidgetItem(a.installed_version or "-"))
        self.vm.load_env_packages(env.env_id)

    def _on_env_packages_loaded(self, _env_id: str, pkgs: list[InstalledPackage]) -> None:
        self._venv_pkgs = pkgs
        self._render_env_packages()

    def _render_env_packages(self) -> None:
        self.venv_pkg_table.setRowCount(len(self._venv_pkgs))
        for row, p in enumerate(self._venv_pkgs):
            for col, val in enumerate((p.name, p.version, self._t(f"role.{p.role}"), ", ".join(p.claimed_by) if p.claimed_by else "-")):
                self.venv_pkg_table.setItem(row, col, QTableWidgetItem(val))

    def open_create_env_dialog(self) -> None:
        dlg = _CreateEnvDialog(self.vm.broker.settings.default_python_version, i18n=self._i18n, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.vm.create_environment(dlg.id_edit.text().strip(), display_name=dlg.name_edit.text().strip() or None, python=dlg.python_edit.text().strip() or None)

    def _adopt_env_dialog(self) -> None:
        if not (folder := QFileDialog.getExistingDirectory(self, self._t("envs.pick_adopt_title"))):
            return
        dlg = _CreateEnvDialog(self.vm.broker.settings.default_python_version, i18n=self._i18n, parent=self)
        dlg.setWindowTitle(self._t("dialog.create_env.adopt_title"))
        dlg.python_edit.setEnabled(False)
        dlg.ok_btn.setText(self._t("dialog.create_env.ok_adopt"))
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.vm.adopt_environment(dlg.id_edit.text().strip(), Path(folder), display_name=dlg.name_edit.text().strip() or None)

    def open_merge_dialog(self) -> None:
        envs = self.vm.broker.registry.list_environments()
        if len(envs) < 2:
            QMessageBox.information(self, self._t("merge.title"), self._t("merge.need_two"))
            return
        dlg = MergeEnvsDialog(envs, self._tokens, initial_source=self.selected_env_id(), i18n=self._i18n, parent=self)
        if dlg.exec() == MergeEnvsDialog.DialogCode.Accepted:
            r = dlg.build_request()
            self.vm.merge_environments(r.source_env_id, r.target_env_id, delete_source=r.delete_source)

    def open_remove_env_dialog(self) -> None:
        if not (env_id := self.selected_env_id()):
            return
        try:
            env = self.vm.broker.registry.get_environment(env_id)
        except EnvNotFoundError:
            return
        apps = [a for a in self.vm.broker.registry.list_apps() if a.env_id == env_id]
        exts = [e for e in self.vm.broker.registry.list_extensions() if e.env_id == env_id]
        dlg = RemoveEnvDialog(env, apps, exts, self._tokens, i18n=self._i18n, parent=self)
        if dlg.exec() == RemoveEnvDialog.DialogCode.Accepted:
            r = dlg.build_request()
            self.vm.remove_environment(r.env_id, delete_files=r.delete_files, unbind_apps=r.unbind_apps)

    def _sync_selected_env(self) -> None:
        if (env_id := self.selected_env_id()):
            self.vm.sync_environment(env_id, allow_drift=False)

    def _on_conflict_detected(self, err: DependencyConflictError, report: str) -> None:
        dlg = ConflictDialog(err, report, self._tokens, i18n=self._i18n, parent=self)
        if dlg.exec() == ConflictDialog.DialogCode.Accepted and dlg.isolate_env_requested:
            self.open_create_env_dialog()

    def _on_drift_needed(self, err: VersionDriftConfirmationRequired, env_id: str) -> None:
        if VersionDriftDialog(err.plan, self._tokens, i18n=self._i18n, parent=self).exec() == VersionDriftDialog.DialogCode.Accepted:
            self.vm.sync_environment(env_id, allow_drift=True)

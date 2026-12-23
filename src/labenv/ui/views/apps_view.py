"""Micro-Apps dashboard view with drag-and-drop mounting, launching, relocation, and extensions."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from labenv.core.errors import (
    DependencyConflictError,
    DuplicateAppError,
    VersionDriftConfirmationRequired,
)
from labenv.core.models import AppRecord, ExtensionRecord
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.viewmodels.apps_vm import AppsViewModel
from labenv.ui.views.dialogs.bind_app_dialog import BindAppDialog, DuplicateAppResolveDialog
from labenv.ui.views.dialogs.conflict_dialog import ConflictDialog, VersionDriftDialog


class _DropMountFrame(QFrame):
    path_dropped = Signal(Path)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        self.label = QLabel(
            "Drop a standalone .py script (Tier 1) or micro-app folder (Tier 2/3) here to bind without .venv"
        )
        self.label.setObjectName("MutedLabel")
        self.label.setWordWrap(True)
        lay.addWidget(self.label, 1)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            self.setProperty("dragHover", True)
            self.style().polish(self)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, _event) -> None:
        self.setProperty("dragHover", False)
        self.style().polish(self)

    def dropEvent(self, event: QDropEvent) -> None:
        self.setProperty("dragHover", False)
        self.style().polish(self)
        urls = event.mimeData().urls()
        if urls:
            local = urls[0].toLocalFile()
            if local:
                self.path_dropped.emit(Path(local))
        event.acceptProposedAction()


class AppsView(QWidget):
    """Presents logical micro-apps, extensions, and zero-.venv launch controls."""

    isolate_env_requested = Signal()

    def __init__(
        self,
        vm: AppsViewModel,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.vm = vm
        self._tokens = tokens
        self._apps: list[AppRecord] = []
        self._extensions: list[ExtensionRecord] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        # Header & primary actions
        top = QHBoxLayout()
        title = QLabel("Micro-Apps")
        title.setObjectName("PageTitle")
        top.addWidget(title)
        top.addStretch(1)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter by app_id, name, or env...")
        self.search_edit.setMinimumWidth(220)
        self.search_edit.textChanged.connect(self._render_apps)
        top.addWidget(self.search_edit)

        self.bind_btn = QPushButton("Bind Micro-App")
        self.bind_btn.setObjectName("PrimaryButton")
        self.bind_btn.clicked.connect(lambda: self.open_bind_dialog())
        top.addWidget(self.bind_btn)

        self.ext_btn = QPushButton("Mount Extension")
        self.ext_btn.clicked.connect(self._mount_extension_dialog)
        top.addWidget(self.ext_btn)

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.vm.refresh)
        top.addWidget(self.refresh_btn)
        root.addLayout(top)

        # Drag-and-drop mount zone
        self.drop_zone = _DropMountFrame()
        self.drop_zone.path_dropped.connect(self.open_bind_dialog)
        root.addWidget(self.drop_zone)

        # Apps table
        self.apps_table = QTableWidget(0, 7)
        self.apps_table.setHorizontalHeaderLabels(
            ["App ID", "Display Name", "Tier", "Bound Venv", "Version", "CWD Policy", "Install Root"]
        )
        self.apps_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.apps_table.horizontalHeader().setStretchLastSection(True)
        self.apps_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.apps_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.apps_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.apps_table.setAlternatingRowColors(True)
        self.apps_table.itemSelectionChanged.connect(self._on_selection_changed)
        root.addWidget(self.apps_table, 3)

        # Selected app action bar
        actions = QHBoxLayout()
        self.launch_btn = QPushButton("Launch")
        self.launch_btn.setObjectName("PrimaryButton")
        self.launch_btn.setEnabled(False)
        self.launch_btn.clicked.connect(self._launch_selected)
        actions.addWidget(self.launch_btn)

        self.relocate_btn = QPushButton("Relocate Path")
        self.relocate_btn.setEnabled(False)
        self.relocate_btn.clicked.connect(self._relocate_selected)
        actions.addWidget(self.relocate_btn)

        self.unbind_btn = QPushButton("Unbind")
        self.unbind_btn.setObjectName("DangerButton")
        self.unbind_btn.setEnabled(False)
        self.unbind_btn.clicked.connect(self._unbind_selected)
        actions.addWidget(self.unbind_btn)
        actions.addStretch(1)
        root.addLayout(actions)

        # Extensions section
        ext_lbl = QLabel("Mounted Extensions")
        ext_lbl.setObjectName("SectionTitle")
        root.addWidget(ext_lbl)

        self.ext_table = QTableWidget(0, 5)
        self.ext_table.setHorizontalHeaderLabels(
            ["Extension ID", "Parent App", "Venv", "Version", "Enabled"]
        )
        self.ext_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.ext_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.ext_table.setAlternatingRowColors(True)
        root.addWidget(self.ext_table, 1)

        # Connect VM signals
        self.vm.apps_changed.connect(self._on_apps_changed)
        self.vm.extensions_changed.connect(self._on_extensions_changed)
        self.vm.duplicate_app_detected.connect(self._on_duplicate_detected)
        self.vm.conflict_detected.connect(self._on_conflict_detected)
        self.vm.drift_confirmation_needed.connect(self._on_drift_needed)

        self.apply_theme(tokens)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        sz = QSize(15, 15)
        self.bind_btn.setIcon(make_svg_icon("plus", tokens.accent_text))
        self.bind_btn.setIconSize(sz)
        self.ext_btn.setIcon(make_svg_icon("puzzle", tokens.text_secondary))
        self.ext_btn.setIconSize(sz)
        self.refresh_btn.setIcon(make_svg_icon("refresh", tokens.text_secondary))
        self.refresh_btn.setIconSize(sz)
        self.launch_btn.setIcon(make_svg_icon("play", tokens.accent_text))
        self.launch_btn.setIconSize(sz)
        self.relocate_btn.setIcon(make_svg_icon("folder", tokens.text_secondary))
        self.relocate_btn.setIconSize(sz)
        self.unbind_btn.setIcon(make_svg_icon("trash", tokens.danger))
        self.unbind_btn.setIconSize(sz)

    def _on_apps_changed(self, apps: list[AppRecord]) -> None:
        self._apps = apps
        self._render_apps()

    def _on_extensions_changed(self, exts: list[ExtensionRecord]) -> None:
        self._extensions = exts
        self._render_extensions()

    def _render_apps(self) -> None:
        needle = self.search_edit.text().strip().lower()
        filtered = [
            a
            for a in self._apps
            if not needle
            or needle in a.app_id.lower()
            or needle in a.display_name.lower()
            or needle in a.env_id.lower()
        ]
        self.apps_table.setRowCount(len(filtered))
        for row, app in enumerate(filtered):
            self.apps_table.setItem(row, 0, QTableWidgetItem(app.app_id))
            self.apps_table.setItem(row, 1, QTableWidgetItem(app.display_name))
            self.apps_table.setItem(row, 2, QTableWidgetItem(f"Tier {app.integration_tier}"))
            self.apps_table.setItem(row, 3, QTableWidgetItem(app.env_id))
            self.apps_table.setItem(row, 4, QTableWidgetItem(app.installed_version or "-"))
            self.apps_table.setItem(row, 5, QTableWidgetItem(app.cwd_policy))
            self.apps_table.setItem(row, 6, QTableWidgetItem(str(app.install_root)))
        self._on_selection_changed()

    def _render_extensions(self) -> None:
        selected = self.selected_app_id()
        shown = (
            [e for e in self._extensions if e.parent_app_id == selected]
            if selected
            else self._extensions
        )
        self.ext_table.setRowCount(len(shown))
        for row, ext in enumerate(shown):
            self.ext_table.setItem(row, 0, QTableWidgetItem(ext.ext_id))
            self.ext_table.setItem(row, 1, QTableWidgetItem(ext.parent_app_id or "manager"))
            self.ext_table.setItem(row, 2, QTableWidgetItem(ext.env_id))
            self.ext_table.setItem(row, 3, QTableWidgetItem(ext.installed_version or "-"))
            self.ext_table.setItem(row, 4, QTableWidgetItem("Yes" if ext.enabled else "No"))

    def selected_app_id(self) -> str | None:
        rows = self.apps_table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.apps_table.item(rows[0].row(), 0)
        return item.text() if item else None

    def _on_selection_changed(self) -> None:
        has_sel = self.selected_app_id() is not None
        self.launch_btn.setEnabled(has_sel)
        self.relocate_btn.setEnabled(has_sel)
        self.unbind_btn.setEnabled(has_sel)
        self._render_extensions()

    def open_bind_dialog(self, initial_path: Path | None = None) -> None:
        envs = self.vm.broker.registry.list_environments()
        if not envs:
            QMessageBox.information(
                self,
                "No Virtual Environment",
                "Create a centralized virtual environment in the Environments tab first.",
            )
            return
        dlg = BindAppDialog(envs, self._tokens, initial_path=initial_path, parent=self)
        if dlg.exec() == BindAppDialog.DialogCode.Accepted:
            req = dlg.build_request()
            self.vm.bind_target(
                req.target_path,
                env_id=req.env_id,
                app_id=req.app_id,
                display_name=req.display_name,
                cwd_policy=req.cwd_policy,
                extra_dependencies=req.extra_dependencies,
                sync_dependencies=req.sync_dependencies,
            )

    def _mount_extension_dialog(self) -> None:
        ext_dir = QFileDialog.getExistingDirectory(self, "Select Extension Directory (labenv.ext.json)")
        if ext_dir:
            self.vm.bind_extension(Path(ext_dir), sync_dependencies=True)

    def _launch_selected(self) -> None:
        app_id = self.selected_app_id()
        if app_id:
            self.vm.launch_app(app_id)

    def _relocate_selected(self) -> None:
        app_id = self.selected_app_id()
        if not app_id:
            return
        new_path = QFileDialog.getExistingDirectory(self, f"Select New Folder for '{app_id}'")
        if new_path:
            self.vm.relocate_app(app_id, Path(new_path))

    def _unbind_selected(self) -> None:
        app_id = self.selected_app_id()
        if not app_id:
            return
        ans = QMessageBox.question(
            self,
            "Unbind Micro-App",
            f"Unbind '{app_id}' from LabEnv? Source files and app_data will remain on disk.",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.vm.unbind_app(app_id)

    def _on_duplicate_detected(self, err: DuplicateAppError, incoming_path: Path) -> None:
        dlg = DuplicateAppResolveDialog(err, incoming_path, self._tokens, parent=self)
        if dlg.exec() == DuplicateAppResolveDialog.DialogCode.Accepted and dlg.relocate_chosen:
            self.vm.relocate_app(err.app_id, incoming_path)

    def _on_conflict_detected(self, err: DependencyConflictError, report: str) -> None:
        dlg = ConflictDialog(err, report, self._tokens, parent=self)
        if dlg.exec() == ConflictDialog.DialogCode.Accepted and dlg.isolate_env_requested:
            self.isolate_env_requested.emit()

    def _on_drift_needed(
        self, err: VersionDriftConfirmationRequired, retry_kwargs: dict
    ) -> None:
        dlg = VersionDriftDialog(err.plan, self._tokens, parent=self)
        if dlg.exec() == VersionDriftDialog.DialogCode.Accepted:
            self.vm.bind_target(allow_drift=True, **retry_kwargs)

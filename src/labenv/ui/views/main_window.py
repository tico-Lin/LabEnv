"""Unified LabEnv MainWindow with sidebar navigation, live theme sync, throttled terminal,
and closeEvent lifecycle protection against orphan subprocesses."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from labenv import APP_NAME, __version__
from labenv.core.broker import LabEnvBroker
from labenv.core.config import ThemeMode
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.manager import ThemeManager
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.viewmodels.apps_vm import AppsViewModel
from labenv.ui.viewmodels.envs_vm import EnvsViewModel
from labenv.ui.viewmodels.task_runner import AsyncTaskRunner
from labenv.ui.viewmodels.updates_vm import UpdatesViewModel
from labenv.ui.views.apps_view import AppsView
from labenv.ui.views.envs_view import EnvsView
from labenv.ui.views.updates_view import UpdatesView
from labenv.ui.widgets.terminal_drawer import TerminalDrawer

ConfirmCloseCallback = Callable[[list[str]], bool]


class MainWindow(QMainWindow):
    """Primary desktop window orchestrating MVVM views, live themes, and safe shutdown."""

    def __init__(
        self,
        broker: LabEnvBroker,
        theme_manager: ThemeManager,
        *,
        confirm_close_callback: ConfirmCloseCallback | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.broker = broker
        self.theme_manager = theme_manager
        self._confirm_close_callback = confirm_close_callback

        self.setWindowTitle(f"{APP_NAME} {__version__} - Python Environment & Micro-App Governor")
        self.resize(1120, 740)
        self.setMinimumSize(860, 560)

        # Dedicated MVVM async runner + ViewModels
        self.task_runner = AsyncTaskRunner(parent=self)
        self.apps_vm = AppsViewModel(broker, self.task_runner, parent=self)
        self.envs_vm = EnvsViewModel(broker, self.task_runner, parent=self)
        self.updates_vm = UpdatesViewModel(broker, self.task_runner, parent=self)

        # Main container
        central = QWidget()
        self.setCentralWidget(central)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Left Navigation Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setMinimumWidth(210)
        sidebar.setMaximumWidth(250)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(14, 16, 14, 14)
        sb_lay.setSpacing(6)

        brand = QLabel(APP_NAME)
        brand.setObjectName("BrandTitle")
        sb_lay.addWidget(brand)

        subtitle = QLabel(f"uv Governor v{__version__}")
        subtitle.setObjectName("BrandSubtitle")
        sb_lay.addWidget(subtitle)
        sb_lay.addSpacing(12)

        self.nav_apps = QPushButton("Micro-Apps")
        self.nav_apps.setObjectName("NavButton")
        self.nav_apps.clicked.connect(lambda: self.switch_page(0))
        sb_lay.addWidget(self.nav_apps)

        self.nav_envs = QPushButton("Environments")
        self.nav_envs.setObjectName("NavButton")
        self.nav_envs.clicked.connect(lambda: self.switch_page(1))
        sb_lay.addWidget(self.nav_envs)

        self.nav_updates = QPushButton("Updates")
        self.nav_updates.setObjectName("NavButton")
        self.nav_updates.clicked.connect(lambda: self.switch_page(2))
        sb_lay.addWidget(self.nav_updates)

        self._nav_buttons = [self.nav_apps, self.nav_envs, self.nav_updates]
        sb_lay.addStretch(1)

        # Theme switcher (Light / Dark / Follow System)
        theme_lbl = QLabel("Appearance")
        theme_lbl.setObjectName("MutedLabel")
        sb_lay.addWidget(theme_lbl)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("System", "system")
        self.theme_combo.addItem("Light", "light")
        self.theme_combo.addItem("Dark", "dark")
        initial_idx = self.theme_combo.findData(self.theme_manager.mode)
        if initial_idx >= 0:
            self.theme_combo.setCurrentIndex(initial_idx)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_combo_changed)
        sb_lay.addWidget(self.theme_combo)

        outer.addWidget(sidebar)

        # Right side: vertical splitter (Stacked Views + Throttled Terminal Drawer)
        splitter = QSplitter(Qt.Orientation.Vertical)
        self.stack = QStackedWidget()

        tokens = self.theme_manager.tokens
        self.apps_view = AppsView(self.apps_vm, tokens)
        self.envs_view = EnvsView(self.envs_vm, tokens)
        self.updates_view = UpdatesView(self.updates_vm, tokens)

        self.apps_view.isolate_env_requested.connect(self._jump_to_create_env)

        self.stack.addWidget(self.apps_view)
        self.stack.addWidget(self.envs_view)
        self.stack.addWidget(self.updates_view)
        splitter.addWidget(self.stack)

        self.terminal_drawer = TerminalDrawer(tokens, flush_interval_ms=75, max_lines=5000)
        self.terminal_drawer.cancel_requested.connect(self.task_runner.cancel_all)
        splitter.addWidget(self.terminal_drawer)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)

        outer.addWidget(splitter, 1)

        # Status bar
        status_bar = QStatusBar()
        self.setStatusBar(status_bar)
        self.active_status_lbl = QLabel("Ready")
        status_bar.addPermanentWidget(self.active_status_lbl)

        # Wire async runner -> terminal drawer & status bar
        self.task_runner.output_received.connect(self.terminal_drawer.append_output)
        self.task_runner.active_tasks_changed.connect(self._on_active_tasks_changed)

        # Wire VM status & error notifications
        for vm in (self.apps_vm, self.envs_vm, self.updates_vm):
            vm.status_message.connect(self._show_status)
            vm.error_occurred.connect(self._show_error)

        # Cross-refresh when updates or env changes happen
        self.updates_vm.update_applied.connect(lambda _r: self.apps_vm.refresh())
        self.envs_vm.envs_changed.connect(lambda _e: self.apps_vm.refresh())

        # Live theme updates
        self.theme_manager.theme_changed.connect(self._on_theme_applied)
        self._on_theme_applied(tokens)
        self.switch_page(0)

        # Initial data load (fast SQLite read)
        self.envs_vm.refresh_envs()
        self.apps_vm.refresh()
        self.updates_vm.refresh_targets()

    def switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        tokens = self.theme_manager.tokens
        sz = QSize(17, 17)
        icon_names = ("apps", "layers", "download")
        for idx, btn in enumerate(self._nav_buttons):
            is_active = idx == index
            btn.setProperty("active", is_active)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            btn.setIcon(
                make_svg_icon(icon_names[idx], tokens.accent if is_active else tokens.text_secondary)
            )
            btn.setIconSize(sz)
        if index == 1:
            self.envs_view.refresh_app_selector()
        elif index == 2:
            self.updates_vm.refresh_targets()

    def _jump_to_create_env(self) -> None:
        self.switch_page(1)
        self.envs_view.open_create_env_dialog()

    def _on_theme_combo_changed(self, _index: int) -> None:
        mode: ThemeMode = str(self.theme_combo.currentData())  # type: ignore[assignment]
        self.theme_manager.apply(mode)
        self.broker.settings.theme = mode
        try:
            self.broker.settings.save(self.broker.paths.settings_json)
        except Exception:
            pass

    def _on_theme_applied(self, tokens: ThemeTokens) -> None:
        sz = QSize(17, 17)
        nav_specs = [
            (self.nav_apps, "apps"),
            (self.nav_envs, "layers"),
            (self.nav_updates, "download"),
        ]
        for btn, icon_name in nav_specs:
            color = tokens.accent if btn.property("active") else tokens.text_secondary
            btn.setIcon(make_svg_icon(icon_name, color))
            btn.setIconSize(sz)

        self.apps_view.apply_theme(tokens)
        self.envs_view.apply_theme(tokens)
        self.updates_view.apply_theme(tokens)
        self.terminal_drawer.apply_theme(tokens)

    def _on_active_tasks_changed(self, count: int) -> None:
        self.terminal_drawer.set_active_task_count(count)
        self.active_status_lbl.setText(f"Active Tasks: {count}" if count > 0 else "Ready")

    def _show_status(self, message: str) -> None:
        self.statusBar().showMessage(message, 6000)

    def _show_error(self, message: str) -> None:
        self.statusBar().showMessage(f"Error: {message}", 8000)
        self.terminal_drawer.append_output("ui", "stderr", f"[ERROR] {message}\n")

    def _collect_active_work_descriptions(self) -> list[str]:
        items = list(self.task_runner.active_task_titles())
        for app in self.broker.registry.list_apps():
            if self.broker.active_processes.is_app_running(app.app_id):
                label = f"Running micro-app: {app.app_id}"
                if not any(app.app_id in t for t in items):
                    items.append(label)
        return items

    def _ask_confirm_close(self, active_items: list[str]) -> bool:
        if self._confirm_close_callback is not None:
            return bool(self._confirm_close_callback(active_items))
        listing = "\n".join(f"  - {item}" for item in active_items)
        ans = QMessageBox.warning(
            self,
            "Active Tasks In Progress",
            "The following background tasks or managed micro-apps are still running:\n\n"
            f"{listing}\n\n"
            "Closing LabEnv now will cancel these tasks and cleanly terminate their child "
            "process trees. Continue closing?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return ans == QMessageBox.StandardButton.Yes

    def closeEvent(self, event: QCloseEvent) -> None:
        """Intercept close while tasks/apps are active; cancel and reap process trees safely."""
        active_items = self._collect_active_work_descriptions()
        if not active_items:
            event.accept()
            return

        if not self._ask_confirm_close(active_items):
            event.ignore()
            return

        self.task_runner.cancel_all()
        self.task_runner.wait_for_done(5000)
        self.terminal_drawer.flush_now()
        event.accept()

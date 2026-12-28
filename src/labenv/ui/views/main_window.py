"""Slim Gen-2 MainWindow with 4-page navigation, single-line Activity Bar, and on-demand log drawer."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QCloseEvent, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from labenv import APP_NAME, __version__
from labenv.core.broker import LabEnvBroker
from labenv.ui.i18n import LanguageManager
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.manager import ThemeManager
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.viewmodels.apps_vm import AppsViewModel
from labenv.ui.viewmodels.envs_vm import EnvsViewModel
from labenv.ui.viewmodels.task_runner import AsyncTaskRunner
from labenv.ui.viewmodels.updates_vm import UpdatesViewModel
from labenv.ui.views.apps_view import AppsView
from labenv.ui.views.envs_view import EnvsView
from labenv.ui.views.settings_view import SettingsView
from labenv.ui.views.updates_view import UpdatesView
from labenv.ui.widgets.terminal_drawer import TerminalDrawer

ConfirmCloseCallback = Callable[[list[str]], bool]


class MainWindow(QMainWindow):
    """Primary desktop shell: 4-item sidebar, progressive-disclosure views, and auto-opening logs."""

    def __init__(
        self,
        broker: LabEnvBroker,
        theme_manager: ThemeManager,
        *,
        language_manager: LanguageManager | None = None,
        confirm_close_callback: ConfirmCloseCallback | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.broker = broker
        self.theme_manager = theme_manager
        self.language_manager = (
            language_manager
            if language_manager is not None
            else LanguageManager(initial_mode=broker.settings.language, parent=self)
        )
        self._confirm_close_callback = confirm_close_callback
        self._available_updates_count = 0
        self._status_override = ""

        self.setWindowTitle(self._t("app.window_title", name=APP_NAME, version=__version__))
        self.resize(1120, 740)
        self.setMinimumSize(860, 560)

        self.task_runner = AsyncTaskRunner(i18n=self.language_manager, parent=self)
        self.apps_vm = AppsViewModel(broker, self.task_runner, i18n=self.language_manager, parent=self)
        self.envs_vm = EnvsViewModel(broker, self.task_runner, i18n=self.language_manager, parent=self)
        self.updates_vm = UpdatesViewModel(broker, self.task_runner, i18n=self.language_manager, parent=self)

        central = QWidget()
        central.setObjectName("CentralRoot")
        self.setCentralWidget(central)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Slim Left Sidebar (Brand + 3 primary pages + bottom Settings)
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setMinimumWidth(190)
        sidebar.setMaximumWidth(230)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(12, 16, 12, 12)
        sb_lay.setSpacing(6)

        brand = QLabel(APP_NAME)
        brand.setObjectName("BrandTitle")
        sb_lay.addWidget(brand)
        self.subtitle_lbl = QLabel(self._t("app.brand_subtitle", version=__version__))
        self.subtitle_lbl.setObjectName("BrandSubtitle")
        sb_lay.addWidget(self.subtitle_lbl)
        sb_lay.addSpacing(14)

        self.nav_apps = QPushButton()
        self.nav_apps.setObjectName("NavButton")
        self.nav_apps.clicked.connect(lambda: self.switch_page(0))
        sb_lay.addWidget(self.nav_apps)

        self.nav_envs = QPushButton()
        self.nav_envs.setObjectName("NavButton")
        self.nav_envs.clicked.connect(lambda: self.switch_page(1))
        sb_lay.addWidget(self.nav_envs)

        self.nav_updates = QPushButton()
        self.nav_updates.setObjectName("NavButton")
        self.nav_updates.clicked.connect(lambda: self.switch_page(2))
        sb_lay.addWidget(self.nav_updates)

        sb_lay.addStretch(1)

        self.nav_settings = QPushButton()
        self.nav_settings.setObjectName("NavButton")
        self.nav_settings.clicked.connect(lambda: self.switch_page(3))
        sb_lay.addWidget(self.nav_settings)

        self._nav_buttons = [self.nav_apps, self.nav_envs, self.nav_updates, self.nav_settings]
        outer.addWidget(sidebar)

        # Right side: Splitter (Pages + On-Demand Terminal Drawer) + single-line Activity Bar
        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.stack = QStackedWidget()
        tokens = self.theme_manager.tokens

        self.apps_view = AppsView(self.apps_vm, tokens, i18n=self.language_manager)
        self.envs_view = EnvsView(self.envs_vm, tokens, i18n=self.language_manager)
        self.updates_view = UpdatesView(self.updates_vm, tokens, i18n=self.language_manager)
        self.settings_view = SettingsView(
            broker, self.theme_manager, self.language_manager, self.task_runner, tokens
        )

        self.apps_view.isolate_env_requested.connect(self._jump_to_create_env)
        for widget in (self.apps_view, self.envs_view, self.updates_view, self.settings_view):
            self.stack.addWidget(widget)
        self.splitter.addWidget(self.stack)

        self.terminal_drawer = TerminalDrawer(
            tokens, flush_interval_ms=75, max_lines=5000, i18n=self.language_manager
        )
        self.terminal_drawer.cancel_requested.connect(self.task_runner.cancel_all)
        self.terminal_drawer.set_expanded(False)
        self.terminal_drawer.setVisible(False)
        self.splitter.addWidget(self.terminal_drawer)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 1)
        right_lay.addWidget(self.splitter, 1)

        # Single-line Activity Bar
        self.activity_bar = QFrame()
        self.activity_bar.setObjectName("ActivityBar")
        ab_lay = QHBoxLayout(self.activity_bar)
        ab_lay.setContentsMargins(12, 4, 12, 4)
        ab_lay.setSpacing(8)
        self.active_status_lbl = QLabel(self._t("status.ready"))
        self.active_status_lbl.setObjectName("MutedLabel")
        ab_lay.addWidget(self.active_status_lbl, 1)

        self.cancel_tasks_btn = QPushButton()
        self.cancel_tasks_btn.setObjectName("DangerButton")
        self.cancel_tasks_btn.setVisible(False)
        self.cancel_tasks_btn.clicked.connect(self.task_runner.cancel_all)
        ab_lay.addWidget(self.cancel_tasks_btn)

        self.toggle_log_btn = QPushButton()
        self.toggle_log_btn.clicked.connect(self.toggle_logs_drawer)
        ab_lay.addWidget(self.toggle_log_btn)
        right_lay.addWidget(self.activity_bar)
        outer.addWidget(right, 1)

        # Wire runner, VMs, and live theme/language signals
        self.task_runner.output_received.connect(self.terminal_drawer.append_output)
        self.task_runner.active_tasks_changed.connect(self._on_active_tasks_changed)
        self.task_runner.task_finished.connect(self._on_task_finished)

        for src in (self.apps_vm, self.envs_vm, self.updates_vm, self.settings_view):
            src.status_message.connect(self._show_status)
            src.error_occurred.connect(self._show_error)

        self.settings_view.offline_changed.connect(lambda _f: self.updates_vm.refresh_targets())
        self.updates_vm.targets_changed.connect(lambda _r: self._refresh_updates_badge())
        self.updates_vm.check_completed.connect(lambda _r: self._refresh_updates_badge())
        self.updates_vm.update_applied.connect(lambda _r: self.apps_vm.refresh())
        self.envs_vm.envs_changed.connect(lambda _e: self.apps_vm.refresh())

        self.theme_manager.theme_changed.connect(self._on_theme_applied)
        self.language_manager.language_changed.connect(lambda _loc: self.retranslate_ui())

        self._on_theme_applied(tokens)
        self.retranslate_ui()
        self.switch_page(0)

        self.envs_vm.refresh_envs()
        self.apps_vm.refresh()
        self.updates_vm.refresh_targets()

    # Clean compatibility delegates into SettingsView
    @property
    def theme_combo(self) -> QComboBox:
        return self.settings_view.theme_combo

    @property
    def lang_combo(self) -> QComboBox:
        return self.settings_view.lang_combo

    @property
    def offline_check(self) -> QCheckBox:
        return self.settings_view.offline_check

    @property
    def export_diag_btn(self) -> QPushButton:
        return self.settings_view.export_diag_btn

    def export_diagnostics(self, dest: Path | str | None = None) -> Path | None:
        return self.settings_view.export_diagnostics(dest)

    def _t(self, key: str, **kwargs: object) -> str:
        return self.language_manager.t(key, **kwargs)

    def switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        tokens = self.theme_manager.tokens
        sz = QSize(17, 17)
        icon_names = ("apps", "layers", "download", "settings")
        for idx, btn in enumerate(self._nav_buttons):
            is_active = idx == index
            btn.setProperty("active", is_active)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            btn.setIcon(make_svg_icon(icon_names[idx], tokens.accent if is_active else tokens.text_secondary))
            btn.setIconSize(sz)
        if index == 2:
            self.updates_vm.refresh_targets()

    def _jump_to_create_env(self) -> None:
        self.switch_page(1)
        self.envs_view.switch_segment(0)
        self.envs_view.open_create_env_dialog()

    def _refresh_updates_badge(self) -> None:
        count = 0
        for row in self.updates_view.rows:
            chk = self.updates_vm.get_last_check(row.target_type, row.target_id)
            if chk and chk.status == "update_available":
                count += 1
        self._available_updates_count = count
        base = self._t("nav.updates")
        self.nav_updates.setText(f"{base} ({count})" if count > 0 else base)

    def open_logs_drawer(self, *, scroll_to_bottom: bool = False) -> None:
        self.terminal_drawer.setVisible(True)
        self.terminal_drawer.set_expanded(True)
        if scroll_to_bottom:
            self.terminal_drawer.flush_now()
            cursor = self.terminal_drawer.console.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            self.terminal_drawer.console.setTextCursor(cursor)
            sb = self.terminal_drawer.console.verticalScrollBar()
            sb.setValue(sb.maximum())
        self.toggle_log_btn.setText(self._t("activity.hide_logs"))

    def toggle_logs_drawer(self) -> None:
        if self.terminal_drawer.isVisible():
            self.terminal_drawer.setVisible(False)
            self.terminal_drawer.set_expanded(False)
            self.toggle_log_btn.setText(self._t("activity.view_logs"))
        else:
            self.open_logs_drawer(scroll_to_bottom=True)

    def _on_task_finished(self, _task_id: str, ok: bool, _payload: object) -> None:
        if not ok:
            self.open_logs_drawer(scroll_to_bottom=True)

    def _on_active_tasks_changed(self, count: int) -> None:
        self.terminal_drawer.set_active_task_count(count)
        self.cancel_tasks_btn.setVisible(count > 0)
        self.cancel_tasks_btn.setEnabled(count > 0)
        if count > 0:
            titles = self.task_runner.active_task_titles()
            label = titles[0] if len(titles) == 1 else self._t("status.active_tasks", count=count)
            self.active_status_lbl.setText(label)
        else:
            self.active_status_lbl.setText(self._status_override or self._t("status.ready"))

    def _show_status(self, message: str) -> None:
        self._status_override = message
        self.active_status_lbl.setText(message)
        self.active_status_lbl.setToolTip(message)

    def _show_error(self, message: str) -> None:
        formatted = self._t("status.error_prefix", message=message)
        self._status_override = formatted
        self.active_status_lbl.setText(formatted)
        self.active_status_lbl.setToolTip(formatted)
        self.terminal_drawer.append_output("ui", "stderr", f"[ERROR] {message}\n")
        self.open_logs_drawer(scroll_to_bottom=True)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self._t("app.window_title", name=APP_NAME, version=__version__))
        self.subtitle_lbl.setText(self._t("app.brand_subtitle", version=__version__))
        self.nav_apps.setText(self._t("nav.apps"))
        self.nav_envs.setText(self._t("nav.envs"))
        self._refresh_updates_badge()
        self.nav_settings.setText(self._t("nav.settings"))
        self.cancel_tasks_btn.setText(self._t("terminal.cancel"))
        self.toggle_log_btn.setText(
            self._t("activity.hide_logs" if self.terminal_drawer.isVisible() else "activity.view_logs")
        )
        self._on_active_tasks_changed(self.task_runner.active_task_count())
        self.apps_view.retranslate_ui()
        self.envs_view.retranslate_ui()
        self.updates_view.retranslate_ui()
        self.settings_view.retranslate_ui()
        self.terminal_drawer.retranslate_ui()

    def _on_theme_applied(self, tokens: ThemeTokens) -> None:
        sz = QSize(17, 17)
        for btn, name in (
            (self.nav_apps, "apps"),
            (self.nav_envs, "layers"),
            (self.nav_updates, "download"),
            (self.nav_settings, "settings"),
        ):
            color = tokens.accent if btn.property("active") else tokens.text_secondary
            btn.setIcon(make_svg_icon(name, color))
            btn.setIconSize(sz)
        self.toggle_log_btn.setIcon(make_svg_icon("terminal", tokens.text_secondary))
        self.toggle_log_btn.setIconSize(QSize(15, 15))
        self.cancel_tasks_btn.setIcon(make_svg_icon("stop", tokens.danger))
        self.cancel_tasks_btn.setIconSize(QSize(14, 14))
        self.apps_view.apply_theme(tokens)
        self.envs_view.apply_theme(tokens)
        self.updates_view.apply_theme(tokens)
        self.settings_view.apply_theme(tokens)
        self.terminal_drawer.apply_theme(tokens)

    def _collect_active_work_descriptions(self) -> list[str]:
        items = list(self.task_runner.active_task_titles())
        for app in self.broker.registry.list_apps():
            if self.broker.active_processes.is_app_running(app.app_id):
                label = self._t("dialog.close.running_app", app_id=app.app_id)
                if not any(app.app_id in t for t in items):
                    items.append(label)
        return items

    def _ask_confirm_close(self, active_items: list[str]) -> bool:
        if self._confirm_close_callback is not None:
            return bool(self._confirm_close_callback(active_items))
        listing = "\n".join(f"  - {item}" for item in active_items)
        ans = QMessageBox.warning(
            self,
            self._t("dialog.close.title"),
            self._t("dialog.close.body", listing=listing),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return ans == QMessageBox.StandardButton.Yes

    def closeEvent(self, event: QCloseEvent) -> None:
        active_items = self._collect_active_work_descriptions()
        if not active_items:
            self.envs_view.wait_idle()
            event.accept()
            return
        if not self._ask_confirm_close(active_items):
            event.ignore()
            return
        self.task_runner.cancel_all()
        self.task_runner.wait_for_done(5000)
        self.envs_view.wait_idle()
        self.terminal_drawer.flush_now()
        event.accept()

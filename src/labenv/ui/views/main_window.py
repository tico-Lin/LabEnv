"""Unified LabEnv MainWindow with sidebar navigation, live theme sync, throttled terminal,
and closeEvent lifecycle protection against orphan subprocesses."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QCloseEvent, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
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
from labenv.core.config import LanguageMode, ThemeMode, UiMode
from labenv.core.i18n import LOCALE_AUTONYMS, SUPPORTED_LOCALES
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
from labenv.ui.views.updates_view import UpdatesView
from labenv.ui.widgets.terminal_drawer import TerminalDrawer

ConfirmCloseCallback = Callable[[list[str]], bool]


class MainWindow(QMainWindow):
    """Primary desktop window orchestrating MVVM views, live themes, live i18n, and safe shutdown."""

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

        self.setWindowTitle(
            self._t("app.window_title", name=APP_NAME, version=__version__)
        )
        self.resize(1120, 740)
        self.setMinimumSize(860, 560)

        # Dedicated MVVM async runner + ViewModels
        self.task_runner = AsyncTaskRunner(i18n=self.language_manager, parent=self)
        self.apps_vm = AppsViewModel(
            broker, self.task_runner, i18n=self.language_manager, parent=self
        )
        self.envs_vm = EnvsViewModel(
            broker, self.task_runner, i18n=self.language_manager, parent=self
        )
        self.updates_vm = UpdatesViewModel(
            broker, self.task_runner, i18n=self.language_manager, parent=self
        )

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

        self.subtitle_lbl = QLabel(self._t("app.brand_subtitle", version=__version__))
        self.subtitle_lbl.setObjectName("BrandSubtitle")
        sb_lay.addWidget(self.subtitle_lbl)
        sb_lay.addSpacing(12)

        self.nav_apps = QPushButton(self._t("nav.apps"))
        self.nav_apps.setObjectName("NavButton")
        self.nav_apps.clicked.connect(lambda: self.switch_page(0))
        sb_lay.addWidget(self.nav_apps)

        self.nav_envs = QPushButton(self._t("nav.envs"))
        self.nav_envs.setObjectName("NavButton")
        self.nav_envs.clicked.connect(lambda: self.switch_page(1))
        sb_lay.addWidget(self.nav_envs)

        self.nav_updates = QPushButton(self._t("nav.updates"))
        self.nav_updates.setObjectName("NavButton")
        self.nav_updates.clicked.connect(lambda: self.switch_page(2))
        sb_lay.addWidget(self.nav_updates)

        self._nav_buttons = [self.nav_apps, self.nav_envs, self.nav_updates]
        sb_lay.addStretch(1)

        # Theme switcher (Light / Dark / Follow System)
        self.theme_lbl = QLabel(self._t("theme.label"))
        self.theme_lbl.setObjectName("MutedLabel")
        sb_lay.addWidget(self.theme_lbl)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem(self._t("theme.system"), "system")
        self.theme_combo.addItem(self._t("theme.light"), "light")
        self.theme_combo.addItem(self._t("theme.dark"), "dark")
        initial_idx = self.theme_combo.findData(self.theme_manager.mode)
        if initial_idx >= 0:
            self.theme_combo.setCurrentIndex(initial_idx)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_combo_changed)
        sb_lay.addWidget(self.theme_combo)

        sb_lay.addSpacing(6)

        # Language switcher (System Auto + 7 built-in locales)
        lang_hdr = QHBoxLayout()
        lang_hdr.setContentsMargins(0, 0, 0, 0)
        lang_hdr.setSpacing(6)
        self.lang_icon_lbl = QLabel()
        self.lang_icon_lbl.setFixedSize(14, 14)
        lang_hdr.addWidget(self.lang_icon_lbl)
        self.lang_lbl = QLabel(self._t("lang.label"))
        self.lang_lbl.setObjectName("MutedLabel")
        lang_hdr.addWidget(self.lang_lbl)
        lang_hdr.addStretch(1)
        sb_lay.addLayout(lang_hdr)

        self.lang_combo = QComboBox()
        self.lang_combo.addItem(self._t("lang.system"), "system")
        for code in SUPPORTED_LOCALES:
            self.lang_combo.addItem(LOCALE_AUTONYMS[code], code)
        self._last_persisted_lang: str | None = broker.settings.language
        initial_lang_idx = self.lang_combo.findData(self.language_manager.mode)
        if initial_lang_idx >= 0:
            self.lang_combo.setCurrentIndex(initial_lang_idx)
        self.lang_combo.activated.connect(self._on_lang_combo_changed)
        self.lang_combo.currentIndexChanged.connect(self._on_lang_combo_changed)
        sb_lay.addWidget(self.lang_combo)

        # Simple / Pro Mode toggle
        self.pro_mode_check = QCheckBox(self._t("ui_mode.advanced_label"))
        self.pro_mode_check.setToolTip(self._t("ui_mode.advanced_tooltip"))
        self.pro_mode_check.setChecked(broker.settings.ui_mode == "advanced")
        self.pro_mode_check.toggled.connect(self._on_pro_mode_toggled)
        sb_lay.addWidget(self.pro_mode_check)

        # Offline mode toggle and diagnostics export
        self.offline_check = QCheckBox(self._t("offline.label"))
        self.offline_check.setChecked(bool(broker.settings.offline_mode))
        self.offline_check.toggled.connect(self._on_offline_toggled)
        sb_lay.addWidget(self.offline_check)

        self.export_diag_btn = QPushButton(self._t("doctor.export_btn"))
        self.export_diag_btn.clicked.connect(self.export_diagnostics)
        sb_lay.addWidget(self.export_diag_btn)

        outer.addWidget(sidebar)

        # Right side: vertical splitter (Stacked Views + Throttled Terminal Drawer)
        splitter = QSplitter(Qt.Orientation.Vertical)
        self.stack = QStackedWidget()

        tokens = self.theme_manager.tokens
        self.apps_view = AppsView(self.apps_vm, tokens, i18n=self.language_manager)
        self.envs_view = EnvsView(self.envs_vm, tokens, i18n=self.language_manager)
        self.updates_view = UpdatesView(self.updates_vm, tokens, i18n=self.language_manager)

        self.apps_view.isolate_env_requested.connect(self._jump_to_create_env)

        self.stack.addWidget(self.apps_view)
        self.stack.addWidget(self.envs_view)
        self.stack.addWidget(self.updates_view)
        splitter.addWidget(self.stack)

        self.terminal_drawer = TerminalDrawer(
            tokens,
            flush_interval_ms=75,
            max_lines=5000,
            i18n=self.language_manager,
        )
        self.terminal_drawer.cancel_requested.connect(self.task_runner.cancel_all)
        splitter.addWidget(self.terminal_drawer)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)

        outer.addWidget(splitter, 1)

        # Status bar
        status_bar = QStatusBar()
        self.setStatusBar(status_bar)
        self.active_status_lbl = QLabel(self._t("status.ready"))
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

        # Live theme & language updates
        self.theme_manager.theme_changed.connect(self._on_theme_applied)
        self.language_manager.language_changed.connect(lambda _loc: self.retranslate_ui())
        self._on_theme_applied(tokens)
        self.switch_page(0)

        # Initial data load (fast SQLite read)
        self.envs_vm.refresh_envs()
        self.apps_vm.refresh()
        self.updates_vm.refresh_targets()
        self.apply_ui_mode(broker.settings.ui_mode)

    def _t(self, key: str, **kwargs: object) -> str:
        return self.language_manager.t(key, **kwargs)

    def apply_ui_mode(self, mode: UiMode) -> None:
        advanced = mode == "advanced"
        self.offline_check.setVisible(advanced)
        self.export_diag_btn.setVisible(advanced)
        # Keep terminal_drawer mounted so signals/console output work in both modes;
        # collapse by default in Simple mode and expand in Pro mode.
        self.terminal_drawer.set_expanded(advanced)
        self.apps_view.set_advanced_mode(advanced)
        self.envs_view.set_advanced_mode(advanced)
        self.updates_view.set_advanced_mode(advanced)
        if self.pro_mode_check.isChecked() != advanced:
            self.pro_mode_check.blockSignals(True)
            self.pro_mode_check.setChecked(advanced)
            self.pro_mode_check.blockSignals(False)

    def _persist_settings(self) -> bool:
        try:
            self.broker.settings.save(self.broker.paths.settings_json)
            return True
        except Exception as exc:
            self._show_error(self._t("lang.save_failed", error=exc))
            return False

    def _on_pro_mode_toggled(self, checked: bool) -> None:
        mode: UiMode = "advanced" if checked else "simple"
        self.broker.settings.ui_mode = mode
        self._persist_settings()
        self.apply_ui_mode(mode)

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
        raw = self.theme_combo.currentData()
        if raw is None:
            return
        mode: ThemeMode = str(raw)  # type: ignore[assignment]
        self.theme_manager.apply(mode)
        self.broker.settings.theme = mode
        self._persist_settings()

    def _on_lang_combo_changed(self, index: int) -> None:
        raw = self.lang_combo.itemData(index) if index >= 0 else None
        if raw is None:
            raw = self.lang_combo.currentData()
        if raw is None:
            return
        mode: LanguageMode = str(raw)  # type: ignore[assignment]
        if mode == self.language_manager.mode and self._last_persisted_lang == mode:
            return
        resolved = self.language_manager.apply(mode)
        self.broker.settings.language = mode
        if self._persist_settings():
            self._last_persisted_lang = mode
            self._show_status(
                self._t("lang.switched", language=LOCALE_AUTONYMS.get(resolved, resolved))
            )

    def _on_offline_toggled(self, flag: bool) -> None:
        self.broker.set_offline_mode(flag, persist=False)
        self._persist_settings()
        self._show_status(self._t("offline.status_on" if flag else "offline.status_off"))
        self.updates_vm.refresh_targets()

    def export_diagnostics(self, dest: Path | str | None = None) -> Path | None:
        """Write a redacted diagnostics JSON file (Qt DPI info is attached here)."""
        from labenv.core import doctor

        if dest is None:
            chosen, _ = QFileDialog.getSaveFileName(
                self, self._t("doctor.export_title"), "labenv-diagnostics.json", "JSON (*.json)"
            )
            if not chosen:
                return None
            dest = chosen
        screen = QGuiApplication.primaryScreen()
        extra = {
            "qt_device_pixel_ratio": screen.devicePixelRatio() if screen else None,
            "qt_logical_dpi": screen.logicalDotsPerInch() if screen else None,
            "theme": self.theme_manager.mode,
        }
        report = doctor.collect_report(self.broker, extra=extra)
        written = doctor.export_report(report, Path(dest))
        self._show_status(self._t("doctor.exported", path=written))
        return written

    def retranslate_ui(self) -> None:
        """Retranslate all visible labels, navigation, selectors, and child views immediately."""
        self.pro_mode_check.setText(self._t("ui_mode.advanced_label"))
        self.pro_mode_check.setToolTip(self._t("ui_mode.advanced_tooltip"))
        self.offline_check.setText(self._t("offline.label"))
        self.offline_check.setToolTip(self._t("offline.tooltip"))
        self.export_diag_btn.setText(self._t("doctor.export_btn"))
        self.setWindowTitle(self._t("app.window_title", name=APP_NAME, version=__version__))
        self.subtitle_lbl.setText(self._t("app.brand_subtitle", version=__version__))
        self.nav_apps.setText(self._t("nav.apps"))
        self.nav_envs.setText(self._t("nav.envs"))
        self.nav_updates.setText(self._t("nav.updates"))

        self.theme_lbl.setText(self._t("theme.label"))
        self.theme_combo.blockSignals(True)
        for idx, key in ((0, "theme.system"), (1, "theme.light"), (2, "theme.dark")):
            self.theme_combo.setItemText(idx, self._t(key))
        self.theme_combo.blockSignals(False)

        self.lang_lbl.setText(self._t("lang.label"))
        self.lang_combo.blockSignals(True)
        self.lang_combo.setItemText(0, self._t("lang.system"))
        self.lang_combo.blockSignals(False)

        self._on_active_tasks_changed(self.task_runner.active_task_count())
        self.apps_view.retranslate_ui()
        self.envs_view.retranslate_ui()
        self.updates_view.retranslate_ui()
        self.terminal_drawer.retranslate_ui()
        self.updates_vm.refresh_targets()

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

        self.lang_icon_lbl.setPixmap(
            make_svg_icon("globe", tokens.text_secondary).pixmap(QSize(14, 14))
        )

        self.apps_view.apply_theme(tokens)
        self.envs_view.apply_theme(tokens)
        self.updates_view.apply_theme(tokens)
        self.terminal_drawer.apply_theme(tokens)

    def _on_active_tasks_changed(self, count: int) -> None:
        self.terminal_drawer.set_active_task_count(count)
        self.active_status_lbl.setText(
            self._t("status.active_tasks", count=count) if count > 0 else self._t("status.ready")
        )

    def _show_status(self, message: str) -> None:
        self.statusBar().showMessage(message, 6000)

    def _show_error(self, message: str) -> None:
        self.statusBar().showMessage(self._t("status.error_prefix", message=message), 8000)
        self.terminal_drawer.append_output("ui", "stderr", f"[ERROR] {message}\n")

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

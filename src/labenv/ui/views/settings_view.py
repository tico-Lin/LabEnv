"""Dedicated Settings view (Appearance & Language / Network & Cache / Diagnostics & Maintenance)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from labenv import __version__
from labenv.core.broker import LabEnvBroker
from labenv.core.config import LanguageMode, ThemeMode
from labenv.core.i18n import LOCALE_AUTONYMS, SUPPORTED_LOCALES
from labenv.ui.i18n import LanguageManager
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.manager import ThemeManager
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.viewmodels.task_runner import AsyncTaskRunner


class SettingsView(QWidget):
    """Houses theme, 7-language selector, offline mode, uv cache prune, and redacted diagnostics."""

    offline_changed = Signal(bool)
    status_message = Signal(str)
    error_occurred = Signal(str)

    def __init__(
        self,
        broker: LabEnvBroker,
        theme_manager: ThemeManager,
        language_manager: LanguageManager,
        task_runner: AsyncTaskRunner,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.broker = broker
        self.theme_manager = theme_manager
        self.language_manager = language_manager
        self.tasks = task_runner
        self._tokens = tokens
        self._last_persisted_lang: str | None = broker.settings.language

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 12)
        outer.setSpacing(10)

        self.title_lbl = QLabel()
        self.title_lbl.setObjectName("PageTitle")
        outer.addWidget(self.title_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        inner.setObjectName("ScrollContent")
        body = QVBoxLayout(inner)
        body.setContentsMargins(0, 0, 4, 0)
        body.setSpacing(12)

        # Card 1: Appearance & Language
        card_app = QFrame()
        card_app.setObjectName("Card")
        c1_lay = QVBoxLayout(card_app)
        c1_lay.setContentsMargins(16, 14, 16, 14)
        c1_lay.setSpacing(10)
        self.sec_appearance_lbl = QLabel()
        self.sec_appearance_lbl.setObjectName("SectionTitle")
        c1_lay.addWidget(self.sec_appearance_lbl)

        form1 = QFormLayout()
        form1.setSpacing(10)
        self.theme_lbl = QLabel()
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("", "system")
        self.theme_combo.addItem("", "light")
        self.theme_combo.addItem("", "dark")
        t_idx = self.theme_combo.findData(self.theme_manager.mode)
        if t_idx >= 0:
            self.theme_combo.setCurrentIndex(t_idx)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_combo_changed)
        form1.addRow(self.theme_lbl, self.theme_combo)

        lang_row_lbl = QWidget()
        lr_lay = QHBoxLayout(lang_row_lbl)
        lr_lay.setContentsMargins(0, 0, 0, 0)
        lr_lay.setSpacing(6)
        self.lang_icon_lbl = QLabel()
        self.lang_icon_lbl.setFixedSize(14, 14)
        lr_lay.addWidget(self.lang_icon_lbl)
        self.lang_lbl = QLabel()
        lr_lay.addWidget(self.lang_lbl)

        self.lang_combo = QComboBox()
        self.lang_combo.addItem("", "system")
        for code in SUPPORTED_LOCALES:
            self.lang_combo.addItem(LOCALE_AUTONYMS[code], code)
        l_idx = self.lang_combo.findData(self.language_manager.mode)
        if l_idx >= 0:
            self.lang_combo.setCurrentIndex(l_idx)
        self.lang_combo.activated.connect(self._on_lang_combo_changed)
        self.lang_combo.currentIndexChanged.connect(self._on_lang_combo_changed)
        form1.addRow(lang_row_lbl, self.lang_combo)
        c1_lay.addLayout(form1)
        body.addWidget(card_app)

        # Card 2: Network & Cache
        card_net = QFrame()
        card_net.setObjectName("Card")
        c2_lay = QVBoxLayout(card_net)
        c2_lay.setContentsMargins(16, 14, 16, 14)
        c2_lay.setSpacing(10)
        self.sec_network_lbl = QLabel()
        self.sec_network_lbl.setObjectName("SectionTitle")
        c2_lay.addWidget(self.sec_network_lbl)

        self.offline_check = QCheckBox()
        self.offline_check.setChecked(bool(broker.settings.offline_mode))
        self.offline_check.toggled.connect(self._on_offline_toggled)
        c2_lay.addWidget(self.offline_check)

        cache_row = QHBoxLayout()
        self.cache_hint_lbl = QLabel()
        self.cache_hint_lbl.setObjectName("MutedLabel")
        self.cache_hint_lbl.setWordWrap(True)
        cache_row.addWidget(self.cache_hint_lbl, 1)
        self.prune_cache_btn = QPushButton()
        self.prune_cache_btn.clicked.connect(self.prune_uv_cache)
        cache_row.addWidget(self.prune_cache_btn)
        c2_lay.addLayout(cache_row)
        body.addWidget(card_net)

        # Card 3: Diagnostics & Maintenance
        card_diag = QFrame()
        card_diag.setObjectName("Card")
        c3_lay = QVBoxLayout(card_diag)
        c3_lay.setContentsMargins(16, 14, 16, 14)
        c3_lay.setSpacing(10)
        self.sec_diag_lbl = QLabel()
        self.sec_diag_lbl.setObjectName("SectionTitle")
        c3_lay.addWidget(self.sec_diag_lbl)

        form3 = QFormLayout()
        form3.setSpacing(8)
        self.ver_key_lbl = QLabel()
        self.version_val_lbl = QLabel(f"LabEnv v{__version__}")
        self.version_val_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form3.addRow(self.ver_key_lbl, self.version_val_lbl)

        self.data_key_lbl = QLabel()
        data_root_str = str(broker.paths.root)
        self.data_dir_val_lbl = QLabel(data_root_str)
        self.data_dir_val_lbl.setWordWrap(True)
        self.data_dir_val_lbl.setToolTip(data_root_str)
        self.data_dir_val_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form3.addRow(self.data_key_lbl, self.data_dir_val_lbl)
        c3_lay.addLayout(form3)

        diag_row = QHBoxLayout()
        self.export_diag_btn = QPushButton()
        self.export_diag_btn.clicked.connect(lambda: self.export_diagnostics())
        diag_row.addWidget(self.export_diag_btn)
        diag_row.addStretch(1)
        c3_lay.addLayout(diag_row)
        body.addWidget(card_diag)

        body.addStretch(1)
        scroll.setWidget(inner)
        outer.addWidget(scroll, 1)

        self.apply_theme(tokens)
        self.retranslate_ui()

    def _t(self, key: str, **kwargs: object) -> str:
        return self.language_manager.t(key, **kwargs)

    def _persist_settings(self) -> bool:
        try:
            self.broker.settings.save(self.broker.paths.settings_json)
            return True
        except Exception as exc:
            self.error_occurred.emit(self._t("lang.save_failed", error=exc))
            return False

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
            self.status_message.emit(
                self._t("lang.switched", language=LOCALE_AUTONYMS.get(resolved, resolved))
            )

    def _on_offline_toggled(self, flag: bool) -> None:
        self.broker.set_offline_mode(flag, persist=False)
        self._persist_settings()
        self.status_message.emit(self._t("offline.status_on" if flag else "offline.status_off"))
        self.offline_changed.emit(flag)

    def prune_uv_cache(self) -> str:
        return self.tasks.submit(
            self._t("scan.prune_btn"),
            lambda _ctx: self.broker.uv.cache_prune(),
            on_success=lambda _out: self.status_message.emit(self._t("scan.prune_done")),
            on_error=lambda e: self.error_occurred.emit(self._t("scan.error", message=e)),
        )

    def export_diagnostics(self, dest: Path | str | None = None) -> Path | None:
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
        self.status_message.emit(self._t("doctor.exported", path=written))
        return written

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        sz = QSize(15, 15)
        self.lang_icon_lbl.setPixmap(make_svg_icon("globe", tokens.text_secondary).pixmap(QSize(14, 14)))
        self.prune_cache_btn.setIcon(make_svg_icon("trash", tokens.text_secondary))
        self.prune_cache_btn.setIconSize(sz)
        self.export_diag_btn.setIcon(make_svg_icon("download", tokens.text_secondary))
        self.export_diag_btn.setIconSize(sz)

    def retranslate_ui(self) -> None:
        self.title_lbl.setText(self._t("settings.title"))
        self.sec_appearance_lbl.setText(self._t("settings.sec.appearance"))
        self.sec_network_lbl.setText(self._t("settings.sec.network"))
        self.sec_diag_lbl.setText(self._t("settings.sec.diagnostics"))
        self.theme_lbl.setText(self._t("theme.label"))
        self.theme_combo.blockSignals(True)
        for idx, key in ((0, "theme.system"), (1, "theme.light"), (2, "theme.dark")):
            self.theme_combo.setItemText(idx, self._t(key))
        self.theme_combo.blockSignals(False)
        self.lang_lbl.setText(self._t("lang.label"))
        self.lang_combo.blockSignals(True)
        self.lang_combo.setItemText(0, self._t("lang.system"))
        self.lang_combo.blockSignals(False)
        self.offline_check.setText(self._t("offline.label"))
        self.offline_check.setToolTip(self._t("offline.tooltip"))
        self.cache_hint_lbl.setText(self._t("settings.cache_hint"))
        self.prune_cache_btn.setText(self._t("scan.prune_btn"))
        self.ver_key_lbl.setText(self._t("settings.version_label"))
        self.data_key_lbl.setText(self._t("settings.data_dir_label"))
        self.export_diag_btn.setText(self._t("doctor.export_btn"))

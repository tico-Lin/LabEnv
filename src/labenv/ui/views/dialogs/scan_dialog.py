"""Thin compatibility wrapper embedding DiskScanPanel inside a QDialog."""

from __future__ import annotations

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QDialog, QVBoxLayout, QWidget

from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.views.envs.disk_scan_panel import DiskScanPanel


class ScanDialog(QDialog):
    """Lightweight modal wrapper kept for callers referencing ScanDialog directly."""

    COL_KIND = DiskScanPanel.COL_KIND
    COL_PATH = DiskScanPanel.COL_PATH
    COL_PYTHON = DiskScanPanel.COL_PYTHON
    COL_SIZE = DiskScanPanel.COL_SIZE
    COL_STATE = DiskScanPanel.COL_STATE
    COL_SOURCE = DiskScanPanel.COL_SOURCE

    def __init__(
        self,
        broker,
        *,
        tokens: ThemeTokens | None = None,
        i18n: LanguageManager | I18nCatalog | None = None,
        on_adopted=None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._i18n = coerce_i18n(i18n)
        self.setMinimumSize(900, 520)
        lay = QVBoxLayout(self)
        self.panel = DiskScanPanel(broker, tokens=tokens, i18n=self._i18n, parent=self)
        if on_adopted is not None:
            self.panel.env_adopted.connect(on_adopted)
        lay.addWidget(self.panel)
        self.setWindowTitle(self._i18n.t("scan.title"))

    def __getattr__(self, name: str):
        return getattr(self.panel, name)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self.panel.apply_theme(tokens)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self._i18n.t("scan.title"))
        self.panel.retranslate_ui()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.panel.wait_idle()
        super().closeEvent(event)

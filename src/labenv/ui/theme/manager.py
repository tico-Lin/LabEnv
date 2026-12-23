"""Live Light / Dark / System theme manager synced with OS colorScheme and settings.json."""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from labenv.core.config import ThemeMode
from labenv.ui.theme.stylesheet import build_stylesheet
from labenv.ui.theme.tokens import DARK_TOKENS, LIGHT_TOKENS, ThemeTokens


class ThemeManager(QObject):
    """Controls live Light/Dark/System theme switching and emits theme_changed(ThemeTokens)."""

    theme_changed = Signal(object)

    def __init__(self, initial_mode: ThemeMode = "system", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._mode: ThemeMode = initial_mode
        self._tokens: ThemeTokens = self._resolve_tokens(initial_mode)

        hints = QGuiApplication.styleHints()
        if hints is not None and hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(self._on_system_scheme_changed)

    @property
    def mode(self) -> ThemeMode:
        return self._mode

    @property
    def tokens(self) -> ThemeTokens:
        return self._tokens

    @staticmethod
    def _detect_system_dark() -> bool:
        hints = QGuiApplication.styleHints()
        if hints is not None and hasattr(hints, "colorScheme"):
            return hints.colorScheme() == Qt.ColorScheme.Dark
        return False

    def _resolve_tokens(self, mode: ThemeMode) -> ThemeTokens:
        if mode == "dark":
            return DARK_TOKENS
        if mode == "light":
            return LIGHT_TOKENS
        return DARK_TOKENS if self._detect_system_dark() else LIGHT_TOKENS

    def apply(self, mode: ThemeMode | None = None) -> ThemeTokens:
        if mode is not None:
            self._mode = mode
        self._tokens = self._resolve_tokens(self._mode)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setStyleSheet(build_stylesheet(self._tokens))
        self.theme_changed.emit(self._tokens)
        return self._tokens

    def _on_system_scheme_changed(self, _scheme: object) -> None:
        if self._mode == "system":
            self.apply("system")

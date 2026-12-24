"""Qt live LanguageManager wrapping pure-Python I18nCatalog for instant UI retranslation."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from labenv.core.i18n import (
    I18nCatalog,
    LOCALE_AUTONYMS,
    SUPPORTED_LOCALES,
    VALID_LANGUAGE_MODES,
)


def coerce_i18n(i18n: LanguageManager | I18nCatalog | None) -> I18nCatalog:
    """Return a usable I18nCatalog from either a LanguageManager, I18nCatalog, or None."""
    if isinstance(i18n, LanguageManager):
        return i18n.catalog
    if isinstance(i18n, I18nCatalog):
        return i18n
    return I18nCatalog("en")


class LanguageManager(QObject):
    """Controls live language switching and emits ``language_changed(resolved_locale)``."""

    language_changed = Signal(str)

    def __init__(self, initial_mode: str = "system", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._catalog = I18nCatalog(initial_mode)

    @property
    def catalog(self) -> I18nCatalog:
        return self._catalog

    @property
    def mode(self) -> str:
        return self._catalog.mode

    @property
    def locale(self) -> str:
        return self._catalog.locale

    def apply(self, mode: str | None = None) -> str:
        if mode is not None:
            resolved = self._catalog.set_language(mode)
        else:
            resolved = self._catalog.locale
        self.language_changed.emit(resolved)
        return resolved

    def t(self, key: str, **kwargs: object) -> str:
        return self._catalog.t(key, **kwargs)


__all__ = [
    "LanguageManager",
    "I18nCatalog",
    "LOCALE_AUTONYMS",
    "SUPPORTED_LOCALES",
    "VALID_LANGUAGE_MODES",
    "coerce_i18n",
]

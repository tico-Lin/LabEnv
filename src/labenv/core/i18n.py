"""Zero-Qt internationalization (i18n) engine supporting 7 built-in languages.

Supported locales:
- ``en``    (English - canonical fallback)
- ``zh-TW`` (Traditional Chinese / 繁體中文)
- ``zh-CN`` (Simplified Chinese / 简体中文)
- ``ja``    (Japanese / 日本語)
- ``ko``    (Korean / 한국어)
- ``de``    (German / Deutsch)
- ``fr``    (French / Français)
"""

from __future__ import annotations

import ctypes
import functools
import importlib.resources
import json
import locale as _stdlib_locale
import os
import sys
import threading

from labenv.core.errors import ValidationError

LANG_ENV_VAR = "LABENV_LANG"

SUPPORTED_LOCALES: tuple[str, ...] = ("en", "zh-TW", "zh-CN", "ja", "ko", "de", "fr")
VALID_LANGUAGE_MODES: frozenset[str] = frozenset({"system", *SUPPORTED_LOCALES})

LOCALE_AUTONYMS: dict[str, str] = {
    "en": "English",
    "zh-TW": "繁體中文",
    "zh-CN": "简体中文",
    "ja": "日本語",
    "ko": "한국어",
    "de": "Deutsch",
    "fr": "Français",
}

# Windows UI Language LCIDs (GetUserDefaultUILanguage) -> LabEnv locale code.
_WINDOWS_LCID_MAP: dict[int, str] = {
    # Traditional Chinese (Taiwan, Hong Kong SAR, Macao SAR)
    0x0404: "zh-TW",
    0x0C04: "zh-TW",
    0x1404: "zh-TW",
    # Simplified Chinese (PRC, Singapore)
    0x0804: "zh-CN",
    0x1004: "zh-CN",
    # Japanese
    0x0411: "ja",
    # Korean
    0x0412: "ko",
    # German (Germany, Switzerland, Austria, Luxembourg, Liechtenstein)
    0x0407: "de",
    0x0807: "de",
    0x0C07: "de",
    0x1007: "de",
    0x1407: "de",
    # French (France, Belgium, Canada, Switzerland, Luxembourg)
    0x040C: "fr",
    0x080C: "fr",
    0x0C0C: "fr",
    0x100C: "fr",
    0x140C: "fr",
}


def normalize_locale_tag(raw: str | None) -> str:
    """Map POSIX BCP-47/ISO tags or Windows verbose locale names to a supported locale code."""
    if not raw or not isinstance(raw, str):
        return "en"

    cleaned = raw.strip()
    if not cleaned:
        return "en"

    # Strip encoding (e.g. .UTF-8, .950) and modifiers (e.g. @euro).
    for sep in (".", "@"):
        if sep in cleaned:
            cleaned = cleaned.split(sep, 1)[0]

    lower = cleaned.strip().lower().replace("_", "-")
    if not lower or lower in ("c", "posix", "system"):
        return "en"

    # Handle Windows verbose locale names as returned by locale.getlocale().
    if lower.startswith(("chinese (traditional)", "chinese-taiwan", "chinese-hong kong", "chinese-macao")):
        return "zh-TW"
    if lower.startswith(("chinese (simplified)", "chinese-china", "chinese-prc", "chinese-singapore")):
        return "zh-CN"
    if lower.startswith("japanese"):
        return "ja"
    if lower.startswith("korean"):
        return "ko"
    if lower.startswith("german"):
        return "de"
    if lower.startswith("french"):
        return "fr"

    # Handle BCP-47 / ISO tags.
    if lower in ("zh-tw", "zh-hk", "zh-mo") or lower.startswith("zh-hant"):
        return "zh-TW"
    if lower in ("zh-cn", "zh-sg", "zh") or lower.startswith("zh-hans"):
        return "zh-CN"
    if lower == "ja" or lower.startswith("ja-"):
        return "ja"
    if lower == "ko" or lower.startswith("ko-"):
        return "ko"
    if lower == "de" or lower.startswith("de-"):
        return "de"
    if lower == "fr" or lower.startswith("fr-"):
        return "fr"
    if lower == "en" or lower.startswith("en-"):
        return "en"

    return "en"


def _detect_windows_ui_locale() -> str | None:
    if sys.platform != "win32":
        return None
    try:
        lang_id = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    except Exception:
        return None
    if lang_id in _WINDOWS_LCID_MAP:
        return _WINDOWS_LCID_MAP[lang_id]
    # Fallback to primary language ID (low 10 bits).
    primary = lang_id & 0x03FF
    if primary == 0x11:
        return "ja"
    if primary == 0x12:
        return "ko"
    if primary == 0x07:
        return "de"
    if primary == 0x0C:
        return "fr"
    if primary == 0x04:
        # Sublanguage 0x01/0x03/0x05 are Traditional; default others to Simplified.
        sub = (lang_id >> 10) & 0x3F
        return "zh-TW" if sub in (0x01, 0x03, 0x05) else "zh-CN"
    return None


def detect_system_locale() -> str:
    """Detect the active system locale across Windows and POSIX platforms."""
    env_override = os.environ.get(LANG_ENV_VAR)
    if env_override and env_override.strip().lower() != "system":
        return normalize_locale_tag(env_override)

    win_locale = _detect_windows_ui_locale()
    if win_locale is not None:
        return win_locale

    for env_key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(env_key)
        if val and val.strip():
            lower_val = val.strip().lower()
            if lower_val not in ("c", "posix"):
                return normalize_locale_tag(val)

    try:
        sys_loc = _stdlib_locale.getlocale()[0]
    except Exception:
        sys_loc = None
    return normalize_locale_tag(sys_loc)


@functools.lru_cache(maxsize=16)
def load_locale_catalog(locale_code: str) -> dict[str, str]:
    """Load and cache a JSON locale catalog packaged under ``labenv.core.locales``."""
    effective = locale_code if locale_code in SUPPORTED_LOCALES else "en"
    resource = importlib.resources.files("labenv.core.locales").joinpath(f"{effective}.json")
    raw = json.loads(resource.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValidationError(f"Locale catalog '{effective}.json' must contain a JSON object.")
    return {str(k): str(v) for k, v in raw.items()}


def resolve_language_mode(mode: str | None) -> str:
    """Validate and resolve a language mode ('system' or locale code) to a concrete locale."""
    eff_mode = "system" if not mode else mode.strip()
    if eff_mode not in VALID_LANGUAGE_MODES:
        raise ValidationError(
            f"Invalid language mode '{eff_mode}'. "
            f"Expected one of: {', '.join(sorted(VALID_LANGUAGE_MODES))}."
        )
    if eff_mode == "system":
        return detect_system_locale()
    return eff_mode


class I18nCatalog:
    """Pure-Python translation catalog with English fallback and safe string formatting."""

    def __init__(self, mode: str = "system") -> None:
        self._mode: str = "system"
        self._locale: str = "en"
        self._active: dict[str, str] = {}
        self._fallback: dict[str, str] = load_locale_catalog("en")
        self.set_language(mode)

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def locale(self) -> str:
        return self._locale

    def set_language(self, mode: str) -> str:
        resolved = resolve_language_mode(mode)
        self._mode = mode.strip()
        self._locale = resolved
        self._active = load_locale_catalog(resolved)
        return resolved

    def t(self, key: str, **kwargs: object) -> str:
        """Translate *key* in active locale, falling back to ``en`` and then *key*."""
        template = self._active.get(key)
        if template is None:
            template = self._fallback.get(key, key)
        if not kwargs:
            return template
        try:
            return template.format(**kwargs)
        except (KeyError, ValueError, IndexError):
            return template


_default_lock = threading.Lock()
_default_catalog: I18nCatalog | None = None


def get_default_i18n() -> I18nCatalog:
    """Return the process-wide default I18nCatalog (lazily initialized)."""
    global _default_catalog
    with _default_lock:
        if _default_catalog is None:
            _default_catalog = I18nCatalog("system")
        return _default_catalog


def set_default_language(mode: str) -> str:
    """Set the process-wide default language mode and return the resolved locale."""
    return get_default_i18n().set_language(mode)


def tr(key: str, **kwargs: object) -> str:
    """Convenience helper translating *key* using the default I18nCatalog."""
    return get_default_i18n().t(key, **kwargs)

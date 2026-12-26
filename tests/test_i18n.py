"""Unit and integration tests for LabEnv's 7-language i18n engine, CLI, and multilingual docs."""

from __future__ import annotations

import json
import os
import re
import string
import subprocess
import sys
from pathlib import Path

import pytest

from labenv.core.config import Settings
from labenv.core.errors import ValidationError
from labenv.core.i18n import (
    LANG_ENV_VAR,
    LOCALE_AUTONYMS,
    SUPPORTED_LOCALES,
    I18nCatalog,
    detect_system_locale,
    load_locale_catalog,
    normalize_locale_tag,
    resolve_language_mode,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCALES_DIR = REPO_ROOT / "src" / "labenv" / "core" / "locales"

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u26FF"
    "\u2700-\u27BF"
    "]"
)
_MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def _extract_placeholders(template: str) -> set[str]:
    names: set[str] = set()
    formatter = string.Formatter()
    for _literal, field_name, _format_spec, _conversion in formatter.parse(template):
        if field_name is not None:
            names.add(field_name.split(".")[0].split("[")[0])
    return names


def test_all_seven_locale_catalogs_parity_placeholders_and_zero_emoji() -> None:
    assert set(SUPPORTED_LOCALES) == {"en", "zh-TW", "zh-CN", "ja", "ko", "de", "fr"}
    assert set(LOCALE_AUTONYMS.keys()) == set(SUPPORTED_LOCALES)

    en_path = LOCALES_DIR / "en.json"
    assert en_path.is_file()
    en_data = json.loads(en_path.read_text(encoding="utf-8"))
    en_keys = set(en_data.keys())
    assert len(en_keys) > 100

    for code in SUPPORTED_LOCALES:
        loc_path = LOCALES_DIR / f"{code}.json"
        assert loc_path.is_file(), f"Missing locale catalog: {loc_path}"
        data = json.loads(loc_path.read_text(encoding="utf-8"))
        assert isinstance(data, dict)

        keys = set(data.keys())
        missing = sorted(en_keys - keys)
        extra = sorted(keys - en_keys)
        assert not missing, f"{code}.json missing keys: {missing}"
        assert not extra, f"{code}.json has extra keys: {extra}"

        for key, val in data.items():
            assert isinstance(val, str) and val.strip(), f"{code}.json[{key!r}] must be non-empty"
            assert not _EMOJI_RE.findall(val), f"Emoji found in {code}.json[{key!r}]: {val!r}"
            en_ph = _extract_placeholders(en_data[key])
            loc_ph = _extract_placeholders(val)
            assert loc_ph == en_ph, (
                f"Placeholder mismatch in {code}.json[{key!r}]: expected {en_ph}, got {loc_ph}"
            )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("en_US.UTF-8", "en"),
        ("en-GB", "en"),
        ("zh_TW.UTF-8", "zh-TW"),
        ("zh_HK.UTF-8", "zh-TW"),
        ("zh-Hant", "zh-TW"),
        ("zh_CN.UTF-8", "zh-CN"),
        ("zh-SG", "zh-CN"),
        ("zh-Hans", "zh-CN"),
        ("ja_JP.UTF-8", "ja"),
        ("ko_KR.UTF-8", "ko"),
        ("de_DE.UTF-8", "de"),
        ("de_AT@euro", "de"),
        ("fr_FR.UTF-8", "fr"),
        ("fr_CA", "fr"),
        ("Chinese (Traditional)_Taiwan", "zh-TW"),
        ("Chinese (Simplified)_China", "zh-CN"),
        ("Japanese_Japan", "ja"),
        ("Korean_Korea", "ko"),
        ("German_Germany", "de"),
        ("French_France", "fr"),
        ("C", "en"),
        ("POSIX", "en"),
        ("es_ES.UTF-8", "en"),
        ("", "en"),
        (None, "en"),
    ],
)
def test_normalize_locale_tag_posix_and_windows(raw: str | None, expected: str) -> None:
    assert normalize_locale_tag(raw) == expected


def test_detect_system_locale_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LANG_ENV_VAR, "ko_KR.UTF-8")
    assert detect_system_locale() == "ko"
    assert resolve_language_mode("system") == "ko"

    monkeypatch.setenv(LANG_ENV_VAR, "system")
    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")
    monkeypatch.setattr("labenv.core.i18n._detect_windows_ui_locale", lambda: None)
    assert detect_system_locale() == "de"

    monkeypatch.delenv(LANG_ENV_VAR, raising=False)
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LC_MESSAGES", "")
    monkeypatch.setenv("LANG", "fr_FR.UTF-8")
    assert detect_system_locale() == "fr"


def test_catalog_fallback_and_safe_formatting() -> None:
    cat = I18nCatalog("ja")
    assert cat.mode == "ja"
    assert cat.locale == "ja"
    # Unknown key returns key itself.
    assert cat.t("nonexistent.key.xyz") == "nonexistent.key.xyz"
    # Missing format argument does not crash; returns raw template.
    raw = cat.t("status.active_tasks")
    assert "{count}" in raw
    # Valid formatting interpolates properly.
    assert "3" in cat.t("status.active_tasks", count=3)


def test_settings_language_persistence_and_validation(tmp_path: Path) -> None:
    cfg_path = tmp_path / "settings.json"
    s = Settings(language="ja")
    s.save(cfg_path)

    loaded = Settings.load(cfg_path)
    assert loaded.language == "ja"

    with pytest.raises(ValidationError):
        Settings(language="klingon").validate()  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        resolve_language_mode("pt-BR")


def test_core_i18n_imports_zero_qt_in_clean_subprocess() -> None:
    code = (
        "import sys; "
        "from labenv.core.i18n import SUPPORTED_LOCALES, load_locale_catalog, I18nCatalog; "
        "assert len(SUPPORTED_LOCALES) == 7; "
        "[load_locale_catalog(loc) for loc in SUPPORTED_LOCALES]; "
        "cat = I18nCatalog('fr'); "
        "assert cat.t('nav.apps') != 'nav.apps'; "
        "bad = [m for m in sys.modules if m.startswith(('PySide6', 'PyQt6', 'shiboken6'))]; "
        "assert not bad, f'Qt leaked into core.i18n: {bad}'; "
        "print('ZERO_QT_I18N_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "ZERO_QT_I18N_OK" in proc.stdout


def test_cli_lang_flag_and_env_preserve_json_schema(tmp_path: Path) -> None:
    data_dir = tmp_path / "labenv-data"
    env_base = dict(os.environ)
    env_base["LABENV_DATA_DIR"] = str(data_dir)
    env_base.pop(LANG_ENV_VAR, None)

    # Create a venv with --lang zh-TW and assert Traditional Chinese human output.
    proc_create = subprocess.run(
        [sys.executable, "-m", "labenv.cli", "--lang", "zh-TW", "env", "create", "i18n-env", "--python", "3.12"],
        env=env_base,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    expected_prefix = load_locale_catalog("zh-TW")["cli.env.created"].split("{env_id}")[0]
    assert expected_prefix in proc_create.stdout

    # Sync with LABENV_LANG=ja and assert Japanese human output.
    env_ja = dict(env_base)
    env_ja[LANG_ENV_VAR] = "ja"
    proc_sync = subprocess.run(
        [sys.executable, "-m", "labenv.cli", "sync", "i18n-env"],
        env=env_ja,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    expected_ja_suffix = load_locale_catalog("ja")["cli.sync.up_to_date"].split("{env_id}")[-1]
    assert expected_ja_suffix in proc_sync.stdout

    # Machine-readable --json output keys remain stable in English regardless of --lang.
    proc_json = subprocess.run(
        [sys.executable, "-m", "labenv.cli", "--lang", "de", "--json", "env", "list"],
        env=env_base,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    envs_payload = json.loads(proc_json.stdout)
    assert isinstance(envs_payload, list) and len(envs_payload) == 1
    assert {"env_id", "python_version", "status", "venv_path"} <= set(envs_payload[0].keys())
    assert envs_payload[0]["env_id"] == "i18n-env"

    proc_apps_json = subprocess.run(
        [sys.executable, "-m", "labenv.cli", "--lang", "fr", "--json", "list"],
        env=env_base,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert json.loads(proc_apps_json.stdout) == []


def test_multilingual_readmes_exist_zero_emoji_and_valid_links() -> None:
    pages = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "docs" / "README.zh-TW.md",
        REPO_ROOT / "docs" / "README.zh-CN.md",
        REPO_ROOT / "docs" / "README.ja.md",
        REPO_ROOT / "docs" / "README.ko.md",
        REPO_ROOT / "docs" / "README.de.md",
        REPO_ROOT / "docs" / "README.fr.md",
    ]
    for page in pages:
        assert page.is_file(), f"Missing localized README: {page}"
        text = page.read_text(encoding="utf-8")
        assert not _EMOJI_RE.findall(text), f"Emoji found in {page}"
        assert "/home/antigravity" not in text, f"Local absolute path leaked in {page}"

        for target in _MD_LINK_RE.findall(text):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            target_path = (page.parent / target.split("#", 1)[0]).resolve()
            assert target_path.exists(), f"Broken link '{target}' in {page} -> {target_path}"


def test_multilingual_integration_standards_exist_zero_emoji_and_valid_links() -> None:
    pages = [
        REPO_ROOT / "INTEGRATION_STANDARD.md",
        REPO_ROOT / "docs" / "INTEGRATION_STANDARD.zh-TW.md",
        REPO_ROOT / "docs" / "INTEGRATION_STANDARD.zh-CN.md",
        REPO_ROOT / "docs" / "INTEGRATION_STANDARD.ja.md",
        REPO_ROOT / "docs" / "INTEGRATION_STANDARD.ko.md",
        REPO_ROOT / "docs" / "INTEGRATION_STANDARD.de.md",
        REPO_ROOT / "docs" / "INTEGRATION_STANDARD.fr.md",
    ]
    for page in pages:
        assert page.is_file(), f"Missing localized spec: {page}"
        text = page.read_text(encoding="utf-8")
        assert not _EMOJI_RE.findall(text), f"Emoji found in {page}"
        assert "/home/antigravity" not in text, f"Local absolute path leaked in {page}"
        for keyword in ("labenv validate", "optional_dependencies", "LABENV_APP_DATA_DIR", "MUST"):
            assert keyword in text, f"Missing '{keyword}' in {page}"
        for target in _MD_LINK_RE.findall(text):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            target_path = (page.parent / target.split("#", 1)[0]).resolve()
            assert target_path.exists(), f"Broken link '{target}' in {page} -> {target_path}"


def test_no_contradictory_readonly_or_tier_labels_in_envs_tabs() -> None:
    forbidden_readonly = (
        "read-only",
        "唯讀",
        "只读",
        "読み取り専用",
        "읽기 전용",
        "schreibgeschützt",
        "lecture seule",
    )
    for code in SUPPORTED_LOCALES:
        data = load_locale_catalog(code)
        for key in ("envs.tab.host", "envs.scan_host_btn", "vm.task.scan_host"):
            val = data[key].lower()
            for term in forbidden_readonly:
                assert term not in val, f"Contradictory '{term}' in {code}.{key}: {data[key]!r}"
        for key in ("envs.tab.venv_pkgs", "envs.tab.claims", "envs.tab.host"):
            assert "tier " not in data[key].lower(), f"Tier code leaked in {code}.{key}: {data[key]!r}"


"""Settings persistence (settings.json) with Windows-safe atomic replacement."""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from labenv import DEFAULT_MANAGER_GITHUB_REPO
from labenv.core.errors import ValidationError
from labenv.core.i18n import VALID_LANGUAGE_MODES

ThemeMode = Literal["system", "light", "dark"]
VALID_THEMES = frozenset({"system", "light", "dark"})

LanguageMode = Literal["system", "en", "zh-TW", "zh-CN", "ja", "ko", "de", "fr"]
VALID_LANGUAGES = VALID_LANGUAGE_MODES

UiMode = Literal["simple", "advanced"]
VALID_UI_MODES = frozenset({"simple", "advanced"})


def atomic_write_text(
    target: Path,
    content: str,
    *,
    encoding: str = "utf-8",
    retries: int = 5,
    retry_delay: float = 0.05,
) -> None:
    """Write text atomically via temp file + fsync + os.replace with Windows lock retry."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        last_err: OSError | None = None
        for attempt in range(retries):
            try:
                os.replace(tmp_path, target)
                return
            except PermissionError as exc:
                # Transient Windows AV/indexer/reader lock backoff.
                last_err = exc
                time.sleep(retry_delay * (attempt + 1))
        if last_err is not None:
            raise last_err
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


@dataclass
class Settings:
    """User-configurable LabEnv preferences persisted in settings.json."""

    schema_version: int = 1
    theme: ThemeMode = "system"
    language: LanguageMode = "system"
    ui_mode: UiMode = "simple"
    offline_mode: bool = False
    default_python_version: str = "3.12"
    uv_binary_path: str | None = None
    pypi_index_url: str | None = None
    manager_github_repo: str | None = DEFAULT_MANAGER_GITHUB_REPO
    update_check_cooldown_minutes: int = 10
    require_sha256_for_updates: bool = True
    retain_rollback_versions: int = 2

    def validate(self) -> None:
        if self.schema_version != 1:
            raise ValidationError(f"Unsupported settings schema_version: {self.schema_version}")
        if self.theme not in VALID_THEMES:
            raise ValidationError(f"Invalid theme '{self.theme}'. Expected system, light, or dark.")
        if self.language not in VALID_LANGUAGES:
            raise ValidationError(
                f"Invalid language '{self.language}'. "
                f"Expected one of: {', '.join(sorted(VALID_LANGUAGES))}."
            )
        if self.ui_mode not in VALID_UI_MODES:
            raise ValidationError(
                f"Invalid ui_mode '{self.ui_mode}'. Expected simple or advanced."
            )
        if self.update_check_cooldown_minutes < 5:
            raise ValidationError("update_check_cooldown_minutes must be >= 5.")
        if not (1 <= self.retain_rollback_versions <= 5):
            raise ValidationError("retain_rollback_versions must be between 1 and 5.")

    @classmethod
    def load(cls, path: Path) -> Settings:
        if not path.is_file():
            return cls()
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValidationError("settings.json root must be a JSON object.")
        known_fields = set(cls.__dataclass_fields__.keys())
        filtered = {k: v for k, v in raw.items() if k in known_fields}
        repo = filtered.get("manager_github_repo")
        if repo is None or (isinstance(repo, str) and not repo.strip()):
            filtered["manager_github_repo"] = DEFAULT_MANAGER_GITHUB_REPO
        instance = cls(**filtered)
        instance.validate()
        return instance

    def save(self, path: Path) -> None:
        self.validate()
        payload = json.dumps(asdict(self), indent=2, ensure_ascii=False) + "\n"
        atomic_write_text(path, payload)

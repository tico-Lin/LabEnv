"""Cross-platform path utilities, Windows long-path handling, and self-isolation guards."""

from __future__ import annotations

import os
import site
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from platformdirs import user_data_path

from labenv import APP_NAME, ENV_PREFIX
from labenv.core.errors import SelfIsolationError

WIN_LONG_PATH_THRESHOLD = 240


def is_windows_platform(override: bool | None = None) -> bool:
    """Return True when running on Windows (or overridden for cross-platform tests)."""
    return (sys.platform == "win32") if override is None else override


def strip_win_long_prefix(path_str: str) -> str:
    """Remove Windows extended-length prefixes (\\\\?\\ or \\\\?\\UNC\\) for display/storage."""
    upper = path_str.upper()
    if upper.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path_str[8:]
    if path_str.startswith("\\\\?\\"):
        return path_str[4:]
    return path_str


def to_os_long_path(path: Path | str, *, is_windows: bool | None = None) -> str:
    """Convert an absolute path to Windows extended-length form when needed (>= 240 chars)."""
    raw = str(path)
    if not is_windows_platform(is_windows):
        return raw

    normalized = raw.replace("/", "\\")
    if normalized.startswith("\\\\?\\"):
        return normalized
    if len(normalized) < WIN_LONG_PATH_THRESHOLD:
        return normalized
    if normalized.startswith("\\\\"):
        return "\\\\?\\UNC\\" + normalized[2:]
    if len(normalized) >= 2 and normalized[1] == ":":
        return "\\\\?\\" + normalized
    return normalized


def canonicalize_path(path: Path | str) -> Path:
    """Return an expanded, resolved absolute Path without Windows long-path prefix noise."""
    cleaned = strip_win_long_prefix(str(path))
    p = Path(cleaned).expanduser()
    try:
        resolved = p.resolve(strict=False)
    except OSError:
        resolved = Path(os.path.abspath(str(p)))
    return Path(strip_win_long_prefix(str(resolved)))


def path_comparison_key(path: Path | str, *, is_windows: bool | None = None) -> str:
    """Produce a stable canonical comparison key (case-folded and slash-normalized on Windows)."""
    if is_windows_platform(is_windows):
        raw = strip_win_long_prefix(str(path)).replace("/", "\\")
        # Strip trailing backslashes except root drives like 'C:\'
        while len(raw) > 3 and raw.endswith("\\"):
            raw = raw[:-1]
        return raw.lower()
    canonical = canonicalize_path(path)
    return str(canonical)


def venv_bin_dir(venv_root: Path, *, is_windows: bool | None = None) -> Path:
    """Return the Scripts (Windows) or bin (POSIX) directory of a virtual environment."""
    return venv_root / ("Scripts" if is_windows_platform(is_windows) else "bin")


def venv_python_path(venv_root: Path, *, is_windows: bool | None = None) -> Path:
    """Return the Python interpreter path inside a virtual environment."""
    if is_windows_platform(is_windows):
        return venv_root / "Scripts" / "python.exe"
    return venv_root / "bin" / "python"


def venv_site_packages_paths(venv_root: Path) -> list[Path]:
    """Locate existing site-packages directories inside a virtual environment."""
    found: list[Path] = []
    win_sp = venv_root / "Lib" / "site-packages"
    if win_sp.exists():
        found.append(canonicalize_path(win_sp))
    posix_lib = venv_root / "lib"
    if posix_lib.is_dir():
        for sp in posix_lib.glob("python*/site-packages"):
            if sp.exists():
                found.append(canonicalize_path(sp))
    # Also check lib64 symlink/directory on some Linux distros
    posix_lib64 = venv_root / "lib64"
    if posix_lib64.is_dir():
        for sp in posix_lib64.glob("python*/site-packages"):
            if sp.exists():
                resolved = canonicalize_path(sp)
                if resolved not in found:
                    found.append(resolved)
    return found


def read_pyvenv_cfg(venv_root: Path) -> dict[str, str]:
    """Parse pyvenv.cfg key=value pairs if present."""
    cfg_file = venv_root / "pyvenv.cfg"
    if not cfg_file.is_file():
        return {}
    result: dict[str, str] = {}
    for line in cfg_file.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        result[key.strip().lower()] = value.strip()
    return result


def _paths_overlap(a: Path, b: Path) -> bool:
    """Return True if path a and path b are identical or one is nested inside the other."""
    ca = canonicalize_path(a)
    cb = canonicalize_path(b)
    return ca == cb or cb in ca.parents or ca in cb.parents


def get_self_runtime_boundaries() -> tuple[list[Path], list[Path]]:
    """Return (runtime_prefixes, site_packages_dirs) belonging to LabEnv's own process."""
    prefixes: list[Path] = []
    for raw in (sys.prefix, sys.exec_prefix, sys.base_prefix, sys.base_exec_prefix):
        if raw:
            p = canonicalize_path(raw)
            if p not in prefixes:
                prefixes.append(p)

    sp_dirs: list[Path] = []
    try:
        for raw_sp in site.getsitepackages():
            p = canonicalize_path(raw_sp)
            if p not in sp_dirs:
                sp_dirs.append(p)
    except Exception:
        pass
    try:
        user_sp = site.getusersitepackages()
        if user_sp:
            p = canonicalize_path(user_sp)
            if p not in sp_dirs:
                sp_dirs.append(p)
    except Exception:
        pass

    return prefixes, sp_dirs


def assert_isolated_from_self_runtime(
    candidate_venv: Path | str,
    *,
    extra_forbidden_prefixes: Iterable[Path] = (),
    extra_forbidden_site_packages: Iterable[Path] = (),
) -> Path:
    """Enforce strict physical isolation between LabEnv's runtime and any managed venv.

    Raises SelfIsolationError if candidate_venv overlaps LabEnv's own runtime prefix,
    system base prefix, shares any site-packages directory, or enables
    include-system-site-packages in pyvenv.cfg.
    """
    candidate = canonicalize_path(candidate_venv)
    prefixes, self_site_packages = get_self_runtime_boundaries()
    prefixes.extend(canonicalize_path(p) for p in extra_forbidden_prefixes)
    self_site_packages.extend(canonicalize_path(p) for p in extra_forbidden_site_packages)

    for forbidden in prefixes:
        if _paths_overlap(candidate, forbidden):
            raise SelfIsolationError(
                f"Managed environment path '{candidate}' overlaps LabEnv's own or base "
                f"Python runtime '{forbidden}'. Physical isolation prohibits managing or "
                "sharing LabEnv's runtime environment."
            )

    cfg = read_pyvenv_cfg(candidate)
    if cfg.get("include-system-site-packages", "false").lower() == "true":
        raise SelfIsolationError(
            f"Virtual environment '{candidate}' has 'include-system-site-packages = true' "
            "in pyvenv.cfg. Managed environments must remain physically isolated from host "
            "and manager site-packages."
        )

    for cand_sp in venv_site_packages_paths(candidate):
        for self_sp in self_site_packages:
            if _paths_overlap(cand_sp, self_sp):
                raise SelfIsolationError(
                    f"Virtual environment '{candidate}' shares site-packages '{cand_sp}' "
                    f"with LabEnv's runtime '{self_sp}'."
                )

    return candidate


@dataclass(frozen=True)
class DataPaths:
    """Canonical runtime storage layout under DATA_ROOT."""

    root: Path

    @classmethod
    def resolve(cls, custom_root: Path | str | None = None) -> DataPaths:
        if custom_root is not None:
            base = canonicalize_path(custom_root)
        elif env_override := os.environ.get(f"{ENV_PREFIX}DATA_DIR"):
            base = canonicalize_path(env_override)
        else:
            base = canonicalize_path(user_data_path(APP_NAME, appauthor=False))
        return cls(root=base)

    @property
    def registry_db(self) -> Path:
        return self.root / "registry.db"

    @property
    def settings_json(self) -> Path:
        return self.root / "settings.json"

    @property
    def bin_dir(self) -> Path:
        return self.root / "bin"

    @property
    def tools_dir(self) -> Path:
        return self.root / "tools"

    @property
    def tools_uv_dir(self) -> Path:
        return self.tools_dir / "uv"

    @property
    def envs_dir(self) -> Path:
        return self.root / "envs"

    @property
    def apps_dir(self) -> Path:
        return self.root / "apps"

    @property
    def extensions_dir(self) -> Path:
        return self.root / "extensions"

    @property
    def app_data_dir(self) -> Path:
        return self.root / "app_data"

    @property
    def staging_dir(self) -> Path:
        return self.root / "staging"

    @property
    def locks_dir(self) -> Path:
        return self.root / "locks"

    @property
    def manager_dir(self) -> Path:
        return self.root / "manager"

    @property
    def manager_releases_dir(self) -> Path:
        return self.manager_dir / "releases"

    @property
    def manager_active_slot_json(self) -> Path:
        return self.root / "manager_active_slot.json"

    def ensure_layout(self) -> None:
        """Create all required DATA_ROOT subdirectories idempotently."""
        for directory in (
            self.root,
            self.bin_dir,
            self.envs_dir,
            self.apps_dir,
            self.extensions_dir,
            self.app_data_dir,
            self.staging_dir,
            self.locks_dir,
            self.manager_releases_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    def env_dir_for(self, env_id: str) -> Path:
        return self.envs_dir / env_id

    def app_releases_dir(self, app_id: str) -> Path:
        target = self.apps_dir / app_id / "releases"
        target.mkdir(parents=True, exist_ok=True)
        return target

    def extension_releases_dir(self, ext_id: str) -> Path:
        target = self.extensions_dir / ext_id / "releases"
        target.mkdir(parents=True, exist_ok=True)
        return target

    def app_data_for(self, app_id: str, *, create: bool = True) -> Path:
        target = self.app_data_dir / app_id
        if create:
            for sub in (target, target / "config", target / "data", target / "logs"):
                sub.mkdir(parents=True, exist_ok=True)
        return target

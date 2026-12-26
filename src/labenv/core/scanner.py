"""PATH-independent environment, standalone Python, CLI tool, and package metadata scanner.

Core module: pure Python + stdlib + labenv.core helpers (100% zero Qt imports).

Discovery layers:
1. System & standalone Python interpreters (never relies on PATH):
   - Windows: PEP 514 registry (winreg HKCU/HKLM/Wow6432Node), fixed paths, user-site.
   - POSIX: /usr/bin, /usr/local/bin, shallow /opt, uv managed Pythons, pyenv, user-site.
2. Standalone CLI tools: pipx venvs and uv tool environments.
3. Disk virtual environments (`.venv`/PEP 405 `pyvenv.cfg` and Conda `conda-meta`):
   - Quick mode: cwd, common dev folders, Poetry/Pipenv/Conda/uv/virtualenv defaults.
   - Full-machine mode: fixed local drives on Windows (`DRIVE_FIXED` via ctypes),
     non-virtual roots on POSIX, with anti-hang & OneDrive cloud-placeholder pruning.
4. Direct metadata parser (`importlib.metadata.PathDistribution`): zero subprocesses,
   reads `.dist-info` and `.egg-info` even when the environment's interpreter is broken.
"""

from __future__ import annotations

import ctypes
import importlib.metadata as importlib_metadata
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Literal, Mapping, Sequence

from .paths import (
    assert_isolated_from_self_runtime,
    canonicalize_path,
    is_windows_platform,
    path_comparison_key,
    venv_python_path,
)
from .process_runner import CancellationToken

EnvKind = Literal["venv", "conda", "system_python", "pipx_tool", "uv_tool"]

# Windows file attribute flags (cloud placeholders, offline stubs, reparse points)
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
FILE_ATTRIBUTE_OFFLINE = 0x00001000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x00040000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000
CLOUD_SKIP_ATTR_MASK = (
    FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
    | FILE_ATTRIBUTE_RECALL_ON_OPEN
    | FILE_ATTRIBUTE_OFFLINE
    | FILE_ATTRIBUTE_REPARSE_POINT
)

DRIVE_FIXED = 3

# Anti-hang directory skip list (case-insensitive comparison).
SKIP_DIRS_LOWER: frozenset[str] = frozenset(
    {
        # Windows system & large software directories
        "windows",
        "appdata",
        "program files",
        "program files (x86)",
        "programdata",
        "$recycle.bin",
        "system volume information",
        "winsxs",
        "intel",
        "amd",
        "nvidia",
        "nvidia corporation",
        "perflogs",
        "msocache",
        "recovery",
        "drivers",
        "esd",
        "config.msi",
        "windowsapps",
        "inetcache",
        # Large non-Python directories (games, creative suites, caches, VCS, build artifacts)
        "steam",
        "steamapps",
        "epic games",
        "xboxgames",
        "riot games",
        "games",
        "adobe",
        "microsoft",
        "cache",
        "caches",
        "code cache",
        "gpucache",
        "shadercache",
        "logs",
        "crashdumps",
        "crashreports",
        ".cargo",
        ".rustup",
        ".gradle",
        ".m2",
        ".nuget",
        "vendor",
        "bower_components",
        "dist",
        "build",
        "node_modules",
        ".git",
        ".hg",
        ".svn",
        "__pycache__",
        "site-packages",
        "dist-packages",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".cache",
        "temp",
        "tmp",
        "proc",
        "sys",
        "dev",
        "run",
        "snap",
        "lost+found",
        "docker",
        "target",
    }
)
# Exported for backwards compatibility.
SKIP_DIRS: frozenset[str] = SKIP_DIRS_LOWER

VENV_NAMES: frozenset[str] = frozenset({".venv", "venv", "env", ".env"})
MAX_FILES_FOR_SIZE = 300_000
_POSIX_PY_BIN_RE = re.compile(r"^python3(\.\d+)?$")
_PY_VER_DIR_RE = re.compile(r"python(\d+\.\d+)", re.IGNORECASE)
_CONDA_PY_META_RE = re.compile(r"^python-(\d+\.\d+(?:\.\d+)?)-", re.IGNORECASE)
_DIST_NAME_FALLBACK_RE = re.compile(r"^(?P<name>.+?)(?:-\d.*)?\.(?:dist|egg)-info$", re.IGNORECASE)
_UV_RECEIPT_NAME_RE = re.compile(r'^\s*name\s*=\s*"([^"]+)"', re.MULTILINE)
_PROGRESS_INTERVAL_DIRS = 25
_PROGRESS_INTERVAL_SEC = 0.05


@dataclass(slots=True)
class ScannedEnv:
    path: str
    python_version: str | None
    disk_bytes: int
    broken: bool
    reason: str | None = None
    isolated_from_manager: bool = True
    suggested_env_id: str = ""
    cfg: dict[str, str] = field(default_factory=dict)
    kind: EnvKind = "venv"
    source: str = "disk"
    executable: str | None = None
    site_packages: tuple[str, ...] = ()
    tool_name: str | None = None
    tool_version: str | None = None

    @property
    def can_adopt(self) -> bool:
        return self.kind == "venv" and not self.broken and self.isolated_from_manager

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "python_version": self.python_version,
            "disk_bytes": self.disk_bytes,
            "broken": self.broken,
            "reason": self.reason,
            "isolated_from_manager": self.isolated_from_manager,
            "suggested_env_id": self.suggested_env_id,
            "kind": self.kind,
            "source": self.source,
            "executable": self.executable,
            "site_packages": list(self.site_packages),
            "tool_name": self.tool_name,
            "tool_version": self.tool_version,
            "can_adopt": self.can_adopt,
        }


# ---------------------------------------------------------------------------
# Cloud / offline attribute protection & skip-list helpers
# ---------------------------------------------------------------------------


def has_cloud_or_offline_attributes(attrs: int) -> bool:
    """Return True if Windows file attributes indicate a cloud placeholder, offline stub, or reparse point."""
    return bool(attrs & CLOUD_SKIP_ATTR_MASK)


def _should_skip_entry(entry: os.DirEntry[str], *, is_windows: bool) -> bool:
    try:
        if entry.is_symlink():
            return True
        if is_windows:
            st = entry.stat(follow_symlinks=False)
            attrs = getattr(st, "st_file_attributes", 0)
            if has_cloud_or_offline_attributes(attrs):
                return True
    except OSError:
        return True
    return False


def _is_skipped_dir_path(path: Path, *, root: Path | None = None) -> bool:
    rel = path
    if root is not None:
        try:
            rel = path.relative_to(root)
        except ValueError:
            rel = path
        if not rel.parts:
            return False
    name_low = rel.parts[-1].lower() if rel.parts else path.name.lower()
    if name_low in SKIP_DIRS_LOWER:
        return True
    parts_low = [p.lower() for p in rel.parts]
    for i in range(len(parts_low) - 2):
        if parts_low[i] == "appdata" and parts_low[i + 1] == "local" and parts_low[i + 2] == "temp":
            return True
    return False


def _normalize_pkg_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _dedup_key(path: Path | str, *, is_windows: bool | None = None) -> str:
    return path_comparison_key(path, is_windows=is_windows_platform(is_windows))


# ---------------------------------------------------------------------------
# Metadata & disk helpers
# ---------------------------------------------------------------------------


def parse_pyvenv_cfg(cfg_path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = cfg_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            out[k.strip().lower()] = v.strip()
    return out


def dir_size(
    root: Path,
    limit_files: int = MAX_FILES_FOR_SIZE,
    *,
    cancel_token: CancellationToken | None = None,
) -> int:
    """Measure directory byte size while skipping symlinks and Windows cloud placeholders."""
    win = is_windows_platform()
    total = 0
    seen = 0
    stack: list[str] = [str(root)]
    while stack:
        if cancel_token is not None and cancel_token.is_cancelled:
            return total
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if cancel_token is not None and cancel_token.is_cancelled:
                        return total
                    try:
                        if _should_skip_entry(entry, is_windows=win):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                            seen += 1
                            if seen >= limit_files:
                                return total
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def suggest_env_id(path: Path) -> str:
    parts = [p for p in path.parts[-3:] if p not in {"/", "\\"} and p.lower() not in VENV_NAMES]
    base = parts[-1] if parts else path.name
    slug = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-") or "env"
    if len(slug) < 2:
        slug = f"env-{slug}"
    return slug[:64].strip("-")


def _check_isolated(path: Path) -> bool:
    try:
        assert_isolated_from_self_runtime(path)
        return True
    except Exception:
        return False


def _infer_version_from_site_packages(sp_paths: Sequence[Path]) -> str | None:
    for sp in sp_paths:
        for part in reversed(sp.parts):
            m = _PY_VER_DIR_RE.search(part)
            if m:
                return m.group(1)
    return None


def _has_package_metadata(sp: Path) -> bool:
    try:
        with os.scandir(sp) as it:
            for entry in it:
                low = entry.name.lower()
                if low.endswith(".dist-info") or low.endswith(".egg-info"):
                    return True
    except OSError:
        return False
    return False


# ---------------------------------------------------------------------------
# Direct Metadata Parser (zero subprocesses; works on broken envs too)
# ---------------------------------------------------------------------------


def discover_site_packages(
    env_root: Path,
    *,
    kind: EnvKind = "venv",
    executable: Path | None = None,
    is_windows: bool | None = None,
) -> list[Path]:
    """Locate existing site-packages / dist-packages directories without spawning Python."""
    win = is_windows_platform(is_windows)
    candidates: list[Path] = []
    root = Path(env_root)

    if root.name.lower() in {"site-packages", "dist-packages"} and root.is_dir():
        candidates.append(root)
    else:
        win_sp = root / "Lib" / "site-packages"
        if win_sp.is_dir():
            candidates.append(win_sp)
        for lib_name in ("lib", "lib64"):
            lib_dir = root / lib_name
            if not lib_dir.is_dir():
                continue
            try:
                for sub in sorted(lib_dir.iterdir()):
                    if not sub.is_dir() or not sub.name.lower().startswith("python"):
                        continue
                    for leaf in ("site-packages", "dist-packages"):
                        cand = sub / leaf
                        if cand.is_dir():
                            candidates.append(cand)
            except OSError:
                continue

        if kind == "system_python" and executable is not None and not win:
            ver_m = _PY_VER_DIR_RE.search(executable.name)
            ver = ver_m.group(1) if ver_m else None
            prefixes = [root]
            if executable.parent.name == "bin":
                prefixes.append(executable.parent.parent)
            for pref in prefixes:
                if ver:
                    for lib_name in ("lib", "lib64"):
                        for leaf in ("site-packages", "dist-packages"):
                            cand = pref / lib_name / f"python{ver}" / leaf
                            if cand.is_dir():
                                candidates.append(cand)
                for leaf in ("site-packages", "dist-packages"):
                    cand = pref / "lib" / "python3" / leaf
                    if cand.is_dir():
                        candidates.append(cand)
            if ver and Path("/usr/local/lib", f"python{ver}", "dist-packages").is_dir():
                candidates.append(Path("/usr/local/lib", f"python{ver}", "dist-packages"))

    seen: set[str] = set()
    unique: list[Path] = []
    for cand in candidates:
        key = _dedup_key(cand, is_windows=win)
        if key not in seen:
            seen.add(key)
            unique.append(cand)
    return unique


def discover_matching_user_site(
    version: str | None,
    *,
    is_windows: bool | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> list[Path]:
    """Return existing user-site directories matching *version* (e.g. '3.12.8')."""
    if not version:
        return []
    m = re.search(r"(\d+)\.(\d+)", version)
    if not m:
        return []
    major, minor = m.group(1), m.group(2)
    win = is_windows_platform(is_windows)
    env_map = env if env is not None else os.environ
    home_dir = home if home is not None else Path.home()
    candidates: list[Path] = []
    if win:
        roaming = (
            Path(env_map["APPDATA"])
            if env_map.get("APPDATA")
            else (home_dir / "AppData" / "Roaming")
        )
        candidates.append(roaming / "Python" / f"Python{major}{minor}" / "site-packages")
    else:
        candidates.append(home_dir / ".local" / "lib" / f"python{major}.{minor}" / "site-packages")
    return [c for c in candidates if c.is_dir()]


def _read_dist_entry(entry_path: Path) -> tuple[str, str] | None:
    """Parse a single .dist-info or .egg-info directory/file via PathDistribution."""
    name: str | None = None
    version: str | None = None
    try:
        dist = importlib_metadata.PathDistribution(entry_path)
        meta = dist.metadata
        if meta is not None:
            raw_name = meta.get("Name")
            raw_ver = meta.get("Version")
            if raw_name:
                name = str(raw_name).strip()
            if raw_ver:
                version = str(raw_ver).strip()
        if not version:
            raw_v = dist.version
            if raw_v:
                version = str(raw_v).strip()
    except Exception:
        # Fallback below handles partial/corrupt legacy metadata safely.
        pass

    if not name and entry_path.is_file() and entry_path.name.lower().endswith(".egg-info"):
        try:
            text = entry_path.read_text(encoding="utf-8", errors="replace")
            for line in text.splitlines():
                low = line.lower()
                if low.startswith("name:") and not name:
                    name = line.split(":", 1)[1].strip()
                elif low.startswith("version:") and not version:
                    version = line.split(":", 1)[1].strip()
        except OSError:
            pass

    if not name:
        m = _DIST_NAME_FALLBACK_RE.match(entry_path.name)
        if m:
            name = m.group("name").replace("_", "-")
    if not name:
        return None
    return name, (version or "unknown")


def list_packages_direct(
    target: ScannedEnv | Path | str,
    *,
    site_packages_dirs: Sequence[Path | str] | None = None,
    is_windows: bool | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> list[dict[str, str]]:
    """Read installed packages directly from .dist-info/.egg-info with ZERO subprocesses."""
    force_user_site = False
    if isinstance(target, ScannedEnv) and target.source == "user_site":
        force_user_site = True
    if site_packages_dirs is not None:
        sp_dirs = [Path(p) for p in site_packages_dirs]
    elif isinstance(target, ScannedEnv):
        if target.site_packages:
            sp_dirs = [Path(p) for p in target.site_packages]
        else:
            sp_dirs = discover_site_packages(
                Path(target.path),
                kind=target.kind,
                executable=Path(target.executable) if target.executable else None,
                is_windows=is_windows,
            )
    else:
        root = Path(target)
        sp_dirs = discover_site_packages(root, is_windows=is_windows)

    from .elevated import classify_site_packages_scope

    by_key: dict[tuple[str, str], dict[str, str]] = {}
    for sp in sp_dirs:
        if not sp.is_dir():
            continue
        scope = (
            "user_site"
            if force_user_site
            else classify_site_packages_scope(sp, is_windows=is_windows, home=home, env=env)
        )
        try:
            with os.scandir(sp) as it:
                for entry in it:
                    low = entry.name.lower()
                    if not (low.endswith(".dist-info") or low.endswith(".egg-info")):
                        continue
                    parsed = _read_dist_entry(Path(entry.path))
                    if parsed is None:
                        continue
                    pkg_name, pkg_ver = parsed
                    norm = _normalize_pkg_name(pkg_name)
                    dedup_key = (norm, scope)
                    if dedup_key not in by_key:
                        by_key[dedup_key] = {"name": pkg_name, "version": pkg_ver, "scope": scope}
        except OSError:
            continue

    return sorted(by_key.values(), key=lambda item: (item["name"].lower(), item["scope"]))


def deep_list_packages(broker, env: ScannedEnv) -> list[dict]:
    """Read packages directly from metadata first (works even on broken envs); fall back to uv."""
    if env.kind == "system_python" and env.source != "user_site":
        win = is_windows_platform()
        sp_dirs = [Path(p) for p in env.site_packages] or discover_site_packages(
            Path(env.path),
            kind=env.kind,
            executable=Path(env.executable) if env.executable else None,
            is_windows=win,
        )
        existing_keys = {_dedup_key(p, is_windows=win) for p in sp_dirs}
        for up in discover_matching_user_site(env.python_version, is_windows=win):
            key = _dedup_key(up, is_windows=win)
            if key not in existing_keys:
                sp_dirs.append(up)
                existing_keys.add(key)
        direct = list_packages_direct(env, site_packages_dirs=sp_dirs, is_windows=win)
    else:
        direct = list_packages_direct(env)
    if direct:
        return direct
    if env.kind == "venv" and not env.broken and broker is not None:
        py = Path(env.executable) if env.executable else venv_python_path(Path(env.path))
        if py.exists():
            pkgs = broker.uv.list_packages(py)
            return [{"name": p.name, "version": p.version, "scope": "global"} for p in pkgs]
    return []


# ---------------------------------------------------------------------------
# Single-environment inspectors
# ---------------------------------------------------------------------------


def inspect_venv(
    path: Path,
    *,
    with_size: bool = True,
    source: str = "disk",
    cancel_token: CancellationToken | None = None,
) -> ScannedEnv:
    """Inspect a PEP 405 virtual environment containing pyvenv.cfg."""
    cfg = parse_pyvenv_cfg(path / "pyvenv.cfg")
    version = cfg.get("version") or cfg.get("version_info")
    reasons: list[str] = []
    py = venv_python_path(path)
    py_exists = py.exists()
    # A dangling symlink also counts as a missing interpreter.
    if not py_exists:
        reasons.append("interpreter_missing")
    home = cfg.get("home")
    if home and not Path(home).exists():
        reasons.append("base_python_missing")
    sp_dirs = discover_site_packages(path, kind="venv")
    if not version and sp_dirs:
        version = _infer_version_from_site_packages(sp_dirs)
    return ScannedEnv(
        path=str(path),
        python_version=version,
        disk_bytes=dir_size(path, cancel_token=cancel_token) if with_size else 0,
        broken=bool(reasons),
        reason=",".join(reasons) or None,
        isolated_from_manager=_check_isolated(path),
        suggested_env_id=suggest_env_id(path),
        cfg=cfg,
        kind="venv",
        source=source,
        executable=str(py) if py_exists else None,
        site_packages=tuple(str(p) for p in sp_dirs),
    )


def inspect_conda_env(
    path: Path,
    *,
    with_size: bool = True,
    source: str = "disk",
    cancel_token: CancellationToken | None = None,
    is_windows: bool | None = None,
) -> ScannedEnv:
    """Inspect a Conda environment containing conda-meta/."""
    win = is_windows_platform(is_windows)
    py = path / "python.exe" if win else path / "bin" / "python"
    py_exists = py.exists()
    version: str | None = None
    conda_meta = path / "conda-meta"
    if conda_meta.is_dir():
        try:
            for item in sorted(conda_meta.iterdir()):
                m = _CONDA_PY_META_RE.match(item.name)
                if m:
                    version = m.group(1)
                    break
        except OSError:
            pass
    sp_dirs = discover_site_packages(path, kind="conda", is_windows=win)
    if not version and sp_dirs:
        version = _infer_version_from_site_packages(sp_dirs)
    return ScannedEnv(
        path=str(path),
        python_version=version,
        disk_bytes=dir_size(path, cancel_token=cancel_token) if with_size else 0,
        broken=not py_exists,
        reason=None if py_exists else "interpreter_missing",
        isolated_from_manager=_check_isolated(path),
        suggested_env_id=suggest_env_id(path),
        kind="conda",
        source=source,
        executable=str(py) if py_exists else None,
        site_packages=tuple(str(p) for p in sp_dirs),
    )


# ---------------------------------------------------------------------------
# 1. System & Standalone Python discovery (NO PATH)
# ---------------------------------------------------------------------------


def _read_pep514_winreg() -> list[dict[str, str]]:
    """Read installed Python entries from Windows PEP 514 registry keys via winreg."""
    if not is_windows_platform():
        return []
    import winreg  # type: ignore[import-not-found]

    entries: list[dict[str, str]] = []
    roots = [
        (winreg.HKEY_CURRENT_USER, r"Software\Python"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Python"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Wow6432Node\Python"),
    ]
    for hive, base_subkey in roots:
        try:
            base_key = winreg.OpenKey(hive, base_subkey)
        except OSError:
            continue
        with base_key:
            comp_idx = 0
            while True:
                try:
                    company = winreg.EnumKey(base_key, comp_idx)
                    comp_idx += 1
                except OSError:
                    break
                if company.lower() == "pylauncher":
                    continue
                try:
                    comp_key = winreg.OpenKey(base_key, company)
                except OSError:
                    continue
                with comp_key:
                    tag_idx = 0
                    while True:
                        try:
                            tag = winreg.EnumKey(comp_key, tag_idx)
                            tag_idx += 1
                        except OSError:
                            break
                        try:
                            tag_key = winreg.OpenKey(comp_key, tag)
                        except OSError:
                            continue
                        with tag_key:
                            sys_ver = ""
                            disp_name = ""
                            try:
                                sys_ver = str(winreg.QueryValueEx(tag_key, "SysVersion")[0])
                            except OSError:
                                pass
                            try:
                                disp_name = str(winreg.QueryValueEx(tag_key, "DisplayName")[0])
                            except OSError:
                                pass
                            try:
                                ip_key = winreg.OpenKey(tag_key, "InstallPath")
                            except OSError:
                                continue
                            with ip_key:
                                install_path = ""
                                exe_path = ""
                                try:
                                    install_path = str(winreg.QueryValueEx(ip_key, "")[0])
                                except OSError:
                                    pass
                                try:
                                    exe_path = str(winreg.QueryValueEx(ip_key, "ExecutablePath")[0])
                                except OSError:
                                    pass
                                if install_path or exe_path:
                                    entries.append(
                                        {
                                            "company": company,
                                            "tag": tag,
                                            "install_path": install_path,
                                            "executable_path": exe_path,
                                            "version": sys_ver or tag,
                                            "display_name": disp_name,
                                        }
                                    )
    return entries


def _extract_py_version_from_dir(path: Path) -> str | None:
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", path.name)
    if m:
        return m.group(1)
    m2 = re.search(r"Python(\d)(\d+)", path.name, re.IGNORECASE)
    if m2:
        return f"{m2.group(1)}.{m2.group(2)}"
    return None


def _make_system_python_entry(
    *,
    env_path: Path,
    executable: Path | None,
    version: str | None,
    source: str,
    is_windows: bool,
    site_packages_override: Sequence[Path] | None = None,
) -> ScannedEnv:
    sp_dirs = (
        list(site_packages_override)
        if site_packages_override is not None
        else discover_site_packages(env_path, kind="system_python", executable=executable, is_windows=is_windows)
    )
    resolved_ver = version or _extract_py_version_from_dir(env_path) or _infer_version_from_site_packages(sp_dirs)
    exe_exists = executable.exists() if executable is not None else False
    broken = executable is not None and not exe_exists
    from .elevated import is_safe_system_python_target

    return ScannedEnv(
        path=str(env_path),
        python_version=resolved_ver,
        disk_bytes=0,
        broken=broken,
        reason="interpreter_missing" if broken else None,
        isolated_from_manager=(
            is_safe_system_python_target(executable)
            if executable is not None
            else _check_isolated(env_path)
        ),
        suggested_env_id=suggest_env_id(env_path),
        kind="system_python",
        source=source,
        executable=str(executable) if executable is not None else None,
        site_packages=tuple(str(p) for p in sp_dirs),
    )


def discover_system_pythons(
    *,
    is_windows: bool | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    winreg_reader: Callable[[], list[dict[str, str]]] | None = None,
    posix_roots: Sequence[Path] | None = None,
    cancel_token: CancellationToken | None = None,
) -> list[ScannedEnv]:
    """Discover system & standalone Python interpreters and user-site dirs without using PATH."""
    win = is_windows_platform(is_windows)
    env_map = env if env is not None else os.environ
    home_dir = home if home is not None else Path.home()
    found: dict[str, ScannedEnv] = {}

    def _add(item: ScannedEnv, dedup_target: Path) -> None:
        key = _dedup_key(dedup_target, is_windows=win)
        if key not in found:
            found[key] = item

    if win:
        reader = winreg_reader if winreg_reader is not None else _read_pep514_winreg
        for rec in reader():
            if cancel_token is not None and cancel_token.is_cancelled:
                break
            raw_ip = (rec.get("install_path") or "").strip()
            raw_exe = (rec.get("executable_path") or "").strip()
            exe = Path(raw_exe) if raw_exe else (Path(raw_ip) / "python.exe" if raw_ip else None)
            install_dir = Path(raw_ip) if raw_ip else (exe.parent if exe is not None else None)
            if install_dir is None:
                continue
            item = _make_system_python_entry(
                env_path=install_dir,
                executable=exe,
                version=(rec.get("version") or "").strip() or None,
                source="winreg_pep514",
                is_windows=True,
            )
            _add(item, exe if exe is not None else install_dir)

        # Fixed Windows installation locations
        local_app = Path(env_map["LOCALAPPDATA"]) if env_map.get("LOCALAPPDATA") else (home_dir / "AppData" / "Local")
        roaming_app = Path(env_map["APPDATA"]) if env_map.get("APPDATA") else (home_dir / "AppData" / "Roaming")
        sys_drive = env_map.get("SystemDrive") or "C:"
        if not sys_drive.endswith(("\\", "/")):
            sys_drive = sys_drive + "\\"

        fixed_globs: list[tuple[Path, str]] = [
            (local_app / "Programs" / "Python", "Python*"),
            (local_app / "uv" / "python", "*"),
            (roaming_app / "uv" / "python", "*"),
            (Path(sys_drive), "Python*"),
        ]
        for base, pattern in fixed_globs:
            if cancel_token is not None and cancel_token.is_cancelled:
                break
            if not base.is_dir():
                continue
            try:
                candidates = sorted(base.glob(pattern))
            except OSError:
                continue
            for cand in candidates:
                if not cand.is_dir():
                    continue
                exe = cand / "python.exe"
                if not exe.is_file():
                    continue
                _add(
                    _make_system_python_entry(
                        env_path=cand,
                        executable=exe,
                        version=_extract_py_version_from_dir(cand),
                        source="fixed_path",
                        is_windows=True,
                    ),
                    exe,
                )

        # Windows user-site packages (%APPDATA%\Python\Python*\site-packages)
        user_py_root = roaming_app / "Python"
        if user_py_root.is_dir():
            try:
                for cand in sorted(user_py_root.glob("Python*")):
                    sp = cand / "site-packages"
                    if sp.is_dir() and _has_package_metadata(sp):
                        _add(
                            _make_system_python_entry(
                                env_path=sp,
                                executable=None,
                                version=_extract_py_version_from_dir(cand),
                                source="user_site",
                                is_windows=True,
                                site_packages_override=[sp],
                            ),
                            sp,
                        )
            except OSError:
                pass
    else:
        bin_roots = list(posix_roots) if posix_roots is not None else [Path("/usr/bin"), Path("/usr/local/bin")]
        for bin_dir in bin_roots:
            if cancel_token is not None and cancel_token.is_cancelled:
                break
            if not bin_dir.is_dir():
                continue
            try:
                entries = sorted(bin_dir.iterdir())
            except OSError:
                continue
            for entry in entries:
                if not _POSIX_PY_BIN_RE.match(entry.name):
                    continue
                try:
                    if not entry.exists() or not os.access(entry, os.X_OK):
                        continue
                    resolved = canonicalize_path(entry)
                except OSError:
                    continue
                ver = _extract_py_version_from_dir(entry) or _extract_py_version_from_dir(resolved)
                _add(
                    _make_system_python_entry(
                        env_path=resolved.parent.parent if resolved.parent.name == "bin" else bin_dir.parent,
                        executable=resolved,
                        version=ver,
                        source="fixed_path",
                        is_windows=False,
                    ),
                    resolved,
                )

        # Shallow scan of /opt for standalone Python installations (depth <= 3)
        opt_root = Path("/opt")
        if posix_roots is None and opt_root.is_dir():
            stack: list[tuple[Path, int]] = [(opt_root, 0)]
            while stack:
                if cancel_token is not None and cancel_token.is_cancelled:
                    break
                cur, depth = stack.pop()
                bin_dir = cur / "bin"
                if bin_dir.is_dir():
                    try:
                        for entry in sorted(bin_dir.iterdir()):
                            if _POSIX_PY_BIN_RE.match(entry.name) and entry.is_file() and os.access(entry, os.X_OK):
                                resolved = canonicalize_path(entry)
                                _add(
                                    _make_system_python_entry(
                                        env_path=cur,
                                        executable=resolved,
                                        version=_extract_py_version_from_dir(entry)
                                        or _extract_py_version_from_dir(cur),
                                        source="fixed_path",
                                        is_windows=False,
                                    ),
                                    resolved,
                                )
                    except OSError:
                        pass
                if depth >= 2:
                    continue
                try:
                    for child in sorted(cur.iterdir()):
                        if child.is_dir() and not child.is_symlink() and not _is_skipped_dir_path(child):
                            stack.append((child, depth + 1))
                except OSError:
                    continue

        # uv managed Pythons and pyenv versions
        managed_bases: list[Path] = [
            home_dir / ".local" / "share" / "uv" / "python",
            home_dir / ".pyenv" / "versions",
        ]
        if env_map.get("UV_PYTHON_INSTALL_DIR"):
            managed_bases.append(Path(env_map["UV_PYTHON_INSTALL_DIR"]))
        if env_map.get("PYENV_ROOT"):
            managed_bases.append(Path(env_map["PYENV_ROOT"]) / "versions")
        for base in managed_bases:
            if cancel_token is not None and cancel_token.is_cancelled:
                break
            if not base.is_dir():
                continue
            try:
                for cand in sorted(base.iterdir()):
                    if not cand.is_dir() or cand.is_symlink():
                        continue
                    exe = cand / "bin" / "python3"
                    if not exe.exists():
                        exe = cand / "bin" / "python"
                    if not exe.exists():
                        continue
                    resolved = canonicalize_path(exe)
                    _add(
                        _make_system_python_entry(
                            env_path=cand,
                            executable=resolved,
                            version=_extract_py_version_from_dir(cand),
                            source="fixed_path",
                            is_windows=False,
                        ),
                        resolved,
                    )
            except OSError:
                continue

        # POSIX user-site packages (~/.local/lib/python*/site-packages)
        local_lib = home_dir / ".local" / "lib"
        if local_lib.is_dir():
            try:
                for cand in sorted(local_lib.glob("python*")):
                    sp = cand / "site-packages"
                    if sp.is_dir() and _has_package_metadata(sp):
                        _add(
                            _make_system_python_entry(
                                env_path=sp,
                                executable=None,
                                version=_extract_py_version_from_dir(cand),
                                source="user_site",
                                is_windows=False,
                                site_packages_override=[sp],
                            ),
                            sp,
                        )
            except OSError:
                pass

    return sorted(found.values(), key=lambda e: e.path)


# ---------------------------------------------------------------------------
# 2. Standalone CLI tool discovery (pipx & uv tool)
# ---------------------------------------------------------------------------


def _parse_pipx_metadata(tool_dir: Path, sp_dirs: Sequence[Path]) -> tuple[str | None, str | None]:
    meta_file = tool_dir / "pipx_metadata.json"
    if meta_file.is_file():
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8", errors="replace"))
            main_pkg = data.get("main_package") or {}
            name = main_pkg.get("package") or main_pkg.get("package_or_url")
            ver = main_pkg.get("package_version")
            if name:
                return str(name), (str(ver) if ver else None)
        except Exception:
            pass
    pkgs = list_packages_direct(tool_dir, site_packages_dirs=sp_dirs)
    target_norm = _normalize_pkg_name(tool_dir.name)
    for pkg in pkgs:
        if _normalize_pkg_name(pkg["name"]) == target_norm:
            return pkg["name"], pkg["version"]
    return tool_dir.name, None


def _parse_uv_tool_receipt(tool_dir: Path, sp_dirs: Sequence[Path]) -> tuple[str | None, str | None]:
    receipt = tool_dir / "uv-receipt.toml"
    tool_name: str | None = None
    if receipt.is_file():
        try:
            text = receipt.read_text(encoding="utf-8", errors="replace")
            m = _UV_RECEIPT_NAME_RE.search(text)
            if m:
                tool_name = m.group(1).strip()
        except OSError:
            pass
    if not tool_name:
        tool_name = tool_dir.name
    pkgs = list_packages_direct(tool_dir, site_packages_dirs=sp_dirs)
    target_norm = _normalize_pkg_name(tool_name)
    for pkg in pkgs:
        if _normalize_pkg_name(pkg["name"]) == target_norm:
            return pkg["name"], pkg["version"]
    return tool_name, None


def discover_cli_tools(
    *,
    is_windows: bool | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    cancel_token: CancellationToken | None = None,
) -> list[ScannedEnv]:
    """Discover standalone CLI tools installed via pipx and uv tool."""
    win = is_windows_platform(is_windows)
    env_map = env if env is not None else os.environ
    home_dir = home if home is not None else Path.home()
    found: dict[str, ScannedEnv] = {}

    pipx_bases: list[Path] = []
    if env_map.get("PIPX_LOCAL_VENVS"):
        pipx_bases.append(Path(env_map["PIPX_LOCAL_VENVS"]))
    if env_map.get("PIPX_HOME"):
        pipx_bases.append(Path(env_map["PIPX_HOME"]) / "venvs")
    pipx_bases.append(home_dir / ".local" / "pipx" / "venvs")
    if win:
        local_app = Path(env_map["LOCALAPPDATA"]) if env_map.get("LOCALAPPDATA") else (home_dir / "AppData" / "Local")
        pipx_bases.append(local_app / "pipx" / "venvs")

    uv_tool_bases: list[Path] = []
    if env_map.get("UV_TOOL_DIR"):
        uv_tool_bases.append(Path(env_map["UV_TOOL_DIR"]))
    if win:
        roaming_app = Path(env_map["APPDATA"]) if env_map.get("APPDATA") else (home_dir / "AppData" / "Roaming")
        local_app = Path(env_map["LOCALAPPDATA"]) if env_map.get("LOCALAPPDATA") else (home_dir / "AppData" / "Local")
        uv_tool_bases.append(roaming_app / "uv" / "tools")
        uv_tool_bases.append(local_app / "uv" / "tools")
    else:
        xdg_data = Path(env_map["XDG_DATA_HOME"]) if env_map.get("XDG_DATA_HOME") else (home_dir / ".local" / "share")
        uv_tool_bases.append(xdg_data / "uv" / "tools")
        uv_tool_bases.append(home_dir / ".local" / "share" / "uv" / "tools")

    def _scan_tool_base(base: Path, kind: EnvKind, source: str, parser) -> None:
        if not base.is_dir():
            return
        try:
            children = sorted(p for p in base.iterdir() if p.is_dir() and not p.is_symlink())
        except OSError:
            return
        for tool_dir in children:
            if cancel_token is not None and cancel_token.is_cancelled:
                return
            if not (tool_dir / "pyvenv.cfg").is_file():
                continue
            key = _dedup_key(tool_dir, is_windows=win)
            if key in found:
                continue
            cfg = parse_pyvenv_cfg(tool_dir / "pyvenv.cfg")
            py = venv_python_path(tool_dir, is_windows=win)
            py_exists = py.exists()
            sp_dirs = discover_site_packages(tool_dir, kind=kind, is_windows=win)
            tool_name, tool_version = parser(tool_dir, sp_dirs)
            ver = cfg.get("version") or cfg.get("version_info") or _infer_version_from_site_packages(sp_dirs)
            found[key] = ScannedEnv(
                path=str(tool_dir),
                python_version=ver,
                disk_bytes=0,
                broken=not py_exists,
                reason=None if py_exists else "interpreter_missing",
                isolated_from_manager=_check_isolated(tool_dir),
                suggested_env_id=suggest_env_id(tool_dir),
                cfg=cfg,
                kind=kind,
                source=source,
                executable=str(py) if py_exists else None,
                site_packages=tuple(str(p) for p in sp_dirs),
                tool_name=tool_name,
                tool_version=tool_version,
            )

    for base in pipx_bases:
        if cancel_token is not None and cancel_token.is_cancelled:
            break
        _scan_tool_base(base, "pipx_tool", "pipx", _parse_pipx_metadata)
    for base in uv_tool_bases:
        if cancel_token is not None and cancel_token.is_cancelled:
            break
        _scan_tool_base(base, "uv_tool", "uv_tool", _parse_uv_tool_receipt)

    return sorted(found.values(), key=lambda e: e.path)


# ---------------------------------------------------------------------------
# 3. Root resolvers (Quick Scan & Full-Machine Fixed-Drive Scan)
# ---------------------------------------------------------------------------


def get_fixed_drives(*, is_windows: bool | None = None) -> list[Path]:
    """Enumerate local fixed drives on Windows (`DRIVE_FIXED`), or non-virtual roots on POSIX."""
    win = is_windows_platform(is_windows)
    if win:
        drives: list[Path] = []
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        buf_len = kernel32.GetLogicalDriveStringsW(0, None)
        if buf_len <= 0:
            return drives
        buf = ctypes.create_unicode_buffer(buf_len + 1)
        written = kernel32.GetLogicalDriveStringsW(buf_len + 1, buf)
        if written <= 0:
            return drives
        raw = buf.value
        # Parse null-separated strings across full written buffer.
        joined = ctypes.wstring_at(buf, written)
        for token in joined.split("\x00"):
            if not token:
                continue
            if kernel32.GetDriveTypeW(token) == DRIVE_FIXED:
                drives.append(Path(token))
        return drives

    roots: list[Path] = []
    for cand in (Path("/home"), Path("/Users"), Path("/opt")):
        if cand.is_dir():
            roots.append(cand)
    home = Path.home()
    if home.is_dir() and not any(home == r or home.is_relative_to(r) for r in roots):
        roots.append(home)
    return roots


def quick_scan_roots(
    *,
    is_windows: bool | None = None,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> list[Path]:
    """Return high-signal existing directories for Quick Scan."""
    win = is_windows_platform(is_windows)
    home_dir = home if home is not None else Path.home()
    env_map = env if env is not None else os.environ

    candidates: list[Path] = [Path.cwd()]
    for name in ("Desktop", "Documents", "Projects", "Dev", "Workspace", "Workspaces", "repos", "src", "code", "github"):
        candidates.append(home_dir / name)
    for rel in (
        ".virtualenvs",
        ".venvs",
        ".conda/envs",
        "miniconda3/envs",
        "anaconda3/envs",
        "miniforge3/envs",
        "mambaforge/envs",
        ".cache/pypoetry/virtualenvs",
        ".local/share/virtualenvs",
    ):
        candidates.append(home_dir / rel)
    if win:
        local_app = Path(env_map["LOCALAPPDATA"]) if env_map.get("LOCALAPPDATA") else (home_dir / "AppData" / "Local")
        program_data = Path(env_map["PROGRAMDATA"]) if env_map.get("PROGRAMDATA") else Path(r"C:\ProgramData")
        candidates.extend(
            [
                local_app / "pypoetry" / "Cache" / "virtualenvs",
                local_app / "miniconda3" / "envs",
                local_app / "anaconda3" / "envs",
                local_app / "miniforge3" / "envs",
                local_app / "mambaforge" / "envs",
                program_data / "miniconda3" / "envs",
                program_data / "anaconda3" / "envs",
                program_data / "miniforge3" / "envs",
                program_data / "mambaforge" / "envs",
            ]
        )

    seen: set[str] = set()
    roots: list[Path] = []
    for cand in candidates:
        if not cand.is_dir():
            continue
        key = _dedup_key(cand, is_windows=win)
        if key not in seen:
            seen.add(key)
            roots.append(cand)
    return roots


def default_scan_roots() -> list[Path]:
    """Backwards-compatible alias for quick_scan_roots()."""
    return quick_scan_roots()


def _fast_path_key(path_str: str, *, is_windows: bool) -> str:
    if is_windows:
        raw = path_str.replace("/", "\\")
        while len(raw) > 3 and raw.endswith("\\"):
            raw = raw[:-1]
        return raw.lower()
    raw = path_str
    while len(raw) > 1 and raw.endswith("/"):
        raw = raw[:-1]
    return raw


# ---------------------------------------------------------------------------
# Unified streaming & cancellable 3-phase parallel scanner
# ---------------------------------------------------------------------------


def scan_environments(
    roots: Sequence[Path | str] | None = None,
    *,
    max_depth: int | None = None,
    with_size: bool = True,
    mode: Literal["custom", "quick", "full"] | None = None,
    include_system: bool = False,
    include_tools: bool = False,
    cancel_token: CancellationToken | None = None,
    on_progress: Callable[[str], None] | None = None,
    on_found: Callable[[ScannedEnv], None] | None = None,
) -> list[ScannedEnv]:
    """Scan virtual environments, optional system Pythons, and optional CLI tools.

    Phase ordering (minimizes time-to-first-result):
    1. System/standalone Python interpreters and CLI tools (pipx / uv tool).
    2. In `mode="full"`, high-signal `quick_scan_roots()` (including system Conda dirs).
    3. In `mode="full"`, parallel fixed-drive sweep over remaining first-level subdirs.

    Uses pure-string paths and a single `os.scandir` loop per directory with immediate
    hit-and-stop on `pyvenv.cfg` / `conda-meta`. Supports cooperative cancellation via
    `cancel_token` (retaining items found prior to cancellation) and thread-safe
    `on_found` / throttled `on_progress` callbacks.
    """
    win = is_windows_platform()
    effective_mode: Literal["custom", "quick", "full"] = mode or ("custom" if roots is not None else "quick")
    effective_depth = max_depth if max_depth is not None else (6 if effective_mode == "full" else 4)

    found: dict[str, ScannedEnv] = {}
    state_lock = threading.Lock()
    visited_dirs = 0
    last_progress_at = 0.0

    def _is_cancelled() -> bool:
        return cancel_token is not None and cancel_token.is_cancelled

    def _emit_progress(path_str: str, *, force: bool = False) -> None:
        nonlocal visited_dirs, last_progress_at
        if on_progress is None:
            return
        with state_lock:
            visited_dirs += 1
            now = time.monotonic()
            if force or last_progress_at == 0.0 or (now - last_progress_at) >= _PROGRESS_INTERVAL_SEC:
                last_progress_at = now
                on_progress(path_str)

    def _record(item: ScannedEnv, dedup_target: Path | str | None = None) -> None:
        key = _dedup_key(dedup_target if dedup_target is not None else item.path, is_windows=win)
        with state_lock:
            if _is_cancelled():
                return
            if key in found:
                return
            found[key] = item
            if on_found is not None:
                on_found(item)

    def _walk_subtree(
        start_str: str,
        start_depth: int,
        depth_limit: int,
        disk_source: str,
        skip_paths: frozenset[str] = frozenset(),
        skip_basenames: frozenset[str] = frozenset(),
    ) -> None:
        stack: list[tuple[str, int]] = [(start_str, start_depth)]
        while stack:
            if _is_cancelled():
                return
            cur_str, depth = stack.pop()
            _emit_progress(cur_str)

            hit_kind: Literal["venv", "conda"] | None = None
            subdirs: list[str] | None = [] if depth < depth_limit else None
            try:
                with os.scandir(cur_str) as it:
                    for entry in it:
                        if _is_cancelled():
                            return
                        name_low = entry.name.lower()
                        try:
                            if name_low == "pyvenv.cfg" and entry.is_file(follow_symlinks=True):
                                hit_kind = "venv"
                                break
                            if name_low == "conda-meta" and entry.is_dir(follow_symlinks=False):
                                hit_kind = "conda"
                                break
                            if subdirs is None:
                                continue
                            if name_low in SKIP_DIRS_LOWER:
                                continue
                            if not entry.is_dir(follow_symlinks=False):
                                continue
                            if _should_skip_entry(entry, is_windows=win):
                                continue
                            child_str = entry.path
                            if skip_basenames and name_low in skip_basenames:
                                if _fast_path_key(child_str, is_windows=win) in skip_paths:
                                    continue
                            subdirs.append(child_str)
                        except OSError:
                            continue
            except OSError:
                continue

            if hit_kind == "venv":
                _record(
                    inspect_venv(
                        Path(cur_str),
                        with_size=with_size,
                        source=disk_source,
                        cancel_token=cancel_token,
                    )
                )
                continue
            if hit_kind == "conda":
                _record(
                    inspect_conda_env(
                        Path(cur_str),
                        with_size=with_size,
                        source=disk_source,
                        cancel_token=cancel_token,
                        is_windows=win,
                    )
                )
                continue

            if subdirs:
                next_depth = depth + 1
                for child_str in subdirs:
                    stack.append((child_str, next_depth))

    # Phase 1 (< 50ms): Standalone / system Python interpreters & CLI tools (no PATH)
    if include_system and not _is_cancelled():
        _emit_progress("system_python", force=True)
        for item in discover_system_pythons(is_windows=win, cancel_token=cancel_token):
            if _is_cancelled():
                break
            _record(item, Path(item.executable) if item.executable else Path(item.path))

    if include_tools and not _is_cancelled():
        _emit_progress("cli_tools", force=True)
        for item in discover_cli_tools(is_windows=win, cancel_token=cancel_token):
            if _is_cancelled():
                break
            _record(item, Path(item.path))

    if _is_cancelled():
        return sorted(found.values(), key=lambda e: (e.kind, e.path))

    # Phase 2 (< 0.5s): High-signal quick roots (in full mode) or requested quick/custom roots
    if effective_mode == "full":
        drive_roots = get_fixed_drives(is_windows=win)
        drive_keys = {_dedup_key(d, is_windows=win) for d in drive_roots}
        quick_roots = [
            r
            for r in quick_scan_roots(is_windows=win)
            if _dedup_key(r, is_windows=win) not in drive_keys and r.parent != r
        ]
        phase2_depth = min(effective_depth, 4)
        phase2_paths: set[str] = set()
        phase2_basenames: set[str] = set()

        for qroot in quick_roots:
            if _is_cancelled():
                break
            if not qroot.is_dir():
                continue
            _walk_subtree(
                str(qroot),
                0,
                phase2_depth,
                "quick_scan",
                frozenset(phase2_paths),
                frozenset(phase2_basenames),
            )
            if not _is_cancelled():
                for variant in (str(qroot), str(canonicalize_path(qroot))):
                    vkey = _fast_path_key(variant, is_windows=win)
                    phase2_paths.add(vkey)
                    base = os.path.basename(vkey)
                    if base:
                        phase2_basenames.add(base)

        # Phase 3: Parallel sweep over remaining first-level subdirs of fixed drives
        if not _is_cancelled():
            skip_paths = frozenset(phase2_paths)
            skip_basenames = frozenset(phase2_basenames)
            phase3_seeds: list[tuple[str, int]] = []
            for drive in drive_roots:
                if _is_cancelled():
                    break
                drive_str = str(drive)
                if not drive.is_dir():
                    continue
                hit_kind: Literal["venv", "conda"] | None = None
                drive_children: list[str] = []
                try:
                    with os.scandir(drive_str) as it:
                        for entry in it:
                            if _is_cancelled():
                                break
                            name_low = entry.name.lower()
                            try:
                                if name_low == "pyvenv.cfg" and entry.is_file(follow_symlinks=True):
                                    hit_kind = "venv"
                                    break
                                if name_low == "conda-meta" and entry.is_dir(follow_symlinks=False):
                                    hit_kind = "conda"
                                    break
                                if effective_depth <= 0:
                                    continue
                                if name_low in SKIP_DIRS_LOWER:
                                    continue
                                if not entry.is_dir(follow_symlinks=False):
                                    continue
                                if _should_skip_entry(entry, is_windows=win):
                                    continue
                                child_str = entry.path
                                if skip_basenames and name_low in skip_basenames:
                                    if _fast_path_key(child_str, is_windows=win) in skip_paths:
                                        continue
                                drive_children.append(child_str)
                            except OSError:
                                continue
                except OSError:
                    continue

                if hit_kind == "venv":
                    _record(
                        inspect_venv(
                            drive,
                            with_size=with_size,
                            source="full_scan",
                            cancel_token=cancel_token,
                        )
                    )
                elif hit_kind == "conda":
                    _record(
                        inspect_conda_env(
                            drive,
                            with_size=with_size,
                            source="full_scan",
                            cancel_token=cancel_token,
                            is_windows=win,
                        )
                    )
                else:
                    for child_str in drive_children:
                        phase3_seeds.append((child_str, 1))

            if phase3_seeds and not _is_cancelled():
                max_workers = min(6, (os.cpu_count() or 4), len(phase3_seeds))
                with ThreadPoolExecutor(max_workers=max_workers) as pool:
                    futures = [
                        pool.submit(
                            _walk_subtree,
                            seed_str,
                            seed_depth,
                            effective_depth,
                            "full_scan",
                            skip_paths,
                            skip_basenames,
                        )
                        for seed_str, seed_depth in phase3_seeds
                    ]
                    for fut in as_completed(futures):
                        fut.result()
                        if _is_cancelled():
                            for pending in futures:
                                pending.cancel()
    else:
        if effective_mode == "quick" and not roots:
            start = quick_scan_roots(is_windows=win)
            disk_source = "quick_scan"
        else:
            start = [Path(r) for r in (roots or ())]
            disk_source = "disk"

        for root in start:
            if _is_cancelled():
                break
            if not root.is_dir():
                continue
            _walk_subtree(str(root), 0, effective_depth, disk_source)

    return sorted(found.values(), key=lambda e: (e.kind, e.path))


def adopt_scanned(broker, env: ScannedEnv, *, env_id: str | None = None):
    """Register through the broker so the self-isolation check always applies."""
    return broker.adopt_environment(env_id or env.suggested_env_id, env.path)


def total_bytes(envs: Iterable[ScannedEnv]) -> int:
    return sum(e.disk_bytes for e in envs)

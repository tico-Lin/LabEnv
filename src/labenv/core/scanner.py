"""Existing virtual environment scanner (two-tier).

Tier 1 (fast): locate venvs, parse pyvenv.cfg, measure disk usage, detect broken
interpreters. Never spawns a process.
Tier 2 (deep, on demand): list packages via uv and adopt into the Registry
through the broker (which enforces the self-isolation check).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

from .paths import assert_isolated_from_self_runtime, venv_python_path

SKIP_DIRS = frozenset(
    {"node_modules", ".git", "site-packages", "__pycache__", ".tox", ".mypy_cache", ".cache", "dist-packages"}
)
VENV_NAMES = frozenset({".venv", "venv", "env", ".env"})
MAX_FILES_FOR_SIZE = 300_000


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

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "python_version": self.python_version,
            "disk_bytes": self.disk_bytes,
            "broken": self.broken,
            "reason": self.reason,
            "isolated_from_manager": self.isolated_from_manager,
            "suggested_env_id": self.suggested_env_id,
        }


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


def dir_size(root: Path, limit_files: int = MAX_FILES_FOR_SIZE) -> int:
    total = 0
    seen = 0
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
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


def inspect_venv(path: Path, *, with_size: bool = True) -> ScannedEnv:
    cfg = parse_pyvenv_cfg(path / "pyvenv.cfg")
    version = cfg.get("version") or cfg.get("version_info")
    reasons: list[str] = []
    py = venv_python_path(path)
    # A dangling symlink also counts as a missing interpreter.
    if not py.exists():
        reasons.append("interpreter_missing")
    home = cfg.get("home")
    if home and not Path(home).exists():
        reasons.append("base_python_missing")
    isolated = True
    try:
        assert_isolated_from_self_runtime(path)
    except Exception:
        isolated = False
    return ScannedEnv(
        path=str(path),
        python_version=version,
        disk_bytes=dir_size(path) if with_size else 0,
        broken=bool(reasons),
        reason=",".join(reasons) or None,
        isolated_from_manager=isolated,
        suggested_env_id=suggest_env_id(path),
        cfg=cfg,
    )


def default_scan_roots() -> list[Path]:
    home = Path.home()
    roots = [Path.cwd(), home / ".virtualenvs", home / ".venvs"]
    return [r for r in roots if r.is_dir()]


def scan_environments(
    roots: Sequence[Path | str] | None = None,
    *,
    max_depth: int = 4,
    with_size: bool = True,
) -> list[ScannedEnv]:
    """Fast tier: find venvs below roots (never descends into a found venv)."""
    start = [Path(r) for r in roots] if roots else default_scan_roots()
    found: dict[str, ScannedEnv] = {}

    def walk(cur: Path, depth: int) -> None:
        if (cur / "pyvenv.cfg").is_file():
            key = str(cur.resolve())
            if key not in found:
                found[key] = inspect_venv(cur, with_size=with_size)
            return
        if depth >= max_depth:
            return
        try:
            children = sorted(p for p in cur.iterdir() if p.is_dir() and not p.is_symlink())
        except OSError:
            return
        for child in children:
            if child.name in SKIP_DIRS:
                continue
            walk(child, depth + 1)

    for r in start:
        if r.is_dir():
            walk(r, 0)
    return sorted(found.values(), key=lambda e: e.path)


def deep_list_packages(broker, env: ScannedEnv) -> list[dict]:
    """Deep tier: package listing on demand (requires a working interpreter)."""
    if env.broken:
        return []
    pkgs = broker.uv.list_packages(venv_python_path(Path(env.path)))
    return [{"name": p.name, "version": p.version} for p in pkgs]


def adopt_scanned(broker, env: ScannedEnv, *, env_id: str | None = None):
    """Register through the broker so the self-isolation check always applies."""
    return broker.adopt_environment(env_id or env.suggested_env_id, env.path)


def total_bytes(envs: Iterable[ScannedEnv]) -> int:
    return sum(e.disk_bytes for e in envs)

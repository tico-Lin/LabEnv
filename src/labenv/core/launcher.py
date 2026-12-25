"""Launcher shim: dispatch to the currently active manager slot.

Stdlib only; must never import labenv or Qt. Installed copies live at
<root>/launcher/launcher.py so desktop shortcuts and PATH wrappers keep
working after an A/B slot switch.

Usage: launcher.py [--root DIR] (gui|cli) [args...]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

POINTER_NAME = "manager_active_slot.json"
_WIN = os.name == "nt"


def _entry_candidates(slot: Path, kind: str) -> list[Path]:
    name = "labenv-gui" if kind == "gui" else "labenv"
    if _WIN:
        return [slot / "Scripts" / f"{name}.exe"]
    return [slot / "bin" / name]


def _is_source_slot(slot: Path) -> bool:
    return (slot / "src" / "labenv" / "__init__.py").is_file()


def is_valid_slot(slot: Path, kind: str = "cli") -> bool:
    if not slot.is_dir():
        return False
    if any(c.is_file() for c in _entry_candidates(slot, kind)):
        return True
    return _is_source_slot(slot)


def read_pointer(root: Path) -> dict:
    try:
        data = json.loads((root / POINTER_NAME).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _slot_dirs(root: Path) -> list[Path]:
    return [root / "slots", root / "manager" / "releases"]


def _find_slot(root: Path, name: str) -> Path | None:
    if not name or name in {".", ".."}:
        return None
    p = Path(name)
    if p.is_absolute():
        cand = p.resolve()
        if cand.is_dir() and any(cand.is_relative_to(base.resolve()) for base in _slot_dirs(root)):
            return cand
        return None
    if "/" in name or "\\" in name:
        return None
    for base in _slot_dirs(root):
        cand = base / name
        if cand.is_dir():
            return cand
    return None


def resolve_slot(root: Path, kind: str = "cli") -> Path | None:
    """Pointer active_slot, then previous_slot, then slot_a, then newest slot."""
    ptr = read_pointer(root)
    for key in ("active_slot", "previous_slot"):
        slot = _find_slot(root, str(ptr.get(key) or ""))
        if slot is not None and is_valid_slot(slot, kind):
            return slot
    slot = _find_slot(root, "slot_a")
    if slot is not None and is_valid_slot(slot, kind):
        return slot
    found: list[Path] = []
    for base in _slot_dirs(root):
        if base.is_dir():
            found += [p for p in base.iterdir() if p.is_dir()]
    found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for p in found:
        if is_valid_slot(p, kind):
            return p
    return None


def build_command(slot: Path, kind: str, argv: list[str]) -> tuple[list[str], dict]:
    """Return (command, extra_env) for a resolved slot."""
    for cand in _entry_candidates(slot, kind):
        if cand.is_file():
            return [str(cand), *argv], {}
    py = slot / ("Scripts/python.exe" if _WIN else "bin/python")
    interp = str(py) if py.is_file() else sys.executable
    module = "labenv.ui.app" if kind == "gui" else "labenv.cli"
    code = f"import sys; from {module} import main; sys.exit(main())"
    if kind == "cli":
        code = f"import sys; from {module} import main; sys.exit(main(sys.argv[1:]))"
    return [interp, "-c", code, *argv], {"PYTHONPATH": str(slot / "src")}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root_override = os.environ.get("LABENV_INSTALL_ROOT")
    if args and args[0] == "--root" and len(args) >= 2:
        root_override = args[1]
        args = args[2:]
    root = Path(root_override) if root_override else Path(__file__).resolve().parent.parent
    if not args or args[0] not in {"gui", "cli"}:
        sys.stderr.write("usage: launcher.py [--root DIR] (gui|cli) [args...]\n")
        return 64
    kind, rest = args[0], args[1:]
    slot = resolve_slot(root, kind)
    if slot is None:
        sys.stderr.write(f"LabEnv: no valid slot found under {root}\n")
        return 66
    cmd, extra = build_command(slot, kind, rest)
    env = dict(os.environ)
    env.update(extra)
    env["LABENV_DATA_DIR"] = str(root)
    if kind == "gui" and _WIN:
        subprocess.Popen(cmd, env=env, creationflags=0x08000000 | 0x00000008, close_fds=True)
        return 0
    if _WIN:
        return subprocess.call(cmd, env=env)
    os.execve(cmd[0], cmd, env)
    return 0  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())

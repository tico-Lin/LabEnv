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


def _slot_python_candidates(slot: Path, kind: str) -> list[Path]:
    if _WIN:
        if kind == "gui":
            return [slot / "Scripts" / "pythonw.exe", slot / "Scripts" / "python.exe"]
        return [slot / "Scripts" / "python.exe"]
    return [slot / "bin" / "python", slot / "bin" / "python3"]


def _infer_root_from_slot(slot: Path) -> Path | None:
    if slot.parent.name == "releases" and slot.parent.parent.name == "manager":
        return slot.parent.parent.parent
    if slot.parent.name == "slots":
        return slot.parent.parent
    return None


def _resolve_source_slot_interpreter(slot: Path, kind: str, root: Path | None) -> str:
    for cand in _slot_python_candidates(slot, kind):
        if cand.is_file():
            return str(cand)
    eff_root = root if root is not None else _infer_root_from_slot(slot)
    if eff_root is not None:
        slot_resolved = slot.resolve()
        seen: set[Path] = {slot_resolved}
        fallback_slots: list[Path] = []

        def _add(cand_slot: Path | None) -> None:
            if cand_slot is None or not cand_slot.is_dir():
                return
            r = cand_slot.resolve()
            if r not in seen:
                seen.add(r)
                fallback_slots.append(cand_slot)

        _add(eff_root / "slots" / "slot_a")
        prev_name = str(read_pointer(eff_root).get("previous_slot") or "")
        _add(_find_slot(eff_root, prev_name))
        slots_dir = eff_root / "slots"
        if slots_dir.is_dir():
            others = [p for p in slots_dir.iterdir() if p.is_dir()]
            others.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for other in others:
                _add(other)

        for fb in fallback_slots:
            for cand in _slot_python_candidates(fb, kind):
                if cand.is_file():
                    return str(cand)
    return sys.executable


def build_command(
    slot: Path,
    kind: str,
    argv: list[str],
    *,
    root: Path | None = None,
) -> tuple[list[str], dict]:
    """Return (command, extra_env) for a resolved slot."""
    for cand in _entry_candidates(slot, kind):
        if cand.is_file():
            return [str(cand), *argv], {}
    interp = _resolve_source_slot_interpreter(slot, kind, root)
    module = "labenv.ui.app" if kind == "gui" else "labenv.cli"
    code = f"import sys; from {module} import main; sys.exit(main())"
    if kind == "cli":
        code = f"import sys; from {module} import main; sys.exit(main(sys.argv[1:]))"
    return [interp, "-c", code, *argv], {"PYTHONPATH": str(slot / "src")}


def report_gui_crash(
    root: Path,
    summary: str,
    detail: str | None = None,
    *,
    message_box_fn=None,
) -> Path:
    """Persist startup_error.log and display a native Windows MessageBoxW (or stderr on POSIX)."""
    import tempfile
    from datetime import datetime, timezone

    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    content = f"[{stamp}] LabEnv GUI startup error\nSummary: {summary}\n"
    if detail:
        content += f"\n{detail.rstrip()}\n"
    content += "\n" + ("-" * 60) + "\n"

    log_path = root / "startup_error.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(content)
    except OSError:
        log_path = Path(tempfile.gettempdir()) / "labenv_startup_error.log"
        try:
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(content)
        except OSError:
            pass

    body = f"LabEnv failed to start:\n\n{summary}\n\nDetails were written to:\n{log_path}"
    if message_box_fn is not None:
        message_box_fn("LabEnv Startup Error", body)
    elif _WIN:
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, body, "LabEnv Startup Error", 0x10)  # type: ignore[attr-defined]
        except Exception:
            sys.stderr.write(body + "\n")
    else:
        sys.stderr.write(body + "\n")
    return log_path


def _launch_windows_gui(
    cmd: list[str],
    env: dict[str, str],
    root: Path,
    *,
    probe_timeout: float = 1.0,
    popen_fn=subprocess.Popen,
    message_box_fn=None,
) -> int:
    """Spawn Windows GUI detached and briefly probe for immediate crash exits (e.g. missing DLL/Qt plugin)."""
    stderr_log = root / "last_gui_stderr.log"
    err_fh = None
    stderr_target = subprocess.DEVNULL
    try:
        stderr_log.parent.mkdir(parents=True, exist_ok=True)
        err_fh = stderr_log.open("wb")
        stderr_target = err_fh
    except OSError:
        err_fh = None
        stderr_target = subprocess.DEVNULL

    try:
        proc = popen_fn(
            cmd,
            env=env,
            stderr=stderr_target,
            creationflags=0x08000000 | 0x00000008,
            close_fds=True,
        )
    finally:
        if err_fh is not None:
            try:
                err_fh.close()
            except OSError:
                pass

    try:
        rc = proc.wait(timeout=probe_timeout)
    except subprocess.TimeoutExpired:
        return 0

    if rc == 0:
        return 0

    captured = ""
    try:
        if stderr_log.is_file():
            captured = stderr_log.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        captured = ""
    report_gui_crash(
        root,
        f"LabEnv GUI exited immediately with code {rc}.",
        detail=captured or None,
        message_box_fn=message_box_fn,
    )
    return int(rc)


def main(argv: list[str] | None = None) -> int:
    import traceback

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
    try:
        slot = resolve_slot(root, kind)
        if slot is None:
            msg = f"No valid LabEnv slot found under {root}"
            if kind == "gui":
                report_gui_crash(root, msg)
            else:
                sys.stderr.write(f"LabEnv: {msg}\n")
            return 66
        cmd, extra = build_command(slot, kind, rest, root=root)
        env = dict(os.environ)
        env.update(extra)
        env["LABENV_DATA_DIR"] = str(root)
        env.setdefault("PYTHONUTF8", "1")
        if kind == "gui" and _WIN:
            return _launch_windows_gui(cmd, env, root)
        if _WIN:
            return subprocess.call(cmd, env=env)
        os.execve(cmd[0], cmd, env)
        return 0  # pragma: no cover
    except Exception as exc:
        if kind == "gui":
            report_gui_crash(root, str(exc), traceback.format_exc())
            return 1
        sys.stderr.write(f"LabEnv launcher error: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())

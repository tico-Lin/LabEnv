"""Diagnostics report (labenv doctor). Core module: no Qt imports."""

from __future__ import annotations

import json
import os
import platform
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import __version__
from .launcher import read_pointer
from .updater import redact_secrets

SCHEMA_VERSION = 1


def _dpi_info() -> dict[str, Any]:
    info: dict[str, Any] = {
        "QT_SCALE_FACTOR": os.environ.get("QT_SCALE_FACTOR"),
        "QT_AUTO_SCREEN_SCALE_FACTOR": os.environ.get("QT_AUTO_SCREEN_SCALE_FACTOR"),
        "QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM"),
    }
    if os.name == "nt":
        try:
            import ctypes

            factor = ctypes.c_int(0)
            ctypes.windll.shcore.GetScaleFactorForMonitor(  # type: ignore[attr-defined]
                ctypes.windll.user32.MonitorFromWindow(0, 1), ctypes.byref(factor)  # type: ignore[attr-defined]
            )
            info["windows_scale_percent"] = factor.value or None
        except Exception:
            info["windows_scale_percent"] = None
    return info


def _uv_version(broker) -> str | None:
    try:
        return broker.uv.version()
    except Exception as exc:
        return f"unavailable: {type(exc).__name__}"


def _sqlite_state(db_path: Path) -> dict[str, Any]:
    state: dict[str, Any] = {
        "path": str(db_path),
        "exists": db_path.is_file(),
        "sqlite_version": sqlite3.sqlite_version,
    }
    if not db_path.is_file():
        return state
    try:
        conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=3.0)
        try:
            state["journal_mode"] = conn.execute("PRAGMA journal_mode").fetchone()[0]
            state["user_version"] = conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error as exc:
        state["error"] = str(exc)
    return state


def _slot_state(root: Path) -> dict[str, Any]:
    from .launcher import resolve_slot

    ptr = read_pointer(root)
    resolved = resolve_slot(root, "cli")
    return {
        "pointer_file": str(root / "manager_active_slot.json"),
        "pointer_present": bool(ptr),
        "active_slot": ptr.get("active_slot"),
        "active_version": ptr.get("active_version"),
        "previous_slot": ptr.get("previous_slot"),
        "resolved_slot": str(resolved) if resolved else None,
    }


def collect_report(broker, *, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    from .scanner import inspect_venv

    envs = []
    broken = []
    for rec in broker.registry.list_environments():
        path = Path(rec.venv_path)
        entry = {
            "env_id": rec.env_id,
            "python_version": rec.python_version,
            "status": rec.status,
            "venv_path": rec.venv_path,
        }
        if path.is_dir():
            scanned = inspect_venv(path, with_size=False)
            entry["broken"] = scanned.broken or rec.status == "broken"
            entry["reason"] = scanned.reason
        else:
            entry["broken"] = True
            entry["reason"] = "path_missing"
        envs.append(entry)
        if entry["broken"]:
            broken.append(rec.env_id)

    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "labenv_version": __version__,
        "os": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
        },
        "python": {"version": platform.python_version(), "executable": sys.executable},
        "uv": {"binary": str(broker.uv.uv_binary), "version": _uv_version(broker)},
        "dpi": _dpi_info(),
        "offline_mode": bool(broker.settings.offline_mode),
        "language": broker.settings.language,
        "data_dir": str(broker.paths.root) if hasattr(broker.paths, "root") else None,
        "registry": _sqlite_state(broker.paths.registry_db),
        "slots": _slot_state(broker.paths.manager_active_slot_json.parent),
        "environments": envs,
        "broken_environments": broken,
    }
    if extra:
        report["extra"] = extra
    return report


def render_json(report: dict[str, Any]) -> str:
    return redact_secrets(json.dumps(report, indent=2, ensure_ascii=False, default=str))


def render_text(report: dict[str, Any]) -> str:
    lines = [
        f"LabEnv {report['labenv_version']} diagnostics ({report['generated_at']})",
        f"OS: {report['os']['system']} {report['os']['release']} ({report['os']['machine']})",
        f"Python: {report['python']['version']}",
        f"uv: {report['uv']['version']} ({report['uv']['binary']})",
        f"Offline mode: {report['offline_mode']}",
        f"SQLite: {report['registry'].get('journal_mode', 'n/a')} "
        f"(v{report['registry']['sqlite_version']})",
        f"Active slot: {report['slots']['active_slot']} -> {report['slots']['resolved_slot']}",
        f"Environments: {len(report['environments'])}, broken: {len(report['broken_environments'])}",
    ]
    for env_id in report["broken_environments"]:
        lines.append(f"  broken: {env_id}")
    return redact_secrets("\n".join(lines))


def export_report(report: dict[str, Any], dest: Path) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(render_json(report) + "\n", encoding="utf-8")
    return dest

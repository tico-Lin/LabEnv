#!/usr/bin/env python3
"""Detached pure-stdlib Manager self-update pointer switcher with automatic rollback.

Avoids Windows in-place binary locking (WinError 32) AND avoids OS symlinks / NTFS
junctions by flipping `manager_active_slot.json` atomically after the parent Manager
process exits, then validating the new version and auto-rolling back on healthcheck failure.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        SYNCHRONIZE = 0x00100000
        handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if not handle:
            return False
        try:
            WAIT_TIMEOUT = 0x00000102
            res = ctypes.windll.kernel32.WaitForSingleObject(handle, 0)
            return res == WAIT_TIMEOUT
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _wait_for_pid_exit(pid: int, timeout_seconds: float) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if not _is_pid_alive(pid):
            return True
        time.sleep(0.1)
    return not _is_pid_alive(pid)


def _atomic_write_json(target: Path, payload: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp_path, target)
                return
            except PermissionError:
                time.sleep(0.05 * (attempt + 1))
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LabEnv detached self-update pointer switcher.")
    parser.add_argument("--wait-pid", type=int, default=0, help="Parent Manager PID to wait for.")
    parser.add_argument("--wait-timeout", type=float, default=15.0)
    parser.add_argument("--pointer-file", type=Path, required=True)
    parser.add_argument("--new-slot", type=Path, required=True)
    parser.add_argument("--new-version", required=True)
    parser.add_argument(
        "--healthcheck-cmd-json",
        default=None,
        help="Optional JSON-encoded argv list to verify the new slot before finalizing.",
    )
    parser.add_argument("--healthcheck-timeout", type=float, default=10.0)
    ns = parser.parse_args(argv)

    if ns.wait_pid > 0:
        if not _wait_for_pid_exit(ns.wait_pid, ns.wait_timeout):
            print(f"Timed out waiting for parent PID {ns.wait_pid} to exit.", file=sys.stderr)
            return 2

    if not ns.new_slot.is_dir():
        print(f"New release slot does not exist: {ns.new_slot}", file=sys.stderr)
        return 1

    previous_payload: dict = {}
    if ns.pointer_file.is_file():
        try:
            previous_payload = json.loads(ns.pointer_file.read_text(encoding="utf-8"))
        except Exception:
            previous_payload = {}

    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    updated_payload = {
        "schema_version": 1,
        "active_slot": str(ns.new_slot.resolve()),
        "active_version": ns.new_version,
        "previous_slot": previous_payload.get("active_slot"),
        "previous_version": previous_payload.get("active_version"),
        "updated_at": now_iso,
    }
    _atomic_write_json(ns.pointer_file, updated_payload)

    if ns.healthcheck_cmd_json:
        cmd = json.loads(ns.healthcheck_cmd_json)
        try:
            res = subprocess.run(
                cmd,
                cwd=str(ns.new_slot),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                timeout=ns.healthcheck_timeout,
                check=False,
            )
            ok = res.returncode == 0
        except Exception:
            ok = False

        if not ok:
            # Automatic atomic rollback to previous active pointer.
            if previous_payload:
                previous_payload["rolled_back_at"] = datetime.now(timezone.utc).isoformat(
                    timespec="seconds"
                )
                _atomic_write_json(ns.pointer_file, previous_payload)
            else:
                ns.pointer_file.unlink(missing_ok=True)
            print("Self-update healthcheck failed; rolled back pointer automatically.", file=sys.stderr)
            return 3

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

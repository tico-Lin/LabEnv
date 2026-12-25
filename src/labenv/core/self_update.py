"""Detached manager self-update spawning.

The helper is first copied to the system temp directory so that replacing or
deleting the running manager's files never touches a locked executable on
Windows. Stdlib only.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Sequence

HELPER_NAME = "self_update_helper.py"


def helper_source_path() -> Path:
    return Path(__file__).resolve().with_name(HELPER_NAME)


def stage_helper_in_temp() -> Path:
    """Copy the helper into a fresh directory under tempfile.gettempdir()."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="labenv-selfupdate-", dir=tempfile.gettempdir()))
    dest = tmp_dir / HELPER_NAME
    shutil.copy2(helper_source_path(), dest)
    return dest


def _detach_kwargs() -> dict:
    if os.name == "nt":
        flags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
        return {"creationflags": flags, "close_fds": True}
    return {"start_new_session": True, "close_fds": True}


def spawn_self_update_helper(
    *,
    pointer_file: Path,
    new_slot: Path | str,
    new_version: str,
    wait_pid: int | None = None,
    healthcheck_cmd: Sequence[str] | None = None,
    wait_timeout: float = 60.0,
    healthcheck_timeout: float = 30.0,
) -> subprocess.Popen:
    """Stage the helper in temp and launch it as an independent process."""
    staged = stage_helper_in_temp()
    base_py = getattr(sys, "_base_executable", None)
    python = base_py if (base_py and Path(base_py).is_file()) else sys.executable
    cmd = [
        python,
        str(staged),
        "--wait-pid",
        str(os.getpid() if wait_pid is None else wait_pid),
        "--wait-timeout",
        str(wait_timeout),
        "--pointer-file",
        str(pointer_file),
        "--new-slot",
        str(new_slot),
        "--new-version",
        new_version,
        "--healthcheck-timeout",
        str(healthcheck_timeout),
    ]
    if healthcheck_cmd:
        cmd += ["--healthcheck-cmd-json", json.dumps(list(healthcheck_cmd))]
    return subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **_detach_kwargs(),
    )

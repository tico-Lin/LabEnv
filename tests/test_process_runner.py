"""Tests for subprocess environment scrubbing, streaming output, and process-tree cancellation."""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

from labenv.core.process_runner import (
    CancellationToken,
    build_isolated_env,
    run_streaming_process,
)


def test_build_isolated_env_scrubs_host_pollution_without_mutating_os_environ(
    tmp_path: Path,
) -> None:
    polluted_host = {
        "PATH": "/usr/bin:/bin",
        "PYTHONHOME": "/contaminated/pythonhome",
        "PYTHONPATH": "/contaminated/site",
        "VIRTUAL_ENV": "/some/other/venv",
        "CONDA_PREFIX": "/opt/conda",
        "PYTHONUSERBASE": "/contaminated/userbase",
        "HOME": "/home/researcher",
    }
    venv_root = tmp_path / "envs" / "science"
    data_dir = tmp_path / "app_data" / "xas-plotter"

    env_posix = build_isolated_env(
        venv_root,
        base_env=polluted_host,
        app_id="xas-plotter",
        env_id="science",
        app_root=tmp_path / "app",
        app_data_dir=data_dir,
        extension_paths=[tmp_path / "ext1", tmp_path / "ext2"],
        is_windows=False,
    )

    assert "PYTHONHOME" not in env_posix
    assert "PYTHONPATH" not in env_posix
    assert "CONDA_PREFIX" not in env_posix
    assert "PYTHONUSERBASE" not in env_posix
    assert env_posix["VIRTUAL_ENV"] == str(venv_root)
    assert env_posix["PATH"].startswith(f"{venv_root / 'bin'}:")
    assert env_posix["PYTHONNOUSERSITE"] == "1"
    assert env_posix["PYTHONUTF8"] == "1"
    assert env_posix["LABENV_MANAGED"] == "1"
    assert env_posix["LABENV_APP_ID"] == "xas-plotter"
    assert env_posix["LABENV_APP_DATA_DIR"] == str(data_dir)
    assert env_posix["LABENV_EXTENSION_PATHS"] == f"{tmp_path / 'ext1'}:{tmp_path / 'ext2'}"

    # Windows mixed-case key scrubbing & ';' PATH prepending.
    polluted_win = {
        "Path": r"C:\Windows\System32",
        "PythonHome": r"C:\BadPython",
        "PythonPath": r"C:\BadSite",
        "SYSTEMROOT": r"C:\Windows",
    }
    env_win = build_isolated_env(
        Path(r"C:\LabEnv\envs\science"),
        base_env=polluted_win,
        is_windows=True,
    )
    assert all(k.upper() != "PYTHONHOME" for k in env_win)
    assert all(k.upper() != "PYTHONPATH" for k in env_win)
    assert env_win["Path"].startswith(r"C:\LabEnv\envs\science\Scripts;C:\LabEnv\envs\science;")
    assert env_win["SYSTEMROOT"] == r"C:\Windows"

    # Host os.environ must remain untouched.
    assert os.environ.get("LABENV_MANAGED") != "1"


def test_streaming_output_and_process_tree_cancellation(tmp_path: Path) -> None:
    streamed_out: list[str] = []
    streamed_err: list[str] = []

    res = run_streaming_process(
        [
            sys.executable,
            "-c",
            "import sys; print('line-1', flush=True); print('err-1', file=sys.stderr, flush=True)",
        ],
        cwd=tmp_path,
        env=dict(os.environ),
        on_stdout=streamed_out.append,
        on_stderr=streamed_err.append,
    )
    assert res.returncode == 0
    assert res.cancelled is False
    assert any("line-1" in line for line in streamed_out)
    assert any("err-1" in line for line in streamed_err)

    # Spawn a parent process that spawns a long-sleeping grandchild, then cancel.
    pid_file = tmp_path / "grandchild.pid"
    script = (
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w', encoding='utf-8').write(str(p.pid))\n"
        "print('READY', flush=True)\n"
        "time.sleep(60)\n"
    )
    token = CancellationToken()

    def _cancel_once_ready(line: str) -> None:
        if "READY" in line:
            threading.Timer(0.05, token.cancel).start()

    cancel_res = run_streaming_process(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=dict(os.environ),
        on_stdout=_cancel_once_ready,
        cancel_token=token,
        timeout=10.0,
    )
    assert cancel_res.cancelled is True
    assert cancel_res.duration_seconds < 5.0

    # Verify the grandchild process was also terminated (zero orphan leak).
    if pid_file.is_file():
        grandchild_pid = int(pid_file.read_text(encoding="utf-8").strip())
        time.sleep(0.1)
        if sys.platform != "win32":
            try:
                os.kill(grandchild_pid, 0)
            except ProcessLookupError:
                pass
            else:
                # Reap/fail if still alive
                assert False, f"Grandchild PID {grandchild_pid} leaked after cancellation!"

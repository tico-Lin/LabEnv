"""Isolated subprocess execution with env scrubbing, Windows Job Object, streaming, and cancellation."""

from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Mapping, Sequence

from labenv import __version__
from labenv.core.errors import ProcessCancelledError
from labenv.core.models import RunResult
from labenv.core.paths import is_windows_platform, to_os_long_path, venv_bin_dir

# Host variables that can leak or break PEP 405 virtual environment isolation.
SCRUB_ENV_KEYS: frozenset[str] = frozenset(
    {
        "PYTHONHOME",
        "PYTHONPATH",
        "VIRTUAL_ENV",
        "VIRTUAL_ENV_PROMPT",
        "CONDA_PREFIX",
        "CONDA_DEFAULT_ENV",
        "CONDA_SHLVL",
        "CONDA_PYTHON_EXE",
        "PYTHONUSERBASE",
        "PYTHONSTARTUP",
        "PIP_REQUIRE_VIRTUALENV",
        "__PYVENV_LAUNCHER__",
    }
)

OutputCallback = Callable[[str], None]


class CancellationToken:
    """Thread-safe cooperative and preemptive cancellation token for long-running tasks."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._callbacks: list[Callable[[], None]] = []

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        callbacks: list[Callable[[], None]]
        with self._lock:
            if self._event.is_set():
                return
            self._event.set()
            callbacks = list(self._callbacks)
        for cb in callbacks:
            try:
                cb()
            except Exception:
                pass

    def register(self, callback: Callable[[], None]) -> None:
        already = False
        with self._lock:
            if self._event.is_set():
                already = True
            else:
                self._callbacks.append(callback)
        if already:
            try:
                callback()
            except Exception:
                pass


def build_isolated_env(
    venv_root: Path,
    *,
    base_env: Mapping[str, str] | None = None,
    app_id: str | None = None,
    env_id: str | None = None,
    app_root: Path | None = None,
    app_data_dir: Path | None = None,
    extension_paths: Sequence[Path] = (),
    log_level: str = "INFO",
    extra_env: Mapping[str, str] | None = None,
    is_windows: bool | None = None,
) -> dict[str, str]:
    """Construct a sanitized child process environment without mutating os.environ.

    Guarantees:
    - Scrubs PYTHONHOME, PYTHONPATH, VIRTUAL_ENV, CONDA_*, PYTHONUSERBASE, etc.
    - Prepends the target venv's Scripts/bin directory ONLY inside the child env dict.
    - Injects PYTHONNOUSERSITE=1, PYTHONUTF8=1, and LABENV_* broker contract variables.
    """
    win = is_windows_platform(is_windows)
    source = os.environ if base_env is None else base_env
    env: dict[str, str] = {}

    path_key = "Path" if win else "PATH"
    existing_path = ""

    for key, value in source.items():
        upper = key.upper()
        if upper in SCRUB_ENV_KEYS:
            continue
        if upper == "PATH":
            path_key = key
            existing_path = value
            continue
        env[key] = value

    bin_dir = venv_bin_dir(venv_root, is_windows=win)
    sep = ";" if win else ":"
    bin_str = str(bin_dir).replace("/", "\\") if win else str(bin_dir)
    root_str = str(venv_root).replace("/", "\\") if win else str(venv_root)
    prepend_entries = [bin_str]
    if win:
        prepend_entries.append(root_str)

    if existing_path:
        env[path_key] = sep.join([*prepend_entries, existing_path])
    else:
        env[path_key] = sep.join(prepend_entries)

    env["VIRTUAL_ENV"] = str(venv_root)
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    env["LABENV_MANAGED"] = "1"
    env["LABENV_BROKER_VERSION"] = __version__
    env["LABENV_LOG_LEVEL"] = log_level
    if app_id is not None:
        env["LABENV_APP_ID"] = app_id
    if env_id is not None:
        env["LABENV_ENV_ID"] = env_id
    if app_root is not None:
        env["LABENV_APP_ROOT"] = str(app_root)
    if app_data_dir is not None:
        env["LABENV_APP_DATA_DIR"] = str(app_data_dir)
    if extension_paths:
        env["LABENV_EXTENSION_PATHS"] = sep.join(str(p) for p in extension_paths)

    if extra_env:
        for k, v in extra_env.items():
            if k.upper() == "PYTHONHOME":
                continue
            env[k] = v

    return env


def build_uv_env(*, base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Construct a clean environment for invoking `uv` without host venv contamination."""
    source = os.environ if base_env is None else base_env
    env: dict[str, str] = {}
    uv_scrub = SCRUB_ENV_KEYS | {"UV_PROJECT_ENVIRONMENT", "UV_PYTHON"}
    for key, value in source.items():
        if key.upper() in uv_scrub:
            continue
        env[key] = value
    env["PYTHONUTF8"] = "1"
    return env


# ----------------------------------------------------------------------
# Windows Job Object (Pure ctypes, Zero External Dependencies)
# ----------------------------------------------------------------------

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFO_CLASS = 9


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class WindowsJobObject:
    """Manages a Windows Job Object with KILL_ON_JOB_CLOSE for leak-free tree cleanup.

    On non-Windows platforms, acts as a safe no-op context manager while preserving full
    struct-layout inspectability for cross-platform unit tests.
    """

    def __init__(self) -> None:
        self._handle: int | None = None
        self._kernel32 = ctypes.windll.kernel32 if sys.platform == "win32" else None
        if self._kernel32 is not None:
            self._configure_prototypes()
            self._create()

    def _configure_prototypes(self) -> None:
        k32 = self._kernel32
        assert k32 is not None
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        k32.CreateJobObjectW.restype = ctypes.c_void_p
        k32.SetInformationJobObject.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        k32.SetInformationJobObject.restype = ctypes.c_int
        k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        k32.AssignProcessToJobObject.restype = ctypes.c_int
        k32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.TerminateJobObject.restype = ctypes.c_int
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_int

    def _create(self) -> None:
        k32 = self._kernel32
        assert k32 is not None
        handle = k32.CreateJobObjectW(None, None)
        if not handle:
            return
        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = k32.SetInformationJobObject(
            handle,
            JOB_OBJECT_EXTENDED_LIMIT_INFO_CLASS,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            k32.CloseHandle(handle)
            return
        self._handle = int(handle)

    @property
    def is_active(self) -> bool:
        return self._handle is not None

    def assign_process(self, proc: subprocess.Popen[str]) -> bool:
        if self._handle is None or self._kernel32 is None:
            return False
        proc_handle = getattr(proc, "_handle", None)
        if not proc_handle:
            return False
        return bool(self._kernel32.AssignProcessToJobObject(self._handle, int(proc_handle)))

    def terminate(self, exit_code: int = 1) -> bool:
        if self._handle is None or self._kernel32 is None:
            return False
        return bool(self._kernel32.TerminateJobObject(self._handle, exit_code))

    def close(self) -> None:
        if self._handle is not None and self._kernel32 is not None:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None

    def __enter__(self) -> WindowsJobObject:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def _terminate_process_tree(
    proc: subprocess.Popen[str],
    job: WindowsJobObject | None,
    *,
    grace_seconds: float = 2.0,
) -> None:
    """Forcefully and cleanly terminate a subprocess and all of its descendants."""
    if proc.poll() is not None:
        return

    if sys.platform == "win32":
        if job is not None and job.is_active:
            if job.terminate(1):
                try:
                    proc.wait(timeout=grace_seconds)
                except subprocess.TimeoutExpired:
                    pass
                return
        # Fallback if Job Object assignment was disallowed on a nested Windows job.
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5,
            )
        except Exception:
            proc.kill()
        return

    # POSIX: signal the entire process group created by start_new_session=True.
    try:
        pgid = os.getpgid(proc.pid)
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except PermissionError:
        proc.terminate()

    try:
        proc.wait(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            proc.kill()


def run_streaming_process(
    command: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    app_id: str = "",
    env_id: str = "",
    on_stdout: OutputCallback | None = None,
    on_stderr: OutputCallback | None = None,
    cancel_token: CancellationToken | None = None,
    timeout: float | None = None,
    raise_on_cancel: bool = False,
) -> RunResult:
    """Execute a subprocess with live output streaming, tree cancellation, and zero shell=True."""
    if cancel_token is not None and cancel_token.is_cancelled:
        if raise_on_cancel:
            raise ProcessCancelledError("Process execution was cancelled before launch.")
        return RunResult(
            app_id=app_id,
            env_id=env_id,
            command=tuple(command),
            cwd=cwd,
            returncode=-1,
            cancelled=True,
            duration_seconds=0.0,
        )

    popen_kwargs: dict[str, object] = {
        "cwd": to_os_long_path(cwd),
        "env": dict(env),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
        "shell": False,
    }
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        # Prevent console window flicker when launched from PySide6 GUI on Windows.
        creationflags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        popen_kwargs["creationflags"] = creationflags
    else:
        popen_kwargs["start_new_session"] = True

    started = time.monotonic()
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    cancelled_flag = threading.Event()

    with WindowsJobObject() as job:
        proc = subprocess.Popen(list(command), **popen_kwargs)  # type: ignore[arg-type]
        if sys.platform == "win32":
            job.assign_process(proc)

        def _drain(stream, bucket: list[str], callback: OutputCallback | None) -> None:
            try:
                for line in iter(stream.readline, ""):
                    bucket.append(line)
                    if callback is not None:
                        callback(line)
            finally:
                stream.close()

        t_out = threading.Thread(
            target=_drain, args=(proc.stdout, stdout_chunks, on_stdout), daemon=True
        )
        t_err = threading.Thread(
            target=_drain, args=(proc.stderr, stderr_chunks, on_stderr), daemon=True
        )
        t_out.start()
        t_err.start()

        def _on_cancel() -> None:
            cancelled_flag.set()
            _terminate_process_tree(proc, job)

        if cancel_token is not None:
            cancel_token.register(_on_cancel)

        deadline = (started + timeout) if timeout is not None else None
        while proc.poll() is None:
            if cancelled_flag.is_set():
                _terminate_process_tree(proc, job)
                break
            if deadline is not None and time.monotonic() >= deadline:
                cancelled_flag.set()
                _terminate_process_tree(proc, job)
                break
            time.sleep(0.02)

        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            _terminate_process_tree(proc, job, grace_seconds=0.5)
            proc.wait()

        t_out.join(timeout=3.0)
        t_err.join(timeout=3.0)

    duration = time.monotonic() - started
    was_cancelled = cancelled_flag.is_set()
    stdout_text = "".join(stdout_chunks)
    stderr_text = "".join(stderr_chunks)

    if was_cancelled and raise_on_cancel:
        raise ProcessCancelledError(f"Subprocess cancelled after {duration:.2f}s.")

    return RunResult(
        app_id=app_id,
        env_id=env_id,
        command=tuple(command),
        cwd=cwd,
        returncode=int(proc.returncode if proc.returncode is not None else -1),
        cancelled=was_cancelled,
        duration_seconds=duration,
        stdout=stdout_text,
        stderr=stderr_text,
    )

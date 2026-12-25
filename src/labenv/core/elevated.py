"""One-shot privilege elevation for single system Python package operations.

Security & architectural invariants:
- LabEnv itself ALWAYS runs as a normal unprivileged user.
- Elevation spawns a single, short-lived child process (`runas` on Windows via
  ctypes ShellExecuteExW, `pkexec` on Linux, `osascript` on macOS) executing ONE
  validated `uv pip install/uninstall` command, captures output/exit code into a
  temporary directory, and exits immediately — privileges are never retained.
- Operating on LabEnv's own runtime environment is strictly blocked.
- Linux PEP 668 `EXTERNALLY-MANAGED` environments are detected and blocked unless
  the caller explicitly passes `allow_break_system_packages=True` after user warning.
"""

from __future__ import annotations

import ctypes
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal, Sequence

from labenv.core.errors import ValidationError
from labenv.core.paths import assert_isolated_from_self_runtime, canonicalize_path, is_windows_platform
from labenv.core.updater import redact_secrets
from labenv.core.validators import parse_requirement_spec

ElevatedAction = Literal["install", "upgrade", "uninstall"]
_VALID_ACTIONS: frozenset[str] = frozenset({"install", "upgrade", "uninstall"})
_SHELL_META_RE = re.compile(r"[;&|`$\r\n\x00]")
_ERROR_CANCELLED_WIN = 1223
_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_SW_HIDE = 0
_INFINITE = 0xFFFFFFFF


@dataclass(frozen=True)
class ElevatedResult:
    succeeded: bool
    cancelled: bool
    returncode: int
    stdout: str
    stderr: str
    command: tuple[str, ...]
    message: str


def detect_externally_managed(
    python_path: Path | str,
    site_packages: Sequence[Path | str] = (),
) -> Path | None:
    """Detect a PEP 668 EXTERNALLY-MANAGED marker file for a system Python interpreter."""
    candidates: list[Path] = []
    py = canonicalize_path(python_path)
    prefixes = [py.parent.parent if py.parent.name in {"bin", "Scripts"} else py.parent, py.parent]

    for sp in site_packages:
        sp_path = Path(sp)
        candidates.append(sp_path / "EXTERNALLY-MANAGED")
        if sp_path.parent != sp_path:
            candidates.append(sp_path.parent / "EXTERNALLY-MANAGED")

    for pref in prefixes:
        candidates.append(pref / "EXTERNALLY-MANAGED")
        candidates.append(pref / "Lib" / "EXTERNALLY-MANAGED")
        for lib_name in ("lib", "lib64"):
            lib_dir = pref / lib_name
            if not lib_dir.is_dir():
                continue
            try:
                for sub in sorted(lib_dir.iterdir()):
                    if sub.is_dir() and sub.name.lower().startswith("python"):
                        candidates.append(sub / "EXTERNALLY-MANAGED")
                        candidates.append(sub / "site-packages" / "EXTERNALLY-MANAGED")
                        candidates.append(sub / "dist-packages" / "EXTERNALLY-MANAGED")
            except OSError:
                continue

    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _validate_package_spec(raw: str) -> str:
    if not isinstance(raw, str):
        raise ValidationError("Package specification must be a string.")
    cleaned = raw.strip()
    if not cleaned:
        raise ValidationError("Package specification must not be empty.")
    if cleaned.startswith("-"):
        raise ValidationError(f"Options/flags are not allowed in package list: '{cleaned}'.")
    if _SHELL_META_RE.search(cleaned):
        raise ValidationError(f"Disallowed shell metacharacter in package spec: '{cleaned}'.")
    _, normalized = parse_requirement_spec(cleaned)
    return normalized


def build_uv_package_command(
    uv_binary: Path | str,
    python_path: Path | str,
    action: ElevatedAction,
    packages: Sequence[str],
    *,
    allow_break_system_packages: bool = False,
    offline: bool = False,
) -> list[str]:
    """Validate and construct a single `uv pip` command for one-shot elevated execution."""
    if action not in _VALID_ACTIONS:
        raise ValidationError(f"Unsupported elevated action: '{action}'.")
    if not packages:
        raise ValidationError("At least one package must be specified.")

    py = canonicalize_path(python_path)
    # Never allow elevated mutation targeting LabEnv's own runtime or base prefix.
    target_root = py.parent.parent if py.parent.name in {"bin", "Scripts"} else py.parent
    assert_isolated_from_self_runtime(target_root)

    validated_pkgs = [_validate_package_spec(p) for p in packages]
    uv_str = str(canonicalize_path(uv_binary))
    cmd: list[str] = [uv_str]
    if offline:
        cmd.append("--offline")
    if action == "uninstall":
        cmd.extend(["pip", "uninstall", "--python", str(py)])
        if allow_break_system_packages:
            cmd.append("--break-system-packages")
        cmd.extend(validated_pkgs)
        return cmd

    cmd.extend(["pip", "install", "--python", str(py)])
    if action == "upgrade":
        cmd.append("--upgrade")
    if allow_break_system_packages:
        cmd.append("--break-system-packages")
    cmd.extend(validated_pkgs)
    return cmd


def _write_windows_script(script_path: Path, cmd: Sequence[str], out_log: Path, code_file: Path) -> None:
    def _q(val: str) -> str:
        # Escape percent signs for cmd.exe batch interpretation.
        return '"' + val.replace('"', '""').replace("%", "%%") + '"'

    quoted_cmd = " ".join(_q(part) for part in cmd)
    lines = [
        "@echo off",
        "chcp 65001 >nul",
        f'{quoted_cmd} > {_q(str(out_log))} 2>&1',
        f'echo %ERRORLEVEL% > {_q(str(code_file))}',
        "exit /b %ERRORLEVEL%",
    ]
    script_path.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))


def _write_posix_script(script_path: Path, cmd: Sequence[str], out_log: Path, code_file: Path) -> None:
    quoted_cmd = " ".join(shlex.quote(part) for part in cmd)
    lines = [
        "#!/bin/sh",
        f"{quoted_cmd} > {shlex.quote(str(out_log))} 2>&1",
        "RC=$?",
        f"printf '%s\\n' \"$RC\" > {shlex.quote(str(code_file))}",
        "exit \"$RC\"",
    ]
    script_path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    try:
        os.chmod(script_path, 0o700)
    except OSError:
        pass


def _run_elevated_windows(script_path: Path) -> tuple[bool, int, str]:
    """Trigger UAC via ctypes ShellExecuteExW(lpVerb='runas') for a single cmd script."""
    from ctypes import wintypes

    class _SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", wintypes.ULONG),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    sei = _SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(_SHELLEXECUTEINFOW)
    sei.fMask = _SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = "cmd.exe"
    sei.lpParameters = f'/c "{script_path}"'
    sei.nShow = _SW_HIDE

    shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.GetLastError.argtypes = []
    kernel32.GetLastError.restype = wintypes.DWORD
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    ok = shell32.ShellExecuteExW(ctypes.byref(sei))
    if not ok:
        err = kernel32.GetLastError()
        if err == _ERROR_CANCELLED_WIN:
            return True, 1223, "Elevation cancelled by user."
        return False, int(err or 1), f"ShellExecuteExW failed with error {err}."

    if sei.hProcess:
        try:
            kernel32.WaitForSingleObject(sei.hProcess, _INFINITE)
            exit_code = wintypes.DWORD(0)
            kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(exit_code))
            return False, int(exit_code.value), ""
        finally:
            kernel32.CloseHandle(sei.hProcess)
    return False, 0, ""


def _run_elevated_linux(script_path: Path) -> tuple[bool, int, str]:
    try:
        proc = subprocess.run(
            ["pkexec", "/bin/sh", str(script_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        return False, 127, "pkexec is not available on this system."
    if proc.returncode in (126, 127):
        return True, proc.returncode, "Elevation cancelled or pkexec unavailable."
    return False, proc.returncode, proc.stderr or ""


def _run_elevated_macos(script_path: Path) -> tuple[bool, int, str]:
    shell_cmd = f"/bin/sh {shlex.quote(str(script_path))}"
    escaped = shell_cmd.replace("\\", "\\\\").replace('"', '\\"')
    apple = f'do shell script "{escaped}" with administrator privileges'
    try:
        proc = subprocess.run(
            ["osascript", "-e", apple],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        return False, 127, "osascript is not available on this system."
    stderr_low = (proc.stderr or "").lower()
    if proc.returncode != 0 and ("-128" in stderr_low or "user canceled" in stderr_low):
        return True, proc.returncode, "Elevation cancelled by user."
    return False, proc.returncode, proc.stderr or ""


def run_elevated_package_action(
    uv_binary: Path | str,
    python_path: Path | str,
    action: ElevatedAction,
    packages: Sequence[str],
    *,
    site_packages: Sequence[Path | str] = (),
    allow_break_system_packages: bool = False,
    offline: bool = False,
    platform_name: str | None = None,
    runner_fn: Callable[[Path, str], tuple[bool, int, str]] | None = None,
) -> ElevatedResult:
    """Execute a single validated uv package command in a short-lived elevated child process."""
    plat = platform_name or sys.platform
    win = is_windows_platform(plat == "win32")
    cmd = build_uv_package_command(
        uv_binary,
        python_path,
        action,
        packages,
        allow_break_system_packages=allow_break_system_packages,
        offline=offline,
    )

    marker = detect_externally_managed(python_path, site_packages)
    if marker is not None and not allow_break_system_packages:
        raise ValidationError(
            f"PEP 668 EXTERNALLY-MANAGED marker detected at '{marker}'. "
            "Explicit acknowledgment is required before modifying this system Python."
        )

    tmp_dir = Path(tempfile.mkdtemp(prefix="labenv-elev-"))
    out_log = tmp_dir / "output.log"
    code_file = tmp_dir / "exitcode.txt"
    script_path = tmp_dir / ("elevated_task.cmd" if win else "elevated_task.sh")
    try:
        if win:
            _write_windows_script(script_path, cmd, out_log, code_file)
        else:
            _write_posix_script(script_path, cmd, out_log, code_file)

        if runner_fn is not None:
            cancelled, runner_rc, runner_err = runner_fn(script_path, plat)
        elif win:
            cancelled, runner_rc, runner_err = _run_elevated_windows(script_path)
        elif plat == "darwin":
            cancelled, runner_rc, runner_err = _run_elevated_macos(script_path)
        else:
            cancelled, runner_rc, runner_err = _run_elevated_linux(script_path)

        stdout = out_log.read_text(encoding="utf-8", errors="replace") if out_log.is_file() else ""
        rc = runner_rc
        if code_file.is_file():
            raw_rc = code_file.read_text(encoding="utf-8", errors="replace").strip()
            try:
                rc = int(raw_rc)
            except ValueError:
                pass

        safe_out = redact_secrets(stdout)
        safe_err = redact_secrets(runner_err)
        if cancelled:
            return ElevatedResult(
                succeeded=False,
                cancelled=True,
                returncode=rc,
                stdout=safe_out,
                stderr=safe_err,
                command=tuple(cmd),
                message="Elevation cancelled.",
            )
        if rc == 0:
            return ElevatedResult(
                succeeded=True,
                cancelled=False,
                returncode=0,
                stdout=safe_out,
                stderr=safe_err,
                command=tuple(cmd),
                message="Elevated package action completed.",
            )
        return ElevatedResult(
            succeeded=False,
            cancelled=False,
            returncode=rc,
            stdout=safe_out,
            stderr=safe_err,
            command=tuple(cmd),
            message=safe_err.strip() or safe_out.strip() or f"Command exited with code {rc}.",
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

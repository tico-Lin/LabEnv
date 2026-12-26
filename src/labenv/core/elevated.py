"""One-shot privilege elevation and user-site routing for system Python package operations.

Security & architectural invariants:
- LabEnv itself ALWAYS runs as a normal unprivileged user.
- Elevation spawns a single, short-lived child process (`runas` on Windows via
  ctypes ShellExecuteExW, `pkexec` on Linux, `osascript` on macOS) executing ONE
  validated `uv pip ... --system` command, captures output/exit code into a
  temporary directory, and exits immediately — privileges are never retained.
- Operating on LabEnv's own runtime venv (`sys.prefix` / `sys.exec_prefix` or any
  overlapping active `site-packages`) is strictly blocked, while separate system
  Pythons (including `sys.base_prefix` when LabEnv runs in an isolated venv with
  `include-system-site-packages = false`) remain manageable.
- User-site packages (`%APPDATA%\\Python\\...` / `~/.local/lib/...`) are removed
  unprivileged via `<sys_python> -m pip uninstall -y` (no UAC needed, and
  `uv pip uninstall --system` does not remove user-site packages).
- Core packaging tools (`pip`, `setuptools`, `wheel`) are protected against
  accidental uninstall unless the caller passes `allow_protected_packages=True`.
- Linux PEP 668 `EXTERNALLY-MANAGED` environments are detected and blocked unless
  the caller explicitly passes `allow_break_system_packages=True` after user warning.
"""

from __future__ import annotations

import ctypes
import os
import re
import shlex
import shutil
import site
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal, Mapping, Sequence

from labenv.core.errors import SelfIsolationError, ValidationError
from labenv.core.paths import _paths_overlap, canonicalize_path, is_windows_platform
from labenv.core.updater import redact_secrets
from labenv.core.validators import parse_requirement_spec

ElevatedAction = Literal["install", "upgrade", "uninstall"]
PackageScope = Literal["global", "user_site"]
_VALID_ACTIONS: frozenset[str] = frozenset({"install", "upgrade", "uninstall"})
_SHELL_META_RE = re.compile(r"[;&|`$\r\n\x00]")
_ERROR_CANCELLED_WIN = 1223
_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_SW_HIDE = 0
_INFINITE = 0xFFFFFFFF

PROTECTED_CORE_PACKAGES: frozenset[str] = frozenset({"pip", "setuptools", "wheel"})
MAX_PACKAGES_PER_COMMAND = 40


@dataclass(frozen=True)
class ElevatedResult:
    succeeded: bool
    cancelled: bool
    returncode: int
    stdout: str
    stderr: str
    command: tuple[str, ...]
    message: str


def is_protected_core_package(spec: str) -> bool:
    """Return True if *spec* names a protected core packaging tool (pip/setuptools/wheel)."""
    try:
        norm, _ = parse_requirement_spec(spec)
    except Exception:
        return spec.strip().lower().replace("_", "-") in PROTECTED_CORE_PACKAGES
    return norm in PROTECTED_CORE_PACKAGES


def _self_venv_boundaries() -> tuple[list[Path], list[Path]]:
    """Return LabEnv's own runtime venv prefixes and active site-packages (excludes base_prefix)."""
    prefixes: list[Path] = []
    for raw in (sys.prefix, sys.exec_prefix):
        if raw:
            p = canonicalize_path(raw)
            if p not in prefixes:
                prefixes.append(p)
    sp_dirs: list[Path] = []
    try:
        for raw_sp in site.getsitepackages():
            p = canonicalize_path(raw_sp)
            if p not in sp_dirs:
                sp_dirs.append(p)
    except Exception:
        pass
    # Only treat user-site as self-owned if LabEnv is not running in an isolated venv.
    in_venv = canonicalize_path(sys.prefix) != canonicalize_path(sys.base_prefix)
    if not in_venv:
        try:
            user_sp = site.getusersitepackages()
            if user_sp:
                p = canonicalize_path(user_sp)
                if p not in sp_dirs:
                    sp_dirs.append(p)
        except Exception:
            pass
    return prefixes, sp_dirs


def assert_safe_system_python_target(python_path: Path | str) -> Path:
    """Ensure *python_path* is NOT LabEnv's own runtime venv or sharing its site-packages.

    Unlike `assert_isolated_from_self_runtime` (for managed venvs), this intentionally
    allows managing a separate system Python at `sys.base_prefix` when LabEnv runs
    inside an isolated venv (`include-system-site-packages = false`).
    """
    raw_py = Path(python_path).expanduser()
    py = canonicalize_path(raw_py.parent) / raw_py.name
    target_root = canonicalize_path(py.parent.parent if py.parent.name in {"bin", "Scripts"} else py.parent)
    prefixes, self_sp = _self_venv_boundaries()

    in_venv = canonicalize_path(sys.prefix) != canonicalize_path(sys.base_prefix)
    for forbidden in prefixes:
        # When LabEnv runs inside a venv located inside a prefix, block exact/child overlap with sys.prefix.
        if _paths_overlap(target_root, forbidden):
            # If LabEnv's venv sits nested *inside* a larger base install (unlikely), allow base only
            # when target_root is strictly a parent of sys.prefix and has no pyvenv.cfg.
            if (
                in_venv
                and target_root != forbidden
                and target_root in forbidden.parents
                and not (target_root / "pyvenv.cfg").is_file()
            ):
                continue
            raise SelfIsolationError(
                f"Cannot modify LabEnv's own runtime environment '{forbidden}' (target: '{target_root}')."
            )

    # Check if the candidate shares any active site-packages with LabEnv.
    cand_sps: list[Path] = [target_root / "Lib" / "site-packages"]
    for lib_name in ("lib", "lib64"):
        lib_dir = target_root / lib_name
        if lib_dir.is_dir():
            try:
                for sub in lib_dir.iterdir():
                    if sub.is_dir() and sub.name.lower().startswith("python"):
                        cand_sps.append(sub / "site-packages")
                        cand_sps.append(sub / "dist-packages")
            except OSError:
                continue
    for cand_sp in cand_sps:
        if not cand_sp.exists():
            continue
        for own_sp in self_sp:
            if _paths_overlap(cand_sp, own_sp):
                raise SelfIsolationError(
                    f"Target Python '{target_root}' shares site-packages '{cand_sp}' "
                    f"with LabEnv's runtime '{own_sp}'."
                )
    return py


def is_safe_system_python_target(python_path: Path | str) -> bool:
    """Boolean wrapper around `assert_safe_system_python_target`."""
    try:
        assert_safe_system_python_target(python_path)
        return True
    except SelfIsolationError:
        return False


def classify_site_packages_scope(
    sp_path: Path | str,
    *,
    is_windows: bool | None = None,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> PackageScope:
    """Classify a site-packages path as either `'user_site'` or `'global'`."""
    win = is_windows_platform(is_windows)
    env_map = env if env is not None else os.environ
    home_dir = home if home is not None else Path.home()
    norm_str = str(sp_path).replace("/", "\\").lower() if win else str(canonicalize_path(sp_path))

    if win:
        roaming = env_map.get("APPDATA")
        if roaming:
            user_root = (roaming.rstrip("\\/") + "\\python").lower()
            if norm_str == user_root or norm_str.startswith(user_root + "\\"):
                return "user_site"
        if "\\appdata\\roaming\\python\\" in norm_str or norm_str.endswith("\\appdata\\roaming\\python"):
            return "user_site"
        return "global"

    local_lib = str(canonicalize_path(home_dir / ".local" / "lib"))
    if norm_str == local_lib or norm_str.startswith(local_lib + os.sep):
        return "user_site"
    try:
        user_sp = site.getusersitepackages()
        if user_sp:
            user_sp_str = str(canonicalize_path(user_sp))
            if norm_str == user_sp_str or norm_str.startswith(user_sp_str + os.sep):
                return "user_site"
    except Exception:
        pass
    return "global"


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


def _validate_package_spec(raw: str) -> tuple[str, str]:
    """Validate a single package spec and return `(canonical_name, normalized_spec)`."""
    if not isinstance(raw, str):
        raise ValidationError("Package specification must be a string.")
    cleaned = raw.strip()
    if not cleaned:
        raise ValidationError("Package specification must not be empty.")
    if cleaned.startswith("-"):
        raise ValidationError(f"Options/flags are not allowed in package list: '{cleaned}'.")
    if _SHELL_META_RE.search(cleaned):
        raise ValidationError(f"Disallowed shell metacharacter in package spec: '{cleaned}'.")
    return parse_requirement_spec(cleaned)


def _prepare_uninstall_names(
    packages: Sequence[str],
    *,
    allow_protected_packages: bool,
) -> list[str]:
    if not packages:
        raise ValidationError("At least one package must be specified.")
    names: list[str] = []
    seen: set[str] = set()
    blocked: list[str] = []
    for raw in packages:
        norm, _ = _validate_package_spec(raw)
        if norm in PROTECTED_CORE_PACKAGES and not allow_protected_packages:
            blocked.append(norm)
        if norm not in seen:
            seen.add(norm)
            names.append(norm)
    if blocked:
        raise ValidationError(
            "Protected core package(s) cannot be uninstalled without explicit override: "
            + ", ".join(sorted(set(blocked)))
        )
    return names


def build_uv_package_command(
    uv_binary: Path | str,
    python_path: Path | str,
    action: ElevatedAction,
    packages: Sequence[str],
    *,
    allow_break_system_packages: bool = False,
    allow_protected_packages: bool = False,
    offline: bool = False,
) -> list[str]:
    """Validate and construct a single `uv pip` command for one-shot elevated execution.

    For non-venv system Pythons (no `pyvenv.cfg`), always passes `--system`.
    For `uninstall`, strips PEP 508 version operators down to canonical package names
    and blocks protected core packages unless `allow_protected_packages=True`.
    """
    if action not in _VALID_ACTIONS:
        raise ValidationError(f"Unsupported elevated action: '{action}'.")
    if not packages:
        raise ValidationError("At least one package must be specified.")

    py = assert_safe_system_python_target(python_path)
    target_root = py.parent.parent if py.parent.name in {"bin", "Scripts"} else py.parent
    is_system_target = not (target_root / "pyvenv.cfg").is_file()

    uv_str = str(canonicalize_path(uv_binary))
    cmd: list[str] = [uv_str]
    if offline:
        cmd.append("--offline")

    if action == "uninstall":
        names = _prepare_uninstall_names(packages, allow_protected_packages=allow_protected_packages)
        cmd.extend(["pip", "uninstall"])
        if is_system_target:
            cmd.append("--system")
        cmd.extend(["--python", str(py)])
        if allow_break_system_packages:
            cmd.append("--break-system-packages")
        cmd.extend(names)
        return cmd

    validated_specs = [_validate_package_spec(p)[1] for p in packages]
    cmd.extend(["pip", "install"])
    if is_system_target:
        cmd.append("--system")
    cmd.extend(["--python", str(py)])
    if action == "upgrade":
        cmd.append("--upgrade")
    if allow_break_system_packages:
        cmd.append("--break-system-packages")
    cmd.extend(validated_specs)
    return cmd


def build_uv_package_commands(
    uv_binary: Path | str,
    python_path: Path | str,
    action: ElevatedAction,
    packages: Sequence[str],
    *,
    allow_break_system_packages: bool = False,
    allow_protected_packages: bool = False,
    offline: bool = False,
    chunk_size: int = MAX_PACKAGES_PER_COMMAND,
) -> list[list[str]]:
    """Build one or more validated `uv pip` commands chunked to avoid cmd.exe length limits."""
    if action not in _VALID_ACTIONS:
        raise ValidationError(f"Unsupported elevated action: '{action}'.")
    if not packages:
        raise ValidationError("At least one package must be specified.")

    py = assert_safe_system_python_target(python_path)
    target_root = py.parent.parent if py.parent.name in {"bin", "Scripts"} else py.parent
    is_system_target = not (target_root / "pyvenv.cfg").is_file()

    uv_str = str(canonicalize_path(uv_binary))
    prefix: list[str] = [uv_str]
    if offline:
        prefix.append("--offline")

    if action == "uninstall":
        items = _prepare_uninstall_names(packages, allow_protected_packages=allow_protected_packages)
        prefix.extend(["pip", "uninstall"])
        if is_system_target:
            prefix.append("--system")
        prefix.extend(["--python", str(py)])
        if allow_break_system_packages:
            prefix.append("--break-system-packages")
    else:
        items = [_validate_package_spec(p)[1] for p in packages]
        prefix.extend(["pip", "install"])
        if is_system_target:
            prefix.append("--system")
        prefix.extend(["--python", str(py)])
        if action == "upgrade":
            prefix.append("--upgrade")
        if allow_break_system_packages:
            prefix.append("--break-system-packages")

    step = max(1, int(chunk_size))
    return [prefix + items[i : i + step] for i in range(0, len(items), step)]


def build_user_site_uninstall_command(
    python_path: Path | str,
    packages: Sequence[str],
    *,
    allow_break_system_packages: bool = False,
    allow_protected_packages: bool = False,
) -> list[str]:
    """Construct an unprivileged `<sys_python> -m pip uninstall -y ...` command for user-site."""
    py = assert_safe_system_python_target(python_path)
    names = _prepare_uninstall_names(packages, allow_protected_packages=allow_protected_packages)
    cmd = [str(py), "-m", "pip", "uninstall", "-y"]
    if allow_break_system_packages:
        cmd.append("--break-system-packages")
    cmd.extend(names)
    return cmd


def format_diagnostic_report(result: ElevatedResult) -> str:
    """Format a redacted, copyable diagnostic report for elevated/user-site failures."""
    cmd_str = " ".join(result.command) if result.command else "(none)"
    lines = [
        f"Command: {redact_secrets(cmd_str)}",
        f"Exit Code: {result.returncode}",
        f"Message: {redact_secrets(result.message)}",
    ]
    if result.stdout.strip():
        lines.extend(["", "--- STDOUT ---", redact_secrets(result.stdout.strip())])
    if result.stderr.strip():
        lines.extend(["", "--- STDERR ---", redact_secrets(result.stderr.strip())])
    return "\n".join(lines)


def _read_text_retry(
    path: Path,
    *,
    retries: int = 10,
    delay: float = 0.1,
) -> tuple[str | None, str | None]:
    """Read a text file with short retry backoff for Windows Defender / handle release delays."""
    attempts = max(1, int(retries))
    last_err: str | None = None
    for attempt in range(attempts):
        try:
            return path.read_text(encoding="utf-8", errors="replace"), None
        except FileNotFoundError as exc:
            return None, str(exc)
        except OSError as exc:
            last_err = str(exc)
            if attempt + 1 < attempts:
                time.sleep(delay)
    return None, last_err


def _write_windows_script(
    script_path: Path,
    commands: Sequence[Sequence[str]],
    out_log: Path,
    code_file: Path,
) -> None:
    def _q(val: str) -> str:
        # Escape percent signs for cmd.exe batch interpretation.
        return '"' + val.replace('"', '""').replace("%", "%%") + '"'

    q_out = _q(str(out_log))
    q_code = _q(str(code_file))
    lines = [
        "@echo off",
        "chcp 65001 >nul",
    ]
    for cmd in commands:
        quoted_cmd = " ".join(_q(part) for part in cmd)
        lines.append(f"{quoted_cmd} >> {q_out} 2>&1")
        lines.append("if %ERRORLEVEL% neq 0 goto :fail")
    lines.extend(
        [
            f"echo 0 > {q_code}",
            "exit /b 0",
            ":fail",
            'set "LE_RC=%ERRORLEVEL%"',
            f"echo %LE_RC% > {q_code}",
            "exit /b %LE_RC%",
        ]
    )
    script_path.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))


def _write_posix_script(
    script_path: Path,
    commands: Sequence[Sequence[str]],
    out_log: Path,
    code_file: Path,
) -> None:
    q_out = shlex.quote(str(out_log))
    q_code = shlex.quote(str(code_file))
    lines = ["#!/bin/sh"]
    for cmd in commands:
        quoted_cmd = " ".join(shlex.quote(part) for part in cmd)
        lines.append(f"{quoted_cmd} >> {q_out} 2>&1")
        lines.append("RC=$?")
        lines.append(
            f'if [ "$RC" -ne 0 ]; then printf \'%s\\n\' "$RC" > {q_code}; exit "$RC"; fi'
        )
    lines.extend(
        [
            f"printf '0\\n' > {q_code}",
            "exit 0",
        ]
    )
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


def run_user_site_uninstall(
    python_path: Path | str,
    packages: Sequence[str],
    *,
    allow_break_system_packages: bool = False,
    allow_protected_packages: bool = False,
    subprocess_fn=subprocess.run,
) -> ElevatedResult:
    """Remove user-site packages without UAC/elevation via `<sys_python> -m pip uninstall -y`."""
    cmd = build_user_site_uninstall_command(
        python_path,
        packages,
        allow_break_system_packages=allow_break_system_packages,
        allow_protected_packages=allow_protected_packages,
    )
    proc = subprocess_fn(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    safe_out = redact_secrets(proc.stdout or "")
    safe_err = redact_secrets(proc.stderr or "")
    if proc.returncode == 0:
        return ElevatedResult(
            succeeded=True,
            cancelled=False,
            returncode=0,
            stdout=safe_out,
            stderr=safe_err,
            command=tuple(cmd),
            message="User-site package uninstall completed.",
        )
    return ElevatedResult(
        succeeded=False,
        cancelled=False,
        returncode=int(proc.returncode),
        stdout=safe_out,
        stderr=safe_err,
        command=tuple(cmd),
        message=safe_err.strip() or safe_out.strip() or f"Command exited with code {proc.returncode}.",
    )


def run_elevated_package_action(
    uv_binary: Path | str,
    python_path: Path | str,
    action: ElevatedAction,
    packages: Sequence[str],
    *,
    site_packages: Sequence[Path | str] = (),
    allow_break_system_packages: bool = False,
    allow_protected_packages: bool = False,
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
        allow_protected_packages=allow_protected_packages,
        offline=offline,
    )
    commands = build_uv_package_commands(
        uv_binary,
        python_path,
        action,
        packages,
        allow_break_system_packages=allow_break_system_packages,
        allow_protected_packages=allow_protected_packages,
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
        # Pre-create output and exitcode files as the current unprivileged user
        # so appending from an elevated child process preserves user read ACLs.
        out_log.write_bytes(b"")
        code_file.write_bytes(b"")

        if win:
            _write_windows_script(script_path, commands, out_log, code_file)
        else:
            _write_posix_script(script_path, commands, out_log, code_file)

        if runner_fn is not None:
            cancelled, runner_rc, runner_err = runner_fn(script_path, plat)
        elif win:
            cancelled, runner_rc, runner_err = _run_elevated_windows(script_path)
        elif plat == "darwin":
            cancelled, runner_rc, runner_err = _run_elevated_macos(script_path)
        else:
            cancelled, runner_rc, runner_err = _run_elevated_linux(script_path)

        stdout_text, out_read_err = _read_text_retry(out_log)
        code_text, code_read_err = _read_text_retry(code_file)

        stdout = stdout_text if stdout_text is not None else ""
        rc = runner_rc
        if code_text is not None and code_text.strip():
            try:
                rc = int(code_text.strip())
            except ValueError:
                pass

        stderr_parts: list[str] = []
        if runner_err:
            stderr_parts.append(runner_err)
        if out_read_err:
            stderr_parts.append(f"Note: could not read elevated output log ({out_read_err}).")
        if code_read_err:
            stderr_parts.append(
                f"Note: could not read elevated exit code file ({code_read_err}); "
                f"using process exit code {runner_rc}."
            )

        safe_out = redact_secrets(stdout)
        safe_err = redact_secrets("\n".join(stderr_parts))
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


def run_system_package_batch_uninstall(
    uv_binary: Path | str,
    python_path: Path | str,
    *,
    global_packages: Sequence[str] = (),
    user_site_packages: Sequence[str] = (),
    site_packages: Sequence[Path | str] = (),
    allow_break_system_packages: bool = False,
    allow_protected_packages: bool = False,
    offline: bool = False,
    platform_name: str | None = None,
    runner_fn: Callable[[Path, str], tuple[bool, int, str]] | None = None,
    subprocess_fn=subprocess.run,
) -> ElevatedResult:
    """Remove user-site packages unprivileged first, then global packages in ONE elevated call."""
    if not global_packages and not user_site_packages:
        raise ValidationError("At least one package must be specified.")

    results: list[ElevatedResult] = []
    if user_site_packages:
        u_res = run_user_site_uninstall(
            python_path,
            user_site_packages,
            allow_break_system_packages=allow_break_system_packages,
            allow_protected_packages=allow_protected_packages,
            subprocess_fn=subprocess_fn,
        )
        results.append(u_res)
        if not u_res.succeeded:
            return u_res

    if global_packages:
        g_res = run_elevated_package_action(
            uv_binary,
            python_path,
            "uninstall",
            global_packages,
            site_packages=site_packages,
            allow_break_system_packages=allow_break_system_packages,
            allow_protected_packages=allow_protected_packages,
            offline=offline,
            platform_name=platform_name,
            runner_fn=runner_fn,
        )
        results.append(g_res)
        if len(results) == 1:
            return g_res
        combined_cmd = (*results[0].command, "&&", *results[1].command)
        combined_out = "\n".join(p for p in (r.stdout.strip() for r in results) if p)
        combined_err = "\n".join(p for p in (r.stderr.strip() for r in results) if p)
        return ElevatedResult(
            succeeded=g_res.succeeded,
            cancelled=g_res.cancelled,
            returncode=g_res.returncode,
            stdout=combined_out,
            stderr=combined_err,
            command=combined_cmd,
            message=g_res.message if not g_res.succeeded else "Batch package uninstall completed.",
        )

    return results[0]

"""Thin, deterministic subprocess wrapper over the pinned `uv` binary."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Sequence

from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from labenv.core.errors import DependencyConflictError, UvEngineError
from labenv.core.models import (
    DependencyPlan,
    HostPythonInfo,
    InstalledPackage,
    PackageChange,
    RequirementClaim,
)
from labenv.core.paths import (
    assert_isolated_from_self_runtime,
    canonicalize_path,
    is_windows_platform,
    venv_python_path,
)
from labenv.core.process_runner import (
    CancellationToken,
    OutputCallback,
    build_uv_env,
    run_streaming_process,
)

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_DRY_RUN_SINGLE_RE = re.compile(r"^([+-])\s+([A-Za-z0-9._-]+)==(\S+)(?:\s+\(.*\))?$")
_DRY_RUN_TILDE_RE = re.compile(r"^~\s+([A-Za-z0-9._-]+)==(\S+)\s*->\s*(\S+)(?:\s+\(.*\))?$")


def _is_cli_usage_error(output: str) -> bool:
    low = output.lower()
    return "unexpected argument" in low or "unrecognized subcommand" in low


def _pair_uv_changes(
    installed_map: dict[str, tuple[str, str]],
    uninstalled_map: dict[str, tuple[str, str]],
) -> tuple[PackageChange, ...]:
    changes: list[PackageChange] = []
    all_keys = sorted(set(installed_map.keys()) | set(uninstalled_map.keys()))
    for norm in all_keys:
        old_entry = uninstalled_map.get(norm)
        new_entry = installed_map.get(norm)
        if old_entry is None and new_entry is not None:
            changes.append(
                PackageChange(
                    name=new_entry[0],
                    normalized_name=norm,
                    action="added",
                    old_version=None,
                    new_version=new_entry[1],
                )
            )
        elif old_entry is not None and new_entry is None:
            changes.append(
                PackageChange(
                    name=old_entry[0],
                    normalized_name=norm,
                    action="removed",
                    old_version=old_entry[1],
                    new_version=None,
                )
            )
        elif old_entry is not None and new_entry is not None:
            old_ver, new_ver = old_entry[1], new_entry[1]
            try:
                v_old, v_new = Version(old_ver), Version(new_ver)
                if v_new > v_old:
                    action_label = "upgraded"
                elif v_new < v_old:
                    action_label = "downgraded"
                else:
                    action_label = "reinstalled"
            except InvalidVersion:
                action_label = "upgraded" if new_ver != old_ver else "reinstalled"
            changes.append(
                PackageChange(
                    name=new_entry[0],
                    normalized_name=norm,
                    action=action_label,
                    old_version=old_ver,
                    new_version=new_ver,
                )
            )
    return tuple(changes)


def parse_uv_dry_run_changes(json_stdout: str) -> tuple[PackageChange, ...]:
    """Parse `uv pip install --dry-run --output-format json` into structured PackageChange items."""
    data = json.loads(json_stdout)
    raw_changes = data.get("changes", [])
    installed_map: dict[str, tuple[str, str]] = {}
    uninstalled_map: dict[str, tuple[str, str]] = {}

    for entry in raw_changes:
        name = str(entry["name"])
        norm = canonicalize_name(name)
        ver = str(entry["version"])
        action = str(entry["action"]).lower()
        if action == "installed":
            installed_map[norm] = (name, ver)
        elif action == "uninstalled":
            uninstalled_map[norm] = (name, ver)

    return _pair_uv_changes(installed_map, uninstalled_map)


def parse_uv_dry_run_text(text: str) -> tuple[PackageChange, ...]:
    """Parse plain-text `uv pip install --dry-run` output into structured PackageChange items."""
    installed_map: dict[str, tuple[str, str]] = {}
    uninstalled_map: dict[str, tuple[str, str]] = {}

    for raw_line in text.splitlines():
        line = _ANSI_RE.sub("", raw_line).strip()
        if not line:
            continue
        m_tilde = _DRY_RUN_TILDE_RE.match(line)
        if m_tilde:
            name, old_ver, new_ver = m_tilde.group(1), m_tilde.group(2), m_tilde.group(3)
            norm = canonicalize_name(name)
            uninstalled_map[norm] = (name, old_ver)
            installed_map[norm] = (name, new_ver)
            continue
        m_single = _DRY_RUN_SINGLE_RE.match(line)
        if m_single:
            sign, name, ver = m_single.group(1), m_single.group(2), m_single.group(3)
            norm = canonicalize_name(name)
            if sign == "+":
                installed_map[norm] = (name, ver)
            else:
                uninstalled_map[norm] = (name, ver)

    return _pair_uv_changes(installed_map, uninstalled_map)


class UvEngine:
    """Controls `uv` for Python discovery, isolated venv creation, and PubGrub package solving."""

    def __init__(
        self,
        *,
        uv_binary: Path | str | None = None,
        managed_bin_dir: Path | None = None,
        tools_uv_dir: Path | None = None,
        default_index_url: str | None = None,
    ) -> None:
        self.uv_binary = self._resolve_uv_binary(
            uv_binary, managed_bin_dir, tools_uv_dir=tools_uv_dir
        )
        self.default_index_url = default_index_url
        self.offline = False
        self._supports_dry_run_json = True

    @staticmethod
    def _resolve_uv_binary(
        explicit: Path | str | None,
        managed_bin_dir: Path | None,
        *,
        tools_uv_dir: Path | None = None,
    ) -> Path:
        if explicit is not None and str(explicit).strip():
            p = canonicalize_path(str(explicit).strip())
            if p.is_file():
                return p
            raise UvEngineError(f"Configured uv binary does not exist: '{p}'.")

        env_uv = os.environ.get("LABENV_UV_BIN", "").strip()
        if env_uv:
            p = canonicalize_path(env_uv)
            if p.is_file():
                return p
            raise UvEngineError(f"Configured LABENV_UV_BIN does not exist: '{p}'.")

        exe_name = "uv.exe" if is_windows_platform() else "uv"
        checked: list[Path] = []

        resolved_tools_uv = tools_uv_dir
        if (
            resolved_tools_uv is None
            and managed_bin_dir is not None
            and managed_bin_dir.name == "bin"
        ):
            resolved_tools_uv = managed_bin_dir.parent / "tools" / "uv"

        for directory in (resolved_tools_uv, managed_bin_dir):
            if directory is not None:
                candidate = directory / exe_name
                checked.append(candidate)
                if candidate.is_file():
                    return canonicalize_path(candidate)

        found = shutil.which("uv")
        if found:
            return canonicalize_path(found)

        checked_desc = ", ".join(str(c) for c in checked) if checked else "none"
        raise UvEngineError(
            "Could not locate 'uv' binary in LabEnv tools/uv or bin directories "
            f"(checked: {checked_desc}) or system PATH. "
            "Install uv, set LABENV_UV_BIN, or configure uv_binary_path in settings.json."
        )

    def _run_uv(
        self,
        args: Sequence[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        on_output: OutputCallback | None = None,
        cancel_token: CancellationToken | None = None,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess[str]:
        argv = list(args)
        if self.offline and argv and "--offline" not in argv:
            argv.insert(0, "--offline")
        cmd = [str(self.uv_binary), *argv]
        env = build_uv_env()
        work_dir = cwd or Path.cwd()

        if on_output is not None or cancel_token is not None:
            result = run_streaming_process(
                cmd,
                cwd=work_dir,
                env=env,
                on_stdout=on_output,
                on_stderr=on_output,
                cancel_token=cancel_token,
                timeout=timeout,
                raise_on_cancel=True,
            )
            completed = subprocess.CompletedProcess(
                args=cmd,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        else:
            completed = subprocess.run(
                cmd,
                cwd=str(work_dir),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                timeout=timeout,
                check=False,
            )

        if check and completed.returncode != 0:
            raise UvEngineError(
                f"uv command failed (exit {completed.returncode}): {' '.join(cmd)}\n"
                f"{completed.stderr.strip()}",
                cmd=cmd,
                returncode=completed.returncode,
                stdout=completed.stdout,
                stderr=completed.stderr,
            )
        return completed

    def _index_args(self) -> list[str]:
        if self.default_index_url:
            return ["--default-index", self.default_index_url]
        return []

    def version(self) -> str:
        res = self._run_uv(["--version"])
        return res.stdout.strip()

    def list_installed_pythons(self) -> list[HostPythonInfo]:
        """Discover installed host and uv-managed Python interpreters (read-only)."""
        res = self._run_uv(["python", "list", "--only-installed", "--output-format", "json"])
        raw_items = json.loads(res.stdout or "[]")
        seen_paths: set[str] = set()
        results: list[HostPythonInfo] = []

        for item in raw_items:
            raw_path = item.get("path")
            if not raw_path:
                continue
            p = canonicalize_path(raw_path)
            key_path = str(p).lower() if is_windows_platform() else str(p)
            if key_path in seen_paths or not p.exists():
                continue
            seen_paths.add(key_path)
            results.append(
                HostPythonInfo(
                    key=str(item.get("key", "")),
                    version=str(item.get("version", "")),
                    path=p,
                    implementation=str(item.get("implementation", "cpython")),
                    is_managed_by_uv=bool(item.get("url") is not None),
                )
            )
        return results

    def detect_python_version(self, python_path: Path) -> str:
        """Query exact Python version string from an interpreter path."""
        completed = subprocess.run(
            [str(python_path), "-c", "import platform; print(platform.python_version())"],
            env=build_uv_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=10,
            check=False,
        )
        if completed.returncode != 0:
            raise UvEngineError(
                f"Failed to query Python interpreter '{python_path}': {completed.stderr.strip()}",
                returncode=completed.returncode,
                stderr=completed.stderr,
            )
        return completed.stdout.strip()

    def create_venv(
        self,
        venv_path: Path,
        *,
        python: str | None = None,
        on_output: OutputCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> str:
        """Create a physically isolated virtual environment via `uv venv` and return its Python version."""
        canonical = assert_isolated_from_self_runtime(venv_path)
        canonical.parent.mkdir(parents=True, exist_ok=True)

        args = ["venv", str(canonical), "--no-project"]
        if python:
            args.extend(["--python", python])

        self._run_uv(args, on_output=on_output, cancel_token=cancel_token)
        # Post-creation verification: guarantee pyvenv.cfg & site-packages are physically isolated.
        assert_isolated_from_self_runtime(canonical)

        py_exe = venv_python_path(canonical)
        if not py_exe.exists():
            raise UvEngineError(
                f"Virtual environment created at '{canonical}', but interpreter '{py_exe}' is missing."
            )
        return self.detect_python_version(py_exe)

    def list_packages(self, python_path: Path) -> list[InstalledPackage]:
        """List all installed distributions in the specified Python environment."""
        res = self._run_uv(["pip", "list", "--python", str(python_path), "--format", "json"])
        raw_items = json.loads(res.stdout or "[]")
        packages: list[InstalledPackage] = []
        for item in raw_items:
            name = str(item["name"])
            packages.append(
                InstalledPackage(
                    name=name,
                    normalized_name=canonicalize_name(name),
                    version=str(item["version"]),
                )
            )
        return sorted(packages, key=lambda p: p.normalized_name)

    def freeze_packages(self, python_path: Path) -> list[str]:
        """Return pinned `pkg==version` snapshot lines for rollback recovery."""
        res = self._run_uv(["pip", "freeze", "--python", str(python_path)])
        return [line.strip() for line in res.stdout.splitlines() if line.strip()]

    def check_environment(self, python_path: Path) -> tuple[bool, str]:
        """Validate dependency consistency inside the environment via `uv pip check`."""
        res = self._run_uv(["pip", "check", "--python", str(python_path)], check=False)
        detail = (res.stdout + "\n" + res.stderr).strip()
        return res.returncode == 0, detail

    def dry_run_install(
        self,
        *,
        env_id: str,
        python_path: Path,
        joint_claims: Sequence[RequirementClaim],
        extra_args: Sequence[str] = (),
    ) -> DependencyPlan:
        """Solve the complete joint claim set via `uv pip install --dry-run`.

        Prefers `--output-format json` and transparently falls back to plain-text parsing on
        older `uv` releases that do not support the flag. Never mutates site-packages.
        Raises DependencyConflictError if PubGrub rejects, or UvEngineError on CLI usage errors.
        """
        if not joint_claims:
            return DependencyPlan(env_id=env_id, changes=(), joint_claims=())

        req_lines = "\n".join(claim.specifier for claim in joint_claims) + "\n"
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".in", encoding="utf-8", delete=False
        ) as tmp:
            tmp.write(req_lines)
            req_file = Path(tmp.name)

        used_json = self._supports_dry_run_json
        try:
            base_args = [
                "pip",
                "install",
                "--python",
                str(python_path),
                "--dry-run",
                *self._index_args(),
                *extra_args,
                "-r",
                str(req_file),
            ]
            json_args = [
                "pip",
                "install",
                "--python",
                str(python_path),
                "--dry-run",
                "--output-format",
                "json",
                *self._index_args(),
                *extra_args,
                "-r",
                str(req_file),
            ]
            if used_json:
                res = self._run_uv(json_args, check=False)
                if res.returncode != 0:
                    combined = (res.stderr + "\n" + res.stdout).strip()
                    if "--output-format" in combined and "unexpected argument" in combined.lower():
                        self._supports_dry_run_json = False
                        used_json = False
                        res = self._run_uv(base_args, check=False)
            else:
                res = self._run_uv(base_args, check=False)
        finally:
            try:
                os.unlink(req_file)
            except OSError:
                pass

        if res.returncode != 0:
            combined = (res.stderr or res.stdout).strip()
            if _is_cli_usage_error(combined):
                raise UvEngineError(
                    f"uv CLI invocation error during dry-run for environment '{env_id}': {combined}",
                    returncode=res.returncode,
                    stderr=res.stderr,
                )
            raise DependencyConflictError(
                env_id=env_id,
                message=(
                    f"Dependency resolution failed for environment '{env_id}'. "
                    "Installation was blocked to prevent breaking existing apps or extensions."
                ),
                joint_claims=list(joint_claims),
                solver_output=combined,
            )

        if used_json:
            changes = parse_uv_dry_run_changes(res.stdout)
            dry_run_raw = res.stdout
        else:
            dry_run_raw = (res.stderr + "\n" + res.stdout).strip()
            changes = parse_uv_dry_run_text(dry_run_raw)
        return DependencyPlan(
            env_id=env_id,
            changes=changes,
            joint_claims=tuple(joint_claims),
            dry_run_raw=dry_run_raw,
        )

    def install_requirements(
        self,
        *,
        python_path: Path,
        specifiers: Sequence[str],
        extra_args: Sequence[str] = (),
        on_output: OutputCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> None:
        """Install verified requirements into a managed virtual environment."""
        if not specifiers:
            return

        req_lines = "\n".join(specifiers) + "\n"
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".in", encoding="utf-8", delete=False
        ) as tmp:
            tmp.write(req_lines)
            req_file = Path(tmp.name)

        try:
            args = [
                "pip",
                "install",
                "--python",
                str(python_path),
                *self._index_args(),
                *extra_args,
                "-r",
                str(req_file),
            ]
            self._run_uv(args, on_output=on_output, cancel_token=cancel_token)
        finally:
            try:
                os.unlink(req_file)
            except OSError:
                pass

    def uninstall_packages(
        self,
        *,
        python_path: Path,
        package_names: Sequence[str],
        on_output: OutputCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> None:
        """Uninstall specified packages from a managed virtual environment."""
        if not package_names:
            return
        args = ["pip", "uninstall", "--python", str(python_path), *package_names]
        self._run_uv(args, on_output=on_output, cancel_token=cancel_token)

    def cache_prune(self, *, cancel_token: CancellationToken | None = None) -> str:
        """Run `uv cache prune` (removes only unused cache entries)."""
        res = self._run_uv(["cache", "prune"], cancel_token=cancel_token, check=True)
        return ((res.stdout or "") + (res.stderr or "")).strip()

"""Zero-Qt unit and integration tests for Route B core modules & WinForms installer wizard."""

from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from labenv.cli import main as cli_main
from labenv.core import advisor, elevated, env_ops, launcher, provisioner
from labenv.core.broker import LabEnvBroker
from labenv.core.errors import (
    ConsentRequiredError,
    DependencyConflictError,
    ResourceBusyError,
    SelfIsolationError,
    ValidationError,
)
from labenv.core.manifest import discover_target, parse_pep723_metadata
from labenv.core.models import DependencyPlan, PackageChange, RequirementClaim
from labenv.core.validators import validate_kebab_id

REPO_ROOT = Path(__file__).resolve().parent.parent
EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def test_route_b_core_modules_zero_qt_imports() -> None:
    code = (
        "import sys; "
        "import labenv.core.elevated, labenv.core.provisioner, "
        "labenv.core.env_ops, labenv.core.advisor, labenv.core.launcher; "
        "bad = [m for m in sys.modules if m.startswith(('PySide6', 'PyQt'))]; "
        "assert not bad, f'Qt imported: {bad}'"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr + proc.stdout


def test_launcher_report_gui_crash_writes_log_and_invokes_dialog(tmp_path: Path, monkeypatch) -> None:
    seen: list[tuple[str, str]] = []
    log_path = launcher.report_gui_crash(
        tmp_path,
        "boom failure",
        "Traceback (most recent call last):\n  ValueError: boom",
        message_box_fn=lambda title, body: seen.append((title, body)),
    )
    assert log_path == tmp_path / "startup_error.log"
    content = log_path.read_text(encoding="utf-8")
    assert "boom failure" in content
    assert "ValueError: boom" in content
    assert len(seen) == 1
    assert "startup_error.log" in seen[0][1]

    # launcher.main on an empty root returns 66 and writes crash log for gui mode.
    # Avoid blocking on a real Win32 MessageBoxW on headless Windows CI runners.
    monkeypatch.setattr(launcher, "_WIN", False)
    empty_root = tmp_path / "empty_root"
    empty_root.mkdir()
    rc = launcher.main(["--root", str(empty_root), "gui"])
    assert rc == 66
    assert (empty_root / "startup_error.log").is_file()
    assert "No valid LabEnv slot" in (empty_root / "startup_error.log").read_text(encoding="utf-8")


def test_install_cmd_winforms_wizard_contract() -> None:
    raw = (REPO_ROOT / "installers" / "install.cmd").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert all(b < 128 for b in raw), "install.cmd must stay pure ASCII"
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b""), "must be pure CRLF"
    text = raw.decode("ascii")
    lines = text.split("\r\n")
    assert lines[0] == "@echo off"
    assert lines[1].startswith("chcp 65001")

    assert not any("::UN::" in ln and "::WIZ::" in ln for ln in lines)
    wiz_lines = [ln[7:] for ln in lines if ln.startswith("::WIZ::")]
    assert wiz_lines, "missing ::WIZ:: WinForms wizard block"
    assert wiz_lines[0].startswith("param([string]$Installer")
    wiz_text = "\n".join(wiz_lines)
    assert "TopMost" in wiz_text
    assert "FolderBrowserDialog" in wiz_text
    assert "ComboBox" in wiz_text
    assert "Apply-Language" in wiz_text
    assert "$script:T" in wiz_text
    assert '/s /c "' in wiz_text
    assert "/LANG" in text
    assert "settings.json" in text
    assert "labenv-gui.cmd" in wiz_text
    assert "add_OutputDataReceived" not in wiz_text
    assert "TypeDefinition" not in wiz_text and "MemberDefinition" not in wiz_text

    from labenv.core.i18n import SUPPORTED_LOCALES

    b64_line = next(ln for ln in wiz_lines if ln.startswith("$b64 = "))
    b64 = b64_line.split("=", 1)[1].strip().strip("'")
    data = json.loads(base64.b64decode(b64).decode("utf-8"))
    assert set(data.keys()) == set(SUPPORTED_LOCALES)
    ref_keys = set(data["en"].keys())
    assert {"lang_name", "source_github", "source_wheel", "done_ok_ver"} <= ref_keys
    for lang, mapping in data.items():
        assert set(mapping.keys()) == ref_keys, f"key mismatch in {lang}"
        for k, v in mapping.items():
            assert isinstance(v, str) and v.strip(), f"{lang}:{k} empty"
            assert not EMOJI_RE.search(v), f"{lang}:{k} contains emoji"


def test_launcher_windows_gui_quick_exit_detection(tmp_path: Path) -> None:
    seen: list[tuple[str, str]] = []

    class _FakeProc:
        def __init__(self, rc: int | None) -> None:
            self._rc = rc

        def wait(self, timeout: float = 1.0) -> int:
            if self._rc is None:
                raise subprocess.TimeoutExpired(cmd=["gui"], timeout=timeout)
            return self._rc

    # 1. Immediate non-zero exit writes crash log + stderr details and calls message_box_fn
    def _popen_crash(_cmd, *, env, stderr, creationflags, close_fds):
        if stderr not in (None, subprocess.DEVNULL):
            stderr.write(b"missing Qt platform plugin\n")
            stderr.flush()
        return _FakeProc(3)

    rc = launcher._launch_windows_gui(
        ["pythonw.exe", "launcher.py", "gui"],
        {},
        tmp_path / "crash",
        probe_timeout=0.05,
        popen_fn=_popen_crash,
        message_box_fn=lambda t, b: seen.append((t, b)),
    )
    assert rc == 3
    assert len(seen) == 1
    log_txt = (tmp_path / "crash" / "startup_error.log").read_text(encoding="utf-8")
    assert "code 3" in log_txt and "missing Qt platform plugin" in log_txt

    # 2. Still running past probe_timeout -> returns 0 with no crash log
    rc_run = launcher._launch_windows_gui(
        ["pythonw.exe", "launcher.py", "gui"],
        {},
        tmp_path / "running",
        probe_timeout=0.05,
        popen_fn=lambda *a, **kw: _FakeProc(None),
        message_box_fn=lambda t, b: seen.append((t, b)),
    )
    assert rc_run == 0
    assert not (tmp_path / "running" / "startup_error.log").exists()

    # 3. Clean exit 0 -> returns 0 with no crash log
    rc_ok = launcher._launch_windows_gui(
        ["pythonw.exe", "launcher.py", "gui"],
        {},
        tmp_path / "ok",
        probe_timeout=0.05,
        popen_fn=lambda *a, **kw: _FakeProc(0),
        message_box_fn=lambda t, b: seen.append((t, b)),
    )
    assert rc_ok == 0
    assert not (tmp_path / "ok" / "startup_error.log").exists()


def test_resolver_inspect_host_pythons_uses_scanner(tmp_path: Path, monkeypatch) -> None:
    from labenv.core import scanner

    fake_py = tmp_path / "py312" / "python.exe"
    fake_py.parent.mkdir(parents=True)
    fake_py.write_text("", encoding="utf-8")

    monkeypatch.setattr(
        scanner,
        "discover_system_pythons",
        lambda: [
            scanner.ScannedEnv(
                path=str(fake_py.parent),
                python_version="3.12.9",
                disk_bytes=0,
                broken=False,
                kind="system_python",
                source="winreg_pep514",
                executable=str(fake_py),
            ),
            scanner.ScannedEnv(
                path=str(tmp_path / "broken"),
                python_version="3.11.0",
                disk_bytes=0,
                broken=True,
                kind="system_python",
                source="fixed_path",
                executable=None,
            ),
        ],
    )
    broker = LabEnvBroker(data_root=tmp_path / "data")
    items = broker.resolver.inspect_host_pythons()
    assert len(items) == 1
    assert items[0].version == "3.12.9"
    assert items[0].path == fake_py
    assert items[0].key == "winreg_pep514:3.12.9"


def test_elevated_build_command_and_injection_guards(tmp_path: Path) -> None:
    fake_uv = tmp_path / "uv"
    fake_uv.write_text("", encoding="utf-8")
    fake_sys_py = tmp_path / "sys_py" / "bin" / "python3"
    fake_sys_py.parent.mkdir(parents=True)
    fake_sys_py.write_text("", encoding="utf-8")

    # Non-venv system Python MUST include --system for install, upgrade, and uninstall.
    cmd_install = elevated.build_uv_package_command(
        fake_uv, fake_sys_py, "install", ["requests>=2.31"], offline=True
    )
    assert "--offline" in cmd_install
    assert cmd_install[2:6] == ["pip", "install", "--system", "--python"]
    assert "requests>=2.31" in cmd_install

    cmd_up = elevated.build_uv_package_command(
        fake_uv, fake_sys_py, "upgrade", ["numpy"], allow_break_system_packages=True
    )
    assert cmd_up[1:5] == ["pip", "install", "--system", "--python"]
    assert "--upgrade" in cmd_up and "--break-system-packages" in cmd_up

    # Uninstall strips PEP 508 version operators down to canonical package names.
    cmd_rm = elevated.build_uv_package_command(
        fake_uv, fake_sys_py, "uninstall", ["SciPy>=1.14.0", "requests[socks]==2.32.0", "scipy"]
    )
    assert cmd_rm[1:5] == ["pip", "uninstall", "--system", "--python"]
    assert cmd_rm[-2:] == ["scipy", "requests"]

    # Venv target (has pyvenv.cfg) MUST omit --system.
    venv_root = tmp_path / "some_venv"
    venv_py = venv_root / "bin" / "python3"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("", encoding="utf-8")
    (venv_root / "pyvenv.cfg").write_text("include-system-site-packages = false\n", encoding="utf-8")
    cmd_venv_rm = elevated.build_uv_package_command(fake_uv, venv_py, "uninstall", ["scipy"])
    assert "--system" not in cmd_venv_rm

    # Protected core packaging tools blocked on uninstall unless explicitly overridden.
    for core_pkg in ("pip", "setuptools", "wheel", "Pip>=24.0"):
        with pytest.raises(ValidationError, match="Protected core package"):
            elevated.build_uv_package_command(fake_uv, fake_sys_py, "uninstall", [core_pkg])
    cmd_prot = elevated.build_uv_package_command(
        fake_uv, fake_sys_py, "uninstall", ["pip"], allow_protected_packages=True
    )
    assert cmd_prot[-1] == "pip" and "--system" in cmd_prot

    with pytest.raises(ValidationError):
        elevated.build_uv_package_command(fake_uv, fake_sys_py, "install", ["--index-url=http://bad"])
    for bad_spec in ("requests;rm -rf /", "numpy&&echo hi", "scipy|cat /etc/passwd"):
        with pytest.raises(ValidationError):
            elevated.build_uv_package_command(fake_uv, fake_sys_py, "install", [bad_spec])

    with pytest.raises(SelfIsolationError):
        elevated.build_uv_package_command(fake_uv, Path(sys.executable), "install", ["requests"])

    if Path(sys.prefix).resolve() != Path(sys.base_prefix).resolve():
        assert elevated.is_safe_system_python_target(Path(sys.executable)) is False
        base_py = Path(sys.base_prefix) / ("python.exe" if sys.platform == "win32" else "bin/python3")
        if base_py.exists():
            assert elevated.is_safe_system_python_target(base_py) is True


def test_elevated_scope_classification_batch_uninstall_and_redacted_report(tmp_path: Path) -> None:
    # Windows scope classification
    assert (
        elevated.classify_site_packages_scope(
            r"C:\Users\Lab\AppData\Roaming\Python\Python312\site-packages",
            is_windows=True,
            env={"APPDATA": r"C:\Users\Lab\AppData\Roaming"},
        )
        == "user_site"
    )
    assert (
        elevated.classify_site_packages_scope(
            r"C:\Python312\Lib\site-packages",
            is_windows=True,
            env={"APPDATA": r"C:\Users\Lab\AppData\Roaming"},
        )
        == "global"
    )
    # POSIX scope classification
    assert (
        elevated.classify_site_packages_scope(
            tmp_path / ".local" / "lib" / "python3.12" / "site-packages",
            is_windows=False,
            home=tmp_path,
        )
        == "user_site"
    )
    assert (
        elevated.classify_site_packages_scope(
            "/usr/lib/python3/dist-packages",
            is_windows=False,
            home=tmp_path,
        )
        == "global"
    )

    # Batch uninstall: unprivileged user-site first, then ONE elevated call for all global pkgs.
    fake_uv = tmp_path / "uv"
    fake_uv.write_text("", encoding="utf-8")
    fake_sys_py = tmp_path / "sys_py" / "bin" / "python3"
    fake_sys_py.parent.mkdir(parents=True)
    fake_sys_py.write_text("", encoding="utf-8")

    user_cmds: list[list[str]] = []
    elevated_calls: list[str] = []

    def _fake_subproc(cmd, **_kw):
        user_cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="Successfully uninstalled black\n", stderr="")

    def _fake_runner(script_path: Path, _plat: str) -> tuple[bool, int, str]:
        elevated_calls.append(script_path.read_text(encoding="utf-8"))
        (script_path.parent / "output.log").write_text("Uninstalled numpy, pandas\n", encoding="utf-8")
        (script_path.parent / "exitcode.txt").write_text("0\n", encoding="utf-8")
        return False, 0, ""

    res = elevated.run_system_package_batch_uninstall(
        fake_uv,
        fake_sys_py,
        global_packages=["numpy>=2.0", "pandas"],
        user_site_packages=["black==24.10.0"],
        runner_fn=_fake_runner,
        subprocess_fn=_fake_subproc,
    )
    assert res.succeeded is True
    assert len(user_cmds) == 1
    assert user_cmds[0][:5] == [str(fake_sys_py.resolve()), "-m", "pip", "uninstall", "-y"]
    assert user_cmds[0][-1] == "black"
    assert len(elevated_calls) == 1, "global packages must run in ONE elevated call"
    assert "--system" in elevated_calls[0]
    assert "numpy" in elevated_calls[0] and "pandas" in elevated_calls[0]

    # Diagnostic report redacts secrets and exposes command/rc/stdout/stderr.
    secret = "ghp_0123456789abcdef0123456789abcdef"
    fail_res = elevated.ElevatedResult(
        succeeded=False,
        cancelled=False,
        returncode=2,
        stdout=f"token={secret}",
        stderr="error: Permission denied",
        command=(str(fake_uv), "pip", "uninstall", "--system", "numpy"),
        message="Permission denied",
    )
    report = elevated.format_diagnostic_report(fail_res)
    assert secret not in report
    assert "Exit Code: 2" in report
    assert "--system" in report
    assert "Permission denied" in report


def test_installers_pin_managed_python_when_online() -> None:
    cmd_text = (REPO_ROOT / "installers" / "install.cmd").read_text(encoding="ascii")
    sh_text = (REPO_ROOT / "installers" / "install.sh").read_text(encoding="utf-8")
    assert "--python-preference only-managed" in cmd_text
    assert "!UV_PY_PREF!" in cmd_text
    assert "--python-preference only-managed" in sh_text
    assert '"${UV_PY_PREF[@]}"' in sh_text


def test_elevated_precreates_logs_retries_and_degrades_on_permission_error(
    tmp_path: Path, monkeypatch
) -> None:
    fake_uv = tmp_path / "uv"
    fake_uv.write_text("", encoding="utf-8")
    fake_sys_py = tmp_path / "sys_py" / "bin" / "python3"
    fake_sys_py.parent.mkdir(parents=True)
    fake_sys_py.write_text("", encoding="utf-8")

    monkeypatch.setattr(elevated.time, "sleep", lambda _s: None)

    # 1. output.log and exitcode.txt MUST be pre-created BEFORE runner_fn runs.
    precreated_ok: list[bool] = []

    def _check_precreated(script_path: Path, _plat: str) -> tuple[bool, int, str]:
        out_log = script_path.parent / "output.log"
        code_file = script_path.parent / "exitcode.txt"
        precreated_ok.append(out_log.is_file() and code_file.is_file())
        out_log.write_text("Uninstalled requests\n", encoding="utf-8")
        code_file.write_text("0\n", encoding="utf-8")
        return False, 0, ""

    res_pre = elevated.run_elevated_package_action(
        fake_uv,
        fake_sys_py,
        "uninstall",
        ["requests"],
        platform_name="win32",
        runner_fn=_check_precreated,
    )
    assert precreated_ok == [True]
    assert res_pre.succeeded is True

    # 2. Transient PermissionError on output.log retries and succeeds on attempt 3.
    orig_read_text = Path.read_text
    attempts: dict[str, int] = {}

    def _flaky_read_text(self: Path, *args, **kwargs):
        if self.name == "output.log":
            cnt = attempts.get(str(self), 0) + 1
            attempts[str(self)] = cnt
            if cnt <= 2:
                raise PermissionError(13, "Permission denied", str(self))
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _flaky_read_text)
    sample_log = tmp_path / "output.log"
    sample_log.write_text("ok-after-retry", encoding="utf-8")
    text, err = elevated._read_text_retry(sample_log, retries=5, delay=0.01)
    assert text == "ok-after-retry" and err is None
    assert attempts[str(sample_log)] == 3

    attempts.clear()
    res_retry = elevated.run_elevated_package_action(
        fake_uv,
        fake_sys_py,
        "uninstall",
        ["requests"],
        platform_name="win32",
        runner_fn=_check_precreated,
    )
    assert res_retry.succeeded is True
    assert "Uninstalled requests" in res_retry.stdout

    # 3. Persistent PermissionError must NOT raise, preserves runner_rc, and notes unreadable log.
    def _always_denied(self: Path, *args, **kwargs):
        if self.name in ("output.log", "exitcode.txt"):
            raise PermissionError(13, "Access is denied", str(self))
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _always_denied)

    res_perm_ok = elevated.run_elevated_package_action(
        fake_uv,
        fake_sys_py,
        "uninstall",
        ["requests"],
        platform_name="win32",
        runner_fn=lambda _s, _p: (False, 0, ""),
    )
    assert res_perm_ok.succeeded is True
    assert res_perm_ok.returncode == 0
    assert "could not read elevated output log" in res_perm_ok.stderr
    assert "could not read elevated exit code file" in res_perm_ok.stderr

    res_perm_fail = elevated.run_elevated_package_action(
        fake_uv,
        fake_sys_py,
        "uninstall",
        ["requests"],
        platform_name="win32",
        runner_fn=lambda _s, _p: (False, 5, ""),
    )
    assert res_perm_fail.succeeded is False
    assert res_perm_fail.returncode == 5
    assert "could not read elevated output log" in res_perm_fail.stderr


def test_elevated_chunks_large_package_lists_in_single_windows_script(tmp_path: Path) -> None:
    fake_uv = tmp_path / "uv"
    fake_uv.write_text("", encoding="utf-8")
    fake_sys_py = tmp_path / "sys_py" / "bin" / "python3"
    fake_sys_py.parent.mkdir(parents=True)
    fake_sys_py.write_text("", encoding="utf-8")

    pkgs = [f"pkg-{i:03d}" for i in range(105)]
    chunks = elevated.build_uv_package_commands(fake_uv, fake_sys_py, "uninstall", pkgs)
    assert [len(c) - 6 for c in chunks] == [40, 40, 25]

    scripts: list[str] = []

    def _capture_runner(script_path: Path, _plat: str) -> tuple[bool, int, str]:
        scripts.append(script_path.read_text(encoding="utf-8"))
        (script_path.parent / "output.log").write_text("batch ok\n", encoding="utf-8")
        (script_path.parent / "exitcode.txt").write_text("0\n", encoding="utf-8")
        return False, 0, ""

    res = elevated.run_elevated_package_action(
        fake_uv,
        fake_sys_py,
        "uninstall",
        pkgs,
        platform_name="win32",
        runner_fn=_capture_runner,
    )
    assert res.succeeded is True
    assert len(scripts) == 1, "105 packages must run inside ONE elevated script (single UAC)"
    script = scripts[0]
    uv_lines = [ln for ln in script.splitlines() if "pip" in ln and "uninstall" in ln]
    assert len(uv_lines) == 3
    assert all(len(ln) < 8191 for ln in uv_lines)
    assert all(">>" in ln for ln in uv_lines)
    assert "if %ERRORLEVEL% neq 0 goto :fail" in script
    for pkg in pkgs:
        assert pkg in script



def test_elevated_pep668_gate_runner_and_temp_cleanup(tmp_path: Path) -> None:
    fake_uv = tmp_path / "uv"
    fake_uv.write_text("", encoding="utf-8")
    sys_root = tmp_path / "sys_py"
    py_bin = sys_root / "bin" / "python3"
    py_bin.parent.mkdir(parents=True)
    py_bin.write_text("", encoding="utf-8")
    marker = sys_root / "lib" / "python3.12" / "EXTERNALLY-MANAGED"
    marker.parent.mkdir(parents=True)
    marker.write_text("[externally-managed]\n", encoding="utf-8")

    assert elevated.detect_externally_managed(py_bin) == marker
    with pytest.raises(ValidationError, match="EXTERNALLY-MANAGED"):
        elevated.run_elevated_package_action(
            fake_uv, py_bin, "install", ["requests"], runner_fn=lambda _s, _p: (False, 0, "")
        )

    captured_dirs: list[Path] = []
    secret = "ghp_1234567890abcdefghijklmnopqrstuv"

    def _ok_runner(script_path: Path, _plat: str) -> tuple[bool, int, str]:
        captured_dirs.append(script_path.parent)
        (script_path.parent / "output.log").write_text(f"installed with {secret}\n", encoding="utf-8")
        (script_path.parent / "exitcode.txt").write_text("0\n", encoding="utf-8")
        return False, 0, ""

    res_ok = elevated.run_elevated_package_action(
        fake_uv,
        py_bin,
        "install",
        ["requests"],
        allow_break_system_packages=True,
        runner_fn=_ok_runner,
    )
    assert res_ok.succeeded is True and res_ok.cancelled is False and res_ok.returncode == 0
    assert secret not in res_ok.stdout
    assert not captured_dirs[0].exists(), "temp dir must be deleted after success"

    def _cancel_runner(script_path: Path, _plat: str) -> tuple[bool, int, str]:
        captured_dirs.append(script_path.parent)
        return True, 1223, "cancelled"

    res_cancel = elevated.run_elevated_package_action(
        fake_uv,
        py_bin,
        "install",
        ["requests"],
        allow_break_system_packages=True,
        runner_fn=_cancel_runner,
    )
    assert res_cancel.cancelled is True and res_cancel.succeeded is False
    assert not captured_dirs[1].exists(), "temp dir must be deleted after cancel"


def test_provisioner_group_key_hashing_and_zero_plaintext_persistence(tmp_path: Path) -> None:
    id1 = provisioner.compute_env_group_id("optics-lab", "secret-alpha")
    id2 = provisioner.compute_env_group_id("optics-lab", "secret-alpha")
    id3 = provisioner.compute_env_group_id("optics-lab", "secret-beta")
    id4 = provisioner.compute_env_group_id("chem-lab", "secret-alpha")

    assert id1 == id2
    assert id1 != id3
    assert id1 != id4
    assert len(id1) <= 64
    assert validate_kebab_id(id1, field_name="env_id") == id1

    # PEP 723 [tool.labenv] parsing for env_group and env_group_key
    secret = "SuperLabSecretKey_998877"
    app_a = tmp_path / "app_a.py"
    app_b = tmp_path / "app_b.py"
    app_c = tmp_path / "app_c.py"
    pep_template = (
        "# /// script\n"
        '# dependencies = []\n'
        "# [tool.labenv]\n"
        '# app_id = "{app_id}"\n'
        '# env_group = "optics-lab"\n'
        '# env_group_key = "{key}"\n'
        "# ///\n"
        "print('ok')\n"
    )
    app_a.write_text(pep_template.format(app_id="optics-a", key=secret), encoding="utf-8")
    app_b.write_text(pep_template.format(app_id="optics-b", key=secret), encoding="utf-8")
    app_c.write_text(pep_template.format(app_id="optics-c", key="DifferentKey"), encoding="utf-8")

    _req_py, _deps, meta_grp, meta_key = parse_pep723_metadata(app_a)
    assert meta_grp == "optics-lab"
    assert meta_key == secret
    disc_a = discover_target(app_a)
    assert disc_a.env_group == "optics-lab"
    assert disc_a.env_group_key == secret

    broker = LabEnvBroker(data_root=tmp_path / "data")
    plan_a = provisioner.plan_auto_provision(broker, app_a)
    assert plan_a.env_mode == "group_key" and not plan_a.env_exists
    rec_a, created_a, _ = provisioner.execute_auto_provision(broker, plan_a, sync_dependencies=False)
    assert created_a is True

    plan_b = provisioner.plan_auto_provision(broker, app_b)
    assert plan_b.env_exists is True and plan_b.recommended_env_id == rec_a.env_id
    rec_b, _, _ = provisioner.execute_auto_provision(broker, plan_b, sync_dependencies=False)
    assert rec_b.env_id == rec_a.env_id

    plan_c = provisioner.plan_auto_provision(broker, app_c)
    assert plan_c.recommended_env_id != rec_a.env_id
    rec_c, _, _ = provisioner.execute_auto_provision(broker, plan_c, sync_dependencies=False)
    assert rec_c.env_id != rec_a.env_id

    # Verify zero plaintext secret persisted in SQLite DB bytes or settings.json
    db_bytes = broker.paths.registry_db.read_bytes()
    assert secret.encode("utf-8") not in db_bytes
    if broker.paths.settings_json.is_file():
        assert secret not in broker.paths.settings_json.read_text(encoding="utf-8")


def test_env_merge_guards_conflict_block_success_and_cli(tmp_path: Path, monkeypatch) -> None:
    broker = LabEnvBroker(data_root=tmp_path / "data")
    src = broker.create_environment("env-src", display_name="Source")
    dst = broker.create_environment("env-dst", display_name="Target")

    s_a = tmp_path / "s_a.py"
    s_b = tmp_path / "s_b.py"
    s_a.write_text("print('a')\n", encoding="utf-8")
    s_b.write_text("print('b')\n", encoding="utf-8")
    broker.bind_target(s_a, env_id=src.env_id, app_id="app-src", sync_dependencies=False)
    broker.bind_target(s_b, env_id=dst.env_id, app_id="app-dst", sync_dependencies=False)

    # 1. Self-merge rejected
    with pytest.raises(ValidationError):
        env_ops.merge_environments(broker, src.env_id, src.env_id)

    # 2. Active process guard blocks merge
    broker.active_processes.is_app_running = lambda app_id: app_id == "app-src"  # type: ignore[method-assign]
    with pytest.raises(ResourceBusyError):
        env_ops.merge_environments(broker, src.env_id, dst.env_id)
    broker.active_processes.is_app_running = lambda _app_id: False  # type: ignore[method-assign]

    # 3. Conflict guard blocks merge without mutating DB
    broker.registry.replace_owner_claims(
        env_id=src.env_id,
        owner_type="app",
        owner_id="app-src",
        specifiers=["demo-pkg==1.0.0"],
        source="manifest",
    )
    broker.registry.replace_owner_claims(
        env_id=dst.env_id,
        owner_type="app",
        owner_id="app-dst",
        specifiers=["demo-pkg==2.0.0"],
        source="manifest",
    )

    def _raise_conflict(**kwargs):
        raise DependencyConflictError(
            env_id=kwargs["env_id"],
            message="conflict demo-pkg 1.0 vs 2.0",
            joint_claims=list(kwargs["joint_claims"]),
            solver_output="incompatible",
        )

    monkeypatch.setattr(broker.uv, "dry_run_install", _raise_conflict)
    with pytest.raises(DependencyConflictError):
        env_ops.merge_environments(broker, src.env_id, dst.env_id)
    assert broker.registry.get_app("app-src").env_id == src.env_id

    # 4. Compatible merge transfers apps/claims atomically and deletes managed source venv
    def _noop_plan(**kwargs):
        return DependencyPlan(
            env_id=kwargs["env_id"],
            joint_claims=tuple(kwargs["joint_claims"]),
            changes=(PackageChange(name="demo-pkg", normalized_name="demo-pkg", action="added", old_version=None, new_version="1.0.0"),),
        )

    monkeypatch.setattr(broker.uv, "dry_run_install", _noop_plan)
    monkeypatch.setattr(broker.uv, "install_requirements", lambda **kwargs: "")
    res = broker.merge_environments(src.env_id, dst.env_id, delete_source=True)
    assert res.apps_moved == 1 and res.claims_moved == 1 and res.source_deleted is True
    assert broker.registry.get_app("app-src").env_id == dst.env_id
    assert not src.venv_path.exists()

    # 5. CLI `labenv env merge --json` (real uv blocks conflict, succeeds on clean envs)
    src2 = broker.create_environment("env-src-two")
    dst2 = broker.create_environment("env-dst-two")
    s_c = tmp_path / "s_c.py"
    s_c.write_text("print('c')\n", encoding="utf-8")
    broker.bind_target(s_c, env_id=src2.env_id, app_id="app-src-two", sync_dependencies=False)
    rc_conflict = cli_main(["--data-dir", str(tmp_path / "data"), "--json", "env", "merge", src2.env_id, dst.env_id])
    assert rc_conflict != 0
    rc = cli_main(["--data-dir", str(tmp_path / "data"), "--json", "env", "merge", src2.env_id, dst2.env_id, "--delete-source"])
    assert rc == 0
    assert broker.registry.get_app("app-src-two").env_id == dst2.env_id


def test_advisor_ast_imports_antipatterns_and_safe_proposals(tmp_path: Path) -> None:
    (tmp_path / "local_helper.py").write_text("X = 1\n", encoding="utf-8")
    script = tmp_path / "legacy_tool.py"
    orig_source = (
        "#!/usr/bin/env python3\n"
        "# -*- coding: utf-8 -*-\n"
        "import os, sys, json\n"
        "import local_helper\n"
        "import cv2\n"
        "from PIL import Image\n"
        "import sklearn\n"
        "import yaml\n"
        "from bs4 import BeautifulSoup\n"
        "import serial\n"
        "import subprocess\n"
        "sys.path.append('../shared')\n"
        "subprocess.run(['pip', 'install', 'requests'])\n"
        "os.system('pip install numpy')\n"
        "print(os.name, sys.version, json.dumps({}))\n"
    )
    script.write_text(orig_source, encoding="utf-8")

    analysis = advisor.analyze_script(script)
    assert analysis.parse_error is None
    assert "os" not in analysis.inferred_packages
    assert "local_helper" not in analysis.third_party_imports
    for expected in ("opencv-python", "Pillow", "scikit-learn", "PyYAML", "beautifulsoup4", "pyserial"):
        assert expected in analysis.inferred_packages
    codes = {w.code for w in analysis.warnings}
    assert "inline_pip_install" in codes
    assert "sys_path_hack" in codes

    # Option A: manifest.json (zero source edits, refuses without consent)
    prop_a = advisor.build_manifest_proposal(
        script,
        app_id="legacy-tool",
        display_name="Legacy Tool",
        dependencies=analysis.inferred_packages,
        env_group="optics-lab",
    )
    with pytest.raises(ConsentRequiredError):
        advisor.apply_standardization_proposal(prop_a, user_confirmed=False)
    assert not prop_a.target_path.exists()

    written_a = advisor.apply_standardization_proposal(prop_a, user_confirmed=True)
    assert written_a.name == "labenv.manifest.json"
    manifest_data = json.loads(written_a.read_text(encoding="utf-8"))
    assert manifest_data["app_id"] == "legacy-tool"
    assert manifest_data["env_group"] == "optics-lab"
    assert "env_group_key" not in manifest_data
    assert script.read_text(encoding="utf-8") == orig_source  # zero code edits!

    # Option B: PEP 723 preserving shebang + encoding cookie and creating .bak backup
    prop_b = advisor.build_pep723_proposal(
        script,
        dependencies=analysis.inferred_packages,
        env_group="optics-lab",
    )
    assert prop_b.creates_backup is True
    assert "+# /// script" in prop_b.unified_diff
    written_b = advisor.apply_standardization_proposal(prop_b, user_confirmed=True)
    backup_b = written_b.with_name(written_b.name + ".bak")
    assert written_b == script and backup_b.is_file()
    assert backup_b.read_text(encoding="utf-8") == orig_source

    updated_lines = script.read_text(encoding="utf-8").splitlines()
    assert updated_lines[0] == "#!/usr/bin/env python3"
    assert updated_lines[1] == "# -*- coding: utf-8 -*-"
    assert updated_lines[2] == "# /// script"
    _req_py, parsed_deps, parsed_grp, parsed_key = parse_pep723_metadata(script)
    assert "opencv-python" in parsed_deps
    assert parsed_grp == "optics-lab"
    assert parsed_key is None

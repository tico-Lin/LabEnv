"""v0.2.0 tests: packaging, launcher, self-update spawn, scanner, doctor, offline, installers."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

from labenv import DEFAULT_MANAGER_GITHUB_REPO
from labenv.core import doctor, launcher, scanner, self_update
from labenv.core.broker import LabEnvBroker
from labenv.core.config import Settings
from labenv.core.errors import DependencyConflictError, UvEngineError
from labenv.core.i18n import SUPPORTED_LOCALES
from labenv.core.models import RequirementClaim
from labenv.core.uv_engine import UvEngine, parse_uv_dry_run_text

ROOT = Path(__file__).resolve().parent.parent
INSTALLERS = ROOT / "installers"


# ---------------------------------------------------------------- packaging
def test_wheel_contains_helper_launcher_and_locales(tmp_path: Path) -> None:
    res = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    wheel = next(tmp_path.glob("labenv-*.whl"))
    names = set(zipfile.ZipFile(wheel).namelist())
    for required in (
        "labenv/core/self_update_helper.py",
        "labenv/core/self_update.py",
        "labenv/core/launcher.py",
        "labenv/core/scanner.py",
        "labenv/core/doctor.py",
    ):
        assert required in names, required
    for loc in SUPPORTED_LOCALES:
        assert f"labenv/core/locales/{loc}.json" in names
    entry = zipfile.ZipFile(wheel).read(
        next(n for n in names if n.endswith("entry_points.txt"))
    ).decode()
    assert "[gui_scripts]" in entry and "labenv-gui" in entry.split("[gui_scripts]")[1]
    assert "labenv-gui" not in entry.split("[gui_scripts]")[0]


def test_new_core_modules_import_zero_qt() -> None:
    code = (
        "import sys, labenv.cli, labenv.core.scanner, labenv.core.doctor, "
        "labenv.core.launcher, labenv.core.self_update\n"
        "bad=[m for m in sys.modules if m.startswith(('PySide6','PyQt6','shiboken6'))]\n"
        "assert not bad, bad\nprint('OK')\n"
    )
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


# ---------------------------------------------------------------- launcher
def _make_slot(root: Path, name: str, *, valid: bool = True) -> Path:
    slot = root / "slots" / name
    sub = "Scripts" if launcher._WIN else "bin"
    (slot / sub).mkdir(parents=True)
    if valid:
        exe = "labenv.exe" if launcher._WIN else "labenv"
        (slot / sub / exe).write_text("#!/bin/sh\n", encoding="utf-8")
    return slot


def _pointer(root: Path, **data: object) -> None:
    (root / "manager_active_slot.json").write_text(json.dumps(data), encoding="utf-8")


def test_launcher_follows_pointer_then_falls_back(tmp_path: Path) -> None:
    a = _make_slot(tmp_path, "slot_a")
    b = _make_slot(tmp_path, "slot_b")
    _pointer(tmp_path, active_slot="slot_b", previous_slot="slot_a")
    assert launcher.resolve_slot(tmp_path) == b

    # Active slot corrupted -> previous slot.
    exe = b / ("Scripts/labenv.exe" if launcher._WIN else "bin/labenv")
    exe.unlink()
    assert launcher.resolve_slot(tmp_path) == a

    # Pointer missing -> slot_a.
    (tmp_path / "manager_active_slot.json").unlink()
    assert launcher.resolve_slot(tmp_path) == a

    # Pointer garbage -> slot_a. Path traversal in pointer is ignored.
    (tmp_path / "manager_active_slot.json").write_text("{not json", encoding="utf-8")
    assert launcher.resolve_slot(tmp_path) == a
    _pointer(tmp_path, active_slot="../../etc")
    assert launcher.resolve_slot(tmp_path) == a


def test_launcher_any_valid_slot_and_none(tmp_path: Path) -> None:
    assert launcher.resolve_slot(tmp_path) is None
    _make_slot(tmp_path, "slot_a", valid=False)
    c = _make_slot(tmp_path, "slot_c")
    assert launcher.resolve_slot(tmp_path) == c
    assert launcher.main(["--root", str(tmp_path / "nothing"), "cli"]) == 66
    assert launcher.main(["bogus"]) == 64


def test_launcher_source_slot_uses_pythonpath(tmp_path: Path) -> None:
    slot = tmp_path / "manager" / "releases" / "0.9.0"
    (slot / "src" / "labenv").mkdir(parents=True)
    (slot / "src" / "labenv" / "__init__.py").write_text("", encoding="utf-8")
    _pointer(tmp_path, active_slot="0.9.0")
    assert launcher.resolve_slot(tmp_path) == slot
    cmd, extra = launcher.build_command(slot, "cli", ["--version"])
    assert extra["PYTHONPATH"] == str(slot / "src")
    assert cmd[-1] == "--version"


def test_launcher_source_slot_uses_slot_a_venv_interpreter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slot = tmp_path / "manager" / "releases" / "0.3.2"
    (slot / "src" / "labenv").mkdir(parents=True)
    (slot / "src" / "labenv" / "__init__.py").write_text("", encoding="utf-8")

    slot_a = tmp_path / "slots" / "slot_a"
    (slot_a / "Scripts").mkdir(parents=True)
    win_py = slot_a / "Scripts" / "python.exe"
    win_pyw = slot_a / "Scripts" / "pythonw.exe"
    win_py.write_text("", encoding="utf-8")
    win_pyw.write_text("", encoding="utf-8")
    (slot_a / "bin").mkdir(parents=True)
    posix_py = slot_a / "bin" / "python"
    posix_py.write_text("", encoding="utf-8")

    monkeypatch.setattr(launcher, "_WIN", True)
    gui_cmd, gui_env = launcher.build_command(slot, "gui", [], root=tmp_path)
    assert gui_cmd[0] == str(win_pyw)
    assert gui_env["PYTHONPATH"] == str(slot / "src")
    cli_cmd, cli_env = launcher.build_command(slot, "cli", ["--version"], root=tmp_path)
    assert cli_cmd[0] == str(win_py)
    assert cli_env["PYTHONPATH"] == str(slot / "src")
    assert cli_cmd[-1] == "--version"

    monkeypatch.setattr(launcher, "_WIN", False)
    pgui_cmd, pgui_env = launcher.build_command(slot, "gui", [], root=tmp_path)
    assert pgui_cmd[0] == str(posix_py)
    assert pgui_env["PYTHONPATH"] == str(slot / "src")
    pcli_cmd, pcli_env = launcher.build_command(slot, "cli", [], root=tmp_path)
    assert pcli_cmd[0] == str(posix_py)
    assert pcli_env["PYTHONPATH"] == str(slot / "src")

    # Root omitted -> still inferred from <root>/manager/releases/<ver>
    inf_cmd, _ = launcher.build_command(slot, "cli", [])
    assert inf_cmd[0] == str(posix_py)

    # No slot_a interpreter -> falls back to previous_slot from pointer
    posix_py.unlink()
    prev = tmp_path / "slots" / "slot_b"
    (prev / "bin").mkdir(parents=True)
    prev_py = prev / "bin" / "python"
    prev_py.write_text("", encoding="utf-8")
    _pointer(tmp_path, active_slot="0.3.2", previous_slot="slot_b")
    fb_cmd, fb_env = launcher.build_command(slot, "cli", [], root=tmp_path)
    assert fb_cmd[0] == str(prev_py)
    assert fb_env["PYTHONPATH"] == str(slot / "src")


def test_default_manager_github_repo_and_legacy_null_fallback(tmp_path: Path) -> None:
    assert DEFAULT_MANAGER_GITHUB_REPO == "tico-Lin/LabEnv"
    assert Settings().manager_github_repo == DEFAULT_MANAGER_GITHUB_REPO

    cfg = tmp_path / "settings.json"
    for legacy_val in (None, "", "   "):
        cfg.write_text(json.dumps({"schema_version": 1, "manager_github_repo": legacy_val}), encoding="utf-8")
        assert Settings.load(cfg).manager_github_repo == DEFAULT_MANAGER_GITHUB_REPO

    cfg.write_text(json.dumps({"schema_version": 1, "manager_github_repo": "custom-org/LabEnv"}), encoding="utf-8")
    assert Settings.load(cfg).manager_github_repo == "custom-org/LabEnv"

    data_root = tmp_path / "data"
    data_root.mkdir()
    (data_root / "settings.json").write_text(
        json.dumps({"schema_version": 1, "manager_github_repo": None, "offline_mode": True}),
        encoding="utf-8",
    )
    broker = LabEnvBroker(data_root=data_root)
    assert broker.settings.manager_github_repo == DEFAULT_MANAGER_GITHUB_REPO
    res = broker.updater.check_update("manager", "labenv-manager")
    assert res.status != "no_repo"
    assert res.github_repo == DEFAULT_MANAGER_GITHUB_REPO


# ---------------------------------------------------------------- self-update spawn
def test_self_update_helper_copied_to_temp_and_spawned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {}

    class _FakePopen:
        def __init__(self, cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs

    monkeypatch.setattr(self_update.subprocess, "Popen", _FakePopen)
    pointer = tmp_path / "manager_active_slot.json"
    self_update.spawn_self_update_helper(
        pointer_file=pointer,
        new_slot="0.3.0",
        new_version="0.3.0",
        wait_pid=1234,
        healthcheck_cmd=["python", "-c", "pass"],
    )
    script = Path(captured["cmd"][1])
    assert script.name == "self_update_helper.py"
    assert script.is_file()
    assert Path(tempfile.gettempdir()).resolve() in script.resolve().parents
    assert script != self_update.helper_source_path()
    assert "1234" in captured["cmd"]
    assert json.loads(captured["cmd"][captured["cmd"].index("--healthcheck-cmd-json") + 1])
    kw = captured["kwargs"]
    assert kw.get("start_new_session") or kw.get("creationflags")
    script.unlink()
    script.parent.rmdir()


def test_launcher_accepts_absolute_slot_inside_root_and_rejects_outside(tmp_path: Path) -> None:
    rel_slot = tmp_path / "manager" / "releases" / "0.2.5"
    (rel_slot / "src" / "labenv").mkdir(parents=True)
    (rel_slot / "src" / "labenv" / "__init__.py").write_text("", encoding="utf-8")
    _pointer(tmp_path, active_slot=str(rel_slot.resolve()))
    assert launcher.resolve_slot(tmp_path) == rel_slot.resolve()

    # External absolute path outside root must be rejected.
    outside = tmp_path.parent / f"{tmp_path.name}_outside_slot"
    (outside / "src" / "labenv").mkdir(parents=True, exist_ok=True)
    (outside / "src" / "labenv" / "__init__.py").write_text("", encoding="utf-8")
    try:
        fallback = _make_slot(tmp_path, "slot_a")
        _pointer(tmp_path, active_slot=str(outside.resolve()))
        assert launcher.resolve_slot(tmp_path) == fallback
    finally:
        import shutil

        shutil.rmtree(outside, ignore_errors=True)


def _make_manager_proposal(tmp_path: Path, version: str):
    from labenv.core.models import StagedUpdateProposal

    staged_root = tmp_path / f"staged_{version}"
    extracted = staged_root / "pkg"
    (extracted / "src" / "labenv").mkdir(parents=True)
    (extracted / "src" / "labenv" / "__init__.py").write_text(
        f'__version__ = "{version}"\n', encoding="utf-8"
    )
    return StagedUpdateProposal(
        tx_id=f"tx-{version}",
        target_type="manager",
        target_id="labenv-manager",
        current_version="0.2.0",
        new_version=version,
        release_notes=f"Release {version}",
        asset_name=f"labenv-manager-v{version}-any.zip",
        sha256_hex="0" * 64,
        sha256_verified=True,
        staged_root=staged_root,
        extracted_dir=extracted,
    )


def test_apply_manager_update_dispatches_injected_spawner_deferred(tmp_path: Path) -> None:
    import os

    from labenv.core.models import UpdateConsent

    calls: list[dict] = []

    def _recorder(**kwargs):
        calls.append(kwargs)
        return None

    broker = LabEnvBroker(data_root=tmp_path / "data", self_update_spawner=_recorder)
    proposal = _make_manager_proposal(tmp_path, "0.2.6")
    res = broker.updater.apply_staged_update(
        proposal,
        consent=UpdateConsent(tx_id=proposal.tx_id, approved=True),
        defer_manager_switch=True,
    )
    assert len(calls) == 1
    call = calls[0]
    assert call["pointer_file"] == broker.paths.manager_active_slot_json
    assert Path(call["new_slot"]) == res.active_slot
    assert res.active_slot.is_dir()
    assert call["new_version"] == "0.2.6"
    assert call["wait_pid"] == os.getpid()
    assert any("Detached self-update helper" in w for w in res.warnings)
    assert not broker.paths.manager_active_slot_json.exists()


def test_apply_manager_update_real_detached_helper_waits_for_pid(tmp_path: Path) -> None:
    import time

    from labenv.core.models import UpdateConsent

    broker = LabEnvBroker(data_root=tmp_path / "data")
    proposal = _make_manager_proposal(tmp_path, "0.2.7")

    child = subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        res = broker.updater.apply_staged_update(
            proposal,
            consent=UpdateConsent(tx_id=proposal.tx_id, approved=True),
            manager_wait_pid=child.pid,
        )
        # While child PID is still alive, pointer must NOT have been flipped yet.
        time.sleep(0.3)
        assert not broker.paths.manager_active_slot_json.exists()
    finally:
        if child.stdin:
            child.stdin.close()
        child.wait(timeout=5)

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline and not broker.paths.manager_active_slot_json.is_file():
        time.sleep(0.05)
    assert broker.paths.manager_active_slot_json.is_file()
    ptr = json.loads(broker.paths.manager_active_slot_json.read_text(encoding="utf-8"))
    assert ptr["active_version"] == "0.2.7"
    assert Path(ptr["active_slot"]) == res.active_slot.resolve()
    assert launcher.resolve_slot(broker.paths.root) == res.active_slot.resolve()



# ---------------------------------------------------------------- scanner
def _fake_venv(path: Path, *, with_python: bool, version: str = "3.12.1") -> Path:
    sub = "Scripts" if launcher._WIN else "bin"
    (path / sub).mkdir(parents=True)
    (path / "pyvenv.cfg").write_text(
        f"home = {path / 'nowhere'}\nversion = {version}\n", encoding="utf-8"
    )
    if with_python:
        (path / sub / ("python.exe" if launcher._WIN else "python")).write_text("x", encoding="utf-8")
    return path


def test_scanner_detects_broken_and_healthy_envs(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    _fake_venv(proj / ".venv", with_python=False)
    healthy = _fake_venv(tmp_path / "other" / "venv", with_python=True)
    (tmp_path / "node_modules" / "x" / ".venv").mkdir(parents=True)
    (tmp_path / "node_modules" / "x" / ".venv" / "pyvenv.cfg").write_text("", encoding="utf-8")

    found = scanner.scan_environments([tmp_path])
    by_path = {Path(e.path): e for e in found}
    assert set(by_path) == {proj / ".venv", healthy}
    broken = by_path[proj / ".venv"]
    assert broken.broken and "interpreter_missing" in (broken.reason or "")
    assert broken.python_version == "3.12.1"
    assert broken.disk_bytes > 0
    assert broken.suggested_env_id == "proj"
    # The healthy one is flagged only for its missing base python, not the interpreter.
    assert "interpreter_missing" not in (by_path[healthy].reason or "")


def test_scanner_flags_manager_runtime_as_not_isolated() -> None:
    env = scanner.inspect_venv(Path(sys.prefix), with_size=False)
    assert env.isolated_from_manager is False


def test_cli_env_scan_json(tmp_path: Path) -> None:
    _fake_venv(tmp_path / "a" / ".venv", with_python=False)
    res = subprocess.run(
        [sys.executable, "-m", "labenv.cli", "--data-dir", str(tmp_path / "d"), "--json",
         "env", "scan", str(tmp_path / "a")],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    assert len(data) == 1 and data[0]["broken"] is True


# ---------------------------------------------------------------- doctor
def test_doctor_masks_tokens_in_json_and_text(tmp_path: Path) -> None:
    secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    broker = LabEnvBroker(data_root=tmp_path / "data")
    report = doctor.collect_report(broker, extra={"note": f"token={secret}"})
    assert report["registry"]["journal_mode"].lower() == "wal"
    assert report["slots"]["pointer_present"] is False
    for rendered in (doctor.render_json(report), doctor.render_text(report)):
        assert secret not in rendered
    dest = doctor.export_report(report, tmp_path / "out" / "diag.json")
    text = dest.read_text(encoding="utf-8")
    assert secret not in text and "[REDACTED]" in text
    assert json.loads(text)["labenv_version"]


def test_doctor_reports_broken_registered_env(tmp_path: Path) -> None:
    broker = LabEnvBroker(data_root=tmp_path / "data")
    venv = _fake_venv(tmp_path / "ext" / ".venv", with_python=False)
    broker.registry.register_environment(
        env_id="ghost-env",
        venv_path=venv,
        python_version="3.12.1",
        display_name="ghost",
        is_managed=False,
        enforce_self_isolation=False,
    )
    report = doctor.collect_report(broker)
    assert report["broken_environments"] == ["ghost-env"]


# ---------------------------------------------------------------- offline mode
class _BoomGithub:
    def fetch_latest_release(self, *a, **k):
        raise AssertionError("GitHub must not be contacted in offline mode")

    def download_asset(self, *a, **k):
        raise AssertionError("GitHub must not be contacted in offline mode")


def test_offline_mode_skips_github_and_passes_uv_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broker = LabEnvBroker(data_root=tmp_path / "data", github_client=_BoomGithub())
    broker.set_offline_mode(True, persist=True)
    res = broker.updater.check_update("manager", "labenv-manager", github_repo="my-lab/labenv")
    assert res.status == "offline"

    seen: list[list[str]] = []

    def _fake_run(cmd, **kwargs):
        seen.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="uv 0.0\n", stderr="")

    monkeypatch.setattr("labenv.core.uv_engine.subprocess.run", _fake_run)
    broker.uv.version()
    assert seen[-1][1] == "--offline"
    broker.set_offline_mode(False)
    broker.uv.version()
    assert "--offline" not in seen[-1]

    # Persisted and reloaded.
    broker.set_offline_mode(True, persist=True)
    assert LabEnvBroker(data_root=tmp_path / "data").settings.offline_mode is True


def test_cli_offline_flag_is_accepted(tmp_path: Path) -> None:
    res = subprocess.run(
        [sys.executable, "-m", "labenv.cli", "--data-dir", str(tmp_path / "d"), "--offline",
         "--json", "env", "list"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == []


# ---------------------------------------------------------------- installers (static)
def test_install_cmd_static_contract() -> None:
    raw = (INSTALLERS / "install.cmd").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "BOM is forbidden"
    assert raw.isascii()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b""), "must be pure CRLF"
    lines = raw.decode("ascii").split("\r\n")
    assert lines[0].lower() == "@echo off"
    assert lines[1].lower().startswith("chcp 65001")
    text = raw.decode("ascii")
    for needle in (
        "FolderBrowserDialog",
        "-STA",
        "!PS_CMD!",
        "LABENV_INSTALL_VERSION",
        "checksums.txt",
        "uninstall.cmd",
        "UV_PYTHON_INSTALL_DIR",
        "manager_active_slot.json",
        "uv_binary_path",
        "chcp 65001",
        "~dp0..",
        "PYTHONUTF8=1",
    ):
        assert needle in text, needle
    # Embedded uninstaller must itself start with @echo off, chcp 65001, and read manifest as UTF-8.
    body = [l[6:] for l in lines if l.startswith("::UN::")]
    assert body[0].lower() == "@echo off" and body[1].lower().startswith("chcp 65001")
    assert "-Encoding UTF8" in "\n".join(body)
    # No stray '!' outside !VAR! pairs in EnableDelayedExpansion batch lines (e.g. Python '!=').
    for lineno, line in enumerate(lines, 1):
        if line.startswith(("::UN::", "::WIZ::", "rem ")):
            continue
        stripped = re.sub(r"![A-Za-z_][A-Za-z0-9_:~,=-]*!", "", line)
        assert "!" not in stripped, f"install.cmd:{lineno} has stray '!': {line}"


def test_uv_resolution_tools_uv_priority_non_ascii_and_error_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "")
    monkeypatch.delenv("LABENV_UV_BIN", raising=False)
    monkeypatch.setattr("labenv.core.uv_engine.shutil.which", lambda _name: None)

    exe_name = "uv.exe" if sys.platform == "win32" else "uv"
    data_root = tmp_path / "使用者_測試" / "LabEnv"

    # 1. Missing everywhere -> error lists BOTH tools/uv and bin candidate paths.
    with pytest.raises(UvEngineError) as exc_info:
        LabEnvBroker(data_root=data_root)
    err_msg = str(exc_info.value)
    assert str(data_root / "tools" / "uv" / exe_name) in err_msg
    assert str(data_root / "bin" / exe_name) in err_msg

    def _make_stub(path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n", encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        return path

    # 2. bin/uv works when tools/uv is absent.
    bin_uv = _make_stub(data_root / "bin" / exe_name)
    assert LabEnvBroker(data_root=data_root).uv.uv_binary == bin_uv.resolve()

    # 3. tools/uv takes precedence over bin/uv (and standalone UvEngine infers tools/uv).
    tools_uv = _make_stub(data_root / "tools" / "uv" / exe_name)
    assert LabEnvBroker(data_root=data_root).uv.uv_binary == tools_uv.resolve()
    assert UvEngine(managed_bin_dir=data_root / "bin").uv_binary == tools_uv.resolve()

    # 4. LABENV_UV_BIN overrides tools/uv.
    env_uv = _make_stub(tmp_path / "env_uv" / exe_name)
    monkeypatch.setenv("LABENV_UV_BIN", str(env_uv))
    assert LabEnvBroker(data_root=data_root).uv.uv_binary == env_uv.resolve()

    # 5. settings.uv_binary_path overrides LABENV_UV_BIN.
    cfg_uv = _make_stub(tmp_path / "cfg_uv" / exe_name)
    s = Settings(uv_binary_path=str(cfg_uv))
    s.save(data_root / "settings.json")
    assert LabEnvBroker(data_root=data_root).uv.uv_binary == cfg_uv.resolve()

    # 6. Explicit uv_binary argument overrides settings.uv_binary_path.
    arg_uv = _make_stub(tmp_path / "arg_uv" / exe_name)
    assert LabEnvBroker(data_root=data_root, uv_binary=arg_uv).uv.uv_binary == arg_uv.resolve()


def test_install_cmd_and_sh_have_no_local_paths_or_emoji() -> None:
    for name in ("install.cmd", "install.sh"):
        text = (INSTALLERS / name).read_text(encoding="utf-8")
        assert "/home/" not in text
        assert not re.search("[\U0001F300-\U0001FAFF\u2600-\u27BF]", text)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX bash syntax check runs on Linux/macOS and in CI Git Bash step",
)
def test_install_sh_syntax() -> None:
    res = subprocess.run(["bash", "-n", str(INSTALLERS / "install.sh")], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX installer smoke test")
def test_install_sh_offline_smoke(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    res = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(dist)], cwd=ROOT, capture_output=True, text=True
    )
    assert res.returncode == 0, res.stderr
    wheel = next(dist.glob("labenv-*.whl"))
    inst = tmp_path / "inst 測試"
    res = subprocess.run(
        ["bash", str(INSTALLERS / "install.sh"), "--yes", "--cli", "--offline", "--no-path",
         "--lang", "ja", "--dir", str(inst), "--wheel", str(wheel)],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    settings = json.loads((inst / "settings.json").read_text(encoding="utf-8"))
    assert settings["language"] == "ja"
    res2 = subprocess.run(
        ["bash", str(INSTALLERS / "install.sh"), "--yes", "--cli", "--offline", "--no-path",
         "--lang", "fr", "--dir", str(inst), "--wheel", str(wheel)],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert res2.returncode == 0, res2.stdout + res2.stderr
    settings2 = json.loads((inst / "settings.json").read_text(encoding="utf-8"))
    assert settings2["language"] == "ja"
    ptr = json.loads((inst / "manager_active_slot.json").read_text(encoding="utf-8"))
    assert ptr["active_slot"] == "slot_a"
    out = subprocess.run([str(inst / "bin" / "labenv"), "--version"], capture_output=True, text=True)
    assert out.returncode == 0 and "labenv" in out.stdout

    # Clean-PC guard: place uv ONLY in <inst>/tools/uv/uv and strip uv from PATH.
    sys_uv = shutil.which("uv")
    assert sys_uv is not None
    bundled_uv = inst / "tools" / "uv" / "uv"
    bundled_uv.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(sys_uv, bundled_uv)
    bundled_uv.chmod(bundled_uv.stat().st_mode | stat.S_IEXEC)

    clean_env = dict(os.environ)
    clean_env.pop("LABENV_UV_BIN", None)
    clean_env["PATH"] = os.pathsep.join(
        p for p in clean_env.get("PATH", "").split(os.pathsep) if p and not (Path(p) / "uv").is_file()
    )
    assert shutil.which("uv", path=clean_env["PATH"]) is None

    doc = subprocess.run(
        [str(inst / "bin" / "labenv"), "--json", "doctor"],
        env=clean_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert doc.returncode == 0, doc.stdout + doc.stderr
    rep = json.loads(doc.stdout)
    assert rep["uv"]["binary"] == str(bundled_uv.resolve())
    assert str(rep["uv"]["version"]).startswith("uv ")

    # Re-run install.sh with only tools/uv/uv visible: seeds uv_binary_path without overwriting language.
    res3 = subprocess.run(
        ["bash", str(INSTALLERS / "install.sh"), "--yes", "--cli", "--offline", "--no-path",
         "--lang", "fr", "--dir", str(inst), "--wheel", str(wheel)],
        env=clean_env,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert res3.returncode == 0, res3.stdout + res3.stderr
    settings3 = json.loads((inst / "settings.json").read_text(encoding="utf-8"))
    assert settings3["language"] == "ja"
    assert settings3["uv_binary_path"] == str(bundled_uv.resolve())

    # Pointer lost -> still launches (fallback).
    (inst / "manager_active_slot.json").unlink()
    out = subprocess.run([str(inst / "bin" / "labenv"), "--version"], env=clean_env, capture_output=True, text=True)
    assert out.returncode == 0
    # Uninstall, keeping data, then purge.
    keep = subprocess.run(["bash", str(inst / "uninstall.sh")], input="y\n", capture_output=True, text=True)
    assert keep.returncode == 0 and inst.exists() and not (inst / "slots").exists()


# ---------------------------------------------------------------- uv dry-run compat
def test_parse_uv_dry_run_text_all_change_types() -> None:
    sample = (
        "\x1b[2mResolved 5 packages in 42ms\x1b[0m\n"
        "Would uninstall 2 packages\n"
        "Would install 3 packages\n"
        " + pillow==10.4.0\n"
        " + local-pkg==0.2.0 (from file:///tmp/local_pkg)\n"
        " - obsolete-lib==1.0.0\n"
        " - requests==2.31.0\n"
        " + requests==2.32.3\n"
        " - numpy==2.1.0\n"
        " + numpy==1.26.4\n"
        " ~ httpx==0.27.0 -> 0.28.1\n"
    )
    changes = {c.normalized_name: c for c in parse_uv_dry_run_text(sample)}
    assert changes["pillow"].action == "added"
    assert changes["pillow"].new_version == "10.4.0"
    assert changes["local-pkg"].action == "added"
    assert changes["local-pkg"].new_version == "0.2.0"
    assert changes["obsolete-lib"].action == "removed"
    assert changes["obsolete-lib"].old_version == "1.0.0"
    assert changes["requests"].action == "upgraded"
    assert (changes["requests"].old_version, changes["requests"].new_version) == ("2.31.0", "2.32.3")
    assert changes["numpy"].action == "downgraded"
    assert (changes["numpy"].old_version, changes["numpy"].new_version) == ("2.1.0", "1.26.4")
    assert changes["httpx"].action == "upgraded"
    assert (changes["httpx"].old_version, changes["httpx"].new_version) == ("0.27.0", "0.28.1")

    assert parse_uv_dry_run_text("Audited 5 packages in 2ms\n") == ()


def test_dry_run_install_falls_back_from_output_format_and_caches_capability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_uv = tmp_path / "uv"
    fake_uv.write_text("", encoding="utf-8")
    engine = UvEngine(uv_binary=fake_uv)
    calls: list[list[str]] = []

    def _fake_run_uv(args: list[str], *, check: bool = True):
        calls.append(list(args))
        if "--output-format" in args:
            return subprocess.CompletedProcess(
                args=args,
                returncode=2,
                stdout="",
                stderr=(
                    "error: unexpected argument '--output-format' found\n"
                    "Usage: uv.exe pip install --python <PYTHON> --dry-run <PACKAGE>\n"
                ),
            )
        return subprocess.CompletedProcess(
            args=args,
            returncode=0,
            stdout="",
            stderr="Would install 1 package\n + pillow==10.4.0\n",
        )

    monkeypatch.setattr(engine, "_run_uv", _fake_run_uv)
    claims = [
        RequirementClaim(
            env_id="e1",
            owner_type="app",
            owner_id="paint-v4",
            normalized_name="pillow",
            specifier="pillow>=10.0",
            source="pep723",
        )
    ]

    plan1 = engine.dry_run_install(
        env_id="e1", python_path=tmp_path / "python", joint_claims=claims
    )
    assert engine._supports_dry_run_json is False
    assert len(calls) == 2
    assert "--output-format" in calls[0]
    assert "--output-format" not in calls[1]
    assert len(plan1.changes) == 1
    assert plan1.changes[0].normalized_name == "pillow"
    assert plan1.changes[0].action == "added"
    assert plan1.changes[0].new_version == "10.4.0"

    # Second call skips --output-format directly (no wasted failing attempt)
    plan2 = engine.dry_run_install(
        env_id="e1", python_path=tmp_path / "python", joint_claims=claims
    )
    assert len(calls) == 3
    assert "--output-format" not in calls[2]
    assert plan2.changes[0].normalized_name == "pillow"


def test_dry_run_install_cli_usage_error_raises_uv_engine_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_uv = tmp_path / "uv"
    fake_uv.write_text("", encoding="utf-8")
    engine = UvEngine(uv_binary=fake_uv)

    def _fake_run_uv(args: list[str], *, check: bool = True):
        return subprocess.CompletedProcess(
            args=args,
            returncode=2,
            stdout="",
            stderr="error: unexpected argument '--bogus-flag' found\n",
        )

    monkeypatch.setattr(engine, "_run_uv", _fake_run_uv)
    claims = [
        RequirementClaim(
            env_id="e1",
            owner_type="app",
            owner_id="paint-v4",
            normalized_name="pillow",
            specifier="pillow>=10.0",
            source="pep723",
        )
    ]
    with pytest.raises(UvEngineError) as exc_info:
        engine.dry_run_install(
            env_id="e1",
            python_path=tmp_path / "python",
            joint_claims=claims,
            extra_args=["--bogus-flag"],
        )
    assert not isinstance(exc_info.value, DependencyConflictError)
    assert "--bogus-flag" in str(exc_info.value)


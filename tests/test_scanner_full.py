"""Comprehensive tests for PATH-independent full-machine scanner engine (zero Qt)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from labenv.core import scanner
from labenv.core.process_runner import CancellationToken


def _write_dist_info(sp: Path, name: str, version: str) -> Path:
    dist = sp / f"{name.replace('-', '_')}-{version}.dist-info"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
        encoding="utf-8",
    )
    return dist


def _write_egg_info_file(sp: Path, name: str, version: str) -> Path:
    sp.mkdir(parents=True, exist_ok=True)
    egg = sp / f"{name.replace('-', '_')}-{version}-py3.12.egg-info"
    egg.write_text(
        f"Metadata-Version: 1.0\nName: {name}\nVersion: {version}\n",
        encoding="utf-8",
    )
    return egg


def test_scanner_module_imports_zero_qt() -> None:
    code = (
        "import sys, labenv.core.scanner\n"
        "bad = [m for m in sys.modules if m.startswith(('PySide6', 'PyQt6', 'shiboken6'))]\n"
        "assert not bad, bad\n"
        "print('ZERO_QT_SCANNER_OK')\n"
    )
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert "ZERO_QT_SCANNER_OK" in res.stdout


def test_direct_metadata_parser_reads_broken_venv_without_subprocess(tmp_path: Path) -> None:
    broken_venv = tmp_path / "broken-lab" / ".venv"
    broken_venv.mkdir(parents=True)
    (broken_venv / "pyvenv.cfg").write_text(
        "home = /does/not/exist\nversion = 3.12.7\n", encoding="utf-8"
    )
    sp = broken_venv / "lib" / "python3.12" / "site-packages"
    _write_dist_info(sp, "numpy", "2.1.3")
    _write_dist_info(sp, "scipy", "1.14.1")
    _write_egg_info_file(sp, "legacy-tool", "0.4.2")
    # Corrupt entry must be skipped safely without crashing.
    bad = sp / "corrupt-1.0.dist-info"
    bad.mkdir()
    (bad / "METADATA").write_bytes(b"\xff\xfe\x00\x01")

    env = scanner.inspect_venv(broken_venv, with_size=False)
    assert env.kind == "venv"
    assert env.broken is True
    assert str(sp) in env.site_packages

    # Calling deep_list_packages with broker=None proves ZERO subprocesses are used.
    pkgs = scanner.deep_list_packages(None, env)
    by_name = {p["name"]: p["version"] for p in pkgs}
    assert by_name["numpy"] == "2.1.3"
    assert by_name["scipy"] == "1.14.1"
    assert by_name["legacy-tool"] == "0.4.2"


def test_discover_windows_system_pythons_pep514_fixed_and_user_site_without_path(
    tmp_path: Path,
) -> None:
    reg_dir = tmp_path / "reg_py312"
    reg_dir.mkdir()
    reg_exe = reg_dir / "python.exe"
    reg_exe.write_text("", encoding="utf-8")
    _write_dist_info(reg_dir / "Lib" / "site-packages", "requests", "2.32.0")

    local_app = tmp_path / "Local"
    roaming_app = tmp_path / "Roaming"
    fixed_py = local_app / "Programs" / "Python" / "Python313"
    fixed_py.mkdir(parents=True)
    (fixed_py / "python.exe").write_text("", encoding="utf-8")
    user_sp = roaming_app / "Python" / "Python312" / "site-packages"
    _write_dist_info(user_sp, "pytest", "8.3.0")

    uv_py = local_app / "uv" / "python" / "cpython-3.12.8-windows-x86_64"
    uv_py.mkdir(parents=True)
    (uv_py / "python.exe").write_text("", encoding="utf-8")

    fake_env = {
        "PATH": "",
        "LOCALAPPDATA": str(local_app),
        "APPDATA": str(roaming_app),
        "SystemDrive": str(tmp_path / "no_drive"),
    }

    def _fake_winreg():
        return [
            {
                "company": "PythonCore",
                "tag": "3.12",
                "install_path": str(reg_dir),
                "executable_path": str(reg_exe),
                "version": "3.12.8",
                "display_name": "Python 3.12",
            }
        ]

    items = scanner.discover_system_pythons(
        is_windows=True,
        env=fake_env,
        home=tmp_path,
        winreg_reader=_fake_winreg,
    )
    sources = {i.source for i in items}
    assert {"winreg_pep514", "fixed_path", "user_site"} <= sources
    assert all(i.kind == "system_python" for i in items)

    user_entry = next(i for i in items if i.source == "user_site")
    assert scanner.list_packages_direct(user_entry) == [
        {"name": "pytest", "version": "8.3.0", "scope": "user_site"}
    ]


def test_discover_posix_system_pythons_without_path(tmp_path: Path) -> None:
    bin_dir = tmp_path / "usr" / "bin"
    bin_dir.mkdir(parents=True)
    py312 = bin_dir / "python3.12"
    py312.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(py312, 0o755)
    # Symlink pointing to same binary must deduplicate.
    py3 = bin_dir / "python3"
    py3.symlink_to(py312)

    uv_py = tmp_path / ".local" / "share" / "uv" / "python" / "cpython-3.12.5-linux"
    (uv_py / "bin").mkdir(parents=True)
    uv_exe = uv_py / "bin" / "python3"
    uv_exe.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(uv_exe, 0o755)

    pyenv_py = tmp_path / ".pyenv" / "versions" / "3.11.9"
    (pyenv_py / "bin").mkdir(parents=True)
    pyenv_exe = pyenv_py / "bin" / "python3"
    pyenv_exe.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(pyenv_exe, 0o755)

    user_sp = tmp_path / ".local" / "lib" / "python3.12" / "site-packages"
    _write_dist_info(user_sp, "black", "24.10.0")

    items = scanner.discover_system_pythons(
        is_windows=False,
        env={"PATH": ""},
        home=tmp_path,
        posix_roots=[bin_dir],
    )
    exes = [i.executable for i in items if i.executable]
    assert exes.count(str(py312.resolve())) == 1
    assert str(uv_exe.resolve()) in exes
    assert str(pyenv_exe.resolve()) in exes
    assert any(i.source == "user_site" for i in items)


def test_discover_pipx_and_uv_tools(tmp_path: Path) -> None:
    # pipx tool
    pipx_tool = tmp_path / ".local" / "pipx" / "venvs" / "ruff"
    (pipx_tool / "bin").mkdir(parents=True)
    (pipx_tool / "pyvenv.cfg").write_text("version = 3.12.4\n", encoding="utf-8")
    (pipx_tool / "bin" / "python").write_text("", encoding="utf-8")
    (pipx_tool / "pipx_metadata.json").write_text(
        json.dumps({"main_package": {"package": "ruff", "package_version": "0.8.2"}}),
        encoding="utf-8",
    )

    # uv tool
    uv_tool = tmp_path / ".local" / "share" / "uv" / "tools" / "httpie"
    (uv_tool / "bin").mkdir(parents=True)
    (uv_tool / "pyvenv.cfg").write_text("version = 3.12.6\n", encoding="utf-8")
    (uv_tool / "bin" / "python").write_text("", encoding="utf-8")
    (uv_tool / "uv-receipt.toml").write_text('[tool]\nname = "httpie"\n', encoding="utf-8")
    _write_dist_info(uv_tool / "lib" / "python3.12" / "site-packages", "httpie", "3.2.4")

    tools = scanner.discover_cli_tools(is_windows=False, env={"XDG_DATA_HOME": str(tmp_path / ".local" / "share")}, home=tmp_path)
    by_kind = {t.kind: t for t in tools}
    assert by_kind["pipx_tool"].tool_name == "ruff"
    assert by_kind["pipx_tool"].tool_version == "0.8.2"
    assert by_kind["pipx_tool"].source == "pipx"
    assert by_kind["pipx_tool"].can_adopt is False
    assert by_kind["uv_tool"].tool_name == "httpie"
    assert by_kind["uv_tool"].tool_version == "3.2.4"
    assert by_kind["uv_tool"].source == "uv_tool"


def test_conda_detection_hit_and_stop_and_skip_pruning(tmp_path: Path) -> None:
    # Conda env with a nested fake venv inside -> must hit-and-stop at conda env.
    conda_env = tmp_path / "miniforge" / "my-conda"
    (conda_env / "conda-meta").mkdir(parents=True)
    (conda_env / "conda-meta" / "python-3.11.10-h123.json").write_text("{}", encoding="utf-8")
    (conda_env / "bin").mkdir(parents=True)
    (conda_env / "bin" / "python").write_text("", encoding="utf-8")
    _write_dist_info(conda_env / "lib" / "python3.11" / "site-packages", "pandas", "2.2.3")
    nested = conda_env / "nested" / ".venv"
    nested.mkdir(parents=True)
    (nested / "pyvenv.cfg").write_text("", encoding="utf-8")

    # Skip-list directories must never be descended into.
    for skip_rel in (
        "Windows/System32/.venv",
        "WinSxS/pkg/.venv",
        "$Recycle.Bin/x/.venv",
        "node_modules/pkg/.venv",
        ".git/hooks/.venv",
        "AppData/Local/Temp/tmp1/.venv",
    ):
        d = tmp_path / skip_rel
        d.mkdir(parents=True)
        (d / "pyvenv.cfg").write_text("", encoding="utf-8")

    found = scanner.scan_environments([tmp_path], max_depth=8, with_size=False)
    assert len(found) == 1
    assert found[0].kind == "conda"
    assert found[0].python_version == "3.11.10"
    assert scanner.list_packages_direct(found[0]) == [
        {"name": "pandas", "version": "2.2.3", "scope": "global"}
    ]


def test_windows_cloud_and_offline_attribute_mask() -> None:
    assert scanner.has_cloud_or_offline_attributes(scanner.FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS)
    assert scanner.has_cloud_or_offline_attributes(scanner.FILE_ATTRIBUTE_RECALL_ON_OPEN)
    assert scanner.has_cloud_or_offline_attributes(scanner.FILE_ATTRIBUTE_OFFLINE)
    assert scanner.has_cloud_or_offline_attributes(scanner.FILE_ATTRIBUTE_REPARSE_POINT)
    # Normal file/directory attributes must NOT be skipped.
    assert not scanner.has_cloud_or_offline_attributes(0x00000010)  # DIRECTORY
    assert not scanner.has_cloud_or_offline_attributes(0x00000020)  # ARCHIVE


def test_streaming_callbacks_and_cancellation_keep_partial_results(tmp_path: Path) -> None:
    for idx in range(5):
        v = tmp_path / f"proj-{idx}" / ".venv"
        v.mkdir(parents=True)
        (v / "pyvenv.cfg").write_text("version = 3.12.0\n", encoding="utf-8")

    token = CancellationToken()
    streamed: list[scanner.ScannedEnv] = []
    progress_seen: list[str] = []

    def _on_found(item: scanner.ScannedEnv) -> None:
        streamed.append(item)
        if len(streamed) >= 2:
            token.cancel()

    results = scanner.scan_environments(
        [tmp_path],
        with_size=False,
        cancel_token=token,
        on_progress=progress_seen.append,
        on_found=_on_found,
    )
    assert token.is_cancelled is True
    assert len(streamed) == 2
    assert len(results) == 2
    assert len(progress_seen) >= 1


def test_cli_scan_help_and_json_fields(tmp_path: Path) -> None:
    help_res = subprocess.run(
        [sys.executable, "-m", "labenv.cli", "env", "scan", "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert help_res.returncode == 0
    for flag in ("--full", "--include-system", "--include-tools"):
        assert flag in help_res.stdout

    v = tmp_path / "demo" / ".venv"
    v.mkdir(parents=True)
    (v / "pyvenv.cfg").write_text("version = 3.12.3\n", encoding="utf-8")

    res = subprocess.run(
        [
            sys.executable,
            "-m",
            "labenv.cli",
            "--data-dir",
            str(tmp_path / "data"),
            "--json",
            "env",
            "scan",
            str(tmp_path / "demo"),
            "--no-size",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert res.returncode == 0, res.stderr
    payload = json.loads(res.stdout)
    assert len(payload) == 1
    assert payload[0]["kind"] == "venv"
    assert payload[0]["source"] == "disk"
    assert payload[0]["broken"] is True
    assert "site_packages" in payload[0]


def test_deep_list_packages_system_python_merges_global_and_user_site(
    tmp_path: Path, monkeypatch
) -> None:
    # _dedup_key must work when is_windows is omitted.
    assert scanner._dedup_key(tmp_path)

    sys_root = tmp_path / "sys_py312"
    if sys.platform == "win32":
        py_exe = sys_root / "python.exe"
        global_sp = sys_root / "Lib" / "site-packages"
        roaming = tmp_path / "Roaming"
        user_sp = roaming / "Python" / "Python312" / "site-packages"
        monkeypatch.setenv("APPDATA", str(roaming))
    else:
        py_exe = sys_root / "bin" / "python3.12"
        global_sp = sys_root / "lib" / "python3.12" / "site-packages"
        fake_home = tmp_path / "home"
        user_sp = fake_home / ".local" / "lib" / "python3.12" / "site-packages"
        monkeypatch.setenv("HOME", str(fake_home))
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    py_exe.parent.mkdir(parents=True, exist_ok=True)
    py_exe.write_text("", encoding="utf-8")
    _write_dist_info(global_sp, "numpy", "2.1.0")
    _write_dist_info(user_sp, "black", "24.10.0")

    sys_env = scanner.ScannedEnv(
        path=str(sys_root),
        python_version="3.12.8",
        disk_bytes=0,
        broken=False,
        kind="system_python",
        source="fixed_path",
        executable=str(py_exe),
        site_packages=(str(global_sp),),
    )

    # Calling with broker=None verifies direct metadata path end-to-end without subprocesses.
    pkgs = scanner.deep_list_packages(None, sys_env)
    by_pair = {(p["name"], p["scope"]): p["version"] for p in pkgs}
    assert by_pair[("numpy", "global")] == "2.1.0"
    assert by_pair[("black", "user_site")] == "24.10.0"


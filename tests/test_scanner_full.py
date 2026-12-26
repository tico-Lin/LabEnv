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


def test_full_scan_phase_order_system_and_tools_before_quick_and_deep(
    tmp_path: Path, monkeypatch
) -> None:
    drive = tmp_path / "drive_c"
    quick_dir = drive / "quick_projects"
    quick_venv = quick_dir / "app" / ".venv"
    quick_venv.mkdir(parents=True)
    (quick_venv / "pyvenv.cfg").write_text("version = 3.12.0\n", encoding="utf-8")

    deep_venv = drive / "other" / "deep" / ".venv"
    deep_venv.mkdir(parents=True)
    (deep_venv / "pyvenv.cfg").write_text("version = 3.12.1\n", encoding="utf-8")

    # Depth 6 from drive_c should be found by default; depth 7 should be skipped by default.
    d6 = drive / "l1" / "l2" / "l3" / "l4" / "l5" / ".venv"
    d6.mkdir(parents=True)
    (d6 / "pyvenv.cfg").write_text("version = 3.12.6\n", encoding="utf-8")

    d7 = drive / "m1" / "m2" / "m3" / "m4" / "m5" / "m6" / ".venv"
    d7.mkdir(parents=True)
    (d7 / "pyvenv.cfg").write_text("version = 3.12.7\n", encoding="utf-8")

    fake_sys = scanner.ScannedEnv(
        path=str(tmp_path / "sys_py"),
        python_version="3.12.8",
        disk_bytes=0,
        broken=False,
        kind="system_python",
        source="fixed_path",
        executable=str(tmp_path / "sys_py" / "python"),
    )
    fake_tool = scanner.ScannedEnv(
        path=str(tmp_path / "uv_ruff"),
        python_version="3.12.8",
        disk_bytes=0,
        broken=False,
        kind="uv_tool",
        source="uv_tool",
        tool_name="ruff",
        tool_version="0.9.0",
    )

    monkeypatch.setattr(scanner, "discover_system_pythons", lambda **_kw: [fake_sys])
    monkeypatch.setattr(scanner, "discover_cli_tools", lambda **_kw: [fake_tool])
    monkeypatch.setattr(scanner, "get_fixed_drives", lambda **_kw: [drive])
    monkeypatch.setattr(scanner, "quick_scan_roots", lambda **_kw: [quick_dir])

    emitted: list[scanner.ScannedEnv] = []
    results = scanner.scan_environments(
        None,
        mode="full",
        with_size=False,
        include_system=True,
        include_tools=True,
        on_found=emitted.append,
    )

    order = [(e.kind, e.source) for e in emitted]
    assert order[0] == ("system_python", "fixed_path")
    assert order[1] == ("uv_tool", "uv_tool")
    assert order[2] == ("venv", "quick_scan")
    full_indices = [i for i, pair in enumerate(order) if pair == ("venv", "full_scan")]
    assert full_indices and min(full_indices) > 2

    found_paths = {Path(e.path) for e in results if e.kind == "venv"}
    assert quick_venv in found_paths
    assert deep_venv in found_paths
    assert d6 in found_paths
    assert d7 not in found_paths
    # Phase 2 quick root must not be duplicated in Phase 3.
    assert [Path(e.path) for e in emitted].count(quick_venv) == 1

    # Explicit max_depth=7 overrides the default full-scan depth of 6.
    deeper = scanner.scan_environments(None, mode="full", max_depth=7, with_size=False)
    assert d7 in {Path(e.path) for e in deeper}


def test_single_scandir_hit_and_stop_without_descending(tmp_path: Path, monkeypatch) -> None:
    venv_dir = tmp_path / "proj" / ".venv"
    nested_venv = venv_dir / "nested" / ".venv"
    nested_venv.mkdir(parents=True)
    (venv_dir / "pyvenv.cfg").write_text("version = 3.12.0\n", encoding="utf-8")
    (nested_venv / "pyvenv.cfg").write_text("version = 3.12.0\n", encoding="utf-8")

    conda_dir = tmp_path / "condas" / "bio"
    (conda_dir / "conda-meta").mkdir(parents=True)
    nested_conda = conda_dir / "sub" / ".venv"
    nested_conda.mkdir(parents=True)
    (nested_conda / "pyvenv.cfg").write_text("version = 3.11.0\n", encoding="utf-8")

    scandir_counts: dict[str, int] = {}
    orig_scandir = os.scandir

    def _counting_scandir(path):
        key = str(Path(path))
        scandir_counts[key] = scandir_counts.get(key, 0) + 1
        return orig_scandir(path)

    monkeypatch.setattr(os, "scandir", _counting_scandir)

    found = scanner.scan_environments([tmp_path], max_depth=8, with_size=False)
    found_paths = {Path(e.path) for e in found}
    assert found_paths == {venv_dir, conda_dir}
    assert scandir_counts.get(str(venv_dir)) == 1
    assert scandir_counts.get(str(conda_dir)) == 1
    assert str(venv_dir / "nested") not in scandir_counts
    assert str(conda_dir / "sub") not in scandir_counts


def test_full_scan_parallel_execution_and_cancellation_thread_safety(
    tmp_path: Path, monkeypatch
) -> None:
    drive = tmp_path / "drive_p"
    expected_envs: set[Path] = set()
    for i in range(12):
        for j in range(2):
            v = drive / f"branch-{i:02d}" / f"proj-{j}" / ".venv"
            v.mkdir(parents=True)
            (v / "pyvenv.cfg").write_text("version = 3.12.0\n", encoding="utf-8")
            expected_envs.add(v)

    monkeypatch.setattr(scanner, "get_fixed_drives", lambda **_kw: [drive])
    monkeypatch.setattr(scanner, "quick_scan_roots", lambda **_kw: [])

    # Full parallel sweep finds all 24 environments uniquely.
    streamed_all: list[scanner.ScannedEnv] = []
    results_all = scanner.scan_environments(
        None,
        mode="full",
        with_size=False,
        on_found=streamed_all.append,
    )
    assert len(results_all) == 24
    assert len(streamed_all) == 24
    assert {Path(e.path) for e in results_all} == expected_envs

    # Mid-scan cancellation stays thread-safe and keeps consistent partial results.
    token = CancellationToken()
    streamed_partial: list[scanner.ScannedEnv] = []

    def _cancel_at_five(item: scanner.ScannedEnv) -> None:
        streamed_partial.append(item)
        if len(streamed_partial) >= 5:
            token.cancel()

    results_partial = scanner.scan_environments(
        None,
        mode="full",
        with_size=False,
        cancel_token=token,
        on_found=_cancel_at_five,
    )
    assert token.is_cancelled is True
    assert len(streamed_partial) == len(results_partial)
    assert 5 <= len(results_partial) < 24


def test_custom_scan_inside_appdata_and_program_files_not_pruned(tmp_path: Path) -> None:
    appdata_root = tmp_path / "AppData"
    appdata_proj_venv = appdata_root / "Roaming" / "MyTool" / ".venv"
    appdata_proj_venv.mkdir(parents=True)
    (appdata_proj_venv / "pyvenv.cfg").write_text("version = 3.12.0\n", encoding="utf-8")

    appdata_temp_venv = appdata_root / "Local" / "Temp" / "scratch" / ".venv"
    appdata_temp_venv.mkdir(parents=True)
    (appdata_temp_venv / "pyvenv.cfg").write_text("version = 3.12.0\n", encoding="utf-8")

    pf_root = tmp_path / "Program Files"
    pf_venv = pf_root / "LabSuite" / ".venv"
    pf_venv.mkdir(parents=True)
    (pf_venv / "pyvenv.cfg").write_text("version = 3.12.0\n", encoding="utf-8")

    # Custom scan starting directly at AppData finds app venv while pruning Temp.
    res_appdata = scanner.scan_environments([appdata_root], mode="custom", with_size=False)
    assert {Path(e.path) for e in res_appdata} == {appdata_proj_venv}

    # Custom scan starting inside Program Files finds venv without pruning ancestor.
    res_pf = scanner.scan_environments([pf_root / "LabSuite"], mode="custom", with_size=False)
    assert {Path(e.path) for e in res_pf} == {pf_venv}

    # Scanning the parent directory (tmp_path) still prunes AppData and Program Files.
    res_parent = scanner.scan_environments([tmp_path], mode="custom", with_size=False)
    assert res_parent == []



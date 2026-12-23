"""End-to-end integration tests with real `uv` using deterministic local wheel fixtures.

Covers:
1. Centralized isolated venv creation physically distinct from LabEnv's runtime.
2. Zero-modification Tier-1 single-file script execution from an unrelated CWD with CJK
   and spaces, with zero `.venv` in the script folder and polluted host env variables.
3. Unregistered path execution blocking (ConsentRequiredError).
4. Mandatory dependency transfer for both micro-apps and extensions.
5. Joint-claim PubGrub conflict blocking (no silent override).
6. Version-drift confirmation gate (VersionDriftConfirmationRequired -> allow_drift=True).
7. End-to-end CLI (`labenv`) workflow without importing Qt.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sys
import zipfile
from pathlib import Path
from typing import Sequence

import pytest

from labenv.cli import main as cli_main
from labenv.core.broker import LabEnvBroker
from labenv.core.errors import (
    ConsentRequiredError,
    DependencyConflictError,
    VersionDriftConfirmationRequired,
)


def _build_local_wheel(
    wheel_dir: Path,
    dist_name: str,
    version: str,
    *,
    requires_dist: Sequence[str] = (),
) -> Path:
    """Create a valid minimal PEP 427 pure-Python wheel for offline deterministic uv tests."""
    wheel_dir.mkdir(parents=True, exist_ok=True)
    mod_name = dist_name.replace("-", "_")
    dist_info = f"{mod_name}-{version}.dist-info"
    whl_path = wheel_dir / f"{mod_name}-{version}-py3-none-any.whl"

    metadata_lines = [
        "Metadata-Version: 2.1",
        f"Name: {dist_name}",
        f"Version: {version}",
    ]
    for req in requires_dist:
        metadata_lines.append(f"Requires-Dist: {req}")
    metadata_bytes = ("\n".join(metadata_lines) + "\n").encode("utf-8")

    wheel_bytes = (
        "Wheel-Version: 1.0\n"
        "Generator: labenv-test\n"
        "Root-Is-Purelib: true\n"
        "Tag: py3-none-any\n"
    ).encode("utf-8")

    init_bytes = f'__version__ = "{version}"\n'.encode("utf-8")

    files = {
        f"{mod_name}/__init__.py": init_bytes,
        f"{dist_info}/METADATA": metadata_bytes,
        f"{dist_info}/WHEEL": wheel_bytes,
    }

    record_lines: list[str] = []
    with zipfile.ZipFile(whl_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, content in files.items():
            zf.writestr(arcname, content)
            digest = (
                base64.urlsafe_b64encode(hashlib.sha256(content).digest())
                .rstrip(b"=")
                .decode("ascii")
            )
            record_lines.append(f"{arcname},sha256={digest},{len(content)}")
        record_name = f"{dist_info}/RECORD"
        record_lines.append(f"{record_name},,")
        zf.writestr(record_name, ("\n".join(record_lines) + "\n").encode("utf-8"))

    return whl_path


@pytest.fixture
def offline_wheelhouse(tmp_path: Path) -> Path:
    wheels = tmp_path / "wheelhouse"
    _build_local_wheel(wheels, "demo-lib", "1.0.0")
    _build_local_wheel(wheels, "demo-lib", "1.5.0")
    _build_local_wheel(wheels, "demo-lib", "2.0.0")
    _build_local_wheel(wheels, "ext-addon", "1.0.0", requires_dist=["demo-lib>=1.0,<2.0"])
    _build_local_wheel(wheels, "ext-breaking", "1.0.0", requires_dist=["demo-lib>=2.0"])
    return wheels


def test_real_uv_end_to_end_routing_isolation_and_conflict_governance(
    tmp_path: Path,
    offline_wheelhouse: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_root = tmp_path / "labenv_data"
    uv_offline_args = ["--no-index", "--find-links", str(offline_wheelhouse)]
    broker = LabEnvBroker(data_root=data_root)

    # 1. Create centralized isolated venv (physically distinct from LabEnv's own runtime).
    env_rec = broker.create_environment("science-py312", python="3.12")
    assert env_rec.venv_path.is_dir()
    assert env_rec.venv_path.resolve() != Path(sys.prefix).resolve()

    # 2. Tier-1 zero-modification single-file script with NO .venv in its folder.
    scripts_dir = tmp_path / "loose_scripts"
    scripts_dir.mkdir()
    script_file = scripts_dir / "xas_legacy.py"
    script_file.write_text(
        "import json, os, sys\n"
        "import demo_lib\n"
        "payload = {\n"
        "    'demo_version': demo_lib.__version__,\n"
        "    'sys_prefix': os.path.realpath(sys.prefix),\n"
        "    'cwd': os.path.realpath(os.getcwd()),\n"
        "    'pythonhome': os.environ.get('PYTHONHOME'),\n"
        "    'pythonpath': os.environ.get('PYTHONPATH'),\n"
        "    'managed': os.environ.get('LABENV_MANAGED'),\n"
        "    'app_id': os.environ.get('LABENV_APP_ID'),\n"
        "    'app_data_dir': os.environ.get('LABENV_APP_DATA_DIR'),\n"
        "    'ext_paths': os.environ.get('LABENV_EXTENSION_PATHS', ''),\n"
        "    'argv': sys.argv[1:],\n"
        "}\n"
        "print(json.dumps(payload, ensure_ascii=False))\n",
        encoding="utf-8",
    )

    # Unbound script execution must be blocked before consent/binding.
    with pytest.raises(ConsentRequiredError):
        broker.run_app(script_file)

    # Bind single-file script with zero edits and transfer demo-lib==1.0.0 into venv.
    app_rec, created, plan = broker.bind_target(
        script_file,
        env_id="science-py312",
        app_id="xas-legacy",
        extra_dependencies=["demo-lib>=1.0,<1.5"],
        sync_dependencies=True,
        extra_uv_args=uv_offline_args,
    )
    assert created is True
    assert app_rec.integration_tier == 1
    assert plan is not None and len(plan.changes) == 1
    assert plan.changes[0].action == "added"
    assert plan.changes[0].new_version == "1.0.0"

    # Launch from an unrelated directory containing spaces & CJK while host env is polluted!
    unrelated_cwd = tmp_path / "實驗數據 2026"
    unrelated_cwd.mkdir()
    monkeypatch.setenv("PYTHONHOME", "/polluted/host/pythonhome")
    monkeypatch.setenv("PYTHONPATH", "/polluted/host/pythonpath")

    run_res = broker.run_app(
        "xas-legacy",
        args=["--input", "sample.dat"],
        caller_cwd=unrelated_cwd,
    )
    assert run_res.returncode == 0, run_res.stderr
    info = json.loads(run_res.stdout.strip())
    assert info["demo_version"] == "1.0.0"
    assert Path(info["sys_prefix"]) == env_rec.venv_path.resolve()
    assert Path(info["sys_prefix"]) != Path(sys.prefix).resolve()
    assert Path(info["cwd"]) == unrelated_cwd.resolve()
    assert info["pythonhome"] is None
    assert info["pythonpath"] is None
    assert info["managed"] == "1"
    assert info["app_id"] == "xas-legacy"
    assert Path(info["app_data_dir"]).is_dir()
    assert info["argv"] == ["--input", "sample.dat"]
    # Confirm no .venv was created in the script's folder.
    assert not (scripts_dir / ".venv").exists()

    # 3. Conflict Blocking: Extension requiring demo-lib>=2.0 conflicts with xas-legacy (<1.5)!
    bad_ext_dir = tmp_path / "ext_breaking"
    bad_ext_dir.mkdir()
    (bad_ext_dir / "labenv.ext.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "ext_id": "xas-legacy-ext-breaking",
                "parent_app_id": "xas-legacy",
                "display_name": "Breaking Extension",
                "version": "1.0.0",
                "entry_target": "plugin.py",
                "dependencies": ["ext-breaking>=1.0"],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(DependencyConflictError) as conflict_exc:
        broker.bind_extension(
            bad_ext_dir,
            sync_dependencies=True,
            extra_uv_args=uv_offline_args,
        )
    report = broker.resolver.format_conflict_report(conflict_exc.value)
    assert "xas-legacy" in report
    assert "xas-legacy-ext-breaking" in report
    # Verify demo-lib was NOT silently overwritten!
    pkgs_after_block = {
        p.normalized_name: p.version
        for p in broker.resolver.inspect_environment_packages("science-py312")
    }
    assert pkgs_after_block["demo-lib"] == "1.0.0"
    assert "ext-breaking" not in pkgs_after_block

    # 4. Compatible Extension: dependencies automatically transferred into parent app's venv.
    good_ext_dir = tmp_path / "ext_good"
    good_ext_dir.mkdir()
    (good_ext_dir / "labenv.ext.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "ext_id": "xas-legacy-ext-addon",
                "parent_app_id": "xas-legacy",
                "display_name": "Compatible Addon",
                "version": "1.0.0",
                "entry_target": "plugin.py",
                "dependencies": ["ext-addon>=1.0"],
            }
        ),
        encoding="utf-8",
    )
    ext_rec, ext_created, ext_plan = broker.bind_extension(
        good_ext_dir,
        sync_dependencies=True,
        extra_uv_args=uv_offline_args,
    )
    assert ext_created is True
    assert ext_rec.env_id == "science-py312"
    assert ext_plan is not None and any(c.normalized_name == "ext-addon" for c in ext_plan.changes)

    # Confirm LABENV_EXTENSION_PATHS is injected when running the parent app.
    run_with_ext = broker.run_app("xas-legacy", caller_cwd=unrelated_cwd)
    assert run_with_ext.returncode == 0
    info_ext = json.loads(run_with_ext.stdout.strip())
    assert str(good_ext_dir.resolve()) in info_ext["ext_paths"]

    # 5. Version Drift Gate: Updating xas-legacy to demo-lib>=1.5,<2.0 requires explicit confirmation.
    with pytest.raises(VersionDriftConfirmationRequired) as drift_exc:
        broker.resolver.apply_transfer(
            "science-py312",
            incoming_owner=("app", "xas-legacy"),
            incoming_specs=["demo-lib>=1.5,<2.0"],
            incoming_source="manual",
            allow_drift=False,
            extra_uv_args=uv_offline_args,
        )
    drift_changes = drift_exc.value.plan.mutating_changes
    assert len(drift_changes) == 1
    assert drift_changes[0].action == "upgraded"
    assert drift_changes[0].old_version == "1.0.0"
    assert drift_changes[0].new_version == "1.5.0"

    # Once explicitly confirmed (allow_drift=True), upgrade commits cleanly.
    applied = broker.resolver.apply_transfer(
        "science-py312",
        incoming_owner=("app", "xas-legacy"),
        incoming_specs=["demo-lib>=1.5,<2.0"],
        incoming_source="manual",
        allow_drift=True,
        extra_uv_args=uv_offline_args,
    )
    assert applied.has_drift is True

    # 3-Tier Audit verification.
    req_statuses = broker.resolver.inspect_app_requirements("xas-legacy")
    status_by_pkg = {s.normalized_name: s for s in req_statuses}
    assert status_by_pkg["demo-lib"].status == "satisfied"
    assert status_by_pkg["demo-lib"].installed_version == "1.5.0"
    assert status_by_pkg["ext-addon"].status == "satisfied"
    assert broker.registry.list_pending_transactions() == []


def test_cli_end_to_end_without_qt(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data_dir = tmp_path / "cli_data"
    script = tmp_path / "hello_tool.py"
    script.write_text("import sys; print('CLI_OK:' + ':'.join(sys.argv[1:]))\n", encoding="utf-8")

    assert cli_main(["--data-dir", str(data_dir), "env", "create", "cli-env", "--python", "3.12"]) == 0
    assert (
        cli_main(
            [
                "--data-dir",
                str(data_dir),
                "bind",
                str(script),
                "--env",
                "cli-env",
                "--app-id",
                "hello-tool",
            ]
        )
        == 0
    )
    capsys.readouterr()

    exit_code = cli_main(["--data-dir", str(data_dir), "run", "hello-tool", "--", "alpha", "beta"])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "CLI_OK:alpha:beta" in captured.out

    # Verify CLI execution in a fresh process loads zero Qt modules.
    import subprocess

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; from labenv.cli import main; "
                f"rc = main(['--data-dir', {str(data_dir)!r}, 'list']); "
                "assert rc == 0; "
                "assert not any(m.startswith('PySide6') for m in sys.modules)"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_path_launch_app_root_cwd_module_entrypoint_and_concurrency_guards(
    tmp_path: Path,
) -> None:
    broker = LabEnvBroker(data_root=tmp_path / "data")

    # 1. Adopting LabEnv's own runtime venv MUST be blocked with SelfIsolationError.
    from labenv.core.errors import ResourceBusyError, SelfIsolationError

    with pytest.raises(SelfIsolationError):
        broker.adopt_environment("forbidden-self", Path(sys.prefix))

    broker.create_environment("guard-env", python="3.12")

    # 2. Legacy single-file script requiring cwd_policy='app_root' to read sibling file.
    legacy_dir = tmp_path / "legacy_folder"
    legacy_dir.mkdir()
    (legacy_dir / "calibration.txt").write_text("FACTOR=42.5", encoding="utf-8")
    legacy_script = legacy_dir / "legacy_reader.py"
    legacy_script.write_text(
        "print(open('calibration.txt', encoding='utf-8').read().strip())\n",
        encoding="utf-8",
    )
    broker.bind_target(
        legacy_script,
        env_id="guard-env",
        app_id="legacy-reader",
        cwd_policy="app_root",
    )

    # Launch by file path from an unrelated working directory -> reads calibration.txt cleanly.
    other_cwd = tmp_path / "other_work"
    other_cwd.mkdir()
    res_legacy = broker.run_app(legacy_script, caller_cwd=other_cwd)
    assert res_legacy.returncode == 0
    assert res_legacy.stdout.strip() == "FACTOR=42.5"

    # 3. Uninstalled Tier-2 module micro-app (src layout) launched from unrelated CWD.
    mod_root = tmp_path / "mod_app"
    pkg_dir = mod_root / "src" / "mini_mod"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "__main__.py").write_text(
        "import os; print('MOD_OK:' + os.getcwd())\n", encoding="utf-8"
    )
    (mod_root / "pyproject.toml").write_text(
        '[project]\nname = "mini-mod"\nversion = "0.1.0"\n\n'
        '[tool.labenv]\nschema_version = 1\napp_id = "mini-mod"\n'
        'entry_type = "module"\nentry_target = "mini_mod"\ncwd_policy = "caller"\n',
        encoding="utf-8",
    )
    mod_rec, _, _ = broker.bind_target(mod_root, env_id="guard-env")
    assert mod_rec.integration_tier == 2
    res_mod = broker.run_app("mini-mod", caller_cwd=other_cwd)
    assert res_mod.returncode == 0, res_mod.stderr
    assert f"MOD_OK:{other_cwd.resolve()}" in res_mod.stdout

    # 4. Concurrent environment mutation lock blocks app launching safely.
    with broker.locks.env_lock("guard-env"):
        with pytest.raises(ResourceBusyError, match="synchronizing"):
            broker.run_app("legacy-reader", caller_cwd=other_cwd)

    # 5. Active running app lock blocks relocation (Windows file-locking defense).
    new_legacy_dir = tmp_path / "legacy_moved"
    new_legacy_dir.mkdir()
    moved_script = new_legacy_dir / "legacy_reader.py"
    moved_script.write_text("print('moved')\n", encoding="utf-8")
    with broker.active_processes.track("legacy-reader", token="active_sim"):
        with pytest.raises(ResourceBusyError, match="actively running"):
            broker.relocate_app("legacy-reader", moved_script)


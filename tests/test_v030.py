"""Unit and integration tests for v0.3.0 core features:
- Safe environment removal lifecycle (managed vs external, active process guard, atomic unbind, CLI).
- Full PEP 723 [tool.labenv] parsing, optional_dependencies, and Tier 2/3 promotion.
- Zero-Qt `labenv validate` static AST checks and `--run-healthcheck` JSON verification.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from labenv.core.broker import LabEnvBroker
from labenv.core.env_ops import remove_environment
from labenv.core.errors import (
    AppNotFoundError,
    EnvNotFoundError,
    ResourceBusyError,
    SelfIsolationError,
    ValidationError,
)
from labenv.core.manifest import discover_target, parse_pep723_full, parse_pep723_metadata
from labenv.core.validator_cli import validate_target


def _make_fake_venv(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyvenv.cfg").write_text(
        "home = /usr/bin\ninclude-system-site-packages = false\nversion = 3.12.0\n",
        encoding="utf-8",
    )
    if os.name == "nt":
        py = root / "Scripts" / "python.exe"
    else:
        py = root / "bin" / "python"
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_text("", encoding="utf-8")
    return root


def _make_broker(tmp_path: Path) -> LabEnvBroker:
    return LabEnvBroker(data_root=tmp_path / "labenv-data")


def test_remove_managed_env_deletes_dir(tmp_path: Path) -> None:
    broker = _make_broker(tmp_path)
    venv_dir = _make_fake_venv(broker.paths.envs_dir / "demo-managed")
    broker.registry.register_environment(
        "demo-managed",
        venv_dir,
        "3.12.0",
        display_name="Demo Managed",
        is_managed=True,
    )

    res = remove_environment(broker, "demo-managed", delete_files=True, unbind_apps=False)
    assert res.env_id == "demo-managed"
    assert res.is_managed is True
    assert res.files_deleted is True
    assert not venv_dir.exists()
    with pytest.raises(EnvNotFoundError):
        broker.registry.get_environment("demo-managed")


def test_remove_external_env_preserves_dir_by_default(tmp_path: Path) -> None:
    broker = _make_broker(tmp_path)
    ext_venv = _make_fake_venv(tmp_path / "external-proj" / ".venv")
    broker.registry.register_environment(
        "ext-env",
        ext_venv,
        "3.12.0",
        display_name="External",
        is_managed=False,
    )

    res = remove_environment(broker, "ext-env")
    assert res.is_managed is False
    assert res.files_deleted is False
    assert ext_venv.exists()
    with pytest.raises(EnvNotFoundError):
        broker.registry.get_environment("ext-env")


def test_remove_env_blocks_active_process_and_bound_apps(tmp_path: Path) -> None:
    broker = _make_broker(tmp_path)
    venv_dir = _make_fake_venv(broker.paths.envs_dir / "busy-env")
    broker.registry.register_environment(
        "busy-env",
        venv_dir,
        "3.12.0",
        display_name="Busy",
        is_managed=True,
    )

    script = tmp_path / "app.py"
    script.write_text("print('hi')\n", encoding="utf-8")
    broker.bind_target(script, env_id="busy-env", app_id="demo-app", sync_dependencies=False)

    # Active process guard.
    with broker.active_processes.track("demo-app"):
        with pytest.raises(ResourceBusyError):
            remove_environment(broker, "busy-env", unbind_apps=True)

    # Bound app guard when unbind_apps=False.
    with pytest.raises(ValidationError, match="demo-app"):
        remove_environment(broker, "busy-env", unbind_apps=False)
    assert broker.registry.get_environment("busy-env").env_id == "busy-env"

    # Atomic unbind + removal when unbind_apps=True.
    res = remove_environment(broker, "busy-env", delete_files=True, unbind_apps=True)
    assert res.unbound_apps == ("demo-app",)
    assert res.files_deleted is True
    with pytest.raises(EnvNotFoundError):
        broker.registry.get_environment("busy-env")
    with pytest.raises(AppNotFoundError):
        broker.registry.get_app("demo-app")


def test_remove_env_blocks_self_runtime(tmp_path: Path) -> None:
    broker = _make_broker(tmp_path)
    broker.registry.register_environment(
        "self-env",
        Path(sys.prefix),
        "3.12.0",
        display_name="Self",
        is_managed=False,
        enforce_self_isolation=False,
    )
    with pytest.raises(SelfIsolationError):
        remove_environment(broker, "self-env", delete_files=False)


def test_cli_env_remove_json(tmp_path: Path) -> None:
    data_dir = tmp_path / "cli-data"
    env = dict(os.environ)
    env["LABENV_DATA_DIR"] = str(data_dir)
    broker = LabEnvBroker(data_root=data_dir)
    venv_dir = _make_fake_venv(tmp_path / "ext" / ".venv")
    broker.registry.register_environment(
        "rm-cli",
        venv_dir,
        "3.12.0",
        display_name="RM CLI",
        is_managed=False,
    )

    proc = subprocess.run(
        [sys.executable, "-m", "labenv.cli", "--json", "env", "remove", "rm-cli"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["env_id"] == "rm-cli"
    assert payload["files_deleted"] is False
    assert venv_dir.exists()


def test_pep723_full_parsing_and_tier_promotion(tmp_path: Path) -> None:
    t2_script = tmp_path / "tool_t2.py"
    t2_script.write_text(
        """# /// script
# requires-python = ">=3.12"
# dependencies = ["requests>=2.31"]
#
# [tool.labenv]
# schema_version = 1
# app_id = "my-t2-tool"
# display_name = "My T2 Tool"
# cwd_policy = "app_root"
# optional_dependencies = ["openpyxl>=3.1"]
# env_group = "optics-lab"
# env_group_key = "secret-key"
# ///
print("ok")
""",
        encoding="utf-8",
    )
    m2 = discover_target(t2_script)
    assert m2.integration_tier == 2
    assert m2.app_id == "my-t2-tool"
    assert m2.display_name == "My T2 Tool"
    assert m2.cwd_policy == "app_root"
    assert m2.dependencies == ("requests>=2.31",)
    assert m2.optional_dependencies == {"default": ("openpyxl>=3.1",)}
    assert m2.env_group == "optics-lab"
    assert m2.env_group_key == "secret-key"

    # Backwards-compatible 4-tuple wrapper still works.
    req_py, deps, grp, key = parse_pep723_metadata(t2_script)
    assert req_py == ">=3.12"
    assert deps == ["requests>=2.31"]
    assert grp == "optics-lab"
    assert key == "secret-key"

    t3_script = tmp_path / "tool_t3.py"
    t3_script.write_text(
        """# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=1.26"]
#
# [tool.labenv]
# schema_version = 1
# app_id = "my-t3-tool"
# version = "1.2.3"
# github_repo = "my-lab/my-t3-tool"
# healthcheck_args = ["--labenv-healthcheck"]
# extension_api_version = "1.0"
# [tool.labenv.optional_dependencies]
# export_tools = ["pandas>=2.0"]
# ///
print("ok")
""",
        encoding="utf-8",
    )
    meta3 = parse_pep723_full(t3_script)
    assert meta3.extension_api_version == "1.0"
    assert meta3.optional_dependencies == {"export-tools": ("pandas>=2.0",)}

    m3 = discover_target(t3_script)
    assert m3.integration_tier == 3
    assert m3.app_id == "my-t3-tool"
    assert m3.version == "1.2.3"
    assert m3.github_repo == "my-lab/my-t3-tool"
    assert m3.healthcheck_args == ("--labenv-healthcheck",)


def test_manifest_json_and_pyproject_optional_dependencies(tmp_path: Path) -> None:
    app_dir = tmp_path / "json-app"
    app_dir.mkdir()
    (app_dir / "main.py").write_text("print('hi')\n", encoding="utf-8")
    (app_dir / "labenv.manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "app_id": "json-opt-app",
                "version": "1.0.0",
                "entry": {"type": "script", "target": "main.py", "cwd_policy": "caller"},
                "dependencies": ["requests>=2.31"],
                "optional_dependencies": {"plotting": ["matplotlib>=3.9"]},
            }
        ),
        encoding="utf-8",
    )
    m_json = discover_target(app_dir)
    assert m_json.optional_dependencies == {"plotting": ("matplotlib>=3.9",)}

    py_dir = tmp_path / "pyproj-app"
    py_dir.mkdir()
    (py_dir / "main.py").write_text("print('hi')\n", encoding="utf-8")
    (py_dir / "pyproject.toml").write_text(
        """[project]
name = "pyproj-opt-app"
version = "0.5.0"
dependencies = ["requests>=2.31"]

[project.optional-dependencies]
export = ["openpyxl>=3.1"]

[tool.labenv]
app_id = "pyproj-opt-app"
entry_type = "script"
entry_target = "main.py"
""",
        encoding="utf-8",
    )
    m_py = discover_target(py_dir)
    assert m_py.optional_dependencies == {"export": ("openpyxl>=3.1",)}


def test_validate_detects_import_before_healthcheck_and_runs_healthcheck(tmp_path: Path) -> None:
    bad_script = tmp_path / "bad_hc.py"
    bad_script.write_text(
        """# /// script
# [tool.labenv]
# app_id = "bad-hc"
# version = "1.0.0"
# github_repo = "my-lab/bad-hc"
# healthcheck_args = ["--labenv-healthcheck"]
# ///
import json
import sys
import some_missing_third_party_pkg  # line 10

if "--labenv-healthcheck" in sys.argv:
    print(json.dumps({"status": "ok", "app_id": "bad-hc", "version": "1.0.0"}))
    raise SystemExit(0)
""",
        encoding="utf-8",
    )
    bad_report = validate_target(bad_script)
    assert bad_report.ok is False
    codes = {i.code for i in bad_report.issues}
    assert "import_before_healthcheck" in codes
    hit = next(i for i in bad_report.issues if i.code == "import_before_healthcheck")
    assert hit.line == 10
    assert hit.severity == "FAIL"

    good_script = tmp_path / "good_hc.py"
    good_script.write_text(
        """# /// script
# [tool.labenv]
# app_id = "good-hc"
# version = "1.0.0"
# github_repo = "my-lab/good-hc"
# healthcheck_args = ["--labenv-healthcheck"]
# ///
import json
import sys

if "--labenv-healthcheck" in sys.argv:
    print(json.dumps({"status": "ok", "app_id": "good-hc", "version": "1.0.0"}))
    raise SystemExit(0)

import os
import subprocess
from pathlib import Path

_ = Path.home()
subprocess.run(["pip", "install", "demo"])
if not os.environ.get("LABENV_MANAGED"):
    subprocess.run(["pip", "install", "guarded"])
""",
        encoding="utf-8",
    )
    good_report = validate_target(good_script, run_healthcheck=True)
    assert good_report.ok is True
    assert good_report.integration_tier == 3
    issue_codes = {i.code for i in good_report.issues}
    assert "healthcheck_ok" in issue_codes
    assert "unguarded_pip_install" in issue_codes
    assert "hardcoded_home_path" in issue_codes
    # Only 1 unguarded pip warning (the guarded branch is ignored).
    assert sum(1 for i in good_report.issues if i.code == "unguarded_pip_install") == 1

    # CLI --json + zero Qt verification.
    env = dict(os.environ)
    env["LABENV_DATA_DIR"] = str(tmp_path / "val-data")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "labenv.cli",
            "--json",
            "validate",
            str(good_script),
            "--run-healthcheck",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout)
    assert data["ok"] is True
    assert data["integration_tier"] == 3
    assert data["app_id"] == "good-hc"

    bad_proc = subprocess.run(
        [sys.executable, "-m", "labenv.cli", "--json", "validate", str(bad_script)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert bad_proc.returncode == 1
    assert json.loads(bad_proc.stdout)["ok"] is False


def test_validator_cli_zero_qt_in_clean_subprocess() -> None:
    code = (
        "import sys; "
        "import labenv.core.validator_cli; "
        "bad = [m for m in sys.modules if m.startswith(('PySide6', 'PyQt6', 'shiboken6'))]; "
        "assert not bad, f'Qt leaked into validator_cli: {bad}'; "
        "print('ZERO_QT_VALIDATOR_OK')"
    )
    proc = subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True)
    assert "ZERO_QT_VALIDATOR_OK" in proc.stdout


def test_optional_dependencies_broker_and_cli_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from labenv import cli as labenv_cli
    from labenv.core.models import DependencyPlan, InstalledPackage

    script = tmp_path / "microscope_studio.py"
    script.write_text(
        """# /// script
# requires-python = ">=3.12"
# dependencies = ["requests>=2.31"]
#
# [tool.labenv]
# app_id = "microscope-studio"
# display_name = "Microscope Studio"
# [tool.labenv.optional_dependencies]
# science_tiff = ["tifffile>=2023.7"]
# cv = ["opencv-python>=4.8"]
# ///
print("ok")
""",
        encoding="utf-8",
    )

    broker = LabEnvBroker(data_root=tmp_path / "data")
    venv_dir = _make_fake_venv(tmp_path / "venv-ms")
    broker.registry.register_environment(
        env_id="e-ms",
        venv_path=venv_dir,
        python_version="3.12.8",
        is_managed=True,
    )

    broker.bind_target(script, env_id="e-ms", sync_dependencies=False)
    opt_map = broker.get_app_optional_dependencies("microscope-studio")
    assert opt_map == {
        "science-tiff": ("tifffile>=2023.7",),
        "cv": ("opencv-python>=4.8",),
    }

    # Unknown optional group must raise ValidationError
    with pytest.raises(ValidationError):
        broker.install_optional_dependencies("microscope-studio", ["nonexistent"])

    # Mock uv operations so apply_transfer persists merged claims without network
    monkeypatch.setattr(
        broker.uv,
        "dry_run_install",
        lambda *, env_id, python_path, joint_claims, extra_args=(): DependencyPlan(
            env_id=env_id, changes=(), joint_claims=tuple(joint_claims)
        ),
    )
    monkeypatch.setattr(broker.uv, "install_requirements", lambda **_kw: None)
    monkeypatch.setattr(broker.uv, "freeze_packages", lambda _py: ["requests==2.32.0", "tifffile==2024.8.0"])
    monkeypatch.setattr(
        broker.uv,
        "list_packages",
        lambda _py: [
            InstalledPackage("requests", "requests", "2.32.0"),
            InstalledPackage("tifffile", "tifffile", "2024.8.0"),
        ],
    )

    broker.install_optional_dependencies("microscope-studio", ["science-tiff"])
    claims = broker.registry.list_claims(env_id="e-ms", owner_id="microscope-studio")
    specs = {c.specifier for c in claims}
    assert "requests>=2.31" in specs
    assert "tifffile>=2023.7" in specs

    # CLI `labenv bind --extra cv` includes optional group in claims
    data_dir2 = tmp_path / "data2"
    b2 = LabEnvBroker(data_root=data_dir2)
    b2.registry.register_environment(
        env_id="e-cli",
        venv_path=venv_dir,
        python_version="3.12.8",
        is_managed=True,
    )
    rc = labenv_cli.main(
        ["--data-dir", str(data_dir2), "--json", "bind", str(script), "--env", "e-cli", "--extra", "cv"]
    )
    assert rc == 0
    claims2 = {
        c.specifier for c in b2.registry.list_claims(env_id="e-cli", owner_id="microscope-studio")
    }
    assert "requests>=2.31" in claims2
    assert "opencv-python>=4.8" in claims2


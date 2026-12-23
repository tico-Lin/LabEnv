"""Tests for SQLite WAL registry, logical kebab-case app_id binding, and multi-tier discovery."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from labenv.core.errors import (
    DuplicateAppError,
    DuplicatePathError,
    ValidationError,
)
from labenv.core.manifest import discover_extension, discover_target
from labenv.core.registry import Registry
from labenv.core.validators import suggest_kebab_id, validate_kebab_id


def test_kebab_case_id_validation() -> None:
    assert validate_kebab_id("xas-plotter") == "xas-plotter"
    assert validate_kebab_id("uv-vis-2026") == "uv-vis-2026"
    assert suggest_kebab_id("XAS_Plotter v2.py") == "xas-plotter-v2-py"

    for invalid in (
        "XAS-Plotter",
        "xas_plotter",
        "lab.optics.xas",
        "-leading",
        "trailing-",
        "double--hyphen",
        "a",
        "manager",
        "system",
    ):
        with pytest.raises(ValidationError):
            validate_kebab_id(invalid)


def test_logical_app_binding_prevents_duplicates_and_supports_relocate(tmp_path: Path) -> None:
    reg = Registry(tmp_path / "registry.db")
    env_dir = tmp_path / "envs" / "science-py312"
    env_dir.mkdir(parents=True)
    reg.register_environment("science-py312", env_dir, "3.12.16")

    app_v1 = tmp_path / "apps" / "xas_v1"
    app_v1.mkdir(parents=True)
    (app_v1 / "old_entry.py").write_text("print('v1')\n", encoding="utf-8")

    rec1, created1 = reg.bind_app(
        app_id="xas-plotter",
        install_root=app_v1,
        entry_type="script",
        entry_target="old_entry.py",
        env_id="science-py312",
        installed_version="1.0.0",
        integration_tier=2,
    )
    assert created1 is True
    assert rec1.app_id == "xas-plotter"

    # Re-binding the SAME logical app at the SAME directory reuses the binding (no duplicate).
    rec_reuse, created_reuse = reg.bind_app(
        app_id="xas-plotter",
        install_root=app_v1,
        entry_type="script",
        entry_target="old_entry.py",
        env_id="science-py312",
        installed_version="1.1.0",
        integration_tier=2,
    )
    assert created_reuse is False
    assert rec_reuse.installed_version == "1.1.0"
    assert len(reg.list_apps()) == 1

    # Another folder claiming the same app_id MUST be rejected (anti-duplicate & anti-hijack).
    app_copy = tmp_path / "apps" / "xas_v2_copy"
    app_copy.mkdir(parents=True)
    with pytest.raises(DuplicateAppError) as exc_info:
        reg.bind_app(
            app_id="xas-plotter",
            install_root=app_copy,
            entry_type="script",
            entry_target="main.py",
            env_id="science-py312",
        )
    assert exc_info.value.app_id == "xas-plotter"

    # A different app_id targeting the already-bound directory MUST be rejected.
    with pytest.raises(DuplicatePathError) as path_exc:
        reg.bind_app(
            app_id="another-plotter",
            install_root=app_v1,
            entry_type="script",
            entry_target="old_entry.py",
            env_id="science-py312",
        )
    assert path_exc.value.existing_app_id == "xas-plotter"

    # Add claims & extension before relocating to prove identity continuity across refactor.
    reg.replace_owner_claims(
        env_id="science-py312",
        owner_type="app",
        owner_id="xas-plotter",
        specifiers=["numpy>=1.26,<2.3"],
        source="manifest",
    )
    ext_dir = tmp_path / "exts" / "feff"
    ext_dir.mkdir(parents=True)
    reg.bind_extension(
        ext_id="xas-ext-feff",
        parent_app_id="xas-plotter",
        install_root=ext_dir,
        entry_target="plugin.py",
        env_id="science-py312",
    )

    # Relocate to renamed/refactored path: preserves app_id, env_id, claims, and extensions.
    relocated = reg.relocate_app(
        "xas-plotter",
        app_copy,
        entry_type="script",
        entry_target="src/new_main.py",
        installed_version="2.0.0",
    )
    assert relocated.app_id == "xas-plotter"
    assert relocated.install_root == app_copy.resolve()
    assert relocated.entry_target == "src/new_main.py"
    assert relocated.env_id == "science-py312"
    assert len(reg.list_claims(env_id="science-py312", owner_type="app", owner_id="xas-plotter")) == 1
    assert len(reg.list_extensions(parent_app_id="xas-plotter")) == 1
    assert reg.find_app_by_path(app_copy / "src" / "new_main.py") == relocated

    # Deleting an env with bound apps must be blocked by FK RESTRICT.
    with pytest.raises(ValidationError, match="still bound"):
        reg.delete_environment("science-py312")


def test_tier1_single_file_scripts_coexist_in_shared_folder(tmp_path: Path) -> None:
    """Multiple zero-modification standalone .py scripts in one folder can bind independently."""
    reg = Registry(tmp_path / "registry.db")
    env_dir = tmp_path / "envs" / "shared-py312"
    env_dir.mkdir(parents=True)
    reg.register_environment("shared-py312", env_dir, "3.12.16")

    scripts_dir = tmp_path / "lab_scripts"
    scripts_dir.mkdir()
    script_a = scripts_dir / "clean_csv.py"
    script_b = scripts_dir / "fit_peaks.py"
    script_a.write_text("print('a')\n", encoding="utf-8")
    script_b.write_text("print('b')\n", encoding="utf-8")

    rec_a, created_a = reg.bind_app(
        app_id="clean-csv",
        install_root=scripts_dir,
        entry_type="script",
        entry_target="clean_csv.py",
        env_id="shared-py312",
        is_single_file=True,
    )
    rec_b, created_b = reg.bind_app(
        app_id="fit-peaks",
        install_root=scripts_dir,
        entry_type="script",
        entry_target="fit_peaks.py",
        env_id="shared-py312",
        is_single_file=True,
    )
    assert created_a and created_b
    assert reg.find_app_by_path(script_a) == rec_a
    assert reg.find_app_by_path(script_b) == rec_b

    # Binding script_a a second time under a different app_id is still blocked.
    with pytest.raises(DuplicatePathError) as dup_exc:
        reg.bind_app(
            app_id="clean-csv-dup",
            install_root=scripts_dir,
            entry_type="script",
            entry_target="clean_csv.py",
            env_id="shared-py312",
            is_single_file=True,
        )
    assert dup_exc.value.existing_app_id == "clean-csv"


def test_multi_tier_manifest_and_extension_discovery(tmp_path: Path) -> None:
    # Tier 1: zero-modification single .py script with PEP 723 metadata.
    single_py = tmp_path / "legacy_plot.py"
    single_py.write_text(
        "# /// script\n"
        '# requires-python = ">=3.12"\n'
        '# dependencies = ["numpy>=1.26,<2.3"]\n'
        "# ///\n"
        "print('hello')\n",
        encoding="utf-8",
    )
    t1 = discover_target(single_py)
    assert t1.integration_tier == 1
    assert t1.is_single_file is True
    assert t1.entry_target == "legacy_plot.py"
    assert t1.dependency_source == "pep723"
    assert t1.dependencies == ("numpy<2.3,>=1.26",)

    # Tier 2: labenv.manifest.json without healthcheck.
    t2_dir = tmp_path / "tier2_app"
    t2_dir.mkdir()
    (t2_dir / "labenv.manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "app_id": "xas-plotter",
                "display_name": "XAS Plotter",
                "version": "1.2.0",
                "entry": {"type": "script", "target": "main.py", "cwd_policy": "caller"},
                "dependencies": ["scipy>=1.13,<2.0"],
                "github_repo": "my-lab/xas-plotter",
            }
        ),
        encoding="utf-8",
    )
    t2 = discover_target(t2_dir)
    assert t2.integration_tier == 2
    assert t2.app_id == "xas-plotter"
    assert t2.healthcheck_args == ()

    # Tier 3: Optimal with healthcheck contract.
    t3_dir = tmp_path / "tier3_app"
    t3_dir.mkdir()
    (t3_dir / "pyproject.toml").write_text(
        '[project]\n'
        'name = "raman-fit"\n'
        'version = "2.0.0"\n'
        'dependencies = ["numpy>=2.0,<3.0"]\n\n'
        "[tool.labenv]\n"
        "schema_version = 1\n"
        'app_id = "raman-fit"\n'
        'entry_type = "module"\n'
        'entry_target = "raman_fit"\n'
        'github_repo = "my-lab/raman-fit"\n'
        'healthcheck_args = ["--labenv-healthcheck"]\n',
        encoding="utf-8",
    )
    t3 = discover_target(t3_dir)
    assert t3.integration_tier == 3
    assert t3.app_id == "raman-fit"
    assert t3.healthcheck_args == ("--labenv-healthcheck",)

    # Extension manifest discovery.
    ext_dir = tmp_path / "ext_feff"
    ext_dir.mkdir()
    (ext_dir / "labenv.ext.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "ext_id": "xas-plotter-ext-feff",
                "parent_app_id": "xas-plotter",
                "display_name": "FEFF Extension",
                "version": "0.1.0",
                "entry_target": "plugin.py",
                "dependencies": ["h5py>=3.11,<4.0"],
            }
        ),
        encoding="utf-8",
    )
    ext = discover_extension(ext_dir)
    assert ext.ext_id == "xas-plotter-ext-feff"
    assert ext.parent_app_id == "xas-plotter"
    assert ext.dependencies == ("h5py<4.0,>=3.11",)

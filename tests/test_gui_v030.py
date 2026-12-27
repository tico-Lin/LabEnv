"""Headless pytest-qt tests for v0.3.0 GUI updates (`RemoveEnvDialog`, `EnvsView.remove_btn`)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from labenv.core.broker import LabEnvBroker
from labenv.core.models import AppRecord, EnvRecord
from labenv.ui.i18n import LanguageManager
from labenv.ui.theme.tokens import LIGHT_TOKENS
from labenv.ui.views.dialogs.remove_env_dialog import RemoveEnvDialog
from labenv.ui.views.envs_view import EnvsView
from labenv.ui.viewmodels.envs_vm import EnvsViewModel


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _env_record(tmp_path: Path, env_id: str, *, is_managed: bool) -> EnvRecord:
    return EnvRecord(
        env_id=env_id,
        display_name=env_id,
        python_version="3.12.0",
        venv_path=tmp_path / env_id,
        is_managed=is_managed,
        status="ready",
        created_at=_now(),
        updated_at=_now(),
    )


def _app_record(tmp_path: Path, app_id: str, env_id: str) -> AppRecord:
    return AppRecord(
        app_id=app_id,
        display_name=f"App {app_id}",
        install_root=tmp_path / app_id,
        binding_anchor_key=f"anchor-{app_id}",
        entry_type="script",
        entry_target="main.py",
        cwd_policy="caller",
        env_id=env_id,
        installed_version="1.0.0",
        integration_tier=2,
        github_repo=None,
        consent_status="approved",
        preserve_paths=(),
        healthcheck_args=(),
        created_at=_now(),
        updated_at=_now(),
    )


def test_remove_env_dialog_defaults_and_unbind_gate(qtbot, tmp_path: Path) -> None:
    i18n = LanguageManager("en")

    # Managed env with no bound apps: delete_files checked by default, ok enabled.
    managed = _env_record(tmp_path, "managed-a", is_managed=True)
    dlg_m = RemoveEnvDialog(managed, [], [], LIGHT_TOKENS, i18n=i18n)
    qtbot.addWidget(dlg_m)
    assert dlg_m.delete_files_check.isChecked() is True
    assert dlg_m.unbind_check is None
    assert dlg_m.ok_btn.isEnabled() is True
    assert dlg_m.build_request().delete_files is True

    # External imported env with bound app: delete_files unchecked by default, ok gated on unbind.
    external = _env_record(tmp_path, "external-b", is_managed=False)
    app = _app_record(tmp_path, "demo-app", "external-b")
    dlg_e = RemoveEnvDialog(external, [app], [], LIGHT_TOKENS, i18n=i18n)
    qtbot.addWidget(dlg_e)
    assert dlg_e.delete_files_check.isChecked() is False
    assert dlg_e.unbind_check is not None
    assert dlg_e.ok_btn.isEnabled() is False
    assert "demo-app" in dlg_e.bound_view.toPlainText()

    dlg_e.unbind_check.setChecked(True)
    assert dlg_e.ok_btn.isEnabled() is True
    req = dlg_e.build_request()
    assert req.env_id == "external-b"
    assert req.delete_files is False
    assert req.unbind_apps is True


def test_envs_view_remove_button_enabled_on_selection(qtbot, tmp_path: Path) -> None:
    broker = LabEnvBroker(data_root=tmp_path / "data")
    venv_dir = tmp_path / "v1"
    venv_dir.mkdir()
    (venv_dir / "pyvenv.cfg").write_text("home = /usr/bin\nversion = 3.12.0\n", encoding="utf-8")
    broker.registry.register_environment(
        "sel-env",
        venv_dir,
        "3.12.0",
        display_name="Sel Env",
        is_managed=False,
    )

    from labenv.ui.viewmodels.task_runner import AsyncTaskRunner

    i18n = LanguageManager("zh-TW")
    runner = AsyncTaskRunner(i18n=i18n)
    vm = EnvsViewModel(broker, runner, i18n=i18n)
    view = EnvsView(vm, LIGHT_TOKENS, i18n=i18n)
    qtbot.addWidget(view)

    assert view.managed_panel.remove_btn.isEnabled() is False
    assert view.managed_panel.remove_btn.objectName() == "DangerButton"
    assert view.seg_system_btn.text() == "系統 Python 與工具"

    vm.refresh_envs()
    assert view.managed_panel.envs_table.rowCount() == 1
    view.managed_panel.envs_table.selectRow(0)
    assert view.managed_panel.remove_btn.isEnabled() is True
    qtbot.waitUntil(lambda: not vm.tasks.has_active_tasks(), timeout=5000)

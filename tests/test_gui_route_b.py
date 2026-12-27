"""Offscreen pytest-qt tests for Route B GUI features aligned to Generation 2 UI."""

from __future__ import annotations

import sys
from pathlib import Path

from labenv.core import advisor, scanner
from labenv.core.broker import LabEnvBroker
from labenv.core.i18n import SUPPORTED_LOCALES, load_locale_catalog
from labenv.core.models import InstalledPackage
from labenv.core.provisioner import compute_env_group_id
from labenv.ui.theme.manager import ThemeManager
from labenv.ui.theme.tokens import LIGHT_TOKENS
from labenv.ui.views.dialogs.bind_app_dialog import BindAppDialog
from labenv.ui.views.dialogs.elevated_pkg_dialog import ElevatedErrorDialog, ElevatedPackageDialog
from labenv.ui.views.dialogs.merge_envs_dialog import MergeEnvsDialog
from labenv.ui.views.dialogs.standardize_dialog import StandardizePreviewDialog
from labenv.ui.views.main_window import MainWindow


def _window(qtbot, tmp_path: Path) -> tuple[MainWindow, LabEnvBroker]:
    broker = LabEnvBroker(data_root=tmp_path / "data")
    tm = ThemeManager(initial_mode="light")
    tm.apply()
    win = MainWindow(broker, tm, confirm_close_callback=lambda _items: True)
    qtbot.addWidget(win)
    win.show()
    return win, broker


def test_qcombobox_qss_complete_for_light_and_dark_themes() -> None:
    from labenv.ui.theme.stylesheet import build_stylesheet
    from labenv.ui.theme.tokens import DARK_TOKENS

    for tokens in (LIGHT_TOKENS, DARK_TOKENS):
        qss = build_stylesheet(tokens)
        assert "QComboBox::drop-down" in qss
        assert "QComboBox::down-arrow" in qss
        assert "QComboBox QAbstractItemView" in qss
        assert "QComboBox QAbstractItemView::item" in qss
        assert "QFrame#EmptyStateCard" in qss
        assert "QFrame#CollapsibleSection" in qss
        assert "QFrame#ActivityBar" in qss
        assert "QPushButton#SegmentButton" in qss


def test_lang_combo_surfaces_save_failure_and_retranslates_cwd_policy(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    win, broker = _window(qtbot, tmp_path)
    broker.create_environment("e1")
    script = tmp_path / "demo.py"
    script.write_text("print('hi')\n", encoding="utf-8")
    broker.bind_target(script, env_id="e1", app_id="demo-app", sync_dependencies=False)
    win.apps_vm.refresh()
    win.apps_view.apps_table.selectRow(0)
    assert win.apps_view.detail_cwd_lbl.text() == load_locale_catalog("en")["cwd_policy.caller"]

    def _boom(_path):
        raise PermissionError("read-only settings.json")

    monkeypatch.setattr(broker.settings, "save", _boom)
    zh_idx = win.lang_combo.findData("zh-TW")
    win.lang_combo.setCurrentIndex(zh_idx)
    win.lang_combo.activated.emit(zh_idx)

    assert win.language_manager.locale == "zh-TW"
    assert win.apps_view.detail_cwd_lbl.text() == load_locale_catalog("zh-TW")["cwd_policy.caller"]
    assert "read-only settings.json" in win.active_status_lbl.text()
    assert win.terminal_drawer.isVisible() is True
    assert "read-only settings.json" in win.terminal_drawer.console.toPlainText()


def test_gui_initial_language_not_overridden_by_labenv_lang(monkeypatch) -> None:
    from labenv.ui.app import resolve_gui_initial_language
    from labenv.ui.i18n import LanguageManager

    monkeypatch.setenv("LABENV_LANG", "fr")
    assert resolve_gui_initial_language(None, "zh-TW") == "zh-TW"
    assert LanguageManager(initial_mode=resolve_gui_initial_language(None, "zh-TW")).locale == "zh-TW"
    assert LanguageManager(initial_mode=resolve_gui_initial_language(None, "system")).locale == "fr"
    assert resolve_gui_initial_language("ja", "zh-TW") == "ja"


def test_bind_app_dialog_empty_envs_group_preview_and_ast_advisor(qtbot, tmp_path: Path) -> None:
    script = tmp_path / "vision_script.py"
    script.write_text("import sys\nimport cv2\nsys.path.append('.')\nprint('hi')\n", encoding="utf-8")
    dlg = BindAppDialog([], LIGHT_TOKENS, initial_path=script)
    qtbot.addWidget(dlg)
    dlg.show()

    assert dlg.advanced_section.is_expanded() is False
    assert dlg.env_mode_combo.currentData() == "isolated_new"
    assert dlg.ok_btn.isEnabled()
    assert dlg.standardize_btn.isEnabled()
    assert "opencv-python" in dlg.advisor_lbl.text()
    assert "sys.path" in dlg.advisor_lbl.text()

    dlg.advanced_section.set_expanded(True)
    dlg.env_mode_combo.setCurrentIndex(dlg.env_mode_combo.findData("group_key"))
    assert not dlg.ok_btn.isEnabled()
    dlg.group_name_edit.setText("optics-lab")
    secret = "NeverEchoThisKey_123"
    dlg.group_key_edit.setText(secret)
    assert dlg.ok_btn.isEnabled()
    expected_id = compute_env_group_id("optics-lab", secret)
    assert expected_id in dlg.group_preview_lbl.text()
    assert secret not in dlg.group_preview_lbl.text()

    req = dlg.build_request()
    assert req.env_mode == "group_key"
    assert req.env_id == expected_id
    assert req.auto_create_env is True


def test_standardize_preview_dialog_skip_and_apply_manifest(qtbot, tmp_path: Path) -> None:
    script = tmp_path / "sample.py"
    script.write_text("import yaml\nprint('ok')\n", encoding="utf-8")
    prop_a = advisor.build_manifest_proposal(script, app_id="sample-app", display_name="Sample", dependencies=["PyYAML"])
    prop_b = advisor.build_pep723_proposal(script, dependencies=["PyYAML"])

    dlg_skip = StandardizePreviewDialog(prop_a, prop_b, LIGHT_TOKENS)
    qtbot.addWidget(dlg_skip)
    dlg_skip.show()
    assert "sample-app" in dlg_skip.diff_view.toPlainText()
    dlg_skip.rb_pep723.setChecked(True)
    assert "# /// script" in dlg_skip.diff_view.toPlainText()
    assert dlg_skip.backup_note.isVisible()
    dlg_skip.rb_skip.setChecked(True)
    assert not dlg_skip.backup_note.isVisible()
    dlg_skip._on_apply()
    assert not (tmp_path / "labenv.manifest.json").exists()

    dlg_apply = StandardizePreviewDialog(prop_a, prop_b, LIGHT_TOKENS)
    qtbot.addWidget(dlg_apply)
    dlg_apply.rb_manifest.setChecked(True)
    dlg_apply._on_apply()
    assert (tmp_path / "labenv.manifest.json").is_file()
    assert dlg_apply.applied_path == tmp_path / "labenv.manifest.json"


def test_elevated_package_dialog_pep668_gate(qtbot, tmp_path: Path) -> None:
    sys_root = tmp_path / "sys_py"
    py_bin = sys_root / "bin" / "python3"
    py_bin.parent.mkdir(parents=True)
    py_bin.write_text("", encoding="utf-8")
    marker = sys_root / "lib" / "python3.12" / "EXTERNALLY-MANAGED"
    marker.parent.mkdir(parents=True)
    marker.write_text("[externally-managed]\n", encoding="utf-8")

    dlg = ElevatedPackageDialog(py_bin, LIGHT_TOKENS)
    qtbot.addWidget(dlg)
    assert dlg.pep668_banner is not None and dlg.pep668_check is not None
    assert not dlg.ok_btn.isEnabled()
    dlg.pkgs_edit.setText("requests>=2.31")
    assert not dlg.ok_btn.isEnabled()
    dlg.pep668_check.setChecked(True)
    assert dlg.ok_btn.isEnabled()
    assert dlg.build_request().allow_break_system_packages is True
    assert dlg.build_request().packages == ("requests>=2.31",)


def test_merge_envs_dialog_distinct_validation(qtbot, tmp_path: Path) -> None:
    broker = LabEnvBroker(data_root=tmp_path / "data")
    e1 = broker.create_environment("env-one")
    e2 = broker.create_environment("env-two")

    dlg = MergeEnvsDialog([e1, e2], LIGHT_TOKENS, initial_source="env-one")
    qtbot.addWidget(dlg)
    assert dlg.ok_btn.isEnabled()
    dlg.target_combo.setCurrentIndex(dlg.target_combo.findData("env-one"))
    assert not dlg.ok_btn.isEnabled()
    dlg.target_combo.setCurrentIndex(dlg.target_combo.findData("env-two"))
    assert dlg.ok_btn.isEnabled()
    dlg.delete_source_check.setChecked(True)
    req = dlg.build_request()
    assert req.source_env_id == "env-one"
    assert req.target_env_id == "env-two"
    assert req.delete_source is True


def test_system_python_panel_elevated_gate_and_shared_batch_selection(qtbot, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("labenv.ui.views.envs.system_python_panel.discover_system_pythons", lambda: [])
    monkeypatch.setattr("labenv.ui.views.envs.system_python_panel.discover_cli_tools", lambda: [])
    monkeypatch.setattr("labenv.ui.views.envs.system_python_panel.deep_list_packages", lambda _u, _e: [])
    win, _broker = _window(qtbot, tmp_path)
    win.switch_page(1)
    win.envs_view.switch_segment(1)
    sys_panel = win.envs_view.system_panel
    pkg_panel = sys_panel.pkg_panel

    sys_panel.set_items(
        [
            scanner.ScannedEnv(path=str(tmp_path / "ok-sys"), python_version="3.12.0", disk_bytes=0, broken=False, isolated_from_manager=True, kind="system_python", source="fixed_path", executable=str(tmp_path / "ok-sys" / "python")),
            scanner.ScannedEnv(path=str(tmp_path / "broken-sys"), python_version="3.12.0", disk_bytes=0, broken=True, isolated_from_manager=True, kind="system_python", source="fixed_path", executable=str(tmp_path / "broken-sys" / "python")),
            scanner.ScannedEnv(path=str(tmp_path / "self-sys"), python_version="3.12.0", disk_bytes=0, broken=False, isolated_from_manager=False, kind="system_python", source="fixed_path", executable=sys.executable),
            scanner.ScannedEnv(path=str(tmp_path / "pipx-ruff"), python_version="3.12.0", disk_bytes=0, broken=False, isolated_from_manager=True, kind="pipx_tool", source="pipx", tool_name="ruff", executable=str(tmp_path / "pipx-ruff" / "python")),
        ]
    )
    for row, should_enable in enumerate([True, False, False, False]):
        sys_panel.sys_table.selectRow(row)
        assert pkg_panel.elevated_btn.isEnabled() is should_enable

    sys_panel.sys_table.selectRow(0)
    qtbot.waitUntil(lambda: not win.task_runner.has_active_tasks(), timeout=5000)
    pkg_panel.set_packages(
        [
            InstalledPackage("pip", "pip", "24.2", "orphan", (), "global"),
            InstalledPackage("setuptools", "setuptools", "75.0", "orphan", (), "global"),
            InstalledPackage("wheel", "wheel", "0.44", "orphan", (), "global"),
            InstalledPackage("numpy", "numpy", "2.1.0", "orphan", (), "global"),
            InstalledPackage("black", "black", "24.10.0", "orphan", (), "user_site"),
        ]
    )
    assert pkg_panel.pkg_table.columnCount() == 3
    assert not pkg_panel.batch_remove_btn.isEnabled()
    pkg_panel.select_third_party_packages()
    assert pkg_panel.checked_packages() == [("numpy", "global"), ("black", "user_site")]
    assert pkg_panel.batch_remove_btn.isEnabled()
    assert "(2)" in pkg_panel.batch_remove_btn.text()
    pkg_panel.clear_selection()
    assert pkg_panel.checked_packages() == []
    assert not pkg_panel.batch_remove_btn.isEnabled()

    for code in SUPPORTED_LOCALES:
        win.lang_combo.setCurrentIndex(win.lang_combo.findData(code))
        c = load_locale_catalog(code)
        assert pkg_panel.select_third_party_btn.text() == c["elevated.select_3p_btn"]
        assert pkg_panel.elevated_btn.text() == c["elevated.btn"]
        assert pkg_panel.pkg_table.horizontalHeaderItem(2).text() == c["envs.host_col.scope"]
        assert win.envs_view.managed_panel.merge_btn.text() == c["envs.merge_btn"]


def test_elevated_dialog_batch_mode_protected_gate_and_error_dialog(qtbot, tmp_path: Path) -> None:
    from labenv.core.elevated import ElevatedResult

    fake_py = tmp_path / "sys_py" / "bin" / "python3"
    fake_py.parent.mkdir(parents=True)
    fake_py.write_text("", encoding="utf-8")

    dlg_batch = ElevatedPackageDialog(
        fake_py, LIGHT_TOKENS, initial_action="uninstall",
        batch_packages=[("numpy", "global"), ("black", "user_site")],
    )
    qtbot.addWidget(dlg_batch)
    assert not dlg_batch.action_combo.isEnabled()
    assert dlg_batch.ok_btn.isEnabled()
    assert not dlg_batch.protected_banner.isVisible()
    req = dlg_batch.build_request()
    assert req.global_packages == ("numpy",) and req.user_site_packages == ("black",)

    dlg_prot = ElevatedPackageDialog(
        fake_py, LIGHT_TOKENS, initial_action="uninstall",
        batch_packages=[("pip", "global"), ("numpy", "global")],
    )
    qtbot.addWidget(dlg_prot)
    assert not dlg_prot.protected_banner.isHidden()
    assert not dlg_prot.ok_btn.isEnabled()
    dlg_prot.protected_check.setChecked(True)
    assert dlg_prot.ok_btn.isEnabled()

    secret = "ghp_0123456789abcdef0123456789abcdef"
    res = ElevatedResult(
        succeeded=False, cancelled=False, returncode=1, stdout=f"token={secret}",
        stderr="error: No solution found", command=("uv", "pip", "uninstall", "--system", "numpy"),
        message="No solution found",
    )
    err_dlg = ElevatedErrorDialog(res, LIGHT_TOKENS)
    qtbot.addWidget(err_dlg)
    txt = err_dlg.details_view.toPlainText()
    assert "--system" in txt and "Exit Code: 1" in txt and "No solution found" in txt and secret not in txt

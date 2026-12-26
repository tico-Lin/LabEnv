"""Offscreen pytest-qt tests for Route B GUI features."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from labenv.core import advisor, scanner
from labenv.core.broker import LabEnvBroker
from labenv.core.i18n import SUPPORTED_LOCALES, load_locale_catalog
from labenv.core.provisioner import compute_env_group_id
from labenv.ui.theme.manager import ThemeManager
from labenv.ui.theme.tokens import LIGHT_TOKENS
from labenv.ui.views.dialogs.bind_app_dialog import BindAppDialog
from labenv.ui.views.dialogs.elevated_pkg_dialog import ElevatedPackageDialog
from labenv.ui.views.dialogs.merge_envs_dialog import MergeEnvsDialog
from labenv.ui.views.dialogs.standardize_dialog import StandardizePreviewDialog
from labenv.ui.views.main_window import MainWindow


def _window(qtbot, tmp_path: Path) -> tuple[MainWindow, LabEnvBroker]:
    broker = LabEnvBroker(data_root=tmp_path / "data")
    tm = ThemeManager(initial_mode="light")
    tm.apply()
    win = MainWindow(broker, tm)
    qtbot.addWidget(win)
    win.show()
    return win, broker


def test_main_window_simple_and_pro_mode_persistence_and_i18n(qtbot, tmp_path: Path) -> None:
    win, broker = _window(qtbot, tmp_path)

    # Defaults to Simple mode (package tabs STAY visible; only advanced/debug controls hidden)
    assert broker.settings.ui_mode == "simple"
    assert not win.pro_mode_check.isChecked()
    assert not win.offline_check.isVisible()
    assert not win.export_diag_btn.isVisible()
    assert not win.envs_view.tabs.isHidden()
    assert not win.envs_view.merge_btn.isVisible()
    assert not win.apps_view.ext_table.isVisible()
    assert not win.updates_view.rollback_btn.isVisible()
    assert not win.terminal_drawer._expanded

    # Toggle Pro Mode on -> persists ui_mode="advanced" and reveals advanced controls
    win.pro_mode_check.setChecked(True)
    assert broker.settings.ui_mode == "advanced"
    saved = json.loads(broker.paths.settings_json.read_text(encoding="utf-8"))
    assert saved["ui_mode"] == "advanced"
    assert win.offline_check.isVisible()
    assert win.export_diag_btn.isVisible()
    assert win.apps_view.ext_table.isVisible()
    assert not win.envs_view.tabs.isHidden()
    assert not win.envs_view.merge_btn.isHidden()
    assert not win.updates_view.rollback_btn.isHidden()
    assert win.terminal_drawer._expanded
    win.switch_page(1)
    assert win.envs_view.tabs.isVisible()
    assert win.envs_view.merge_btn.isVisible()
    win.switch_page(2)
    assert win.updates_view.rollback_btn.isVisible()

    # Verify 7-locale retranslation of Route B labels
    for code in SUPPORTED_LOCALES:
        win.lang_combo.setCurrentIndex(win.lang_combo.findData(code))
        c = load_locale_catalog(code)
        assert win.pro_mode_check.text() == c["ui_mode.advanced_label"]
        assert win.envs_view.merge_btn.text() == c["envs.merge_btn"]
        assert win.envs_view.host_elevated_btn.text() == c["elevated.btn"]


def test_qcombobox_qss_complete_for_light_and_dark_themes() -> None:
    from labenv.ui.theme.stylesheet import build_stylesheet
    from labenv.ui.theme.tokens import DARK_TOKENS

    for tokens in (LIGHT_TOKENS, DARK_TOKENS):
        qss = build_stylesheet(tokens)
        assert "QComboBox::drop-down" in qss
        assert "QComboBox::down-arrow" in qss
        assert "QComboBox QAbstractItemView" in qss
        assert "QComboBox QAbstractItemView::item" in qss


def test_lang_combo_surfaces_save_failure_and_retranslates_cwd_policy(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    win, broker = _window(qtbot, tmp_path)
    broker.create_environment("e1")
    script = tmp_path / "demo.py"
    script.write_text("print('hi')\n", encoding="utf-8")
    broker.bind_target(script, env_id="e1", app_id="demo-app", sync_dependencies=False)
    win.apps_vm.refresh()
    assert win.apps_view.apps_table.item(0, 5).text() == load_locale_catalog("en")["cwd_policy.caller"]

    def _boom(_path):
        raise PermissionError("read-only settings.json")

    monkeypatch.setattr(broker.settings, "save", _boom)
    zh_idx = win.lang_combo.findData("zh-TW")
    win.lang_combo.setCurrentIndex(zh_idx)
    win.lang_combo.activated.emit(zh_idx)

    # UI still switches live AND save failure is surfaced visibly (never swallowed!)
    assert win.language_manager.locale == "zh-TW"
    assert win.apps_view.apps_table.item(0, 5).text() == load_locale_catalog("zh-TW")["cwd_policy.caller"]
    assert "read-only settings.json" in win.statusBar().currentMessage()
    win.terminal_drawer.flush_now()
    assert "read-only settings.json" in win.terminal_drawer.console.toPlainText()


def test_gui_initial_language_not_overridden_by_labenv_lang(monkeypatch) -> None:
    from labenv.ui.app import resolve_gui_initial_language
    from labenv.ui.i18n import LanguageManager

    monkeypatch.setenv("LABENV_LANG", "fr")
    # Explicit settings.language must win over residual LABENV_LANG
    assert resolve_gui_initial_language(None, "zh-TW") == "zh-TW"
    lm = LanguageManager(initial_mode=resolve_gui_initial_language(None, "zh-TW"))
    assert lm.locale == "zh-TW"
    # settings.language == "system" honors LABENV_LANG
    lm_sys = LanguageManager(initial_mode=resolve_gui_initial_language(None, "system"))
    assert lm_sys.locale == "fr"
    # Explicit CLI --lang overrides settings.language
    assert resolve_gui_initial_language("ja", "zh-TW") == "ja"



def test_bind_app_dialog_empty_envs_group_preview_and_ast_advisor(qtbot, tmp_path: Path) -> None:
    script = tmp_path / "vision_script.py"
    script.write_text(
        "import sys\nimport cv2\nsys.path.append('.')\nprint('hi')\n",
        encoding="utf-8",
    )
    dlg = BindAppDialog([], LIGHT_TOKENS, initial_path=script)
    qtbot.addWidget(dlg)
    dlg.show()

    # Empty envs defaults to isolated_new and enables OK
    assert dlg.env_mode_combo.currentData() == "isolated_new"
    assert dlg.ok_btn.isEnabled()
    assert dlg.standardize_btn.isEnabled()
    assert "opencv-python" in dlg.advisor_lbl.text()
    assert "sys.path" in dlg.advisor_lbl.text()

    # Switch to group_key -> validates and shows live hashed env_id without plaintext secret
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

    # Skip leaves disk untouched
    dlg_skip = StandardizePreviewDialog(prop_a, prop_b, LIGHT_TOKENS)
    qtbot.addWidget(dlg_skip)
    dlg_skip.show()
    assert "labenv.manifest.json" in dlg_skip.diff_view.toPlainText() or "sample-app" in dlg_skip.diff_view.toPlainText()
    dlg_skip.rb_pep723.setChecked(True)
    assert "# /// script" in dlg_skip.diff_view.toPlainText()
    assert dlg_skip.backup_note.isVisible()
    dlg_skip.rb_skip.setChecked(True)
    assert not dlg_skip.backup_note.isVisible()
    dlg_skip._on_apply()
    assert not (tmp_path / "labenv.manifest.json").exists()

    # Apply Option A writes labenv.manifest.json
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
    assert dlg.pep668_banner is not None
    assert dlg.pep668_check is not None
    assert not dlg.ok_btn.isEnabled()

    dlg.pkgs_edit.setText("requests>=2.31")
    # Still disabled until PEP 668 acknowledgment checkbox is ticked
    assert not dlg.ok_btn.isEnabled()
    dlg.pep668_check.setChecked(True)
    assert dlg.ok_btn.isEnabled()
    req = dlg.build_request()
    assert req.allow_break_system_packages is True
    assert req.packages == ("requests>=2.31",)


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


def test_scan_dialog_elevated_button_only_for_healthy_isolated_system_python(qtbot, tmp_path: Path) -> None:
    win, _broker = _window(qtbot, tmp_path)
    dlg = win.envs_view.open_scan_dialog()
    dlg._results = [
        scanner.ScannedEnv(
            path=str(tmp_path / "ok-sys"), python_version="3.12.0", disk_bytes=0,
            broken=False, isolated_from_manager=True, kind="system_python",
            source="fixed_path", executable=str(tmp_path / "ok-sys" / "python"),
        ),
        scanner.ScannedEnv(
            path=str(tmp_path / "broken-sys"), python_version="3.12.0", disk_bytes=0,
            broken=True, isolated_from_manager=True, kind="system_python",
            source="fixed_path", executable=str(tmp_path / "broken-sys" / "python"),
        ),
        scanner.ScannedEnv(
            path=str(tmp_path / "self-sys"), python_version="3.12.0", disk_bytes=0,
            broken=False, isolated_from_manager=False, kind="system_python",
            source="fixed_path", executable=sys.executable,
        ),
        scanner.ScannedEnv(
            path=str(tmp_path / "ok-venv"), python_version="3.12.0", disk_bytes=0,
            broken=False, isolated_from_manager=True, kind="venv",
            source="quick_scan", executable=str(tmp_path / "ok-venv" / "python"),
        ),
        scanner.ScannedEnv(
            path=str(tmp_path / "conda-env"), python_version="3.11.0", disk_bytes=0,
            broken=False, isolated_from_manager=True, kind="conda",
            source="quick_scan", executable=str(tmp_path / "conda-env" / "python"),
        ),
        scanner.ScannedEnv(
            path=str(tmp_path / "pipx-ruff"), python_version="3.12.0", disk_bytes=0,
            broken=False, isolated_from_manager=True, kind="pipx_tool",
            source="pipx", tool_name="ruff", executable=str(tmp_path / "pipx-ruff" / "python"),
        ),
        scanner.ScannedEnv(
            path=str(tmp_path / "uv-httpie"), python_version="3.12.0", disk_bytes=0,
            broken=False, isolated_from_manager=True, kind="uv_tool",
            source="uv_tool", tool_name="httpie", executable=str(tmp_path / "uv-httpie" / "python"),
        ),
    ]
    dlg._render()
    expected = [True, False, False, False, False, False, False]
    for row, should_enable in enumerate(expected):
        dlg.table.selectRow(row)
        assert dlg.elevated_pkg_btn.isEnabled() is should_enable
        assert dlg.pkg_view.isHidden() is should_enable
    dlg.close()


def test_elevated_dialog_batch_mode_protected_gate_and_error_dialog(qtbot, tmp_path: Path) -> None:
    from labenv.core.elevated import ElevatedResult
    from labenv.ui.views.dialogs.elevated_pkg_dialog import ElevatedErrorDialog

    fake_py = tmp_path / "sys_py" / "bin" / "python3"
    fake_py.parent.mkdir(parents=True)
    fake_py.write_text("", encoding="utf-8")

    # Batch mode splits global vs user-site and locks action to uninstall.
    dlg_batch = ElevatedPackageDialog(
        fake_py,
        LIGHT_TOKENS,
        initial_action="uninstall",
        batch_packages=[("numpy", "global"), ("black", "user_site")],
    )
    qtbot.addWidget(dlg_batch)
    assert not dlg_batch.action_combo.isEnabled()
    assert dlg_batch.action_combo.currentData() == "uninstall"
    assert dlg_batch.ok_btn.isEnabled()
    assert not dlg_batch.protected_banner.isVisible()
    req = dlg_batch.build_request()
    assert req.global_packages == ("numpy",)
    assert req.user_site_packages == ("black",)
    assert req.allow_protected_packages is False

    # Protected core package (pip/setuptools/wheel) gates OK button until explicitly acknowledged.
    dlg_prot = ElevatedPackageDialog(
        fake_py,
        LIGHT_TOKENS,
        initial_action="uninstall",
        batch_packages=[("pip", "global"), ("numpy", "global")],
    )
    qtbot.addWidget(dlg_prot)
    assert not dlg_prot.protected_banner.isHidden()
    assert not dlg_prot.ok_btn.isEnabled()
    dlg_prot.protected_check.setChecked(True)
    assert dlg_prot.ok_btn.isEnabled()
    assert dlg_prot.build_request().allow_protected_packages is True

    # Error dialog displays redacted diagnostic details.
    secret = "ghp_0123456789abcdef0123456789abcdef"
    res = ElevatedResult(
        succeeded=False,
        cancelled=False,
        returncode=1,
        stdout=f"token={secret}",
        stderr="error: No solution found",
        command=("uv", "pip", "uninstall", "--system", "numpy"),
        message="No solution found",
    )
    err_dlg = ElevatedErrorDialog(res, LIGHT_TOKENS)
    qtbot.addWidget(err_dlg)
    txt = err_dlg.details_view.toPlainText()
    assert "--system" in txt
    assert "Exit Code: 1" in txt
    assert "No solution found" in txt
    assert secret not in txt


def test_envs_view_and_scan_dialog_batch_checkbox_selection_and_i18n(qtbot, tmp_path: Path) -> None:
    from labenv.core.models import HostPythonInfo, InstalledPackage

    win, _broker = _window(qtbot, tmp_path)
    host = HostPythonInfo(
        key="fixed:3.12",
        version="3.12.8",
        path=tmp_path / "sys_py" / "python",
        implementation="cpython",
        is_managed_by_uv=False,
    )
    win.envs_view._on_host_pythons_loaded([host])
    win.envs_view._on_host_packages_loaded(
        str(host.path),
        [
            InstalledPackage(name="pip", normalized_name="pip", version="24.2", role="orphan", claimed_by=(), scope="global"),
            InstalledPackage(name="setuptools", normalized_name="setuptools", version="75.0", role="orphan", claimed_by=(), scope="global"),
            InstalledPackage(name="wheel", normalized_name="wheel", version="0.44", role="orphan", claimed_by=(), scope="global"),
            InstalledPackage(name="numpy", normalized_name="numpy", version="2.1.0", role="orphan", claimed_by=(), scope="global"),
            InstalledPackage(name="black", normalized_name="black", version="24.10.0", role="orphan", claimed_by=(), scope="user_site"),
        ],
    )
    assert win.envs_view.host_pkg_table.columnCount() == 3
    assert not win.envs_view.host_batch_remove_btn.isEnabled()

    # Select all 3rd-party skips pip / setuptools / wheel.
    win.envs_view.select_host_third_party_packages()
    assert win.envs_view._checked_host_packages() == [
        ("numpy", "global"),
        ("black", "user_site"),
    ]
    assert win.envs_view.host_batch_remove_btn.isEnabled()
    assert "(2)" in win.envs_view.host_batch_remove_btn.text()

    # Clear selection resets count to 0 and disables button.
    win.envs_view.clear_host_package_selection()
    assert win.envs_view._checked_host_packages() == []
    assert not win.envs_view.host_batch_remove_btn.isEnabled()

    # ScanDialog batch selection for system_python + 7-locale retranslation.
    dlg = win.envs_view.open_scan_dialog()
    dlg._results = [
        scanner.ScannedEnv(
            path=str(tmp_path / "ok-sys"), python_version="3.12.8", disk_bytes=0,
            broken=False, isolated_from_manager=True, kind="system_python",
            source="fixed_path", executable=str(tmp_path / "ok-sys" / "python"),
        ),
    ]
    dlg._render()
    dlg.table.selectRow(0)
    assert not dlg.pkg_batch_widget.isHidden()
    assert not dlg.pkg_table.isHidden()
    assert dlg.pkg_view.isHidden()
    dlg._populate_pkg_table(
        [
            {"name": "pip", "version": "24.2", "scope": "global"},
            {"name": "scipy", "version": "1.14.1", "scope": "global"},
            {"name": "pytest", "version": "8.3.0", "scope": "user_site"},
        ]
    )
    dlg.select_third_party_packages()
    assert dlg._checked_packages() == [("scipy", "global"), ("pytest", "user_site")]
    for code in SUPPORTED_LOCALES:
        win.lang_combo.setCurrentIndex(win.lang_combo.findData(code))
        c = load_locale_catalog(code)
        assert win.envs_view.host_select_third_party_btn.text() == c["elevated.select_3p_btn"]
        assert dlg.select_third_party_btn.text() == c["elevated.select_3p_btn"]
        assert dlg.pkg_table.horizontalHeaderItem(2).text() == c["envs.host_col.scope"]
    dlg.close()


"""Headless pytest-qt tests dedicated to Generation 2 UI Overhaul."""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtWidgets import QApplication

from labenv.core import scanner
from labenv.core.broker import LabEnvBroker
from labenv.core.i18n import SUPPORTED_LOCALES, load_locale_catalog
from labenv.core.models import InstalledPackage, UpdateCheckResult
from labenv.ui.theme.manager import ThemeManager
from labenv.ui.theme.stylesheet import build_stylesheet
from labenv.ui.theme.tokens import DARK_TOKENS, LIGHT_TOKENS
from labenv.ui.views.dialogs.bind_app_dialog import BindAppDialog
from labenv.ui.views.main_window import MainWindow
from labenv.ui.widgets.empty_state import EmptyStateWidget


def _window(qtbot, tmp_path: Path) -> tuple[MainWindow, LabEnvBroker]:
    broker = LabEnvBroker(data_root=tmp_path / "data")
    tm = ThemeManager(initial_mode="light")
    tm.apply()
    win = MainWindow(broker, tm, confirm_close_callback=lambda _items: True)
    qtbot.addWidget(win)
    win.show()
    return win, broker


def test_gen2_four_page_navigation_no_pro_mode_and_updates_badge(qtbot, tmp_path: Path) -> None:
    win, _broker = _window(qtbot, tmp_path)
    assert not hasattr(win, "pro_mode_check")
    assert win.stack.count() == 4
    assert len(win._nav_buttons) == 4

    for idx in (0, 1, 2, 3):
        win.switch_page(idx)
        assert win.stack.currentIndex() == idx

    rows = win.updates_vm.refresh_targets()
    mgr_row = next(r for r in rows if r.target_type == "manager" and r.target_id == "labenv-manager")
    assert mgr_row.github_repo == "tico-Lin/LabEnv"

    # Simulate an available update -> nav_updates shows count badge (1)
    chk = UpdateCheckResult(
        target_type="manager",
        target_id="labenv-manager",
        github_repo="tico-Lin/LabEnv",
        status="update_available",
        current_version="0.2.2",
        latest_version="0.3.0",
    )
    win.updates_vm._last_checks[("manager", "labenv-manager")] = chk
    win.updates_vm.check_completed.emit(chk)
    assert "(1)" in win.nav_updates.text()


def test_gen2_actionable_empty_states_in_apps_and_envs(qtbot, tmp_path: Path) -> None:
    win, broker = _window(qtbot, tmp_path)

    # AppsView shows actionable empty state when 0 apps exist
    assert win.apps_view.body_stack.currentIndex() == 0
    assert win.apps_view.empty_state.action_btn.isVisible()

    # ManagedEnvsPanel shows actionable empty state when 0 envs exist
    win.switch_page(1)
    assert win.envs_view.managed_panel.left_stack.currentIndex() == 0
    assert win.envs_view.managed_panel.left_empty.action_btn.isVisible()

    # Adding an env + app switches both views to Master-Detail splitter
    broker.create_environment("e1")
    script = tmp_path / "demo.py"
    script.write_text("print('ok')\n", encoding="utf-8")
    broker.bind_target(script, env_id="e1", app_id="demo-app", sync_dependencies=False)
    win.envs_vm.refresh_envs()
    win.apps_vm.refresh()

    assert win.envs_view.managed_panel.left_stack.currentIndex() == 1
    win.switch_page(0)
    assert win.apps_view.body_stack.currentIndex() == 1
    assert win.apps_view.apps_table.rowCount() == 1


def test_gen2_bind_app_dialog_collapsed_advanced_and_group_summary(qtbot, tmp_path: Path) -> None:
    script = tmp_path / "grouped.py"
    script.write_text(
        """# /// script
# dependencies = ["requests>=2.31"]
# [tool.labenv]
# app_id = "grouped-tool"
# display_name = "Grouped Tool"
# env_group = "optics-lab"
# ///
print("ok")
""",
        encoding="utf-8",
    )
    dlg = BindAppDialog([], LIGHT_TOKENS, initial_path=script)
    qtbot.addWidget(dlg)
    dlg.show()

    assert dlg.advanced_section.is_expanded() is False
    assert dlg.env_mode_combo.currentData() == "isolated_new"
    assert "Grouped Tool" in dlg.summary_lbl.text()
    assert "optics-lab" in dlg.summary_lbl.text()
    assert dlg.ok_btn.isEnabled() is True

    dlg.advanced_section.set_expanded(True)
    assert dlg.advanced_section.is_expanded() is True
    assert dlg.app_id_edit.isVisible() is True


def test_gen2_envs_three_segments_and_disk_scan_jump(qtbot, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("labenv.ui.views.envs.system_python_panel.deep_list_packages", lambda _u, _e: [])
    win, _broker = _window(qtbot, tmp_path)
    win.switch_page(1)
    assert win.envs_view.segment_stack.count() == 3

    sys_path = str(tmp_path / "sys-py")
    sys_exe = str(tmp_path / "sys-py" / "python")
    item = scanner.ScannedEnv(
        path=sys_path,
        python_version="3.12.8",
        disk_bytes=0,
        broken=False,
        isolated_from_manager=True,
        kind="system_python",
        source="fixed_path",
        executable=sys_exe,
    )
    win.envs_view.system_panel.set_items([item])
    win.envs_view.disk_scan_panel._results = [item]
    win.envs_view.disk_scan_panel._render()

    win.envs_view.switch_segment(2)
    win.envs_view.disk_scan_panel.table.selectRow(0)
    assert win.envs_view.disk_scan_panel.goto_sys_btn.isVisible() is True

    # Clicking "Manage in System Python" switches to segment 1 and selects the matching row
    win.envs_view.disk_scan_panel.goto_sys_btn.click()
    assert win.envs_view.segment_stack.currentIndex() == 1
    assert win.envs_view.system_panel.sys_table.currentRow() == 0
    qtbot.waitUntil(lambda: not win.task_runner.has_active_tasks(), timeout=5000)

    # Shared SystemPackagePanel handles selection + 3rd-party filter
    panel = win.envs_view.system_panel.pkg_panel
    panel.set_target(Path(sys_exe), label="Python 3.12.8", manageable=True)
    panel.set_packages(
        [
            InstalledPackage("pip", "pip", "24.2", "orphan", (), "global"),
            InstalledPackage("numpy", "numpy", "2.1.0", "orphan", (), "global"),
            InstalledPackage("pytest", "pytest", "8.3.0", "orphan", (), "user_site"),
        ]
    )
    panel.select_third_party_packages()
    assert panel.checked_packages() == [("numpy", "global"), ("pytest", "user_site")]


def test_gen2_activity_bar_default_collapsed_and_auto_opens_on_failure(qtbot, tmp_path: Path) -> None:
    win, _broker = _window(qtbot, tmp_path)
    assert win.terminal_drawer.isVisible() is False

    win.toggle_logs_drawer()
    assert win.terminal_drawer.isVisible() is True
    win.toggle_logs_drawer()
    assert win.terminal_drawer.isVisible() is False

    def _boom(_ctx):
        raise RuntimeError("GEN2_AUTO_OPEN_ERR")

    win.task_runner.submit("Failing task", _boom)
    qtbot.waitUntil(
        lambda: win.terminal_drawer.isVisible() and not win.task_runner.has_active_tasks(),
        timeout=5000,
    )
    assert "GEN2_AUTO_OPEN_ERR" in win.terminal_drawer.console.toPlainText()


def test_gen2_settings_view_seven_language_retranslation(qtbot, tmp_path: Path) -> None:
    win, _broker = _window(qtbot, tmp_path)
    win.switch_page(3)
    for code in SUPPORTED_LOCALES:
        win.lang_combo.setCurrentIndex(win.lang_combo.findData(code))
        c = load_locale_catalog(code)
        assert win.settings_view.title_lbl.text() == c["settings.title"]
        assert win.settings_view.sec_appearance_lbl.text() == c["settings.sec.appearance"]
        assert win.settings_view.sec_network_lbl.text() == c["settings.sec.network"]
        assert win.settings_view.sec_diag_lbl.text() == c["settings.sec.diagnostics"]
        assert win.toggle_log_btn.text() == c["activity.view_logs"]


def test_gen2_stylesheet_transparent_labels_and_no_global_qwidget_bg() -> None:
    for tokens in (LIGHT_TOKENS, DARK_TOKENS):
        qss = build_stylesheet(tokens)
        m = re.search(r"(?m)^QWidget\s*\{([^}]*)\}", qss)
        assert m is not None
        qwidget_block = m.group(1)
        assert "background-color" not in qwidget_block
        assert tokens.bg_canvas not in qwidget_block

        # Explicit canvas containers receive bg_canvas
        m_canvas = re.search(r"(?ms)^QMainWindow,[^{]*\{([^}]*)\}", qss)
        assert m_canvas is not None
        canvas_header = m_canvas.group(0).split("{", 1)[0]
        for selector in (
            "QMainWindow",
            "QDialog",
            "QStackedWidget",
            "QScrollArea",
            "QSplitter",
            "QWidget#CentralRoot",
            "QWidget#ScrollContent",
        ):
            assert selector in canvas_header
        assert f"background-color: {tokens.bg_canvas};" in m_canvas.group(1)

        # Lightweight text/check controls are transparent
        m_trans = re.search(r"(?ms)^QLabel,[^{]*\{([^}]*)\}", qss)
        assert m_trans is not None
        trans_header = m_trans.group(0).split("{", 1)[0]
        for selector in ("QLabel", "QCheckBox", "QRadioButton"):
            assert selector in trans_header
        assert "background-color: transparent;" in m_trans.group(1)

        # Exact-class .QWidget selector used inside cards so buttons/inputs keep their own backgrounds
        assert "QFrame#Card .QWidget" in qss
        assert "QFrame#Card QWidget" not in qss
        assert "QFrame#EmptyStateCard .QWidget" in qss
        assert "QFrame#CollapsibleSection .QWidget" in qss
        assert "QFrame#ActivityBar .QWidget" in qss


def test_gen2_empty_state_multiline_cjk_not_clipped(qtbot) -> None:
    c = load_locale_catalog("zh-TW")
    widget = EmptyStateWidget(
        "apps",
        LIGHT_TOKENS,
        title=c["apps.empty.title"],
        description=c["apps.empty.desc"],
        action_text=c["apps.bind_btn"],
    )
    qtbot.addWidget(widget)
    widget.resize(360, 260)
    widget.show()
    qtbot.waitExposed(widget)
    QApplication.processEvents()

    assert widget.desc_lbl.height() >= widget.desc_lbl.sizeHint().height()
    assert widget.desc_lbl.height() >= widget.desc_lbl.heightForWidth(widget.desc_lbl.width())

    widget.adjustSize()
    QApplication.processEvents()
    assert widget.desc_lbl.height() >= widget.desc_lbl.sizeHint().height()


def test_gen2_bind_app_dialog_optional_dependencies_checkboxes(qtbot, tmp_path: Path) -> None:
    script = tmp_path / "microscope_studio.py"
    script.write_text(
        """# /// script
# dependencies = ["requests>=2.31"]
# [tool.labenv]
# app_id = "microscope-studio"
# display_name = "Microscope Studio"
# [tool.labenv.optional_dependencies]
# science_tiff = ["tifffile>=2023.7,<2027.0"]
# cv = ["opencv-python>=4.8"]
# ocr = ["pytesseract>=0.3"]
# ///
print("ok")
""",
        encoding="utf-8",
    )
    dlg = BindAppDialog([], LIGHT_TOKENS, initial_path=script)
    qtbot.addWidget(dlg)
    dlg.show()

    assert dlg.opt_card.isVisible() is True
    assert set(dlg._opt_checks.keys()) == {"science-tiff", "cv", "ocr"}
    for cb, _specs in dlg._opt_checks.values():
        assert cb.isChecked() is False

    dlg._opt_checks["science-tiff"][0].setChecked(True)
    dlg._opt_checks["ocr"][0].setChecked(True)
    req = dlg.build_request()
    assert "tifffile<2027.0,>=2023.7" in req.extra_dependencies
    assert "pytesseract>=0.3" in req.extra_dependencies
    assert "opencv-python>=4.8" not in req.extra_dependencies


def test_gen2_apps_view_optional_dependencies_panel_and_i18n(qtbot, tmp_path: Path) -> None:
    win, broker = _window(qtbot, tmp_path)
    broker.create_environment("e1")

    opt_script = tmp_path / "microscope_studio.py"
    opt_script.write_text(
        """# /// script
# dependencies = ["requests>=2.31"]
# [tool.labenv]
# app_id = "microscope-studio"
# display_name = "Microscope Studio"
# [tool.labenv.optional_dependencies]
# science_tiff = ["tifffile>=2023.7,<2027.0"]
# cv = ["opencv-python>=4.8"]
# ocr = ["pytesseract>=0.3"]
# ///
print("ok")
""",
        encoding="utf-8",
    )
    plain_script = tmp_path / "plain_app.py"
    plain_script.write_text("print('plain')\n", encoding="utf-8")

    broker.bind_target(opt_script, env_id="e1", sync_dependencies=False)
    broker.bind_target(plain_script, env_id="e1", app_id="plain-app", sync_dependencies=False)
    win.apps_vm.refresh()
    win.switch_page(0)

    # Select microscope-studio -> opt_panel visible with 3 rows
    for row in range(win.apps_view.apps_table.rowCount()):
        it = win.apps_view.apps_table.item(row, 0)
        if it and it.data(256) == "microscope-studio":
            win.apps_view.apps_table.selectRow(row)
            break
    assert win.apps_view.opt_panel.isVisibleTo(win.apps_view) is True
    assert win.apps_view.opt_table.rowCount() == 3
    assert win.apps_view.install_opt_btn.isEnabled() is False

    # Checking a row enables Install Selected Extras button
    from PySide6.QtCore import Qt

    win.apps_view.opt_table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert win.apps_view.install_opt_btn.isEnabled() is True

    # Verify 7-language live retranslation
    for code in SUPPORTED_LOCALES:
        win.lang_combo.setCurrentIndex(win.lang_combo.findData(code))
        c = load_locale_catalog(code)
        assert win.apps_view.opt_lbl.text() == c["apps.optional_title"]
        assert win.apps_view.install_opt_btn.text() == c["apps.optional_install_btn"]
        assert win.apps_view.ext_hint_lbl.text() == c["apps.ext_hint"]

    # Select plain-app -> opt_panel hidden
    for row in range(win.apps_view.apps_table.rowCount()):
        it = win.apps_view.apps_table.item(row, 0)
        if it and it.data(256) == "plain-app":
            win.apps_view.apps_table.selectRow(row)
            break
    assert win.apps_view.opt_panel.isVisibleTo(win.apps_view) is False



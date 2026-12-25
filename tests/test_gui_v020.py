"""Offscreen GUI tests for v0.2.0: scan dialog, offline toggle, diagnostics export."""

from __future__ import annotations

import json
from pathlib import Path

from labenv.core.broker import LabEnvBroker
from labenv.core.i18n import SUPPORTED_LOCALES, load_locale_catalog
from labenv.ui.theme.manager import ThemeManager
from labenv.ui.views.main_window import MainWindow


def _window(qtbot, tmp_path: Path) -> tuple[MainWindow, LabEnvBroker]:
    broker = LabEnvBroker(data_root=tmp_path / "data")
    tm = ThemeManager(initial_mode="light")
    tm.apply()
    win = MainWindow(broker, tm)
    qtbot.addWidget(win)
    win.show()
    return win, broker


def test_scan_dialog_lists_broken_env_and_retranslates(qtbot, tmp_path: Path) -> None:
    win, _broker = _window(qtbot, tmp_path)
    venv = tmp_path / "proj" / ".venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "Scripts").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /nonexistent\nversion = 3.12.0\n", encoding="utf-8")

    dlg = win.envs_view.open_scan_dialog()
    dlg.scan_paths([tmp_path / "proj"])
    qtbot.waitUntil(lambda: dlg.table.rowCount() == 1, timeout=10000)
    dlg.wait_idle()
    cat = load_locale_catalog("en")
    assert dlg.table.item(0, 3).text() == cat["scan.state.broken"]
    assert dlg.packages_btn.text() == cat["scan.packages_btn"]

    for code in SUPPORTED_LOCALES:
        win.lang_combo.setCurrentIndex(win.lang_combo.findData(code))
        c = load_locale_catalog(code)
        assert win.envs_view.scan_btn.text() == c["envs.scan_btn"]
        assert dlg.run_btn.text() == c["scan.run_btn"]
        assert dlg.table.horizontalHeaderItem(3).text() == c["scan.col.state"]
        assert dlg.table.item(0, 3).text() == c["scan.state.broken"]
    dlg.close()


def test_scan_dialog_adopt_blocks_manager_runtime(qtbot, tmp_path: Path) -> None:
    import sys

    win, broker = _window(qtbot, tmp_path)
    dlg = win.envs_view.open_scan_dialog()
    dlg.scan_paths([Path(sys.prefix)])
    qtbot.waitUntil(lambda: dlg.table.rowCount() >= 1, timeout=20000)
    dlg.wait_idle()
    idx = next(
        i for i, e in enumerate(dlg._results) if Path(e.path).resolve() == Path(sys.prefix).resolve()
    )
    dlg.table.selectRow(idx)
    dlg.adopt_selected()
    assert broker.registry.list_environments() == []
    assert dlg.summary_lbl.text()  # error text shown, nothing registered
    dlg.close()


def test_offline_toggle_persists_and_retranslates(qtbot, tmp_path: Path) -> None:
    win, broker = _window(qtbot, tmp_path)
    assert not win.offline_check.isChecked()
    win.offline_check.setChecked(True)
    assert broker.settings.offline_mode is True and broker.uv.offline is True
    saved = json.loads(broker.paths.settings_json.read_text(encoding="utf-8"))
    assert saved["offline_mode"] is True
    for code in SUPPORTED_LOCALES:
        win.lang_combo.setCurrentIndex(win.lang_combo.findData(code))
        c = load_locale_catalog(code)
        assert win.offline_check.text() == c["offline.label"]
        assert win.export_diag_btn.text() == c["doctor.export_btn"]
    win.offline_check.setChecked(False)
    assert broker.uv.offline is False


def test_export_diagnostics_button_writes_redacted_report(qtbot, tmp_path: Path) -> None:
    win, _broker = _window(qtbot, tmp_path)
    out = win.export_diagnostics(tmp_path / "diag.json")
    assert out is not None and out.is_file()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["registry"]["journal_mode"].lower() == "wal"
    assert "qt_device_pixel_ratio" in data["extra"]

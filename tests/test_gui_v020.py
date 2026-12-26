"""Offscreen GUI tests for v0.2.0: scan dialog (full-machine/streaming/metadata), offline toggle, diagnostics export."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from labenv.core import scanner
from labenv.core.broker import LabEnvBroker
from labenv.core.i18n import SUPPORTED_LOCALES, load_locale_catalog
from labenv.ui.theme.manager import ThemeManager
from labenv.ui.views.dialogs.scan_dialog import ScanDialog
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
    assert dlg.table.item(0, ScanDialog.COL_KIND).text() == cat["scan.kind.venv"]
    assert dlg.table.item(0, ScanDialog.COL_STATE).text() == cat["scan.state.broken"]
    assert dlg.table.item(0, ScanDialog.COL_SOURCE).text() == cat["scan.source.disk"]
    assert dlg.packages_btn.text() == cat["scan.packages_btn"]

    for code in SUPPORTED_LOCALES:
        win.lang_combo.setCurrentIndex(win.lang_combo.findData(code))
        c = load_locale_catalog(code)
        assert win.envs_view.scan_btn.text() == c["envs.scan_btn"]
        assert dlg.quick_scan_btn.text() == c["scan.quick_btn"]
        assert dlg.full_scan_btn.text() == c["scan.full_btn"]
        assert dlg.run_btn.text() == c["scan.run_btn"]
        assert dlg.stop_btn.text() == c["scan.stop_btn"]
        assert dlg.table.horizontalHeaderItem(ScanDialog.COL_KIND).text() == c["scan.col.kind"]
        assert dlg.table.horizontalHeaderItem(ScanDialog.COL_PATH).text() == c["scan.col.path"]
        assert dlg.table.horizontalHeaderItem(ScanDialog.COL_PYTHON).text() == c["scan.col.python"]
        assert dlg.table.horizontalHeaderItem(ScanDialog.COL_SIZE).text() == c["scan.col.size"]
        assert dlg.table.horizontalHeaderItem(ScanDialog.COL_STATE).text() == c["scan.col.state"]
        assert dlg.table.horizontalHeaderItem(ScanDialog.COL_SOURCE).text() == c["scan.col.source"]
        assert dlg.table.item(0, ScanDialog.COL_STATE).text() == c["scan.state.broken"]
        assert dlg.table.item(0, ScanDialog.COL_SOURCE).text() == c["scan.source.disk"]
    dlg.close()


def test_scan_dialog_loads_packages_from_broken_venv_metadata(qtbot, tmp_path: Path) -> None:
    win, _broker = _window(qtbot, tmp_path)
    venv = tmp_path / "broken_meta" / ".venv"
    venv.mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /nonexistent\nversion = 3.12.0\n", encoding="utf-8")
    dist = venv / "lib" / "python3.12" / "site-packages" / "numpy-2.1.0.dist-info"
    dist.mkdir(parents=True)
    (dist / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: numpy\nVersion: 2.1.0\n", encoding="utf-8"
    )

    dlg = win.envs_view.open_scan_dialog()
    dlg.scan_paths([tmp_path / "broken_meta"])
    qtbot.waitUntil(lambda: dlg.table.rowCount() == 1 and not dlg.stop_btn.isEnabled(), timeout=10000)
    dlg.wait_idle()
    dlg.table.selectRow(0)
    assert dlg.packages_btn.isEnabled()
    dlg.load_selected_packages()
    qtbot.waitUntil(lambda: "numpy==2.1.0" in dlg.pkg_view.toPlainText(), timeout=10000)
    dlg.wait_idle()
    dlg.close()


def test_scan_dialog_stop_scan_preserves_partial_results(qtbot, tmp_path: Path, monkeypatch) -> None:
    win, _broker = _window(qtbot, tmp_path)

    def _slow_scan(roots, *, cancel_token, on_progress, on_found, **kwargs):
        out = []
        for idx in range(5):
            if cancel_token.is_cancelled:
                break
            item = scanner.ScannedEnv(
                path=str(tmp_path / f"env-{idx}"),
                python_version="3.12.0",
                disk_bytes=0,
                broken=False,
                kind="venv",
                source="quick_scan",
            )
            out.append(item)
            on_progress(item.path)
            on_found(item)
            time.sleep(0.15)
        return out

    monkeypatch.setattr("labenv.ui.views.dialogs.scan_dialog.scan_environments", _slow_scan)
    dlg = win.envs_view.open_scan_dialog()
    dlg.start_quick_scan()
    qtbot.waitUntil(lambda: dlg.table.rowCount() >= 1, timeout=5000)
    assert dlg.stop_btn.isEnabled()
    dlg.stop_scan()
    qtbot.waitUntil(lambda: dlg._last_cancelled, timeout=5000)
    dlg.wait_idle()
    assert 1 <= len(dlg._results) < 5
    assert not dlg.stop_btn.isEnabled()
    dlg.close()


def test_scan_dialog_adopt_blocks_manager_runtime(qtbot, tmp_path: Path) -> None:
    win, broker = _window(qtbot, tmp_path)
    dlg = win.envs_view.open_scan_dialog()
    dlg.scan_paths([Path(sys.prefix)])
    qtbot.waitUntil(lambda: dlg.table.rowCount() >= 1, timeout=20000)
    dlg.wait_idle()
    idx = next(
        i for i, e in enumerate(dlg._results) if Path(e.path).resolve() == Path(sys.prefix).resolve()
    )
    dlg.table.selectRow(idx)
    assert not dlg.adopt_btn.isEnabled()
    dlg.adopt_selected()
    assert broker.registry.list_environments() == []
    assert dlg.summary_lbl.text()  # error text shown, nothing registered
    dlg.close()


def test_scan_dialog_type_filter_and_adopt_guard(qtbot, tmp_path: Path) -> None:
    win, _broker = _window(qtbot, tmp_path)
    dlg = win.envs_view.open_scan_dialog()
    dlg._results = [
        scanner.ScannedEnv(
            path=str(tmp_path / "ok-venv"), python_version="3.12.5", disk_bytes=0,
            broken=False, isolated_from_manager=True, kind="venv", source="quick_scan",
        ),
        scanner.ScannedEnv(
            path=str(tmp_path / "broken-venv"), python_version="3.12.5", disk_bytes=0,
            broken=True, isolated_from_manager=True, kind="venv", source="quick_scan",
        ),
        scanner.ScannedEnv(
            path=str(tmp_path / "conda-env"), python_version="3.11.9", disk_bytes=0,
            broken=False, isolated_from_manager=True, kind="conda", source="quick_scan",
        ),
        scanner.ScannedEnv(
            path=str(tmp_path / "sys-py"), python_version="3.12.0", disk_bytes=0,
            broken=False, isolated_from_manager=True, kind="system_python", source="winreg_pep514",
        ),
        scanner.ScannedEnv(
            path=str(tmp_path / "pipx-ruff"), python_version="3.12.5", disk_bytes=0,
            broken=False, isolated_from_manager=True, kind="pipx_tool", source="pipx",
            tool_name="ruff", tool_version="0.8.2",
        ),
        scanner.ScannedEnv(
            path=str(tmp_path / "uv-httpie"), python_version="3.12.5", disk_bytes=0,
            broken=False, isolated_from_manager=True, kind="uv_tool", source="uv_tool",
            tool_name="httpie", tool_version="3.2.4",
        ),
    ]
    dlg._render()
    assert dlg.table.rowCount() == 6

    # Only healthy isolated .venv enables adopt_btn; all others remain read-only for packages.
    expected_adopt = [True, False, False, False, False, False]
    for row, should_enable in enumerate(expected_adopt):
        dlg.table.selectRow(row)
        assert dlg.adopt_btn.isEnabled() is should_enable
        assert dlg.packages_btn.isEnabled() is True

    # Verify all 5 type-filter modes.
    for mode, expected_count in (("all", 6), ("venv", 2), ("conda", 1), ("system_python", 1), ("tools", 2)):
        idx = dlg.filter_combo.findData(mode)
        assert idx >= 0
        dlg.filter_combo.setCurrentIndex(idx)
        assert dlg.table.rowCount() == expected_count
        if mode == "tools":
            dlg.table.selectRow(0)
            assert dlg._selected().kind == "pipx_tool"
            assert not dlg.adopt_btn.isEnabled()
            assert dlg.packages_btn.isEnabled()

    # Verify 7-language retranslation of filter_lbl and all 5 filter_combo items.
    for code in SUPPORTED_LOCALES:
        win.lang_combo.setCurrentIndex(win.lang_combo.findData(code))
        c = load_locale_catalog(code)
        assert dlg.filter_lbl.text() == c["scan.filter.label"]
        assert dlg.filter_combo.itemText(0) == c["scan.filter.all"]
        assert dlg.filter_combo.itemText(1) == c["scan.kind.venv"]
        assert dlg.filter_combo.itemText(2) == c["scan.kind.conda"]
        assert dlg.filter_combo.itemText(3) == c["scan.kind.system_python"]
        assert dlg.filter_combo.itemText(4) == c["scan.filter.tools"]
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


def test_scan_dialog_full_scan_defers_size_and_computes_on_load_packages(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    venv = tmp_path / "lazy_proj" / ".venv"
    dist = venv / "lib" / "python3.12" / "site-packages" / "demo-1.0.0.dist-info"
    dist.mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /nonexistent\nversion = 3.12.0\n", encoding="utf-8")
    (dist / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: demo\nVersion: 1.0.0\n", encoding="utf-8"
    )
    payload_file = venv / "blob.bin"
    payload_file.write_bytes(b"x" * 204800)

    captured_kwargs: list[dict] = []

    def _fake_scan(_roots, **kwargs):
        captured_kwargs.append(kwargs)
        item = scanner.ScannedEnv(
            path=str(venv),
            python_version="3.12.0",
            disk_bytes=0,
            broken=False,
            kind="venv",
            source="full_scan",
        )
        kwargs["on_found"](item)
        return [item]

    monkeypatch.setattr("labenv.ui.views.dialogs.scan_dialog.scan_environments", _fake_scan)
    win, _broker = _window(qtbot, tmp_path)
    dlg = win.envs_view.open_scan_dialog()
    dlg.start_full_scan()
    qtbot.waitUntil(lambda: dlg.table.rowCount() == 1 and not dlg.stop_btn.isEnabled(), timeout=5000)
    dlg.wait_idle()

    assert captured_kwargs and captured_kwargs[0]["with_size"] is False
    assert dlg.table.item(0, ScanDialog.COL_SIZE).text() == "-"

    dlg.table.selectRow(0)
    dlg.load_selected_packages()
    qtbot.waitUntil(lambda: dlg.table.item(0, ScanDialog.COL_SIZE).text() != "-", timeout=5000)
    dlg.wait_idle()
    assert dlg.table.item(0, ScanDialog.COL_SIZE).text() == "0.2"
    assert "demo==1.0.0" in dlg.pkg_view.toPlainText()
    dlg.close()


def test_export_diagnostics_button_writes_redacted_report(qtbot, tmp_path: Path) -> None:
    win, _broker = _window(qtbot, tmp_path)
    out = win.export_diagnostics(tmp_path / "diag.json")
    assert out is not None and out.is_file()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["registry"]["journal_mode"].lower() == "wal"
    assert "qt_device_pixel_ratio" in data["extra"]

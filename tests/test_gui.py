"""Offscreen pytest-qt tests for Stage 3.3 PySide6-Essentials MVVM Desktop GUI.

Covers:
1. High-frequency output throttling (75ms coalesced flush) & maximumBlockCount cap.
2. MainWindow closeEvent lifecycle protection (decline keeps task alive; confirm cancels
   CancellationToken and reaps child subprocesses with zero orphan leaks).
3. High-DPI vector SVG rendering (125%-200% DPR), live Light/Dark/System theme switching,
   and strict zero-Emoji audit across all UI code.
4. Core governance dialogs: BindAppDialog (kebab-case validation), ConflictDialog (blocking
   provenance + isolate env escape), VersionDriftDialog, DownloadConsentDialog, and
   ConsentUpdateDialog (blocking conflicts & gating dep changes/drift checkboxes).
5. End-to-end MainWindow interactive micro-app launch into throttled TerminalDrawer.
"""

from __future__ import annotations

import os
import re
import sys
import threading
from pathlib import Path

import pytest
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon

from labenv.core.broker import LabEnvBroker
from labenv.core.errors import DependencyConflictError
from labenv.core.models import (
    DependencyPlan,
    PackageChange,
    ReleaseAssetInfo,
    RequirementClaim,
    StagedUpdateProposal,
    UpdateCheckResult,
)
from labenv.core.process_runner import run_streaming_process
from labenv.ui.theme.icons import SvgIconEngine
from labenv.ui.theme.manager import ThemeManager
from labenv.ui.theme.tokens import DARK_TOKENS, LIGHT_TOKENS
from labenv.ui.views.dialogs.bind_app_dialog import BindAppDialog
from labenv.ui.views.dialogs.conflict_dialog import ConflictDialog, VersionDriftDialog
from labenv.ui.views.dialogs.consent_update_dialog import (
    ConsentUpdateDialog,
    DownloadConsentDialog,
)
from labenv.ui.views.main_window import MainWindow
from labenv.ui.widgets.terminal_drawer import TerminalDrawer

# Match common Unicode Emoji blocks to guarantee zero-Emoji UI compliance.
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u26FF"
    "\u2700-\u27BF"
    "]"
)


def test_zero_emoji_policy_across_ui_source() -> None:
    ui_root = Path(__file__).resolve().parent.parent / "src" / "labenv" / "ui"
    for py_file in ui_root.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        matches = _EMOJI_RE.findall(content)
        assert not matches, f"Emoji characters {matches} found in {py_file}"


def test_high_dpi_vector_svg_icons_and_live_theme_switching(qtbot, tmp_path: Path) -> None:
    # Verify vector SVG icon engine renders crisp scaled pixmaps at 125%, 150%, and 200% DPI.
    engine = SvgIconEngine("layers", LIGHT_TOKENS.accent)
    for scale in (1.25, 1.5, 2.0):
        pm = engine.scaledPixmap(QSize(16, 16), QIcon.Mode.Normal, QIcon.State.Off, scale)
        assert not pm.isNull()
        assert pm.devicePixelRatio() == pytest.approx(scale)
        assert pm.width() == int(round(16 * scale))
        assert pm.height() == int(round(16 * scale))

    # Verify live Light / Dark / System switching and persistence in MainWindow.
    broker = LabEnvBroker(data_root=tmp_path / "data")
    tm = ThemeManager(initial_mode="light")
    tm.apply()
    win = MainWindow(broker, tm)
    qtbot.addWidget(win)
    win.show()

    assert tm.tokens == LIGHT_TOKENS
    dark_idx = win.theme_combo.findData("dark")
    win.theme_combo.setCurrentIndex(dark_idx)
    assert tm.tokens == DARK_TOKENS
    assert broker.settings.theme == "dark"

    sys_idx = win.theme_combo.findData("system")
    win.theme_combo.setCurrentIndex(sys_idx)
    assert tm.mode == "system"


def test_terminal_drawer_throttling_and_max_line_cap(qtbot) -> None:
    """Burst of 2,000 lines must coalesce into a tiny batch flush and respect maximumBlockCount."""
    drawer = TerminalDrawer(LIGHT_TOKENS, flush_interval_ms=60, max_lines=300)
    qtbot.addWidget(drawer)
    drawer.show()

    for i in range(2000):
        drawer.append_output("t1", "stdout", f"burst-line-{i}\n")

    # Immediately after synchronous burst, no unthrottled per-line flushes occurred.
    assert drawer.flush_count == 0

    # Wait for the throttled 60ms QTimer to coalesce the entire 2,000-line burst.
    qtbot.waitUntil(lambda: drawer.flush_count >= 1, timeout=1500)

    assert drawer.flush_count <= 3
    assert drawer.console.document().blockCount() <= 300
    text = drawer.console.toPlainText()
    assert "burst-line-1999" in text
    assert "burst-line-0\n" not in text


def test_main_window_close_event_lifecycle_guard_and_cancellation(qtbot, tmp_path: Path) -> None:
    """Closing MainWindow during an active subprocess must prompt, cancel, and prevent orphans."""
    broker = LabEnvBroker(data_root=tmp_path / "data")
    tm = ThemeManager(initial_mode="light")
    tm.apply()

    prompted_lists: list[list[str]] = []
    decision = {"allow_close": False}

    def _confirm(active_items: list[str]) -> bool:
        prompted_lists.append(list(active_items))
        return decision["allow_close"]

    win = MainWindow(broker, tm, confirm_close_callback=_confirm)
    qtbot.addWidget(win)
    win.show()

    started_evt = threading.Event()
    cancelled_observed = {"value": False}

    def _long_subprocess(ctx):
        started_evt.set()
        res = run_streaming_process(
            [sys.executable, "-c", "import time; print('SLEEPING', flush=True); time.sleep(60)"],
            cwd=tmp_path,
            env=dict(os.environ),
            on_stdout=ctx.stdout_callback(),
            cancel_token=ctx.cancel_token,
            timeout=30.0,
        )
        cancelled_observed["value"] = res.cancelled
        return res

    win.task_runner.submit("Long uv sync simulation", _long_subprocess)
    assert started_evt.wait(timeout=3.0)
    assert win.task_runner.has_active_tasks() is True

    # 1. User DECLINES closing -> window stays open and task continues running.
    decision["allow_close"] = False
    win.close()
    assert len(prompted_lists) == 1
    assert any("Long uv sync simulation" in item for item in prompted_lists[0])
    assert win.isVisible() is True
    assert win.task_runner.has_active_tasks() is True

    # 2. User CONFIRMS closing -> CancellationToken fires, subprocess tree terminates, window closes.
    decision["allow_close"] = True
    win.close()
    qtbot.waitUntil(lambda: not win.task_runner.has_active_tasks(), timeout=4000)
    assert len(prompted_lists) == 2
    assert win.isVisible() is False
    assert cancelled_observed["value"] is True


def test_bind_app_dialog_kebab_validation_and_tier1_discovery(qtbot, tmp_path: Path) -> None:
    broker = LabEnvBroker(data_root=tmp_path / "data")
    env_dir = tmp_path / "envs" / "science-py312"
    env_dir.mkdir(parents=True)
    broker.registry.register_environment("science-py312", env_dir, "3.12.16")

    script = tmp_path / "XAS_Raw_Plotter.py"
    script.write_text("print('hi')\n", encoding="utf-8")

    dlg = BindAppDialog(
        broker.registry.list_environments(),
        LIGHT_TOKENS,
        initial_path=script,
    )
    qtbot.addWidget(dlg)

    assert "Tier 1" in dlg.tier_label.text()
    assert dlg.app_id_edit.text() == "xas-raw-plotter"
    assert dlg.ok_btn.isEnabled() is True

    # Invalid non-kebab ID disables OK button.
    dlg.app_id_edit.setText("Invalid_ID.Name")
    assert dlg.ok_btn.isEnabled() is False

    # Valid kebab-case re-enables OK button.
    dlg.app_id_edit.setText("xas-plotter")
    assert dlg.ok_btn.isEnabled() is True
    req = dlg.build_request()
    assert req.app_id == "xas-plotter"
    assert req.env_mode == "isolated_new"
    assert req.env_id == "env-xas-plotter"
    assert req.auto_create_env is True
    dlg.env_mode_combo.setCurrentIndex(dlg.env_mode_combo.findData("existing"))
    assert dlg.build_request().env_id == "science-py312"


def test_conflict_blocking_and_version_drift_dialogs(qtbot) -> None:
    claims = [
        RequirementClaim("science-py312", "app", "xas-plotter", "demo-lib", "demo-lib<2.0,>=1.0", "manifest"),
        RequirementClaim("science-py312", "extension", "xas-ext-feff", "demo-lib", "demo-lib>=2.0", "manifest"),
    ]
    err = DependencyConflictError(
        env_id="science-py312",
        message="Unsatisfiable constraints for demo-lib",
        joint_claims=claims,
        solver_output="demo-lib<2.0 conflicts with demo-lib>=2.0",
    )
    dlg = ConflictDialog(err, "Conflict report details", LIGHT_TOKENS)
    qtbot.addWidget(dlg)

    assert dlg.claims_table.rowCount() == 2
    assert dlg.claims_table.item(0, 1).text() == "app:xas-plotter"
    assert dlg.claims_table.item(1, 1).text() == "extension:xas-ext-feff"
    assert "Conflict report details" in dlg.diag_edit.toPlainText()

    # Clicking "Create Dedicated Isolated Venv..." flags isolation escape hatch.
    qtbot.mouseClick(dlg.isolate_btn, Qt.MouseButton.LeftButton)
    assert dlg.isolate_env_requested is True

    # VersionDriftDialog displays exact before/after diff table.
    plan = DependencyPlan(
        env_id="science-py312",
        changes=(
            PackageChange("demo-lib", "demo-lib", "upgraded", "1.0.0", "1.5.0"),
            PackageChange("ext-addon", "ext-addon", "added", None, "1.0.0"),
        ),
        joint_claims=tuple(claims[:1]),
    )
    drift_dlg = VersionDriftDialog(plan, DARK_TOKENS)
    qtbot.addWidget(drift_dlg)
    assert drift_dlg.diff_table.rowCount() == 2
    assert drift_dlg.diff_table.item(0, 1).text() == "UPGRADED"
    assert drift_dlg.diff_table.item(0, 2).text() == "1.0.0"
    assert drift_dlg.diff_table.item(0, 3).text() == "1.5.0"


def test_github_update_consent_dialogs_gate_conflicts_and_drift(qtbot, tmp_path: Path) -> None:
    # 1. DownloadConsentDialog blocks unverified release until explicitly acknowledged.
    unverified_chk = UpdateCheckResult(
        target_type="app",
        target_id="xas-plotter",
        github_repo="my-lab/xas-plotter",
        status="update_available",
        current_version="1.0.0",
        latest_version="1.1.0",
        release_notes="New baseline algorithm",
        asset=ReleaseAssetInfo("xas-plotter-v1.1.0-any.zip", "https://example.invalid/a.zip"),
        has_checksum_source=False,
    )
    dl_dlg = DownloadConsentDialog(unverified_chk, LIGHT_TOKENS, require_sha256=True)
    qtbot.addWidget(dl_dlg)
    assert dl_dlg.download_btn.isEnabled() is False
    dl_dlg.unverified_check.setChecked(True)
    assert dl_dlg.download_btn.isEnabled() is True

    # 2. ConsentUpdateDialog HARD BLOCKS apply when Stage 3.1 resolver found a conflict.
    conflict_prop = StagedUpdateProposal(
        tx_id="tx-conflict",
        target_type="app",
        target_id="xas-plotter",
        current_version="1.0.0",
        new_version="2.0.0",
        release_notes="Breaking major version",
        asset_name="xas-plotter-v2.0.0-any.zip",
        sha256_hex="a" * 64,
        sha256_verified=True,
        staged_root=tmp_path / "s1",
        extracted_dir=tmp_path / "s1" / "extracted",
        env_id="science-py312",
        dependency_conflict_report="Conflict: sibling-tool requires demo-lib<2.0",
    )
    conflict_dlg = ConsentUpdateDialog(conflict_prop, LIGHT_TOKENS)
    qtbot.addWidget(conflict_dlg)
    assert conflict_dlg.apply_btn.isEnabled() is False
    assert "sibling-tool" in conflict_dlg.conflict_view.toPlainText()

    # 3. ConsentUpdateDialog with dependency drift requires BOTH checkboxes before enabling Apply.
    drift_plan = DependencyPlan(
        env_id="science-py312",
        changes=(
            PackageChange("demo-lib", "demo-lib", "upgraded", "1.0.0", "1.5.0"),
            PackageChange("ext-addon", "ext-addon", "added", None, "1.0.0"),
        ),
        joint_claims=(),
    )
    drift_prop = StagedUpdateProposal(
        tx_id="tx-drift",
        target_type="app",
        target_id="xas-plotter",
        current_version="1.0.0",
        new_version="1.1.0",
        release_notes="Adds ext-addon and upgrades demo-lib",
        asset_name="xas-plotter-v1.1.0-any.zip",
        sha256_hex="b" * 64,
        sha256_verified=True,
        staged_root=tmp_path / "s2",
        extracted_dir=tmp_path / "s2" / "extracted",
        env_id="science-py312",
        dependency_plan=drift_plan,
    )
    consent_dlg = ConsentUpdateDialog(drift_prop, DARK_TOKENS)
    qtbot.addWidget(consent_dlg)
    assert consent_dlg.dep_table.rowCount() == 2
    assert consent_dlg.apply_btn.isEnabled() is False

    consent_dlg.dep_change_check.setChecked(True)
    assert consent_dlg.apply_btn.isEnabled() is False  # Still waiting for drift approval!

    consent_dlg.dep_drift_check.setChecked(True)
    assert consent_dlg.apply_btn.isEnabled() is True

    consent = consent_dlg.build_consent()
    assert consent.tx_id == "tx-drift"
    assert consent.approved is True
    assert consent.approve_dependency_changes is True
    assert consent.approve_dependency_drift is True


def test_main_window_interactive_micro_app_launch_streams_to_terminal(
    qtbot, tmp_path: Path
) -> None:
    """Real end-to-end GUI test: launch Tier-1 script via MainWindow -> output streams into TerminalDrawer."""
    broker = LabEnvBroker(data_root=tmp_path / "data")
    broker.create_environment("gui-env", python="3.12")

    script = tmp_path / "gui_demo.py"
    script.write_text("print('GUI_STREAM_SUCCESS_42', flush=True)\n", encoding="utf-8")
    broker.bind_target(script, env_id="gui-env", app_id="gui-demo")

    tm = ThemeManager(initial_mode="light")
    tm.apply()
    win = MainWindow(broker, tm)
    qtbot.addWidget(win)
    win.show()

    assert win.apps_view.apps_table.rowCount() == 1
    win.apps_view.apps_table.selectRow(0)
    assert win.apps_view.launch_btn.isEnabled() is True

    qtbot.mouseClick(win.apps_view.launch_btn, Qt.MouseButton.LeftButton)

    qtbot.waitUntil(
        lambda: "GUI_STREAM_SUCCESS_42" in win.terminal_drawer.console.toPlainText(),
        timeout=5000,
    )
    qtbot.waitUntil(lambda: not win.task_runner.has_active_tasks(), timeout=5000)


def test_live_language_switching_across_all_supported_locales(qtbot, tmp_path: Path) -> None:
    """Switching win.lang_combo must retranslate every main widget immediately and persist."""
    from labenv.core.i18n import SUPPORTED_LOCALES, load_locale_catalog

    broker = LabEnvBroker(data_root=tmp_path / "data")
    tm = ThemeManager(initial_mode="light")
    tm.apply()
    win = MainWindow(broker, tm)
    qtbot.addWidget(win)
    win.show()

    for code in SUPPORTED_LOCALES:
        idx = win.lang_combo.findData(code)
        assert idx >= 0, f"Locale '{code}' missing from MainWindow.lang_combo"
        win.lang_combo.setCurrentIndex(idx)

        cat = load_locale_catalog(code)
        assert win.language_manager.locale == code
        assert broker.settings.language == code

        assert win.nav_apps.text() == cat["nav.apps"]
        assert win.nav_envs.text() == cat["nav.envs"]
        assert win.nav_updates.text() == cat["nav.updates"]
        assert win.nav_settings.text() == cat["nav.settings"]

        assert win.apps_view.apps_table.horizontalHeaderItem(0).text() == cat["apps.col.display_name"]
        assert win.envs_view.seg_managed_btn.text() == cat["envs.seg.managed"]
        assert win.envs_view.seg_system_btn.text() == cat["envs.seg.system"]
        assert win.envs_view.seg_scan_btn.text() == cat["envs.seg.scan"]
        assert win.envs_view.managed_panel.tabs.tabText(0) == cat["envs.tab.venv_pkgs"]
        assert win.envs_view.managed_panel.tabs.tabText(1) == cat["envs.tab.bound_apps"]
        assert win.updates_view.table.horizontalHeaderItem(0).text() == cat["updates.col.tier"]
        assert win.settings_view.title_lbl.text() == cat["settings.title"]
        assert win.terminal_drawer._clear_btn.text() == cat["terminal.clear"]
        assert win.terminal_drawer._cancel_btn.text() == cat["terminal.cancel"]



"""Embedded Disk Scan panel replacing the oversized standalone ScanDialog."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QSize, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QPlainTextEdit, QProgressBar, QPushButton, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from labenv.core.process_runner import CancellationToken
from labenv.core.scanner import ScannedEnv, deep_list_packages, dir_size, scan_environments
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.widgets.empty_state import EmptyStateWidget


class _ScanWorker(QThread):
    progress, item_found, done, failed = Signal(str), Signal(object), Signal(object, bool), Signal(str)

    def __init__(self, fn, cancel_token: CancellationToken | None = None, parent=None) -> None:
        super().__init__(parent)
        self._fn, self._cancel_token = fn, cancel_token

    def run(self) -> None:
        try:
            if self._cancel_token is None:
                self.done.emit(self._fn(), False)
            else:
                res = self._fn(cancel_token=self._cancel_token, on_progress=self.progress.emit, on_found=self.item_found.emit)
                self.done.emit(res, self._cancel_token.is_cancelled)
        except Exception as exc:
            self.failed.emit(str(exc))


class DiskScanPanel(QWidget):
    """Streaming, cancellable disk scanner with inline import and System Python shortcut."""

    COL_KIND, COL_PATH, COL_PYTHON, COL_SIZE, COL_STATE, COL_SOURCE = range(6)
    env_adopted = Signal()
    manage_system_python_requested = Signal(str)

    def __init__(self, broker, *, tokens: ThemeTokens | None = None, i18n: LanguageManager | I18nCatalog | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._broker, self._tokens, self._i18n = broker, tokens, coerce_i18n(i18n)
        self._results: list[ScannedEnv] = []
        self._visible_results: list[ScannedEnv] = []
        self._worker: _ScanWorker | None = None
        self._cancel_token: CancellationToken | None = None
        self._last_cancelled = False
        self._pending_mode = "scan"

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        mode_bar = QHBoxLayout()
        self.quick_scan_btn, self.full_scan_btn, self.run_btn, self.stop_btn = (QPushButton() for _ in range(4))
        self.quick_scan_btn.setObjectName("PrimaryButton")
        self.stop_btn.setEnabled(False)
        for btn, fn in ((self.quick_scan_btn, self.start_quick_scan), (self.full_scan_btn, self.start_full_scan), (self.run_btn, self.choose_and_scan), (self.stop_btn, self.stop_scan)):
            btn.clicked.connect(fn)
            mode_bar.addWidget(btn)
        mode_bar.addStretch(1)
        self.filter_lbl, self.filter_combo = QLabel(), QComboBox()
        self.filter_lbl.setObjectName("MutedLabel")
        for mode in ("all", "venv", "conda", "system_python", "tools"):
            self.filter_combo.addItem("", mode)
        self.filter_combo.currentIndexChanged.connect(lambda _i: self._render())
        mode_bar.addWidget(self.filter_lbl)
        mode_bar.addWidget(self.filter_combo)
        lay.addLayout(mode_bar)

        prog_row, self.progress_bar, self.progress_lbl = QHBoxLayout(), QProgressBar(), QLabel()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFixedWidth(120)
        self.progress_lbl.setObjectName("MutedLabel")
        self.progress_bar.setVisible(False)
        self.progress_lbl.setVisible(False)
        prog_row.addWidget(self.progress_bar)
        prog_row.addWidget(self.progress_lbl, 1)
        lay.addLayout(prog_row)

        self.body_stack = QStackedWidget()
        self.empty_state = EmptyStateWidget("folder", tokens) if tokens else QLabel()
        if isinstance(self.empty_state, EmptyStateWidget):
            self.empty_state.action_clicked.connect(self.start_quick_scan)
        self.body_stack.addWidget(self.empty_state)

        self.table = QTableWidget(0, 6)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        hdr = self.table.horizontalHeader()
        for col in (0, 2, 3, 4, 5):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._update_action_states)
        self.body_stack.addWidget(self.table)
        lay.addWidget(self.body_stack, 1)

        act = QHBoxLayout()
        self.adopt_btn, self.packages_btn, self.goto_sys_btn = (QPushButton() for _ in range(3))
        self.adopt_btn.setEnabled(False)
        self.packages_btn.setEnabled(False)
        self.goto_sys_btn.setVisible(False)
        for btn, fn in ((self.adopt_btn, self.adopt_selected), (self.packages_btn, self.load_selected_packages), (self.goto_sys_btn, self._goto_selected_system_python)):
            btn.clicked.connect(fn)
            act.addWidget(btn)
        act.addStretch(1)
        self.summary_lbl = QLabel()
        self.summary_lbl.setObjectName("MutedLabel")
        act.addWidget(self.summary_lbl)
        lay.addLayout(act)

        self.pkg_view = QPlainTextEdit()
        self.pkg_view.setReadOnly(True)
        self.pkg_view.setMaximumHeight(110)
        lay.addWidget(self.pkg_view)
        if tokens is not None:
            self.apply_theme(tokens)
        self.retranslate_ui()

    def _t(self, key: str, **kw: object) -> str:
        return self._i18n.t(key, **kw)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        for btn, ic, col in (
            (self.quick_scan_btn, "layers", tokens.accent_text), (self.full_scan_btn, "layers", tokens.text_secondary),
            (self.run_btn, "folder", tokens.text_secondary), (self.stop_btn, "stop", tokens.danger),
            (self.adopt_btn, "plus", tokens.text_secondary), (self.packages_btn, "terminal", tokens.text_secondary),
            (self.goto_sys_btn, "shield", tokens.warning),
        ):
            btn.setIcon(make_svg_icon(ic, col))
            btn.setIconSize(QSize(15, 15))
        if isinstance(self.empty_state, EmptyStateWidget):
            self.empty_state.apply_theme(tokens)

    def retranslate_ui(self) -> None:
        for btn, key in (
            (self.quick_scan_btn, "scan.quick_btn"), (self.full_scan_btn, "scan.full_btn"),
            (self.run_btn, "scan.run_btn"), (self.stop_btn, "scan.stop_btn"),
            (self.adopt_btn, "scan.adopt_btn"), (self.packages_btn, "scan.packages_btn"),
            (self.goto_sys_btn, "scan.goto_sys_btn"), (self.filter_lbl, "scan.filter.label"),
        ):
            btn.setText(self._t(key))
        self.filter_combo.blockSignals(True)
        for i, key in enumerate(("scan.filter.all", "scan.kind.venv", "scan.kind.conda", "scan.kind.system_python", "scan.filter.tools")):
            self.filter_combo.setItemText(i, self._t(key))
        self.filter_combo.blockSignals(False)
        self.table.setHorizontalHeaderLabels([self._t(f"scan.col.{c}") for c in ("kind", "path", "python", "size", "state", "source")])
        if isinstance(self.empty_state, EmptyStateWidget):
            self.empty_state.set_content(self._t("scan.empty.title"), self._t("scan.hint"), self._t("scan.quick_btn"))
        self._render()

    def _busy(self, flag: bool, *, cancellable: bool = False) -> None:
        for b in (self.quick_scan_btn, self.full_scan_btn, self.run_btn):
            b.setEnabled(not flag)
        self.stop_btn.setEnabled(flag and cancellable)
        self.progress_bar.setVisible(flag)
        self.progress_lbl.setVisible(flag)
        if flag:
            self.summary_lbl.setText(self._t("scan.scanning"))

    def _start_scan_mode(self, roots, *, mode: str, include_system: bool, include_tools: bool, with_size: bool = True) -> None:
        self.stop_scan()
        self._results, self._visible_results, self._last_cancelled, self._pending_mode = [], [], False, "scan"
        self.pkg_view.clear()
        self._render()
        self._cancel_token = CancellationToken()
        self._busy(True, cancellable=True)
        w = _ScanWorker(lambda **kw: scan_environments(roots, mode=mode, with_size=with_size, include_system=include_system, include_tools=include_tools, **kw), self._cancel_token, self)
        w.progress.connect(lambda p: self.progress_lbl.setText(self._t("scan.progress", count=len(self._results), path=p)))
        w.item_found.connect(self._on_item_found)
        w.done.connect(self._on_scan_done)
        w.failed.connect(self._on_error)
        w.finished.connect(w.deleteLater)
        self._worker = w
        w.start()

    def start_quick_scan(self) -> None: self._start_scan_mode(None, mode="quick", include_system=True, include_tools=True)
    def start_full_scan(self) -> None: self._start_scan_mode(None, mode="full", include_system=True, include_tools=True, with_size=False)
    def scan_paths(self, paths: list[Path]) -> None: self._start_scan_mode(paths, mode="custom", include_system=False, include_tools=False)

    def choose_and_scan(self) -> None:
        if (folder := QFileDialog.getExistingDirectory(self, self._t("scan.pick_root"))):
            self.scan_paths([Path(folder)])

    def stop_scan(self) -> None:
        if self._cancel_token is not None:
            self._cancel_token.cancel()
        self.stop_btn.setEnabled(False)

    def wait_idle(self) -> None:
        self.stop_scan()
        if self._worker is not None:
            try:
                if self._worker.isRunning():
                    self._worker.wait(5000)
            except RuntimeError:
                pass
            self._worker = None

    def _on_item_found(self, item: ScannedEnv) -> None:
        self._results.append(item)
        self._render()

    def _on_scan_done(self, items: list[ScannedEnv], cancelled: bool) -> None:
        self._worker = None
        if not cancelled:
            self._results = list(items)
        self._last_cancelled = cancelled
        self._busy(False)
        self._render()

    def _on_error(self, msg: str) -> None:
        self._worker = None
        self._busy(False)
        self.summary_lbl.setText(self._t("scan.error", message=msg))

    def _render(self) -> None:
        mode = str(self.filter_combo.currentData() or "all")
        self._visible_results = [e for e in self._results if mode == "all" or (mode == "tools" and e.kind in ("pipx_tool", "uv_tool")) or e.kind == mode]
        self.body_stack.setCurrentIndex(1 if (self._results or self.progress_bar.isVisible()) else 0)
        self.table.setRowCount(len(self._visible_results))
        for row, e in enumerate(self._visible_results):
            state_key = "scan.state.blocked" if not e.isolated_from_manager else ("scan.state.broken" if e.broken else "scan.state.ok")
            ver_txt = f"{e.tool_name}=={e.tool_version or '?'}" if e.tool_name else (e.python_version or "?")
            vals = (self._t(f"scan.kind.{e.kind}"), e.path, ver_txt, "-" if e.disk_bytes <= 0 else f"{e.disk_bytes / (1024 * 1024):.1f}", self._t(state_key), self._t(f"scan.source.{e.source}"))
            for col, val in enumerate(vals):
                it = QTableWidgetItem(val)
                it.setToolTip(e.path if col == self.COL_PATH else val)
                self.table.setItem(row, col, it)
        total_mib = f"{sum(e.disk_bytes for e in self._results) / (1024 * 1024):.1f}"
        if self._last_cancelled:
            self.summary_lbl.setText(self._t("scan.cancelled_summary", count=len(self._results), size=total_mib))
        elif self._results:
            self.summary_lbl.setText(self._t("scan.summary", count=len(self._results), size=total_mib))
        elif not self.progress_bar.isVisible():
            self.summary_lbl.setText(self._t("scan.none"))
        self._update_action_states()

    def _selected(self) -> ScannedEnv | None:
        rows = self.table.selectionModel().selectedRows()
        idx = rows[0].row() if rows else -1
        return self._visible_results[idx] if 0 <= idx < len(self._visible_results) else None

    def _update_action_states(self) -> None:
        env = self._selected()
        self.adopt_btn.setEnabled(bool(env and env.can_adopt))
        self.packages_btn.setEnabled(env is not None)
        self.goto_sys_btn.setVisible(bool(env and env.kind == "system_python"))

    def _goto_selected_system_python(self) -> None:
        if (env := self._selected()) is not None:
            self.manage_system_python_requested.emit(env.executable or env.path)

    def adopt_selected(self) -> None:
        env = self._selected()
        if not env or not env.can_adopt:
            self.summary_lbl.setText(self._t("scan.adopt_unsupported"))
            return
        env_id = f"env-{Path(env.path).parent.name}".lower().replace("_", "-")
        try:
            rec = self._broker.adopt_environment(env_id, Path(env.path))
        except Exception as exc:
            self.summary_lbl.setText(self._t("scan.error", message=exc))
            return
        self.summary_lbl.setText(self._t("scan.adopted", env_id=rec.env_id))
        self.env_adopted.emit()

    def load_selected_packages(self) -> None:
        if (env := self._selected()) is None:
            return
        self._busy(True, cancellable=False)

        def _done(payload, _cancelled: bool) -> None:
            self._worker = None
            pkgs, measured = payload
            if measured > 0 and env.disk_bytes <= 0:
                self._results = [replace(e, disk_bytes=measured) if e.path == env.path else e for e in self._results]
                self._render()
            self._busy(False)
            self.pkg_view.setPlainText(self._t("scan.packages_empty") if not pkgs else f"{self._t('scan.packages_header', count=len(pkgs))}\n" + "\n".join(f"{p['name']}=={p['version']}" for p in pkgs))

        w = _ScanWorker(lambda: (deep_list_packages(None, env), dir_size(Path(env.path)) if env.disk_bytes <= 0 and env.kind in ("venv", "conda", "pipx_tool", "uv_tool") else env.disk_bytes), None, self)
        w.done.connect(_done)
        w.failed.connect(self._on_error)
        w.finished.connect(w.deleteLater)
        self._worker = w
        w.start()

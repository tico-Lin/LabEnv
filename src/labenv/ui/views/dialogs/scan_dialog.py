"""Full-machine & PATH-independent scan dialog (streaming, cancellable, zero-subprocess metadata)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, QThread, Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from labenv.core.elevated import (
    is_protected_core_package,
    run_elevated_package_action,
    run_system_package_batch_uninstall,
)
from labenv.core.process_runner import CancellationToken
from labenv.core.scanner import ScannedEnv, deep_list_packages, dir_size, scan_environments
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.views.dialogs.elevated_pkg_dialog import (
    ElevatedErrorDialog,
    ElevatedPackageDialog,
)


class _Worker(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent=None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            self.done.emit(self._fn())
        except Exception as exc:  # surfaced to the user, never swallowed silently
            self.failed.emit(str(exc))


class _ScanWorker(QThread):
    progress = Signal(str)
    item_found = Signal(object)
    done = Signal(object, bool)
    failed = Signal(str)

    def __init__(self, fn, cancel_token: CancellationToken, parent=None) -> None:
        super().__init__(parent)
        self._fn = fn
        self._cancel_token = cancel_token

    def run(self) -> None:
        try:
            results = self._fn(
                cancel_token=self._cancel_token,
                on_progress=self.progress.emit,
                on_found=self.item_found.emit,
            )
            self.done.emit(results, self._cancel_token.is_cancelled)
        except Exception as exc:
            self.failed.emit(str(exc))


class ScanDialog(QDialog):
    COL_KIND = 0
    COL_PATH = 1
    COL_PYTHON = 2
    COL_SIZE = 3
    COL_STATE = 4
    COL_SOURCE = 5

    def __init__(
        self,
        broker,
        *,
        tokens: ThemeTokens | None = None,
        i18n: LanguageManager | I18nCatalog | None = None,
        on_adopted=None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._broker = broker
        self._tokens = tokens
        self._i18n = coerce_i18n(i18n)
        self._on_adopted = on_adopted
        self._results: list[ScannedEnv] = []
        self._visible_results: list[ScannedEnv] = []
        self._worker: QThread | None = None
        self._cancel_token: CancellationToken | None = None
        self._last_cancelled = False
        self._current_progress_path = ""
        self.setMinimumSize(900, 540)

        lay = QVBoxLayout(self)
        self.hint_lbl = QLabel()
        self.hint_lbl.setObjectName("MutedLabel")
        self.hint_lbl.setWordWrap(True)
        lay.addWidget(self.hint_lbl)

        # Row 1: Scan mode buttons + Stop button
        mode_bar = QHBoxLayout()
        self.quick_scan_btn = QPushButton()
        self.quick_scan_btn.setObjectName("PrimaryButton")
        self.quick_scan_btn.clicked.connect(self.start_quick_scan)
        mode_bar.addWidget(self.quick_scan_btn)

        self.full_scan_btn = QPushButton()
        self.full_scan_btn.clicked.connect(self.start_full_scan)
        mode_bar.addWidget(self.full_scan_btn)

        self.run_btn = QPushButton()
        self.run_btn.clicked.connect(self.choose_and_scan)
        mode_bar.addWidget(self.run_btn)

        self.stop_btn = QPushButton()
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_scan)
        mode_bar.addWidget(self.stop_btn)
        mode_bar.addStretch(1)
        lay.addLayout(mode_bar)

        # Live progress row
        prog_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFixedWidth(140)
        self.progress_bar.setVisible(False)
        prog_row.addWidget(self.progress_bar)

        self.progress_lbl = QLabel()
        self.progress_lbl.setObjectName("MutedLabel")
        self.progress_lbl.setVisible(False)
        prog_row.addWidget(self.progress_lbl, 1)
        lay.addLayout(prog_row)

        # 6-column table
        self.table = QTableWidget(0, 6)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(self.COL_KIND, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_PATH, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.COL_PYTHON, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_SIZE, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_STATE, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_SOURCE, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_action_states)
        lay.addWidget(self.table, 1)

        # Row 2: Actions on selected environment / uv cache
        action_bar = QHBoxLayout()
        self.adopt_btn = QPushButton()
        self.adopt_btn.setEnabled(False)
        self.adopt_btn.clicked.connect(self.adopt_selected)
        action_bar.addWidget(self.adopt_btn)

        self.packages_btn = QPushButton()
        self.packages_btn.setEnabled(False)
        self.packages_btn.clicked.connect(self.load_selected_packages)
        action_bar.addWidget(self.packages_btn)

        self.elevated_pkg_btn = QPushButton()
        self.elevated_pkg_btn.setEnabled(False)
        self.elevated_pkg_btn.clicked.connect(self.open_elevated_dialog)
        action_bar.addWidget(self.elevated_pkg_btn)

        self.prune_btn = QPushButton()
        self.prune_btn.clicked.connect(self.prune_cache)
        action_bar.addWidget(self.prune_btn)
        action_bar.addStretch(1)

        self.filter_lbl = QLabel()
        self.filter_lbl.setObjectName("MutedLabel")
        action_bar.addWidget(self.filter_lbl)

        self.filter_combo = QComboBox()
        self.filter_combo.addItem("", "all")
        self.filter_combo.addItem("", "venv")
        self.filter_combo.addItem("", "conda")
        self.filter_combo.addItem("", "system_python")
        self.filter_combo.addItem("", "tools")
        self.filter_combo.currentIndexChanged.connect(lambda _idx: self._render())
        action_bar.addWidget(self.filter_combo)
        lay.addLayout(action_bar)

        # Batch removal bar & checkable 3-column table (shown for system_python rows)
        self.pkg_batch_widget = QWidget()
        batch_lay = QHBoxLayout(self.pkg_batch_widget)
        batch_lay.setContentsMargins(0, 0, 0, 0)
        self.select_third_party_btn = QPushButton()
        self.select_third_party_btn.clicked.connect(self.select_third_party_packages)
        batch_lay.addWidget(self.select_third_party_btn)

        self.clear_pkg_sel_btn = QPushButton()
        self.clear_pkg_sel_btn.clicked.connect(self.clear_package_selection)
        batch_lay.addWidget(self.clear_pkg_sel_btn)

        batch_lay.addStretch(1)

        self.batch_remove_btn = QPushButton()
        self.batch_remove_btn.setEnabled(False)
        self.batch_remove_btn.clicked.connect(self.open_batch_remove_dialog)
        batch_lay.addWidget(self.batch_remove_btn)
        self.pkg_batch_widget.setVisible(False)
        lay.addWidget(self.pkg_batch_widget)

        self.pkg_table = QTableWidget(0, 3)
        self.pkg_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.pkg_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.pkg_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.pkg_table.setAlternatingRowColors(True)
        self.pkg_table.setMaximumHeight(160)
        self.pkg_table.itemChanged.connect(lambda _item: self._update_batch_state())
        self.pkg_table.setVisible(False)
        lay.addWidget(self.pkg_table)

        self.pkg_view = QPlainTextEdit()
        self.pkg_view.setReadOnly(True)
        self.pkg_view.setMaximumHeight(120)
        lay.addWidget(self.pkg_view)

        self.summary_lbl = QLabel()
        lay.addWidget(self.summary_lbl)

        if tokens is not None:
            self.apply_theme(tokens)
        self.retranslate_ui()

    def _t(self, key: str, **kw: object) -> str:
        return self._i18n.t(key, **kw)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        sz = QSize(15, 15)
        self.quick_scan_btn.setIcon(make_svg_icon("layers", tokens.accent_text))
        self.quick_scan_btn.setIconSize(sz)
        self.full_scan_btn.setIcon(make_svg_icon("monitor", tokens.text_secondary))
        self.full_scan_btn.setIconSize(sz)
        self.run_btn.setIcon(make_svg_icon("folder", tokens.text_secondary))
        self.run_btn.setIconSize(sz)
        self.stop_btn.setIcon(make_svg_icon("stop", tokens.text_secondary))
        self.stop_btn.setIconSize(sz)
        self.adopt_btn.setIcon(make_svg_icon("check", tokens.text_secondary))
        self.adopt_btn.setIconSize(sz)
        self.packages_btn.setIcon(make_svg_icon("puzzle", tokens.text_secondary))
        self.packages_btn.setIconSize(sz)
        self.elevated_pkg_btn.setIcon(make_svg_icon("shield", tokens.warning))
        self.elevated_pkg_btn.setIconSize(sz)
        self.batch_remove_btn.setIcon(make_svg_icon("shield", tokens.danger))
        self.batch_remove_btn.setIconSize(sz)
        self.prune_btn.setIcon(make_svg_icon("trash", tokens.text_secondary))
        self.prune_btn.setIconSize(sz)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self._t("scan.title"))
        self.hint_lbl.setText(self._t("scan.hint"))
        self.quick_scan_btn.setText(self._t("scan.quick_btn"))
        self.full_scan_btn.setText(self._t("scan.full_btn"))
        self.run_btn.setText(self._t("scan.run_btn"))
        self.stop_btn.setText(self._t("scan.stop_btn"))
        self.adopt_btn.setText(self._t("scan.adopt_btn"))
        self.packages_btn.setText(self._t("scan.packages_btn"))
        self.elevated_pkg_btn.setText(self._t("elevated.btn"))
        self.select_third_party_btn.setText(self._t("elevated.select_3p_btn"))
        self.clear_pkg_sel_btn.setText(self._t("elevated.clear_sel_btn"))
        self.prune_btn.setText(self._t("scan.prune_btn"))
        self.filter_lbl.setText(self._t("scan.filter.label"))
        self.filter_combo.blockSignals(True)
        for idx, key in (
            (0, "scan.filter.all"),
            (1, "scan.kind.venv"),
            (2, "scan.kind.conda"),
            (3, "scan.kind.system_python"),
            (4, "scan.filter.tools"),
        ):
            self.filter_combo.setItemText(idx, self._t(key))
        self.filter_combo.blockSignals(False)
        self.table.setHorizontalHeaderLabels(
            [
                self._t("scan.col.kind"),
                self._t("scan.col.path"),
                self._t("scan.col.python"),
                self._t("scan.col.size"),
                self._t("scan.col.state"),
                self._t("scan.col.source"),
            ]
        )
        self.pkg_table.setHorizontalHeaderLabels(
            [
                self._t("envs.host_col.name"),
                self._t("envs.host_col.version"),
                self._t("envs.host_col.scope"),
            ]
        )
        self._retranslate_pkg_scope_cells()
        self._update_batch_state()
        self._render()
        if self._cancel_token is not None and self._worker is not None and self._worker.isRunning():
            self.progress_lbl.setText(
                self._t("scan.progress", count=len(self._results), path=self._current_progress_path)
            )

    def _matches_filter(self, e: ScannedEnv) -> bool:
        mode = self.filter_combo.currentData()
        if not mode or mode == "all":
            return True
        if mode == "tools":
            return e.kind in ("pipx_tool", "uv_tool")
        return e.kind == mode

    def _kind_text(self, e: ScannedEnv) -> str:
        return self._t(f"scan.kind.{e.kind}")

    def _source_text(self, e: ScannedEnv) -> str:
        return self._t(f"scan.source.{e.source}")

    def _state_text(self, e: ScannedEnv) -> str:
        if e.broken:
            return self._t("scan.state.broken")
        if not e.isolated_from_manager:
            return self._t("scan.state.blocked")
        return self._t("scan.state.ok")

    def _set_row(self, row: int, e: ScannedEnv) -> None:
        py_text = e.python_version or "-"
        if e.tool_name:
            py_text = f"{e.tool_name} {e.tool_version or ''}".strip()
        self.table.setItem(row, self.COL_KIND, QTableWidgetItem(self._kind_text(e)))
        self.table.setItem(row, self.COL_PATH, QTableWidgetItem(e.path))
        self.table.setItem(row, self.COL_PYTHON, QTableWidgetItem(py_text))
        size_text = f"{e.disk_bytes / 1048576:.1f}" if e.disk_bytes > 0 else "-"
        self.table.setItem(row, self.COL_SIZE, QTableWidgetItem(size_text))
        self.table.setItem(row, self.COL_STATE, QTableWidgetItem(self._state_text(e)))
        self.table.setItem(row, self.COL_SOURCE, QTableWidgetItem(self._source_text(e)))

    def _render(self) -> None:
        self._visible_results = [e for e in self._results if self._matches_filter(e)]
        self.table.setRowCount(len(self._visible_results))
        for row, e in enumerate(self._visible_results):
            self._set_row(row, e)
        self._update_summary()
        self._update_action_states()

    def _update_summary(self) -> None:
        if self._worker is not None and self._worker.isRunning() and isinstance(self._worker, _ScanWorker):
            self.summary_lbl.setText(self._t("scan.scanning"))
            return
        if not self._results:
            self.summary_lbl.setText(self._t("scan.none"))
            return
        total = sum(e.disk_bytes for e in self._results) / 1048576
        key = "scan.cancelled_summary" if self._last_cancelled else "scan.summary"
        self.summary_lbl.setText(self._t(key, count=len(self._results), size=f"{total:.1f}"))

    def _update_action_states(self) -> None:
        env = self._selected()
        self.packages_btn.setEnabled(env is not None)
        # Strictly disable Adopt for all can_adopt=False items (system_python, pipx_tool, uv_tool,
        # conda, broken venvs, and the manager's own runtime venv).
        self.adopt_btn.setEnabled(env is not None and env.can_adopt)
        can_elevate = bool(
            env is not None
            and env.kind == "system_python"
            and not env.broken
            and env.isolated_from_manager
            and env.executable
        )
        self.elevated_pkg_btn.setEnabled(can_elevate)
        self.pkg_batch_widget.setVisible(can_elevate)
        self.pkg_table.setVisible(can_elevate)
        self.pkg_view.setVisible(not can_elevate)
        self._update_batch_state()

    def _selected(self) -> ScannedEnv | None:
        sel = self.table.selectionModel()
        if sel is None:
            return None
        rows = sel.selectedRows()
        if not rows:
            return None
        row = rows[0].row()
        if 0 <= row < len(self._visible_results):
            return self._visible_results[row]
        return None

    def _set_scanning_ui(self, scanning: bool) -> None:
        self.quick_scan_btn.setEnabled(not scanning)
        self.full_scan_btn.setEnabled(not scanning)
        self.run_btn.setEnabled(not scanning)
        self.stop_btn.setEnabled(scanning)
        self.progress_bar.setVisible(scanning)
        self.progress_lbl.setVisible(scanning)

    def _error(self, message: str) -> None:
        self._set_scanning_ui(False)
        self.summary_lbl.setText(self._t("scan.error", message=message))

    def _run_async(self, fn, on_done) -> None:
        worker = _Worker(fn, self)
        worker.done.connect(on_done)
        worker.failed.connect(self._error)
        self._worker = worker
        worker.start()

    def _start_scan(self, fn) -> None:
        self.stop_scan()
        self.wait_idle(5000)
        self._results = []
        self._visible_results = []
        self._last_cancelled = False
        self._current_progress_path = ""
        self.table.setRowCount(0)
        self.pkg_table.setRowCount(0)
        self.pkg_view.clear()
        self._update_batch_state()
        self._cancel_token = CancellationToken()
        self._set_scanning_ui(True)
        self.progress_lbl.setText(self._t("scan.progress", count=0, path=""))
        self.summary_lbl.setText(self._t("scan.scanning"))

        worker = _ScanWorker(fn, self._cancel_token, self)
        worker.progress.connect(self._on_progress)
        worker.item_found.connect(self._on_item_found)
        worker.done.connect(self._on_scan_done)
        worker.failed.connect(self._error)
        self._worker = worker
        worker.start()

    def _on_progress(self, path_str: str) -> None:
        self._current_progress_path = path_str
        self.progress_lbl.setText(
            self._t("scan.progress", count=len(self._results), path=path_str)
        )

    def _on_item_found(self, item: ScannedEnv) -> None:
        self._results.append(item)
        if self._matches_filter(item):
            row = len(self._visible_results)
            self._visible_results.append(item)
            self.table.insertRow(row)
            self._set_row(row, item)
        self.progress_lbl.setText(
            self._t("scan.progress", count=len(self._results), path=self._current_progress_path)
        )

    def _on_scan_done(self, results: list[ScannedEnv], cancelled: bool) -> None:
        self._results = list(results)
        self._last_cancelled = bool(cancelled)
        self._set_scanning_ui(False)
        self._render()

    def start_quick_scan(self) -> None:
        self._start_scan(
            lambda cancel_token, on_progress, on_found: scan_environments(
                None,
                mode="quick",
                include_system=True,
                include_tools=True,
                cancel_token=cancel_token,
                on_progress=on_progress,
                on_found=on_found,
            )
        )

    def start_full_scan(self) -> None:
        self._start_scan(
            lambda cancel_token, on_progress, on_found: scan_environments(
                None,
                mode="full",
                with_size=False,
                include_system=True,
                include_tools=True,
                cancel_token=cancel_token,
                on_progress=on_progress,
                on_found=on_found,
            )
        )

    def choose_and_scan(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, self._t("scan.pick_root"))
        if folder:
            self.scan_paths([Path(folder)])

    def scan_paths(
        self,
        paths: list[Path],
        *,
        include_system: bool = False,
        include_tools: bool = False,
    ) -> None:
        self._start_scan(
            lambda cancel_token, on_progress, on_found: scan_environments(
                paths,
                mode="custom",
                include_system=include_system,
                include_tools=include_tools,
                cancel_token=cancel_token,
                on_progress=on_progress,
                on_found=on_found,
            )
        )

    def stop_scan(self) -> None:
        if self._cancel_token is not None:
            self._cancel_token.cancel()
        self.stop_btn.setEnabled(False)

    def wait_idle(self, ms: int = 10000) -> None:
        if self._worker is not None:
            self._worker.wait(ms)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.stop_scan()
        self.wait_idle(5000)
        super().closeEvent(event)

    def adopt_selected(self) -> None:
        env = self._selected()
        if env is None:
            return
        if env.kind != "venv" or env.broken:
            self.summary_lbl.setText(self._t("scan.adopt_unsupported"))
            return
        try:
            rec = self._broker.adopt_environment(env.suggested_env_id, env.path)
        except Exception as exc:
            self._error(str(exc))
            return
        self.summary_lbl.setText(self._t("scan.adopted", env_id=rec.env_id))
        if self._on_adopted:
            self._on_adopted()

    def _scope_label(self, scope: str) -> str:
        return self._t("pkg.scope.user_site" if scope == "user_site" else "pkg.scope.global")

    def _retranslate_pkg_scope_cells(self) -> None:
        self.pkg_table.blockSignals(True)
        for row in range(self.pkg_table.rowCount()):
            name_item = self.pkg_table.item(row, 0)
            if name_item is None:
                continue
            scope = str(name_item.data(Qt.ItemDataRole.UserRole) or "global")
            self.pkg_table.setItem(row, 2, QTableWidgetItem(self._scope_label(scope)))
        self.pkg_table.blockSignals(False)

    def _checked_packages(self) -> list[tuple[str, str]]:
        checked: list[tuple[str, str]] = []
        for row in range(self.pkg_table.rowCount()):
            item = self.pkg_table.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                scope = str(item.data(Qt.ItemDataRole.UserRole) or "global")
                checked.append((item.text(), scope))
        return checked

    def _update_batch_state(self) -> None:
        count = len(self._checked_packages())
        self.batch_remove_btn.setText(self._t("elevated.batch_remove_btn", count=count))
        env = self._selected()
        can_elevate = bool(
            env is not None
            and env.kind == "system_python"
            and not env.broken
            and env.isolated_from_manager
            and env.executable
        )
        self.batch_remove_btn.setEnabled(can_elevate and count > 0)

    def select_third_party_packages(self) -> None:
        self.pkg_table.blockSignals(True)
        for row in range(self.pkg_table.rowCount()):
            item = self.pkg_table.item(row, 0)
            if item is None:
                continue
            state = (
                Qt.CheckState.Unchecked
                if is_protected_core_package(item.text())
                else Qt.CheckState.Checked
            )
            item.setCheckState(state)
        self.pkg_table.blockSignals(False)
        self._update_batch_state()

    def clear_package_selection(self) -> None:
        self.pkg_table.blockSignals(True)
        for row in range(self.pkg_table.rowCount()):
            item = self.pkg_table.item(row, 0)
            if item is not None:
                item.setCheckState(Qt.CheckState.Unchecked)
        self.pkg_table.blockSignals(False)
        self._update_batch_state()

    def _populate_pkg_table(self, pkgs: list[dict]) -> None:
        self.pkg_table.blockSignals(True)
        self.pkg_table.setRowCount(len(pkgs))
        for row, p in enumerate(pkgs):
            scope = str(p.get("scope") or "global")
            name_item = QTableWidgetItem(str(p["name"]))
            name_item.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable
            )
            name_item.setCheckState(Qt.CheckState.Unchecked)
            name_item.setData(Qt.ItemDataRole.UserRole, scope)
            self.pkg_table.setItem(row, 0, name_item)
            self.pkg_table.setItem(row, 1, QTableWidgetItem(str(p["version"])))
            self.pkg_table.setItem(row, 2, QTableWidgetItem(self._scope_label(scope)))
        self.pkg_table.blockSignals(False)
        self._update_batch_state()

    def _theme_tokens(self) -> ThemeTokens:
        if self._tokens is not None:
            return self._tokens
        from labenv.ui.theme.tokens import LIGHT_TOKENS

        return LIGHT_TOKENS

    def load_selected_packages(self) -> None:
        env = self._selected()
        if env is None:
            return

        def _work() -> tuple[list[dict], int]:
            pkgs = deep_list_packages(self._broker, env)
            measured = 0
            if env.disk_bytes <= 0 and env.kind in ("venv", "conda", "pipx_tool", "uv_tool"):
                env_path = Path(env.path)
                if env_path.is_dir():
                    measured = dir_size(env_path)
            return pkgs, measured

        def _done(payload: tuple[list[dict], int]) -> None:
            pkgs, measured = payload
            if measured > 0 and env.disk_bytes != measured:
                env.disk_bytes = measured
                size_text = f"{measured / 1048576:.1f}"
                for row, visible in enumerate(self._visible_results):
                    if visible is env:
                        self.table.setItem(row, self.COL_SIZE, QTableWidgetItem(size_text))
                self._update_summary()
            self._populate_pkg_table(pkgs)
            if not pkgs:
                self.pkg_view.setPlainText(self._t("scan.packages_empty"))
                return
            lines = [self._t("scan.packages_header", count=len(pkgs))]
            lines.extend(f"{p['name']}=={p['version']}" for p in pkgs)
            self.pkg_view.setPlainText("\n".join(lines))

        self._run_async(_work, _done)

    def prune_cache(self) -> None:
        def _done(_out: str) -> None:
            self.summary_lbl.setText(self._t("scan.prune_done"))

        self._run_async(self._broker.uv.cache_prune, _done)

    def open_batch_remove_dialog(self) -> None:
        env = self._selected()
        if (
            env is None
            or env.kind != "system_python"
            or env.broken
            or not env.isolated_from_manager
            or not env.executable
        ):
            self.summary_lbl.setText(self._t("elevated.no_python"))
            return
        checked = self._checked_packages()
        if not checked:
            return
        tokens = self._theme_tokens()
        dlg = ElevatedPackageDialog(
            env.executable,
            tokens,
            site_packages=tuple(Path(p) for p in env.site_packages),
            initial_action="uninstall",
            batch_packages=checked,
            i18n=self._i18n,
            parent=self,
        )
        if dlg.exec() != ElevatedPackageDialog.DialogCode.Accepted:
            return
        req = dlg.build_request()

        def _done(res) -> None:
            if res.cancelled:
                self.summary_lbl.setText(self._t("elevated.cancelled"))
            elif res.succeeded:
                self.summary_lbl.setText(
                    self._t("elevated.batch_removed", count=len(req.packages))
                )
                self.load_selected_packages()
            else:
                self.summary_lbl.setText(self._t("elevated.failed", message=res.message))
                ElevatedErrorDialog(res, tokens, i18n=self._i18n, parent=self).exec()

        self._run_async(
            lambda: run_system_package_batch_uninstall(
                self._broker.uv.uv_binary,
                req.python_path,
                global_packages=req.global_packages,
                user_site_packages=req.user_site_packages,
                site_packages=tuple(Path(p) for p in env.site_packages),
                allow_break_system_packages=req.allow_break_system_packages,
                allow_protected_packages=req.allow_protected_packages,
                offline=bool(self._broker.settings.offline_mode),
            ),
            _done,
        )

    def open_elevated_dialog(self) -> None:
        env = self._selected()
        if (
            env is None
            or env.kind != "system_python"
            or env.broken
            or not env.isolated_from_manager
            or not env.executable
        ):
            self.summary_lbl.setText(self._t("elevated.no_python"))
            return
        tokens = self._theme_tokens()
        dlg = ElevatedPackageDialog(
            env.executable,
            tokens,
            site_packages=tuple(Path(p) for p in env.site_packages),
            i18n=self._i18n,
            parent=self,
        )
        if dlg.exec() != ElevatedPackageDialog.DialogCode.Accepted:
            return
        req = dlg.build_request()

        def _done(res) -> None:
            if res.cancelled:
                self.summary_lbl.setText(self._t("elevated.cancelled"))
            elif res.succeeded:
                self.summary_lbl.setText(
                    self._t(
                        "elevated.succeeded",
                        action=req.action,
                        packages=", ".join(req.packages),
                    )
                )
                self.load_selected_packages()
            else:
                self.summary_lbl.setText(self._t("elevated.failed", message=res.message))
                ElevatedErrorDialog(res, tokens, i18n=self._i18n, parent=self).exec()

        self._run_async(
            lambda: run_elevated_package_action(
                self._broker.uv.uv_binary,
                req.python_path,
                req.action,
                req.packages,
                site_packages=tuple(Path(p) for p in env.site_packages),
                allow_break_system_packages=req.allow_break_system_packages,
                allow_protected_packages=req.allow_protected_packages,
                offline=bool(self._broker.settings.offline_mode),
            ),
            _done,
        )

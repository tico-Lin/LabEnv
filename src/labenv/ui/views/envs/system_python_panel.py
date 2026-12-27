"""Single-source-of-truth panel for System Pythons (no PATH) and standalone pipx/uv tools."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QPushButton,
    QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from labenv.core.paths import path_comparison_key
from labenv.core.scanner import (
    ScannedEnv,
    deep_list_packages,
    discover_cli_tools,
    discover_system_pythons,
)
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.viewmodels.envs_vm import EnvsViewModel
from labenv.ui.widgets.empty_state import EmptyStateWidget
from labenv.ui.widgets.system_pkg_panel import SystemPackagePanel


class SystemPythonPanel(QWidget):
    """Master-Detail view pairing non-PATH Python/tool discovery with shared SystemPackagePanel."""

    def __init__(
        self,
        vm: EnvsViewModel,
        tokens: ThemeTokens,
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.vm = vm
        self._tokens = tokens
        self._i18n = coerce_i18n(i18n)
        self._items: list[ScannedEnv] = []
        self._loaded_once = False
        self._pending_select_path: str | None = None
        self._scan_gen: int = 0
        self._pkg_gen: int = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        bar = QHBoxLayout()
        self.rescan_btn = QPushButton()
        self.rescan_btn.setObjectName("PrimaryButton")
        self.rescan_btn.clicked.connect(self.scan_system)
        bar.addWidget(self.rescan_btn)
        bar.addStretch(1)
        root.addLayout(bar)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.left_stack = QStackedWidget()
        self.empty_state = EmptyStateWidget("shield", tokens)
        self.empty_state.action_clicked.connect(self.scan_system)
        self.left_stack.addWidget(self.empty_state)

        self.sys_table = QTableWidget(0, 3)
        self.sys_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.sys_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.sys_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sys_table.setAlternatingRowColors(True)
        hdr = self.sys_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.sys_table.itemSelectionChanged.connect(self._on_selected)
        self.left_stack.addWidget(self.sys_table)
        splitter.addWidget(self.left_stack)

        self.pkg_panel = SystemPackagePanel(
            vm.broker, vm.tasks, tokens, i18n=self._i18n, parent=self
        )
        self.pkg_panel.status_message.connect(self.vm.status_message.emit)
        self.pkg_panel.error_occurred.connect(self.vm.error_occurred.emit)
        self.pkg_panel.packages_changed.connect(self._reload_selected_packages)
        splitter.addWidget(self.pkg_panel)

        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        root.addWidget(splitter, 1)

        self.apply_theme(tokens)
        self.retranslate_ui()

    def _t(self, key: str, **kw: object) -> str:
        return self._i18n.t(key, **kw)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.rescan_btn.setIcon(make_svg_icon("refresh", tokens.accent_text))
        self.rescan_btn.setIconSize(QSize(15, 15))
        self.empty_state.apply_theme(tokens)
        self.pkg_panel.apply_theme(tokens)

    def retranslate_ui(self) -> None:
        self.rescan_btn.setText(self._t("envs.scan_host_btn"))
        self.empty_state.set_content(
            self._t("sys_panel.empty.title"),
            self._t("sys_panel.empty.desc"),
            self._t("envs.scan_host_btn"),
        )
        self.sys_table.setHorizontalHeaderLabels(
            [self._t("scan.col.kind"), self._t("scan.col.python"), self._t("scan.col.source")]
        )
        self.pkg_panel.retranslate_ui()
        self._render_list()

    def ensure_loaded(self) -> None:
        if not self._loaded_once:
            self.scan_system()

    def scan_system(self) -> str:
        self._loaded_once = True
        self._scan_gen += 1
        gen = self._scan_gen
        self.rescan_btn.setEnabled(False)

        def _work(_ctx):
            found = list(discover_system_pythons())
            found.extend(discover_cli_tools())
            return found

        def _ok(items: list[ScannedEnv]) -> None:
            if gen != self._scan_gen:
                return
            self.rescan_btn.setEnabled(True)
            self._items = items
            self._render_list()
            if self._pending_select_path:
                target = self._pending_select_path
                self._pending_select_path = None
                self.select_python_by_path(target)

        def _err(exc: Exception) -> None:
            if gen != self._scan_gen:
                return
            self.rescan_btn.setEnabled(True)
            self.vm.error_occurred.emit(str(exc))

        return self.vm.tasks.submit(
            self._t("vm.task.scan_host"), _work, on_success=_ok, on_error=_err
        )

    def set_items(self, items: list[ScannedEnv]) -> None:
        """Populate discovered interpreters directly (useful for testing and external refreshes)."""
        self._loaded_once = True
        self._scan_gen += 1
        self.rescan_btn.setEnabled(True)
        self._items = list(items)
        self._render_list()

    def _render_list(self) -> None:
        self.left_stack.setCurrentIndex(1 if self._items else 0)
        prev = self._selected_item()
        prev_key = prev.path if prev else None
        self.sys_table.setRowCount(len(self._items))
        reselect = -1
        for row, item in enumerate(self._items):
            kind_lbl = self._t(f"scan.kind.{item.kind}")
            it_kind = QTableWidgetItem(kind_lbl)
            it_kind.setToolTip(item.path)
            self.sys_table.setItem(row, 0, it_kind)

            label = (
                f"{item.tool_name} {item.tool_version or ''}".strip()
                if item.tool_name
                else f"Python {item.python_version or '?'}"
            )
            it_ver = QTableWidgetItem(label)
            it_ver.setToolTip(item.executable or item.path)
            self.sys_table.setItem(row, 1, it_ver)

            it_src = QTableWidgetItem(self._t(f"scan.source.{item.source}"))
            it_src.setToolTip(item.path)
            self.sys_table.setItem(row, 2, it_src)
            if prev_key and item.path == prev_key:
                reselect = row
        if reselect >= 0:
            self.sys_table.selectRow(reselect)

    def _selected_item(self) -> ScannedEnv | None:
        rows = self.sys_table.selectionModel().selectedRows()
        if not rows:
            return None
        idx = rows[0].row()
        return self._items[idx] if 0 <= idx < len(self._items) else None

    def select_python_by_path(self, path_str: str) -> bool:
        target_key = path_comparison_key(path_str)
        for row, item in enumerate(self._items):
            if path_comparison_key(item.path) == target_key or (
                item.executable and path_comparison_key(item.executable) == target_key
            ):
                self.sys_table.selectRow(row)
                return True
        if not self._loaded_once:
            self._pending_select_path = path_str
            self.scan_system()
        return False

    def _on_selected(self) -> None:
        item = self._selected_item()
        if item is None:
            self._pkg_gen += 1
            self.pkg_panel.set_target(None, manageable=False)
            self.pkg_panel.set_packages([])
            return
        can_manage = (
            item.kind == "system_python"
            and not item.broken
            and item.isolated_from_manager
            and bool(item.executable)
        )
        py_path = Path(item.executable) if item.executable else Path(item.path)
        label = (
            f"{item.tool_name} ({item.path})"
            if item.tool_name
            else f"Python {item.python_version or '?'} — {item.path}"
        )
        self.pkg_panel.set_target(py_path, label=label, manageable=can_manage)
        self._reload_selected_packages()

    def _reload_selected_packages(self) -> None:
        item = self._selected_item()
        if item is None:
            return
        self._pkg_gen += 1
        gen = self._pkg_gen

        def _ok(pkgs) -> None:
            if gen == self._pkg_gen:
                self.pkg_panel.set_packages(pkgs)

        def _err(e: Exception) -> None:
            if gen == self._pkg_gen:
                self.vm.error_occurred.emit(str(e))

        self.vm.tasks.submit(
            self._t("vm.task.inspect_host_pkgs", version=item.python_version or "?"),
            lambda _ctx: deep_list_packages(None, item),
            on_success=_ok,
            on_error=_err,
        )

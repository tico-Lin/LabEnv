"""Scan existing environments dialog (fast scan, on-demand packages, adoption)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from labenv.core.scanner import ScannedEnv, deep_list_packages, scan_environments
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n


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


class ScanDialog(QDialog):
    def __init__(
        self,
        broker,
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        on_adopted=None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._broker = broker
        self._i18n = coerce_i18n(i18n)
        self._on_adopted = on_adopted
        self._results: list[ScannedEnv] = []
        self._worker: _Worker | None = None
        self.setMinimumSize(760, 460)

        lay = QVBoxLayout(self)
        self.hint_lbl = QLabel()
        self.hint_lbl.setObjectName("MutedLabel")
        self.hint_lbl.setWordWrap(True)
        lay.addWidget(self.hint_lbl)

        bar = QHBoxLayout()
        self.run_btn = QPushButton()
        self.run_btn.setObjectName("PrimaryButton")
        self.run_btn.clicked.connect(self.choose_and_scan)
        bar.addWidget(self.run_btn)
        self.adopt_btn = QPushButton()
        self.adopt_btn.clicked.connect(self.adopt_selected)
        bar.addWidget(self.adopt_btn)
        self.packages_btn = QPushButton()
        self.packages_btn.clicked.connect(self.load_selected_packages)
        bar.addWidget(self.packages_btn)
        self.prune_btn = QPushButton()
        self.prune_btn.clicked.connect(self.prune_cache)
        bar.addWidget(self.prune_btn)
        bar.addStretch(1)
        lay.addLayout(bar)

        self.table = QTableWidget(0, 4)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.table, 1)

        self.pkg_view = QPlainTextEdit()
        self.pkg_view.setReadOnly(True)
        self.pkg_view.setMaximumHeight(110)
        lay.addWidget(self.pkg_view)

        self.summary_lbl = QLabel()
        lay.addWidget(self.summary_lbl)
        self.retranslate_ui()

    def _t(self, key: str, **kw: object) -> str:
        return self._i18n.t(key, **kw)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self._t("scan.title"))
        self.hint_lbl.setText(self._t("scan.hint"))
        self.run_btn.setText(self._t("scan.run_btn"))
        self.adopt_btn.setText(self._t("scan.adopt_btn"))
        self.packages_btn.setText(self._t("scan.packages_btn"))
        self.prune_btn.setText(self._t("scan.prune_btn"))
        self.table.setHorizontalHeaderLabels(
            [
                self._t("scan.col.path"),
                self._t("scan.col.python"),
                self._t("scan.col.size"),
                self._t("scan.col.state"),
            ]
        )
        self._render()

    def _state_text(self, e: ScannedEnv) -> str:
        if e.broken:
            return self._t("scan.state.broken")
        if not e.isolated_from_manager:
            return self._t("scan.state.blocked")
        return self._t("scan.state.ok")

    def _render(self) -> None:
        self.table.setRowCount(len(self._results))
        for row, e in enumerate(self._results):
            self.table.setItem(row, 0, QTableWidgetItem(e.path))
            self.table.setItem(row, 1, QTableWidgetItem(e.python_version or "-"))
            self.table.setItem(row, 2, QTableWidgetItem(f"{e.disk_bytes / 1048576:.1f}"))
            self.table.setItem(row, 3, QTableWidgetItem(self._state_text(e)))
        if self._results:
            total = sum(e.disk_bytes for e in self._results) / 1048576
            self.summary_lbl.setText(
                self._t("scan.summary", count=len(self._results), size=f"{total:.1f}")
            )
        else:
            self.summary_lbl.setText(self._t("scan.none"))

    def _selected(self) -> ScannedEnv | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self._results[rows[0].row()]

    def _error(self, message: str) -> None:
        self.summary_lbl.setText(self._t("scan.error", message=message))

    def _run_async(self, fn, on_done) -> None:
        self._worker = _Worker(fn, self)
        self._worker.done.connect(on_done)
        self._worker.failed.connect(self._error)
        self._worker.start()

    def choose_and_scan(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, self._t("scan.pick_root"))
        if folder:
            self.scan_paths([Path(folder)])

    def scan_paths(self, paths: list[Path]) -> None:
        self.summary_lbl.setText(self._t("scan.scanning"))
        self._run_async(lambda: scan_environments(paths), self._on_scanned)

    def _on_scanned(self, results: list[ScannedEnv]) -> None:
        self._results = list(results)
        self._render()

    def wait_idle(self, ms: int = 10000) -> None:
        if self._worker is not None:
            self._worker.wait(ms)

    def adopt_selected(self) -> None:
        env = self._selected()
        if env is None:
            return
        try:
            rec = self._broker.adopt_environment(env.suggested_env_id, env.path)
        except Exception as exc:
            self._error(str(exc))
            return
        self.summary_lbl.setText(self._t("scan.adopted", env_id=rec.env_id))
        if self._on_adopted:
            self._on_adopted()

    def load_selected_packages(self) -> None:
        env = self._selected()
        if env is None or env.broken:
            return

        def _done(pkgs: list[dict]) -> None:
            self.pkg_view.setPlainText("\n".join(f"{p['name']}=={p['version']}" for p in pkgs))

        self._run_async(lambda: deep_list_packages(self._broker, env), _done)

    def prune_cache(self) -> None:
        def _done(_out: str) -> None:
            self.summary_lbl.setText(self._t("scan.prune_done"))

        self._run_async(self._broker.uv.cache_prune, _done)

"""Throttled streaming terminal drawer preventing Qt UI freeze under high-frequency output."""

from __future__ import annotations

import threading
from collections import deque

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QTextCursor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens


class TerminalDrawer(QFrame):
    """Collapsible output console with batched 75ms flush throttling and maximumBlockCount cap."""

    cancel_requested = Signal()

    def __init__(
        self,
        tokens: ThemeTokens,
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        flush_interval_ms: int = 75,
        max_lines: int = 5000,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("TerminalDrawer")
        self._tokens = tokens
        self._i18n = coerce_i18n(i18n)
        self._active_count = 0
        self._expanded = True
        self._buf_lock = threading.Lock()
        self._pending: deque[str] = deque()
        self._flush_count = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 6, 10, 8)
        root.setSpacing(6)

        # Header bar
        header = QHBoxLayout()
        header.setSpacing(8)

        self._toggle_btn = QPushButton()
        self._toggle_btn.setFlat(True)
        self._toggle_btn.clicked.connect(self.toggle_expanded)
        header.addWidget(self._toggle_btn)

        self._status_label = QLabel()
        self._status_label.setObjectName("MutedLabel")
        header.addWidget(self._status_label)
        header.addStretch(1)

        self._cancel_btn = QPushButton()
        self._cancel_btn.setObjectName("DangerButton")
        self._cancel_btn.setEnabled(False)
        self._cancel_btn.clicked.connect(self.cancel_requested.emit)
        header.addWidget(self._cancel_btn)

        self._copy_btn = QPushButton()
        self._copy_btn.clicked.connect(self.copy_all)
        header.addWidget(self._copy_btn)

        self._clear_btn = QPushButton()
        self._clear_btn.clicked.connect(self.clear)
        header.addWidget(self._clear_btn)

        root.addLayout(header)

        # Console widget with bounded block count to prevent unbounded memory growth.
        self.console = QPlainTextEdit()
        self.console.setObjectName("TerminalConsole")
        self.console.setReadOnly(True)
        self.console.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.console.document().setMaximumBlockCount(max(100, max_lines))
        self.console.setMinimumHeight(120)
        root.addWidget(self.console)

        # Coalescing timer flushing buffered chunks in batches (50-100ms window).
        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(max(16, flush_interval_ms))
        self._flush_timer.timeout.connect(self.flush_now)
        self._flush_timer.start()

        self.apply_theme(tokens)
        self.retranslate_ui()

    def _t(self, key: str, **kwargs: object) -> str:
        return self._i18n.t(key, **kwargs)

    @property
    def flush_count(self) -> int:
        """Number of non-empty batched UI flushes performed (useful for throttling tests)."""
        return self._flush_count

    @property
    def max_lines(self) -> int:
        return self.console.document().maximumBlockCount()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        icon_size = QSize(15, 15)
        chevron = "chevron-down" if self._expanded else "chevron-up"
        self._toggle_btn.setIcon(make_svg_icon(chevron, tokens.text_secondary))
        self._toggle_btn.setIconSize(icon_size)
        self._cancel_btn.setIcon(make_svg_icon("stop", tokens.danger))
        self._cancel_btn.setIconSize(icon_size)
        self._copy_btn.setIcon(make_svg_icon("copy", tokens.text_secondary))
        self._copy_btn.setIconSize(icon_size)
        self._clear_btn.setIcon(make_svg_icon("trash", tokens.text_secondary))
        self._clear_btn.setIconSize(icon_size)

    def retranslate_ui(self) -> None:
        self._toggle_btn.setText(self._t("terminal.title"))
        self._cancel_btn.setText(self._t("terminal.cancel"))
        self._copy_btn.setText(self._t("terminal.copy"))
        self._clear_btn.setText(self._t("terminal.clear"))
        self.set_active_task_count(self._active_count)

    def set_active_task_count(self, count: int) -> None:
        self._active_count = count
        if count > 0:
            self._status_label.setText(self._t("terminal.running", count=count))
            self._cancel_btn.setEnabled(True)
        else:
            self._status_label.setText(self._t("terminal.idle"))
            self._cancel_btn.setEnabled(False)

    def append_output(self, _task_id: str, stream: str, text: str) -> None:
        """Buffer incoming output safely without repainting the widget on every line."""
        if not text:
            return
        prefix = "[ERR] " if stream == "stderr" and not text.startswith("[") else ""
        with self._buf_lock:
            self._pending.append(f"{prefix}{text}")

    def flush_now(self) -> int:
        """Flush all pending buffered chunks into QPlainTextEdit in a single batched edit."""
        with self._buf_lock:
            if not self._pending:
                return 0
            batch = "".join(self._pending)
            chunk_count = len(self._pending)
            self._pending.clear()

        scrollbar = self.console.verticalScrollBar()
        at_bottom = scrollbar.value() >= scrollbar.maximum() - 4

        cursor = self.console.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(batch)

        if at_bottom:
            scrollbar.setValue(scrollbar.maximum())

        self._flush_count += 1
        return chunk_count

    def toggle_expanded(self) -> None:
        self._expanded = not self._expanded
        self.console.setVisible(self._expanded)
        self.apply_theme(self._tokens)

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        self.console.setVisible(expanded)
        self.apply_theme(self._tokens)

    def copy_all(self) -> None:
        self.flush_now()
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.console.toPlainText())

    def clear(self) -> None:
        with self._buf_lock:
            self._pending.clear()
        self.console.clear()

"""Reusable actionable empty-state card with optional drag-and-drop mounting."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens


class EmptyStateWidget(QFrame):
    """Centered SVG icon, title, short guidance text, and optional primary CTA button."""

    action_clicked = Signal()
    path_dropped = Signal(Path)

    def __init__(
        self,
        icon_name: str,
        tokens: ThemeTokens,
        *,
        title: str = "",
        description: str = "",
        action_text: str = "",
        accept_drops: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("EmptyStateCard")
        self._icon_name = icon_name
        self._tokens = tokens
        self._accept_drops = accept_drops
        self.setAcceptDrops(accept_drops)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(32, 28, 32, 28)
        outer.setSpacing(10)
        outer.addStretch(1)

        self.icon_lbl = QLabel()
        self.icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(self.icon_lbl)

        self.title_lbl = QLabel(title)
        self.title_lbl.setObjectName("SectionTitle")
        self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_lbl.setWordWrap(True)
        self.title_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        outer.addWidget(self.title_lbl)

        self.desc_lbl = QLabel(description)
        self.desc_lbl.setObjectName("MutedLabel")
        self.desc_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.desc_lbl.setWordWrap(True)
        self.desc_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.desc_lbl.setContentsMargins(16, 2, 16, 2)
        outer.addWidget(self.desc_lbl)

        outer.addSpacing(6)
        self.action_btn = QPushButton(action_text)
        self.action_btn.setObjectName("PrimaryButton")
        self.action_btn.setVisible(bool(action_text))
        self.action_btn.clicked.connect(self.action_clicked.emit)
        outer.addWidget(self.action_btn, alignment=Qt.AlignmentFlag.AlignHCenter)

        outer.addStretch(1)
        self.apply_theme(tokens)

    def set_content(self, title: str, description: str, action_text: str = "") -> None:
        self.title_lbl.setText(title)
        self.desc_lbl.setText(description)
        self.action_btn.setText(action_text)
        self.action_btn.setVisible(bool(action_text))

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.icon_lbl.setPixmap(
            make_svg_icon(self._icon_name, tokens.text_muted).pixmap(QSize(40, 40))
        )
        self.action_btn.setIcon(make_svg_icon("plus", tokens.accent_text))
        self.action_btn.setIconSize(QSize(15, 15))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._accept_drops and event.mimeData().hasUrls():
            self.setProperty("dragHover", True)
            self.style().polish(self)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, _event) -> None:
        if self._accept_drops:
            self.setProperty("dragHover", False)
            self.style().polish(self)

    def dropEvent(self, event: QDropEvent) -> None:
        if not self._accept_drops:
            event.ignore()
            return
        self.setProperty("dragHover", False)
        self.style().polish(self)
        urls = event.mimeData().urls()
        if urls:
            local = urls[0].toLocalFile()
            if local:
                self.path_dropped.emit(Path(local))
        event.acceptProposedAction()

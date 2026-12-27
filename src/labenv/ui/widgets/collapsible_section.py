"""Minimal collapsible disclosure section using crisp SVG chevrons."""

from __future__ import annotations

from PySide6.QtCore import QSize, Signal
from PySide6.QtWidgets import QFrame, QPushButton, QVBoxLayout, QWidget

from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens


class CollapsibleSection(QFrame):
    """Progressive-disclosure container that starts collapsed by default."""

    toggled = Signal(bool)

    def __init__(
        self,
        title: str,
        tokens: ThemeTokens,
        *,
        expanded: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("CollapsibleSection")
        self._tokens = tokens
        self._expanded = expanded

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.toggle_btn = QPushButton(title)
        self.toggle_btn.setObjectName("CollapsibleToggle")
        self.toggle_btn.setFlat(True)
        self.toggle_btn.clicked.connect(self.toggle)
        root.addWidget(self.toggle_btn)

        self.content_widget = QWidget()
        self.content_layout = QVBoxLayout(self.content_widget)
        self.content_layout.setContentsMargins(10, 6, 10, 10)
        self.content_layout.setSpacing(8)
        self.content_widget.setVisible(expanded)
        root.addWidget(self.content_widget)

        self.apply_theme(tokens)

    def set_title(self, title: str) -> None:
        self.toggle_btn.setText(title)

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        changed = self._expanded != expanded
        self._expanded = expanded
        self.content_widget.setVisible(expanded)
        self.apply_theme(self._tokens)
        if changed:
            self.toggled.emit(expanded)

    def toggle(self) -> None:
        self.set_expanded(not self._expanded)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        chevron = "chevron-up" if self._expanded else "chevron-down"
        self.toggle_btn.setIcon(make_svg_icon(chevron, tokens.text_secondary))
        self.toggle_btn.setIconSize(QSize(15, 15))

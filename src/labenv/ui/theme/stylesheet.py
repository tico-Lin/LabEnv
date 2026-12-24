"""Generate clean, high-DPI-safe Qt Style Sheets (QSS) from ThemeTokens."""

from __future__ import annotations

from labenv.ui.theme.tokens import ThemeTokens


def build_stylesheet(t: ThemeTokens) -> str:
    """Build complete application QSS using point-based fonts for crisp 125%-200% Windows DPI."""
    return f"""
QWidget {{
    background-color: {t.bg_canvas};
    color: {t.text_primary};
    font-family: "Segoe UI", "Microsoft JhengHei UI", "Microsoft YaHei UI", "Yu Gothic UI", "Malgun Gothic", "Noto Sans CJK TC", "Noto Sans CJK SC", "Noto Sans CJK JP", "Noto Sans CJK KR", "Noto Sans", sans-serif;
    font-size: 10pt;
}}

QMainWindow, QDialog {{
    background-color: {t.bg_canvas};
}}

QFrame#Sidebar {{
    background-color: {t.bg_sidebar};
    border-right: 1px solid {t.border_subtle};
}}

QLabel#BrandTitle {{
    background: transparent;
    color: {t.text_primary};
    font-size: 13pt;
    font-weight: 700;
}}

QLabel#BrandSubtitle {{
    background: transparent;
    color: {t.text_muted};
    font-size: 8.5pt;
}}

QLabel#PageTitle {{
    background: transparent;
    color: {t.text_primary};
    font-size: 14pt;
    font-weight: 700;
}}

QLabel#SectionTitle {{
    background: transparent;
    color: {t.text_primary};
    font-size: 11pt;
    font-weight: 600;
}}

QLabel#MutedLabel {{
    background: transparent;
    color: {t.text_muted};
    font-size: 9pt;
}}

QPushButton#NavButton {{
    background-color: transparent;
    color: {t.text_secondary};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 8px 12px;
    text-align: left;
    font-weight: 500;
}}

QPushButton#NavButton:hover {{
    background-color: {t.bg_elevated};
    color: {t.text_primary};
}}

QPushButton#NavButton[active="true"] {{
    background-color: {t.accent_soft};
    color: {t.accent};
    border: 1px solid {t.border_subtle};
    font-weight: 600;
}}

QFrame#Card, QGroupBox {{
    background-color: {t.bg_surface};
    border: 1px solid {t.border_subtle};
    border-radius: 8px;
}}

QGroupBox {{
    margin-top: 10px;
    padding: 12px;
    font-weight: 600;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: {t.text_secondary};
}}

QFrame#DropZone {{
    background-color: {t.bg_surface};
    border: 1.5px dashed {t.border_strong};
    border-radius: 8px;
}}

QFrame#DropZone[dragHover="true"] {{
    background-color: {t.accent_soft};
    border-color: {t.accent};
}}

QPushButton {{
    background-color: {t.bg_surface};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 500;
}}

QPushButton:hover {{
    background-color: {t.bg_elevated};
    border-color: {t.accent};
}}

QPushButton:disabled {{
    color: {t.text_muted};
    border-color: {t.border_subtle};
    background-color: {t.bg_canvas};
}}

QPushButton#PrimaryButton {{
    background-color: {t.accent};
    color: {t.accent_text};
    border: 1px solid {t.accent};
    font-weight: 600;
}}

QPushButton#PrimaryButton:hover {{
    background-color: {t.accent_hover};
    border-color: {t.accent_hover};
}}

QPushButton#PrimaryButton:disabled {{
    background-color: {t.border_subtle};
    border-color: {t.border_subtle};
    color: {t.text_muted};
}}

QPushButton#DangerButton {{
    background-color: {t.danger_soft};
    color: {t.danger};
    border: 1px solid {t.danger};
    font-weight: 600;
}}

QPushButton#DangerButton:hover {{
    background-color: {t.danger};
    color: #FFFFFF;
}}

QLineEdit, QComboBox, QPlainTextEdit, QTextEdit, QSpinBox {{
    background-color: {t.bg_input};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    border-radius: 6px;
    padding: 5px 8px;
}}

QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{
    border: 1.5px solid {t.accent};
}}

QTableWidget, QTreeWidget {{
    background-color: {t.bg_surface};
    alternate-background-color: {t.bg_elevated};
    color: {t.text_primary};
    border: 1px solid {t.border_subtle};
    border-radius: 6px;
    gridline-color: {t.border_subtle};
    selection-background-color: {t.accent_soft};
    selection-color: {t.text_primary};
}}

QHeaderView::section {{
    background-color: {t.bg_sidebar};
    color: {t.text_secondary};
    border: none;
    border-bottom: 1px solid {t.border_subtle};
    border-right: 1px solid {t.border_subtle};
    padding: 6px 8px;
    font-weight: 600;
}}

QTabWidget::pane {{
    border: 1px solid {t.border_subtle};
    border-radius: 6px;
    background-color: {t.bg_surface};
}}

QTabBar::tab {{
    background-color: {t.bg_sidebar};
    color: {t.text_secondary};
    border: 1px solid {t.border_subtle};
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 6px 14px;
    margin-right: 2px;
}}

QTabBar::tab:selected {{
    background-color: {t.bg_surface};
    color: {t.accent};
    font-weight: 600;
}}

QFrame#TerminalDrawer {{
    background-color: {t.bg_surface};
    border-top: 1px solid {t.border_strong};
}}

QPlainTextEdit#TerminalConsole {{
    background-color: {t.bg_terminal};
    color: {t.text_terminal};
    border: 1px solid {t.border_subtle};
    border-radius: 4px;
    font-family: "Cascadia Code", "Consolas", "JetBrains Mono", monospace;
    font-size: 9pt;
    padding: 6px;
}}

QFrame#AlertBanner[level="danger"] {{
    background-color: {t.danger_soft};
    border: 1px solid {t.danger};
    border-radius: 6px;
}}

QFrame#AlertBanner[level="warning"] {{
    background-color: {t.warning_soft};
    border: 1px solid {t.warning};
    border-radius: 6px;
}}

QFrame#AlertBanner[level="success"] {{
    background-color: {t.success_soft};
    border: 1px solid {t.success};
    border-radius: 6px;
}}

QStatusBar {{
    background-color: {t.bg_sidebar};
    color: {t.text_secondary};
    border-top: 1px solid {t.border_subtle};
}}
"""

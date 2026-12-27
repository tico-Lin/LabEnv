"""Unified 3-segment Environments workspace (Managed / System Python & Tools / Disk Scan)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.viewmodels.envs_vm import EnvsViewModel
from labenv.ui.views.envs.disk_scan_panel import DiskScanPanel
from labenv.ui.views.envs.managed_envs_panel import ManagedEnvsPanel
from labenv.ui.views.envs.system_python_panel import SystemPythonPanel


class EnvsView(QWidget):
    """Hosts the 3 segmented environment workspaces with zero duplicate tables or giant modals."""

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

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        top = QHBoxLayout()
        self.title_lbl = QLabel()
        self.title_lbl.setObjectName("PageTitle")
        top.addWidget(self.title_lbl)
        top.addStretch(1)

        self.seg_managed_btn = QPushButton()
        self.seg_managed_btn.setObjectName("SegmentButton")
        self.seg_managed_btn.clicked.connect(lambda: self.switch_segment(0))
        top.addWidget(self.seg_managed_btn)

        self.seg_system_btn = QPushButton()
        self.seg_system_btn.setObjectName("SegmentButton")
        self.seg_system_btn.clicked.connect(lambda: self.switch_segment(1))
        top.addWidget(self.seg_system_btn)

        self.seg_scan_btn = QPushButton()
        self.seg_scan_btn.setObjectName("SegmentButton")
        self.seg_scan_btn.clicked.connect(lambda: self.switch_segment(2))
        top.addWidget(self.seg_scan_btn)
        self._seg_buttons = [self.seg_managed_btn, self.seg_system_btn, self.seg_scan_btn]
        root.addLayout(top)

        self.segment_stack = QStackedWidget()
        self.managed_panel = ManagedEnvsPanel(vm, tokens, i18n=self._i18n, parent=self)
        self.system_panel = SystemPythonPanel(vm, tokens, i18n=self._i18n, parent=self)
        self.disk_scan_panel = DiskScanPanel(vm.broker, tokens=tokens, i18n=self._i18n, parent=self)

        self.disk_scan_panel.env_adopted.connect(self.vm.refresh_envs)
        self.disk_scan_panel.manage_system_python_requested.connect(self._jump_to_system_python)

        self.segment_stack.addWidget(self.managed_panel)
        self.segment_stack.addWidget(self.system_panel)
        self.segment_stack.addWidget(self.disk_scan_panel)
        root.addWidget(self.segment_stack, 1)

        self.apply_theme(tokens)
        self.retranslate_ui()
        self.switch_segment(0)

    def _t(self, key: str, **kw: object) -> str:
        return self._i18n.t(key, **kw)

    def switch_segment(self, index: int) -> None:
        self.segment_stack.setCurrentIndex(index)
        for idx, btn in enumerate(self._seg_buttons):
            btn.setProperty("active", idx == index)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if index == 1:
            self.system_panel.ensure_loaded()

    def _jump_to_system_python(self, path_str: str) -> None:
        self.switch_segment(1)
        self.system_panel.select_python_by_path(path_str)

    def open_create_env_dialog(self) -> None:
        self.switch_segment(0)
        self.managed_panel.open_create_env_dialog()

    def open_scan_view(self) -> DiskScanPanel:
        self.switch_segment(2)
        return self.disk_scan_panel

    def wait_idle(self) -> None:
        self.disk_scan_panel.wait_idle()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.managed_panel.apply_theme(tokens)
        self.system_panel.apply_theme(tokens)
        self.disk_scan_panel.apply_theme(tokens)

    def retranslate_ui(self) -> None:
        self.title_lbl.setText(self._t("envs.title"))
        self.seg_managed_btn.setText(self._t("envs.seg.managed"))
        self.seg_system_btn.setText(self._t("envs.seg.system"))
        self.seg_scan_btn.setText(self._t("envs.seg.scan"))
        self.managed_panel.retranslate_ui()
        self.system_panel.retranslate_ui()
        self.disk_scan_panel.retranslate_ui()

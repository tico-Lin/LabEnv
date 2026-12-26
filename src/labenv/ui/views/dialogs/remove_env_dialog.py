"""Confirmation dialog for safely removing a managed or imported virtual environment."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from labenv.core.models import AppRecord, EnvRecord, ExtensionRecord
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens


@dataclass(frozen=True)
class RemoveEnvRequest:
    env_id: str
    delete_files: bool
    unbind_apps: bool


class RemoveEnvDialog(QDialog):
    """Explicit confirmation dialog for removing an environment and optionally its files."""

    def __init__(
        self,
        env: EnvRecord,
        bound_apps: Sequence[AppRecord],
        bound_exts: Sequence[ExtensionRecord],
        tokens: ThemeTokens,
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._i18n = coerce_i18n(i18n)
        self._env = env
        self._has_bindings = bool(bound_apps or bound_exts)

        self.setWindowTitle(self._t("dialog.remove_env.title"))
        self.setMinimumWidth(520)

        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        banner = QFrame()
        banner.setObjectName("AlertBanner")
        banner.setProperty("level", "warning")
        b_lay = QHBoxLayout(banner)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(make_svg_icon("alert", tokens.warning).pixmap(22, 22))
        b_lay.addWidget(icon_lbl)
        summary_lbl = QLabel(self._t("dialog.remove_env.summary", env_id=env.env_id))
        summary_lbl.setWordWrap(True)
        b_lay.addWidget(summary_lbl, 1)
        lay.addWidget(banner)

        form = QFormLayout()
        form.setSpacing(6)
        env_id_lbl = QLabel(env.env_id)
        env_id_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addRow(self._t("envs.col.env_id"), env_id_lbl)

        path_lbl = QLabel(str(env.venv_path))
        path_lbl.setWordWrap(True)
        path_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addRow(self._t("envs.col.path"), path_lbl)
        lay.addLayout(form)

        bound_hdr = QLabel(self._t("dialog.remove_env.bound_header"))
        lay.addWidget(bound_hdr)

        lines: list[str] = []
        for app in bound_apps:
            lines.append(f"app:{app.app_id} ({app.display_name})")
        for ext in bound_exts:
            lines.append(f"ext:{ext.ext_id} ({ext.display_name})")
        if not lines:
            lines.append(self._t("dialog.remove_env.bound_none"))

        self.bound_view = QPlainTextEdit("\n".join(lines))
        self.bound_view.setReadOnly(True)
        self.bound_view.setMaximumHeight(110)
        lay.addWidget(self.bound_view)

        # Managed environments default to deleting disk files; external imported envs keep disk files.
        delete_key = (
            "dialog.remove_env.delete_files_managed"
            if env.is_managed
            else "dialog.remove_env.delete_files_external"
        )
        self.delete_files_check = QCheckBox(self._t(delete_key))
        self.delete_files_check.setChecked(bool(env.is_managed))
        lay.addWidget(self.delete_files_check)

        self.unbind_check: QCheckBox | None = None
        if self._has_bindings:
            self.unbind_check = QCheckBox(
                self._t(
                    "dialog.remove_env.unbind_ack",
                    count=len(bound_apps) + len(bound_exts),
                )
            )
            self.unbind_check.setChecked(False)
            self.unbind_check.toggled.connect(self._update_ok_state)
            lay.addWidget(self.unbind_check)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton(self._t("common.cancel"))
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        self.ok_btn = QPushButton(self._t("dialog.remove_env.confirm_btn"))
        self.ok_btn.setObjectName("DangerButton")
        self.ok_btn.setIcon(make_svg_icon("trash", tokens.accent_text))
        self.ok_btn.clicked.connect(self.accept)
        btns.addWidget(self.ok_btn)
        lay.addLayout(btns)

        self._update_ok_state()

    def _t(self, key: str, **kwargs: object) -> str:
        return self._i18n.t(key, **kwargs)

    def _update_ok_state(self) -> None:
        can_proceed = self.unbind_check is None or self.unbind_check.isChecked()
        self.ok_btn.setEnabled(can_proceed)

    def build_request(self) -> RemoveEnvRequest:
        return RemoveEnvRequest(
            env_id=self._env.env_id,
            delete_files=self.delete_files_check.isChecked(),
            unbind_apps=(
                self.unbind_check.isChecked() if self.unbind_check is not None else False
            ),
        )

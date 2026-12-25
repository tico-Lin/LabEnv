"""One-shot elevated system Python package action dialog (zero persistent admin rights)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from labenv.core.elevated import ElevatedAction, detect_externally_managed
from labenv.core.validators import parse_requirement_spec
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens

_SPLIT_RE = re.compile(r"[,\s]+")


@dataclass(frozen=True)
class ElevatedActionRequest:
    python_path: Path
    action: ElevatedAction
    packages: tuple[str, ...]
    allow_break_system_packages: bool


class ElevatedPackageDialog(QDialog):
    """Explicit confirmation dialog for a single, short-lived elevated package operation."""

    def __init__(
        self,
        python_path: Path | str,
        tokens: ThemeTokens,
        *,
        site_packages: tuple[Path, ...] = (),
        initial_action: ElevatedAction = "install",
        initial_package: str = "",
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._i18n = coerce_i18n(i18n)
        self._tokens = tokens
        self.python_path = Path(python_path)
        self.pep668_marker = detect_externally_managed(self.python_path, site_packages)

        self.setWindowTitle(self._t("elevated.title"))
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # Notice banner with shield SVG icon (zero Emoji)
        banner = QFrame()
        banner.setObjectName("AlertBanner")
        banner.setProperty("level", "warning")
        b_lay = QHBoxLayout(banner)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(make_svg_icon("shield", tokens.warning).pixmap(22, 22))
        b_lay.addWidget(icon_lbl)
        notice_lbl = QLabel(self._t("elevated.notice"))
        notice_lbl.setWordWrap(True)
        b_lay.addWidget(notice_lbl, 1)
        layout.addWidget(banner)

        form = QFormLayout()
        form.setSpacing(8)

        self.target_label = QLabel(str(self.python_path))
        self.target_label.setWordWrap(True)
        self.target_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addRow(self._t("elevated.target_label"), self.target_label)

        self.action_combo = QComboBox()
        self.action_combo.addItem(self._t("elevated.action.install"), "install")
        self.action_combo.addItem(self._t("elevated.action.upgrade"), "upgrade")
        self.action_combo.addItem(self._t("elevated.action.uninstall"), "uninstall")
        idx = self.action_combo.findData(initial_action)
        if idx >= 0:
            self.action_combo.setCurrentIndex(idx)
        form.addRow(self._t("elevated.action_label"), self.action_combo)

        self.pkgs_edit = QLineEdit(initial_package)
        self.pkgs_edit.setPlaceholderText(self._t("elevated.pkgs_placeholder"))
        self.pkgs_edit.textChanged.connect(self._validate_form)
        form.addRow(self._t("elevated.pkgs_label"), self.pkgs_edit)

        layout.addLayout(form)

        # PEP 668 EXTERNALLY-MANAGED explicit risk warning & gate checkbox
        self.pep668_banner: QFrame | None = None
        self.pep668_check: QCheckBox | None = None
        if self.pep668_marker is not None:
            self.pep668_banner = QFrame()
            self.pep668_banner.setObjectName("AlertBanner")
            self.pep668_banner.setProperty("level", "error")
            p_lay = QVBoxLayout(self.pep668_banner)
            warn_lbl = QLabel(self._t("elevated.pep668_warning", marker=str(self.pep668_marker)))
            warn_lbl.setWordWrap(True)
            p_lay.addWidget(warn_lbl)
            self.pep668_check = QCheckBox(self._t("elevated.pep668_ack"))
            self.pep668_check.toggled.connect(self._validate_form)
            p_lay.addWidget(self.pep668_check)
            layout.addWidget(self.pep668_banner)

        self.error_label = QLabel("")
        self.error_label.setObjectName("MutedLabel")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton(self._t("common.cancel"))
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        self.ok_btn = QPushButton(self._t("elevated.confirm_btn"))
        self.ok_btn.setObjectName("PrimaryButton")
        self.ok_btn.setIcon(make_svg_icon("shield", tokens.accent_text))
        self.ok_btn.setEnabled(False)
        self.ok_btn.clicked.connect(self.accept)
        btns.addWidget(self.ok_btn)
        layout.addLayout(btns)

        self._validate_form()

    def _t(self, key: str, **kwargs: object) -> str:
        return self._i18n.t(key, **kwargs)

    def _parsed_packages(self) -> tuple[str, ...]:
        raw = self.pkgs_edit.text().strip()
        if not raw:
            return ()
        parts = [p.strip() for p in _SPLIT_RE.split(raw) if p.strip()]
        validated: list[str] = []
        for p in parts:
            _, clean = parse_requirement_spec(p)
            validated.append(clean)
        return tuple(validated)

    def _validate_form(self) -> None:
        pkgs_ok = False
        err = ""
        raw = self.pkgs_edit.text().strip()
        if not raw:
            err = self._t("elevated.empty_pkgs")
        else:
            try:
                pkgs = self._parsed_packages()
                pkgs_ok = bool(pkgs)
            except Exception as exc:
                err = str(exc)
        pep_ok = self.pep668_check is None or self.pep668_check.isChecked()
        self.error_label.setText(err)
        self.ok_btn.setEnabled(pkgs_ok and pep_ok)

    def build_request(self) -> ElevatedActionRequest:
        return ElevatedActionRequest(
            python_path=self.python_path,
            action=str(self.action_combo.currentData()),  # type: ignore[arg-type]
            packages=self._parsed_packages(),
            allow_break_system_packages=(
                self.pep668_check.isChecked() if self.pep668_check is not None else False
            ),
        )

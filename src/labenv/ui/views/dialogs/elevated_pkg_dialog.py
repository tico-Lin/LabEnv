"""One-shot elevated system Python package action & error diagnostic dialogs (zero persistent admin rights)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from labenv.core.elevated import (
    ElevatedAction,
    ElevatedResult,
    detect_externally_managed,
    format_diagnostic_report,
    is_protected_core_package,
)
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
    global_packages: tuple[str, ...] = ()
    user_site_packages: tuple[str, ...] = ()
    allow_protected_packages: bool = False


class ElevatedPackageDialog(QDialog):
    """Explicit confirmation dialog for a single or batch elevated/user-site package operation."""

    def __init__(
        self,
        python_path: Path | str,
        tokens: ThemeTokens,
        *,
        site_packages: tuple[Path, ...] = (),
        initial_action: ElevatedAction = "install",
        initial_package: str = "",
        batch_packages: Sequence[tuple[str, str]] = (),
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._i18n = coerce_i18n(i18n)
        self._tokens = tokens
        self.python_path = Path(python_path)
        self.pep668_marker = detect_externally_managed(self.python_path, site_packages)
        self._batch_mode = bool(batch_packages)

        global_list: list[str] = []
        user_list: list[str] = []
        seen_global: set[str] = set()
        seen_user: set[str] = set()
        review_lines: list[str] = []
        for raw_name, raw_scope in batch_packages:
            name = raw_name.strip()
            if not name:
                continue
            norm, _ = parse_requirement_spec(name)
            scope = "user_site" if raw_scope == "user_site" else "global"
            if scope == "user_site":
                if norm not in seen_user:
                    seen_user.add(norm)
                    user_list.append(norm)
                    review_lines.append(f"{name} ({self._t('pkg.scope.user_site')})")
            else:
                if norm not in seen_global:
                    seen_global.add(norm)
                    global_list.append(norm)
                    review_lines.append(f"{name} ({self._t('pkg.scope.global')})")

        self._global_packages: tuple[str, ...] = tuple(global_list)
        self._user_site_packages: tuple[str, ...] = tuple(user_list)

        self.setWindowTitle(self._t("elevated.title"))
        self.setMinimumWidth(540)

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
        target_action = "uninstall" if self._batch_mode else initial_action
        idx = self.action_combo.findData(target_action)
        if idx >= 0:
            self.action_combo.setCurrentIndex(idx)
        if self._batch_mode:
            self.action_combo.setEnabled(False)
        self.action_combo.currentIndexChanged.connect(lambda _i: self._validate_form())
        form.addRow(self._t("elevated.action_label"), self.action_combo)

        all_batch_names = list(dict.fromkeys([*self._global_packages, *self._user_site_packages]))
        initial_text = ", ".join(all_batch_names) if self._batch_mode else initial_package
        self.pkgs_edit = QLineEdit(initial_text)
        self.pkgs_edit.setPlaceholderText(self._t("elevated.pkgs_placeholder"))
        self.pkgs_edit.setReadOnly(self._batch_mode)
        self.pkgs_edit.textChanged.connect(self._validate_form)
        form.addRow(self._t("elevated.pkgs_label"), self.pkgs_edit)

        layout.addLayout(form)

        # Batch summary & read-only review list
        self.batch_summary_label: QLabel | None = None
        self.batch_list_view: QPlainTextEdit | None = None
        if self._batch_mode:
            self.batch_summary_label = QLabel(
                self._t(
                    "elevated.batch_summary",
                    total=len(self._global_packages) + len(self._user_site_packages),
                    global_count=len(self._global_packages),
                    user_count=len(self._user_site_packages),
                )
            )
            self.batch_summary_label.setWordWrap(True)
            layout.addWidget(self.batch_summary_label)

            self.batch_list_view = QPlainTextEdit("\n".join(review_lines))
            self.batch_list_view.setReadOnly(True)
            self.batch_list_view.setMaximumHeight(120)
            layout.addWidget(self.batch_list_view)

        # Protected core package warning & explicit override gate
        self.protected_banner = QFrame()
        self.protected_banner.setObjectName("AlertBanner")
        self.protected_banner.setProperty("level", "error")
        prot_lay = QVBoxLayout(self.protected_banner)
        self.protected_warn_lbl = QLabel("")
        self.protected_warn_lbl.setWordWrap(True)
        prot_lay.addWidget(self.protected_warn_lbl)
        self.protected_check = QCheckBox(self._t("elevated.protected_ack"))
        self.protected_check.toggled.connect(self._validate_form)
        prot_lay.addWidget(self.protected_check)
        self.protected_banner.setVisible(False)
        layout.addWidget(self.protected_banner)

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
        if self._batch_mode:
            return tuple(dict.fromkeys([*self._global_packages, *self._user_site_packages]))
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
        pkgs: tuple[str, ...] = ()
        pkgs_ok = False
        err = ""
        if self._batch_mode:
            pkgs = self._parsed_packages()
            pkgs_ok = bool(pkgs)
        else:
            raw = self.pkgs_edit.text().strip()
            if not raw:
                err = self._t("elevated.empty_pkgs")
            else:
                try:
                    pkgs = self._parsed_packages()
                    pkgs_ok = bool(pkgs)
                except Exception as exc:
                    err = str(exc)

        is_uninstall = str(self.action_combo.currentData()) == "uninstall"
        protected_hits = (
            sorted({p for p in pkgs if is_protected_core_package(p)})
            if (is_uninstall and pkgs_ok)
            else []
        )
        if protected_hits:
            self.protected_warn_lbl.setText(
                self._t("elevated.protected_warning", packages=", ".join(protected_hits))
            )
            self.protected_banner.setVisible(True)
            protected_ok = self.protected_check.isChecked()
        else:
            self.protected_banner.setVisible(False)
            self.protected_check.blockSignals(True)
            self.protected_check.setChecked(False)
            self.protected_check.blockSignals(False)
            protected_ok = True

        pep_ok = self.pep668_check is None or self.pep668_check.isChecked()
        self.error_label.setText(err)
        self.ok_btn.setEnabled(pkgs_ok and pep_ok and protected_ok)

    def build_request(self) -> ElevatedActionRequest:
        pkgs = self._parsed_packages()
        action = str(self.action_combo.currentData())
        allow_prot = (
            action == "uninstall"
            and any(is_protected_core_package(p) for p in pkgs)
            and self.protected_check.isChecked()
        )
        if self._batch_mode:
            global_pkgs = self._global_packages
            user_pkgs = self._user_site_packages
        else:
            global_pkgs = pkgs
            user_pkgs = ()
        return ElevatedActionRequest(
            python_path=self.python_path,
            action=action,  # type: ignore[arg-type]
            packages=pkgs,
            allow_break_system_packages=(
                self.pep668_check.isChecked() if self.pep668_check is not None else False
            ),
            global_packages=global_pkgs,
            user_site_packages=user_pkgs,
            allow_protected_packages=allow_prot,
        )


class ElevatedErrorDialog(QDialog):
    """Copyable diagnostic report dialog shown when an elevated or user-site operation fails."""

    def __init__(
        self,
        result: ElevatedResult,
        tokens: ThemeTokens,
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._i18n = coerce_i18n(i18n)
        self._report = format_diagnostic_report(result)
        self.setWindowTitle(self._i18n.t("elevated.error_dialog_title"))
        self.setMinimumSize(620, 380)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        banner = QFrame()
        banner.setObjectName("AlertBanner")
        banner.setProperty("level", "error")
        b_lay = QHBoxLayout(banner)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(make_svg_icon("alert", tokens.danger).pixmap(22, 22))
        b_lay.addWidget(icon_lbl)
        intro_lbl = QLabel(self._i18n.t("elevated.error_dialog_intro"))
        intro_lbl.setWordWrap(True)
        b_lay.addWidget(intro_lbl, 1)
        lay.addWidget(banner)

        self.details_view = QPlainTextEdit(self._report)
        self.details_view.setReadOnly(True)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.details_view.setFont(mono)
        lay.addWidget(self.details_view, 1)

        btns = QHBoxLayout()
        self.copy_btn = QPushButton(self._i18n.t("elevated.copy_details_btn"))
        self.copy_btn.setIcon(make_svg_icon("copy", tokens.text_secondary))
        self.copy_btn.clicked.connect(self._copy_details)
        btns.addWidget(self.copy_btn)
        btns.addStretch(1)

        close_btn = QPushButton(self._i18n.t("common.close"))
        close_btn.setObjectName("PrimaryButton")
        close_btn.clicked.connect(self.accept)
        btns.addWidget(close_btn)
        lay.addLayout(btns)

    def _copy_details(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self._report)

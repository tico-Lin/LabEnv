"""Dialogs for logical micro-app binding (Tier 1-3) and duplicate app_id resolution."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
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

from labenv.core.errors import DuplicateAppError, ValidationError
from labenv.core.manifest import discover_target
from labenv.core.models import CwdPolicy, EnvRecord
from labenv.core.validators import suggest_kebab_id, validate_kebab_id
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens


@dataclass(frozen=True)
class BindAppRequest:
    target_path: Path
    app_id: str
    display_name: str
    env_id: str
    cwd_policy: CwdPolicy
    extra_dependencies: tuple[str, ...]
    sync_dependencies: bool


class BindAppDialog(QDialog):
    """Guides binding a Tier 1 single-file script or Tier 2/3 project to a managed venv."""

    def __init__(
        self,
        envs: list[EnvRecord],
        tokens: ThemeTokens,
        *,
        initial_path: Path | None = None,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._i18n = coerce_i18n(i18n)
        self.setWindowTitle(self._t("dialog.bind.title"))
        self.setMinimumWidth(520)
        self._tokens = tokens
        self._envs = envs

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # Target path picker (supports both single .py file and folder)
        path_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText(self._t("dialog.bind.path_placeholder"))
        self.path_edit.textChanged.connect(self._on_path_changed)
        path_row.addWidget(self.path_edit, 1)

        pick_file_btn = QPushButton(self._t("dialog.bind.file_btn"))
        pick_file_btn.setIcon(make_svg_icon("folder", tokens.text_secondary))
        pick_file_btn.clicked.connect(self._browse_file)
        path_row.addWidget(pick_file_btn)

        pick_dir_btn = QPushButton(self._t("dialog.bind.folder_btn"))
        pick_dir_btn.setIcon(make_svg_icon("folder", tokens.text_secondary))
        pick_dir_btn.clicked.connect(self._browse_folder)
        path_row.addWidget(pick_dir_btn)
        layout.addLayout(path_row)

        self.tier_label = QLabel(self._t("dialog.bind.tier_empty"))
        self.tier_label.setObjectName("MutedLabel")
        layout.addWidget(self.tier_label)

        form = QFormLayout()
        form.setSpacing(8)

        self.app_id_edit = QLineEdit()
        self.app_id_edit.setPlaceholderText(self._t("dialog.bind.app_id_placeholder"))
        self.app_id_edit.textChanged.connect(self._validate_form)
        form.addRow(self._t("dialog.bind.app_id"), self.app_id_edit)

        self.id_hint = QLabel(self._t("dialog.bind.id_hint"))
        self.id_hint.setObjectName("MutedLabel")
        form.addRow("", self.id_hint)

        self.name_edit = QLineEdit()
        form.addRow(self._t("dialog.bind.display_name"), self.name_edit)

        self.env_combo = QComboBox()
        for env in envs:
            self.env_combo.addItem(f"{env.env_id} (Python {env.python_version})", env.env_id)
        form.addRow(self._t("dialog.bind.target_venv"), self.env_combo)

        self.cwd_combo = QComboBox()
        self.cwd_combo.addItem(self._t("dialog.bind.cwd_caller"), "caller")
        self.cwd_combo.addItem(self._t("dialog.bind.cwd_app_root"), "app_root")
        form.addRow(self._t("dialog.bind.cwd_policy"), self.cwd_combo)

        self.deps_edit = QPlainTextEdit()
        self.deps_edit.setPlaceholderText(self._t("dialog.bind.extra_deps_placeholder"))
        self.deps_edit.setMaximumHeight(85)
        form.addRow(self._t("dialog.bind.extra_deps"), self.deps_edit)

        self.sync_check = QCheckBox(self._t("dialog.bind.sync_check"))
        self.sync_check.setChecked(True)
        form.addRow("", self.sync_check)

        layout.addLayout(form)

        # Action buttons
        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton(self._t("common.cancel"))
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        self.ok_btn = QPushButton(self._t("dialog.bind.ok_btn"))
        self.ok_btn.setObjectName("PrimaryButton")
        self.ok_btn.setEnabled(False)
        self.ok_btn.clicked.connect(self.accept)
        btns.addWidget(self.ok_btn)
        layout.addLayout(btns)

        if initial_path is not None:
            self.path_edit.setText(str(initial_path))
        self._validate_form()

    def _t(self, key: str, **kwargs: object) -> str:
        return self._i18n.t(key, **kwargs)

    def _browse_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self._t("dialog.bind.pick_file_title"),
            "",
            self._t("dialog.bind.pick_file_filter"),
        )
        if path:
            self.path_edit.setText(path)

    def _browse_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, self._t("dialog.bind.pick_dir_title"))
        if path:
            self.path_edit.setText(path)

    def _on_path_changed(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned or not Path(cleaned).exists():
            self.tier_label.setText(self._t("dialog.bind.tier_missing"))
            self._validate_form()
            return
        try:
            disc = discover_target(Path(cleaned))
        except Exception as exc:
            self.tier_label.setText(self._t("dialog.bind.discovery_note", error=exc))
            self._validate_form()
            return

        tier_names = {
            1: self._t("dialog.bind.tier_1"),
            2: self._t("dialog.bind.tier_2"),
            3: self._t("dialog.bind.tier_3"),
        }
        dep_summary = (
            self._t("dialog.bind.deps_count", count=len(disc.dependencies))
            if disc.dependencies
            else self._t("dialog.bind.deps_none")
        )
        self.tier_label.setText(
            self._t(
                "dialog.bind.detected",
                tier=tier_names.get(disc.integration_tier, self._t("dialog.bind.tier_1")),
                entry_type=disc.entry_type,
                entry_target=disc.entry_target,
                deps=dep_summary,
            )
        )
        suggested = disc.app_id or suggest_kebab_id(disc.display_name)
        if not self.app_id_edit.text().strip() or disc.app_id:
            self.app_id_edit.setText(suggested)
        if not self.name_edit.text().strip() or disc.display_name:
            self.name_edit.setText(disc.display_name or suggested)
        idx = self.cwd_combo.findData(disc.cwd_policy)
        if idx >= 0:
            self.cwd_combo.setCurrentIndex(idx)
        self._validate_form()

    def _validate_form(self) -> None:
        path_ok = bool(self.path_edit.text().strip()) and Path(self.path_edit.text().strip()).exists()
        env_ok = self.env_combo.count() > 0
        id_raw = self.app_id_edit.text().strip()
        id_ok = False
        if not id_raw:
            self.id_hint.setText(self._t("dialog.bind.id_hint_empty"))
        else:
            try:
                validate_kebab_id(id_raw, field_name="app_id")
                id_ok = True
                self.id_hint.setText(self._t("dialog.bind.id_hint_valid"))
            except ValidationError as exc:
                self.id_hint.setText(str(exc))
        self.ok_btn.setEnabled(path_ok and env_ok and id_ok)

    def build_request(self) -> BindAppRequest:
        raw_lines = self.deps_edit.toPlainText().splitlines()
        extra_deps = tuple(line.strip() for line in raw_lines if line.strip() and not line.strip().startswith("#"))
        return BindAppRequest(
            target_path=Path(self.path_edit.text().strip()),
            app_id=validate_kebab_id(self.app_id_edit.text().strip(), field_name="app_id"),
            display_name=self.name_edit.text().strip() or self.app_id_edit.text().strip(),
            env_id=str(self.env_combo.currentData()),
            cwd_policy=str(self.cwd_combo.currentData()),  # type: ignore[arg-type]
            extra_dependencies=extra_deps,
            sync_dependencies=self.sync_check.isChecked(),
        )


class DuplicateAppResolveDialog(QDialog):
    """Modal preventing duplicate app_id registration and offering safe Relocation."""

    def __init__(
        self,
        error: DuplicateAppError,
        incoming_path: Path,
        tokens: ThemeTokens,
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._i18n = coerce_i18n(i18n)
        self.setWindowTitle(self._i18n.t("dialog.dup.title"))
        self.setMinimumWidth(480)
        self.relocate_chosen = False

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        banner = QFrame()
        banner.setObjectName("AlertBanner")
        banner.setProperty("level", "warning")
        b_lay = QHBoxLayout(banner)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(make_svg_icon("alert", tokens.warning).pixmap(22, 22))
        b_lay.addWidget(icon_lbl)
        msg = QLabel(self._i18n.t("dialog.dup.banner", app_id=error.app_id))
        msg.setWordWrap(True)
        b_lay.addWidget(msg, 1)
        layout.addWidget(banner)

        details = QLabel(
            self._i18n.t(
                "dialog.dup.details",
                existing=error.existing_root,
                incoming=incoming_path,
            )
        )
        details.setWordWrap(True)
        details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(details)

        btns = QHBoxLayout()
        btns.addStretch(1)
        keep_btn = QPushButton(self._i18n.t("dialog.dup.keep_btn"))
        keep_btn.clicked.connect(self.reject)
        btns.addWidget(keep_btn)

        reloc_btn = QPushButton(self._i18n.t("dialog.dup.relocate_btn"))
        reloc_btn.setObjectName("PrimaryButton")
        reloc_btn.clicked.connect(self._choose_relocate)
        btns.addWidget(reloc_btn)
        layout.addLayout(btns)

    def _choose_relocate(self) -> None:
        self.relocate_chosen = True
        self.accept()

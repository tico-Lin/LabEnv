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
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Bind Micro-App")
        self.setMinimumWidth(520)
        self._tokens = tokens
        self._envs = envs

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # Target path picker (supports both single .py file and folder)
        path_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Select a .py script (Tier 1) or micro-app folder (Tier 2/3)...")
        self.path_edit.textChanged.connect(self._on_path_changed)
        path_row.addWidget(self.path_edit, 1)

        pick_file_btn = QPushButton("File...")
        pick_file_btn.setIcon(make_svg_icon("folder", tokens.text_secondary))
        pick_file_btn.clicked.connect(self._browse_file)
        path_row.addWidget(pick_file_btn)

        pick_dir_btn = QPushButton("Folder...")
        pick_dir_btn.setIcon(make_svg_icon("folder", tokens.text_secondary))
        pick_dir_btn.clicked.connect(self._browse_folder)
        path_row.addWidget(pick_dir_btn)
        layout.addLayout(path_row)

        self.tier_label = QLabel("Detected tier: -")
        self.tier_label.setObjectName("MutedLabel")
        layout.addWidget(self.tier_label)

        form = QFormLayout()
        form.setSpacing(8)

        self.app_id_edit = QLineEdit()
        self.app_id_edit.setPlaceholderText("kebab-case (e.g. xas-plotter)")
        self.app_id_edit.textChanged.connect(self._validate_form)
        form.addRow("Logical App ID:", self.app_id_edit)

        self.id_hint = QLabel("Immutable kebab-case ID (lowercase letters, digits, hyphens).")
        self.id_hint.setObjectName("MutedLabel")
        form.addRow("", self.id_hint)

        self.name_edit = QLineEdit()
        form.addRow("Display Name:", self.name_edit)

        self.env_combo = QComboBox()
        for env in envs:
            self.env_combo.addItem(f"{env.env_id} (Python {env.python_version})", env.env_id)
        form.addRow("Target Venv:", self.env_combo)

        self.cwd_combo = QComboBox()
        self.cwd_combo.addItem("Caller Working Directory (caller)", "caller")
        self.cwd_combo.addItem("App Source Directory (app_root - legacy scripts)", "app_root")
        form.addRow("CWD Policy:", self.cwd_combo)

        self.deps_edit = QPlainTextEdit()
        self.deps_edit.setPlaceholderText("Optional extra PEP 508 dependencies (one per line)")
        self.deps_edit.setMaximumHeight(85)
        form.addRow("Extra Deps:", self.deps_edit)

        self.sync_check = QCheckBox("Automatically transfer & conflict-check dependencies into target venv")
        self.sync_check.setChecked(True)
        form.addRow("", self.sync_check)

        layout.addLayout(form)

        # Action buttons
        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        self.ok_btn = QPushButton("Bind Micro-App")
        self.ok_btn.setObjectName("PrimaryButton")
        self.ok_btn.setEnabled(False)
        self.ok_btn.clicked.connect(self.accept)
        btns.addWidget(self.ok_btn)
        layout.addLayout(btns)

        if initial_path is not None:
            self.path_edit.setText(str(initial_path))
        self._validate_form()

    def _browse_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Python Script", "", "Python Scripts (*.py)"
        )
        if path:
            self.path_edit.setText(path)

    def _browse_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select Micro-App Directory")
        if path:
            self.path_edit.setText(path)

    def _on_path_changed(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned or not Path(cleaned).exists():
            self.tier_label.setText("Detected tier: target path does not exist")
            self._validate_form()
            return
        try:
            disc = discover_target(Path(cleaned))
        except Exception as exc:
            self.tier_label.setText(f"Discovery note: {exc}")
            self._validate_form()
            return

        tier_names = {1: "Tier 1 (Minimum)", 2: "Tier 2 (Recommended)", 3: "Tier 3 (Optimal)"}
        dep_summary = f"{len(disc.dependencies)} declared dep(s)" if disc.dependencies else "no declared deps"
        self.tier_label.setText(
            f"Detected: {tier_names.get(disc.integration_tier, 'Tier 1')} | "
            f"entry={disc.entry_type}:{disc.entry_target} | {dep_summary}"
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
            self.id_hint.setText("Enter a kebab-case logical app_id (e.g. xas-plotter).")
        else:
            try:
                validate_kebab_id(id_raw, field_name="app_id")
                id_ok = True
                self.id_hint.setText("Valid kebab-case logical ID.")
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
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Duplicate Logical App ID Blocked")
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
        msg = QLabel(
            f"Logical app_id '{error.app_id}' is already bound.\n"
            "LabEnv blocks duplicate registration to preserve identity and user data."
        )
        msg.setWordWrap(True)
        b_lay.addWidget(msg, 1)
        layout.addWidget(banner)

        details = QLabel(
            f"Existing bound root: {error.existing_root}\n"
            f"Incoming target path: {incoming_path}\n\n"
            "Choose 'Relocate Binding' if you moved/renamed this micro-app (keeps env, "
            "claims, extensions, and app_data), or 'Keep Existing' to abort."
        )
        details.setWordWrap(True)
        details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(details)

        btns = QHBoxLayout()
        btns.addStretch(1)
        keep_btn = QPushButton("Keep Existing")
        keep_btn.clicked.connect(self.reject)
        btns.addWidget(keep_btn)

        reloc_btn = QPushButton("Relocate Binding")
        reloc_btn.setObjectName("PrimaryButton")
        reloc_btn.clicked.connect(self._choose_relocate)
        btns.addWidget(reloc_btn)
        layout.addLayout(btns)

    def _choose_relocate(self) -> None:
        self.relocate_chosen = True
        self.accept()

"""Simplified 1-click BindAppDialog with collapsible Advanced Options and duplicate resolver."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from labenv.core.advisor import ScriptAnalysis, analyze_script, build_manifest_proposal, build_pep723_proposal
from labenv.core.errors import DuplicateAppError, ValidationError
from labenv.core.manifest import discover_target
from labenv.core.models import CwdPolicy, EnvRecord
from labenv.core.provisioner import EnvMode, compute_env_group_id
from labenv.core.validators import suggest_kebab_id, validate_kebab_id
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.views.dialogs.standardize_dialog import StandardizePreviewDialog
from labenv.ui.widgets.collapsible_section import CollapsibleSection


@dataclass(frozen=True)
class BindAppRequest:
    target_path: Path
    app_id: str
    display_name: str
    env_id: str
    cwd_policy: CwdPolicy
    extra_dependencies: tuple[str, ...]
    sync_dependencies: bool
    env_mode: EnvMode = "existing"
    env_group: str | None = None
    env_group_key: str | None = None
    auto_create_env: bool = False


class BindAppDialog(QDialog):
    """Default 1-click auto-setup dialog; advanced options stay collapsed until requested."""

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
        self.setMinimumWidth(540)
        self._tokens = tokens
        self._envs = envs
        self._last_analysis: ScriptAnalysis | None = None
        self._last_entry_file: Path | None = None

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Path picker row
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

        # Plain-language detection summary card
        summary_card = QFrame()
        summary_card.setObjectName("Card")
        sc_lay = QVBoxLayout(summary_card)
        sc_lay.setContentsMargins(14, 12, 14, 12)
        sc_lay.setSpacing(6)

        self.summary_lbl = QLabel(self._t("dialog.bind.summary_empty"))
        self.summary_lbl.setWordWrap(True)
        sc_lay.addWidget(self.summary_lbl)

        self.tier_label = QLabel(self._t("dialog.bind.tier_empty"))
        self.tier_label.setObjectName("MutedLabel")
        self.tier_label.setWordWrap(True)
        sc_lay.addWidget(self.tier_label)

        self.advisor_lbl = QLabel("")
        self.advisor_lbl.setObjectName("MutedLabel")
        self.advisor_lbl.setWordWrap(True)
        self.advisor_lbl.setVisible(False)
        sc_lay.addWidget(self.advisor_lbl)
        layout.addWidget(summary_card)

        # Optional Modules card (shown only when target declares optional_dependencies)
        self._opt_checks: dict[str, tuple[QCheckBox, tuple[str, ...]]] = {}
        self.opt_card = QFrame()
        self.opt_card.setObjectName("Card")
        oc_lay = QVBoxLayout(self.opt_card)
        oc_lay.setContentsMargins(14, 12, 14, 12)
        oc_lay.setSpacing(6)
        self.opt_title_lbl = QLabel(self._t("dialog.bind.optional_title"))
        self.opt_title_lbl.setObjectName("SectionTitle")
        oc_lay.addWidget(self.opt_title_lbl)
        self.opt_hint_lbl = QLabel(self._t("dialog.bind.optional_hint"))
        self.opt_hint_lbl.setObjectName("MutedLabel")
        self.opt_hint_lbl.setWordWrap(True)
        oc_lay.addWidget(self.opt_hint_lbl)
        self.opt_checks_layout = QVBoxLayout()
        self.opt_checks_layout.setSpacing(4)
        oc_lay.addLayout(self.opt_checks_layout)
        self.opt_card.setVisible(False)
        layout.addWidget(self.opt_card)

        # Collapsible Advanced Options (default collapsed)
        self.advanced_section = CollapsibleSection(
            self._t("dialog.bind.advanced_title"), tokens, expanded=False
        )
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

        self.env_mode_combo = QComboBox()
        self.env_mode_combo.addItem(self._t("dialog.bind.mode_isolated_new"), "isolated_new")
        self.env_mode_combo.addItem(self._t("dialog.bind.mode_existing"), "existing")
        self.env_mode_combo.addItem(self._t("dialog.bind.mode_group_key"), "group_key")
        self.env_mode_combo.setCurrentIndex(0)  # Default 1-click auto-setup
        self.env_mode_combo.currentIndexChanged.connect(self._on_env_mode_changed)
        form.addRow(self._t("dialog.bind.env_mode"), self.env_mode_combo)

        self.env_combo = QComboBox()
        if envs:
            for env in envs:
                self.env_combo.addItem(f"{env.env_id} (Python {env.python_version})", env.env_id)
        else:
            self.env_combo.setPlaceholderText(self._t("dialog.bind.no_envs_auto"))
        form.addRow(self._t("dialog.bind.target_venv"), self.env_combo)

        self.group_name_edit = QLineEdit()
        self.group_name_edit.setPlaceholderText(self._t("dialog.bind.group_name_placeholder"))
        self.group_name_edit.textChanged.connect(self._validate_form)
        self._group_name_lbl = QLabel(self._t("dialog.bind.group_name"))
        form.addRow(self._group_name_lbl, self.group_name_edit)

        self.group_key_edit = QLineEdit()
        self.group_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.group_key_edit.setPlaceholderText(self._t("dialog.bind.group_key_placeholder"))
        self.group_key_edit.textChanged.connect(self._validate_form)
        self._group_key_lbl = QLabel(self._t("dialog.bind.group_key"))
        form.addRow(self._group_key_lbl, self.group_key_edit)

        self.group_preview_lbl = QLabel("")
        self.group_preview_lbl.setObjectName("MutedLabel")
        self.group_preview_lbl.setWordWrap(True)
        form.addRow("", self.group_preview_lbl)

        self.cwd_combo = QComboBox()
        self.cwd_combo.addItem(self._t("dialog.bind.cwd_caller"), "caller")
        self.cwd_combo.addItem(self._t("dialog.bind.cwd_app_root"), "app_root")
        form.addRow(self._t("dialog.bind.cwd_policy"), self.cwd_combo)

        self.deps_edit = QPlainTextEdit()
        self.deps_edit.setPlaceholderText(self._t("dialog.bind.extra_deps_placeholder"))
        self.deps_edit.setMaximumHeight(72)
        form.addRow(self._t("dialog.bind.extra_deps"), self.deps_edit)

        self.sync_check = QCheckBox(self._t("dialog.bind.sync_check"))
        self.sync_check.setChecked(True)
        form.addRow("", self.sync_check)
        self.advanced_section.content_layout.addLayout(form)

        std_row = QHBoxLayout()
        self.standardize_btn = QPushButton(self._t("dialog.bind.standardize_btn"))
        self.standardize_btn.setEnabled(False)
        self.standardize_btn.clicked.connect(self.open_standardize_dialog)
        std_row.addWidget(self.standardize_btn)
        std_row.addStretch(1)
        self.advanced_section.content_layout.addLayout(std_row)
        layout.addWidget(self.advanced_section)

        # Bottom CTA row
        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton(self._t("common.cancel"))
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        self.ok_btn = QPushButton(self._t("dialog.bind.ok_auto_btn"))
        self.ok_btn.setObjectName("PrimaryButton")
        self.ok_btn.setEnabled(False)
        self.ok_btn.clicked.connect(self.accept)
        btns.addWidget(self.ok_btn)
        layout.addLayout(btns)

        self._on_env_mode_changed()
        if initial_path is not None:
            self.path_edit.setText(str(initial_path))
        self._validate_form()

    def _t(self, key: str, **kwargs: object) -> str:
        return self._i18n.t(key, **kwargs)

    def _browse_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, self._t("dialog.bind.pick_file_title"), "", self._t("dialog.bind.pick_file_filter")
        )
        if path:
            self.path_edit.setText(path)

    def _browse_folder(self) -> None:
        if (path := QFileDialog.getExistingDirectory(self, self._t("dialog.bind.pick_dir_title"))):
            self.path_edit.setText(path)

    def _on_env_mode_changed(self) -> None:
        mode = str(self.env_mode_combo.currentData())
        is_existing, is_group = mode == "existing", mode == "group_key"
        self.env_combo.setEnabled(is_existing and self.env_combo.count() > 0)
        for w in (self._group_name_lbl, self.group_name_edit, self._group_key_lbl, self.group_key_edit, self.group_preview_lbl):
            w.setVisible(is_group)
        self._validate_form()

    def _update_advisor_ui(self, entry_file: Path | None, project_root: Path | None) -> None:
        self._last_entry_file = entry_file
        if entry_file is None or not entry_file.is_file() or entry_file.suffix.lower() != ".py":
            self._last_analysis = None
            self.advisor_lbl.setVisible(False)
            self.standardize_btn.setEnabled(False)
            return
        analysis = analyze_script(entry_file, project_root=project_root)
        self._last_analysis = analysis
        lines: list[str] = []
        if analysis.inferred_packages:
            lines.append(self._t("dialog.bind.advisor_summary", packages=", ".join(analysis.inferred_packages)))
        else:
            lines.append(self._t("dialog.bind.advisor_none"))
        for w in analysis.warnings:
            key = "dialog.bind.advisor_pip_warn" if w.code == "inline_pip_install" else "dialog.bind.advisor_syspath_warn"
            lines.append(self._t(key, line=w.line, detail=w.detail))
        self.advisor_lbl.setText("\n".join(lines))
        self.advisor_lbl.setVisible(True)
        self.standardize_btn.setEnabled(analysis.parse_error is None)

    def _populate_optional_deps(self, opt_map: dict[str, tuple[str, ...]]) -> None:
        while self.opt_checks_layout.count():
            item = self.opt_checks_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._opt_checks.clear()
        if not opt_map:
            self.opt_card.setVisible(False)
            return
        for group, specs in opt_map.items():
            cb = QCheckBox(f"{group} ({', '.join(specs)})")
            cb.setChecked(False)
            cb.setToolTip("\n".join(specs))
            self.opt_checks_layout.addWidget(cb)
            self._opt_checks[group] = (cb, tuple(specs))
        self.opt_card.setVisible(True)

    def _on_path_changed(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned or not Path(cleaned).exists():
            self.summary_lbl.setText(self._t("dialog.bind.summary_empty"))
            self.tier_label.setText(self._t("dialog.bind.tier_missing"))
            self._populate_optional_deps({})
            self._update_advisor_ui(None, None)
            self._validate_form()
            return
        try:
            disc = discover_target(Path(cleaned))
        except Exception as exc:
            self.summary_lbl.setText(self._t("dialog.bind.discovery_note", error=exc))
            self.tier_label.setText(self._t("dialog.bind.tier_empty"))
            self._populate_optional_deps({})
            self._update_advisor_ui(None, None)
            self._validate_form()
            return

        tier_names = {1: self._t("dialog.bind.tier_1"), 2: self._t("dialog.bind.tier_2"), 3: self._t("dialog.bind.tier_3")}
        dep_summary = self._t("dialog.bind.deps_count", count=len(disc.dependencies)) if disc.dependencies else self._t("dialog.bind.deps_none")
        self.tier_label.setText(
            self._t("dialog.bind.detected", tier=tier_names.get(disc.integration_tier, self._t("dialog.bind.tier_1")),
                    entry_type=disc.entry_type, entry_target=disc.entry_target, deps=dep_summary)
        )
        suggested = disc.app_id or suggest_kebab_id(disc.display_name)
        if not self.app_id_edit.text().strip() or disc.app_id:
            self.app_id_edit.setText(suggested)
        if not self.name_edit.text().strip() or disc.display_name:
            self.name_edit.setText(disc.display_name or suggested)
        if (idx := self.cwd_combo.findData(disc.cwd_policy)) >= 0:
            self.cwd_combo.setCurrentIndex(idx)

        group_note = ""
        if disc.env_group and not self.group_name_edit.text().strip():
            self.group_name_edit.setText(disc.env_group)
        if disc.env_group_key and not self.group_key_edit.text():
            self.group_key_edit.setText(disc.env_group_key)
        if disc.env_group and disc.env_group_key:
            grp_idx = self.env_mode_combo.findData("group_key")
            if grp_idx >= 0:
                self.env_mode_combo.setCurrentIndex(grp_idx)
            group_note = self._t("dialog.bind.summary_group", group=disc.env_group)
        elif disc.env_group:
            group_note = self._t("dialog.bind.summary_group", group=disc.env_group)

        app_label = disc.display_name or suggested
        self.summary_lbl.setText(
            self._t("dialog.bind.summary_detected", name=app_label, deps=dep_summary) + group_note
        )
        self._populate_optional_deps(disc.optional_dependencies)

        entry_file = Path(cleaned) if disc.is_single_file else (disc.install_root / disc.entry_target if disc.entry_type == "script" else None)
        self._update_advisor_ui(entry_file, disc.install_root)
        self._validate_form()

    def open_standardize_dialog(self) -> StandardizePreviewDialog | None:
        if self._last_entry_file is None or self._last_analysis is None:
            return None
        try:
            app_id = validate_kebab_id(self.app_id_edit.text().strip(), field_name="app_id")
        except ValidationError:
            app_id = suggest_kebab_id(self._last_entry_file.stem)
        display_name = self.name_edit.text().strip() or app_id
        grp_raw = self.group_name_edit.text().strip() or None
        extra = [ln.strip() for ln in self.deps_edit.toPlainText().splitlines() if ln.strip() and not ln.strip().startswith("#")]
        deps = list(dict.fromkeys([*self._last_analysis.inferred_packages, *extra]))
        try:
            p_a = build_manifest_proposal(self._last_entry_file, app_id=app_id, display_name=display_name, dependencies=deps, env_group=grp_raw)
            p_b = build_pep723_proposal(self._last_entry_file, dependencies=deps, env_group=grp_raw)
        except Exception as exc:
            self.advisor_lbl.setText(str(exc))
            return None
        dlg = StandardizePreviewDialog(p_a, p_b, self._tokens, i18n=self._i18n, parent=self)
        if dlg.exec() == StandardizePreviewDialog.DialogCode.Accepted and dlg.applied_path:
            self._on_path_changed(self.path_edit.text())
        return dlg

    def _validate_form(self) -> None:
        path_ok = bool(self.path_edit.text().strip()) and Path(self.path_edit.text().strip()).exists()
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

        mode = str(self.env_mode_combo.currentData())
        env_ok = False
        if mode == "existing":
            env_ok = self.env_combo.count() > 0
        elif mode == "isolated_new":
            env_ok = True
        elif mode == "group_key":
            g_name, g_key = self.group_name_edit.text().strip(), self.group_key_edit.text()
            if g_name and g_key:
                try:
                    self.group_preview_lbl.setText(self._t("dialog.bind.group_preview", env_id=compute_env_group_id(g_name, g_key)))
                    env_ok = True
                except ValidationError as exc:
                    self.group_preview_lbl.setText(str(exc))
            else:
                self.group_preview_lbl.setText(self._t("dialog.bind.group_invalid"))
        self.ok_btn.setEnabled(path_ok and env_ok and id_ok)

    def build_request(self) -> BindAppRequest:
        opt_specs = [
            spec
            for cb, specs in self._opt_checks.values()
            if cb.isChecked()
            for spec in specs
        ]
        manual_deps = [
            ln.strip()
            for ln in self.deps_edit.toPlainText().splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        extra_deps = tuple(dict.fromkeys([*opt_specs, *manual_deps]))
        app_id = validate_kebab_id(self.app_id_edit.text().strip(), field_name="app_id")
        mode: EnvMode = str(self.env_mode_combo.currentData())  # type: ignore[assignment]
        env_group: str | None = None
        env_group_key: str | None = None
        auto_create = False
        if mode == "existing":
            env_id = str(self.env_combo.currentData())
        elif mode == "group_key":
            env_group = validate_kebab_id(self.group_name_edit.text().strip(), field_name="env_group")
            env_group_key = self.group_key_edit.text()
            env_id = compute_env_group_id(env_group, env_group_key)
            auto_create = True
        else:
            env_id = validate_kebab_id(f"env-{app_id}"[:64].rstrip("-"), field_name="env_id")
            auto_create = True
        return BindAppRequest(
            target_path=Path(self.path_edit.text().strip()), app_id=app_id,
            display_name=self.name_edit.text().strip() or app_id, env_id=env_id,
            cwd_policy=str(self.cwd_combo.currentData()),  # type: ignore[arg-type]
            extra_dependencies=extra_deps, sync_dependencies=self.sync_check.isChecked(),
            env_mode=mode, env_group=env_group, env_group_key=env_group_key, auto_create_env=auto_create,
        )


class DuplicateAppResolveDialog(QDialog):
    """Modal preventing duplicate app_id registration and offering safe Relocation."""

    def __init__(self, error: DuplicateAppError, incoming_path: Path, tokens: ThemeTokens, *, i18n: LanguageManager | I18nCatalog | None = None, parent: QWidget | None = None) -> None:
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

        details = QLabel(self._i18n.t("dialog.dup.details", existing=error.existing_root, incoming=incoming_path))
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

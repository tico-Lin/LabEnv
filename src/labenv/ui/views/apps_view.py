"""Master-Detail Apps view with actionable empty state, inline Run, and progressive disclosure."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from labenv.core.advisor import (
    analyze_script,
    build_manifest_proposal,
    build_pep723_proposal,
)
from labenv.core.errors import (
    DependencyConflictError,
    DuplicateAppError,
    VersionDriftConfirmationRequired,
)
from labenv.core.models import AppRecord, AppRequirementStatus, ExtensionRecord
from labenv.core.scanner import list_packages_direct
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.icons import make_svg_icon
from labenv.ui.theme.tokens import ThemeTokens
from labenv.ui.viewmodels.apps_vm import AppsViewModel
from labenv.ui.views.dialogs.bind_app_dialog import BindAppDialog, DuplicateAppResolveDialog
from labenv.ui.views.dialogs.conflict_dialog import ConflictDialog, VersionDriftDialog
from labenv.ui.views.dialogs.standardize_dialog import StandardizePreviewDialog
from labenv.ui.widgets.collapsible_section import CollapsibleSection
from labenv.ui.widgets.empty_state import EmptyStateWidget


class AppsView(QWidget):
    """Master-Detail app dashboard with zero empty-table clutter and 1 primary CTA."""

    isolate_env_requested = Signal()

    def __init__(
        self,
        vm: AppsViewModel,
        tokens: ThemeTokens,
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.vm = vm
        self._tokens = tokens
        self._i18n = coerce_i18n(i18n)
        self._apps: list[AppRecord] = []
        self._extensions: list[ExtensionRecord] = []
        self._dep_rows: list[AppRequirementStatus] = []
        self.setAcceptDrops(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        # Header: title + search + sole Primary CTA
        top = QHBoxLayout()
        self.title_lbl = QLabel()
        self.title_lbl.setObjectName("PageTitle")
        top.addWidget(self.title_lbl)
        top.addStretch(1)

        self.search_edit = QLineEdit()
        self.search_edit.setMinimumWidth(220)
        self.search_edit.textChanged.connect(self._render_apps)
        top.addWidget(self.search_edit)

        self.bind_btn = QPushButton()
        self.bind_btn.setObjectName("PrimaryButton")
        self.bind_btn.clicked.connect(lambda: self.open_bind_dialog())
        top.addWidget(self.bind_btn)
        root.addLayout(top)

        # Body stack: empty state vs Master-Detail splitter
        self.body_stack = QStackedWidget()
        self.empty_state = EmptyStateWidget("apps", tokens, accept_drops=True)
        self.empty_state.action_clicked.connect(lambda: self.open_bind_dialog())
        self.empty_state.path_dropped.connect(self.open_bind_dialog)
        self.body_stack.addWidget(self.empty_state)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setAcceptDrops(True)

        # Left compact list
        self.apps_table = QTableWidget(0, 3)
        self.apps_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.apps_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.apps_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.apps_table.setAlternatingRowColors(True)
        hdr = self.apps_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.apps_table.itemSelectionChanged.connect(self._on_selection_changed)
        splitter.addWidget(self.apps_table)

        # Right detail stack
        self.detail_stack = QStackedWidget()
        self.detail_empty = EmptyStateWidget("apps", tokens)
        self.detail_stack.addWidget(self.detail_empty)

        detail_card = QFrame()
        detail_card.setObjectName("Card")
        d_lay = QVBoxLayout(detail_card)
        d_lay.setContentsMargins(16, 14, 16, 14)
        d_lay.setSpacing(10)

        self.detail_title_lbl = QLabel()
        self.detail_title_lbl.setObjectName("SectionTitle")
        d_lay.addWidget(self.detail_title_lbl)

        form = QFormLayout()
        form.setSpacing(6)
        self.d_env_key = QLabel()
        self.detail_env_lbl = QLabel()
        form.addRow(self.d_env_key, self.detail_env_lbl)
        self.d_ver_key = QLabel()
        self.detail_ver_lbl = QLabel()
        form.addRow(self.d_ver_key, self.detail_ver_lbl)
        self.d_cwd_key = QLabel()
        self.detail_cwd_lbl = QLabel()
        form.addRow(self.d_cwd_key, self.detail_cwd_lbl)
        self.d_path_key = QLabel()
        self.detail_path_lbl = QLabel()
        self.detail_path_lbl.setWordWrap(True)
        self.detail_path_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addRow(self.d_path_key, self.detail_path_lbl)
        d_lay.addLayout(form)

        # Secondary actions row
        actions = QHBoxLayout()
        self.launch_btn = QPushButton()
        self.launch_btn.clicked.connect(self._launch_selected)
        actions.addWidget(self.launch_btn)

        self.relocate_btn = QPushButton()
        self.relocate_btn.clicked.connect(self._relocate_selected)
        actions.addWidget(self.relocate_btn)

        self.check_deps_btn = QPushButton()
        self.check_deps_btn.clicked.connect(self._check_selected_deps)
        actions.addWidget(self.check_deps_btn)

        self.standardize_btn = QPushButton()
        self.standardize_btn.clicked.connect(self._standardize_selected)
        actions.addWidget(self.standardize_btn)

        actions.addStretch(1)
        self.unbind_btn = QPushButton()
        self.unbind_btn.setObjectName("DangerButton")
        self.unbind_btn.clicked.connect(self._unbind_selected)
        actions.addWidget(self.unbind_btn)
        d_lay.addLayout(actions)

        # Dependencies table
        self.deps_lbl = QLabel()
        self.deps_lbl.setObjectName("MutedLabel")
        d_lay.addWidget(self.deps_lbl)
        self.detail_deps_table = QTableWidget(0, 4)
        self.detail_deps_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.detail_deps_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.detail_deps_table.setAlternatingRowColors(True)
        d_lay.addWidget(self.detail_deps_table, 1)

        # Optional Dependencies section (auto-hidden when app declares none)
        self.opt_panel = QWidget()
        opt_lay = QVBoxLayout(self.opt_panel)
        opt_lay.setContentsMargins(0, 0, 0, 0)
        opt_lay.setSpacing(6)
        opt_bar = QHBoxLayout()
        self.opt_lbl = QLabel()
        self.opt_lbl.setObjectName("MutedLabel")
        opt_bar.addWidget(self.opt_lbl)
        opt_bar.addStretch(1)
        self.install_opt_btn = QPushButton()
        self.install_opt_btn.setEnabled(False)
        self.install_opt_btn.clicked.connect(self._install_selected_optional)
        opt_bar.addWidget(self.install_opt_btn)
        opt_lay.addLayout(opt_bar)

        self.opt_table = QTableWidget(0, 3)
        self.opt_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.opt_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.opt_table.setAlternatingRowColors(True)
        self.opt_table.setMaximumHeight(130)
        self.opt_table.itemChanged.connect(lambda _it: self._update_opt_install_btn())
        opt_lay.addWidget(self.opt_table)
        self.opt_panel.setVisible(False)
        d_lay.addWidget(self.opt_panel)

        # Collapsible Extensions section
        self.ext_section = CollapsibleSection("", tokens, expanded=False)
        self.ext_hint_lbl = QLabel()
        self.ext_hint_lbl.setObjectName("MutedLabel")
        self.ext_hint_lbl.setWordWrap(True)
        self.ext_section.content_layout.addWidget(self.ext_hint_lbl)
        ext_bar = QHBoxLayout()
        ext_bar.addStretch(1)
        self.ext_btn = QPushButton()
        self.ext_btn.clicked.connect(self._mount_extension_dialog)
        ext_bar.addWidget(self.ext_btn)
        self.ext_section.content_layout.addLayout(ext_bar)

        self.ext_table = QTableWidget(0, 4)
        self.ext_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.ext_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ext_table.setMaximumHeight(140)
        self.ext_section.content_layout.addWidget(self.ext_table)
        d_lay.addWidget(self.ext_section)

        self.detail_stack.addWidget(detail_card)
        splitter.addWidget(self.detail_stack)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        self.body_stack.addWidget(splitter)
        root.addWidget(self.body_stack, 1)

        self.vm.apps_changed.connect(self._on_apps_changed)
        self.vm.extensions_changed.connect(self._on_extensions_changed)
        self.vm.duplicate_app_detected.connect(self._on_duplicate_detected)
        self.vm.conflict_detected.connect(self._on_conflict_detected)
        self.vm.drift_confirmation_needed.connect(self._on_drift_needed)

        self.apply_theme(tokens)
        self.retranslate_ui()

    def _t(self, key: str, **kwargs: object) -> str:
        return self._i18n.t(key, **kwargs)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if urls and (local := urls[0].toLocalFile()):
            self.open_bind_dialog(Path(local))
        event.acceptProposedAction()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        sz = QSize(15, 15)
        self.bind_btn.setIcon(make_svg_icon("plus", tokens.accent_text))
        self.bind_btn.setIconSize(sz)
        self.launch_btn.setIcon(make_svg_icon("play", tokens.text_secondary))
        self.launch_btn.setIconSize(sz)
        self.relocate_btn.setIcon(make_svg_icon("folder", tokens.text_secondary))
        self.relocate_btn.setIconSize(sz)
        self.check_deps_btn.setIcon(make_svg_icon("refresh", tokens.text_secondary))
        self.check_deps_btn.setIconSize(sz)
        self.standardize_btn.setIcon(make_svg_icon("shield", tokens.text_secondary))
        self.standardize_btn.setIconSize(sz)
        self.unbind_btn.setIcon(make_svg_icon("trash", tokens.danger))
        self.unbind_btn.setIconSize(sz)
        self.install_opt_btn.setIcon(make_svg_icon("download", tokens.text_secondary))
        self.install_opt_btn.setIconSize(sz)
        self.ext_btn.setIcon(make_svg_icon("puzzle", tokens.text_secondary))
        self.ext_btn.setIconSize(sz)
        self.empty_state.apply_theme(tokens)
        self.detail_empty.apply_theme(tokens)
        self.ext_section.apply_theme(tokens)

    def retranslate_ui(self) -> None:
        self.title_lbl.setText(self._t("apps.title"))
        self.search_edit.setPlaceholderText(self._t("apps.search_placeholder"))
        self.bind_btn.setText(self._t("apps.bind_btn"))
        self.empty_state.set_content(
            self._t("apps.empty.title"), self._t("apps.empty.desc"), self._t("apps.bind_btn")
        )
        self.detail_empty.set_content(
            self._t("apps.detail_empty.title"), self._t("apps.detail_empty.desc")
        )
        self.apps_table.setHorizontalHeaderLabels(
            [self._t("apps.col.display_name"), self._t("apps.col.bound_venv"), self._t("apps.col.action")]
        )
        self.d_env_key.setText(self._t("apps.col.bound_venv"))
        self.d_ver_key.setText(self._t("apps.col.version"))
        self.d_cwd_key.setText(self._t("apps.col.cwd_policy"))
        self.d_path_key.setText(self._t("apps.col.install_root"))
        self.launch_btn.setText(self._t("apps.launch_btn"))
        self.relocate_btn.setText(self._t("apps.relocate_btn"))
        self.check_deps_btn.setText(self._t("envs.claims_audit_btn"))
        self.standardize_btn.setText(self._t("dialog.bind.standardize_btn"))
        self.unbind_btn.setText(self._t("apps.unbind_btn"))
        self.deps_lbl.setText(self._t("envs.tab.claims"))
        self.detail_deps_table.setHorizontalHeaderLabels(
            [
                self._t("envs.claims_col.package"),
                self._t("envs.claims_col.specifier"),
                self._t("envs.claims_col.installed"),
                self._t("envs.claims_col.status"),
            ]
        )
        self.opt_lbl.setText(self._t("apps.optional_title"))
        self.install_opt_btn.setText(self._t("apps.optional_install_btn"))
        self.opt_table.setHorizontalHeaderLabels(
            [
                self._t("apps.opt_col.group"),
                self._t("apps.opt_col.packages"),
                self._t("apps.opt_col.status"),
            ]
        )
        self.ext_section.set_title(self._t("apps.extensions_title"))
        self.ext_hint_lbl.setText(self._t("apps.ext_hint"))
        self.ext_btn.setText(self._t("apps.mount_ext_btn"))
        self.ext_table.setHorizontalHeaderLabels(
            [
                self._t("apps.ext_col.id"),
                self._t("apps.ext_col.venv"),
                self._t("apps.ext_col.version"),
                self._t("apps.ext_col.enabled"),
            ]
        )
        self._render_apps()
        self._render_detail()

    def _on_apps_changed(self, apps: list[AppRecord]) -> None:
        self._apps = apps
        self._render_apps()

    def _on_extensions_changed(self, exts: list[ExtensionRecord]) -> None:
        self._extensions = exts
        self._render_extensions()

    def _selected_app(self) -> AppRecord | None:
        app_id = self.selected_app_id()
        return next((a for a in self._apps if a.app_id == app_id), None)

    def selected_app_id(self) -> str | None:
        rows = self.apps_table.selectionModel().selectedRows()
        if not rows:
            return None
        it = self.apps_table.item(rows[0].row(), 0)
        return str(it.data(Qt.ItemDataRole.UserRole)) if it else None

    def _render_apps(self) -> None:
        has_any = len(self._apps) > 0
        self.body_stack.setCurrentIndex(1 if has_any else 0)
        needle = self.search_edit.text().strip().lower()
        filtered = [
            a for a in self._apps
            if not needle or needle in a.app_id.lower() or needle in a.display_name.lower() or needle in a.env_id.lower()
        ]
        prev = self.selected_app_id()
        self.apps_table.setRowCount(len(filtered))
        reselect = -1
        for row, app in enumerate(filtered):
            name_item = QTableWidgetItem(f"{app.display_name}\n{app.app_id}")
            name_item.setData(Qt.ItemDataRole.UserRole, app.app_id)
            name_item.setToolTip(f"{app.app_id} — {app.install_root}")
            self.apps_table.setItem(row, 0, name_item)

            tier_txt = self._t("common.tier_label", tier=app.integration_tier)
            meta_item = QTableWidgetItem(f"{app.env_id} · {tier_txt}")
            meta_item.setToolTip(f"{app.env_id} ({tier_txt})")
            self.apps_table.setItem(row, 1, meta_item)

            run_btn = QPushButton(self._t("apps.launch_btn"))
            run_btn.setIcon(make_svg_icon("play", self._tokens.text_secondary))
            run_btn.setIconSize(QSize(13, 13))
            run_btn.clicked.connect(lambda _c=False, aid=app.app_id: self.vm.launch_app(aid))
            self.apps_table.setCellWidget(row, 2, run_btn)
            self.apps_table.setRowHeight(row, 46)
            if prev and app.app_id == prev:
                reselect = row
        if reselect >= 0:
            self.apps_table.selectRow(reselect)
        self._on_selection_changed()

    def _on_selection_changed(self) -> None:
        self._dep_rows = []
        self._render_detail()

    def _render_detail(self) -> None:
        app = self._selected_app()
        if app is None:
            self.detail_stack.setCurrentIndex(0)
            return
        self.detail_stack.setCurrentIndex(1)
        self.detail_title_lbl.setText(f"{app.display_name}  ({app.app_id})")
        self.detail_env_lbl.setText(app.env_id)
        tier = self._t("common.tier_label", tier=app.integration_tier)
        self.detail_ver_lbl.setText(f"{app.installed_version or '-'} · {tier}")
        self.detail_cwd_lbl.setText(self._t(f"cwd_policy.{app.cwd_policy}"))
        self.detail_path_lbl.setText(str(app.install_root))
        self.detail_path_lbl.setToolTip(str(app.install_root))
        self.standardize_btn.setEnabled(app.entry_type == "script")
        if not self._dep_rows:
            claims = self.vm.broker.registry.list_claims(env_id=app.env_id, owner_id=app.app_id)
            self.detail_deps_table.setRowCount(len(claims))
            for row, c in enumerate(claims):
                self.detail_deps_table.setItem(row, 0, QTableWidgetItem(c.normalized_name))
                self.detail_deps_table.setItem(row, 1, QTableWidgetItem(c.specifier))
                self.detail_deps_table.setItem(row, 2, QTableWidgetItem("-"))
                self.detail_deps_table.setItem(row, 3, QTableWidgetItem("-"))
        else:
            self._render_dep_statuses()
        self._render_optional_deps(app)
        self._render_extensions()

    def _render_dep_statuses(self) -> None:
        self.detail_deps_table.setRowCount(len(self._dep_rows))
        for row, st in enumerate(self._dep_rows):
            self.detail_deps_table.setItem(row, 0, QTableWidgetItem(st.normalized_name))
            self.detail_deps_table.setItem(row, 1, QTableWidgetItem(st.specifier))
            self.detail_deps_table.setItem(row, 2, QTableWidgetItem(st.installed_version or "-"))
            self.detail_deps_table.setItem(row, 3, QTableWidgetItem(self._t(f"req_status.{st.status}")))

    def _render_optional_deps(self, app: AppRecord) -> None:
        opt_map = self.vm.broker.get_app_optional_dependencies(app.app_id)
        if not opt_map:
            self.opt_panel.setVisible(False)
            self.opt_table.setRowCount(0)
            self._update_opt_install_btn()
            return
        installed: set[str] = set()
        try:
            env_rec = self.vm.broker.registry.get_environment(app.env_id)
            for pkg in list_packages_direct(env_rec.venv_path):
                installed.add(canonicalize_name(str(pkg["name"])))
        except Exception:
            installed = set()

        self.opt_table.blockSignals(True)
        self.opt_table.setRowCount(len(opt_map))
        for row, (group, specs) in enumerate(opt_map.items()):
            grp_item = QTableWidgetItem(group)
            grp_item.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable
            )
            grp_item.setCheckState(Qt.CheckState.Unchecked)
            grp_item.setData(Qt.ItemDataRole.UserRole, group)
            self.opt_table.setItem(row, 0, grp_item)

            pkgs_txt = ", ".join(specs)
            pkgs_item = QTableWidgetItem(pkgs_txt)
            pkgs_item.setToolTip("\n".join(specs))
            self.opt_table.setItem(row, 1, pkgs_item)

            req_names: list[str] = []
            for spec in specs:
                try:
                    req_names.append(canonicalize_name(Requirement(spec).name))
                except InvalidRequirement:
                    req_names.append(canonicalize_name(spec))
            is_inst = bool(req_names) and all(n in installed for n in req_names)
            status_key = "apps.opt_status.installed" if is_inst else "apps.opt_status.not_installed"
            self.opt_table.setItem(row, 2, QTableWidgetItem(self._t(status_key)))
        self.opt_table.blockSignals(False)
        self.opt_panel.setVisible(True)
        self._update_opt_install_btn()

    def _selected_optional_groups(self) -> list[str]:
        groups: list[str] = []
        for row in range(self.opt_table.rowCount()):
            it = self.opt_table.item(row, 0)
            if it is not None and it.checkState() == Qt.CheckState.Checked:
                grp = it.data(Qt.ItemDataRole.UserRole)
                if grp:
                    groups.append(str(grp))
        return groups

    def _update_opt_install_btn(self) -> None:
        self.install_opt_btn.setEnabled(bool(self._selected_optional_groups()))

    def _install_selected_optional(self) -> None:
        app = self._selected_app()
        groups = self._selected_optional_groups()
        if app is None or not groups:
            return
        self.vm.install_optional_dependencies(app.app_id, groups)

    def _render_extensions(self) -> None:
        app_id = self.selected_app_id()
        shown = [e for e in self._extensions if e.parent_app_id == app_id] if app_id else []
        self.ext_section.set_title(f"{self._t('apps.extensions_title')} ({len(shown)})")
        self.ext_table.setRowCount(len(shown))
        for row, ext in enumerate(shown):
            self.ext_table.setItem(row, 0, QTableWidgetItem(ext.ext_id))
            self.ext_table.setItem(row, 1, QTableWidgetItem(ext.env_id))
            self.ext_table.setItem(row, 2, QTableWidgetItem(ext.installed_version or "-"))
            self.ext_table.setItem(row, 3, QTableWidgetItem(self._t("common.yes") if ext.enabled else self._t("common.no")))

    def _check_selected_deps(self) -> None:
        app = self._selected_app()
        if app is None:
            return
        self.vm.tasks.submit(
            self._t("vm.task.audit_claims", app_id=app.app_id),
            lambda _ctx: self.vm.broker.resolver.inspect_app_requirements(app.app_id),
            on_success=lambda stats: self._on_deps_checked(stats),
            on_error=lambda e: self.vm.error_occurred.emit(str(e)),
        )

    def _on_deps_checked(self, stats: list[AppRequirementStatus]) -> None:
        self._dep_rows = stats
        self._render_dep_statuses()

    def _standardize_selected(self) -> None:
        app = self._selected_app()
        if app is None or app.entry_type != "script":
            return
        entry = app.install_root / app.entry_target
        if not entry.is_file():
            return
        analysis = analyze_script(entry, project_root=app.install_root)
        deps = list(analysis.inferred_packages)
        prop_a = build_manifest_proposal(entry, app_id=app.app_id, display_name=app.display_name, dependencies=deps)
        prop_b = build_pep723_proposal(entry, dependencies=deps)
        StandardizePreviewDialog(prop_a, prop_b, self._tokens, i18n=self._i18n, parent=self).exec()

    def open_bind_dialog(self, initial_path: Path | None = None) -> None:
        envs = self.vm.broker.registry.list_environments()
        dlg = BindAppDialog(envs, self._tokens, initial_path=initial_path, i18n=self._i18n, parent=self)
        if dlg.exec() == BindAppDialog.DialogCode.Accepted:
            req = dlg.build_request()
            if req.env_mode == "existing" and not req.auto_create_env:
                self.vm.bind_target(
                    req.target_path, env_id=req.env_id, app_id=req.app_id,
                    display_name=req.display_name, cwd_policy=req.cwd_policy,
                    extra_dependencies=req.extra_dependencies, sync_dependencies=req.sync_dependencies,
                )
            else:
                self.vm.provision_target(
                    req.target_path, app_id=req.app_id, display_name=req.display_name,
                    env_group=req.env_group, env_group_key=req.env_group_key,
                    cwd_policy=req.cwd_policy, extra_dependencies=req.extra_dependencies,
                    sync_dependencies=req.sync_dependencies,
                )

    def _mount_extension_dialog(self) -> None:
        ext_dir = QFileDialog.getExistingDirectory(self, self._t("apps.pick_ext_title"))
        if ext_dir:
            self.vm.bind_extension(Path(ext_dir), sync_dependencies=True)

    def _launch_selected(self) -> None:
        if (app_id := self.selected_app_id()):
            self.vm.launch_app(app_id)

    def _relocate_selected(self) -> None:
        if not (app_id := self.selected_app_id()):
            return
        if (new_path := QFileDialog.getExistingDirectory(self, self._t("apps.pick_relocate_title", app_id=app_id))):
            self.vm.relocate_app(app_id, Path(new_path))

    def _unbind_selected(self) -> None:
        if not (app_id := self.selected_app_id()):
            return
        if QMessageBox.question(self, self._t("apps.unbind_title"), self._t("apps.unbind_body", app_id=app_id)) == QMessageBox.StandardButton.Yes:
            self.vm.unbind_app(app_id)

    def _on_duplicate_detected(self, err: DuplicateAppError, incoming_path: Path) -> None:
        dlg = DuplicateAppResolveDialog(err, incoming_path, self._tokens, i18n=self._i18n, parent=self)
        if dlg.exec() == DuplicateAppResolveDialog.DialogCode.Accepted and dlg.relocate_chosen:
            self.vm.relocate_app(err.app_id, incoming_path)

    def _on_conflict_detected(self, err: DependencyConflictError, report: str) -> None:
        dlg = ConflictDialog(err, report, self._tokens, i18n=self._i18n, parent=self)
        if dlg.exec() == ConflictDialog.DialogCode.Accepted and dlg.isolate_env_requested:
            self.isolate_env_requested.emit()

    def _on_drift_needed(self, err: VersionDriftConfirmationRequired, retry_kwargs: dict) -> None:
        dlg = VersionDriftDialog(err.plan, self._tokens, i18n=self._i18n, parent=self)
        if dlg.exec() == VersionDriftDialog.DialogCode.Accepted:
            if retry_kwargs.get("_action") == "install_optional_dependencies":
                self.vm.install_optional_dependencies(
                    retry_kwargs["app_id"],
                    retry_kwargs["groups"],
                    allow_drift=True,
                )
            else:
                self.vm.bind_target(allow_drift=True, **retry_kwargs)

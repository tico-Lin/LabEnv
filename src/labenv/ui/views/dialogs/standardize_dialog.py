"""Preview-before-write script standardization dialog (Option A manifest / Option B PEP 723 / Skip)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from labenv.core.advisor import (
    StandardizationProposal,
    apply_standardization_proposal,
)
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.tokens import ThemeTokens


class StandardizePreviewDialog(QDialog):
    """Presents unified-diff previews for safe script standardization; never writes unconfirmed."""

    def __init__(
        self,
        manifest_proposal: StandardizationProposal,
        pep723_proposal: StandardizationProposal,
        tokens: ThemeTokens,
        *,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._i18n = coerce_i18n(i18n)
        self._tokens = tokens
        self._manifest_proposal = manifest_proposal
        self._pep723_proposal = pep723_proposal
        self.applied_path: Path | None = None
        self.backup_path: Path | None = None

        self.setWindowTitle(self._t("std.title"))
        self.setMinimumSize(640, 440)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        intro = QLabel(self._t("std.intro"))
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.option_group = QButtonGroup(self)
        self.rb_manifest = QRadioButton(self._t("std.option_manifest"))
        self.rb_pep723 = QRadioButton(self._t("std.option_pep723"))
        self.rb_skip = QRadioButton(self._t("std.option_skip"))
        self.rb_manifest.setChecked(True)

        self.option_group.addButton(self.rb_manifest, 0)
        self.option_group.addButton(self.rb_pep723, 1)
        self.option_group.addButton(self.rb_skip, 2)
        layout.addWidget(self.rb_manifest)
        layout.addWidget(self.rb_pep723)
        layout.addWidget(self.rb_skip)

        self.backup_note = QLabel(self._t("std.backup_note"))
        self.backup_note.setObjectName("MutedLabel")
        self.backup_note.setWordWrap(True)
        self.backup_note.setVisible(False)
        layout.addWidget(self.backup_note)

        diff_lbl = QLabel(self._t("std.diff_label"))
        layout.addWidget(diff_lbl)

        self.diff_view = QPlainTextEdit()
        self.diff_view.setReadOnly(True)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPointSize(9)
        self.diff_view.setFont(mono)
        layout.addWidget(self.diff_view, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton(self._t("common.cancel"))
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        self.apply_btn = QPushButton(self._t("std.apply_btn"))
        self.apply_btn.setObjectName("PrimaryButton")
        self.apply_btn.clicked.connect(self._on_apply)
        btns.addWidget(self.apply_btn)
        layout.addLayout(btns)

        self.option_group.idToggled.connect(self._refresh_preview)
        self._refresh_preview()

    def _t(self, key: str, **kwargs: object) -> str:
        return self._i18n.t(key, **kwargs)

    def selected_proposal(self) -> StandardizationProposal | None:
        if self.rb_manifest.isChecked():
            return self._manifest_proposal
        if self.rb_pep723.isChecked():
            return self._pep723_proposal
        return None

    def _refresh_preview(self) -> None:
        prop = self.selected_proposal()
        self.backup_note.setVisible(bool(prop and prop.creates_backup))
        if prop is None:
            self.diff_view.setPlainText(self._t("std.no_diff"))
            self.apply_btn.setText(self._t("common.close"))
        else:
            self.diff_view.setPlainText(prop.unified_diff or self._t("std.no_diff"))
            self.apply_btn.setText(self._t("std.apply_btn"))

    def _on_apply(self) -> None:
        prop = self.selected_proposal()
        if prop is None:
            self.reject()
            return
        written = apply_standardization_proposal(prop, user_confirmed=True)
        self.applied_path = written
        self.backup_path = written.with_name(written.name + ".bak") if prop.creates_backup else None
        self.accept()

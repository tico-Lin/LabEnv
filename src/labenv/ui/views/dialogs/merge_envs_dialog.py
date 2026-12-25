"""Dialog for safely merging two isolated virtual environments."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from labenv.core.models import EnvRecord
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n
from labenv.ui.theme.tokens import ThemeTokens


@dataclass(frozen=True)
class MergeEnvsRequest:
    source_env_id: str
    target_env_id: str
    delete_source: bool


class MergeEnvsDialog(QDialog):
    """Selects source and target environments to merge with live distinct-selection validation."""

    def __init__(
        self,
        envs: list[EnvRecord],
        tokens: ThemeTokens,
        *,
        initial_source: str | None = None,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._i18n = coerce_i18n(i18n)
        self._tokens = tokens
        self.setWindowTitle(self._t("merge.title"))
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        hint = QLabel(self._t("merge.hint"))
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(8)

        self.source_combo = QComboBox()
        self.target_combo = QComboBox()
        for env in envs:
            label = f"{env.env_id} (Python {env.python_version})"
            self.source_combo.addItem(label, env.env_id)
            self.target_combo.addItem(label, env.env_id)

        if initial_source:
            idx = self.source_combo.findData(initial_source)
            if idx >= 0:
                self.source_combo.setCurrentIndex(idx)
        if len(envs) >= 2 and self.target_combo.currentIndex() == self.source_combo.currentIndex():
            self.target_combo.setCurrentIndex(1 if self.source_combo.currentIndex() == 0 else 0)

        self.source_combo.currentIndexChanged.connect(self._validate)
        self.target_combo.currentIndexChanged.connect(self._validate)

        form.addRow(self._t("merge.source"), self.source_combo)
        form.addRow(self._t("merge.target"), self.target_combo)

        self.delete_source_check = QCheckBox(self._t("merge.delete_source"))
        self.delete_source_check.setChecked(False)
        form.addRow("", self.delete_source_check)
        layout.addLayout(form)

        self.error_label = QLabel("")
        self.error_label.setObjectName("MutedLabel")
        layout.addWidget(self.error_label)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton(self._t("common.cancel"))
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        self.ok_btn = QPushButton(self._t("merge.confirm_btn"))
        self.ok_btn.setObjectName("PrimaryButton")
        self.ok_btn.clicked.connect(self.accept)
        btns.addWidget(self.ok_btn)
        layout.addLayout(btns)

        self._validate()

    def _t(self, key: str, **kwargs: object) -> str:
        return self._i18n.t(key, **kwargs)

    def _validate(self) -> None:
        enough = self.source_combo.count() >= 2 and self.target_combo.count() >= 2
        if not enough:
            self.error_label.setText(self._t("merge.need_two"))
            self.ok_btn.setEnabled(False)
            return
        same = str(self.source_combo.currentData()) == str(self.target_combo.currentData())
        self.error_label.setText(self._t("merge.same_error") if same else "")
        self.ok_btn.setEnabled(not same)

    def build_request(self) -> MergeEnvsRequest:
        return MergeEnvsRequest(
            source_env_id=str(self.source_combo.currentData()),
            target_env_id=str(self.target_combo.currentData()),
            delete_source=self.delete_source_check.isChecked(),
        )

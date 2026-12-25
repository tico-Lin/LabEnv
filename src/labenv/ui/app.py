"""Desktop GUI entrypoint (`labenv-gui`) with Qt 6 High-DPI adaptation (125%-200% Windows)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from labenv import APP_NAME, __version__
from labenv.core.broker import LabEnvBroker
from labenv.core.i18n import SUPPORTED_LOCALES
from labenv.ui.i18n import LanguageManager
from labenv.ui.theme.manager import ThemeManager
from labenv.ui.views.main_window import MainWindow


def configure_high_dpi() -> None:
    """Configure crisp fractional High-DPI scaling (125%, 150%, 175%, 200%) prior to QApplication."""
    if QApplication.instance() is None:
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )


def resolve_gui_initial_language(cli_lang: str | None, settings_language: str) -> str:
    """Resolve GUI startup language mode: --lang > explicit settings.language > system (LABENV_LANG)."""
    if cli_lang:
        return cli_lang
    return settings_language or "system"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="labenv-gui", description=f"{APP_NAME} Desktop GUI")
    parser.add_argument("--version", action="version", version=f"labenv-gui {__version__}")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Override LabEnv DATA_ROOT directory (or set LABENV_DATA_DIR).",
    )
    parser.add_argument(
        "--lang",
        choices=("system", *SUPPORTED_LOCALES),
        default=None,
        help="Override UI language (or set LABENV_LANG).",
    )
    ns = parser.parse_args(list(argv) if argv is not None else None)

    try:
        configure_high_dpi()
        app = QApplication([sys.argv[0]])
        app.setApplicationName(APP_NAME)
        app.setApplicationVersion(__version__)

        broker = LabEnvBroker(data_root=ns.data_dir)
        theme_manager = ThemeManager(initial_mode=broker.settings.theme)
        theme_manager.apply()

        initial_lang = resolve_gui_initial_language(ns.lang, broker.settings.language)
        language_manager = LanguageManager(initial_mode=initial_lang)
        language_manager.apply()

        window = MainWindow(broker, theme_manager, language_manager=language_manager)
        # Defensive last-resort cleanup on forced application quit.
        app.aboutToQuit.connect(window.task_runner.cancel_all)
        window.show()
        return int(app.exec())
    except Exception as exc:
        import traceback
        from labenv.core.launcher import report_gui_crash
        from labenv.core.paths import DataPaths

        data_root = DataPaths.resolve(ns.data_dir).root
        report_gui_crash(data_root, str(exc), traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

# LabEnv

English | [繁體中文](docs/README.zh-TW.md) | [简体中文](docs/README.zh-CN.md) | [日本語](docs/README.ja.md) | [한국어](docs/README.ko.md) | [Deutsch](docs/README.de.md) | [Français](docs/README.fr.md)

**A lightweight, universal, modern, and unified Python virtual environment and micro-app governor**, powered by [`uv`](https://docs.astral.sh/uv/) as its high-speed dependency and environment engine. Designed for research laboratories (Windows-first, with full Linux and macOS support).

---

## Core Design Principles

1. **Centralized Environment Governance & Physical Self-Isolation**
   - All managed virtual environments live under `<DATA_ROOT>/envs/`, eliminating redundant `.venv` folders inside every micro-app directory.
   - Structural guards prohibit LabEnv from managing or sharing `site-packages` with its own runtime (`sys.prefix`, `sys.base_prefix`, or overlapping `site-packages`), and block `include-system-site-packages = true`.
2. **Launch Anywhere with Zero System Pollution (Env Broker)**
   - Run authorized micro-apps from any working directory (even when the target folder has no `.venv`), and bind legacy single-file Python scripts with zero code modifications.
   - Never mutates host global `PATH` or `PYTHONHOME`. Subprocesses explicitly scrub `PYTHONHOME`, `PYTHONPATH`, `VIRTUAL_ENV`, `CONDA_*`, and `PYTHONUSERBASE`, prepending the target environment executable path strictly in the child process environment.
3. **Logical Micro-App Binding (Immutable kebab-case `app_id`)**
   - SQLite (WAL mode) uses an immutable kebab-case `app_id` (e.g., `xas-plotter`) as the primary key instead of a single file path or hash. Renaming, upgrading, or moving folders continues seamlessly via `relocate`, with database-level duplicate-binding prevention.
4. **Three-Tier Package Governance & Hard Conflict Blocking**
   - Inventories **(1) Host global Python (read-only)**, **(2) Centralized virtual environment packages (`claimed` / `transitive` / `orphan`)**, and **(3) Mounted micro-app and extension requirements**.
   - Every installation or dependency transfer runs a joint-claim PEP 508 `uv` dry-run solve first. Conflicts block immediately with owner provenance; upgrades or downgrades of existing packages require explicit confirmation and never silently overwrite.
5. **Controlled Three-Tier GitHub Updates (Ask First, Execute After)**
   - Covers the **Manager**, **Extensions**, and **Mounted Micro-Apps**, supporting `ETag` (`304 Not Modified`), cooldown caching, `LABENV_GITHUB_TOKEN` authentication for private repositories, and graceful offline degradation (stripping auth headers on cross-host redirects, zero token leaks in logs or database).
   - Enforces the full pipeline: `Check Version -> Review Changelog & Consent -> Sandbox Download & checksums.txt (GNU sha256sum) Verification -> Zip/Tar-Slip Defense -> Dependency Dry-Run Pre-Check -> Final Consent -> Pure-Pointer A/B Slot Switch (zero symlinks / NTFS junctions) -> Tier 3 Healthcheck & Automatic Rollback`.

---

## Internationalization (i18n)

LabEnv includes full built-in localization across both the CLI and desktop GUI with zero external runtime dependencies and English fallback:

- **Supported languages (7 + System Auto-Detect)**:
  `en` (English), `zh-TW` (繁體中文), `zh-CN` (简体中文), `ja` (日本語), `ko` (한국어), `de` (Deutsch), `fr` (Français)
- **Live GUI Switching**: Switch languages at any time from the sidebar Language selector (`settings.json` persists your choice); all views, tables, navigation labels, status bars, and dialogs retranslate immediately.
- **CLI & Environment Variable**: Override language per command with `--lang <code>` (e.g., `labenv --lang zh-TW list` or `labenv-gui --lang ja`) or globally via `LABENV_LANG`. Machine-readable `--json` output keys remain stable in English across all locales.

---

## Installation & Quick Start

### One-click install (`install.cmd` / `install.sh`)

No MSI, no preinstalled Python, no administrator rights. The bootstrap script inventories your machine, lets you choose the install folder (native folder picker on Windows), fetches a standalone `uv` and a managed Python 3.12 if needed, builds an isolated A/B slot, verifies the release wheel against `checksums.txt` (SHA-256), creates optional shortcuts (no console window) and writes an uninstaller.

```bat
:: Windows (double-click or run in cmd)
installers\install.cmd
```

```bash
# Linux / macOS
bash installers/install.sh
```

Files: [`install.cmd`](installers/install.cmd), [`install.sh`](installers/install.sh).

Set `LABENV_INSTALL_VERSION` to pin a release. Pass `/Y` (Windows) or `--yes` (POSIX) for unattended installs, and `/WHEEL file` or `--wheel file` with `/OFFLINE` or `--offline` to install from a local wheel without network access.

### Requirements

- Python `3.12+`
- [`uv`](https://docs.astral.sh/uv/) (on `PATH` or placed under `<DATA_ROOT>/bin/`)

### 1. Minimal Core & CLI Installation (Zero Qt Dependencies)

```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e .        # Linux / macOS
# Windows: uv pip install --python .venv\Scripts\python.exe -e .
```

### 2. Optional Desktop GUI (`PySide6-Essentials`)

```bash
uv pip install --python .venv/bin/python -e ".[gui]"
# Windows: uv pip install --python .venv\Scripts\python.exe -e ".[gui]"
```

### 3. Basic CLI Workflow (Zero-Qt Startup)

```bash
# Create a centralized isolated virtual environment
labenv env create science-py312 --python 3.12

# Bind an existing standalone Python script (Tier 1) with zero edits and sync dependencies
labenv bind ./scripts/xas_legacy.py --env science-py312 --app-id xas-plotter --dep "numpy>=1.26,<2.3" --sync

# Launch from any working directory (no .venv required in target folder)
labenv run xas-plotter -- --input sample.dat

# Inventory packages and run a dependency sync dry-run
labenv env packages science-py312
labenv sync science-py312 --dry-run

# Check GitHub updates (read-only until approved) and perform safe rollback
labenv update check app xas-plotter
labenv update rollback app xas-plotter

# Override display language on the fly
labenv --lang ja list
```

### 4. Launch the Unified Desktop GUI

```bash
labenv-gui
# Or lazy-load through the CLI
labenv ui
```

> **Campus Networks & Private Repositories**: Set the `LABENV_GITHUB_TOKEN` environment variable (GitHub Personal Access Token) to raise the GitHub API rate limit from 60 to 5,000 requests/hour and access private repositories. LabEnv never writes tokens to the database or logs.

---

## Architecture Overview

```text
labenv/
├── pyproject.toml                   # Layered dependencies (zero-Qt core; PySide6-Essentials in [gui] extra)
├── INTEGRATION_STANDARD.md          # Three-tier calibration spec (Minimum / Recommended / Optimal)
├── docs/                            # Localized introduction pages (zh-TW, zh-CN, ja, ko, de, fr)
├── installers/                      # installer scripts (`install.cmd`, `install.sh`)
├── src/labenv/
│   ├── cli.py                       # Fast zero-Qt CLI Env Broker (`labenv`)
│   ├── core/                        # Pure-Python core layer (strictly forbids importing PySide6)
│   │   ├── paths.py                 # Windows extended-length paths (\\?\) & physical self-isolation guard
│   │   ├── config.py                # settings.json with Windows transient-lock retry atomic writes
│   │   ├── i18n.py                  # Zero-Qt i18n engine (Windows LCID + POSIX detection, English fallback)
│   │   ├── locales/                 # Packaged JSON catalogs (en, zh-TW, zh-CN, ja, ko, de, fr)
│   │   ├── locks.py                 # OS advisory locks & per-slot ActiveProcessTracker
│   │   ├── registry.py              # SQLite WAL registry, anti-duplicate binding & pure-pointer A/B slots
│   │   ├── manifest.py              # Tier 1-3 micro-app & extension discovery (incl. PEP 723)
│   │   ├── process_runner.py        # Env scrubbing, Windows Job Object / POSIX pgid tree cleanup
│   │   ├── uv_engine.py             # uv wrapper & --dry-run JSON diff parser
│   │   ├── resolver.py              # 3-tier inventory, joint-claim conflict blocker & drift guard
│   │   ├── updater.py               # GitHub 3-tier controlled updater, SHA-256, Zip-Slip & deferred prune
│   │   ├── broker.py                # High-level Env Broker facade
│   │   ├── scanner.py / doctor.py   # scan existing envs / diagnostics (`labenv doctor`)
│   │   └── launcher.py / self_update.py / self_update_helper.py  # stdlib-only launcher shim and detached self-update helper
│   └── ui/                          # PySide6-Essentials MVVM presentation layer
│       ├── app.py                   # `labenv-gui` entrypoint & Qt 6 PassThrough High-DPI scaling
│       ├── i18n.py                  # Qt LanguageManager wrapping I18nCatalog for live retranslation
│       ├── theme/                   # Light/Dark/System tokens, QSS (CJK fallback) & SVG icon engine
│       ├── viewmodels/              # QThreadPool async task runner & ViewModels
│       ├── widgets/                 # 75ms throttled & line-capped TerminalDrawer
│       └── views/                   # MainWindow (closeEvent guard), 3 main views & consent/conflict dialogs
└── tests/                           # Unit, offline wheelhouse real-uv integration, i18n & offscreen GUI tests
```

---

## Developing Attached Micro-Apps (Three-Tier Calibration Standard)

To mount existing lab scripts or new tools onto LabEnv with dependency transfer and controlled updates, see the full specification and checklist:

- **[INTEGRATION_STANDARD.md](INTEGRATION_STANDARD.md)** (covers Tier 1 zero-modification single-file threshold, Tier 2 standardized `labenv.manifest.json` and `LABENV_APP_DATA_DIR` isolation, and Tier 3 `--labenv-healthcheck` and `checksums.txt` best practices)

---

## Running Tests

```bash
# Install dev and GUI test dependencies
uv pip install -e ".[gui,dev]"

# Run the full test suite (set QT_QPA_PLATFORM=offscreen on headless Linux)
QT_QPA_PLATFORM=offscreen pytest -vv
```

---

## License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)**. See [LICENSE](LICENSE) for details.

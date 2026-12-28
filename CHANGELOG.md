# Changelog

All notable changes to **LabEnv** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

_Nothing yet._

## [0.3.4] - 2026-12-28

### Added
- **End-to-End `optional_dependencies` Support (Core / CLI / GUI, Zero Schema Changes)**:
  - Added `LabEnvBroker.get_app_optional_dependencies()`, `LabEnvBroker.install_optional_dependencies()` (merges selected extras with existing app claims via `PackageResolver.apply_transfer()` without overwriting core claims), and `optional_groups` parameter on `bind_target()` (`src/labenv/core/broker.py`).
  - Added repeatable `--extra <group>` option to `labenv bind` (`src/labenv/cli.py`).
  - Added `Optional Modules` checkbox card in `BindAppDialog` (unchecked by default, merged into `BindAppRequest.extra_dependencies` on auto-setup).
  - Added live `Optional Dependencies` table (with zero-subprocess installed status and `Install Selected Extras` button supporting conflict/drift dialogs) in `AppsView` and `AppsViewModel`, auto-hidden when an app declares no extras, plus clarification hint for `labenv.ext.json` plugins.
  - Synced 12 new UI keys across all 7 locale JSON files (`en`, `zh-TW`, `zh-CN`, `ja`, `ko`, `de`, `fr`) with zero Emoji.

## [0.3.3] - 2026-12-28

### Fixed
- **Cross-Version `uv pip install --dry-run` Compatibility & Error Classification** (`labenv.core.uv_engine`):
  - Added ANSI-safe `parse_uv_dry_run_text()` sharing `_pair_uv_changes()` with the JSON parser to parse `+`, `-`, and `~ old -> new` lines (including trailing `(from ...)` annotations).
  - Updated `UvEngine.dry_run_install()` to automatically fall back to plain-text `--dry-run` and cache `_supports_dry_run_json = False` when `uv` reports `unexpected argument '--output-format'`.
  - Distinguished `uv` CLI invocation errors (`unexpected argument`, `unrecognized subcommand`) by raising `UvEngineError` instead of misreporting them as `DependencyConflictError`.

## [0.3.2] - 2026-12-28

### Fixed
- **Default Manager GitHub Repository & Legacy `settings.json` Fallback** (`labenv`, `labenv.core.config`, `installers/install.cmd`, `installers/install.sh`):
  - Added `DEFAULT_MANAGER_GITHUB_REPO = "tico-Lin/LabEnv"` and set it as the default for `Settings.manager_github_repo`.
  - Updated `Settings.load()` to automatically fall back to `DEFAULT_MANAGER_GITHUB_REPO` when legacy `settings.json` has `null` or empty string while preserving custom fork overrides.
  - Updated `install.cmd` and `install.sh` to seed `manager_github_repo` when installing via a custom `LABENV_INSTALL_REPO`.
- **Pure-Source Self-Update Slot Interpreter Fallback** (`labenv.core.launcher`):
  - Updated `build_command()` to resolve the slot's own venv interpreter first and otherwise fall back to `<root>/slots/slot_a` (then `previous_slot`, then newest `slots/*`) instead of bare `sys.executable`, preferring `Scripts/pythonw.exe` for Windows GUI mode (`Scripts/python.exe` for CLI, `bin/python` on POSIX) with `PYTHONPATH=<slot>/src`.

## [0.3.1] - 2026-12-28

### Fixed
- **Gen 2 UI Card Transparency & Empty State Text Clipping** (`labenv.ui.theme.stylesheet`, `EmptyStateWidget`, `MainWindow`, `SettingsView`):
  - Removed the global opaque `background-color` from `QWidget`, scoped canvas backgrounds to explicit container widgets (`CentralRoot`, `ScrollContent`, etc.), and set transparent backgrounds for `QLabel`, `QCheckBox`, `QRadioButton`, and exact-class `.QWidget` wrappers inside cards, sections, and bars so light/dark themes no longer render mismatched rectangles inside cards.
  - Removed `AlignHCenter` layout alignment and fixed `maxWidth` on `EmptyStateWidget.desc_lbl` (using `Expanding`/`Minimum` size policy and comfortable margins) so multi-line CJK and European guidance text wraps cleanly without vertical clipping.

## [0.3.0] - 2026-12-28

### Added
- **Safe Environment Removal Lifecycle** (`labenv.core.env_ops`, `labenv.core.registry`, `labenv.core.broker`, `cli.py`, `EnvsView`, `RemoveEnvDialog`):
  - Added `remove_environment(broker, env_id, *, delete_files=False, unbind_apps=False)` with self-isolation guard, `ActiveProcessTracker` busy check (`ResourceBusyError`), bound app/extension blocking, atomic SQLite unbind + delete, and Windows-safe directory removal only when `delete_files=True`.
  - Added `labenv env remove <env_id> [--delete-files] [--unbind-apps] [--json]` CLI command and `Remove Env` GUI button (`DangerButton`, `trash` icon) with `RemoveEnvDialog` (defaults `delete_files` to `True` for managed envs and `False` for external imported envs).
- **Full PEP 723 `[tool.labenv]` Parsing & `optional_dependencies`** (`labenv.core.manifest`, `labenv.core.models`):
  - Added `Pep723Metadata` and `parse_pep723_full()` (keeping `parse_pep723_metadata()` backwards-compatible as a 4-tuple wrapper) to parse `schema_version`, `app_id`, `display_name`, `version`, `cwd_policy`, `github_repo`, `healthcheck_args`, `preserve_paths`, `extension_api_version`, `optional_dependencies`, `env_group`, and `env_group_key`, automatically promoting single-file scripts to Tier 2 or Tier 3.
  - Added `optional_dependencies` (`dict[str, list[str]]` or `list[str]` normalized to `"default"`) support in `labenv.manifest.json`, `pyproject.toml`, and PEP 723 `[tool.labenv]`.
- **`labenv validate` Contract Validator** (`labenv.core.validator_cli`, `cli.py`):
  - Zero-Qt validator supporting `--json` and `--run-healthcheck` (3s timeout, JSON schema check for `status`, `app_id`, `version`), plus AST checks for unguarded top-level third-party imports before `--labenv-healthcheck` (`FAIL` with line number), unguarded runtime `pip install` outside `LABENV_MANAGED` (`WARN`), and hardcoded home paths without `LABENV_APP_DATA_DIR` (`WARN`).

### Changed
- **Generation 2 UI Overhaul (`labenv.ui`)**:
  - Removed the global "Pro Mode" toggle (`Settings.ui_mode` preserved for backwards compatibility with older `settings.json` files) in favor of contextual progressive disclosure (`CollapsibleSection`).
  - Slimmed `MainWindow` sidebar down to 4 navigation items (`Apps`, `Environments`, `Updates` with live available-update count badge, and bottom `Settings`). Moved Appearance, 7-language selector, offline mode, `uv cache prune`, and diagnostics export into dedicated `SettingsView`.
  - Replaced the always-open console with a single-line bottom `ActivityBar` and on-demand `TerminalDrawer` (collapsed by default, automatically opens and scrolls to bottom on task failure or UI error).
  - Rebuilt `AppsView` as a Master-Detail workspace with actionable `EmptyStateWidget` (drag-and-drop enabled), 1 primary CTA (`Add App`), inline per-row `Run` button, detail dependency check table, and collapsible extensions section. Simplified `BindAppDialog` to 1-click Auto-Setup with collapsed `Advanced Options`.
  - Unified `EnvsView` into a 3-segment workspace (`Managed Envs` Master-Detail, `System Python & Tools` single source of truth using shared `SystemPackagePanel`, and embedded `Disk Scan` replacing the standalone 30 KB `ScanDialog` with a slim compatibility wrapper).
  - Streamlined `UpdatesView` with 1 top primary CTA, selection status summary, tooltips, and clear secondary actions.
  - Added reusable `EmptyStateWidget`, `CollapsibleSection`, and `SystemPackagePanel` (< 200 lines each) and split `EnvsView` sub-panels under `src/labenv/ui/views/envs/` (< 300 lines each), synchronized across all 7 languages.
  - Core engine, SQLite schema, CLI contract, and Zero-Qt core guarantee remain 100% unchanged.
- **7-Language UI Terminology Overhaul** (`src/labenv/core/locales/*.json`):
  - Removed contradictory `"Read-Only"` / `"唯讀"` / `"只读"` labels from system Python tabs and actions, removed `Tier 1/2/3` codes from `EnvsView` package tabs, and replaced internal/bureaucratic phrasing with clear, consistent terms across all 7 languages.
- **Human + LLM 7-Language Integration Standard (`v2.0.0`)**:
  - Rewrote root `INTEGRATION_STANDARD.md` in English and added 6 localized specs (`docs/INTEGRATION_STANDARD.{zh-TW,zh-CN,ja,ko,de,fr}.md`) featuring RFC 2119 quick contracts, Field Support Matrix, healthcheck ordering rule, legacy config migration rule, `optional_dependencies`, and `labenv validate <path> --json`.
  - Updated all 6 `docs/README.*.md` files to link directly to their corresponding language specification.

### Fixed
- **Bundled `tools/uv` Discovery Without System `PATH` & Non-ASCII Windows UTF-8 Hardening** (`labenv.core.uv_engine`, `labenv.core.paths`, `labenv.core.broker`, `labenv.core.launcher`, `installers/install.cmd`, `installers/install.sh`):
  - Fixed `UvEngine._resolve_uv_binary()` to resolve in order: explicit `uv_binary` / `settings.uv_binary_path`, `LABENV_UV_BIN`, `<DATA_ROOT>/tools/uv/uv(.exe)`, `<DATA_ROOT>/bin/uv(.exe)`, and system `PATH`, and to report every checked `tools/uv` and `bin` path on failure.
  - Added `DataPaths.tools_dir` / `DataPaths.tools_uv_dir` and wired `tools_uv_dir` from `LabEnvBroker`.
  - Updated `install.cmd` and `install.sh` to verify downloaded `uv` executability, flatten nested archive extraction on Windows, seed `uv_binary_path` in `settings.json` when empty, default `PYTHONUTF8=1` in launcher/wrappers, emit pure-ASCII relative `%LE_ROOT%` `.cmd` wrappers under `chcp 65001`, avoid non-ASCII `set /p` round-trips, and read `install_manifest.txt` with `-Encoding UTF8`.
  - Added clean-`PATH` `tools/uv` regression tests and dual-platform CI `labenv --json doctor` guards (including a non-ASCII install path on `windows-latest`).

## [0.2.2] - 2026-12-26

### Performance
- **3-Phase Parallel Full-Machine Scanner** (`labenv.core.scanner`, `ScanDialog`):
  - Reordered `scan_environments()` to emit high-value results immediately: Phase 1 (`system_python` and `pipx`/`uv` CLI tools), Phase 2 (`quick_scan_roots()` including system-level Conda paths under `ProgramData`), and Phase 3 (remaining fixed-drive sweep via `ThreadPoolExecutor(max_workers=min(6, cpu_count))` with thread-safe `on_found` and throttled `on_progress`).
  - Expanded `SKIP_DIRS_LOWER` with large Windows system, software, game, cache, and build directories for blind full-disk sweeps while preserving explicitly selected `mode="custom"` roots (including paths inside `AppData` / `Program Files`), and lowered default `mode="full"` `max_depth` from `8` to `6`.
  - Replaced redundant `is_file`/`is_dir` probes and per-directory sorting with pure-string traversal and single-`os.scandir` hit-and-stop detection on `pyvenv.cfg` / `conda-meta`.
  - Deferred disk size measurement during `ScanDialog.start_full_scan()` (`with_size=False`), showing `"-"` until calculated lazily when loading packages for an environment.

## [0.2.1] - 2026-12-26

### Fixed
- **System Python Package Cleanup & One-Shot Elevation** (`labenv.core.elevated`, `labenv.core.scanner`, `labenv.core.resolver`):
  - Always pass `--system` to `uv pip install` / `install --upgrade` / `uninstall` when targeting non-venv system Pythons (no `pyvenv.cfg`).
  - Strip PEP 508 version operators down to canonical package names on `uninstall` and block accidental removal of `pip`, `setuptools`, and `wheel` unless explicitly acknowledged.
  - Classify package locations as `Global` vs `User-site` (`%APPDATA%\Python\...` / `~/.local/lib/...`); remove `User-site` packages unprivileged via `<sys_python> -m pip uninstall -y` without UAC and batch all `Global` removals into a single UAC prompt.
  - Narrow self-isolation checks in `elevated.py` to block `sys.prefix` / overlapping active `site-packages` while allowing management of a separate system Python (`sys.base_prefix` when isolated).
  - Pre-create empty `output.log` and `exitcode.txt` as the current unprivileged user before spawning the elevated script, switch log redirection to append (`>>`) to preserve ACL ownership, add `_read_text_retry` backoff on transient `PermissionError`/`OSError`, and gracefully fall back to `runner_rc` with a diagnostic note if log readback remains denied.
  - Automatically chunk large elevated package operations (default 40 packages per command) inside a single elevated script to avoid the Windows `cmd.exe` 8,191-character command-line limit while triggering only one UAC prompt.
  - Make `_dedup_key` `is_windows` parameter optional (defaulting to `is_windows_platform`) and pass `is_windows` explicitly inside `deep_list_packages()` so selecting system Pythons in `ScanDialog` merges global and user-site packages without error.
  - Add `--python-preference only-managed` in `installers/install.cmd` and `installers/install.sh` (when non-offline) so fresh LabEnv installs use their own managed Python instead of borrowing the user's system Python.
- **Batch Removal UI & Error Diagnostics** (`EnvsView`, `ScanDialog`, `ElevatedPackageDialog`, `ElevatedErrorDialog`):
  - Added checkable 3-column (`Package`, `Version`, `Location`) tables, "Select all 3rd-party (keep pip/setuptools/wheel)", "Clear selection", and "Remove selected (N)" batch cleanup across `EnvsView` and `ScanDialog`, localized across all 7 languages.
  - Hide the redundant `pkg_view` text box in `ScanDialog` when showing the 3-column `pkg_table` for manageable `system_python` entries.
  - Added copyable `ElevatedErrorDialog` displaying redacted command, exit code, `stdout`, and `stderr` on failure.

## [0.2.0] - 2026-12-26

### Added
- **Dependency-free bootstrap installers** (`installers/install.cmd`, `installers/install.sh`): 4-step flow (inventory, interactive setup with native Windows folder picker, isolated build with standalone `uv` and managed Python 3.12, generated uninstaller). SHA-256 verification against `checksums.txt`, `LABENV_INSTALL_VERSION`, local-wheel offline installs, optional no-console shortcuts and user `PATH` entry.
- **Launcher shim** (`labenv.core.launcher`): stdlib-only dispatcher that reads `manager_active_slot.json` and falls back to the previous slot, `slot_a`, or any valid slot, so desktop shortcuts survive A/B switches.
- **Self-update spawner** (`labenv.core.self_update`): copies the helper to the system temp directory and starts it detached, avoiding Windows file locks. Wired into `ControlledUpdater._apply_manager_update` (with deferred wait-for-PID mode enabled automatically for GUI manager updates).
- **Existing environment scanner** (`labenv.core.scanner`): `labenv env scan [paths...]` and a GUI "Scan existing environments" dialog. Fast tier reads `pyvenv.cfg`, disk usage and broken state; packages and adoption only on demand, always through the self-isolation check. `labenv env cache-prune` / GUI button run `uv cache prune`.
- **Offline mode**: `Settings.offline_mode`, CLI `--offline`, GUI toggle. Forces `uv --offline` and skips every GitHub request.
- **Diagnostics** (`labenv.core.doctor`): `labenv doctor [--json] [--export FILE]` and GUI "Export diagnostics"; all output passes through token redaction.
- **Native Windows WinForms Installer Wizard** (`installers/install.cmd`): Double-clicking without `/Y` / `/CONSOLE` / `/OFFLINE` / `/WHEEL` opens a PowerShell 5.1 WinForms wizard (auto-detects `en` / `zh-TW` / `zh-CN` / `ja` / `ko` / `de` / `fr`, top-right live language selector, zero dynamic C# compilation) featuring One-Click Install, collapsible Advanced Settings, live log tailing via temp UTF-8 log file (no thread-pool Runspace crash), and Launch LabEnv on finish. Both `install.cmd` (`/LANG <code>`) and `install.sh` (`--lang <code>`) non-destructively seed initial `settings.json` language on first install. CLI silent flags remain 100% compatible.
- **Windowless Startup Crash Protection**: `launcher.report_gui_crash` writes `<data_dir>/startup_error.log` and shows a Windows `MessageBoxW` (or POSIX stderr) on unexpected GUI launch failures; on Windows, `_launch_windows_gui` also briefly probes (1s) and surfaces immediate non-zero exit crashes with captured stderr so shortcuts never disappear silently.
- **Simple / Pro UI Mode** (`Settings.ui_mode`): Defaults to `"simple"` keeping `EnvsView` package tabs visible while hiding advanced/debug controls (`TerminalDrawer` collapsed by default, offline toggle, diagnostics export, env merge, extensions, A/B slot rollback); toggleable via the sidebar "Pro Mode" checkbox.
- **Fixed**: Windows Qt 6 `QComboBox` complete QSS (`::drop-down`, `::down-arrow`, `QAbstractItemView`), `MainWindow` language switching visibility (`activated` + `currentIndexChanged`, `settings.save` errors surfaced instead of swallowed, status bar confirmation, `cwd_policy` table translation, explicit `settings.language` protected from residual `LABENV_LANG`), unified `PackageResolver.inspect_host_pythons()` onto `scanner.discover_system_pythons()`, and `install.cmd` wizard target source & installed version readout.
- **One-Shot Disposable System Package Elevation** (`labenv.core.elevated`, `ElevatedPackageDialog`): Runs a single short-lived `uv pip install/upgrade/uninstall` command via `ShellExecuteExW("runas")` / `pkexec` / `osascript` and discards privileges immediately. Blocks LabEnv's own runtime, gates Linux PEP 668 `EXTERNALLY-MANAGED` behind explicit acknowledgment, and handles cancellation cleanly.
- **Auto-Provisioner, Group+Key Auto-Grouping & Safe Env Merge** (`labenv.core.provisioner`, `labenv.core.env_ops`, `MergeEnvsDialog`): One-click isolated env creation during binding, deterministic `grp-<name>-<sha256[:8]>` grouping with zero plaintext key persistence, and `labenv env merge` / GUI merge guarded by `ActiveProcessTracker`, union dry-run conflict checks, and atomic SQLite transfer.
- **AST-Based Script Analyzer & Standardization Advisor** (`labenv.core.advisor`, `StandardizePreviewDialog`): Stdlib `ast` third-party import extraction (`IMPORT_TO_PYPI`), anti-pattern hints (`inline_pip_install`, `sys.path`), and diff-previewed Option A (`labenv.manifest.json`) / Option B (PEP 723 preserving shebang & encoding cookie with `.bak` backup) requiring explicit confirmation before writing.
- All new UI strings added to the 7 locale catalogs with live retranslation.

### Changed
- `self_update_helper.py` moved from `scripts/` into the package (`labenv/core/self_update_helper.py`) so wheels include it.
- `labenv-gui` is now a `[project.gui-scripts]` entry point (no console window on Windows).
- CI: `actions/checkout@v7`, `astral-sh/setup-uv@v10.4.2`, `cache-dependency-glob`, installer static checks, Windows GUI PE subsystem check, and offline smoke tests for both `install.sh` (Linux) and `install.cmd` (Windows). Release: `install.cmd` / `install.sh` published and listed in `checksums.txt`; wheel contents verified.

### Added (i18n and documentation, previously unreleased)
- **Full Internal Internationalization (i18n)**:
  - Zero-Qt pure-Python i18n engine (`labenv.core.i18n`) with 7 built-in JSON locale catalogs (`en`, `zh-TW`, `zh-CN`, `ja`, `ko`, `de`, `fr`), automatic Windows UI LCID and POSIX locale detection, `LABENV_LANG` override, and English fallback.
  - Added `Settings.language` persistence, CLI `--lang` option (leaving `--json` keys stable in English), and `labenv-gui --lang`.
  - Added Qt `LanguageManager` (`labenv.ui.i18n`), sidebar Language selector with vector `globe` SVG icon, CJK font fallback chain in QSS, and instant live `retranslate_ui()` across `MainWindow`, all views, dialogs, ViewModels, and `TerminalDrawer`.
- **Multilingual Documentation**:
  - Rewrote `README.md` in English as the primary introduction page with top language switcher links.
  - Added localized introduction pages under `docs/` for Traditional Chinese (`README.zh-TW.md`), Simplified Chinese (`README.zh-CN.md`), Japanese (`README.ja.md`), Korean (`README.ko.md`), German (`README.de.md`), and French (`README.fr.md`).

## [0.1.0] - 2026-12-23

### Added
- **Core Env Broker & Physical Self-Isolation (`labenv.core`)**:
  - Strict physical isolation guard preventing LabEnv from managing or sharing `site-packages` with its own runtime or host base Python (`SelfIsolationError`).
  - Windows-first utilities including `\\?\` and UNC extended-length path normalization, case-folded path comparison keys, transient-lock retry atomic writes, pure-`ctypes` Windows Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) and POSIX `pgid` process-tree cleanup.
  - Zero-pollution subprocess routing (`build_isolated_env`) scrubbing host `PYTHONHOME`, `PYTHONPATH`, `VIRTUAL_ENV`, `CONDA_*`, and `PYTHONUSERBASE` while injecting the `LABENV_*` runtime contract.
- **Logical App Registry & Multi-Tier Discovery**:
  - SQLite (WAL) registry keyed by immutable kebab-case `app_id` with structural anti-duplicate binding, safe relocation (`relocate`), extension management, requirement claims ledger, and transaction journal.
  - Coexistence support for zero-modification standalone Tier-1 single-file `.py` scripts in shared directories, plus PEP 723, `requirements.txt`, `pyproject.toml [tool.labenv]`, `labenv.manifest.json`, and `labenv.ext.json` discovery.
- **Three-Tier Package Governance (`PackageResolver` + `uv`)**:
  - Live inventory across host global Python (read-only), centralized managed virtual environments (`claimed` / `transitive` / `orphan`), and mounted micro-app/extension requirements.
  - Joint-claim PubGrub dry-run solver gate blocking conflicts (`DependencyConflictError`) and unapproved package upgrades/downgrades (`VersionDriftConfirmationRequired`) before mutating `site-packages`.
- **GitHub Three-Tier Controlled Updater (`ControlledUpdater`)**:
  - Covers Manager, Extensions, and Micro-Apps with ETag (`304 Not Modified`) caching, cooldown, `LABENV_GITHUB_TOKEN` private-repo auth with cross-host redirect header stripping, offline/rate-limit degradation, and zero-leak secret redaction.
  - Mandatory consent gates, GNU `sha256sum` `checksums.txt` SHA-256 verification, Zip-Slip/Tar-Slip/symlink escape defense, Stage 3.1 dependency pre-check linkage, pure-pointer A/B slot switching (zero OS symlinks / NTFS junctions), `ActiveProcessTracker`-guarded deferred old-slot pruning, Tier 3 `--labenv-healthcheck` automatic rollback, and detached `scripts/self_update_helper.py`.
- **Zero-Qt CLI & PySide6-Essentials MVVM Desktop GUI**:
  - Ultra-fast zero-Qt `labenv` CLI (`env`, `bind`, `relocate`, `list`, `sync`, `run`, `inspect-host`, `update`, lazy `ui`).
  - Optional `labenv[gui]` (`PySide6-Essentials`) desktop interface (`labenv-gui`) featuring Light/Dark/System live theme switching, DPI-independent pure vector SVG icons (zero Emoji), 75ms throttled `TerminalDrawer` with `maximumBlockCount`, `MainWindow.closeEvent` active-task cancellation guard, and dedicated conflict/consent dialogs.
- **Integration Standard & Automated Tests**:
  - Published three-tier calibration specification (`INTEGRATION_STANDARD.md`).
  - Verified with 32 unit, offline wheelhouse real-`uv` integration, mock GitHub updater, and offscreen `pytest-qt` GUI tests.

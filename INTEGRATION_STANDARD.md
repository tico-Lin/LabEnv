# LabEnv Integration Standard (`INTEGRATION_STANDARD.md`)

**Languages**: **English** | [繁體中文](docs/INTEGRATION_STANDARD.zh-TW.md) | [简体中文](docs/INTEGRATION_STANDARD.zh-CN.md) | [日本語](docs/INTEGRATION_STANDARD.ja.md) | [한국어](docs/INTEGRATION_STANDARD.ko.md) | [Deutsch](docs/INTEGRATION_STANDARD.de.md) | [Français](docs/INTEGRATION_STANDARD.fr.md)

**Spec Version**: `2.0.0`  
**Audience**: Human developers and LLM refactoring agents adapting Python scripts, apps, or extensions for **LabEnv**.

---

## Quick Contract for Humans & LLMs (RFC 2119)

When creating or adapting a Python tool for LabEnv, follow these normative rules (`MUST`, `SHOULD`, `MUST NOT`):

1. **Identity**: Tier 2 and Tier 3 tools `MUST` define an immutable kebab-case `app_id` matching `^[a-z0-9]+(?:-[a-z0-9]+)*$` (length 2-64, e.g., `xas-plotter`). Files and folders may be renamed later, but `app_id` `MUST NOT` change.
2. **Tier Boundaries**:
   - **Tier 1 (Minimum)**: Zero-modification standalone `.py` scripts `MUST` run as-is without requiring any manifest, `--labenv-healthcheck`, or `checksums.txt`.
   - **Tier 2 (Recommended)**: `MUST` declare metadata via `labenv.manifest.json`, `pyproject.toml [tool.labenv]`, or single-file PEP 723 `# /// script` with `[tool.labenv]` containing `app_id`.
   - **Tier 3 (Optimal)**: `MUST` satisfy Tier 2 plus `version`, `github_repo`, and `healthcheck_args` (e.g., `["--labenv-healthcheck"]`), and `SHOULD` publish GNU `sha256sum` `checksums.txt` on GitHub Releases.
3. **Healthcheck Execution Order**: `--version` and `--labenv-healthcheck` `MUST` be handled **before** any unguarded top-level third-party `import` (e.g., `numpy`, `scipy`, `requests`). Otherwise, missing dependencies cause `ImportError` before valid JSON is emitted.
4. **Runtime `pip` Prohibition**: Managed apps `MUST NOT` call `pip install` when `LABENV_MANAGED=1`. If standalone fallback logic keeps an installer, it `MUST` be guarded by `if not os.environ.get("LABENV_MANAGED"):`.
5. **User Data Isolation & Legacy Migration**: Under `LABENV_MANAGED=1`, apps `MUST` write settings, caches, and local databases to `LABENV_APP_DATA_DIR`. If an app previously stored configs under the user's home directory, on first launch under `LABENV_MANAGED=1` it `SHOULD` perform a **read-only one-time import** from the legacy path into `LABENV_APP_DATA_DIR`, and `MUST NOT` write back to the legacy path.
6. **Optional Dependencies**: Extras that users may install on demand `SHOULD` be declared under `optional_dependencies` (mapping of group name to PEP 508 list, or a plain list normalized to `"default"`), NOT mixed into core `dependencies`.
7. **Secrets**: Plaintext `env_group_key` `MUST NOT` be committed to public repositories, SQLite registries, or logs.
8. **Verification**: After editing or refactoring, run:
   ```bash
   labenv validate <path> --json
   labenv validate <path> --run-healthcheck --json
   ```
   Fix every `FAIL` item until `"ok": true`.

---

## 1. Field Support Matrix

This table defines the exact key names, types, and requirements across all three supported metadata formats:

| Field | Type | `labenv.manifest.json` | `pyproject.toml [tool.labenv]` | Single-File PEP 723 `# /// script` | Requirement |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `schema_version` | `int` (`1`) | `schema_version` | `tool.labenv.schema_version` | `tool.labenv.schema_version` | Optional (default `1`) |
| `app_id` | `str` (kebab-case) | `app_id` | `tool.labenv.app_id` | `tool.labenv.app_id` | Required for Tier 2/3 |
| `display_name` | `str` | `display_name` | `tool.labenv.display_name` | `tool.labenv.display_name` | Optional |
| `version` | `str` (SemVer) | `version` | `project.version` | `tool.labenv.version` | Required for Tier 3 |
| `requires_python` | `str` (PEP 440) | `requires_python` | `project.requires-python` | `requires-python` | Recommended |
| `entry_type` | `"script"\|"module"\|"console_script"` | `entry.type` | `tool.labenv.entry_type` | Always `"script"` | Required in JSON |
| `entry_target` | `str` | `entry.target` | `tool.labenv.entry_target` | File name (auto) | Required in JSON/TOML |
| `cwd_policy` | `"caller"\|"app_root"` | `entry.cwd_policy` | `tool.labenv.cwd_policy` | `tool.labenv.cwd_policy` | Optional (default `"caller"`) |
| `dependencies` | `list[str]` (PEP 508) | `dependencies` | `project.dependencies` | `dependencies` | Recommended |
| `optional_dependencies` | `dict[str, list[str]]` or `list[str]` | `optional_dependencies` | `tool.labenv.optional_dependencies` (or `project.optional-dependencies`) | `tool.labenv.optional_dependencies` | Optional |
| `github_repo` | `str` (`owner/repo`) | `github_repo` | `tool.labenv.github_repo` | `tool.labenv.github_repo` | Required for Tier 3 |
| `healthcheck_args` | `list[str]` | `healthcheck.args` | `tool.labenv.healthcheck_args` | `tool.labenv.healthcheck_args` | Required for Tier 3 |
| `preserve_paths` | `list[str]` | `preserve_paths` | `tool.labenv.preserve_paths` | `tool.labenv.preserve_paths` | Optional |
| `extension_api_version` | `str` | `extension_api_version` | `tool.labenv.extension_api_version` | `tool.labenv.extension_api_version` | Optional |
| `env_group` | `str` (kebab-case) | `env_group` | `tool.labenv.env_group` | `tool.labenv.env_group` | Optional |
| `env_group_key` | `str` | `env_group_key` | `tool.labenv.env_group_key` | `tool.labenv.env_group_key` | Optional (never commit plaintext) |

> When `optional_dependencies` is given as a plain `list[str]`, LabEnv normalizes it internally to `{"default": [...]}`.  
> Single-file `.py` scripts containing `[tool.labenv]` are promoted automatically: `app_id` -> **Tier 2**; `app_id` + `version` + `github_repo` + `healthcheck_args` -> **Tier 3**.

---

## 2. Env Broker Runtime Environment Variables

When launching an app, LabEnv strips polluting host variables (`PYTHONHOME`, `PYTHONPATH`, `VIRTUAL_ENV`, `CONDA_PREFIX`, `PYTHONUSERBASE`, `PYTHONSTARTUP`), prepends the bound venv's `Scripts` (Windows) or `bin` (POSIX) to the child process `PATH`, and injects:

| Variable | Description | Example |
| :--- | :--- | :--- |
| `LABENV_MANAGED` | Signals execution inside LabEnv Env Broker | `1` |
| `LABENV_BROKER_VERSION` | LabEnv version (SemVer) | `0.3.0` |
| `LABENV_APP_ID` | Immutable kebab-case logical ID | `xas-plotter` |
| `LABENV_ENV_ID` | Bound isolated virtual environment ID | `science-py312` |
| `LABENV_APP_ROOT` | Absolute path to app code root (treat as read-only) | `.../apps/xas-plotter/releases/1.4.0` |
| `LABENV_APP_DATA_DIR` | Writable per-`app_id` user data dir (never overwritten on update) | `.../app_data/xas-plotter` |
| `LABENV_EXTENSION_PATHS` | Enabled extension dirs joined by `os.pathsep` | `...` |
| `LABENV_LOG_LEVEL` | Suggested log level | `INFO` |
| `PYTHONUTF8` | Enables Python UTF-8 mode (PEP 540) | `1` |
| `PYTHONNOUSERSITE` | Blocks host user site-packages leakage | `1` |

Apps `MUST` remain runnable outside LabEnv by falling back gracefully when `LABENV_*` variables are absent.

---

## 3. Tiered Integration Checklists

### 3.1 Tier 1 — Minimum (Zero Modification)

- [ ] Entry point is a single `.py` file (or folder with `__main__.py` / `main.py`).
- [ ] Does not hardcode another machine's Python path (use `sys.executable` for subprocesses).
- [ ] Does not mutate system `PATH` / `PYTHONHOME` or run unguarded `pip install`.
- [ ] If relying on relative files in the script folder, select `cwd_policy = "app_root"` during binding.
- [ ] UTF-8 source; exit code `0` on success, non-zero on failure with errors on `stderr`.
- [ ] Dependencies are declared in `requirements.txt` / PEP 723 or manually added to the bound venv.

### 3.2 Tier 2 — Recommended (Standardized Integration)

- [ ] Meets all Tier 1 checks.
- [ ] Immutable kebab-case `app_id` declared (`^[a-z0-9]+(?:-[a-z0-9]+)*$`).
- [ ] Valid `labenv.manifest.json`, `pyproject.toml [tool.labenv]`, or single-file PEP 723 `[tool.labenv]`.
- [ ] SemVer 2.0.0 `version` matching Git release tags (`vX.Y.Z`).
- [ ] Valid PEP 508 `dependencies` (avoid strict `==` pins on shared scientific packages unless ABI-required).
- [ ] Optional extras separated into `optional_dependencies`.
- [ ] Writable configs/caches isolated to `LABENV_APP_DATA_DIR` (with read-only one-time migration from legacy home paths).
- [ ] Handles `SIGINT` / `SIGTERM` (`CTRL_BREAK_EVENT` on Windows) cleanly within 3 seconds.

### 3.3 Tier 3 — Optimal (Full Automation)

- [ ] Meets all Tier 2 checks.
- [ ] Handles `--labenv-healthcheck` **before** top-level third-party imports, exiting `0` in < 3s with JSON containing `status`, `app_id`, and `version`.
- [ ] Declares `github_repo` (`owner/repo`) and `healthcheck_args`.
- [ ] Publishes GitHub Release archives (`<app_id>-v<version>-any.zip` or `.tar.gz`) plus GNU `sha256sum` `checksums.txt`.
- [ ] Passes `labenv validate <path> --run-healthcheck --json` with `"ok": true`.

---

## 4. Reference Templates

### 4.1 `labenv.manifest.json` (Tier 2 / Tier 3)

```json
{
  "schema_version": 1,
  "app_id": "xas-plotter",
  "display_name": "XAS Spectrum Plotter",
  "version": "1.4.0",
  "requires_python": ">=3.12,<3.14",
  "entry": {
    "type": "script",
    "target": "src/xas_plotter/main.py",
    "cwd_policy": "caller"
  },
  "dependencies": [
    "numpy>=1.26,<2.3",
    "scipy>=1.13,<2.0",
    "matplotlib>=3.9,<4.0"
  ],
  "optional_dependencies": {
    "export": ["openpyxl>=3.1"]
  },
  "github_repo": "my-lab/xas-plotter",
  "healthcheck": {
    "args": ["--labenv-healthcheck"]
  },
  "preserve_paths": []
}
```

### 4.2 `pyproject.toml` (`[tool.labenv]`)

```toml
[project]
name = "xas-plotter"
version = "1.4.0"
requires-python = ">=3.12,<3.14"
dependencies = [
  "numpy>=1.26,<2.3",
  "scipy>=1.13,<2.0",
]

[project.optional-dependencies]
export = ["openpyxl>=3.1"]

[tool.labenv]
schema_version = 1
app_id = "xas-plotter"
display_name = "XAS Spectrum Plotter"
entry_type = "script"
entry_target = "main.py"
cwd_policy = "caller"
github_repo = "my-lab/xas-plotter"
healthcheck_args = ["--labenv-healthcheck"]
preserve_paths = []
```

### 4.3 Single-File PEP 723 with `[tool.labenv]` (Tier 3)

```python
# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=1.26,<2.3"]
#
# [tool.labenv]
# schema_version = 1
# app_id = "xas-plotter"
# display_name = "XAS Spectrum Plotter"
# version = "1.4.0"
# cwd_policy = "caller"
# github_repo = "my-lab/xas-plotter"
# healthcheck_args = ["--labenv-healthcheck"]
# [tool.labenv.optional_dependencies]
# export = ["openpyxl>=3.1"]
# ///

import json
import os
import shutil
import sys
from pathlib import Path

APP_ID = "xas-plotter"
VERSION = "1.4.0"

# MUST run BEFORE importing third-party packages.
if "--labenv-healthcheck" in sys.argv:
    print(json.dumps({"status": "ok", "app_id": APP_ID, "version": VERSION}))
    raise SystemExit(0)

if "--version" in sys.argv:
    print(f"{APP_ID} {VERSION}")
    raise SystemExit(0)


def get_app_data_dir() -> Path:
    managed = os.environ.get("LABENV_APP_DATA_DIR")
    if managed:
        data_dir = Path(managed)
        data_dir.mkdir(parents=True, exist_ok=True)
        # Read-only one-time migration from legacy home config (never write back).
        legacy_cfg = Path.home() / ".xas_plotter.json"
        new_cfg = data_dir / "config.json"
        if legacy_cfg.is_file() and not new_cfg.exists():
            shutil.copy2(legacy_cfg, new_cfg)
        return data_dir
    fallback = Path.home() / ".local" / "share" / APP_ID
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


# Third-party imports go BELOW the healthcheck & version handlers.
import numpy as np  # noqa: E402
```

### 4.4 `env_group` / `env_group_key` Shared Environment Grouping

Set optional `env_group` (kebab-case) and `env_group_key` (secret string, entered locally in the UI or private config) to group multiple tools into one deterministic isolated environment:

```text
env_id = grp-<env_group>-<sha256(f"{env_group}\0{env_group_key}")[:8]>
```

Plaintext `env_group_key` is never stored in SQLite, `settings.json`, or logs.

### 4.5 GitHub Actions Release & `checksums.txt` (Tier 3)

```bash
sha256sum xas-plotter-v1.4.0-any.zip > checksums.txt
```

```json
{
  "status": "ok",
  "app_id": "xas-plotter",
  "version": "1.4.0"
}
```

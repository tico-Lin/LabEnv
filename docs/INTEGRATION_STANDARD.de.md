# LabEnv Integrationsstandard (`INTEGRATION_STANDARD.de.md`)

**Sprachen**: [English](../INTEGRATION_STANDARD.md) | [繁體中文](INTEGRATION_STANDARD.zh-TW.md) | [简体中文](INTEGRATION_STANDARD.zh-CN.md) | [日本語](INTEGRATION_STANDARD.ja.md) | [한국어](INTEGRATION_STANDARD.ko.md) | **Deutsch** | [Français](INTEGRATION_STANDARD.fr.md)

**Spezifikationsversion**: `2.0.0`  
**Zielgruppe**: Entwickler und LLM-Refactoring-Agenten, die Python-Skripte, Apps oder Erweiterungen für **LabEnv** anpassen.

---

## Kurzvertrag für Menschen & LLMs (RFC 2119)

1. **Identität**: Tier-2- und Tier-3-Tools `MUST` eine unveränderliche kebab-case `app_id` (`^[a-z0-9]+(?:-[a-z0-9]+)*$`, Länge 2-64, z. B. `xas-plotter`) definieren. Umbenennungen `MUST NOT` die `app_id` ändern.
2. **Stufenabgrenzung**:
   - **Tier 1 (Minimum)**: Unveränderte Einzeldatei-`.py`-Skripte `MUST` ohne Manifest, `--labenv-healthcheck` oder `checksums.txt` laufen.
   - **Tier 2 (Empfohlen)**: `MUST` `app_id` über `labenv.manifest.json`, `pyproject.toml [tool.labenv]` oder Einzeldatei-PEP-723 `# /// script` mit `[tool.labenv]` deklarieren.
   - **Tier 3 (Optimal)**: `MUST` Tier 2 sowie `version`, `github_repo` und `healthcheck_args` (z. B. `["--labenv-healthcheck"]`) erfüllen und `SHOULD` eine GNU-`sha256sum`-Datei `checksums.txt` veröffentlichen.
3. **Healthcheck-Reihenfolge**: `--version` und `--labenv-healthcheck` `MUST` **vor** ungeschützten Top-Level-Drittanbieter-`import`-Anweisungen ausgewertet werden, damit fehlende Pakete kein `ImportError` vor der JSON-Ausgabe auslösen.
4. **Verbot von Laufzeit-`pip`**: Unter `LABENV_MANAGED=1` `MUST NOT` `pip install` aufgerufen werden. Fallback-Code für Einzelbetrieb `MUST` mit `if not os.environ.get("LABENV_MANAGED"):` geschützt sein.
5. **Datenisolation & Migration**: Unter `LABENV_MANAGED=1` `MUST` alle Einstellungen, Caches und DBs in `LABENV_APP_DATA_DIR` gespeichert werden. Alte Konfigurationen im Home-Verzeichnis `SHOULD` beim ersten Start **einmalig schreibgeschützt** importiert werden; zurückschreiben ist `MUST NOT`.
6. **Optionale Abhängigkeiten**: Bedarfspakete `SHOULD` in `optional_dependencies` statt in den Kern-`dependencies` deklariert werden.
7. **Geheimnisse**: Klartext-`env_group_key` `MUST NOT` in Repositories, SQLite oder Logs gespeichert werden.
8. **Selbstprüfung**:
   ```bash
   labenv validate <path> --json
   labenv validate <path> --run-healthcheck --json
   ```
   Alle `FAIL`-Meldungen beheben, bis `"ok": true`.

---

## 1. Feld-Unterstützungsmatrix

| Feld | Typ | `labenv.manifest.json` | `pyproject.toml [tool.labenv]` | Einzeldatei PEP 723 `# /// script` | Anforderung |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `schema_version` | `int` (`1`) | `schema_version` | `tool.labenv.schema_version` | `tool.labenv.schema_version` | Optional (`1`) |
| `app_id` | `str` (kebab-case) | `app_id` | `tool.labenv.app_id` | `tool.labenv.app_id` | Tier 2/3 Pflicht |
| `display_name` | `str` | `display_name` | `tool.labenv.display_name` | `tool.labenv.display_name` | Optional |
| `version` | `str` (SemVer) | `version` | `project.version` | `tool.labenv.version` | Tier 3 Pflicht |
| `requires_python` | `str` (PEP 440) | `requires_python` | `project.requires-python` | `requires-python` | Empfohlen |
| `entry_type` | `"script"\|"module"\|"console_script"` | `entry.type` | `tool.labenv.entry_type` | Immer `"script"` | JSON Pflicht |
| `entry_target` | `str` | `entry.target` | `tool.labenv.entry_target` | Dateiname (auto) | JSON/TOML Pflicht |
| `cwd_policy` | `"caller"\|"app_root"` | `entry.cwd_policy` | `tool.labenv.cwd_policy` | `tool.labenv.cwd_policy` | Optional (`"caller"`) |
| `dependencies` | `list[str]` (PEP 508) | `dependencies` | `project.dependencies` | `dependencies` | Empfohlen |
| `optional_dependencies` | `dict[str, list[str]]` / `list[str]` | `optional_dependencies` | `tool.labenv.optional_dependencies` (oder `project.optional-dependencies`) | `tool.labenv.optional_dependencies` | Optional |
| `github_repo` | `str` (`owner/repo`) | `github_repo` | `tool.labenv.github_repo` | `tool.labenv.github_repo` | Tier 3 Pflicht |
| `healthcheck_args` | `list[str]` | `healthcheck.args` | `tool.labenv.healthcheck_args` | `tool.labenv.healthcheck_args` | Tier 3 Pflicht |
| `preserve_paths` | `list[str]` | `preserve_paths` | `tool.labenv.preserve_paths` | `tool.labenv.preserve_paths` | Optional |
| `extension_api_version` | `str` | `extension_api_version` | `tool.labenv.extension_api_version` | `tool.labenv.extension_api_version` | Optional |
| `env_group` | `str` (kebab-case) | `env_group` | `tool.labenv.env_group` | `tool.labenv.env_group` | Optional |
| `env_group_key` | `str` | `env_group_key` | `tool.labenv.env_group_key` | `tool.labenv.env_group_key` | Optional (nie im Klartext speichern) |

> Eine flache `list[str]` in `optional_dependencies` wird intern auf `{"default": [...]}` normalisiert.  
> Einzeldatei-`.py`-Skripte mit `[tool.labenv]` werden automatisch hochgestuft: `app_id` -> **Tier 2**; `app_id` + `version` + `github_repo` + `healthcheck_args` -> **Tier 3**.

---

## 2. Env-Broker-Umgebungsvariablen

| Variable | Beschreibung | Beispiel |
| :--- | :--- | :--- |
| `LABENV_MANAGED` | Kennzeichnet Ausführung durch LabEnv | `1` |
| `LABENV_BROKER_VERSION` | LabEnv-Version (SemVer) | `0.3.0` |
| `LABENV_APP_ID` | Unveränderliche kebab-case-ID | `xas-plotter` |
| `LABENV_ENV_ID` | Zugeordnete virtuelle Umgebung | `science-py312` |
| `LABENV_APP_ROOT` | Programmverzeichnis (schreibgeschützt behandeln) | `.../apps/xas-plotter/releases/1.4.0` |
| `LABENV_APP_DATA_DIR` | Schreibbares Datenverzeichnis pro `app_id` | `.../app_data/xas-plotter` |
| `LABENV_EXTENSION_PATHS` | Aktive Erweiterungspfade (`os.pathsep`-getrennt) | `...` |
| `LABENV_LOG_LEVEL` | Empfohlenes Log-Level | `INFO` |
| `PYTHONUTF8` | UTF-8-Modus (PEP 540) | `1` |
| `PYTHONNOUSERSITE` | Blockiert globale User-Site-Packages | `1` |

---

## 3. Dreistufige Checklisten

### Tier 1 (Minimum / ohne Änderung)
- [ ] Einzelnes `.py`-Skript (oder Ordner mit `__main__.py` / `main.py`).
- [ ] Keine hartcodierten Python-Pfade (`sys.executable` verwenden).
- [ ] Keine Änderung an globalem `PATH` / `PYTHONHOME`, kein ungeschütztes `pip install`.
- [ ] Bei relativen Ressourcenpfaden `cwd_policy = "app_root"` wählen.
- [ ] UTF-8; Exit-Code `0` bei Erfolg, ungleich `0` mit Fehlern auf `stderr`.

### Tier 2 (Empfohlen)
- [ ] Alle Tier-1-Punkte erfüllt.
- [ ] Unveränderliche kebab-case `app_id` vorhanden.
- [ ] `labenv.manifest.json`, `pyproject.toml [tool.labenv]` oder PEP 723 `[tool.labenv]`.
- [ ] SemVer-`version` passend zu Git-Tags (`vX.Y.Z`).
- [ ] `dependencies` und `optional_dependencies` sauber getrennt.
- [ ] Daten in `LABENV_APP_DATA_DIR` isoliert (Altdaten nur einmalig lesend importieren).

### Tier 3 (Optimal)
- [ ] Alle Tier-2-Punkte erfüllt.
- [ ] `--labenv-healthcheck` vor Top-Level-Drittanbieter-Imports; JSON mit `status`, `app_id`, `version` in < 3s.
- [ ] `github_repo`, `healthcheck_args` und GNU-`sha256sum`-`checksums.txt` im Release.
- [ ] `labenv validate <path> --run-healthcheck --json` liefert `"ok": true`.

---

## 4. Vorlage (Einzeldatei PEP 723 + sicherer Healthcheck)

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
        legacy_cfg = Path.home() / ".xas_plotter.json"
        new_cfg = data_dir / "config.json"
        if legacy_cfg.is_file() and not new_cfg.exists():
            shutil.copy2(legacy_cfg, new_cfg)
        return data_dir
    fallback = Path.home() / ".local" / "share" / APP_ID
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


import numpy as np  # noqa: E402
```

`env_group` / `env_group_key`: `grp-<env_group>-<sha256(f"{env_group}\0{env_group_key}")[:8]>` (Klartext nie speichern).  
`checksums.txt`: `sha256sum xas-plotter-v1.4.0-any.zip > checksums.txt`

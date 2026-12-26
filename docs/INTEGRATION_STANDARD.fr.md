# Standard d'intégration LabEnv (`INTEGRATION_STANDARD.fr.md`)

**Langues** : [English](../INTEGRATION_STANDARD.md) | [繁體中文](INTEGRATION_STANDARD.zh-TW.md) | [简体中文](INTEGRATION_STANDARD.zh-CN.md) | [日本語](INTEGRATION_STANDARD.ja.md) | [한국어](INTEGRATION_STANDARD.ko.md) | [Deutsch](INTEGRATION_STANDARD.de.md) | **Français**

**Version de la spécification** : `2.0.0`  
**Public** : Développeurs humains et agents de refactorisation LLM adaptant des scripts, applications ou extensions Python pour **LabEnv**.

---

## Contrat rapide pour humains et LLMs (RFC 2119)

1. **Identité** : Les outils Tier 2 et Tier 3 `MUST` définir un `app_id` immuable en kebab-case (`^[a-z0-9]+(?:-[a-z0-9]+)*$`, longueur 2-64, ex. `xas-plotter`). Renommer des fichiers `MUST NOT` jamais modifier `app_id`.
2. **Frontières des niveaux** :
   - **Tier 1 (Minimum)** : Un script `.py` autonome non modifié `MUST` fonctionner sans manifeste, sans `--labenv-healthcheck` ni `checksums.txt`.
   - **Tier 2 (Recommandé)** : `MUST` déclarer `app_id` via `labenv.manifest.json`, `pyproject.toml [tool.labenv]` ou PEP 723 `# /// script` avec `[tool.labenv]`.
   - **Tier 3 (Optimal)** : `MUST` satisfaire Tier 2 plus `version`, `github_repo` et `healthcheck_args` (ex. `["--labenv-healthcheck"]`), et `SHOULD` fournir `checksums.txt` au format GNU `sha256sum`.
3. **Ordre d'exécution du healthcheck** : `--version` et `--labenv-healthcheck` `MUST` être traités **avant** tout `import` tiers de premier niveau non protégé afin d'éviter un `ImportError` avant la sortie JSON.
4. **Interdiction de `pip` à l'exécution** : Sous `LABENV_MANAGED=1`, l'application `MUST NOT` exécuter `pip install`. Tout repli autonome `MUST` être protégé par `if not os.environ.get("LABENV_MANAGED"):`.
5. **Isolation des données et migration** : Sous `LABENV_MANAGED=1`, les configurations, caches et bases locales `MUST` aller dans `LABENV_APP_DATA_DIR`. Au premier lancement, une ancienne config du dossier personnel `SHOULD` être importée **une seule fois en lecture seule**, sans jamais réécrire dans l'ancien chemin (`MUST NOT`).
6. **Dépendances optionnelles** : Les extras installés à la demande `SHOULD` être déclarés dans `optional_dependencies`, séparés de `dependencies`.
7. **Secrets** : `env_group_key` en clair `MUST NOT` être commité ni stocké dans SQLite ou les journaux.
8. **Auto-vérification** :
   ```bash
   labenv validate <path> --json
   labenv validate <path> --run-healthcheck --json
   ```
   Corriger tout `FAIL` jusqu'à `"ok": true`.

---

## 1. Matrice de support des champs

| Champ | Type | `labenv.manifest.json` | `pyproject.toml [tool.labenv]` | Script unique PEP 723 `# /// script` | Exigence |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `schema_version` | `int` (`1`) | `schema_version` | `tool.labenv.schema_version` | `tool.labenv.schema_version` | Optionnel (`1`) |
| `app_id` | `str` (kebab-case) | `app_id` | `tool.labenv.app_id` | `tool.labenv.app_id` | Tier 2/3 requis |
| `display_name` | `str` | `display_name` | `tool.labenv.display_name` | `tool.labenv.display_name` | Optionnel |
| `version` | `str` (SemVer) | `version` | `project.version` | `tool.labenv.version` | Tier 3 requis |
| `requires_python` | `str` (PEP 440) | `requires_python` | `project.requires-python` | `requires-python` | Recommandé |
| `entry_type` | `"script"\|"module"\|"console_script"` | `entry.type` | `tool.labenv.entry_type` | Toujours `"script"` | JSON requis |
| `entry_target` | `str` | `entry.target` | `tool.labenv.entry_target` | Nom du fichier (auto) | JSON/TOML requis |
| `cwd_policy` | `"caller"\|"app_root"` | `entry.cwd_policy` | `tool.labenv.cwd_policy` | `tool.labenv.cwd_policy` | Optionnel (`"caller"`) |
| `dependencies` | `list[str]` (PEP 508) | `dependencies` | `project.dependencies` | `dependencies` | Recommandé |
| `optional_dependencies` | `dict[str, list[str]]` / `list[str]` | `optional_dependencies` | `tool.labenv.optional_dependencies` (ou `project.optional-dependencies`) | `tool.labenv.optional_dependencies` | Optionnel |
| `github_repo` | `str` (`owner/repo`) | `github_repo` | `tool.labenv.github_repo` | `tool.labenv.github_repo` | Tier 3 requis |
| `healthcheck_args` | `list[str]` | `healthcheck.args` | `tool.labenv.healthcheck_args` | `tool.labenv.healthcheck_args` | Tier 3 requis |
| `preserve_paths` | `list[str]` | `preserve_paths` | `tool.labenv.preserve_paths` | `tool.labenv.preserve_paths` | Optionnel |
| `extension_api_version` | `str` | `extension_api_version` | `tool.labenv.extension_api_version` | `tool.labenv.extension_api_version` | Optionnel |
| `env_group` | `str` (kebab-case) | `env_group` | `tool.labenv.env_group` | `tool.labenv.env_group` | Optionnel |
| `env_group_key` | `str` | `env_group_key` | `tool.labenv.env_group_key` | `tool.labenv.env_group_key` | Optionnel (jamais en clair) |

> Une simple `list[str]` dans `optional_dependencies` est normalisée en `{"default": [...]}`.  
> Un fichier `.py` contenant `[tool.labenv]` est promu automatiquement : `app_id` -> **Tier 2** ; `app_id` + `version` + `github_repo` + `healthcheck_args` -> **Tier 3**.

---

## 2. Variables d'environnement de l'Env Broker

| Variable | Description | Exemple |
| :--- | :--- | :--- |
| `LABENV_MANAGED` | Indique une exécution gérée par LabEnv | `1` |
| `LABENV_BROKER_VERSION` | Version de LabEnv (SemVer) | `0.3.0` |
| `LABENV_APP_ID` | ID logique kebab-case immuable | `xas-plotter` |
| `LABENV_ENV_ID` | Environnement virtuel lié | `science-py312` |
| `LABENV_APP_ROOT` | Racine du code (à traiter en lecture seule) | `.../apps/xas-plotter/releases/1.4.0` |
| `LABENV_APP_DATA_DIR` | Dossier de données utilisateur isolé par `app_id` | `.../app_data/xas-plotter` |
| `LABENV_EXTENSION_PATHS` | Chemins d'extensions actifs (`os.pathsep`) | `...` |
| `LABENV_LOG_LEVEL` | Niveau de log conseillé | `INFO` |
| `PYTHONUTF8` | Active UTF-8 (PEP 540) | `1` |
| `PYTHONNOUSERSITE` | Bloque les paquets user site-packages | `1` |

---

## 3. Listes de contrôle par niveau

### Tier 1 (Minimum / sans modification)
- [ ] Script `.py` unique (ou dossier avec `__main__.py` / `main.py`).
- [ ] Aucun chemin Python codé en dur (utiliser `sys.executable`).
- [ ] Ne modifie pas `PATH` / `PYTHONHOME` et n'exécute pas `pip install` sans garde.
- [ ] Utilise `cwd_policy = "app_root"` si le script dépend de chemins relatifs.
- [ ] UTF-8 ; code `0` en succès, non nul en erreur sur `stderr`.

### Tier 2 (Recommandé)
- [ ] Tous les points Tier 1 respectés.
- [ ] `app_id` immuable en kebab-case.
- [ ] `labenv.manifest.json`, `pyproject.toml [tool.labenv]` ou PEP 723 `[tool.labenv]`.
- [ ] Version SemVer alignée sur les tags Git (`vX.Y.Z`).
- [ ] `dependencies` et `optional_dependencies` séparés.
- [ ] Données écrites dans `LABENV_APP_DATA_DIR` (migration unique en lecture seule depuis l'ancien chemin).

### Tier 3 (Optimal)
- [ ] Tous les points Tier 2 respectés.
- [ ] `--labenv-healthcheck` avant tout import tiers, JSON (`status`, `app_id`, `version`) en < 3s.
- [ ] `github_repo`, `healthcheck_args` et `checksums.txt` (GNU `sha256sum`) publiés.
- [ ] `labenv validate <path> --run-healthcheck --json` retourne `"ok": true`.

---

## 4. Modèle (PEP 723 fichier unique + healthcheck sûr)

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

`env_group` / `env_group_key` : `grp-<env_group>-<sha256(f"{env_group}\0{env_group_key}")[:8]>` (ne jamais stocker la clé en clair).  
`checksums.txt` : `sha256sum xas-plotter-v1.4.0-any.zip > checksums.txt`

# LabEnv 統合仕様書（`INTEGRATION_STANDARD.ja.md`）

**言語**: [English](../INTEGRATION_STANDARD.md) | [繁體中文](INTEGRATION_STANDARD.zh-TW.md) | [简体中文](INTEGRATION_STANDARD.zh-CN.md) | **日本語** | [한국어](INTEGRATION_STANDARD.ko.md) | [Deutsch](INTEGRATION_STANDARD.de.md) | [Français](INTEGRATION_STANDARD.fr.md)

**仕様バージョン**: `2.0.0`  
**対象**: **LabEnv** に Python スクリプト・アプリ・拡張機能を連携させる開発者および LLM リファクタリングエージェント。

---

## 人間・LLM 向けクイック契約（RFC 2119）

1. **論理識別子（Identity）**: Tier 2 / Tier 3 ツールは不変の kebab-case `app_id`（`^[a-z0-9]+(?:-[a-z0-9]+)*$`、長さ 2-64、例: `xas-plotter`）を `MUST` 定義する。ファイル名やフォルダ変更後も `app_id` を `MUST NOT` 変更しない。
2. **ティア境界**:
   - **Tier 1（最小）**: 無修正の単一 `.py` スクリプトはマニフェスト・`--labenv-healthcheck`・`checksums.txt` なしで実行できること（`MUST`）。
   - **Tier 2（推奨）**: `labenv.manifest.json`、`pyproject.toml [tool.labenv]`、または単一ファイル PEP 723 `# /// script` 内の `[tool.labenv]` で `app_id` を宣言すること（`MUST`）。
   - **Tier 3（最適）**: Tier 2 に加えて `version`、`github_repo`、`healthcheck_args`（例: `["--labenv-healthcheck"]`）を定義し（`MUST`）、GitHub Release に GNU `sha256sum` 形式の `checksums.txt` を公開すること（`SHOULD`）。
3. **Healthcheck 実行順序**: `--version` と `--labenv-healthcheck` は保護されていないトップレベルのサードパーティ `import` より**前に**処理すること（`MUST`）。依存関係不足時に JSON 出力前に `ImportError` でクラッシュするのを防ぐ。
4. **実行時 `pip` 禁止**: `LABENV_MANAGED=1` 下で `pip install` を実行しないこと（`MUST NOT`）。スタンドアロン実行用のフォールバックを残す場合は `if not os.environ.get("LABENV_MANAGED"):` で保護すること（`MUST`）。
5. **データ隔離と旧設定移行**: `LABENV_MANAGED=1` 下では設定・キャッシュ・DB を `LABENV_APP_DATA_DIR` に書き込むこと（`MUST`）。初回起動時は旧ホームディレクトリ設定を `LABENV_APP_DATA_DIR` へ**読み取り専用で1回だけ**取り込み（`SHOULD`）、旧パスへ書き戻さないこと（`MUST NOT`）。
6. **オプション依存の分離**: 必要時のみ導入する追加パッケージは `optional_dependencies` に分離して宣言すること（`SHOULD`）。
7. **シークレット保護**: 平文の `env_group_key` を公開リポジトリ・SQLite・ログに保存しないこと（`MUST NOT`）。
8. **自己検証**:
   ```bash
   labenv validate <path> --json
   labenv validate <path> --run-healthcheck --json
   ```
   すべての `FAIL` を解消し `"ok": true` にする。

---

## 1. フィールド対応マトリクス

| フィールド | 型 | `labenv.manifest.json` | `pyproject.toml [tool.labenv]` | 単一ファイル PEP 723 `# /// script` | 要件 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `schema_version` | `int` (`1`) | `schema_version` | `tool.labenv.schema_version` | `tool.labenv.schema_version` | 任意（既定 `1`） |
| `app_id` | `str` (kebab-case) | `app_id` | `tool.labenv.app_id` | `tool.labenv.app_id` | Tier 2/3 必須 |
| `display_name` | `str` | `display_name` | `tool.labenv.display_name` | `tool.labenv.display_name` | 任意 |
| `version` | `str` (SemVer) | `version` | `project.version` | `tool.labenv.version` | Tier 3 必須 |
| `requires_python` | `str` (PEP 440) | `requires_python` | `project.requires-python` | `requires-python` | 推奨 |
| `entry_type` | `"script"\|"module"\|"console_script"` | `entry.type` | `tool.labenv.entry_type` | 固定 `"script"` | JSON 必須 |
| `entry_target` | `str` | `entry.target` | `tool.labenv.entry_target` | ファイル名（自動） | JSON/TOML 必須 |
| `cwd_policy` | `"caller"\|"app_root"` | `entry.cwd_policy` | `tool.labenv.cwd_policy` | `tool.labenv.cwd_policy` | 任意（既定 `"caller"`） |
| `dependencies` | `list[str]` (PEP 508) | `dependencies` | `project.dependencies` | `dependencies` | 推奨 |
| `optional_dependencies` | `dict[str, list[str]]` / `list[str]` | `optional_dependencies` | `tool.labenv.optional_dependencies`（または `project.optional-dependencies`） | `tool.labenv.optional_dependencies` | 任意 |
| `github_repo` | `str` (`owner/repo`) | `github_repo` | `tool.labenv.github_repo` | `tool.labenv.github_repo` | Tier 3 必須 |
| `healthcheck_args` | `list[str]` | `healthcheck.args` | `tool.labenv.healthcheck_args` | `tool.labenv.healthcheck_args` | Tier 3 必須 |
| `preserve_paths` | `list[str]` | `preserve_paths` | `tool.labenv.preserve_paths` | `tool.labenv.preserve_paths` | 任意 |
| `extension_api_version` | `str` | `extension_api_version` | `tool.labenv.extension_api_version` | `tool.labenv.extension_api_version` | 任意 |
| `env_group` | `str` (kebab-case) | `env_group` | `tool.labenv.env_group` | `tool.labenv.env_group` | 任意 |
| `env_group_key` | `str` | `env_group_key` | `tool.labenv.env_group_key` | `tool.labenv.env_group_key` | 任意（平文保存禁止） |

> `optional_dependencies` を `list[str]` で指定した場合は内部で `{"default": [...]}` に正規化されます。  
> 単一 `.py` でも `[tool.labenv]` を含めば自動昇格します（`app_id` -> **Tier 2**、`app_id` + `version` + `github_repo` + `healthcheck_args` -> **Tier 3**）。

---

## 2. Env Broker 実行時環境変数

| 変数名 | 説明 | 例 |
| :--- | :--- | :--- |
| `LABENV_MANAGED` | LabEnv 管理下実行を示す | `1` |
| `LABENV_BROKER_VERSION` | LabEnv バージョン | `0.3.0` |
| `LABENV_APP_ID` | 不変の kebab-case ID | `xas-plotter` |
| `LABENV_ENV_ID` | 割り当て済み仮想環境 ID | `science-py312` |
| `LABENV_APP_ROOT` | アプリコードのルート（読み取り専用扱い） | `.../apps/xas-plotter/releases/1.4.0` |
| `LABENV_APP_DATA_DIR` | 更新で上書きされないユーザーデータディレクトリ | `.../app_data/xas-plotter` |
| `LABENV_EXTENSION_PATHS` | 有効な拡張機能パス（`os.pathsep` 区切り） | `...` |
| `LABENV_LOG_LEVEL` | 推奨ログレベル | `INFO` |
| `PYTHONUTF8` | UTF-8 モード有効化（PEP 540） | `1` |
| `PYTHONNOUSERSITE` | ユーザー site-packages の混入防止 | `1` |

---

## 3. 3段階チェックリスト

### Tier 1（最小 / 無修正）
- [ ] 単一 `.py`（または `__main__.py` / `main.py` を含むフォルダ）。
- [ ] 外部 Python パスをハードコードしない（`sys.executable` を使用）。
- [ ] グローバル `PATH` / `PYTHONHOME` 変更や未保護の `pip install` を行わない。
- [ ] 相対パス参照のレガシー単一ファイルは `cwd_policy = "app_root"` を選択。
- [ ] UTF-8、正常終了コード `0`、エラーは `stderr` 出力・非ゼロ終了。

### Tier 2（推奨）
- [ ] Tier 1 をすべて満たす。
- [ ] 不変 kebab-case `app_id` を宣言。
- [ ] `labenv.manifest.json` / `pyproject.toml [tool.labenv]` / 単一ファイル PEP 723 `[tool.labenv]` のいずれかを持つ。
- [ ] SemVer 2.0.0 `version` が Git タグ（`vX.Y.Z`）と一致。
- [ ] PEP 508 `dependencies` と `optional_dependencies` を適切に分離。
- [ ] 書き込みデータは `LABENV_APP_DATA_DIR` に隔離（旧パスは読み取り専用の初回移行のみ）。

### Tier 3（最適）
- [ ] Tier 2 をすべて満たす。
- [ ] トップレベルのサードパーティ `import` より前に `--labenv-healthcheck` を処理し、3 秒以内に `status`・`app_id`・`version` を含む JSON を返す。
- [ ] `github_repo` と `healthcheck_args` を宣言し、GitHub Release に GNU `sha256sum` 形式の `checksums.txt` を公開。
- [ ] `labenv validate <path> --run-healthcheck --json` が `"ok": true`。

---

## 4. テンプレート（単一ファイル PEP 723 + 安全な Healthcheck）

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

`env_group` / `env_group_key` による共有環境 ID: `grp-<env_group>-<sha256(f"{env_group}\0{env_group_key}")[:8]>`。平文キーは保存禁止。  
`checksums.txt`: `sha256sum xas-plotter-v1.4.0-any.zip > checksums.txt`

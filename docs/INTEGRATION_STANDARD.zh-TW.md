# LabEnv 整合規格書（`INTEGRATION_STANDARD.zh-TW.md`）

**語言**：[English](../INTEGRATION_STANDARD.md) | **繁體中文** | [简体中文](INTEGRATION_STANDARD.zh-CN.md) | [日本語](INTEGRATION_STANDARD.ja.md) | [한국어](INTEGRATION_STANDARD.ko.md) | [Deutsch](INTEGRATION_STANDARD.de.md) | [Français](INTEGRATION_STANDARD.fr.md)

**規格版本**：`2.0.0`  
**適用對象**：欲讓 Python 腳本、應用程式或擴充功能接入 **LabEnv** 的人類開發者與 LLM 改寫代理。

---

## 人類與 LLM 快速契約（RFC 2119）

建立或改寫欲掛載至 LabEnv 的 Python 工具時，請嚴格遵守以下規範（`MUST` 必須 / `SHOULD` 建議 / `MUST NOT` 禁止）：

1. **邏輯識別碼（Identity）**：Tier 2 與 Tier 3 工具 `MUST` 定義不可變的 kebab-case `app_id`（格式 `^[a-z0-9]+(?:-[a-z0-9]+)*$`，長度 2-64，例：`xas-plotter`）。未來檔案改名或搬移時 `MUST NOT` 變更 `app_id`。
2. **分級邊界**：
   - **Tier 1（最低門檻）**：零修改的純單檔 `.py` 腳本 `MUST` 可直接執行，不強制要求宣告檔、`--labenv-healthcheck` 或 `checksums.txt`。
   - **Tier 2（推薦標準）**：`MUST` 透過 `labenv.manifest.json`、`pyproject.toml [tool.labenv]` 或單檔 PEP 723 `# /// script` 內的 `[tool.labenv]` 宣告 `app_id`。
   - **Tier 3（最佳實踐）**：`MUST` 符合 Tier 2 並補齊 `version`、`github_repo` 與 `healthcheck_args`（例：`["--labenv-healthcheck"]`），且 `SHOULD` 於 GitHub Release 附帶 GNU `sha256sum` 格式的 `checksums.txt`。
3. **Healthcheck 執行順序**：`--version` 與 `--labenv-healthcheck` `MUST` 在所有無保護的頂層第三方 `import`（如 `numpy`、`scipy`、`requests`）**之前**處理，否則缺少套件時會在輸出 JSON 前先因 `ImportError` 崩潰。
4. **執行期停用 `pip`**：託管執行時（`LABENV_MANAGED=1`），程式 `MUST NOT` 呼叫 `pip install`。若需保留獨立執行時的安裝退路，`MUST` 以 `if not os.environ.get("LABENV_MANAGED"):` 保護。
5. **資料隔離與舊設定遷移**：在 `LABENV_MANAGED=1` 下，所有設定、快取與本機資料庫 `MUST` 寫入 `LABENV_APP_DATA_DIR`。若舊版曾將設定寫入家目錄，首次於 `LABENV_MANAGED=1` 啟動時 `SHOULD` 執行**唯讀單次匯入**至 `LABENV_APP_DATA_DIR`，且 `MUST NOT` 寫回舊路徑。
6. **選用依賴分離**：非核心、按需安裝的額外套件 `SHOULD` 宣告於 `optional_dependencies`（支援 `dict[str, list[str]]` 或 `list[str]`），不得混入核心 `dependencies`。
7. **密鑰安全**：明文 `env_group_key` `MUST NOT` 提交至公開倉儲、SQLite 註冊表或日誌。
8. **改寫後自檢**：完成修改後執行：
   ```bash
   labenv validate <path> --json
   labenv validate <path> --run-healthcheck --json
   ```
   修正所有 `FAIL` 項目直到回傳 `"ok": true`。

---

## 1. 欄位支援矩陣

| 欄位 | 型別 | `labenv.manifest.json` | `pyproject.toml [tool.labenv]` | 單檔 PEP 723 `# /// script` | 需求 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `schema_version` | `int` (`1`) | `schema_version` | `tool.labenv.schema_version` | `tool.labenv.schema_version` | 選填（預設 `1`） |
| `app_id` | `str` (kebab-case) | `app_id` | `tool.labenv.app_id` | `tool.labenv.app_id` | Tier 2/3 必填 |
| `display_name` | `str` | `display_name` | `tool.labenv.display_name` | `tool.labenv.display_name` | 選填 |
| `version` | `str` (SemVer) | `version` | `project.version` | `tool.labenv.version` | Tier 3 必填 |
| `requires_python` | `str` (PEP 440) | `requires_python` | `project.requires-python` | `requires-python` | 建議 |
| `entry_type` | `"script"\|"module"\|"console_script"` | `entry.type` | `tool.labenv.entry_type` | 固定 `"script"` | JSON 必填 |
| `entry_target` | `str` | `entry.target` | `tool.labenv.entry_target` | 檔名（自動） | JSON/TOML 必填 |
| `cwd_policy` | `"caller"\|"app_root"` | `entry.cwd_policy` | `tool.labenv.cwd_policy` | `tool.labenv.cwd_policy` | 選填（預設 `"caller"`） |
| `dependencies` | `list[str]` (PEP 508) | `dependencies` | `project.dependencies` | `dependencies` | 建議 |
| `optional_dependencies` | `dict[str, list[str]]` 或 `list[str]` | `optional_dependencies` | `tool.labenv.optional_dependencies`（或 `project.optional-dependencies`） | `tool.labenv.optional_dependencies` | 選填 |
| `github_repo` | `str` (`owner/repo`) | `github_repo` | `tool.labenv.github_repo` | `tool.labenv.github_repo` | Tier 3 必填 |
| `healthcheck_args` | `list[str]` | `healthcheck.args` | `tool.labenv.healthcheck_args` | `tool.labenv.healthcheck_args` | Tier 3 必填 |
| `preserve_paths` | `list[str]` | `preserve_paths` | `tool.labenv.preserve_paths` | `tool.labenv.preserve_paths` | 選填 |
| `extension_api_version` | `str` | `extension_api_version` | `tool.labenv.extension_api_version` | `tool.labenv.extension_api_version` | 選填 |
| `env_group` | `str` (kebab-case) | `env_group` | `tool.labenv.env_group` | `tool.labenv.env_group` | 選填 |
| `env_group_key` | `str` | `env_group_key` | `tool.labenv.env_group_key` | `tool.labenv.env_group_key` | 選填（禁存明文） |

> 若 `optional_dependencies` 為純 `list[str]`，LabEnv 內部會正規化為 `{"default": [...]}`。  
> 單檔 `.py` 只要包含 `[tool.labenv]` 就會自動判定等級：具 `app_id` -> **Tier 2**；同時具 `app_id` + `version` + `github_repo` + `healthcheck_args` -> **Tier 3**。

---

## 2. Env Broker 執行期環境變數

| 環境變數 | 說明 | 範例 |
| :--- | :--- | :--- |
| `LABENV_MANAGED` | 標記正由 LabEnv 託管執行 | `1` |
| `LABENV_BROKER_VERSION` | LabEnv 版本（SemVer） | `0.3.0` |
| `LABENV_APP_ID` | 不可變邏輯識別碼（kebab-case） | `xas-plotter` |
| `LABENV_ENV_ID` | 綁定的隔離虛擬環境 ID | `science-py312` |
| `LABENV_APP_ROOT` | 程式碼根目錄（應視為唯讀） | `.../apps/xas-plotter/releases/1.4.0` |
| `LABENV_APP_DATA_DIR` | 專屬可寫資料目錄（更新永不覆蓋） | `.../app_data/xas-plotter` |
| `LABENV_EXTENSION_PATHS` | 已啟用擴充路徑清單（`os.pathsep` 分隔） | `...` |
| `LABENV_LOG_LEVEL` | 建議日誌等級 | `INFO` |
| `PYTHONUTF8` | 強制啟用 UTF-8 模式（PEP 540） | `1` |
| `PYTHONNOUSERSITE` | 停用使用者 site-packages 防污染 | `1` |

---

## 3. 三級整合檢核表

### 3.1 Tier 1（最低門檻／零修改）
- [ ] 具備單一 `.py` 入口（或含 `__main__.py` / `main.py` 之目錄）。
- [ ] 不寫死他機 Python 路徑（子行程改用 `sys.executable`）。
- [ ] 不修改系統 `PATH` / `PYTHONHOME`，不在執行期無條件呼叫 `pip install`。
- [ ] 舊腳本若依賴相對路徑讀取同目錄檔案，綁定時選用 `cwd_policy = "app_root"`。
- [ ] UTF-8 編碼；成功退出碼 `0`，失敗為非零並輸出至 `stderr`。
- [ ] 依賴列於 `requirements.txt` / PEP 723 或於綁定環境登記。

### 3.2 Tier 2（推薦標準）
- [ ] 通過所有 Tier 1 項目。
- [ ] 已定義不可變 kebab-case `app_id`。
- [ ] 具備合法 `labenv.manifest.json`、`pyproject.toml [tool.labenv]` 或單檔 PEP 723 `[tool.labenv]`。
- [ ] SemVer 2.0.0 `version` 與 Git Tag（`vX.Y.Z`）一致。
- [ ] 明確宣告 PEP 508 `dependencies`（避免無故以 `==` 鎖死共用科學套件）。
- [ ] 選用套件已分離至 `optional_dependencies`。
- [ ] 設定與快取寫入 `LABENV_APP_DATA_DIR`（舊路徑僅作唯讀單次遷移）。
- [ ] 妥善處理 `SIGINT` / `SIGTERM`（Windows 含 `CTRL_BREAK_EVENT`），3 秒內結束。

### 3.3 Tier 3（最佳實踐）
- [ ] 通過所有 Tier 2 項目。
- [ ] 在頂層第三方 `import` **之前**處理 `--labenv-healthcheck`，於 3 秒內回傳含 `status`、`app_id`、`version` 的 JSON。
- [ ] 宣告 `github_repo`（`owner/repo`）與 `healthcheck_args`。
- [ ] GitHub Release 附帶封包與 GNU `sha256sum` 格式的 `checksums.txt`。
- [ ] 通過 `labenv validate <path> --run-healthcheck --json`（`"ok": true`）。

---

## 4. 參考範本

### 4.1 `labenv.manifest.json`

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

### 4.2 單檔 PEP 723 + 安全 Healthcheck 與舊設定遷移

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

# 必須在所有第三方 import 之前處理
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
        # 舊家目錄設定僅做唯讀單次匯入，絕不寫回舊路徑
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

### 4.3 `env_group` / `env_group_key` 群組共用環境

`env_id = grp-<env_group>-<sha256(f"{env_group}\0{env_group_key}")[:8]>`。明文 `env_group_key` 嚴禁寫入資料庫、設定檔或日誌。

### 4.4 `checksums.txt`

```bash
sha256sum xas-plotter-v1.4.0-any.zip > checksums.txt
```

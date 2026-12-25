# LabEnv 依附微程式校準參考標準（`INTEGRATION_STANDARD.md`）

**規格版本**：`1.1.0`  
**適用對象**：所有欲掛載至 **LabEnv 虛擬環境與微程式治理器** 執行、進行依賴自動轉移或受控更新的實驗室 Python 微程式（Micro-Apps）與擴充功能（Extensions）。

---

## 0. 總覽：三級整合能力矩陣

本標準採**漸進式三級校準**設計：
- **Tier 1（至少需要 / Minimum）**：支援**零修改程式碼**的既有純單檔 Python 腳本直接綁定並路由至集中式虛擬環境執行。
- **Tier 2（最好具備 / Recommended）**：補齊標準化邏輯宣告與依賴規格，解鎖自動依賴轉移、衝突阻斷、防重複綁定與使用者資料隔離。
- **Tier 3（最佳實踐 / Optimal）**：完整納入 `--labenv-healthcheck` 健康檢查與標準 GNU `sha256sum` 格式之 `checksums.txt`，發揮 100% 自動化驗證、安全更新與異常回滾治理能力。

| 治理能力 | Tier 1：至少需要 (Minimum) | Tier 2：最好具備 (Recommended) | Tier 3：最佳實踐 (Optimal) |
| :--- | :---: | :---: | :---: |
| 既有純單檔 `.py` 零修改直接綁定與無 `.venv` 路由 | 支援 | 支援 | 支援 |
| 隔離環境變數（不污染全域 `PATH`/`PYTHONHOME`） | 支援 | 支援 | 支援 |
| 邏輯 `app_id` 綁定（改名／搬移不失聯、防重複） | 由管理器指派 | 自動識別 | 自動識別 |
| 自動解析並轉移依賴至虛擬環境 + 衝突阻斷 | 部分支援（單檔 PEP 723／`requirements.txt`／手動） | 完整支援（PEP 508/621） | 完整支援 + 鎖定參考 |
| 升級時嚴格隔離使用者設定與資料 | 透過 `preserve_paths` 保護 | 原生隔離（`LABENV_APP_DATA_DIR`） | 原生隔離 + Schema 遷移備份 |
| GitHub 受控檢查與授權更新 | 不支援（本機受管） | 支援（無雜湊時標示風險警告） | 支援（強制 `checksums.txt` SHA-256 校驗） |
| `--labenv-healthcheck` 更新後自動驗收與自動回滾 | 不支援 | 不支援 | 完整支援（專屬 Optimal） |
| 擴充功能自動發現與相依套件聯合治理 | 不支援 | 手動掛載 | 標準化擴充介面與版本相容檢查 |

---

## 1. Env Broker 執行期環境變數契約

任何依附微程式經由 LabEnv 啟動時，Broker 會主動**清除**宿主污染變數（`PYTHONHOME`、`PYTHONPATH`、`VIRTUAL_ENV`、`CONDA_PREFIX`、`PYTHONUSERBASE`、`PYTHONSTARTUP`），於子行程獨立記憶體空間前置目標環境之 `Scripts`（Windows）或 `bin`（Linux/macOS），並注入以下標準環境變數：

| 環境變數 | 說明 | 範例值 |
| :--- | :--- | :--- |
| `LABENV_MANAGED` | 標記此行程正由 LabEnv Env Broker 托管 | `1` |
| `LABENV_BROKER_VERSION` | 管理器版本（SemVer） | `0.1.0` |
| `LABENV_APP_ID` | 目前執行微程式之不可變邏輯識別碼（kebab-case） | `xas-plotter` |
| `LABENV_ENV_ID` | 目前路由至之集中式虛擬環境 ID | `env-py312-science` |
| `LABENV_APP_ROOT` | 微程式程式碼根目錄之絕對路徑（應視為**唯讀**） | `C:\Users\Lab\AppData\Local\LabEnv\apps\xas-plotter\releases\1.4.0` |
| `LABENV_APP_DATA_DIR` | 專屬於此 `app_id` 的可寫入使用者資料根目錄（升級永不覆蓋） | `C:\Users\Lab\AppData\Local\LabEnv\app_data\xas-plotter` |
| `LABENV_EXTENSION_PATHS` | 已啟用擴充功能根目錄清單（以 `os.pathsep` 分隔） | `...;...` |
| `LABENV_LOG_LEVEL` | 建議之日誌等級 | `INFO` |
| `PYTHONUTF8` | 強制啟用 Python UTF-8 模式（PEP 540） | `1` |
| `PYTHONNOUSERSITE` | 停用使用者全域 site-packages 以防依賴洩漏 | `1` |

> **獨立運行相容原則**：微程式不可因為缺少 `LABENV_*` 變數而崩潰；脫離管理器於本機單獨開發測試時，應能優雅退回預設路徑。

---

## 2. 【至少需要】（Tier 1：Minimum / 最低可運行門檻）

**目標**：允許**既有純單檔 Python 腳本在不修改任何程式碼的情況下**，直接透過 LabEnv 綁定邏輯 `app_id` 並路由至指定的集中式虛擬環境安全執行。

### 2.1 零修改綁定與最低要求

1. **允許既有純單檔 `.py` 零修改直接掛載**
   - 單一 `.py` 腳本（即使沒有 `labenv.manifest.json`、`pyproject.toml` 或 `.venv`）可直接透過 `labenv bind <script.py> --app-id <kebab-case> --env <env_id>` 或 GUI 拖放完成綁定。
   - 若舊腳本仍假設目前工作目錄就是腳本所在目錄（例如使用相對路徑開啟同目錄檔案），無須修改程式碼，只需於綁定時指定 `cwd_policy = "app_root"` 即可相容運行。
2. **嚴禁寫死其他直譯器路徑或自改全域系統**
   - 腳本不得寫死他機的 Python 絕對路徑（如 `C:\Python39\python.exe`）；若內部需啟動 Python 子行程，應使用 `sys.executable`。
   - 腳本不得於執行期自行呼叫 `pip install` 污染系統或寫入全域 `PATH`/`PYTHONHOME`。
3. **基本編碼與退出碼規範**
   - 原始碼以 UTF-8 儲存（LabEnv 亦會主動注入 `PYTHONUTF8=1` 緩解 Windows 預設字碼頁問題）。
   - 正常完成退出碼為 `0`，例外錯誤退出碼為非零，錯誤訊息輸出至 `stderr`。
4. **依賴來源彈性**
   - 可零修改直接手動指定相依套件至管理器，或於腳本所在目錄附帶既有 `requirements.txt`、或腳本頂端含 PEP 723 `# /// script` 標頭由管理器自動轉移至虛擬環境。

### 2.2 Tier 1 逐項檢核表（零改動／最低門檻）

- [ ] 具備明確可執行的 `.py` 單檔入口（或具 `__main__.py` 之目錄）。
- [ ] 無寫死外部硬編碼直譯器路徑（或內部子腳本改用 `sys.executable`）。
- [ ] 不在執行期呼叫 `pip install` 或修改作業系統全域 `PATH`／`PYTHONHOME`。
- [ ] 若為未修改之舊單檔且依賴相對資源路徑，已於綁定設定正確選取 `cwd_policy = "app_root"`；新建腳本則改用 `Path(__file__).resolve().parent` 讀取內建資源。
- [ ] 成功時退出碼為 `0`，失敗時回傳非零並輸出錯誤至 `stderr`。
- [ ] 所需第三方套件已列於 `requirements.txt` / PEP 723 標頭，或已於 LabEnv 綁定時登記至目標虛擬環境。

---

## 3. 【最好具備】（Tier 2：Recommended / 標準化協作）

**目標**：啟用自動識別的**邏輯 `app_id` 綁定**、**自動依賴轉移與衝突阻斷**、**使用者資料隔離**與 **基本 GitHub 受控更新**。凡實驗室新開發或改版工具均建議至少達此層級。

### 3.1 標準化規範

1. **不可變邏輯識別碼（`app_id`，統一 kebab-case）**
   - **唯一格式規則**：僅允許小寫英文字母、數字與連字號（kebab-case），正規表達式為 `^[a-z0-9]+(?:-[a-z0-9]+)*$`，長度 `2–64` 字元（例：`xas-plotter`、`raman-peak-fit`、`uv-vis-cleaner`）。
   - **不可變鐵律**：`app_id` 代表該微程式的邏輯身分；後續檔案改名、目錄重構、入口點調整或大版本升級時，**嚴禁變更 `app_id`**。
2. **標準化中繼資料宣告檔**
   - 管理器自動偵測優先序：
     1. 根目錄 `labenv.manifest.json`（輕量微程式首選）
     2. 根目錄 `pyproject.toml` 中的 `[tool.labenv]` 區塊（標準套件首選）
     3. 退回解析 `pyproject.toml [project]` / PEP 723 / `requirements.txt`（歸類為 Tier 1）
3. **語意化版本號（SemVer 2.0.0）**
   - 採用 `MAJOR.MINOR.PATCH`（例：`1.4.0`），與 GitHub Release Tag（`v1.4.0`）一致。
   - CLI 工具建議支援 `--version` 參數。
4. **PEP 621 / PEP 508 結構化依賴宣告**
   - 宣告 `requires_python`（例：`>=3.12,<3.14`）與合法 PEP 508 `dependencies`（例：`numpy>=1.26,<2.3`、`matplotlib>=3.9,<4.0`）。
   - **共用環境友善原則**：除非存在嚴格二進位 ABI 相容需求，否則**避免以 `==` 鎖死共用科學套件**，同時對主版本設定合理上限，以利多微程式安全共用虛擬環境並讓衝突偵測更精準。
5. **使用者資料與程式碼物理分離**
   - 所有使用者設定、快取、本機資料庫與輸出狀態一律優先讀寫 `${LABENV_APP_DATA_DIR}`，確保程式碼目錄可完全唯讀且升級絕不覆蓋資料。
   - 過渡期舊程式若有特殊檔案須留在程式目錄，必須列於 manifest 之 `preserve_paths`。
6. **優雅中斷訊號處理**
   - 妥善處理 `SIGINT` / `SIGTERM`（Windows 含 `CTRL_BREAK_EVENT`），於 3 秒內釋放儀器連線與檔案鎖並退出。
7. **GitHub Releases 變更摘要**
   - 發佈對應 `vX.Y.Z` Tag 的 GitHub Release 並撰寫清楚的 Release Notes，供管理器在更新授權彈窗完整呈現給使用者。
8. **選配群組自動分類（`env_group` 與 `env_group_key`）**
   - 若多支微程式希望自動共用同一個隔離虛擬環境，可在 `labenv.manifest.json`、`pyproject.toml [tool.labenv]`、PEP 723 `# /// script` 註解或 GUI 綁定視窗中指定：
     - `env_group`：群組名稱（kebab-case，例：`optics-lab`）。
     - `env_group_key`：使用者自訂密鑰字串。
   - 管理器透過確定性雜湊 `grp-<env_group>-<sha256(f"{env_group}\0{env_group_key}")[:8]>` 計算共享環境 ID。
   - **安全不變量**：**嚴禁**將明文 `env_group_key` 寫入 SQLite 註冊表、`settings.json`、日誌或建議生成的宣告檔中。具備相同 `(env_group, env_group_key)` 的工具會自動歸類至同一環境並執行依賴聯集檢查；不同密鑰即使群組名稱相同也會嚴格隔離。

### 3.2 標準範本：`labenv.manifest.json`（Tier 2 基本版）

```json
{
  "schema_version": 1,
  "app_id": "xas-plotter",
  "display_name": "XAS Spectrum Plotter",
  "version": "1.4.0",
  "description": "X 光吸收光譜批次正規化、背景扣除與繪圖工具",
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
  "recommended_env_profile": "science-py312",
  "env_group": "spectroscopy-lab",
  "github_repo": "my-lab/xas-plotter",
  "preserve_paths": []
}
```
> 提醒：請勿將明文 `env_group_key` 提交至公開版本庫；建議僅於本機綁定精靈輸入，或透過環境／私有設定注入。

### 3.3 替代範本：`pyproject.toml`（`[tool.labenv]` 整合）

```toml
[project]
name = "xas-plotter"
version = "1.4.0"
requires-python = ">=3.12,<3.14"
dependencies = [
  "numpy>=1.26,<2.3",
  "scipy>=1.13,<2.0",
  "matplotlib>=3.9,<4.0",
]

[tool.labenv]
schema_version = 1
app_id = "xas-plotter"
display_name = "XAS Spectrum Plotter"
entry_type = "module"
entry_target = "xas_plotter"
cwd_policy = "caller"
github_repo = "my-lab/xas-plotter"
preserve_paths = []
```

### 3.4 資料目錄隔離參考實作（相容獨立運行）

```python
import os
from pathlib import Path

def get_app_data_dir(app_id: str = "xas-plotter") -> Path:
    """優先使用 LabEnv 分配的隔離資料區；於管理器外單獨測試時優雅降級。"""
    managed_dir = os.environ.get("LABENV_APP_DATA_DIR")
    if managed_dir:
        root = Path(managed_dir)
    else:
        root = Path.home() / ".local" / "share" / "labenv_standalone" / app_id
    root.mkdir(parents=True, exist_ok=True)
    return root
```

### 3.5 Tier 2 逐項檢核表（標準化協作）

- [ ] 已完全通過 Tier 1 檢核項目。
- [ ] 已定義合法 kebab-case（`^[a-z0-9]+(?:-[a-z0-9]+)*$`）且永久不變的 `app_id`。
- [ ] 根目錄具備合法的 `labenv.manifest.json` 或 `pyproject.toml` (`[tool.labenv]`)。
- [ ] 版本號採 SemVer 2.0.0，與 Git Release Tag（`vX.Y.Z`）一致。
- [ ] 已明確宣告 `requires_python` 與 PEP 508 `dependencies`（避免無故使用過嚴 `==` 鎖定共用套件）。
- [ ] 明確宣告 `cwd_policy`（`caller` 或 `app_root`），並以 `Path(__file__).resolve().parent` 讀取程式內建靜態資產。
- [ ] 所有可寫設定、快取與資料已隔離至 `LABENV_APP_DATA_DIR`（或於 `preserve_paths` 明確登記）。
- [ ] 支援優雅中斷清理（3 秒內釋放檔案鎖與硬體資源）。
- [ ] GitHub Release 具備明確版本號與變更摘要。

---

## 4. 【最佳實踐】（Tier 3：Optimal / 完整生態整合）

**目標**：解鎖 LabEnv 100% 自動化治理——包含 **`checksums.txt` 強制 SHA-256 雜湊校驗**、**`--labenv-healthcheck` 更新後自動驗收與異常自動回滾**、**標準化擴充掛載介面**與 **CI/CD 自動化發版**。

> **分級邊界聲明**：`--labenv-healthcheck` 介面與 `checksums.txt` 雜湊清單**嚴格屬於本層級（Optimal）要求**，Tier 1 與 Tier 2 微程式無需強制實作即可運行與基本受管。

### 4.1 最佳實踐規範

1. **標準化 GitHub Release 資產命名與 `checksums.txt`（標準 `sha256sum` 格式）**
   - 資產命名格式：`<app_id>-v<semver>-<platform>.zip`（或 `.tar.gz`）；跨平台純 Python 微程式使用 `any`（例：`xas-plotter-v1.4.0-any.zip`）；平台專屬使用 `win-amd64` / `linux-x86_64` / `macos-arm64`。
   - 壓縮包內容必須純淨：禁止包含 `.venv/`、`__pycache__/`、`.git/`、使用者資料、絕對路徑、`..` 或越界 symlink。
   - 每次 Release 同步上傳名為 `checksums.txt` 之檔案，嚴格採用標準 GNU `sha256sum` 輸出格式（64 位小寫十六進位雜湊 + 兩個空白 + 檔名），可直接由 GitHub Actions `sha256sum` 產生：
     ```text
     9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08  xas-plotter-v1.4.0-any.zip
     ```
2. **標準化健康檢查介面（`--labenv-healthcheck`，專屬 Tier 3）**
   - 於 `labenv.manifest.json` 宣告 `"healthcheck": {"args": ["--labenv-healthcheck"], "timeout_seconds": 3}`（或 `[tool.labenv]` 內宣告 `healthcheck_args = ["--labenv-healthcheck"]`）。
   - **執行約束**：於 **3 秒內完成**、**零網路連線**、**零寫入／零破壞使用者資料**。
   - **輸出契約**：向 `stdout` 輸出單一合法 JSON 物件；`status` 為 `"ok"` 或 `"degraded"` 時退出碼為 `0`，`"error"` 時退出碼為非零（LabEnv 套用更新後若驗收失敗，將自動原子回滾至前一版本槽）：
     ```json
     {
       "status": "ok",
       "app_id": "xas-plotter",
       "version": "1.4.0",
       "checks": [
         { "name": "import:numpy", "ok": true, "detail": "2.1.3" },
         { "name": "config_readable", "ok": true, "detail": "schema v2" }
       ],
       "message": "Ready"
     }
     ```
3. **標準化擴充掛載點與擴充宣告檔（`labenv.ext.json`）**
   - 主微程式在 manifest 宣告 `extension_api_version`（例：`"1.0"`），並透過讀取 `LABENV_EXTENSION_PATHS` 載入啟用中之擴充功能。
   - 每個擴充功能附帶 `labenv.ext.json`，使用 kebab-case `ext_id`（例：`xas-plotter-ext-feff`），並宣告 `parent_app_id`、`compatible_parent_version` 與 `dependencies`；LabEnv 會將擴充依賴自動轉移至主程式綁定之虛擬環境並執行聯合衝突檢查。
4. **設定檔版本化與安全回滾保護**
   - 設定檔置於 `${LABENV_APP_DATA_DIR}/config/settings.json`（或 `.toml`），頂層具備整數 `schema_version`。
   - 升級遷移具備冪等性，變更前自動備份為 `settings.v<old>.bak`，確保版本回滾時設定可安全復原。
5. **結構化日誌與即時終端協作**
   - 輪替日誌寫入 `${LABENV_APP_DATA_DIR}/logs/<app_id>.log`（建議單檔上限 5 MB、保留 3 份）。
   - 尊重 `LABENV_LOG_LEVEL` 與 `NO_COLOR=1`（防止 GUI 終端抽屜出現亂碼 ANSI 控制字元）。
   - 長任務可選擇性輸出 `[PROGRESS <0-100>%] <message>` 至 `stdout`。
6. **可重現依賴鎖定參考**
   - 倉庫建議提交 `uv.lock` 供開發除錯重現，但發佈給 LabEnv 共用環境轉移時以 manifest / `pyproject.toml` 內的相容區間為準。

### 4.2 擴充功能宣告範本：`labenv.ext.json`

```json
{
  "schema_version": 1,
  "ext_id": "xas-plotter-ext-feff",
  "parent_app_id": "xas-plotter",
  "display_name": "FEFF Fitting Extension",
  "version": "0.3.1",
  "compatible_parent_version": ">=1.2.0,<2.0.0",
  "required_extension_api": "1.0",
  "entry_target": "feff_ext/plugin.py",
  "dependencies": [
    "h5py>=3.11,<4.0"
  ],
  "github_repo": "my-lab/xas-plotter-ext-feff"
}
```

### 4.3 `--labenv-healthcheck` 參考實作

```python
import importlib.metadata
import json

def run_healthcheck(app_id: str, version: str, required_imports: list[str]) -> int:
    checks = []
    all_ok = True
    for pkg in required_imports:
        try:
            __import__(pkg)
            ver = importlib.metadata.version(pkg)
            checks.append({"name": f"import:{pkg}", "ok": True, "detail": ver})
        except Exception as exc:
            all_ok = False
            checks.append({"name": f"import:{pkg}", "ok": False, "detail": str(exc)})

    payload = {
        "status": "ok" if all_ok else "error",
        "app_id": app_id,
        "version": version,
        "checks": checks,
        "message": "Ready" if all_ok else "Missing or broken dependency",
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if all_ok else 1
```

### 4.4 GitHub Actions 自動發佈資產與 `checksums.txt` 範本

```yaml
name: Release LabEnv Micro-App

on:
  push:
    tags:
      - "v*.*.*"

permissions:
  contents: write

jobs:
  release:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Package clean release archive & SHA-256 checksums
        env:
          APP_ID: xas-plotter
          TAG: ${{ github.ref_name }}
        run: |
          mkdir -p dist
          ARCHIVE="${APP_ID}-${TAG}-any.zip"
          git archive --format=zip --output="dist/${ARCHIVE}" HEAD
          (cd dist && sha256sum "${ARCHIVE}" > checksums.txt)
          cat dist/checksums.txt

      - name: Publish GitHub Release
        uses: softprops/action-gh-release@v2
        with:
          generate_release_notes: true
          files: |
            dist/*.zip
            dist/checksums.txt
```

### 4.5 Tier 3 逐項檢核表（完整生態整合）

- [ ] 已完全通過 Tier 1 與 Tier 2 所有檢核項目。
- [ ] GitHub Release 資產遵循 `<app_id>-v<semver>-<platform>.zip`（或 `.tar.gz`）命名規範，且不含 `.venv`、`__pycache__`、`.git` 與敏感資料。
- [ ] 每次 GitHub Release 同步產出標準 GNU `sha256sum` 格式之 `checksums.txt`（專屬 Optimal）。
- [ ] 已實作 `--labenv-healthcheck`（3 秒內完成、零網路、零寫入、標準 JSON 輸出與退出碼）並登記於 manifest（專屬 Optimal）。
- [ ] 若提供擴充能力，已宣告 `extension_api_version` 並透過 `LABENV_EXTENSION_PATHS` 載入；擴充均具合法 kebab-case `ext_id` 與 `labenv.ext.json`。
- [ ] 使用者設定檔位於 `${LABENV_APP_DATA_DIR}/config/` 並具備 `schema_version`，升級遷移前自動建立 `.bak` 備份。
- [ ] 檔案日誌輪替寫入 `${LABENV_APP_DATA_DIR}/logs/<app_id>.log`，並遵循 `LABENV_LOG_LEVEL` 與 `NO_COLOR=1`。
- [ ] 倉庫附帶 `uv.lock` 供除錯重現，並以 CI 自動產出乾淨 Release 壓縮檔與 `checksums.txt`。

---

## 5. 新建／改版微程式快速自檢卡（PR 審查用）

```markdown
### LabEnv 相容性校準聲明
- **App ID (kebab-case)**: `<app_id>`
- **目標整合等級**: [ ] Tier 1 (Minimum) / [ ] Tier 2 (Recommended) / [ ] Tier 3 (Optimal)
- **Python 需求**: `>=3.12,<3.14`
- **已驗證無 `.venv` 跨路徑啟動**: [ ] 是（於非程式目錄、含中文／空白路徑測試通過）
- **使用者資料已寫入 `LABENV_APP_DATA_DIR`**: [ ] 是 / [ ] N/A（無本地狀態）
- **Optimal 驗證（`checksums.txt` + `--labenv-healthcheck`）**: [ ] 是 / [ ] 否（非 Tier 3）
```

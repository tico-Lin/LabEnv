# LabEnv

[English](../README.md) | 繁體中文 | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Deutsch](README.de.md) | [Français](README.fr.md)

**輕量、萬用、現代化且介面統一的 Python 虛擬環境與微程式（Micro-App）治理器**，以 [`uv`](https://docs.astral.sh/uv/) 作為底層極速求解與環境引擎，專為實驗室環境打造（Windows 第一優先，完整支援 Linux／macOS）。

---

## 核心設計原則

1. **環境集中治理與實體自我隔離**
   - 所有受控虛擬環境集中存放於 `<DATA_ROOT>/envs/`，不需在每個小程式資料夾重複建立 `.venv`。
   - 結構層強制禁止將管理器自身運行環境（`sys.prefix`、`sys.base_prefix` 或共用 `site-packages`）納管，且封鎖 `include-system-site-packages = true`。
2. **隨處啟動與零系統污染（Env Broker）**
   - 支援在任意工作目錄執行已授權的微程式（即使目標資料夾沒有 `.venv`），並可針對舊式純單檔腳本零改動綁定。
   - 嚴禁污染宿主全域 `PATH` 與 `PYTHONHOME`；子行程主動清洗 `PYTHONHOME`、`PYTHONPATH`、`VIRTUAL_ENV`、`CONDA_*`、`PYTHONUSERBASE`，僅於子行程獨立記憶體空間前置目標環境執行路徑。
3. **邏輯微程式綁定（不可變 kebab-case `app_id`）**
   - SQLite（WAL 模式）以不可變的 kebab-case `app_id`（如 `xas-plotter`）為主鍵，不以單一檔案路徑或檔案雜湊綁定；改名、升級或搬移資料夾後透過 `relocate` 無痛延續綁定與資料，並從資料庫層阻擋重複綁定。
4. **三層套件治理與依賴衝突硬阻斷**
   - 統一盤點 **(1) 本機全域 Python（唯讀）**、**(2) 集中式虛擬環境套件（區分 `claimed` / `transitive` / `orphan`）** 與 **(3) 掛載微程式與擴充功能需求**。
   - 任何安裝或依賴轉移前皆先將該環境下所有所有者（App／Extension／Manual）之 PEP 508 意圖聯集送入 `uv` dry-run 求解；發生衝突立即阻斷並回報歸屬，發生既有套件升／降版漂移須明確確認，絕不靜默覆蓋。
5. **GitHub 三層受控更新（先詢問，後執行）**
   - 涵蓋 **管理器本體**、**擴充功能** 與 **掛載微程式** 三層級，支援 `ETag` (`304 Not Modified`)、冷卻快取、`LABENV_GITHUB_TOKEN` 私倉認證與離線優雅降級（跨網域轉址剝離認證標頭、全流程零 Token 洩漏）。
   - 嚴格執行「檢查版本 → 變更摘要與授權 → 沙盒下載與 `checksums.txt`（標準 GNU `sha256sum`）SHA-256 校驗 → Zip/Tar-Slip 防護 → 依賴預檢 dry-run → 最終授權確認 → 純指標 A/B 槽切換（零 symlink／NTFS Junction）→ Tier 3 健康檢查與自動回滾」。

---

## 多國語言支援（i18n）

LabEnv 於 CLI 與桌面 GUI 內建完整多國語言介面，零額外執行期依賴，並以英文作為回退語言：

- **支援語言（7 種 + 跟隨系統自動偵測）**：
  `en` (English)、`zh-TW` (繁體中文)、`zh-CN` (简体中文)、`ja` (日本語)、`ko` (한국어)、`de` (Deutsch)、`fr` (Français)
- **GUI 即時切換**：於側邊欄語言選單切換並自動儲存至 `settings.json`，所有視圖、表格、導覽列、狀態列與對話框皆立即更新。
- **CLI 與環境變數**：使用 `--lang <code>`（如 `labenv --lang zh-TW list` 或 `labenv-gui --lang ja`）單次覆寫，或設定 `LABENV_LANG` 全域覆寫。`--json` 機器可讀輸出鍵名在所有語言下皆維持英文穩定契約。

---

## 安裝與快速開始

### 一鍵安裝（`install.cmd` / `install.sh`）

無需 MSI、無需預先安裝 Python、無需系統管理員權限。啟動腳本會盤點本機環境、讓您選擇安裝資料夾（Windows 提供原生資料夾選擇視窗）、必要時下載獨立的 `uv` 與受管 Python 3.12、建立隔離的 A/B 槽位、以 `checksums.txt`（SHA-256）驗證發行 wheel、可選建立無黑色終端機視窗的捷徑，並產生解除安裝程式。

```bat
:: Windows (double-click or run in cmd)
installers\install.cmd
```

```bash
# Linux / macOS
bash installers/install.sh
```

[`install.cmd`](../installers/install.cmd) / [`install.sh`](../installers/install.sh)

可設定 `LABENV_INSTALL_VERSION` 指定版本。無人值守安裝請加上 `/Y`（Windows）或 `--yes`（POSIX）；搭配 `/WHEEL 檔案` 或 `--wheel 檔案` 與 `/OFFLINE` 或 `--offline`，即可離線從本機 wheel 安裝。

### 環境需求

- Python `3.12+`
- [`uv`](https://docs.astral.sh/uv/)（置於系統 `PATH` 或 `<DATA_ROOT>/bin/`）

### 1. 極簡核心與 CLI 安裝（零 Qt 依賴）

```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e .        # Linux / macOS
# Windows: uv pip install --python .venv\Scripts\python.exe -e .
```

### 2. 安裝可選桌面 GUI（`PySide6-Essentials`）

```bash
uv pip install --python .venv/bin/python -e ".[gui]"
# Windows: uv pip install --python .venv\Scripts\python.exe -e ".[gui]"
```

### 3. CLI 基本操作（零 Qt 啟動）

```bash
# 建立集中式隔離虛擬環境
labenv env create science-py312 --python 3.12

# 零修改綁定既有純單檔 Python 腳本（Tier 1）並自動轉移依賴
labenv bind ./scripts/xas_legacy.py --env science-py312 --app-id xas-plotter --dep "numpy>=1.26,<2.3" --sync

# 於電腦任意資料夾啟動（目標目錄無需 .venv）
labenv run xas-plotter -- --input sample.dat

# 盤點環境套件與執行依賴同步預檢
labenv env packages science-py312
labenv sync science-py312 --dry-run

# 檢查 GitHub 更新（僅檢查，未同意不寫入）與安全回滾
labenv update check app xas-plotter
labenv update rollback app xas-plotter

# 即時指定顯示語言
labenv --lang zh-TW list
```

### 4. 啟動統一桌面 GUI

```bash
labenv-gui
# 或透過 CLI 延遲載入
labenv ui
```

> **校園網路與私有 Repo 認證**：設定環境變數 `LABENV_GITHUB_TOKEN`（GitHub Personal Access Token）可將 GitHub API 配額由每小時 60 次提升至 5,000 次並存取私有 Repository；LabEnv 不會將 Token 寫入資料庫或日誌。

---

## 架構總覽

```text
labenv/
├── pyproject.toml                   # 依賴分層（核心零 Qt；PySide6-Essentials 位於 [gui] extra）
├── INTEGRATION_STANDARD.md          # 依附微程式三級校準規格書（Minimum / Recommended / Optimal）
├── docs/                            # 多國語言介紹頁面（zh-TW, zh-CN, ja, ko, de, fr）
├── installers/                      # 安裝腳本（`install.cmd`、`install.sh`）
├── src/labenv/
│   ├── cli.py                       # 零 Qt 極速 CLI Env Broker (`labenv`)
│   ├── core/                        # 純 Python 核心層（嚴禁 import PySide6）
│   │   ├── paths.py                 # Windows 長路徑 (\\?\) 與實體自我隔離守衛
│   │   ├── config.py                # settings.json 與 Windows 鎖檔退避原子寫入
│   │   ├── i18n.py                  # 零 Qt 多國語言引擎（Windows LCID + POSIX 偵測與英文回退）
│   │   ├── locales/                 # 內建 JSON 語系檔（en, zh-TW, zh-CN, ja, ko, de, fr）
│   │   ├── locks.py                 # OS 核心勸告鎖與逐槽位 ActiveProcessTracker
│   │   ├── registry.py              # SQLite WAL 註冊表、防重複綁定與純指標 A/B 槽切換
│   │   ├── manifest.py              # Tier 1-3 微程式與擴充清單掃描（支援 PEP 723）
│   │   ├── process_runner.py        # 環境變數清洗、Windows Job Object / POSIX pgid 行程樹回收
│   │   ├── uv_engine.py             # uv 封裝與 --dry-run JSON 差異解析
│   │   ├── resolver.py              # 三層套件盤點、聯合求解衝突阻斷與漂移把關
│   │   ├── updater.py               # GitHub 三層受控更新、SHA-256 校驗、Zip-Slip 防護與延後清理
│   │   ├── broker.py                # 高階 Env Broker 門面
│   │   ├── scanner.py / doctor.py   # 掃描既有環境 / 診斷（`labenv doctor`）
│   │   └── launcher.py / self_update.py / self_update_helper.py  # 僅用標準庫的啟動轉發器與獨立自更助手
│   └── ui/                          # PySide6-Essentials MVVM 展示層
│       ├── app.py                   # `labenv-gui` 入口與 Qt 6 PassThrough 高 DPI 適配
│       ├── i18n.py                  # 支援即時重翻譯之 Qt LanguageManager
│       ├── theme/                   # Light/Dark/System Design Tokens、QSS（含 CJK 字型回退）與向量 SVG 圖示
│       ├── viewmodels/              # QThreadPool 非同步任務佇列與 ViewModels
│       ├── widgets/                 # 75ms 節流緩衝與上限行數保護之 TerminalDrawer
│       └── views/                   # 主視窗（含 closeEvent 保護）、三大視圖與強制授權／衝突彈窗
└── tests/                           # 單元、真實 uv 離線 wheel 整合、i18n 與無頭 pytest-qt GUI 測試
```

---

## 開發依附微程式（三級校準標準）

若要讓實驗室現有腳本或新建工具掛載至 LabEnv 執行、轉移依賴與自動受控更新，請參閱完整規格書與逐項檢核表：

- **[INTEGRATION_STANDARD.zh-TW.md](INTEGRATION_STANDARD.zh-TW.md)**（涵蓋 Tier 1 零修改單檔門檻、Tier 2 標準化 `labenv.manifest.json` 與 `LABENV_APP_DATA_DIR` 隔離、Tier 3 `--labenv-healthcheck` 與 `checksums.txt` 最佳實踐）

---

## 測試執行

```bash
# 安裝開發與 GUI 測試相依
uv pip install -e ".[gui,dev]"

# 執行全套測試（Linux 無頭環境請指定 QT_QPA_PLATFORM=offscreen）
QT_QPA_PLATFORM=offscreen pytest -vv
```

---

## 授權條款

本專案採用 **GNU General Public License v3.0 (GPL-3.0)** 授權，詳見 [LICENSE](../LICENSE)。

# LabEnv

[English](../README.md) | [繁體中文](README.zh-TW.md) | 简体中文 | [日本語](README.ja.md) | [한국어](README.ko.md) | [Deutsch](README.de.md) | [Français](README.fr.md)

**轻量、通用、现代化且界面统一的 Python 虚拟环境与微程序（Micro-App）治理器**，以 [`uv`](https://docs.astral.sh/uv/) 作为底层极速求解与环境引擎，专为实验室环境打造（Windows 第一优先，完整支持 Linux／macOS）。

---

## 核心设计原则

1. **环境集中治理与物理自我隔离**
   - 所有受控虚拟环境集中存放于 `<DATA_ROOT>/envs/`，无需在每个小工具目录中重复创建 `.venv`。
   - 结构层强制禁止将管理器自身运行环境（`sys.prefix`、`sys.base_prefix` 或共享 `site-packages`）纳入管理，并封锁 `include-system-site-packages = true`。
2. **随处启动与零系统污染（Env Broker）**
   - 支持在任意工作目录运行已授权的微程序（即使目标文件夹没有 `.venv`），并可对旧式纯单文件脚本零改动绑定。
   - 严禁污染宿主全局 `PATH` 与 `PYTHONHOME`；子进程主动清理 `PYTHONHOME`、`PYTHONPATH`、`VIRTUAL_ENV`、`CONDA_*`、`PYTHONUSERBASE`，仅在子进程独立环境中前置目标环境路径。
3. **逻辑微程序绑定（不可变 kebab-case `app_id`）**
   - SQLite（WAL 模式）以不可变的 kebab-case `app_id`（如 `xas-plotter`）为主键，不以单一文件路径或文件哈希绑定；改名、升级或移动目录后可通过 `relocate` 无痛延续绑定与数据，并在数据库层阻止重复绑定。
4. **三层包治理与依赖冲突硬阻断**
   - 统一盘点 **(1) 本机全局 Python（只读）**、**(2) 集中式虚拟环境包（区分 `claimed` / `transitive` / `orphan`）** 与 **(3) 挂载微程序与扩展需求**。
   - 任何安装或依赖转移前都会先将该环境下所有所有者（App／Extension／Manual）的 PEP 508 声明联合送入 `uv` dry-run 求解；发生冲突立即阻断并报告归属，发生已有包升／降级漂移需明确确认，绝不静默覆盖。
5. **GitHub 三层受控更新（先询问，后执行）**
   - 涵盖 **管理器本体**、**扩展功能** 与 **挂载微程序** 三个层级，支持 `ETag` (`304 Not Modified`)、冷却缓存、`LABENV_GITHUB_TOKEN` 私仓认证与离线优雅降级（跨域重定向剥离认证头、全流程零 Token 泄漏）。
   - 严格执行“检查版本 → 变更摘要与授权 → 沙箱下载与 `checksums.txt`（标准 GNU `sha256sum`）SHA-256 校验 → Zip/Tar-Slip 防护 → 依赖预检 dry-run → 最终授权确认 → 纯指针 A/B 槽切换（零 symlink／NTFS Junction）→ Tier 3 健康检查与自动回滚”。

---

## 多语言支持（i18n）

LabEnv 在 CLI 与桌面 GUI 中内置完整多语言界面，零额外运行时依赖，并以英文作为回退语言：

- **支持语言（7 种 + 跟随系统自动检测）**：
  `en` (English)、`zh-TW` (繁體中文)、`zh-CN` (简体中文)、`ja` (日本語)、`ko` (한국어)、`de` (Deutsch)、`fr` (Français)
- **GUI 实时切换**：在侧边栏语言下拉框中切换并自动保存至 `settings.json`，所有视图、表格、导航栏、状态栏与对话框立即更新。
- **CLI 与环境变量**：使用 `--lang <code>`（如 `labenv --lang zh-CN list` 或 `labenv-gui --lang ja`）单次覆盖，或设置 `LABENV_LANG` 全局覆盖。`--json` 机器可读输出键名在所有语言下保持英文稳定契约。

---

## 安装与快速开始

### 一键安装（`install.cmd` / `install.sh`）

无需 MSI、无需预先安装 Python、无需管理员权限。引导脚本会盘点本机环境、让您选择安装文件夹（Windows 提供原生文件夹选择窗口）、必要时下载独立的 `uv` 与受管 Python 3.12、创建隔离的 A/B 槽位、使用 `checksums.txt`（SHA-256）校验发行 wheel、可选创建无黑色控制台窗口的快捷方式，并生成卸载程序。

```bat
:: Windows (double-click or run in cmd)
installers\install.cmd
```

```bash
# Linux / macOS
bash installers/install.sh
```

[`install.cmd`](../installers/install.cmd) / [`install.sh`](../installers/install.sh)

可设置 `LABENV_INSTALL_VERSION` 指定版本。无人值守安装请加上 `/Y`（Windows）或 `--yes`（POSIX）；配合 `/WHEEL 文件` 或 `--wheel 文件` 与 `/OFFLINE` 或 `--offline`，即可离线从本地 wheel 安装。

### 环境要求

- Python `3.12+`
- [`uv`](https://docs.astral.sh/uv/)（置于系统 `PATH` 或 `<DATA_ROOT>/bin/`）

### 1. 极简核心与 CLI 安装（零 Qt 依赖）

```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e .        # Linux / macOS
# Windows: uv pip install --python .venv\Scripts\python.exe -e .
```

### 2. 安装可选桌面 GUI（`PySide6-Essentials`）

```bash
uv pip install --python .venv/bin/python -e ".[gui]"
# Windows: uv pip install --python .venv\Scripts\python.exe -e ".[gui]"
```

### 3. CLI 基本操作（零 Qt 启动）

```bash
# 创建集中式隔离虚拟环境
labenv env create science-py312 --python 3.12

# 零修改绑定已有纯单文件 Python 脚本（Tier 1）并自动转移依赖
labenv bind ./scripts/xas_legacy.py --env science-py312 --app-id xas-plotter --dep "numpy>=1.26,<2.3" --sync

# 在电脑任意目录启动（目标目录无需 .venv）
labenv run xas-plotter -- --input sample.dat

# 盘点环境包与执行依赖同步预检
labenv env packages science-py312
labenv sync science-py312 --dry-run

# 检查 GitHub 更新（仅检查，未同意不写入）与安全回滚
labenv update check app xas-plotter
labenv update rollback app xas-plotter

# 临时指定显示语言
labenv --lang zh-CN list
```

### 4. 启动统一桌面 GUI

```bash
labenv-gui
# 或通过 CLI 延迟加载
labenv ui
```

> **校园网络与私有仓库认证**：设置环境变量 `LABENV_GITHUB_TOKEN`（GitHub Personal Access Token）可将 GitHub API 配额由每小时 60 次提升至 5,000 次并访问私有仓库；LabEnv 不会将 Token 写入数据库或日志。

---

## 架构总览

```text
labenv/
├── pyproject.toml                   # 依赖分层（核心零 Qt；PySide6-Essentials 位于 [gui] extra）
├── INTEGRATION_STANDARD.md          # 依附微程序三级校准规范（Minimum / Recommended / Optimal）
├── docs/                            # 多语言介绍页面（zh-TW, zh-CN, ja, ko, de, fr）
├── installers/                      # 安装脚本（`install.cmd`、`install.sh`）
├── src/labenv/
│   ├── cli.py                       # 零 Qt 极速 CLI Env Broker (`labenv`)
│   ├── core/                        # 纯 Python 核心层（严禁 import PySide6）
│   │   ├── paths.py                 # Windows 长路径 (\\?\) 与物理自我隔离守卫
│   │   ├── config.py                # settings.json 与 Windows 锁文件退避原子写入
│   │   ├── i18n.py                  # 零 Qt 多语言引擎（Windows LCID + POSIX 检测与英文回退）
│   │   ├── locales/                 # 内置 JSON 语言包（en, zh-TW, zh-CN, ja, ko, de, fr）
│   │   ├── locks.py                 # OS 内核劝告锁与逐槽位 ActiveProcessTracker
│   │   ├── registry.py              # SQLite WAL 注册表、防重复绑定与纯指针 A/B 槽切换
│   │   ├── manifest.py              # Tier 1-3 微程序与扩展清单扫描（支持 PEP 723）
│   │   ├── process_runner.py        # 环境变量清理、Windows Job Object / POSIX pgid 进程树回收
│   │   ├── uv_engine.py             # uv 封装与 --dry-run JSON 差异解析
│   │   ├── resolver.py              # 三层包盘点、联合求解冲突阻断与漂移把关
│   │   ├── updater.py               # GitHub 三层受控更新、SHA-256 校验、Zip-Slip 防护与延迟清理
│   │   ├── broker.py                # 高阶 Env Broker 门面
│   │   ├── scanner.py / doctor.py   # 扫描现有环境 / 诊断（`labenv doctor`）
│   │   └── launcher.py / self_update.py / self_update_helper.py  # 仅用标准库的启动转发器与独立自更新助手
│   └── ui/                          # PySide6-Essentials MVVM 展示层
│       ├── app.py                   # `labenv-gui` 入口与 Qt 6 PassThrough 高 DPI 适配
│       ├── i18n.py                  # 支持实时重翻译的 Qt LanguageManager
│       ├── theme/                   # Light/Dark/System 设计令牌、QSS（含 CJK 字体回退）与矢量 SVG 图标
│       ├── viewmodels/              # QThreadPool 异步任务队列与 ViewModels
│       ├── widgets/                 # 75ms 节流缓冲与行数上限保护的 TerminalDrawer
│       └── views/                   # 主窗口（含 closeEvent 保护）、三大视图与强制授权／冲突弹窗
└── tests/                           # 单元、真实 uv 离线 wheel 集成、i18n 与无头 pytest-qt GUI 测试
```

---

## 开发依附微程序（三级校准标准）

如需将实验室现有脚本或新建工具挂载至 LabEnv 运行、转移依赖并自动受控更新，请参阅完整规范与逐项核查表：

- **[INTEGRATION_STANDARD.zh-CN.md](INTEGRATION_STANDARD.zh-CN.md)**（涵盖 Tier 1 零修改单文件门槛、Tier 2 标准化 `labenv.manifest.json` 与 `LABENV_APP_DATA_DIR` 隔离、Tier 3 `--labenv-healthcheck` 与 `checksums.txt` 最佳实践）

---

## 测试运行

```bash
# 安装开发与 GUI 测试依赖
uv pip install -e ".[gui,dev]"

# 运行全套测试（Linux 无头环境请指定 QT_QPA_PLATFORM=offscreen）
QT_QPA_PLATFORM=offscreen pytest -vv
```

---

## 许可证

本项目采用 **GNU General Public License v3.0 (GPL-3.0)** 许可，详见 [LICENSE](../LICENSE)。

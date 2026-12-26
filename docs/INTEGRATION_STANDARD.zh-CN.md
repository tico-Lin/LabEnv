# LabEnv 集成规范（`INTEGRATION_STANDARD.zh-CN.md`）

**语言**：[English](../INTEGRATION_STANDARD.md) | [繁體中文](INTEGRATION_STANDARD.zh-TW.md) | **简体中文** | [日本語](INTEGRATION_STANDARD.ja.md) | [한국어](INTEGRATION_STANDARD.ko.md) | [Deutsch](INTEGRATION_STANDARD.de.md) | [Français](INTEGRATION_STANDARD.fr.md)

**规范版本**：`2.0.0`  
**适用对象**：希望让 Python 脚本、应用或扩展接入 **LabEnv** 的开发者与 LLM 改写代理。

---

## 人类与 LLM 快速契约（RFC 2119）

1. **逻辑标识（Identity）**：Tier 2 与 Tier 3 工具 `MUST` 定义不可变的 kebab-case `app_id`（`^[a-z0-9]+(?:-[a-z0-9]+)*$`，长度 2-64，如 `xas-plotter`）。后续重命名或移动文件 `MUST NOT` 更改 `app_id`。
2. **分级边界**：
   - **Tier 1（最低门槛）**：零修改的纯单文件 `.py` 脚本 `MUST` 可直接运行，不强制要求清单文件、`--labenv-healthcheck` 或 `checksums.txt`。
   - **Tier 2（推荐标准）**：`MUST` 通过 `labenv.manifest.json`、`pyproject.toml [tool.labenv]` 或单文件 PEP 723 `# /// script` 内的 `[tool.labenv]` 声明 `app_id`。
   - **Tier 3（最佳实践）**：`MUST` 满足 Tier 2 并补齐 `version`、`github_repo` 与 `healthcheck_args`（如 `["--labenv-healthcheck"]`），且 `SHOULD` 在 GitHub Release 附带 GNU `sha256sum` 格式的 `checksums.txt`。
3. **Healthcheck 执行顺序**：`--version` 与 `--labenv-healthcheck` `MUST` 在所有无保护的顶层第三方 `import` **之前**处理，否则缺少依赖时会在输出 JSON 前因 `ImportError` 崩溃。
4. **运行时禁用 `pip`**：托管运行时（`LABENV_MANAGED=1`），应用 `MUST NOT` 调用 `pip install`。若保留独立运行安装逻辑，`MUST` 用 `if not os.environ.get("LABENV_MANAGED"):` 保护。
5. **数据隔离与旧配置迁移**：在 `LABENV_MANAGED=1` 下，所有设置、缓存与本地数据库 `MUST` 写入 `LABENV_APP_DATA_DIR`。首次启动 `SHOULD` 从旧家目录执行**只读单次导入**到 `LABENV_APP_DATA_DIR`，且 `MUST NOT` 写回旧路径。
6. **可选依赖分离**：按需安装的可选包 `SHOULD` 声明在 `optional_dependencies`（支持 `dict[str, list[str]]` 或 `list[str]`），不要混入核心 `dependencies`。
7. **密钥安全**：明文 `env_group_key` `MUST NOT` 提交到公开仓库、SQLite 注册表或日志。
8. **改写后自检**：
   ```bash
   labenv validate <path> --json
   labenv validate <path> --run-healthcheck --json
   ```
   修复所有 `FAIL` 项直到 `"ok": true`。

---

## 1. 字段支持矩阵

| 字段 | 类型 | `labenv.manifest.json` | `pyproject.toml [tool.labenv]` | 单文件 PEP 723 `# /// script` | 要求 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `schema_version` | `int` (`1`) | `schema_version` | `tool.labenv.schema_version` | `tool.labenv.schema_version` | 可选（默认 `1`） |
| `app_id` | `str` (kebab-case) | `app_id` | `tool.labenv.app_id` | `tool.labenv.app_id` | Tier 2/3 必填 |
| `display_name` | `str` | `display_name` | `tool.labenv.display_name` | `tool.labenv.display_name` | 可选 |
| `version` | `str` (SemVer) | `version` | `project.version` | `tool.labenv.version` | Tier 3 必填 |
| `requires_python` | `str` (PEP 440) | `requires_python` | `project.requires-python` | `requires-python` | 建议 |
| `entry_type` | `"script"\|"module"\|"console_script"` | `entry.type` | `tool.labenv.entry_type` | 固定 `"script"` | JSON 必填 |
| `entry_target` | `str` | `entry.target` | `tool.labenv.entry_target` | 文件名（自动） | JSON/TOML 必填 |
| `cwd_policy` | `"caller"\|"app_root"` | `entry.cwd_policy` | `tool.labenv.cwd_policy` | `tool.labenv.cwd_policy` | 可选（默认 `"caller"`） |
| `dependencies` | `list[str]` (PEP 508) | `dependencies` | `project.dependencies` | `dependencies` | 建议 |
| `optional_dependencies` | `dict[str, list[str]]` 或 `list[str]` | `optional_dependencies` | `tool.labenv.optional_dependencies`（或 `project.optional-dependencies`） | `tool.labenv.optional_dependencies` | 可选 |
| `github_repo` | `str` (`owner/repo`) | `github_repo` | `tool.labenv.github_repo` | `tool.labenv.github_repo` | Tier 3 必填 |
| `healthcheck_args` | `list[str]` | `healthcheck.args` | `tool.labenv.healthcheck_args` | `tool.labenv.healthcheck_args` | Tier 3 必填 |
| `preserve_paths` | `list[str]` | `preserve_paths` | `tool.labenv.preserve_paths` | `tool.labenv.preserve_paths` | 可选 |
| `extension_api_version` | `str` | `extension_api_version` | `tool.labenv.extension_api_version` | `tool.labenv.extension_api_version` | 可选 |
| `env_group` | `str` (kebab-case) | `env_group` | `tool.labenv.env_group` | `tool.labenv.env_group` | 可选 |
| `env_group_key` | `str` | `env_group_key` | `tool.labenv.env_group_key` | `tool.labenv.env_group_key` | 可选（禁存明文） |

> 若 `optional_dependencies` 为纯 `list[str]`，LabEnv 会归一化为 `{"default": [...]}`。  
> 单文件 `.py` 只要包含 `[tool.labenv]` 即自动升级：具 `app_id` -> **Tier 2**；同时具 `app_id` + `version` + `github_repo` + `healthcheck_args` -> **Tier 3**。

---

## 2. Env Broker 运行时环境变量

| 环境变量 | 说明 | 示例 |
| :--- | :--- | :--- |
| `LABENV_MANAGED` | 标记正由 LabEnv 托管执行 | `1` |
| `LABENV_BROKER_VERSION` | LabEnv 版本（SemVer） | `0.3.0` |
| `LABENV_APP_ID` | 不可变逻辑标识（kebab-case） | `xas-plotter` |
| `LABENV_ENV_ID` | 绑定的隔离虚拟环境 ID | `science-py312` |
| `LABENV_APP_ROOT` | 代码根目录（只读） | `.../apps/xas-plotter/releases/1.4.0` |
| `LABENV_APP_DATA_DIR` | 专属可写数据目录（更新永不覆盖） | `.../app_data/xas-plotter` |
| `LABENV_EXTENSION_PATHS` | 已启用扩展路径列表（`os.pathsep` 分隔） | `...` |
| `LABENV_LOG_LEVEL` | 建议日志等级 | `INFO` |
| `PYTHONUTF8` | 强制启用 UTF-8 模式（PEP 540） | `1` |
| `PYTHONNOUSERSITE` | 禁用用户 site-packages 防止污染 | `1` |

---

## 3. 三级检查清单

### 3.1 Tier 1（最低门槛 / 零修改）
- [ ] 单文件 `.py` 入口（或含 `__main__.py` / `main.py` 的目录）。
- [ ] 不写死外部 Python 路径（子进程使用 `sys.executable`）。
- [ ] 不修改系统 `PATH` / `PYTHONHOME`，不在运行时无条件调用 `pip install`。
- [ ] 若旧脚本依赖相对路径，绑定时选择 `cwd_policy = "app_root"`。
- [ ] UTF-8 编码；成功退出码 `0`，失败非零并输出到 `stderr`。
- [ ] 依赖列于 `requirements.txt` / PEP 723 或在绑定环境登记。

### 3.2 Tier 2（推荐标准）
- [ ] 通过所有 Tier 1 检查。
- [ ] 定义不可变 kebab-case `app_id`。
- [ ] 具备合法 `labenv.manifest.json`、`pyproject.toml [tool.labenv]` 或单文件 PEP 723 `[tool.labenv]`。
- [ ] SemVer 2.0.0 `version` 与 Git Tag（`vX.Y.Z`）一致。
- [ ] 明确声明 PEP 508 `dependencies`（避免无故用 `==` 锁死共享科学包）。
- [ ] 可选包已分离至 `optional_dependencies`。
- [ ] 设置与缓存写入 `LABENV_APP_DATA_DIR`（旧路径只读单次迁移）。
- [ ] 优雅处理 `SIGINT` / `SIGTERM`（Windows 含 `CTRL_BREAK_EVENT`），3 秒内退出。

### 3.3 Tier 3（最佳实践）
- [ ] 通过所有 Tier 2 检查。
- [ ] 在顶层第三方 `import` **之前**处理 `--labenv-healthcheck`，3 秒内返回含 `status`、`app_id`、`version` 的 JSON。
- [ ] 声明 `github_repo`（`owner/repo`）与 `healthcheck_args`。
- [ ] GitHub Release 附带归档包与 GNU `sha256sum` 格式 `checksums.txt`。
- [ ] 通过 `labenv validate <path> --run-healthcheck --json`（`"ok": true`）。

---

## 4. 参考模板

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
    "scipy>=1.13,<2.0"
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

### 4.2 单文件 PEP 723 + 安全 Healthcheck 与旧配置迁移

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

# 必须在所有第三方 import 之前处理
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

### 4.3 `env_group` / `env_group_key` 共享分组

`env_id = grp-<env_group>-<sha256(f"{env_group}\0{env_group_key}")[:8]>`。明文 `env_group_key` 严禁写入数据库、配置文件或日志。

### 4.4 `checksums.txt`

```bash
sha256sum xas-plotter-v1.4.0-any.zip > checksums.txt
```

# LabEnv 연동 규격서 (`INTEGRATION_STANDARD.ko.md`)

**언어**: [English](../INTEGRATION_STANDARD.md) | [繁體中文](INTEGRATION_STANDARD.zh-TW.md) | [简体中文](INTEGRATION_STANDARD.zh-CN.md) | [日本語](INTEGRATION_STANDARD.ja.md) | **한국어** | [Deutsch](INTEGRATION_STANDARD.de.md) | [Français](INTEGRATION_STANDARD.fr.md)

**규격 버전**: `2.0.0`  
**대상**: Python 스크립트, 앱 또는 확장 기능을 **LabEnv**에 연동하는 개발자 및 LLM 리팩터링 에이전트.

---

## 사람과 LLM을 위한 빠른 계약 (RFC 2119)

1. **논리 식별자(Identity)**: Tier 2 / Tier 3 도구는 불변의 kebab-case `app_id`(`^[a-z0-9]+(?:-[a-z0-9]+)*$`, 길이 2-64, 예: `xas-plotter`)를 `MUST` 정의해야 합니다. 파일명이나 폴더 변경 후에도 `app_id`를 `MUST NOT` 변경해서는 안 됩니다.
2. **단계 경계**:
   - **Tier 1 (최소)**: 수정하지 않은 단일 `.py` 스크립트는 매니페스트, `--labenv-healthcheck`, `checksums.txt` 없이도 그대로 실행 가능해야 합니다(`MUST`).
   - **Tier 2 (권장)**: `labenv.manifest.json`, `pyproject.toml [tool.labenv]`, 또는 단일 파일 PEP 723 `# /// script`의 `[tool.labenv]`에 `app_id`를 선언해야 합니다(`MUST`).
   - **Tier 3 (최적)**: Tier 2에 더해 `version`, `github_repo`, `healthcheck_args`(예: `["--labenv-healthcheck"]`)를 선언하고(`MUST`), GitHub Release에 GNU `sha256sum` 형식 `checksums.txt`를 포함해야 합니다(`SHOULD`).
3. **Healthcheck 실행 순서**: `--version`과 `--labenv-healthcheck`는 보호되지 않은 최상위 서드파티 `import`보다 **먼저** 처리해야 합니다(`MUST`). 누락된 의존성 때문에 JSON 출력 전에 `ImportError`로 종료되는 문제를 방지합니다.
4. **런타임 `pip` 금지**: `LABENV_MANAGED=1` 환경에서 앱은 `pip install`을 호출해서는 안 됩니다(`MUST NOT`). 독립 실행용 폴백이 있다면 `if not os.environ.get("LABENV_MANAGED"):`로 보호해야 합니다(`MUST`).
5. **데이터 격리 및 기존 설정 마이그레이션**: `LABENV_MANAGED=1`에서는 설정, 캐시, 로컬 DB를 `LABENV_APP_DATA_DIR`에 저장해야 합니다(`MUST`). 첫 실행 시 기존 홈 디렉터리 설정을 `LABENV_APP_DATA_DIR`로 **읽기 전용 1회 가져오기**하고(`SHOULD`), 기존 경로에 다시 쓰지 않아야 합니다(`MUST NOT`).
6. **선택적 의존성 분리**: 선택적 추가 패키지는 핵심 `dependencies`에 섞지 말고 `optional_dependencies`에 선언해야 합니다(`SHOULD`).
7. **비밀 키 보호**: 평문 `env_group_key`는 공개 저장소, SQLite, 로그에 저장해서는 안 됩니다(`MUST NOT`).
8. **자체 검증**:
   ```bash
   labenv validate <path> --json
   labenv validate <path> --run-healthcheck --json
   ```
   모든 `FAIL` 항목을 수정하여 `"ok": true`를 확인합니다.

---

## 1. 필드 지원 매트릭스

| 필드 | 타입 | `labenv.manifest.json` | `pyproject.toml [tool.labenv]` | 단일 파일 PEP 723 `# /// script` | 요구 수준 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `schema_version` | `int` (`1`) | `schema_version` | `tool.labenv.schema_version` | `tool.labenv.schema_version` | 선택 (기본 `1`) |
| `app_id` | `str` (kebab-case) | `app_id` | `tool.labenv.app_id` | `tool.labenv.app_id` | Tier 2/3 필수 |
| `display_name` | `str` | `display_name` | `tool.labenv.display_name` | `tool.labenv.display_name` | 선택 |
| `version` | `str` (SemVer) | `version` | `project.version` | `tool.labenv.version` | Tier 3 필수 |
| `requires_python` | `str` (PEP 440) | `requires_python` | `project.requires-python` | `requires-python` | 권장 |
| `entry_type` | `"script"\|"module"\|"console_script"` | `entry.type` | `tool.labenv.entry_type` | 항상 `"script"` | JSON 필수 |
| `entry_target` | `str` | `entry.target` | `tool.labenv.entry_target` | 파일명(자동) | JSON/TOML 필수 |
| `cwd_policy` | `"caller"\|"app_root"` | `entry.cwd_policy` | `tool.labenv.cwd_policy` | `tool.labenv.cwd_policy` | 선택 (기본 `"caller"`) |
| `dependencies` | `list[str]` (PEP 508) | `dependencies` | `project.dependencies` | `dependencies` | 권장 |
| `optional_dependencies` | `dict[str, list[str]]` / `list[str]` | `optional_dependencies` | `tool.labenv.optional_dependencies` (또는 `project.optional-dependencies`) | `tool.labenv.optional_dependencies` | 선택 |
| `github_repo` | `str` (`owner/repo`) | `github_repo` | `tool.labenv.github_repo` | `tool.labenv.github_repo` | Tier 3 필수 |
| `healthcheck_args` | `list[str]` | `healthcheck.args` | `tool.labenv.healthcheck_args` | `tool.labenv.healthcheck_args` | Tier 3 필수 |
| `preserve_paths` | `list[str]` | `preserve_paths` | `tool.labenv.preserve_paths` | `tool.labenv.preserve_paths` | 선택 |
| `extension_api_version` | `str` | `extension_api_version` | `tool.labenv.extension_api_version` | `tool.labenv.extension_api_version` | 선택 |
| `env_group` | `str` (kebab-case) | `env_group` | `tool.labenv.env_group` | `tool.labenv.env_group` | 선택 |
| `env_group_key` | `str` | `env_group_key` | `tool.labenv.env_group_key` | `tool.labenv.env_group_key` | 선택 (평문 저장 금지) |

> `optional_dependencies`가 단순 `list[str]`이면 내부적으로 `{"default": [...]}`로 정규화됩니다.  
> 단일 `.py`에 `[tool.labenv]`가 있으면 자동으로 Tier가 승격됩니다(`app_id` -> **Tier 2**, `app_id` + `version` + `github_repo` + `healthcheck_args` -> **Tier 3**).

---

## 2. Env Broker 런타임 환경 변수

| 변수명 | 설명 | 예시 |
| :--- | :--- | :--- |
| `LABENV_MANAGED` | LabEnv 관리 하에 실행됨을 표시 | `1` |
| `LABENV_BROKER_VERSION` | LabEnv 버전 (SemVer) | `0.3.0` |
| `LABENV_APP_ID` | 불변 kebab-case ID | `xas-plotter` |
| `LABENV_ENV_ID` | 바인딩된 가상 환경 ID | `science-py312` |
| `LABENV_APP_ROOT` | 앱 코드 루트(읽기 전용 취급) | `.../apps/xas-plotter/releases/1.4.0` |
| `LABENV_APP_DATA_DIR` | 업데이트 시 보존되는 사용자 데이터 디렉터리 | `.../app_data/xas-plotter` |
| `LABENV_EXTENSION_PATHS` | 활성화된 확장 경로 목록 (`os.pathsep` 구분) | `...` |
| `LABENV_LOG_LEVEL` | 권장 로그 레벨 | `INFO` |
| `PYTHONUTF8` | UTF-8 모드 활성화 (PEP 540) | `1` |
| `PYTHONNOUSERSITE` | 사용자 site-packages 누출 차단 | `1` |

---

## 3. 3단계 체크리스트

### Tier 1 (최소 / 무수정)
- [ ] 단일 `.py` 파일(또는 `__main__.py` / `main.py` 폴더).
- [ ] 다른 PC의 Python 경로를 하드코딩하지 않음(`sys.executable` 사용).
- [ ] 전역 `PATH` / `PYTHONHOME` 변경 및 보호되지 않은 `pip install` 금지.
- [ ] 상대 경로 리소스에 의존하는 기존 스크립트는 `cwd_policy = "app_root"` 선택.
- [ ] UTF-8 인코딩, 성공 시 종료 코드 `0`, 실패 시 `stderr` 출력 및 비0 종료.

### Tier 2 (권장)
- [ ] Tier 1 모든 항목 충족.
- [ ] 불변 kebab-case `app_id` 정의.
- [ ] `labenv.manifest.json`, `pyproject.toml [tool.labenv]` 또는 단일 파일 PEP 723 `[tool.labenv]` 구비.
- [ ] SemVer 2.0.0 `version` 및 Git 태그(`vX.Y.Z`) 일치.
- [ ] `dependencies`와 `optional_dependencies` 분리 선언.
- [ ] 쓰기 데이터는 `LABENV_APP_DATA_DIR`에 격리(기존 경로는 읽기 전용 1회 가져오기).

### Tier 3 (최적)
- [ ] Tier 2 모든 항목 충족.
- [ ] 최상위 서드파티 `import` 이전에 `--labenv-healthcheck`를 처리하여 3초 내 `status`, `app_id`, `version` JSON 반환.
- [ ] `github_repo`, `healthcheck_args` 선언 및 GitHub Release `checksums.txt`(GNU `sha256sum`) 제공.
- [ ] `labenv validate <path> --run-healthcheck --json` 통과(`"ok": true`).

---

## 4. 템플릿 (단일 파일 PEP 723 + 안전한 Healthcheck)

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

`env_group` / `env_group_key`: `grp-<env_group>-<sha256(f"{env_group}\0{env_group_key}")[:8]>` (평문 키 저장 금지).  
`checksums.txt`: `sha256sum xas-plotter-v1.4.0-any.zip > checksums.txt`

# LabEnv

[English](../README.md) | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | 한국어 | [Deutsch](README.de.md) | [Français](README.fr.md)

**[`uv`](https://docs.astral.sh/uv/)를 고속 의존성·환경 엔진으로 사용하는 경량·범용·현대적 통합 Python 가상환경 및 마이크로앱(Micro-App) 거버너**입니다. 연구실 환경을 위해 설계되었으며 Windows를 최우선으로 지원하고 Linux 및 macOS에서도 완벽히 동작합니다.

---

## 핵심 설계 원칙

1. **중앙 집중식 환경 거버넌스 및 물리적 자가 격리**
   - 모든 관리 대상 가상환경은 `<DATA_ROOT>/envs/`에 집중 저장되므로, 마이크로앱 폴더마다 `.venv`를 중복 생성할 필요가 없습니다.
   - LabEnv 자신의 실행 환경(`sys.prefix`, `sys.base_prefix` 또는 공유 `site-packages`)을 관리 대상으로 등록하는 것을 구조적으로 차단하며 `include-system-site-packages = true`도 금지합니다.
2. **어디서나 실행·시스템 무오염 (Env Broker)**
   - 대상 폴더에 `.venv`가 없어도 컴퓨터의 어느 작업 디렉터리에서든 승인된 마이크로앱을 실행할 수 있으며, 기존 단일 파일 Python 스크립트를 코드 수정 없이 바인딩할 수 있습니다.
   - 호스트의 전역 `PATH`나 `PYTHONHOME`을 절대 수정하지 않습니다. 자식 프로세스 실행 시 `PYTHONHOME`, `PYTHONPATH`, `VIRTUAL_ENV`, `CONDA_*`, `PYTHONUSERBASE`를 정리하고 대상 환경의 실행 경로만 자식 프로세스 환경 앞에 추가합니다.
3. **논리적 마이크로앱 바인딩 (불변 kebab-case `app_id`)**
   - SQLite(WAL 모드)는 단일 파일 경로나 해시 대신 불변의 kebab-case `app_id`(예: `xas-plotter`)를 기본 키로 사용합니다. 이름 변경, 업그레이드 또는 폴더 이동 후에도 `relocate`로 바인딩과 데이터를 그대로 유지하며 데이터베이스 수준에서 중복 바인딩을 차단합니다.
4. **3계층 패키지 거버넌스 및 의존성 충돌 하드 차단**
   - **(1) 호스트 전역 Python(읽기 전용)**, **(2) 중앙 가상환경 패키지(`claimed` / `transitive` / `orphan` 구분)**, **(3) 마운트된 마이크로앱 및 확장 기능 요구사항**을 통합 인벤토리로 관리합니다.
   - 설치 또는 의존성 이관 전에 동일 환경 내 모든 소유자(App/Extension/Manual)의 PEP 508 요구사항 합집합을 `uv` dry-run으로 먼저 해석합니다. 충돌 시 소유자 출처를 보고하며 즉시 차단하고, 기존 패키지의 업그레이드/다운그레이드 역시 명시적 승인 없이 조용히 덮어쓰지 않습니다.
5. **GitHub 3계층 제어형 업데이트 (사전 확인 후 실행)**
   - **관리자 본체**, **확장 기능**, **마운트된 마이크로앱** 3계층을 지원하며 `ETag`(`304 Not Modified`), 쿨다운 캐시, `LABENV_GITHUB_TOKEN` 비공개 저장소 인증, 오프라인 우아한 성능 저하(교차 호스트 리디렉션 시 인증 헤더 제거, 로그/DB 내 토큰 누출 제로)를 제공합니다.
   - `버전 확인 -> 변경 내역 검토 및 동의 -> 샌드박스 다운로드 및 checksums.txt(GNU sha256sum) SHA-256 검증 -> Zip/Tar-Slip 방어 -> 의존성 dry-run 사전 점검 -> 최종 승인 -> 순수 포인터 A/B 슬롯 전환(심볼릭 링크/NTFS 정션 미사용) -> Tier 3 헬스체크 및 자동 롤백` 절차를 강제합니다.

---

## 다국어 지원 (i18n)

LabEnv는 추가 런타임 의존성 없이 CLI와 데스크톱 GUI 전반에 완전한 다국어 지원을 내장하며 영어를 기본 폴백 언어로 사용합니다.

- **지원 언어 (7개 언어 + 시스템 자동 감지)**:
  `en` (English), `zh-TW` (繁體中文), `zh-CN` (简体中文), `ja` (日本語), `ko` (한국어), `de` (Deutsch), `fr` (Français)
- **GUI 실시간 전환**: 사이드바의 언어 선택기에서 언제든지 전환할 수 있으며 `settings.json`에 저장됩니다. 모든 뷰, 테이블, 내비게이션, 상태 표시줄 및 대화상자가 즉시 번역됩니다.
- **CLI 및 환경 변수**: `--lang <code>`(예: `labenv --lang ko list`, `labenv-gui --lang ja`) 옵션으로 명령별 언어를 지정하거나 `LABENV_LANG` 환경 변수로 전역 재정의할 수 있습니다. `--json` 출력 키 이름은 모든 언어에서 영어로 고정됩니다.

---

## 설치 및 빠른 시작

### 원클릭 설치 (`install.cmd` / `install.sh`)

MSI, 사전 Python 설치, 관리자 권한이 모두 필요 없습니다. 부트스트랩 스크립트는 시스템을 점검하고, 설치 폴더를 선택하게 하며(Windows는 기본 폴더 선택 창), 필요하면 독립형 `uv`와 관리형 Python 3.12를 내려받고, 격리된 A/B 슬롯을 만들고, 릴리스 wheel을 `checksums.txt`(SHA-256)로 검증하며, 콘솔 창이 뜨지 않는 바로 가기를 선택적으로 만들고, 제거 프로그램을 생성합니다.

```bat
:: Windows (double-click or run in cmd)
installers\install.cmd
```

```bash
# Linux / macOS
bash installers/install.sh
```

[`install.cmd`](../installers/install.cmd) / [`install.sh`](../installers/install.sh)

`LABENV_INSTALL_VERSION`으로 버전을 고정할 수 있습니다. 무인 설치에는 `/Y`(Windows) 또는 `--yes`(POSIX)를, 로컬 wheel로 오프라인 설치하려면 `/WHEEL 파일` 또는 `--wheel 파일`과 `/OFFLINE` 또는 `--offline`을 함께 지정하세요.

### 요구 사항

- Python `3.12+`
- [`uv`](https://docs.astral.sh/uv/) (`PATH` 또는 `<DATA_ROOT>/bin/`에 위치)

### 1. 최소 코어 및 CLI 설치 (Qt 의존성 제로)

```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e .        # Linux / macOS
# Windows: uv pip install --python .venv\Scripts\python.exe -e .
```

### 2. 선택적 데스크톱 GUI 설치 (`PySide6-Essentials`)

```bash
uv pip install --python .venv/bin/python -e ".[gui]"
# Windows: uv pip install --python .venv\Scripts\python.exe -e ".[gui]"
```

### 3. CLI 기본 사용법 (Qt 제로 시작)

```bash
# 중앙 격리 가상환경 생성
labenv env create science-py312 --python 3.12

# 기존 단일 Python 스크립트(Tier 1)를 무수정 바인딩 및 의존성 동기화
labenv bind ./scripts/xas_legacy.py --env science-py312 --app-id xas-plotter --dep "numpy>=1.26,<2.3" --sync

# 아무 작업 디렉터리에서나 실행 (대상 폴더에 .venv 불필요)
labenv run xas-plotter -- --input sample.dat

# 패키지 목록 조회 및 의존성 동기화 dry-run
labenv env packages science-py312
labenv sync science-py312 --dry-run

# GitHub 업데이트 확인 (승인 전까지 쓰기 없음) 및 안전한 롤백
labenv update check app xas-plotter
labenv update rollback app xas-plotter

# 표시 언어 즉시 재정의
labenv --lang ko list
```

### 4. 통합 데스크톱 GUI 실행

```bash
labenv-gui
# 또는 CLI를 통해 지연 로드
labenv ui
```

> **캠퍼스 네트워크 및 비공개 저장소 인증**: 환경 변수 `LABENV_GITHUB_TOKEN`(GitHub Personal Access Token)을 설정하면 GitHub API 호출 한도가 시간당 60회에서 5,000회로 늘어나며 비공개 저장소에도 접근할 수 있습니다. LabEnv는 토큰을 데이터베이스나 로그에 절대 저장하지 않습니다.

---

## 아키텍처 개요

```text
labenv/
├── pyproject.toml                   # 계층화된 의존성 (코어 Qt 제로; PySide6-Essentials는 [gui] extra)
├── INTEGRATION_STANDARD.md          # 연동 마이크로앱 3단계 교정 규격 (Minimum / Recommended / Optimal)
├── docs/                            # 다국어 소개 페이지 (zh-TW, zh-CN, ja, ko, de, fr)
├── installers/                      # 설치 스크립트 (`install.cmd`, `install.sh`)
├── src/labenv/
│   ├── cli.py                       # 고속 Qt 제로 CLI Env Broker (`labenv`)
│   ├── core/                        # 순수 Python 코어 계층 (PySide6 import 엄격 금지)
│   │   ├── paths.py                 # Windows 긴 경로 (\\?\) 및 물리적 자가 격리 가드
│   │   ├── config.py                # settings.json 및 Windows 잠금 재시도 원자적 쓰기
│   │   ├── i18n.py                  # Qt 제로 i18n 엔진 (Windows LCID + POSIX 감지 및 영어 폴백)
│   │   ├── locales/                 # 내장 JSON 로케일 카탈로그 (en, zh-TW, zh-CN, ja, ko, de, fr)
│   │   ├── locks.py                 # OS 권고 잠금 및 슬롯별 ActiveProcessTracker
│   │   ├── registry.py              # SQLite WAL 레지스트리, 중복 방지 및 포인터 A/B 슬롯 전환
│   │   ├── manifest.py              # Tier 1-3 마이크로앱 및 확장 매니페스트 탐색 (PEP 723 지원)
│   │   ├── process_runner.py        # 환경 변수 정화, Windows Job Object / POSIX pgid 프로세스 트리 정리
│   │   ├── uv_engine.py             # uv 래퍼 및 --dry-run JSON diff 파서
│   │   ├── resolver.py              # 3계층 인벤토리, 공동 해석 충돌 차단 및 드리프트 가드
│   │   ├── updater.py               # GitHub 3계층 제어 업데이트, SHA-256, Zip-Slip 및 지연 정리
│   │   ├── broker.py                # 고수준 Env Broker 퍼사드
│   │   ├── scanner.py / doctor.py   # 기존 환경 스캔 / 진단 (`labenv doctor`)
│   │   └── launcher.py / self_update.py / self_update_helper.py  # 표준 라이브러리 전용 런처와 독립 자체 업데이트 도우미
│   └── ui/                          # PySide6-Essentials MVVM 프레젠테이션 계층
│       ├── app.py                   # `labenv-gui` 진입점 및 Qt 6 PassThrough 고DPI 스케일링
│       ├── i18n.py                  # 실시간 재번역을 지원하는 Qt LanguageManager
│       ├── theme/                   # Light/Dark/System 토큰, QSS(CJK 글꼴 폴백) 및 벡터 SVG 아이콘
│       ├── viewmodels/              # QThreadPool 비동기 작업 러너 및 ViewModels
│       ├── widgets/                 # 75ms 스로틀링 및 최대 줄 수 제한 TerminalDrawer
│       └── views/                   # 메인 창(closeEvent 보호), 3개 뷰 및 동의/충돌 대화상자
└── tests/                           # 단위, 오프라인 wheel 실제 uv 통합, i18n 및 오프스크린 GUI 테스트
```

---

## 연동 마이크로앱 개발 (3단계 교정 표준)

기존 연구실 스크립트나 새 도구를 LabEnv에 연결하여 의존성 이관과 제어형 업데이트를 활용하려면 아래 규격서와 체크리스트를 참고하세요.

- **[INTEGRATION_STANDARD.ko.md](INTEGRATION_STANDARD.ko.md)** (Tier 1 무수정 단일 파일 기준, Tier 2 표준 `labenv.manifest.json` 및 `LABENV_APP_DATA_DIR` 격리, Tier 3 `--labenv-healthcheck` 및 `checksums.txt` 모범 사례)

---

## 테스트 실행

```bash
# 개발 및 GUI 테스트 의존성 설치
uv pip install -e ".[gui,dev]"

# 전체 테스트 실행 (헤드리스 Linux에서는 QT_QPA_PLATFORM=offscreen 지정)
QT_QPA_PLATFORM=offscreen pytest -vv
```

---

## 라이선스

이 프로젝트는 **GNU General Public License v3.0 (GPL-3.0)** 라이선스를 따릅니다. 자세한 내용은 [LICENSE](../LICENSE)를 확인하세요.

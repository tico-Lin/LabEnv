# LabEnv

[English](../README.md) | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md) | 日本語 | [한국어](README.ko.md) | [Deutsch](README.de.md) | [Français](README.fr.md)

**軽量・汎用・モダンで統一された UI を備えた Python 仮想環境およびマイクロアプリ管理ツール**です。[`uv`](https://docs.astral.sh/uv/) を高速な依存関係解決・環境エンジンとして採用し、研究室での運用を想定して設計されています（Windows 最優先、Linux／macOS に完全対応）。

---

## コア設計原則

1. **環境の一元管理と物理的自己隔離**
   - 管理対象の仮想環境はすべて `<DATA_ROOT>/envs/` に集約され、各ツールのフォルダごとに `.venv` を重複作成する必要がありません。
   - マネージャ自身の実行環境（`sys.prefix`、`sys.base_prefix`、または共有 `site-packages`）の管理対象化を構造的に禁止し、`include-system-site-packages = true` もブロックします。
2. **どこからでも起動可能・システム非汚染（Env Broker）**
   - 対象フォルダに `.venv` がなくても任意の作業ディレクトリからマイクロアプリを起動でき、既存の単一 Python スクリプトをコード無修正で紐づけられます。
   - ホストのグローバル `PATH` や `PYTHONHOME` を一切汚染しません。子プロセス起動時に `PYTHONHOME`、`PYTHONPATH`、`VIRTUAL_ENV`、`CONDA_*`、`PYTHONUSERBASE` を明示的に除去し、対象環境の実行パスを子プロセス内だけに先頭追加します。
3. **論理マイクロアプリ紐づけ（不変の kebab-case `app_id`）**
   - SQLite（WAL モード）では単一ファイルパスやハッシュではなく、不変の kebab-case `app_id`（例：`xas-plotter`）を主キーとして管理します。リネーム・更新・フォルダ移動後も `relocate` により設定とデータを引き継ぎ、データベース層で重複登録を防止します。
4. **3 層パッケージ管理と依存競合の厳格ブロック**
   - **(1) ホストのグローバル Python（読み取り専用）**、**(2) 集中仮想環境内のパッケージ（`claimed` / `transitive` / `orphan` を区別）**、**(3) 登録済みマイクロアプリ・拡張機能の要求依存**を一元的に棚卸しします。
   - インストールや依存移行の前に、同一環境内の全所有者（App／Extension／Manual）による PEP 508 要求の和集合を `uv` の dry-run で解決します。競合時は所有者情報を明示して即座にブロックし、既存パッケージのバージョン変更（ドリフト）も明示的承認なしには実行しません。
5. **GitHub 3 層制御アップデート（事前確認・承認後実行）**
   - **マネージャ本体**、**拡張機能**、**マイクロアプリ**の 3 層に対応し、`ETag`（`304 Not Modified`）、クールダウンキャッシュ、`LABENV_GITHUB_TOKEN` によるプライベートリポジトリ認証、オフライン時のグレースフルフォールバック（別ホストへのリダイレクト時のトークン除去、ログ／DB への漏洩ゼロ）を備えています。
   - 「バージョン確認 → 変更概要と承認 → サンドボックス取得・`checksums.txt`（GNU `sha256sum` 形式）SHA-256 検証 → Zip/Tar-Slip 対策 → 依存関係 dry-run 事前チェック → 最終承認 → ポインタのみの A/B スロット切替（シンボリックリンク／NTFS ジャンクション不使用）→ Tier 3 ヘルスチェックと自動ロールバック」の厳格なフローを実行します。

---

## 多言語対応（i18n）

LabEnv は外部ランタイム依存ゼロで、CLI とデスクトップ GUI の双方に完全な多言語対応を内蔵しています（英語をフォールバック言語として使用）。

- **対応言語（7 言語 + システム自動検出）**:
  `en` (English)、`zh-TW` (繁體中文)、`zh-CN` (简体中文)、`ja` (日本語)、`ko` (한국어)、`de` (Deutsch)、`fr` (Français)
- **GUI での即時切替**: サイドバーの言語セレクタからいつでも切り替えられ、`settings.json` に永続化されます。全ビュー、テーブル、ナビゲーション、ステータスバー、ダイアログが即座に再翻訳されます。
- **CLI・環境変数**: `--lang <code>`（例：`labenv --lang ja list`、`labenv-gui --lang zh-TW`）でコマンドごとに指定できるほか、`LABENV_LANG` 環境変数でも上書きできます。`--json` 出力のキー名はすべての言語で英語に固定されます。

---

## インストールとクイックスタート

### ワンクリックインストール（`install.cmd` / `install.sh`）

MSI、事前の Python インストール、管理者権限はいずれも不要です。ブートストラップスクリプトは環境を点検し、インストール先を選択させ（Windows ではネイティブのフォルダ選択ダイアログ）、必要に応じて単体の `uv` と管理対象の Python 3.12 を取得し、隔離された A/B スロットを構築し、リリース wheel を `checksums.txt`（SHA-256）で検証し、コンソール窓の出ないショートカットを任意で作成し、アンインストーラーを生成します。

```bat
:: Windows (double-click or run in cmd)
installers\install.cmd
```

```bash
# Linux / macOS
bash installers/install.sh
```

[`install.cmd`](../installers/install.cmd) / [`install.sh`](../installers/install.sh)

`LABENV_INSTALL_VERSION` でバージョンを固定できます。無人インストールには `/Y`（Windows）または `--yes`（POSIX）、ローカル wheel からのオフラインインストールには `/WHEEL ファイル` または `--wheel ファイル` と `/OFFLINE` または `--offline` を指定します。

### 動作要件

- Python `3.12+`
- [`uv`](https://docs.astral.sh/uv/)（`PATH` 上または `<DATA_ROOT>/bin/` に配置）

### 1. 最小コア・CLI インストール（Qt 依存ゼロ）

```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e .        # Linux / macOS
# Windows: uv pip install --python .venv\Scripts\python.exe -e .
```

### 2. オプションのデスクトップ GUI（`PySide6-Essentials`）

```bash
uv pip install --python .venv/bin/python -e ".[gui]"
# Windows: uv pip install --python .venv\Scripts\python.exe -e ".[gui]"
```

### 3. CLI の基本操作（Qt ゼロ起動）

```bash
# 集中管理された隔離仮想環境を作成
labenv env create science-py312 --python 3.12

# 既存の単一 Python スクリプト（Tier 1）を無修正で紐づけ・依存同期
labenv bind ./scripts/xas_legacy.py --env science-py312 --app-id xas-plotter --dep "numpy>=1.26,<2.3" --sync

# 任意の作業ディレクトリから起動（対象フォルダに .venv は不要）
labenv run xas-plotter -- --input sample.dat

# パッケージ棚卸しと依存関係同期のドライラン
labenv env packages science-py312
labenv sync science-py312 --dry-run

# GitHub 更新チェック（承認まで書き込みなし）と安全なロールバック
labenv update check app xas-plotter
labenv update rollback app xas-plotter

# 表示言語を一時的に指定
labenv --lang ja list
```

### 4. 統合デスクトップ GUI の起動

```bash
labenv-gui
# または CLI から遅延ロード
labenv ui
```

> **学内ネットワーク・プライベートリポジトリ認証**: 環境変数 `LABENV_GITHUB_TOKEN`（GitHub Personal Access Token）を設定すると、GitHub API のレート制限が毎時 60 回から 5,000 回に緩和され、プライベートリポジトリにもアクセスできます。トークンがデータベースやログに保存されることはありません。

---

## アーキテクチャ概要

```text
labenv/
├── pyproject.toml                   # 依存階層（コアは Qt ゼロ；PySide6-Essentials は [gui] extra）
├── INTEGRATION_STANDARD.md          # 連携マイクロアプリ 3 段階校正仕様（Minimum / Recommended / Optimal）
├── docs/                            # 多言語紹介ページ（zh-TW, zh-CN, ja, ko, de, fr）
├── installers/                      # インストーラースクリプト（`install.cmd`、`install.sh`）
├── src/labenv/
│   ├── cli.py                       # 高速・Qt ゼロの CLI Env Broker (`labenv`)
│   ├── core/                        # 純 Python コア層（PySide6 の import を厳禁）
│   │   ├── paths.py                 # Windows 長パス (\\?\) と物理的自己隔離ガード
│   │   ├── config.py                # settings.json と Windows ファイルロック再試行アトミック書き込み
│   │   ├── i18n.py                  # Qt ゼロ i18n エンジン（Windows LCID + POSIX 検出・英語フォールバック）
│   │   ├── locales/                 # 同梱 JSON 言語カタログ（en, zh-TW, zh-CN, ja, ko, de, fr）
│   │   ├── locks.py                 # OS アドバイザリロックとスロット単位の ActiveProcessTracker
│   │   ├── registry.py              # SQLite WAL レジストリ、重複防止、ポインタ方式 A/B スロット切替
│   │   ├── manifest.py              # Tier 1-3 マイクロアプリ・拡張マニフェスト検出（PEP 723 対応）
│   │   ├── process_runner.py        # 環境変数サニタイズ、Windows Job Object / POSIX pgid プロセスツリー回収
│   │   ├── uv_engine.py             # uv ラッパーと --dry-run JSON 差分パーサ
│   │   ├── resolver.py              # 3 層棚卸し、統合解決による競合ブロック・ドリフト確認
│   │   ├── updater.py               # GitHub 3 層制御更新、SHA-256、Zip-Slip 対策、遅延削除
│   │   ├── broker.py                # 高水準 Env Broker ファサード
│   │   ├── scanner.py / doctor.py   # 既存環境のスキャン / 診断（`labenv doctor`）
│   │   └── launcher.py / self_update.py / self_update_helper.py  # 標準ライブラリのみのランチャーと独立した自己更新ヘルパー
│   └── ui/                          # PySide6-Essentials MVVM プレゼンテーション層
│       ├── app.py                   # `labenv-gui` エントリポイントと Qt 6 PassThrough 高 DPI 対応
│       ├── i18n.py                  # リアルタイム再翻訳を行う Qt LanguageManager
│       ├── theme/                   # Light/Dark/System トークン、QSS（CJK フォント対応）、SVG アイコン
│       ├── viewmodels/              # QThreadPool 非同期タスク実行と ViewModels
│       ├── widgets/                 # 75ms スロットリング・行数上限付き TerminalDrawer
│       └── views/                   # メインウィンドウ（closeEvent 保護）、3 画面、承認・競合ダイアログ
└── tests/                           # 単体、オフライン wheel 実 uv 統合、i18n、オフスクリーン GUI テスト
```

---

## 連携マイクロアプリ開発（3 段階校正基準）

既存スクリプトや新規ツールを LabEnv にマウントし、依存関係移行や制御付きアップデートを活用するための詳細仕様とチェックリストは以下を参照してください。

- **[INTEGRATION_STANDARD.ja.md](INTEGRATION_STANDARD.ja.md)**（Tier 1 無修正単一ファイル基準、Tier 2 標準化 `labenv.manifest.json`・`LABENV_APP_DATA_DIR` 隔離、Tier 3 `--labenv-healthcheck`・`checksums.txt` ベストプラクティス）

---

## テストの実行

```bash
# 開発および GUI テスト用依存関係をインストール
uv pip install -e ".[gui,dev]"

# 全テストを実行（ヘッドレス Linux 環境では QT_QPA_PLATFORM=offscreen を指定）
QT_QPA_PLATFORM=offscreen pytest -vv
```

---

## ライセンス

本プロジェクトは **GNU General Public License v3.0 (GPL-3.0)** のもとで公開されています。詳細は [LICENSE](../LICENSE) を参照してください。

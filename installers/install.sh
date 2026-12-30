#!/usr/bin/env bash
# LabEnv bootstrap installer (POSIX / Bash). No root, no preinstalled Python required.
#
# Usage: install.sh [--yes] [--dir DIR] [--gui|--cli] [--no-desktop] [--no-path]
#                   [--version X.Y.Z] [--lang CODE] [--wheel FILE] [--offline] [--help]
# Env:   LABENV_INSTALL_VERSION, LABENV_INSTALL_REPO (default tico-Lin/LabEnv),
#        LABENV_INSTALL_WHEEL, LABENV_INSTALL_LANG, LABENV_UV_BIN, LABENV_GITHUB_TOKEN (private repos)
set -euo pipefail

REPO="${LABENV_INSTALL_REPO:-tico-Lin/LabEnv}"
VERSION="${LABENV_INSTALL_VERSION:-}"
WHEEL="${LABENV_INSTALL_WHEEL:-}"
LANG_CODE="${LABENV_INSTALL_LANG:-}"
INSTALL_DIR=""
MODE=""
DESKTOP=""
ADD_PATH=""
ASSUME_YES=0
OFFLINE=0

usage() { sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
  case "$1" in
    --yes|-y) ASSUME_YES=1 ;;
    --dir) INSTALL_DIR="$2"; shift ;;
    --gui) MODE="gui" ;;
    --cli) MODE="cli" ;;
    --no-desktop) DESKTOP="n" ;;
    --desktop) DESKTOP="y" ;;
    --no-path) ADD_PATH="n" ;;
    --path) ADD_PATH="y" ;;
    --version) VERSION="$2"; shift ;;
    --lang) LANG_CODE="$2"; shift ;;
    --wheel) WHEEL="$2"; shift ;;
    --offline) OFFLINE=1 ;;
    --help|-h) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 64 ;;
  esac
  shift
done

say() { printf '%s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

ask() { # ask "prompt" default(y|n|text) -> echoes answer
  local prompt="$1" def="$2" ans=""
  if [ "$ASSUME_YES" -eq 1 ] || [ ! -t 0 ]; then printf '%s' "$def"; return; fi
  read -r -p "$prompt [$def] " ans || true
  printf '%s' "${ans:-$def}"
}

curl_auth() { # curl with optional token; token never printed
  if [ -n "${LABENV_GITHUB_TOKEN:-}" ]; then
    curl -fsSL -H "Authorization: Bearer ${LABENV_GITHUB_TOKEN}" "$@"
  else
    curl -fsSL "$@"
  fi
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

DEFAULT_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/labenv"
[ -n "$INSTALL_DIR" ] || INSTALL_DIR="$DEFAULT_DIR"

# ---------------------------------------------------------------- Step 1
say "== Step 1/4: Inventory =="
have_uv="missing"; UV_BIN=""
if [ -n "${LABENV_UV_BIN:-}" ] && [ -x "${LABENV_UV_BIN}" ]; then UV_BIN="$LABENV_UV_BIN"
elif command -v uv >/dev/null 2>&1; then UV_BIN="$(command -v uv)"
elif [ -x "$INSTALL_DIR/tools/uv/uv" ]; then UV_BIN="$INSTALL_DIR/tools/uv/uv"; fi
[ -n "$UV_BIN" ] && have_uv="found ($UV_BIN)"

have_py="missing"
for cand in python3.13 python3.12 python3; do
  if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3,12) else 1)' 2>/dev/null; then
    have_py="found ($(command -v "$cand"))"; break
  fi
done

have_labenv="not installed"
[ -f "$INSTALL_DIR/manager_active_slot.json" ] && have_labenv="installed at $INSTALL_DIR"

have_net="offline"
if [ "$OFFLINE" -eq 0 ] && curl -fsI --max-time 6 https://github.com >/dev/null 2>&1; then have_net="reachable"; fi
if [ -n "$WHEEL" ]; then have_net="not required (local wheel)"; fi

printf '  %-18s %s\n' "uv:" "$have_uv" "Python 3.12+:" "$have_py (optional; uv fetches its own)" \
  "LabEnv:" "$have_labenv" "Network:" "$have_net"

# ---------------------------------------------------------------- Step 2
say "== Step 2/4: Setup =="
INSTALL_DIR="$(ask "Install directory?" "$INSTALL_DIR")"
case "$INSTALL_DIR" in "~"*) INSTALL_DIR="$HOME${INSTALL_DIR#"~"}" ;; esac
[ -n "$MODE" ] || { a="$(ask "Install GUI (PySide6) too? (y=GUI, n=CLI only)" "y")"; [ "$a" = "n" ] && MODE="cli" || MODE="gui"; }
[ -n "$DESKTOP" ] || { [ "$MODE" = "gui" ] && DESKTOP="$(ask "Create a desktop menu entry?" "y")" || DESKTOP="n"; }
[ -n "$ADD_PATH" ] || ADD_PATH="$(ask "Install 'labenv' command into ~/.local/bin?" "y")"
[ -n "$LANG_CODE" ] || LANG_CODE="$(ask "Initial UI language? (system/en/zh-TW/zh-CN/ja/ko/de/fr)" "system")"
say "  dir=$INSTALL_DIR mode=$MODE desktop=$DESKTOP path=$ADD_PATH lang=$LANG_CODE"

# ---------------------------------------------------------------- Step 3
say "== Step 3/4: Isolated build =="
mkdir -p "$INSTALL_DIR"/{tools/uv,slots,python,launcher,bin,downloads}
if [ "$OFFLINE" -eq 0 ]; then
  export UV_PYTHON_INSTALL_DIR="$INSTALL_DIR/python"
fi
export UV_NO_CONFIG=1
export PYTHONUTF8=1

UV_SEED=""
if [ -z "$UV_BIN" ] && [ -x "$INSTALL_DIR/tools/uv/uv" ]; then
  UV_BIN="$INSTALL_DIR/tools/uv/uv"
fi

if [ -z "$UV_BIN" ]; then
  [ "$OFFLINE" -eq 0 ] || die "uv is missing and offline mode is requested."
  arch="$(uname -m)"
  case "$(uname -s)-$arch" in
    Linux-x86_64) triple="x86_64-unknown-linux-gnu" ;;
    Linux-aarch64|Linux-arm64) triple="aarch64-unknown-linux-gnu" ;;
    Darwin-arm64) triple="aarch64-apple-darwin" ;;
    Darwin-x86_64) triple="x86_64-apple-darwin" ;;
    *) die "Unsupported platform: $(uname -s)-$arch" ;;
  esac
  say "  downloading standalone uv ($triple)"
  tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
  base="https://github.com/astral-sh/uv/releases/latest/download/uv-$triple.tar.gz"
  curl -fsSL "$base" -o "$tmp/uv.tgz"
  curl -fsSL "$base.sha256" -o "$tmp/uv.sha" || die "Failed to download uv checksum file ($base.sha256)."
  want="$(cut -d' ' -f1 "$tmp/uv.sha")"
  [ -n "$want" ] || die "uv checksum file is empty."
  [ "$(sha256_of "$tmp/uv.tgz")" = "$want" ] || die "uv archive checksum mismatch."
  tar -xzf "$tmp/uv.tgz" -C "$tmp"
  cp "$tmp"/uv-*/uv "$INSTALL_DIR/tools/uv/uv"; chmod +x "$INSTALL_DIR/tools/uv/uv"
  UV_BIN="$INSTALL_DIR/tools/uv/uv"
  "$UV_BIN" --version >/dev/null 2>&1 || die "Downloaded uv is not executable."
fi
if [ "$UV_BIN" = "$INSTALL_DIR/tools/uv/uv" ]; then
  UV_SEED="$INSTALL_DIR/tools/uv/uv"
fi

UV_OFF=()
UV_PY_PREF=()
if [ "$OFFLINE" -eq 1 ]; then
  UV_OFF=(--offline)
else
  UV_PY_PREF=(--python-preference only-managed)
fi

SLOT="$INSTALL_DIR/slots/slot_a"
[ ! -d "$SLOT" ] || { say "  replacing existing slot_a"; rm -rf "$SLOT"; }
"$UV_BIN" "${UV_OFF[@]}" venv "${UV_PY_PREF[@]}" --python 3.12 "$SLOT" >/dev/null
say "  slot_a created with managed Python 3.12"

if [ -z "$WHEEL" ]; then
  [ "$OFFLINE" -eq 0 ] || die "No --wheel given and offline mode is requested."
  api="https://api.github.com/repos/$REPO/releases"
  if [ -n "$VERSION" ]; then rel="$(curl_auth "$api/tags/v${VERSION#v}")"; else rel="$(curl_auth "$api/latest")"; fi
  tag="$(printf '%s' "$rel" | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -n1)"
  [ -n "$tag" ] || die "Could not resolve release tag."
  VERSION="${tag#v}"
  dl="https://github.com/$REPO/releases/download/$tag"
  whl_name="labenv-${VERSION}-py3-none-any.whl"
  curl_auth "$dl/$whl_name" -o "$INSTALL_DIR/downloads/$whl_name"
  curl_auth "$dl/checksums.txt" -o "$INSTALL_DIR/downloads/checksums.txt"
  want="$(grep -E "[ *]$whl_name\$" "$INSTALL_DIR/downloads/checksums.txt" | head -n1 | cut -d' ' -f1)"
  [ -n "$want" ] || die "checksums.txt has no entry for $whl_name."
  got="$(sha256_of "$INSTALL_DIR/downloads/$whl_name")"
  [ "$got" = "$want" ] || die "SHA-256 mismatch for $whl_name."
  say "  verified SHA-256 of $whl_name"
  WHEEL="$INSTALL_DIR/downloads/$whl_name"
fi
[ -f "$WHEEL" ] || die "Wheel not found: $WHEEL"
WHEEL="$(cd "$(dirname "$WHEEL")" && pwd)/$(basename "$WHEEL")"

if [ "$MODE" = "gui" ]; then SPEC="${WHEEL}[gui]"; else SPEC="$WHEEL"; fi
"$UV_BIN" "${UV_OFF[@]}" pip install --python "$SLOT/bin/python" "$SPEC" >/dev/null
INSTALLED_VERSION="$("$SLOT/bin/python" -c 'import labenv; print(labenv.__version__)')"
say "  installed LabEnv $INSTALLED_VERSION into slot_a"

LAUNCHER_SRC="$("$SLOT/bin/python" -c 'import labenv.core.launcher as m; print(m.__file__)')"
cp "$LAUNCHER_SRC" "$INSTALL_DIR/launcher/launcher.py"

BASE_PY="$(sed -n 's/^home *= *//p' "$SLOT/pyvenv.cfg" | head -n1)/python3"
[ -x "$BASE_PY" ] || BASE_PY="$SLOT/bin/python"

now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
cat > "$INSTALL_DIR/manager_active_slot.json.tmp" <<EOF
{
  "schema_version": 1,
  "active_slot": "slot_a",
  "active_version": "$INSTALLED_VERSION",
  "previous_slot": null,
  "previous_version": null,
  "updated_at": "$now"
}
EOF
mv -f "$INSTALL_DIR/manager_active_slot.json.tmp" "$INSTALL_DIR/manager_active_slot.json"

if [ -n "$LANG_CODE" ] || [ -n "$UV_SEED" ] || [ -n "${LABENV_INSTALL_REPO:-}" ]; then
  "$SLOT/bin/python" - "$LANG_CODE" "$UV_SEED" "$INSTALL_DIR/settings.json" "${LABENV_INSTALL_REPO:-}" <<'PY' >/dev/null 2>&1 || true
import json, pathlib, sys
from labenv.core.config import Settings
from labenv.core.i18n import SUPPORTED_LOCALES

lang = sys.argv[1].strip()
uv_path = sys.argv[2].strip()
p = pathlib.Path(sys.argv[3])
repo = sys.argv[4].strip() if len(sys.argv) > 4 else ""
raw = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
if not isinstance(raw, dict):
    raw = {}
s = Settings.load(p)
changed = False
if lang and lang != "system" and lang in SUPPORTED_LOCALES:
    cur_lang = raw.get("language")
    if not cur_lang or cur_lang == "system":
        s.language = lang
        changed = True
if uv_path and pathlib.Path(uv_path).is_file():
    cur_uv = raw.get("uv_binary_path")
    if not cur_uv:
        s.uv_binary_path = str(pathlib.Path(uv_path).resolve())
        changed = True
if repo and raw.get("manager_github_repo") != repo:
    s.manager_github_repo = repo
    changed = True
if changed:
    s.save(p)
PY
fi

cat > "$INSTALL_DIR/bin/labenv" <<EOF
#!/usr/bin/env bash
export PYTHONUTF8=1
exec "$BASE_PY" "$INSTALL_DIR/launcher/launcher.py" cli "\$@"
EOF
cat > "$INSTALL_DIR/bin/labenv-gui" <<EOF
#!/usr/bin/env bash
export PYTHONUTF8=1
exec "$BASE_PY" "$INSTALL_DIR/launcher/launcher.py" gui "\$@"
EOF
chmod +x "$INSTALL_DIR/bin/labenv" "$INSTALL_DIR/bin/labenv-gui"

MANIFEST="$INSTALL_DIR/install_manifest.txt"
: > "$MANIFEST"
if [ "$ADD_PATH" = "y" ]; then
  mkdir -p "$HOME/.local/bin"
  ln -sf "$INSTALL_DIR/bin/labenv" "$HOME/.local/bin/labenv"
  echo "$HOME/.local/bin/labenv" >> "$MANIFEST"
  case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) say "  note: add \$HOME/.local/bin to your PATH to use 'labenv'." ;; esac
fi
if [ "$DESKTOP" = "y" ] && [ "$MODE" = "gui" ]; then
  apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  mkdir -p "$apps"
  cat > "$apps/labenv.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LabEnv
Comment=Python virtual environment and micro-app governor
Exec="$BASE_PY" "$INSTALL_DIR/launcher/launcher.py" gui
Terminal=false
Categories=Development;Utility;
EOF
  echo "$apps/labenv.desktop" >> "$MANIFEST"
fi

# ---------------------------------------------------------------- Step 4
say "== Step 4/4: Uninstaller =="
cat > "$INSTALL_DIR/uninstall.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
if pgrep -f "$ROOT/slots" >/dev/null 2>&1; then
  echo "LabEnv appears to be running. Close it and retry." >&2
  exit 1
fi
if [ -f "$ROOT/install_manifest.txt" ]; then
  while IFS= read -r f; do [ -n "$f" ] && rm -f "$f"; done < "$ROOT/install_manifest.txt"
fi
keep="y"
if [ "${1:-}" = "--purge" ]; then keep="n"
elif [ -t 0 ]; then read -r -p "Keep user data (registry.db, managed environments, settings)? [y] " keep || true; keep="${keep:-y}"; fi
if [ "$keep" = "n" ] || [ "$keep" = "N" ]; then
  rm -rf "$ROOT"
  echo "LabEnv and all data removed."
else
  rm -rf "$ROOT/slots" "$ROOT/tools" "$ROOT/launcher" "$ROOT/python" "$ROOT/bin" "$ROOT/downloads" \
         "$ROOT/manager_active_slot.json" "$ROOT/install_manifest.txt"
  echo "LabEnv removed. User data kept in $ROOT"
  rm -f "$ROOT/uninstall.sh"
fi
EOF
chmod +x "$INSTALL_DIR/uninstall.sh"
say "Done. Run: $INSTALL_DIR/bin/labenv --version"

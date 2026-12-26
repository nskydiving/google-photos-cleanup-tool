#!/bin/bash
# Googleフォト整理ツール セットアップスクリプト（macOS / Linux）
# 使い方:
#   bash scripts/setup.sh          導入する（済んだ段階は飛ばす。再実行で続きから進む）
#   bash scripts/setup.sh --check  診断だけを行う（何も変更しない）
# 役割: Python 3.12 を用意し、後半（仮想環境・依存パッケージ・モデル・起動確認）は
#   OS 共通の scripts/setup.py に任せる。
# 結果は最後の SETUP_RESULT 行で示す: SUCCESS / NEEDS_USER_ACTION / FAILED / CHECK_DONE
set -u
cd "$(dirname "$0")/.."

PY312_PKG_URL="https://www.python.org/ftp/python/3.12.10/python-3.12.10-installer.pkg"

CHECK_ONLY=0
[ "${1:-}" = "--check" ] && CHECK_ONLY=1

ok()   { echo "[OK] $1"; }
ng()   { echo "[NG] $1"; }
info() { echo "[..] $1"; }
finish() { echo "SETUP_RESULT: $1"; exit "${2:-0}"; }

find_py312() {
  local c
  for c in python3.12 /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12 /Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12; do
    if "$c" --version 2>/dev/null | grep -q "3\.12"; then echo "$c"; return 0; fi
  done
  if command -v python3 >/dev/null 2>&1 && [ "$(python3 -c 'import sys; print(sys.version_info[:2])' 2>/dev/null)" = "(3, 12)" ]; then echo python3; return 0; fi
  return 1
}
find_brew() {
  if command -v brew >/dev/null 2>&1; then echo brew; return 0; fi
  if [ -x /opt/homebrew/bin/brew ]; then echo /opt/homebrew/bin/brew; return 0; fi
  if [ -x /usr/local/bin/brew ]; then echo /usr/local/bin/brew; return 0; fi
  return 1
}

PY="$(find_py312 || true)"

if [ "$CHECK_ONLY" = "1" ] && [ -z "$PY" ]; then
  # Python が無い場合は setup.py を呼べないため、ここで簡易診断だけ行う
  info "診断を開始します"
  info "OS: $(uname -s)"
  FREE_GB=$(df -k . | awk 'NR==2 {printf "%d", $4/1024/1024}')
  info "空き容量: 約 ${FREE_GB}GB"
  if [ "$FREE_GB" -lt 3 ]; then
    ng "空き容量が不足しています（3GB以上必要）"
    finish "FAILED: disk" 1
  fi
  info "Python 3.12 は未導入です"
  if [ -d .venv ]; then ok "仮想環境: あり"; else info "仮想環境: なし"; fi
  grep -v "^#" scripts/models.txt | grep -v "^$" | while IFS='|' read -r label fname _url _sha _size _tag; do
    label=$(echo "$label" | tr -d ' ')
    fname=$(echo "$fname" | tr -d ' ')
    if [ -f "models/$fname" ]; then echo "[OK] ${label}: あり"; else echo "[..] ${label}: なし"; fi
  done
  finish "CHECK_DONE" 0
fi

# --- Python 3.12 の導入 ---
if [ -z "$PY" ]; then
  BREW="$(find_brew || true)"
  if [ -n "$BREW" ]; then
    info "Homebrew で Python 3.12 を入れます"
    if ! "$BREW" install python@3.12; then
      ng "brew install に失敗しました"
      finish "FAILED: python" 1
    fi
  elif [ "$(uname -s)" = "Darwin" ]; then
    info "Python のインストーラーをダウンロードして開きます"
    if ! curl -sS -L -o /tmp/python312.pkg "$PY312_PKG_URL"; then
      ng "インストーラーのダウンロードに失敗しました"
      finish "FAILED: python" 1
    fi
    open /tmp/python312.pkg
    echo "SETUP_RESULT: NEEDS_USER_ACTION: Python のインストーラーを開きました。ユーザーがウィザードを最後まで進めてから、このスクリプトをもう一度実行してください"
    exit 0
  else
    echo "SETUP_RESULT: NEEDS_USER_ACTION: Python 3.12 が必要です。お使いの OS のパッケージ管理（apt など）で Python 3.12 を入れてから、このスクリプトをもう一度実行してください"
    exit 0
  fi
  PY="$(find_py312 || true)"
  if [ -z "$PY" ]; then
    ng "Python 3.12 を導入できませんでした"
    finish "FAILED: python" 1
  fi
fi

# --- 後半は OS 共通の setup.py へ ---
if [ "$CHECK_ONLY" = "1" ]; then
  exec "$PY" scripts/setup.py --check
else
  exec "$PY" scripts/setup.py
fi

#!/bin/bash
# Googleフォト整理ツール セットアップスクリプト（macOS / Linux）
# 使い方:
#   bash scripts/setup.sh          導入する（済んだ段階は飛ばす。再実行で続きから進む）
#   bash scripts/setup.sh --check  診断だけを行う（何も変更しない）
# 結果は最後の SETUP_RESULT 行で示す: SUCCESS / NEEDS_USER_ACTION / FAILED / CHECK_DONE
# モデルの入手元・照合値の正本は README.md のセットアップ節の表。このファイルの値と一致させること。
set -u
cd "$(dirname "$0")/.."

PY312_PKG_URL="https://www.python.org/ftp/python/3.12.10/python-3.12.10-installer.pkg"
CLIP_URL="https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/vision_model_quantized.onnx"
CLIP_FILE="models/clip-vit-b32-vision-quantized.onnx"
CLIP_SHA="583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299"
CLIP_SIZE=89117001
YUNET_URL="https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
YUNET_FILE="models/face_detection_yunet_2023mar.onnx"
YUNET_SHA="8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
YUNET_SIZE=232589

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

# --- 診断 ---
info "診断を開始します"
info "OS: $(uname -s)"
FREE_GB=$(df -k . | awk 'NR==2 {printf "%d", $4/1024/1024}')
info "空き容量: 約 ${FREE_GB}GB"
if [ "$FREE_GB" -lt 3 ]; then
  ng "空き容量が不足しています（3GB以上必要）"
  finish "FAILED: disk" 1
fi
PY="$(find_py312 || true)"
if [ -n "$PY" ]; then ok "Python 3.12: $($PY --version 2>&1)"; else info "Python 3.12 は未導入です"; fi
if curl -s --max-time 5 http://127.0.0.1:8765/api/runs >/dev/null 2>&1; then
  info "サーバーは既に起動しています（http://127.0.0.1:8765/）"
fi

if [ "$CHECK_ONLY" = "1" ]; then
  if [ -d .venv ]; then ok "仮想環境: あり"; else info "仮想環境: なし"; fi
  if [ -f "$CLIP_FILE" ]; then ok "CLIPモデル: あり"; else info "CLIPモデル: なし"; fi
  if [ -f "$YUNET_FILE" ]; then ok "顔検出モデル: あり"; else info "顔検出モデル: なし"; fi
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
ok "Python: $($PY --version 2>&1)"

# --- 仮想環境 ---
if [ -x .venv/bin/python ]; then
  ok "仮想環境: 既にあります"
else
  info "仮想環境を作ります"
  if ! "$PY" -m venv .venv; then
    ng "仮想環境の作成に失敗しました"
    finish "FAILED: venv" 1
  fi
  ok "仮想環境を作成しました"
fi

# --- 依存パッケージ ---
info "依存パッケージを入れます（数分かかることがあります）"
if ! .venv/bin/python -m pip install --quiet --upgrade pip; then
  ng "pip の更新に失敗しました"
  finish "FAILED: pip" 1
fi
if ! .venv/bin/python -m pip install -r requirements.txt; then
  ng "依存パッケージの導入に失敗しました"
  finish "FAILED: pip" 1
fi
ok "依存パッケージを入れました"

# --- モデル ---
mkdir -p models
fetch_model() { # url file sha size label
  if [ -f "$2" ] && [ "$(shasum -a 256 "$2" | awk '{print $1}')" = "$3" ]; then
    ok "$5: 既にあります（照合済み）"
    return 0
  fi
  info "$5 をダウンロードします"
  curl -sS -L -o "$2.tmp" "$1" || return 1
  SIZE=$(stat -f%z "$2.tmp" 2>/dev/null || stat -c%s "$2.tmp" 2>/dev/null)
  [ "$SIZE" = "$4" ] || return 1
  [ "$(shasum -a 256 "$2.tmp" | awk '{print $1}')" = "$3" ] || return 1
  mv "$2.tmp" "$2"
  ok "$5 を配置しました"
}
if ! fetch_model "$CLIP_URL" "$CLIP_FILE" "$CLIP_SHA" "$CLIP_SIZE" "CLIPモデル"; then
  ng "CLIPモデルの取得・照合に失敗しました"
  finish "FAILED: model-clip" 1
fi
if ! fetch_model "$YUNET_URL" "$YUNET_FILE" "$YUNET_SHA" "$YUNET_SIZE" "顔検出モデル"; then
  ng "顔検出モデルの取得・照合に失敗しました"
  finish "FAILED: model-yunet" 1
fi

# --- 起動確認 ---
if curl -s --max-time 5 http://127.0.0.1:8765/api/runs >/dev/null 2>&1; then
  ok "サーバーは起動中です"
else
  info "サーバーを起動して確認します"
  nohup .venv/bin/python app/server.py > /tmp/gp-setup-server.log 2>&1 &
  SRV_PID=$!
  STARTED=0
  for i in $(seq 1 30); do
    if curl -s --max-time 2 http://127.0.0.1:8765/api/runs >/dev/null 2>&1; then STARTED=1; break; fi
    sleep 1
  done
  kill $SRV_PID 2>/dev/null
  if [ "$STARTED" = "1" ]; then
    ok "サーバーの起動を確認しました"
  else
    ng "サーバーが起動しませんでした（/tmp/gp-setup-server.log を確認してください）"
    finish "FAILED: server" 1
  fi
fi

echo "導入が完了しました。起動は app/run.sh（または start.command）からできます: http://127.0.0.1:8765/"
finish "SUCCESS" 0

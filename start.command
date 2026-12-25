#!/bin/bash
# Googleフォト整理ツール 起動用（Mac）
# ダブルクリックでサーバーを起動し、ブラウザで画面を開く。
# 初回だけ、右クリック→「開く」が必要な場合がある（開発元を確認できない旨の警告が出るため）。
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  echo "まだセットアップが終わっていません。"
  echo "Muse に「Googleフォトを整理したい」と頼んで、セットアップをしてもらってください。"
  echo ""
  echo "キーを押すと閉じます"
  read -n 1 -s
  exit 1
fi

if curl -s --max-time 3 http://127.0.0.1:8765/api/runs >/dev/null 2>&1; then
  echo "サーバーは既に起動しています。画面を開きます。"
else
  echo "サーバーを起動します..."
  nohup .venv/bin/python app/server.py > app/server.log 2>&1 &
  for i in $(seq 1 30); do
    if curl -s --max-time 2 http://127.0.0.1:8765/api/runs >/dev/null 2>&1; then break; fi
    sleep 1
  done
fi

if curl -s --max-time 3 http://127.0.0.1:8765/api/runs >/dev/null 2>&1; then
  open http://127.0.0.1:8765/
  echo "画面を開きました。このウィンドウは閉じて大丈夫です。"
  echo "（サーバーは動き続けます。PCを再起動したら、もう一度このファイルをダブルクリックしてください）"
else
  echo "サーバーが起動しませんでした。Muse に相談してください。"
  echo ""
  echo "キーを押すと閉じます"
  read -n 1 -s
  exit 1
fi

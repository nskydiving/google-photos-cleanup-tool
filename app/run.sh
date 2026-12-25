#!/bin/bash
# Googleフォト整理ツール起動（Mac / ローカル）
cd "$(dirname "$0")/.." || exit 1
exec .venv/bin/python app/server.py --open

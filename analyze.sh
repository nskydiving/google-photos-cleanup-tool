#!/bin/bash
# Googleフォト整理 解析CLI ラッパー（venv の python で analyze.py を実行）
exec "$(dirname "$0")/.venv/bin/python" "$(dirname "$0")/analyze.py" "$@"

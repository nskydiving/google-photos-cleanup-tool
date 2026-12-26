#!/usr/bin/env python3
"""AI向け運用ヘルパー: 実行（ラン）の一覧と、承認済み削除リストの所在を返す。

チャットで「◯◯の削除を実行して」と指示されたときに、AIアシスタントが最初に実行する想定。
Mac 上で使う（app.db はツールフォルダ直下）。

使い方:
  python3 ai_ops.py list                 # 全ランの状態
  python3 ai_ops.py pending              # 承認済み・未実行のリスト（実行待ち）
  python3 ai_ops.py show <run_id>        # 1ランの詳細（書き出しファイル等）
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys

# 出力の文字コードを UTF-8 にそろえる（Windows の地域設定によっては日本語を出力できないため）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("GPT_APP_DB") or os.path.join(HERE, "app.db")


def rows():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con.execute("SELECT * FROM runs ORDER BY created_at").fetchall()


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    rs = rows()
    if cmd == "list":
        for r in rs:
            s = json.loads(r["summary"] or "{}")
            print(f"{r['id']}  label={r['label']}  status={r['status']}  photos={s.get('photos', '-')}  groups={s.get('groups', '-')}  savings_kb={s.get('savings_kb', '-')}")
        if not rs:
            print("ランはありません")
        return 0
    if cmd == "pending":
        todo = [r for r in rs if r["status"] == "approved"]
        for r in todo:
            print(f"{r['id']}  label={r['label']}  export={r['export_file']}  approved_at={r['approved_at']}  selections_hash={r['selections_hash']}")
        if not todo:
            print("承認済み・未実行のリストはありません")
        return 0
    if cmd == "show" and len(sys.argv) > 2:
        for r in rs:
            if r["id"] == sys.argv[2]:
                print(json.dumps(dict(r), ensure_ascii=False, indent=1))
                return 0
        print("見つかりません")
        return 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())

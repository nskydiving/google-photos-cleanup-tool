#!/usr/bin/env python3
"""削除リスト実行支援: 検証・作業指示の生成・結果記録。

AIアシスタントがブラウザで削除を実行する前後に使う。実際の削除操作はしない。

使い方:
  python3 execute_delete_list.py check <delete-list.json> [--result <delete-result.json>]
  python3 execute_delete_list.py record <delete-list.json> <delete-result.json> --id 3 --status done [--note "..."]
  python3 execute_delete_list.py summary <delete-list.json> <delete-result.json>
  python3 execute_delete_list.py brief <delete-list.json> [--result <delete-result.json>]

安全規約（check が強制）:
  - format が google-photos-delete-list で、approved_at があり、superseded でないこと
  - export_id / run_id / summary があり、全アイテムの action が trash であること
  - リスト全体で、削除対象のファイル名がどれかの keep_filenames に一致したら全体停止（エラー終了）
  - item_id / id の重複がないこと
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime


# 出力の文字コードを UTF-8 にそろえる（Windows の地域設定によっては日本語を出力できないため）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

def load(path: str) -> dict:
    return json.load(open(path, encoding="utf-8"))


def validate(dl: dict) -> list[str]:
    errs = []
    if dl.get("format") != "google-photos-delete-list":
        errs.append("format が google-photos-delete-list ではありません")
    if dl.get("superseded"):
        errs.append("このリストは superseded（承認後に選択が変更された）ため実行不可")
    if not dl.get("approved_at"):
        errs.append("approved_at がありません（未承認リストは実行不可）")
    if not dl.get("export_id"):
        errs.append("export_id がありません")
    if not dl.get("run_id"):
        errs.append("run_id がありません")
    if not isinstance(dl.get("summary"), dict):
        errs.append("summary がありません")
    summary = dl.get("summary")
    if isinstance(summary, dict):
        items = dl.get("items", [])
        if summary.get("items") is not None and summary.get("items") != len(items):
            errs.append("summary.items がアイテム件数と一致しません（リストが壊れている可能性）")
        if summary.get("total_size_kb") is not None and all("size_kb" in i for i in items):
            total = sum(i["size_kb"] for i in items)
            if abs(summary["total_size_kb"] - total) > max(1.0, 0.1 * len(items)):
                errs.append("summary.total_size_kb がアイテム合計と一致しません（リストが壊れている可能性）")
        by_reason = summary.get("by_reason")
        if isinstance(by_reason, dict) and by_reason and sum(by_reason.values()) != len(items):
            errs.append("summary.by_reason の合計がアイテム件数と一致しません")
    bad_action = [i.get("id") for i in dl.get("items", []) if i.get("action") != "trash"]
    if bad_action:
        errs.append(f"action が trash でないアイテムがあります（実行不可）: id {bad_action}")
    ids = [i["id"] for i in dl.get("items", [])]
    if len(ids) != len(set(ids)):
        errs.append("id が重複しています")
    item_ids = [i["item_id"] for i in dl.get("items", [])]
    if len(item_ids) != len(set(item_ids)):
        errs.append("item_id が重複しています")
    keeps = set()
    for i in dl.get("items", []):
        keeps.update(i.get("keep_filenames") or [])
    clash = [i for i in dl.get("items", []) if i["filename"] in keeps]
    if clash:
        errs.append(f"削除対象が keep_filenames と一致しています（全体停止）: {[c['filename'] for c in clash]}")
    return errs


def load_result(path: str | None) -> dict:
    if path:
        try:
            return load(path)
        except FileNotFoundError:
            pass
    return {"results": {}}


def result_status_by_item(dl: dict, res: dict) -> dict:
    """item id -> result entry.

    Result files may be keyed by the list id (record subcommand) or by
    item_id (app-side execution records). The two id spaces overlap, so a
    per-item fallback can attribute one item's result to another item;
    instead, pick the single convention that matches more of the file's
    keys (ties go to the list id, the convention record writes).
    """
    results = res.get("results", {})
    items = dl.get("items", [])
    by_list_id = {str(i["id"]): i["id"] for i in items}
    by_item_id = {str(i["item_id"]): i["id"] for i in items}
    score_list = sum(1 for k in results if k in by_list_id)
    score_item = sum(1 for k in results if k in by_item_id)
    table = by_item_id if score_item > score_list else by_list_id
    return {table[k]: r for k, r in results.items() if k in table}


def cmd_check(args) -> int:
    dl = load(args.list)
    errs = validate(dl)
    if errs:
        for e in errs:
            print("NG:", e)
        return 1
    res = load_result(args.result)
    by_item = result_status_by_item(dl, res)
    done = {i for i, r in by_item.items() if r.get("status") == "done"}
    remaining = [i for i in dl["items"] if i["id"] not in done]
    print(f"OK: export {dl['export_id']} / run {dl['run_id']} / approved {dl['approved_at']}")
    print(f"全{len(dl['items'])}件（{dl['summary']['total_size_kb']} KB） 理由別: {dl['summary']['by_reason']}")
    print(f"実行済み {len(done)} 件 / 残り {len(remaining)} 件")
    by_date = Counter((i.get("date") or "日付なし") for i in remaining)
    for d, n in sorted(by_date.items()):
        print(f"  {d}: {n}件")
    return 0


def _fmt_size_dims(entry: dict) -> str:
    parts = []
    if entry.get("size_kb") is not None:
        parts.append(f"{entry['size_kb']} KB")
    if entry.get("width") and entry.get("height"):
        parts.append(f"{entry['width']}x{entry['height']}")
    return " / ".join(parts)


def _strategy_lines(item: dict) -> list:
    loc = item.get("locator") or {}
    lines = []
    if item.get("datetime"):
        label = loc.get("date_label") or item.get("date") or item["datetime"]
        lines.append(f"{label} へタイムラインで移動し、その日の並びから探す（ファイル名検索は補助）")
    album = loc.get("album")
    if album and not re.fullmatch(r"src\d+", album):
        lines.append(f"アルバム「{album}」の中も探す（アルバムの日付はイベント開始日で、写真の日付より1〜2日早いことがある）")
    if loc.get("anchor_datetime"):
        lines.append(f"目印の日時 {loc['anchor_datetime']} の前後にグループの写真が並ぶ。まずその日時へ移動する")
    if not item.get("datetime") and loc.get("batch"):
        lines.append(f"ダウンロードしたまとまり「{loc['batch']}」の並びから探す（日時のない写真は、ダウンロードしたまとまりの近くに並んでいることがある）")
    group = loc.get("group_filenames") or []
    if len(group) > 1:
        lines.append("同じグループの写真（" + "、".join(group) + "）が近くに並ぶ。どれか見つかれば周囲を探す")
    if not lines:
        lines.append("日付・アルバム・目印・取得した時期の手がかりがない。ファイル名と寸法・容量で探し、特定できなければスキップにする")
    return lines


def _item_lines(item: dict) -> list:
    head = f"- id {item['id']}: {item['filename']}"
    meta = []
    if item.get("datetime"):
        meta.append(item["datetime"])
    sd = _fmt_size_dims(item)
    if sd:
        meta.append(sd)
    if item.get("reason"):
        meta.append(item["reason"])
    if meta:
        head += " / " + " / ".join(meta)
    lines = [head]
    for s in _strategy_lines(item):
        lines.append(f"  探し方: {s}")
    keeps = item.get("keeps") or []
    if keeps:
        for k in keeps:
            kd = _fmt_size_dims(k)
            lines.append(f"  残す: {k['filename']}" + (f"（{kd}）" if kd else ""))
    elif item.get("keep_filenames"):
        for name in item["keep_filenames"]:
            lines.append(f"  残す: {name}")
    else:
        lines.append("  残す: なし（グループの写真は全て削除対象）")
    return lines


def render_brief(dl: dict, res: dict | None = None) -> str:
    """ブラウザ作業用の指示文を削除リストから生成する（保存はしない）。

    写真ごとに探し方（タイムライン／アルバム／目印の日時／ダウンロードしたまとまり）を
    出し分け、同日の対象は塊で示す。結果ファイルが渡されたら
    done のアイテムは除く（再開用）。
    """
    items = dl.get("items", [])
    done = set()
    if res:
        by_item = result_status_by_item(dl, res)
        done = {i for i, r in by_item.items() if r.get("status") == "done"}
    todo = [i for i in items if i["id"] not in done]
    total_kb = dl.get("summary", {}).get("total_size_kb")
    todo_kb = round(sum(i.get("size_kb") or 0 for i in todo), 1)
    out = ["# 削除作業指示（brief で自動生成。その場で使うもので、ファイルとして保存しない）"]
    out.append(f"リスト: {dl.get('export_id')} / ラン: {dl.get('run_id')}")
    head = f"対象: 全{len(items)}件"
    if total_kb is not None:
        head += f"（{total_kb} KB）"
    out.append(head + f" / 未完了 {len(todo)}件（{todo_kb} KB）")
    out.append("")
    out.append("## 安全ルール")
    for rule in [
        "対象アカウントでログインしていることを、最初にアカウント表示で確認する。別アカウントなら作業を止めて報告する",
        "「残す:」の写真とファイル名が一致する写真は絶対に消さない。一致に気づいたら全体を止めて報告する",
        "特定できない写真は推測で消さず、スキップとして報告する",
        "共有写真（他の人が所有・追加した写真）は消さない。「ビューから削除」もしない",
        "ゴミ箱は空にしない。動画は開かない・再生しない",
        "検索で「結果なし」が連続3件以上続いたら検索の不調とみなす。その間に特定できなかったものは未確認として、最後にもう一度確認する",
        "照合はファイル名・日時・容量・寸法で行う（容量の表示は丸められるため数%の差はある）",
    ]:
        out.append(f"- {rule}")
    dated = {}
    for i in todo:
        if i.get("date"):
            dated.setdefault(i["date"], []).append(i)
    for date in sorted(dated):
        group = dated[date]
        out.append("")
        out.append(f"## {date}（{len(group)}件）")
        if len(group) >= 2:
            out.append("この日の対象が全件そろって同じ秒数ずれて見つかった場合は、写真群全体の時刻ずれとして扱ってよい（ファイル名と寸法が全件一致すること）")
        for i in group:
            out.extend(_item_lines(i))
    nodate = [i for i in todo if not i.get("date")]
    if nodate:
        out.append("")
        out.append(f"## 日付なし（{len(nodate)}件）")
        for i in nodate:
            out.extend(_item_lines(i))
    out.append("")
    out.append("## 終わったら")
    out.append("- 結果は1件ごとに record で記録する")
    out.append("- 日付の塊ごとに、その塊の残す写真が残っていることを確認する")
    out.append("- スキップ・失敗があれば理由を残す。再挑戦が決着するまで実行済みにしない")
    return "\n".join(out) + "\n"


def cmd_brief(args) -> int:
    dl = load(args.list)
    errs = validate(dl)
    if errs:
        for e in errs:
            print("NG:", e)
        return 1
    res = load_result(args.result) if args.result else None
    print(render_brief(dl, res), end="")
    return 0


def cmd_record(args) -> int:
    dl = load(args.list)
    errs = validate(dl)
    if errs:
        for e in errs:
            print("NG:", e)
        return 1
    if not any(i["id"] == args.id for i in dl["items"]):
        print(f"NG: id {args.id} はリストにありません")
        return 1
    res = load_result(args.result)
    res.setdefault("results", {})[str(args.id)] = {
        "status": args.status, "note": args.note or "", "at": datetime.now().isoformat(timespec="seconds"),
    }
    res["export_id"] = dl["export_id"]
    res["run_id"] = dl["run_id"]
    res["updated_at"] = datetime.now().isoformat(timespec="seconds")
    json.dump(res, open(args.result, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"記録: id {args.id} -> {args.status}")
    return 0


def cmd_summary(args) -> int:
    dl = load(args.list)
    res = load_result(args.result)
    by_item = result_status_by_item(dl, res)
    c = Counter(r.get("status") for r in by_item.values())
    remaining = len(dl["items"]) - c.get("done", 0)
    print(f"全{len(dl['items'])}件: done {c.get('done', 0)} / failed {c.get('failed', 0)} / skipped {c.get('skipped', 0)} / 未処理 {remaining - c.get('failed', 0) - c.get('skipped', 0)}")
    for i in dl["items"]:
        r = by_item.get(i["id"])
        if r and r.get("status") != "done":
            print(f"  id {i['id']} {r.get('status')}: {i['filename']} {r.get('note', '')}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check")
    p.add_argument("list")
    p.add_argument("--result")
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("record")
    p.add_argument("list")
    p.add_argument("result")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--status", choices=["done", "failed", "skipped"], required=True)
    p.add_argument("--note")
    p.set_defaults(fn=cmd_record)
    p = sub.add_parser("summary")
    p.add_argument("list")
    p.add_argument("result")
    p.set_defaults(fn=cmd_summary)
    p = sub.add_parser("brief")
    p.add_argument("list")
    p.add_argument("--result")
    p.set_defaults(fn=cmd_brief)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())

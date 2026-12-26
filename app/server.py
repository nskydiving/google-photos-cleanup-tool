#!/usr/bin/env python3
"""Googleフォト整理ツール ローカルアプリ サーバ

127.0.0.1 のみで待ち受ける（認証は持たない）。
役割: 実行管理（解析CLIのサブプロセス実行）→ 選択の差分保存 → 削除リスト書き出し（スナップショット）→ 承認。
削除の実行はしない（AIがブラウザ自動化で行う）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import webbrowser
import zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

APP_DIR = os.path.dirname(os.path.abspath(__file__))

UPLOAD_DIR = os.path.join(APP_DIR, "uploads")


def safe_upload_rel(relpath: str) -> str | None:
    """アップロードされた相対パスを検証し、安全な相対パス（OS形式）を返す。
    親ディレクトリへの遡りや絶対パスは None（不正）。"""
    parts = [p for p in (relpath or "").replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    return os.path.join(*parts)
TOOL_ROOT = os.path.dirname(APP_DIR)
STATIC_DIR = os.path.join(APP_DIR, "static")
RUNS_DIR = os.environ.get("GPT_RUNS_DIR") or os.path.join(APP_DIR, "runs")
DB_PATH = os.environ.get("GPT_APP_DB") or os.path.join(TOOL_ROOT, "app.db")
FEATURES_DB = os.environ.get("GPT_FEATURES_DB") or os.path.join(TOOL_ROOT, "features.db")
ANALYZE_PY = os.path.join(TOOL_ROOT, "analyze.py")
def _venv_python() -> str:
    # 解析の実行に使う Python。仮想環境があればそれを使い、無ければサーバー自身の実行環境を使う
    for cand in (
        os.path.join(TOOL_ROOT, ".venv", "Scripts", "python.exe"),
        os.path.join(TOOL_ROOT, ".venv", "bin", "python"),
    ):
        if os.path.isfile(cand):
            return cand
    return sys.executable


VENV_PY = _venv_python()
PORT = int(os.environ.get("GPT_PORT") or "8765")

os.makedirs(RUNS_DIR, exist_ok=True)

_db_lock = threading.Lock()
_analysis_lock = threading.Lock()
_running: dict = {"run_id": None, "proc": None}


def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA journal_mode=WAL")
    con.row_factory = sqlite3.Row
    return con


def db_init() -> None:
    with db() as con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, label TEXT, input_desc TEXT, options TEXT,
                status TEXT, created_at TEXT, candidates_path TEXT,
                exported_at TEXT, approved_at TEXT, export_id TEXT, export_file TEXT,
                selections_hash TEXT, summary TEXT
            );
            CREATE TABLE IF NOT EXISTS selections (
                run_id TEXT, group_id TEXT, item_id INTEGER, action TEXT, updated_at TEXT,
                PRIMARY KEY (run_id, group_id, item_id)
            );
            CREATE TABLE IF NOT EXISTS group_reviews (
                run_id TEXT, group_id TEXT, reviewed INTEGER, updated_at TEXT,
                PRIMARY KEY (run_id, group_id)
            );
            CREATE TABLE IF NOT EXISTS blur_decisions (
                run_id TEXT, item_id INTEGER, action TEXT, updated_at TEXT,
                PRIMARY KEY (run_id, item_id)
            );
            CREATE TABLE IF NOT EXISTS moment_decisions (
                run_id TEXT, cluster_idx INTEGER, adopted INTEGER, group_id TEXT, updated_at TEXT,
                PRIMARY KEY (run_id, cluster_idx)
            );
            CREATE TABLE IF NOT EXISTS context_decisions (
                run_id TEXT, cluster_idx INTEGER, adopted INTEGER, group_id TEXT, updated_at TEXT,
                PRIMARY KEY (run_id, cluster_idx)
            );
            """
        )


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def slugify(text: str) -> str:
    """ラベルを実行IDやグループIDに使える形へ正規化する。"""
    return re.sub(r"[^A-Za-z0-9_-]+", "-", text or "").strip("-")


def read_json_file(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def write_json_file(path: str, obj) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def executed_actual_kb(run) -> float | None:
    """実行済みランの実際に空いた容量（KB）を、削除リストと実行結果から算出する。
    実行結果で done になった項目の容量だけを合計する。実行結果ファイルが
    ない場合は、承認された削除リストの合計を返す。算出できなければ None。"""
    fp = run["export_file"]
    if not fp or not os.path.isfile(fp):
        return None
    dl = read_json_file(fp)
    if not dl:
        return None
    result = read_json_file(os.path.join(run_dir(run["id"]), "delete-result.json"))
    if not result:
        total = (dl.get("summary") or {}).get("total_size_kb")
        return float(total) if total is not None else None
    results = result.get("results") or {}
    total = 0.0
    for it in dl.get("items") or []:
        # 実行結果のキーは、記録した時期によりリスト内の連番（id）と
        # 写真の item_id のどちらかになっているため、両方を確認する
        r = results.get(str(it.get("id"))) or results.get(str(it.get("item_id"))) or {}
        if r.get("status") == "done":
            total += float(it.get("size_kb") or 0)
    return round(total, 1)


def run_dir(run_id: str) -> str:
    return os.path.join(RUNS_DIR, run_id)


def load_candidates(run: sqlite3.Row) -> dict | None:
    p = run["candidates_path"]
    if p and os.path.isfile(p):
        return read_json_file(p)
    return None


def batch_by_prefix(run) -> dict:
    """入力ごとの batch（ダウンロードした時期・まとまり "2026-12" 等）を、原画ルートの prefix へ対応付ける。
    日付のない写真を Googleフォト上で探すときの手がかり（どのまとまりとして取得したか）。"""
    try:
        desc = json.loads(run["input_desc"] or "{}")
    except Exception:
        return {}
    if isinstance(desc, list):
        inputs, roots = desc, []
    else:
        inputs = desc.get("inputs") or []
        roots = desc.get("originals_roots") or []
    out = {}
    for i, inp in enumerate(inputs):
        b = (inp or {}).get("batch")
        if b and i < len(roots):
            out[roots[i]["prefix"]] = b
    return out


def locator_info(run, cand: dict) -> dict:
    """item_id → 削除実行の手がかり（batch・寸法・日時の出所・サムネイル名）の対応を
    1か所で作る。画面表示（enrich_candidates）と削除リスト（build_delete_list）が
    共通で使い、手がかりが食い違わないようにする。"""
    bmap = batch_by_prefix(run)
    info = {}
    for i in cand.get("items", []):
        prefix = (i.get("rel_path") or "").split("/", 1)[0]
        # 入力内での親フォルダ名（Takeout ではアルバム名になる）を手がかりにする。
        # 入力起点の直下（親フォルダが srcN そのもの）と、ZIP 直下のファイル
        # （親が ZIP 名で末尾 "!"）は、手がかりにならないため対象外。
        parts = [p for p in (i.get("rel_path") or "").split("/") if p]
        folder = parts[-2] if len(parts) >= 3 else None
        if folder and folder.endswith("!"):
            folder = None
        info[i["item_id"]] = {
            "batch": bmap.get(prefix),
            "album": folder,
            "width": i.get("width"),
            "height": i.get("height"),
            "datetime_source": i.get("datetime_source"),
            "thumb": i.get("thumb"),
        }
    return info


def enrich_candidates(run, cand: dict) -> dict:
    """候補データの各写真に、削除実行の手がかり（batch・寸法・日時の出所）を補う。
    batch は入力（ダウンロードした時期・まとまり）から、寸法と出所は items の完全な情報から引く。"""
    if not cand:
        return cand
    info = locator_info(run, cand)

    def enrich(m: dict) -> None:
        src = info.get(m.get("item_id"), {})
        if src.get("batch"):
            m["batch"] = src["batch"]
        for k in ("width", "height", "datetime_source"):
            if src.get(k) is not None:
                m[k] = src[k]

    for i in cand.get("items", []):
        enrich(i)
    for coll in ("groups", "same_moment_groups", "context_groups"):
        for g in cand.get(coll, []):
            for m in g.get("members", []):
                enrich(m)
    for b in cand.get("blurry", []):
        enrich(b)
    return cand


def _member_actions(members, gid, sels, default_fn) -> dict:
    """メンバーごとの実効 action を作る。source は「推奨（既定）と実際に違う
    選択のときだけ user」。一括操作で状態が変わらずに記録されただけのものは
    既定扱いにする。"""
    actions = {}
    for m in members:
        default_action = default_fn(m)
        act = sels.get((gid, m["item_id"]))
        if act is None:
            actions[m["item_id"]] = {"action": default_action, "source": "default"}
        else:
            actions[m["item_id"]] = {"action": act, "source": "user" if act != default_action else "default"}
    return actions


def effective_state(run: sqlite3.Row, cand: dict) -> dict:
    """既定値＋差分から、グループごとの実効 keep/delete と確認済み状態を計算する。"""
    with db() as con:
        sels = {
            (r["group_id"], r["item_id"]): r["action"]
            for r in con.execute("SELECT * FROM selections WHERE run_id=?", (run["id"],))
        }
        revs = {
            r["group_id"]: bool(r["reviewed"])
            for r in con.execute("SELECT * FROM group_reviews WHERE run_id=?", (run["id"],))
        }
        blurs = {
            r["item_id"]: r["action"]
            for r in con.execute("SELECT * FROM blur_decisions WHERE run_id=?", (run["id"],))
        }
        moms = {
            r["cluster_idx"]: r
            for r in con.execute("SELECT * FROM moment_decisions WHERE run_id=?", (run["id"],))
        }
        ctxs = {
            r["cluster_idx"]: r
            for r in con.execute("SELECT * FROM context_decisions WHERE run_id=?", (run["id"],))
        }
    groups = []
    for g in cand.get("groups", []):
        default_all_keep = bool(g.get("people_warning") or g.get("sequence_run"))
        keep_id = g.get("keep_item_id")
        actions = _member_actions(
            g["members"], g["group_id"], sels,
            lambda m: "keep" if (default_all_keep or m["item_id"] == keep_id) else "delete",
        )
        groups.append({"group_id": g["group_id"], "actions": actions, "reviewed": revs.get(g["group_id"], False)})
    # 採用済みの同時刻クラスタを通常グループとして扱う
    moments = []
    for idx, cl in enumerate(cand.get("same_moment_groups", [])):
        dec = moms.get(idx)
        if not dec or not dec["adopted"]:
            continue
        gid = dec["group_id"]
        keep_id = min(cl["members"], key=lambda m: m["size_kb"])["item_id"]
        actions = _member_actions(
            cl["members"], gid, sels,
            lambda m: "keep" if m["item_id"] == keep_id else "delete",
        )
        moments.append({
            "group_id": gid, "cluster_idx": idx, "keep_item_id": keep_id,
            "savings_kb": round(sum(m["size_kb"] for m in cl["members"]) - min(m["size_kb"] for m in cl["members"]), 1),
        })
        groups.append({"group_id": gid, "actions": actions, "reviewed": revs.get(gid, False), "moment_cluster": idx})
    # 候補化された「同じ場面」クラスタを通常グループとして扱う（既定は全て keep:
    # 場面レベルの類似は弱いため、削除はユーザーが明示的に選んだものだけ）
    contexts = []
    for idx, cl in enumerate(cand.get("context_groups", [])):
        dec = ctxs.get(idx)
        if not dec or not dec["adopted"]:
            continue
        gid = dec["group_id"]
        actions = _member_actions(cl["members"], gid, sels, lambda m: "keep")
        contexts.append({"group_id": gid, "cluster_idx": idx})
        groups.append({"group_id": gid, "actions": actions, "reviewed": revs.get(gid, False), "context_cluster": idx})
    return {"groups": groups, "blur": blurs, "moments": moments, "contexts": contexts}


def primary_reason(g: dict) -> str:
    if g.get("duplicate_upload"):
        return "duplicate"
    if g.get("sequence_run"):
        return "sequence_extra"
    return "similar_burst"


def date_search_label(date_str):
    """'2025-04-05' -> '2025年4月5日'（Googleフォトの検索・タイムラインで使う表記）。"""
    if not date_str:
        return None
    try:
        y, m, d = date_str.split("-")
        return f"{int(y)}年{int(m)}月{int(d)}日"
    except (ValueError, AttributeError):
        return date_str  # 想定外の形式でも書き出しを止めない


def _thumb_url(run, info: dict, m: dict):
    """item のサムネイルURL（locator と keeps で共通の組み立て）。"""
    src = info.get(m["item_id"], {})
    thumb = src.get("thumb") or m.get("thumb")
    return f"http://127.0.0.1:{PORT}/runs/{run['id']}/thumbs/{thumb}" if thumb else None


def build_delete_list(run: sqlite3.Row, cand: dict, state: dict) -> dict:
    items_out = []
    by_reason: dict[str, int] = {}
    total_kb = 0.0
    state_groups = {g["group_id"]: g for g in state["groups"]}
    info = locator_info(run, cand)
    n = 0
    seen: set[int] = set()

    def emit(m, reason, group_id, keeps, all_members):
        nonlocal n, total_kb
        if m["item_id"] in seen:  # 複数グループで削除対象になっても1回だけ
            return
        seen.add(m["item_id"])
        n += 1
        total_kb += m["size_kb"]
        by_reason[reason] = by_reason.get(reason, 0) + 1
        # 実行時の手がかりは locator_info で一元化した対応から引く
        src = info.get(m["item_id"], {})
        # 日時がない対象には、同じグループの日付ありメンバーの日時を目印にする
        anchor = None
        if not m["datetime"]:
            dated = sorted(x["datetime"] for x in all_members if x.get("datetime"))
            anchor = dated[0] if dated else None
        item = {
            "id": n,
            "item_id": m["item_id"],
            "action": "trash",
            "filename": m["filename"],
            "datetime": m["datetime"],
            "datetime_source": src.get("datetime_source"),
            "date": (m["datetime"] or "")[:10] or None,
            "size_kb": m["size_kb"],
            "width": src.get("width"),
            "height": src.get("height"),
            "reason": reason,
            "group_id": group_id,
            "keep_filenames": [k["filename"] for k in keeps],
            "keeps": [
                {"filename": k["filename"], "thumb_url": _thumb_url(run, info, k),
                 "size_kb": k.get("size_kb"),
                 "width": info.get(k["item_id"], {}).get("width"),
                 "height": info.get(k["item_id"], {}).get("height")}
                for k in keeps
            ],
            "locator": {
                "search_query": m["filename"], "album": src.get("album"), "url": m.get("url"),
                "date_label": date_search_label((m["datetime"] or "")[:10] or None),
                "anchor_datetime": anchor,
                "batch": src.get("batch"),
                "thumb_url": _thumb_url(run, info, m),
                "group_filenames": [x["filename"] for x in all_members],
            },
            "verify": {"size_kb_tolerance_pct": 2, "datetime_required": True, "datetime_tolerance_sec": 5},
        }
        if not keeps and len(all_members) > 1:
            item["group_members"] = [x["filename"] for x in all_members]
        items_out.append(item)

    def emit_group(members, group_id, reason):
        st = state_groups[group_id]
        keeps = [m for m in members if st["actions"][m["item_id"]]["action"] == "keep"]
        for m in members:
            if st["actions"][m["item_id"]]["action"] == "delete":
                emit(m, reason, group_id, keeps, members)

    for g in cand.get("groups", []):
        emit_group(g["members"], g["group_id"], primary_reason(g))
    # 採用済みの同時刻クラスタ
    for mo in state.get("moments", []):
        emit_group(cand["same_moment_groups"][mo["cluster_idx"]]["members"], mo["group_id"], "same_moment_extra")
    # 候補化された「同じ場面」クラスタ
    for cx in state.get("contexts", []):
        emit_group(cand["context_groups"][cx["cluster_idx"]]["members"], cx["group_id"], "manual_scene")
    # 不鮮明（グループ未所属のものだけがUIに出るが、判断があれば全て反映）
    blur_by_id = {b["item_id"]: b for b in cand.get("blurry", [])}
    for item_id, action in state["blur"].items():
        if action == "delete" and item_id in blur_by_id:
            emit(blur_by_id[item_id], "blurry", None, [], [blur_by_id[item_id]])
    # 実行順（日付→アルバム→日時→ファイル名、日付なしは最後）に並べ替えて
    # id を振り直す。削除を実行するAIが先頭から順に処理できるようにするため
    def exec_key(it):
        loc = it.get("locator") or {}
        return (it.get("date") is None, it.get("date") or "",
                loc.get("album") is None, loc.get("album") or "",
                it.get("datetime") or "", it.get("filename") or "")

    items_out.sort(key=exec_key)
    for idx, it in enumerate(items_out, 1):
        it["id"] = idx
    return {
        "format": "google-photos-delete-list",
        "format_version": 2,
        "items": items_out,
        "summary": {"items": len(items_out), "total_size_kb": round(total_kb, 1), "by_reason": by_reason},
    }


def selections_hash(run: sqlite3.Row, cand: dict) -> str:
    state = effective_state(run, cand)
    canon = json.dumps(state, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canon.encode()).hexdigest()[:16]


def start_analysis(run_id: str) -> None:
    with db() as con:
        run = con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    opts = json.loads(run["options"] or "{}")
    inputs = json.loads(run["input_desc"] or "[]")
    rd = run_dir(run_id)
    out_dir = os.path.join(rd, "out")
    os.makedirs(out_dir, exist_ok=True)
    # ZIPは runs/<id>/input/ に展開してから渡す（原画配信のため実ファイルを残す）
    cli_inputs: list[str] = []
    originals_roots: list[dict] = []
    for k, inp in enumerate(inputs):
        p = inp["path"]
        if zipfile.is_zipfile(p):
            dest = os.path.join(rd, "input", f"src{k}")
            os.makedirs(dest, exist_ok=True)
            with zipfile.ZipFile(p) as z:
                z.extractall(dest)
            cli_inputs.append(dest)
            originals_roots.append({"prefix": os.path.basename(dest), "root": dest})
        else:
            cli_inputs.append(p)
            originals_roots.append({"prefix": os.path.basename(os.path.abspath(p)), "root": p})
    with db() as con:
        con.execute("UPDATE runs SET input_desc=? WHERE id=?", (json.dumps({"inputs": inputs, "originals_roots": originals_roots}, ensure_ascii=False), run_id))
    label = slugify(run["label"] or run_id) or run_id
    cmd = [VENV_PY, ANALYZE_PY, "--out", out_dir, "--label", label, "--cache", FEATURES_DB, "--workers", "4"]
    for p in cli_inputs:
        cmd += ["--input", p]
    if opts.get("date_from"):
        cmd += ["--date-from", opts["date_from"]]
    if opts.get("date_to"):
        cmd += ["--date-to", opts["date_to"]]
    th = opts.get("thresholds") or {}
    for key, flag in [
        ("same_moment_sec", "--same-moment-sec"), ("same_moment_clip", "--same-moment-clip"),
        ("max_group_size", "--max-group-size"), ("group_gap_sec", "--group-gap-sec"),
        ("blur_absolute", "--blur-absolute"), ("blur_relative_max", "--blur-relative-max"),
    ]:
        if th.get(key) is not None:
            cmd += [flag, str(th[key])]
    log_path = os.path.join(rd, "analyze.log")
    logf = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, cwd=TOOL_ROOT)
    _running["run_id"] = run_id
    _running["proc"] = proc

    def watch():
        try:
            rc = proc.wait()
            logf.close()
            cand_path = os.path.join(out_dir, f"candidates-{label}.json")
            cand = None
            if rc == 0 and os.path.isfile(cand_path):
                try:
                    cand = json.load(open(cand_path, encoding="utf-8"))
                except Exception:
                    cand = None
            with db() as con:
                if cand is not None:
                    summary = json.dumps(cand.get("counts", {}), ensure_ascii=False)
                    con.execute("UPDATE runs SET status='reviewing', candidates_path=?, summary=? WHERE id=?", (cand_path, summary, run_id))
                else:
                    con.execute("UPDATE runs SET status='error' WHERE id=?", (run_id,))
        finally:
            # 解除し忘れると以降の実行作成が全て 409 になるため、必ず解除する
            _running["run_id"] = None
            _running["proc"] = None

    threading.Thread(target=watch, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # 静かに
        pass

    # ---- helpers ----
    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict:
        # 不正なボディは空として扱い、呼び出し側の検証エラー（400）にする
        try:
            ln = int(self.headers.get("Content-Length") or 0)
            if ln == 0:
                return {}
            body = json.loads(self.rfile.read(ln).decode())
        except Exception:
            return {}
        return body if isinstance(body, dict) else {}

    def request_path(self) -> str:
        return unquote(urlparse(self.path).path)

    def get_run_or_404(self, run_id: str):
        """run を返し、無ければ 404 を送信して None を返す。"""
        run = self.get_run(run_id)
        if not run:
            self.send_json({"error": "run not found"}, 404)
        return run

    def save_decision(self, run, sql: str, params: tuple, touch: bool = True, extra: dict | None = None):
        """選択・確認などの差分を1件保存する共通処理。
        承認済み・実行済みは変更自体を拒否する。修正は承認取り消しから行う。
        touch_reviewing は、旧状態（exported）のランが残るDB向けの失効処理。"""
        if run["status"] in ("approved", "executed"):
            return self.send_json({"error": "承認済みのため変更できません。修正するには「承認を取り消して修正する」を押してください"}, 400)
        with _db_lock, db() as con:
            con.execute(sql, params)
            if touch:
                self.touch_reviewing(con, run)
        resp = {"ok": True}
        if extra:
            resp.update(extra)
        return self.send_json(resp)

    def get_run(self, run_id: str):
        with db() as con:
            return con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()

    # ---- routing ----
    def do_GET(self):
        path = self.request_path()
        if path == "/" or path.startswith("/static/"):
            return self.serve_static(path)
        # 画面のURL（トップと同じHTMLを返し、表示する画面はJSがパスで判断する）
        if path == "/help" or re.match(r"^/runs/[\w-]+$", path):
            return self.serve_static("/")
        if path == "/api/runs":
            with db() as con:
                rows = con.execute("SELECT * FROM runs ORDER BY created_at DESC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["disk_kb"] = round(dir_size(run_dir(r["id"])) / 1024, 1)
                if r["status"] == "executed":
                    d["actual_kb"] = executed_actual_kb(r)
                out.append(d)
            return self.send_json(out)
        m = re.match(r"^/api/runs/([\w-]+)$", path)
        if m:
            run = self.get_run_or_404(m.group(1))
            if not run:
                return
            cand = load_candidates(run)
            resp = {"run": dict(run), "candidates": enrich_candidates(run, cand) if cand else cand}
            if cand:
                resp["state"] = effective_state(run, cand)
            return self.send_json(resp)
        m = re.match(r"^/api/runs/([\w-]+)/log$", path)
        if m:
            logp = os.path.join(run_dir(m.group(1)), "analyze.log")
            text = open(logp, encoding="utf-8").read() if os.path.isfile(logp) else ""
            return self.send_json({"log": text, "running": _running["run_id"] == m.group(1)})
        m = re.match(r"^/runs/([\w-]+)/thumbs/(.+)$", path)
        if m:
            fp = os.path.join(run_dir(m.group(1)), "out", "thumbs", os.path.basename(m.group(2)))
            return self.serve_file(fp, "image/jpeg")
        m = re.match(r"^/runs/([\w-]+)/original/(\d+)$", path)
        if m:
            return self.serve_original(m.group(1), int(m.group(2)))
        return self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        path = self.request_path()
        if path == "/api/upload":
            return self.upload()  # body はファイルそのものなので JSON として読まない
        body = self.read_json()
        if path == "/api/runs":
            return self.create_run(body)
        m = re.match(r"^/api/runs/([\w-]+)/export$", path)
        if m:
            return self.export_run(m.group(1))
        m = re.match(r"^/api/runs/([\w-]+)/unapprove$", path)
        if m:
            return self.unapprove_run(m.group(1))
        m = re.match(r"^/api/runs/([\w-]+)/executed$", path)
        if m:
            return self.executed_run(m.group(1), body)
        return self.send_json({"error": "not found"}, 404)

    def do_PUT(self):
        path = self.request_path()
        body = self.read_json()
        try:
            return self._put(path, body)
        except (KeyError, TypeError, ValueError):
            # 必須キーの欠落や型の不一致は、接続を切らず 400 で返す
            return self.send_json({"error": "リクエストの形式が不正です"}, 400)

    def _put(self, path: str, body: dict):
        m = re.match(r"^/api/runs/([\w-]+)/selections$", path)
        if m:
            run = self.get_run_or_404(m.group(1))
            if not run:
                return
            if body.get("action") not in ("keep", "delete"):
                return self.send_json({"error": "action は keep / delete のいずれかです"}, 400)
            with db() as con:
                rrow = con.execute("SELECT reviewed FROM group_reviews WHERE run_id=? AND group_id=?",
                                   (run["id"], body["group_id"])).fetchone()
            if rrow and rrow["reviewed"]:
                return self.send_json({"error": "確認済みのグループです。変更するには先に「確認を取り消す」を押してください"}, 400)
            return self.save_decision(
                run,
                "INSERT INTO selections (run_id, group_id, item_id, action, updated_at) VALUES (?,?,?,?,?)"
                " ON CONFLICT(run_id, group_id, item_id) DO UPDATE SET action=excluded.action, updated_at=excluded.updated_at",
                (run["id"], body["group_id"], int(body["item_id"]), body["action"], now_iso()),
            )
        m = re.match(r"^/api/runs/([\w-]+)/reviews$", path)
        if m:
            run = self.get_run_or_404(m.group(1))
            if not run:
                return
            # 確認済みフラグの変更は承認を取り消さない（touch=False）
            return self.save_decision(
                run,
                "INSERT INTO group_reviews (run_id, group_id, reviewed, updated_at) VALUES (?,?,?,?)"
                " ON CONFLICT(run_id, group_id) DO UPDATE SET reviewed=excluded.reviewed, updated_at=excluded.updated_at",
                (run["id"], body["group_id"], 1 if body.get("reviewed") else 0, now_iso()),
                touch=False,
            )
        m = re.match(r"^/api/runs/([\w-]+)/blur$", path)
        if m:
            run = self.get_run_or_404(m.group(1))
            if not run:
                return
            if body.get("action") not in ("keep", "delete"):
                return self.send_json({"error": "action は keep / delete のいずれかです"}, 400)
            return self.save_decision(
                run,
                "INSERT INTO blur_decisions (run_id, item_id, action, updated_at) VALUES (?,?,?,?)"
                " ON CONFLICT(run_id, item_id) DO UPDATE SET action=excluded.action, updated_at=excluded.updated_at",
                (run["id"], int(body["item_id"]), body["action"], now_iso()),
            )
        m = re.match(r"^/api/runs/([\w-]+)/moments$", path)
        if m:
            run = self.get_run_or_404(m.group(1))
            if not run:
                return
            idx = int(body["cluster_idx"])
            adopted = 1 if body.get("adopted") else 0
            gid = slugify(run["label"] or run["id"]) + f"-SM{idx + 1:02d}"
            return self.save_decision(
                run,
                "INSERT INTO moment_decisions (run_id, cluster_idx, adopted, group_id, updated_at) VALUES (?,?,?,?,?)"
                " ON CONFLICT(run_id, cluster_idx) DO UPDATE SET adopted=excluded.adopted, group_id=excluded.group_id, updated_at=excluded.updated_at",
                (run["id"], idx, adopted, gid, now_iso()),
                extra={"group_id": gid},
            )
        m = re.match(r"^/api/runs/([\w-]+)/contexts$", path)
        if m:
            run = self.get_run_or_404(m.group(1))
            if not run:
                return
            idx = int(body["cluster_idx"])
            adopted = 1 if body.get("adopted") else 0
            gid = slugify(run["label"] or run["id"]) + f"-CT{idx + 1:02d}"
            return self.save_decision(
                run,
                "INSERT INTO context_decisions (run_id, cluster_idx, adopted, group_id, updated_at) VALUES (?,?,?,?,?)"
                " ON CONFLICT(run_id, cluster_idx) DO UPDATE SET adopted=excluded.adopted, group_id=excluded.group_id, updated_at=excluded.updated_at",
                (run["id"], idx, adopted, gid, now_iso()),
                extra={"group_id": gid},
            )
        return self.send_json({"error": "not found"}, 404)

    def do_DELETE(self):
        path = self.request_path()
        m = re.match(r"^/api/runs/([\w-]+)$", path)
        if m:
            run_id = m.group(1)
            if _running["run_id"] == run_id:
                return self.send_json({"error": "解析中は削除できません"}, 409)
            with _db_lock, db() as con:
                con.execute("DELETE FROM runs WHERE id=?", (run_id,))
                for table in ("selections", "group_reviews", "blur_decisions", "moment_decisions", "context_decisions"):
                    con.execute(f"DELETE FROM {table} WHERE run_id=?", (run_id,))
            shutil.rmtree(run_dir(run_id), ignore_errors=True)
            return self.send_json({"ok": True})
        return self.send_json({"error": "not found"}, 404)

    # ---- actions ----
    def touch_reviewing(self, con, run) -> None:
        """書き出し後に選択が変わったら status を reviewing に戻し、承認を取り消す。
        失効した削除リストのファイルは、取り違え防止のため削除し、DBの参照も消す。
        （実行済みのリストは実行記録なので対象にしない）"""
        if run["status"] in ("exported", "approved"):
            con.execute("UPDATE runs SET status='reviewing', approved_at=NULL, export_file=NULL, export_id=NULL WHERE id=?", (run["id"],))
            if run["export_file"] and os.path.isfile(run["export_file"]):
                os.remove(run["export_file"])

    def create_run(self, body: dict):
        # 「解析中か」の確認から解析開始までを直列化し、同時開始を防ぐ
        with _analysis_lock:
            return self._create_run(body)

    def _create_run(self, body: dict):
        if _running["run_id"] is not None:
            return self.send_json({"error": f"解析中です（run {_running['run_id']}）。完了までお待ちください"}, 409)
        inputs = body.get("inputs") or []
        inputs = [i for i in inputs if i.get("path")]
        if not inputs:
            return self.send_json({"error": "入力が指定されていません"}, 400)
        for i in inputs:
            if not os.path.exists(i["path"]):
                return self.send_json({"error": f"入力が見つかりません: {i['path']}"}, 400)
            b = i.get("batch")
            if b is not None and len(str(b).strip()) > 100:
                return self.send_json({"error": f"batch（取得した時期・まとまり）は100文字以内で入力してください: {b}"}, 400)
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        label = (body.get("label") or run_id).strip()
        opts = body.get("options") or {}
        os.makedirs(run_dir(run_id), exist_ok=True)
        with _db_lock, db() as con:
            con.execute(
                "INSERT INTO runs (id, label, input_desc, options, status, created_at) VALUES (?,?,?,?,?,?)",
                (run_id, label, json.dumps(inputs, ensure_ascii=False), json.dumps(opts, ensure_ascii=False), "running", now_iso()),
            )
        start_analysis(run_id)
        return self.send_json({"run_id": run_id})

    def export_run(self, run_id: str):
        run = self.get_run_or_404(run_id)
        if not run:
            return
        if run["status"] in ("approved", "executed"):
            return self.send_json({"error": "承認済みです。修正するには先に承認を取り消してください"}, 400)
        cand = load_candidates(run)
        if not cand:
            return self.send_json({"error": "候補データがありません"}, 400)
        state = effective_state(run, cand)
        unreviewed = sum(1 for g in state["groups"] if not g["reviewed"])
        dl = build_delete_list(run, cand, state)
        export_id = "exp-" + datetime.now().strftime("%Y%m%d-%H%M%S")
        ts = now_iso()
        dl.update({
            "export_id": export_id,
            "run_id": run_id,
            "created_at": ts,
            "approved_at": ts,
            "selections_hash": selections_hash(run, cand),
        })
        fp = os.path.join(run_dir(run_id), f"delete-list-{export_id}.json")
        write_json_file(fp, dl)
        if run["export_file"] and run["export_file"] != fp and os.path.isfile(run["export_file"]):
            os.remove(run["export_file"])
        with _db_lock, db() as con:
            con.execute(
                "UPDATE runs SET status='approved', exported_at=?, approved_at=?, export_id=?, export_file=?, selections_hash=? WHERE id=?",
                (ts, ts, export_id, fp, dl["selections_hash"], run_id),
            )
        return self.send_json({"ok": True, "export_id": export_id, "file": fp, "summary": dl["summary"], "unreviewed_groups": unreviewed})

    def unapprove_run(self, run_id: str):
        """承認を取り消して修正できる状態に戻す。削除リストのファイルは削除する。"""
        run = self.get_run_or_404(run_id)
        if not run:
            return
        if run["status"] != "approved":
            return self.send_json({"error": "承認済みではありません"}, 400)
        if run["export_file"] and os.path.isfile(run["export_file"]):
            os.remove(run["export_file"])
        with _db_lock, db() as con:
            con.execute("UPDATE runs SET status='reviewing', approved_at=NULL, export_file=NULL, export_id=NULL WHERE id=?", (run_id,))
        return self.send_json({"ok": True})

    def executed_run(self, run_id: str, body: dict):
        """削除実行の結果記録（実行AIが delete-result.json を置いた後に呼ぶ）。"""
        run = self.get_run_or_404(run_id)
        if not run:
            return
        if run["status"] != "approved":
            return self.send_json({"error": "承認済みの実行だけ記録できます"}, 400)
        result = body.get("result") or {}
        fp = os.path.join(run_dir(run_id), "delete-result.json")
        write_json_file(fp, result)
        with _db_lock, db() as con:
            con.execute("UPDATE runs SET status='executed' WHERE id=?", (run_id,))
        return self.send_json({"ok": True, "result_file": fp})

    def upload(self):
        # ブラウザのファイル選択で選ばれたファイルを、そのまま受け取って保存する。
        # 1ファイルずつ送られてくる（body がファイルの中身、情報はヘッダ）。
        # 保存先は app/uploads/<upload_id>/ で、フォルダ選択時は階層を保つ。
        uid = self.headers.get("X-Upload-Id", "")
        if not re.fullmatch(r"[A-Za-z0-9-]{8,64}", uid or ""):
            return self.send_json({"error": "upload id が不正です"}, 400)
        relpath = unquote(self.headers.get("X-Relpath", "") or self.headers.get("X-Filename", ""))
        rel = safe_upload_rel(relpath)
        if rel is None:
            return self.send_json({"error": "ファイル名が不正です"}, 400)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self.send_json({"error": "Content-Length が不正です"}, 400)
        batch_root = os.path.join(UPLOAD_DIR, uid)
        dest = os.path.join(batch_root, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + ".part"
        remaining = length
        with open(tmp, "wb") as f:
            while remaining > 0:
                chunk = self.rfile.read(min(1 << 20, remaining))
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
        if remaining > 0:
            # 途中で切れたファイルを完全なものとして保存しない
            os.remove(tmp)
            return self.send_json({"error": "アップロードが途中で切れました"}, 400)
        os.replace(tmp, dest)
        return self.send_json({"stored_path": dest, "batch_root": batch_root})

    # ---- file serving ----
    def serve_static(self, path: str):
        if path == "/":
            fp = os.path.join(STATIC_DIR, "index.html")
        else:
            fp = os.path.join(STATIC_DIR, os.path.basename(path))
        ctype = {
            ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml",
        }.get(os.path.splitext(fp)[1], "application/octet-stream")
        if not os.path.isfile(fp):
            self.send_response(404)
            self.end_headers()
            return
        body = open(fp, "rb").read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def serve_file(self, fp: str, ctype: str):
        if not os.path.isfile(fp):
            self.send_response(404)
            self.end_headers()
            return
        body = open(fp, "rb").read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "private, max-age=3600")
        self.end_headers()
        self.wfile.write(body)

    def serve_original(self, run_id: str, item_id: int):
        run = self.get_run(run_id)
        cand = load_candidates(run) if run else None
        if not cand:
            return self.send_json({"error": "not found"}, 404)
        item = next((i for i in cand.get("items", []) if i["item_id"] == item_id), None)
        desc = json.loads(run["input_desc"] or "{}")
        roots = desc.get("originals_roots") or []
        if not item or not roots:
            return self.send_json({"error": "not found"}, 404)
        rel = item["rel_path"]
        prefix, _, rest = rel.partition("/")
        for r in roots:
            if r["prefix"] == prefix:
                root_abs = os.path.abspath(r["root"])
                fp = os.path.normpath(os.path.join(root_abs, rest))
                if fp == root_abs or fp.startswith(root_abs + os.sep):
                    ctype = "image/heic" if fp.lower().endswith((".heic", ".heif")) else "image/jpeg"
                    return self.serve_file(fp, ctype)
        return self.send_json({"error": "not found"}, 404)


def dir_size(path: str) -> int:
    total = 0
    for root, _dirs, names in os.walk(path):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(root, n))
            except OSError:
                pass
    return total


def main():
    db_init()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://127.0.0.1:{PORT}/"
    print(f"Googleフォト整理ツール: {url}", flush=True)
    if "--open" in sys.argv:
        webbrowser.open(url)
    srv.serve_forever()


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    main()

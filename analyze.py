#!/usr/bin/env python3
"""Googleフォト整理ツール 解析CLI（2フェーズ化＋特徴量キャッシュ＋並列）

入力（フォルダ / ZIP / Takeout ZIP）の写真実ファイルから:
  フェーズA 特徴量抽出（写真単位・プロセス並列・SHA-256キーでキャッシュ）
    メタ（容量・EXIF撮影時刻・寸法。Takeout の .json サイドカーも利用）、
    SHA-256、pHash、CLIP埋め込み、ブレ（ラプラシアン分散）、顔レイアウト（YuNet検出のみ）
  フェーズB グルーピング（キャッシュ済み特徴量からの純計算）
    - Tier1 確実層: SHA一致 / CLIP cos>=0.94 / pHash距離<=6（CLIP裏付け必須） / 重複アップロード（パターンA、CLIP裏付け必須）
    - Tier2 連写層: CLIP cos>=0.86 かつ (撮影時刻が近い or ファイル名連番が近い)
      ※連鎖防止: 類似度順に適用し、合体後サイズが上限（既定9）を超える合体はしない
      ※グループ化後に時刻ギャップ（既定300秒）で分割する
    - パターンB 同時刻・他カメラ: 別枠の提案（same_moment_groups）として出力
    - 人物ゲート（警告モデル v2）: Tier2/同時刻リンクで、両方に顔が2つ以上あり
      中心距離0.20以内で対応づく顔が1組もないペアを people_warnings に記録する
      （リンクは外さない。該当グループは既定で全て keep になる）
    - Tier3 文脈層: グループ化されなかった写真の時刻クラスタ（候補にはしない）

ルール:
  - 類似グループが10件以上なら候補に含めない（excluded_groups へ）
  - keep推奨は容量最小のメンバー。savings は keep 以外の合計
  - 動画は解析対象にせず別リスト（再生・サムネ生成もしない）
  - 期間指定（--date-from/--date-to）: 日時はEXIF読取直後に判定し範囲外は対象外。
    日時が取れない写真は除外せず「日時不明」として含める

使い方:
  analyze.py --input <dir|zip> [--input ...] --out <dir> --label 2022 [--workers 4]
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
import time
import zipfile
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date, datetime, timedelta

# 出力の文字コードを UTF-8 にそろえる（Windows の地域設定によっては日本語を出力できないため）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import numpy as np
from PIL import Image, ImageOps

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:
    pass

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".3gp"}
CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODEL = os.path.join(SCRIPT_DIR, "models", "clip-vit-b32-vision-quantized.onnx")
DEFAULT_FACE_MODEL = os.path.join(SCRIPT_DIR, "models", "face_detection_yunet_2023mar.onnx")
DEFAULT_CACHE = os.path.join(SCRIPT_DIR, "features.db")
FEATURE_VERSION = "v5-futdate"


# ---------- 入力の展開 ----------
def _walk_into(root_dir: str, prefix: str, out: list[tuple[str, str]]) -> None:
    for root, _dirs, names in os.walk(root_dir):
        for n in sorted(names):
            if n.startswith(".") or "__MACOSX" in root:
                continue
            p = os.path.join(root, n)
            out.append((p, f"{prefix}/{os.path.relpath(p, root_dir)}"))


def _recover_zip_name(name: str) -> str:
    """UTF-8 フラグのない ZIP のファイル名を復旧する。

    日本語 Windows で作られた ZIP は、ファイル名が cp932 で記録され、UTF-8 フラグも
    立っていない。zipfile はその場合 cp437 で読むため、名前が文字化けする。
    cp437 でバイト列に戻して cp932 で読み直し、日本語が現れた場合だけ採用する。
    """
    try:
        recovered = name.encode("cp437").decode("cp932")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name
    if recovered != name and any(
        "\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff" or "\uff00" <= ch <= "\uffef"
        for ch in recovered
    ):
        return recovered
    return name


def collect_files(inputs: list[str], workdir: str, errors_out: list | None = None) -> list[tuple[str, str]]:
    """(実パス, 論理パス) のリストを返す。論理パスは入力間の同名衝突を避ける表示・識別用。

    ZIP のエントリを取り出せなかった場合は、そのエントリだけを飛ばして続行し、
    errors_out が渡されていれば {"filename", "rel_path", "error"} を追加する
    （Windows で使えないファイル名などが該当する）。"""
    out: list[tuple[str, str]] = []
    for inp in inputs:
        if os.path.isdir(inp):
            _walk_into(inp, os.path.basename(os.path.abspath(inp)), out)
        elif zipfile.is_zipfile(inp):
            dest = os.path.join(workdir, f"zip{len(out)}")
            os.makedirs(dest, exist_ok=True)
            with zipfile.ZipFile(inp) as z:
                for info in z.infolist():
                    if not (info.flag_bits & 0x800):
                        info.filename = _recover_zip_name(info.filename)
                    try:
                        z.extract(info, dest)
                    except OSError as e:
                        print(f"warn: ZIP から取り出せませんでした: {info.filename} ({e})", file=sys.stderr)
                        if errors_out is not None:
                            errors_out.append({
                                "filename": os.path.basename(info.filename),
                                "rel_path": f"{os.path.basename(inp)}!/{info.filename}",
                                "error": f"zip extract failed: {e}",
                            })
            _walk_into(dest, os.path.basename(inp) + "!", out)
        elif os.path.isfile(inp):
            out.append((inp, os.path.basename(inp)))
        else:
            print(f"warn: 入力が見つかりません: {inp}", file=sys.stderr)
    return out


def takeout_sidecar(path: str) -> dict | None:
    """Takeout の '<file>.json' サイドカー（ファイル名が切られている場合も前方一致で探す）。"""
    cand = path + ".json"
    if os.path.isfile(cand):
        try:
            return json.load(open(cand, encoding="utf-8"))
        except Exception:
            return None
    d, base = os.path.dirname(path), os.path.basename(path)
    for n in os.listdir(d):
        if n.endswith(".json") and base.startswith(n[: -len(".json")].rsplit(".", 1)[0][:40]):
            try:
                return json.load(open(os.path.join(d, n), encoding="utf-8"))
            except Exception:
                return None
    return None


def _parse_exif_dt(v) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.strptime(str(v).strip(), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def exif_datetime(im: Image.Image) -> datetime | None:
    try:
        ex = im.getexif()
        if not ex:
            return None
        for tag in (36867, 36868, 306):  # DateTimeOriginal / CreateDate / DateTime
            dt = _parse_exif_dt(ex.get(tag))
            if dt:
                return dt
        ifd = ex.get_ifd(0x8769) if hasattr(ex, "get_ifd") else {}
        for tag in (36867, 36868):
            dt = _parse_exif_dt(ifd.get(tag))
            if dt:
                return dt
    except Exception:
        pass
    return None


_FILENAME_DT_RES = [
    re.compile(r"(?<!\d)(20\d{2})[-_]?([01]\d)[-_]?([0-3]\d)[-_ ]([0-2]\d)[-_]?([0-5]\d)[-_]?([0-5]\d)(?!\d)"),
    re.compile(r"(?<!\d)(20\d{2})[-_]?([01]\d)[-_]?([0-3]\d)(?!\d)"),
]


def filename_datetime(filename: str) -> datetime | None:
    """ファイル名に埋め込まれた日時（例: Screenshot_20210529-195932、IMG_20210529_195932）を拾う。
    EXIF・サイドカーが無い場合の最終手段で、出所は datetime_source="filename" として区別する。"""
    for rx in _FILENAME_DT_RES:
        m = rx.search(filename)
        if not m:
            continue
        parts = [int(x) for x in m.groups()]
        try:
            if len(parts) == 6:
                dt = datetime(parts[0], parts[1], parts[2], parts[3], parts[4], parts[5])
            else:
                dt = datetime(parts[0], parts[1], parts[2])
        except ValueError:
            continue
        # 未来の日付は撮影日ではあり得ない（カメラの時計ずれを考えて1日だけ余裕を見る）
        if dt > datetime.now() + timedelta(days=1):
            continue
        return dt
    return None


# ---------- 特徴量 ----------
_DCT_CACHE: dict[int, np.ndarray] = {}


def _dct_matrix(n: int) -> np.ndarray:
    if n not in _DCT_CACHE:
        m = np.zeros((n, n))
        for k in range(n):
            for i in range(n):
                m[k, i] = math.cos(math.pi * (2 * i + 1) * k / (2 * n)) * (math.sqrt(1 / n) if k == 0 else math.sqrt(2 / n))
        _DCT_CACHE[n] = m
    return _DCT_CACHE[n]


def phash(im_gray_small: np.ndarray) -> np.ndarray:
    size = 32
    px = im_gray_small.astype(np.float64)
    D = _dct_matrix(size)
    coeff = D @ px @ D.T
    block = coeff[:8, :8]
    return (block > np.median(block)).flatten()


def sharpness(gray: np.ndarray) -> float:
    """ラプラシアン分散（大きいほど鮮明）。"""
    g = gray.astype(np.float64)
    lap = -4 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:]
    return float(lap.var())


def seq_key(filename: str) -> tuple[str, int | None]:
    m = re.match(r"([A-Za-z_]+?)(\d+)$", os.path.splitext(filename)[0])
    if not m:
        return (filename, None)
    return (m.group(1), int(m.group(2)))


class ClipEncoder:
    def __init__(self, model_path: str, threads: int = 2):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = 1
        self.sess = ort.InferenceSession(model_path, sess_options=opts, providers=["CPUExecutionProvider"])
        self.inp = self.sess.get_inputs()[0].name

    def encode(self, im: Image.Image) -> np.ndarray:
        rgb = im.convert("RGB")
        w, h = rgb.size
        s = min(w, h)
        rgb = rgb.crop(((w - s) // 2, (h - s) // 2, (w + s) // 2, (h + s) // 2)).resize((224, 224), Image.BICUBIC)
        x = np.asarray(rgb, dtype=np.float32) / 255.0
        x = (x - CLIP_MEAN) / CLIP_STD
        out = self.sess.run(None, {self.inp: x.transpose(2, 0, 1)[None, ...].astype(np.float32)})
        v = out[0][0].astype(np.float64)
        return v / np.linalg.norm(v)


class FaceDetector:
    """YuNet による顔検出（数と位置のみ。人物の特定はしない）。幅640に統一して検出する。"""

    def __init__(self, model_path: str):
        import cv2

        self.cv2 = cv2
        self.det = cv2.FaceDetectorYN.create(model_path, "", (640, 640), 0.7)

    def detect(self, im: Image.Image) -> list[list[float]]:
        cv2 = self.cv2
        rgb = im.convert("RGB")
        if rgb.width != 640:
            rgb = rgb.resize((640, int(rgb.height * 640 / rgb.width)), Image.BICUBIC)
        bgr = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)
        self.det.setInputSize((bgr.shape[1], bgr.shape[0]))
        _retval, faces = self.det.detect(bgr)
        out = []
        if faces is not None:
            W, H = bgr.shape[1], bgr.shape[0]
            for f in faces:
                out.append([
                    round(float(f[0]) / W, 3), round(float(f[1]) / H, 3),
                    round(float(f[2]) / W, 3), round(float(f[3]) / H, 3),
                ])
        return out


def faces_mismatch(fa: list | None, fb: list | None) -> bool:
    """別人警告（v2）: 両方に顔が2つ以上あり、中心距離0.20以内で対応づく顔が
    1組もない場合のみ True。顔1つだけの写真は、同一人物の移動と区別できない
    ため警告しない（v1のIoU基準は連写の移動で大量に誤警告した: 2022年48件→0件）。"""
    if not fa or not fb:
        return False
    if len(fa) < 2 or len(fb) < 2:
        return False

    def center(f):
        return (f[0] + f[2] / 2, f[1] + f[3] / 2)

    pairs = sorted(
        (math.hypot(center(a)[0] - center(b)[0], center(a)[1] - center(b)[1]), i, j)
        for i, a in enumerate(fa)
        for j, b in enumerate(fb)
    )
    used_a, used_b, matches = set(), set(), 0
    for dist, i, j in pairs:
        if dist > 0.20:
            break
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        matches += 1
    return matches == 0


# ---------- 特徴量キャッシュ ----------
def cache_open(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE IF NOT EXISTS features ("
        "sha256 TEXT PRIMARY KEY, width INTEGER, height INTEGER, datetime TEXT,"
        " phash BLOB, embedding BLOB, sharpness REAL, faces TEXT, version TEXT,"
        " datetime_source TEXT)"
    )
    cols = [r[1] for r in con.execute("PRAGMA table_info(features)")]
    if "datetime_source" not in cols:  # v3 以前の DB への移行
        con.execute("ALTER TABLE features ADD COLUMN datetime_source TEXT")
    return con


def cache_get(con: sqlite3.Connection, sha: str) -> dict | None:
    row = con.execute(
        "SELECT width, height, datetime, phash, embedding, sharpness, faces, datetime_source FROM features WHERE sha256=? AND version=?",
        (sha, FEATURE_VERSION),
    ).fetchone()
    if row is None:
        return None
    return {
        "width": row[0], "height": row[1], "datetime": row[2], "datetime_source": row[7],
        "phash": np.unpackbits(np.frombuffer(row[3], dtype=np.uint8)).astype(bool),
        "embedding": np.frombuffer(row[4], dtype=np.float32).astype(np.float64) if row[4] else None,
        "sharpness": row[5],
        "faces": json.loads(row[6]) if row[6] else None,
    }


def cache_put(con: sqlite3.Connection, sha: str, f: dict) -> None:
    emb = f["embedding"].astype(np.float32).tobytes() if f.get("embedding") is not None else None
    con.execute(
        "INSERT OR REPLACE INTO features"
        " (sha256, width, height, datetime, phash, embedding, sharpness, faces, version, datetime_source)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            sha, f["width"], f["height"], f["datetime"],
            np.packbits(f["phash"]).tobytes(), emb, f["sharpness"],
            json.dumps(f["faces"]) if f.get("faces") is not None else None,
            FEATURE_VERSION, f.get("datetime_source"),
        ),
    )


# ---------- フェーズA: 特徴量抽出（ワーカープロセス） ----------
_W: dict = {}


def _worker_init(model_path: str, face_model_path: str, use_clip: bool, use_faces: bool):
    _W["clip"] = ClipEncoder(model_path) if use_clip else None
    _W["faces"] = None
    if use_faces and face_model_path and os.path.isfile(face_model_path):
        try:
            _W["faces"] = FaceDetector(face_model_path)
        except Exception:
            _W["faces"] = None


def _make_thumb(im: Image.Image, thumbs_dir: str, thumb_name: str) -> None:
    thumb_base = im.convert("RGB")
    tw = 480
    if thumb_base.width > tw:
        thumb_base = thumb_base.resize((tw, int(thumb_base.height * tw / thumb_base.width)), Image.LANCZOS)
    thumb_base.save(os.path.join(thumbs_dir, thumb_name), "JPEG", quality=82)


def resolve_datetime(path: str, im: Image.Image | None = None) -> tuple[datetime | None, str | None]:
    """撮影日時の決定（EXIF → Takeoutサイドカー → ファイル名の順）。

    サイドカーの photoTakenTime は UTC の epoch 秒。Googleフォトの表示
    （利用者のタイムゾーンでの時刻）と一致させるため、ローカル時刻に変換する。
    EXIF（カメラのローカル時刻）とも同じ基準に揃う。
    日時はサイドカーの有無など「入力側の事情」で変わるため、特徴量キャッシュには
    頼らず、常にこの関数で実ファイルから解決し直すこと。
    """
    dt = None
    if im is not None:
        dt = exif_datetime(im)
    else:
        try:
            with Image.open(path) as _im:
                dt = exif_datetime(_im)
        except Exception:
            dt = None
    if dt is not None:
        return dt, "exif"
    sidecar = takeout_sidecar(path)
    if sidecar and "photoTakenTime" in sidecar:
        try:
            ts = int(sidecar["photoTakenTime"]["timestamp"])
            return datetime.fromtimestamp(ts), "sidecar"
        except Exception:
            pass
    dt = filename_datetime(os.path.basename(path))
    if dt is not None:
        return dt, "filename"
    return None, None


def _extract_one(task: dict) -> dict:
    """1枚分の特徴量を計算する。日付フィルタはここで（EXIF読取直後）適用する。"""
    path, thumbs_dir = task["path"], task["thumbs_dir"]
    thumb_name = f"{task['item_id']:04d}.jpg"
    try:
        raw = open(path, "rb").read()
        sha = hashlib.sha256(raw).hexdigest()
        im = Image.open(io.BytesIO(raw))
        dt, dt_source = resolve_datetime(path, im)
        if dt is not None and (task["date_from"] or task["date_to"]):
            d = dt.date()
            if (task["date_from"] and d < task["date_from"]) or (task["date_to"] and d > task["date_to"]):
                return {"status": "out_of_scope", "item_id": task["item_id"]}
        im.load()
        im = ImageOps.exif_transpose(im)  # EXIFの向きを画素に適用する（横向き・逆さ対策）
        gray32 = np.asarray(im.convert("L").resize((32, 32), Image.LANCZOS))
        # ブレ判定は縮小すると消えてしまうため、原画の中心クロップ（等倍）で測る
        gray_full = im.convert("L")
        cw = min(gray_full.width, 800)
        ch = min(gray_full.height, 800)
        cx, cy = gray_full.width // 2, gray_full.height // 2
        crop = gray_full.crop((cx - cw // 2, cy - ch // 2, cx + cw // 2, cy + ch // 2))
        sharp = round(sharpness(np.asarray(crop)), 1)
        _make_thumb(im, thumbs_dir, thumb_name)
        emb = _W["clip"].encode(im) if _W.get("clip") is not None else None
        faces = _W["faces"].detect(im) if _W.get("faces") is not None else None
        return {
            "status": "ok", "item_id": task["item_id"], "sha256": sha,
            "width": im.width, "height": im.height,
            "datetime": dt.isoformat() if dt else None, "datetime_source": dt_source,
            "phash": phash(gray32), "embedding": emb, "sharpness": sharp,
            "faces": faces, "thumb": thumb_name,
        }
    except Exception as e:  # 壊れたファイル等は記録して続行
        return {"status": "error", "item_id": task["item_id"], "error": str(e)}


def _thumb_only(task: dict) -> dict:
    """キャッシュヒット時: サムネイルだけ作り直す（特徴量はキャッシュを使う）。"""
    try:
        im = Image.open(task["path"])
        im.load()
        im = ImageOps.exif_transpose(im)
        thumb_name = f"{task['item_id']:04d}.jpg"
        _make_thumb(im, task["thumbs_dir"], thumb_name)
        return {"status": "ok", "item_id": task["item_id"], "thumb": thumb_name}
    except Exception as e:
        return {"status": "error", "item_id": task["item_id"], "error": str(e)}


# ---------- フェーズB: グルーピング ----------
def candidate_pairs(items: list[dict], cos_floor: float, ham_floor: int) -> list[tuple[int, int]]:
    """ベクトル化した事前フィルタで、ルール判定が必要なペアだけを列挙する。
    閾値は呼び出し側のルール設定から導く（same-moment の下限が最も低い）。"""
    pairs: set[tuple[int, int]] = set()
    sha_groups: dict[str, list[int]] = defaultdict(list)
    for i, it in enumerate(items):
        sha_groups[it["sha256"]].append(i)
    for idxs in sha_groups.values():
        for a in range(len(idxs)):
            for b in range(a + 1, len(idxs)):
                pairs.add((idxs[a], idxs[b]))
    n = len(items)
    if n < 2:
        return sorted(pairs)
    packed = np.stack([np.packbits(it["phash"]) for it in items])  # (n, 8) uint8
    has_emb = items[0]["embedding"] is not None
    E = np.stack([it["embedding"] for it in items]).astype(np.float32) if has_emb else None
    B = 512
    for i0 in range(0, n, B):
        i1 = min(n, i0 + B)
        xor = np.bitwise_xor(packed[i0:i1, None, :], packed[None, :, :])
        ham = np.unpackbits(xor, axis=2).sum(axis=2)
        mask = ham <= ham_floor
        if E is not None:
            cos = E[i0:i1] @ E.T
            mask |= cos >= cos_floor
        for bi in range(i1 - i0):
            i = i0 + bi
            js = np.nonzero(mask[bi, i + 1:])[0]
            for j in js:
                pairs.add((i, i + 1 + int(j)))
    return sorted(pairs)


def dedupe_input_duplicates(items: list[dict]) -> tuple:
    """入力の重複を畳む。同じファイル名・同じ内容（SHA-256）のファイルが
    複数あったら、同じライブラリ項目を二重に取り込んだものとみなして
    先の1件だけを残す（候補にすると、実在しない「もう1枚」を消す対象に
    してしまうため）。ファイル名が異なる同一内容は本物の重複アップロード
    の可能性があるので畳まない。
    戻り値: (残した items, 畳んだファイルの記録)"""
    seen: dict = {}
    kept: list = []
    dropped: list = []
    for it in items:
        key = (it["filename"], it["sha256"])
        if key in seen:
            dropped.append({
                "filename": it["filename"], "rel_path": it["rel_path"],
                "kept_rel_path": seen[key]["rel_path"],
            })
            continue
        seen[key] = it
        kept.append(it)
    return kept, dropped


def group_phase(items: list[dict], args) -> dict:
    parent = list(range(len(items)))
    comp_size = [1] * len(items)

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    edges: list[tuple[int, int, int, str]] = []
    same_moment_pairs: list[tuple[int, int, float]] = []
    tier2_edges: list[tuple[float, int, int, str]] = []
    people_warnings: list[dict] = []

    def union(i: int, j: int, tier: int, reason: str):
        ri, rj = find(i), find(j)
        edges.append((i, j, tier, reason))
        if ri != rj:
            parent[ri] = rj
            comp_size[rj] += comp_size[ri]

    def people_ref(i: int) -> dict:
        return {"item_id": items[i]["item_id"], "filename": items[i]["filename"]}

    sha_groups: dict[str, list[int]] = defaultdict(list)
    for i, it in enumerate(items):
        sha_groups[it["sha256"]].append(i)
    for idxs in sha_groups.values():
        for k in range(1, len(idxs)):
            union(idxs[0], idxs[k], 1, "exact_duplicate")

    cos_floor = min(0.70, args.same_moment_clip - 0.02)
    ham_floor = max(16, args.phash_threshold)
    for i, j in candidate_pairs(items, cos_floor, ham_floor):
        a, b = items[i], items[j]
        if a["sha256"] == b["sha256"]:
            continue
        ham = int(np.sum(a["phash"] != b["phash"]))
        cos = float(a["embedding"] @ b["embedding"]) if a["embedding"] is not None else None
        dt_sec = None
        if a["datetime"] and b["datetime"]:
            dt_sec = abs((datetime.fromisoformat(a["datetime"]) - datetime.fromisoformat(b["datetime"])).total_seconds())
        # --- パターンA: 同じ写真の二重アップロード ---
        # pHash は粗い指紋（低周波の構図）しか見ないため、同じ構図を
        # 別タイミングで撮った写真でも距離0になり得る（2022-G28 の誤判定:
        # ham=0 でも CLIP 0.867、画素差分は平均47/255）。pHash 単独では
        # 決めず、CLIP の裏付けを必須とする。
        dup_upload = (
            (ham <= 10 and cos is not None and cos >= 0.95)
            or (cos is not None and cos >= 0.99)
            or (cos is None and ham <= 4)
            or (
                cos is not None
                and cos >= 0.90
                and a["width"] == b["width"]
                and a["height"] == b["height"]
                and dt_sec is not None
                and dt_sec <= 1
            )
        )
        if dup_upload and a["filename"] != b["filename"]:
            union(i, j, 1, "duplicate_upload_candidate")
            continue
        # Tier1 の pHash 経路も、CLIP が測れている場合は裏付けを必須とする
        if (cos is not None and cos >= args.clip_tier1) or (
            ham <= args.phash_threshold and (cos is None or cos >= 0.90)
        ):
            union(i, j, 1, "visual_near_duplicate")
            continue
        if cos is None:
            continue
        # --- パターンB: 同じタイミングで他の人が撮った「同じ写真」（別枠の提案） ---
        if (
            dt_sec is not None
            and dt_sec <= args.same_moment_sec
            and cos >= args.same_moment_clip
            and a["seq_prefix"] != b["seq_prefix"]
        ):
            if faces_mismatch(a["faces"], b["faces"]):
                people_warnings.append({"a": people_ref(i), "b": people_ref(j), "kind": "same_moment", "cos": round(cos, 3)})
            same_moment_pairs.append((i, j, round(cos, 3)))
            continue
        if cos >= args.clip_tier2:
            near_time = dt_sec is not None and dt_sec <= args.time_window_sec
            near_seq = (
                a["seq_prefix"] == b["seq_prefix"]
                and a["seq_num"] is not None
                and b["seq_num"] is not None
                and abs(a["seq_num"] - b["seq_num"]) <= args.seq_window
            )
            if near_time or near_seq:
                if faces_mismatch(a["faces"], b["faces"]):
                    people_warnings.append({"a": people_ref(i), "b": people_ref(j), "kind": "burst", "cos": round(cos, 3)})
                tier2_edges.append((cos, i, j, "burst"))

    # ---- 連鎖防止: Tier2は類似度の高い順に適用し、合体後のサイズが上限を超える合体はしない ----
    tier2_applied = tier2_blocked = 0
    tier2_edges.sort(key=lambda e: -e[0])
    for _cos, i, j, reason in tier2_edges:
        ri, rj = find(i), find(j)
        if ri == rj:
            edges.append((i, j, 2, reason))
            tier2_applied += 1
        elif comp_size[ri] + comp_size[rj] > args.max_group_size:
            tier2_blocked += 1
        else:
            union(i, j, 2, reason)
            tier2_applied += 1
    print(f"tier2 edges: applied={tier2_applied} blocked_by_cap={tier2_blocked} (max_group_size={args.max_group_size})")

    comp: dict[int, list[int]] = defaultdict(list)
    for i in range(len(items)):
        comp[find(i)].append(i)

    # ---- 時刻ギャップ分割 ----
    split_count = 0
    final_comps: list[list[int]] = []
    for members in comp.values():
        if len(members) < 2:
            continue
        timed = sorted(
            (datetime.fromisoformat(items[i]["datetime"]), i) for i in members if items[i]["datetime"] is not None
        )
        if len(timed) >= 2:
            runs: list[list[int]] = [[timed[0][1]]]
            for (prev_dt, _), (cur_dt, cur_i) in zip(timed, timed[1:]):
                if (cur_dt - prev_dt).total_seconds() > args.group_gap_sec:
                    runs.append([cur_i])
                else:
                    runs[-1].append(cur_i)
            if len(runs) > 1:
                split_count += len(runs) - 1
                untimed = [i for i in members if items[i]["datetime"] is None]
                if untimed:
                    largest = max(runs, key=len)
                    largest.extend(untimed)
                final_comps.extend(r for r in runs if len(r) >= 2)
                continue
        final_comps.append(members)
    print(f"groups after time-gap split: {len(final_comps)} (splits={split_count}, gap={args.group_gap_sec}s)")

    groups, excluded = [], []
    id2idx = {it["item_id"]: k for k, it in enumerate(items)}

    def _has_large_face(idx: int) -> bool:
        return any(f[2] >= 0.08 for f in (items[idx]["faces"] or []))
    multi = [sorted(v) for v in final_comps if len(v) >= 2]
    multi.sort(key=lambda idxs: (items[idxs[0]]["datetime"] or "9999", items[idxs[0]]["filename"]))
    for n, idxs in enumerate(multi, 1):
        members = sorted((items[i] for i in idxs), key=lambda m: m["size_bytes"])
        keep = members[0]
        savings = round(sum(m["size_kb"] for m in members) - keep["size_kb"], 1)
        first_dt = next((m["datetime"] for m in members if m["datetime"]), None)
        member_set = set(idxs)
        grp_edges = [e for e in edges if e[0] in member_set and e[1] in member_set]
        reasons = sorted({e[3] for e in grp_edges})

        # 警告は「大きな顔（ポーズ写真級）のペアで配置が食い違う」場合だけ立てる。
        # 小さな顔同士の食い違いは移動・検出揺れが支配的で、警告が氾濫するため
        people_warning = any(
            id2idx[w["a"]["item_id"]] in member_set
            and id2idx[w["b"]["item_id"]] in member_set
            and _has_large_face(id2idx[w["a"]["item_id"]])
            and _has_large_face(id2idx[w["b"]["item_id"]])
            for w in people_warnings
        )
        dts = sorted(m["datetime"] for m in members if m["datetime"])
        span_sec = (
            (datetime.fromisoformat(dts[-1]) - datetime.fromisoformat(dts[0])).total_seconds() if len(dts) >= 2 else 0
        )
        g = {
            "group_id": f"{args.label}-G{n:02d}",
            "month": int(first_dt[5:7]) if first_dt else None,
            "date": first_dt[:10] if first_dt else None,
            "tier": min((e[2] for e in grp_edges), default=2),
            "reasons": reasons,
            "span_sec": int(span_sec),
            "sequence_run": span_sec > 120,
            "duplicate_upload": "duplicate_upload_candidate" in reasons,
            "people_warning": people_warning,
            "members": [
                {
                    "item_id": m["item_id"],
                    "filename": m["filename"],
                    "rel_path": m["rel_path"],
                    "size_kb": m["size_kb"],
                    "size_approx": False,
                    "url": None,
                    "sharpness": m["sharpness"],
                    "datetime": m["datetime"],
                    "thumb": m["thumb"],
                }
                for m in sorted(members, key=lambda m: m["filename"])
            ],
            "keep_filename": keep["filename"],
            "keep_item_id": keep["item_id"],
            "savings_kb": savings,
        }
        if len(idxs) >= 10:
            g["excluded_reason"] = "類似グループ10件以上のため候補外（ユーザールール）"
            excluded.append(g)
        else:
            groups.append(g)

    # ---- Tier3 文脈層 ----
    grouped = {i for idxs in multi for i in idxs}
    timed = [(datetime.fromisoformat(it["datetime"]), i) for i, it in enumerate(items) if i not in grouped and it["datetime"]]
    timed.sort()
    context, cur = [], []
    for dt, i in timed:
        if cur and (dt - cur[-1][0]).total_seconds() > args.context_gap_sec:
            if len(cur) >= 3:
                context.append(cur)
            cur = []
        cur.append((dt, i))
    if len(cur) >= 3:
        context.append(cur)
    context_groups = [
        {
            "date": c[0][0].date().isoformat(),
            "members": [
                {"item_id": items[i]["item_id"], "filename": items[i]["filename"], "size_kb": items[i]["size_kb"], "datetime": items[i]["datetime"], "thumb": items[i]["thumb"]}
                for _dt, i in c
            ],
        }
        for c in context
    ]

    # ---- パターンB出力: 同時刻リンクのクラスタ化（提案） ----
    sm_parent = list(range(len(items)))

    def sm_find(x: int) -> int:
        while sm_parent[x] != x:
            sm_parent[x] = sm_parent[sm_parent[x]]
            x = sm_parent[x]
        return x

    for i, j, _c in same_moment_pairs:
        ri, rj = sm_find(i), sm_find(j)
        if ri != rj:
            sm_parent[ri] = rj
    sm_members: dict[int, list[int]] = defaultdict(list)
    for i, _j, _c in same_moment_pairs:
        sm_members[sm_find(i)].append(i)
        sm_members[sm_find(_j)].append(_j)
    same_moment_groups = []
    for root, members_i in sorted(sm_members.items(), key=lambda kv: min(items[i]["filename"] for i in kv[1])):
        uniq = sorted(set(members_i))
        if len(uniq) < 2:
            continue
        same_moment_groups.append(
            {
                "members": [
                    {
                        "item_id": items[i]["item_id"],
                        "filename": items[i]["filename"],
                        "size_kb": items[i]["size_kb"],
                        "datetime": items[i]["datetime"],
                        "thumb": items[i]["thumb"],
                        "in_candidate_group": i in grouped,
                    }
                    for i in uniq
                ]
            }
        )

    # ---- 不鮮明（モーションフォトは対象外、絶対＋相対ルール） ----
    blur_eligible = [it for it in items if ".mp." not in it["filename"].lower()]
    sharp_vals = sorted(it["sharpness"] for it in blur_eligible)
    p5 = sharp_vals[max(0, int(len(sharp_vals) * 0.05) - 1)] if sharp_vals else 0.0
    blurry = [
        {
            "item_id": it["item_id"],
            "filename": it["filename"],
            "size_kb": it["size_kb"],
            "sharpness": it["sharpness"],
            "thumb": it["thumb"],
            "datetime": it["datetime"],
            "blur_rule": "absolute" if it["sharpness"] < args.blur_absolute else "relative_bottom5pct",
        }
        for it in blur_eligible
        if it["sharpness"] < args.blur_absolute or (it["sharpness"] <= p5 and it["sharpness"] < args.blur_relative_max)
    ]
    blurry.sort(key=lambda b: b["sharpness"])

    return {
        "groups": groups,
        "excluded": excluded,
        "context_groups": context_groups,
        "same_moment_groups": same_moment_groups,
        "people_warnings": people_warnings,
        "blurry": blurry,
        "tier2_applied": tier2_applied,
        "tier2_blocked": tier2_blocked,
    }


# ---------- メイン ----------
def analyze(args) -> dict:
    t0 = time.time()
    date_from = date.fromisoformat(args.date_from) if args.date_from else None
    date_to = date.fromisoformat(args.date_to) if args.date_to else None
    with tempfile.TemporaryDirectory(prefix="gphotos-analyze-") as workdir:
        zip_errors: list[dict] = []
        all_files = collect_files(args.input, workdir, zip_errors)
        thumbs_dir = os.path.join(args.out, "thumbs")
        os.makedirs(thumbs_dir, exist_ok=True)

        videos: list[dict] = []
        image_files: list[tuple[int, str, str]] = []  # (item_id, path, rel_path)
        for path, rel in all_files:
            name = os.path.basename(path)
            ext = os.path.splitext(name)[1].lower()
            size = os.path.getsize(path)
            if ext in VIDEO_EXTS:
                videos.append({"filename": name, "rel_path": rel, "size_kb": round(size / 1024, 1)})
            elif ext in IMAGE_EXTS:
                image_files.append((len(image_files) + 1, path, rel))

        # キャッシュ事前チェック（SHAは親プロセスで計算）
        cache_con = None if args.no_cache else cache_open(args.cache)
        results: dict[int, dict] = {}
        extract_tasks: list[dict] = []
        thumb_tasks: list[dict] = []
        out_of_scope = 0
        cache_hits = 0
        meta: dict[int, dict] = {}
        for item_id, path, rel in image_files:
            size = os.path.getsize(path)
            prefix, seqnum = seq_key(os.path.basename(path))
            meta[item_id] = {
                "item_id": item_id, "filename": os.path.basename(path), "rel_path": rel,
                "size_bytes": size, "size_kb": round(size / 1024, 1),
                "seq_prefix": prefix, "seq_num": seqnum, "path": path,
            }
            sha = hashlib.sha256(open(path, "rb").read()).hexdigest()
            meta[item_id]["sha256"] = sha
            cached = cache_get(cache_con, sha) if cache_con is not None else None
            if cached is not None:
                # 日時はキャッシュの値を使わない。サイドカーの有無など入力側の事情で
                # 変わるため実ファイルから解決し直し、取れた場合だけ上書きする
                # （特徴量だけをキャッシュから再利用する）。
                fresh_dt, fresh_source = resolve_datetime(path)
                if fresh_dt is not None:
                    cached = {**cached, "datetime": fresh_dt.isoformat(),
                              "datetime_source": fresh_source}
                dt = cached["datetime"]
                if dt and (date_from or date_to):
                    d = datetime.fromisoformat(dt).date()
                    if (date_from and d < date_from) or (date_to and d > date_to):
                        out_of_scope += 1
                        results[item_id] = {"status": "out_of_scope", "item_id": item_id, "counted": True}
                        continue
                cache_hits += 1
                results[item_id] = {"status": "cached", "item_id": item_id, **cached}
                thumb_tasks.append({"item_id": item_id, "path": path, "thumbs_dir": thumbs_dir})
            else:
                extract_tasks.append({
                    "item_id": item_id, "path": path, "thumbs_dir": thumbs_dir,
                    "date_from": date_from, "date_to": date_to,
                })

        total_work = len(extract_tasks) + len(thumb_tasks)
        done_work = 0

        def note_progress():
            nonlocal done_work
            done_work += 1
            if done_work % args.progress_every == 0 or done_work == total_work:
                print(f"features: {done_work}/{total_work} (computed {len(extract_tasks)}, cached {cache_hits})", flush=True)

        use_clip = not args.no_clip
        use_faces = not args.no_faces
        if total_work:
            if args.workers <= 1:
                _worker_init(args.model, args.face_model, use_clip, use_faces)
                for t in extract_tasks:
                    r = _extract_one(t)
                    results[t["item_id"]] = r
                    note_progress()
                for t in thumb_tasks:
                    r = _thumb_only(t)
                    prev = results[t["item_id"]]
                    if r["status"] == "ok":
                        prev["thumb"] = r["thumb"]
                    note_progress()
            else:
                with ProcessPoolExecutor(
                    max_workers=args.workers,
                    initializer=_worker_init,
                    initargs=(args.model, args.face_model, use_clip, use_faces),
                ) as ex:
                    futs = {}
                    for t in extract_tasks:
                        futs[ex.submit(_extract_one, t)] = ("extract", t["item_id"])
                    for t in thumb_tasks:
                        futs[ex.submit(_thumb_only, t)] = ("thumb", t["item_id"])
                    for fut in as_completed(futs):
                        kind, iid = futs[fut]
                        r = fut.result()
                        if kind == "extract":
                            results[iid] = r
                        elif r["status"] == "ok":
                            results[iid]["thumb"] = r["thumb"]
                        note_progress()

        items: list[dict] = []
        errors: list[dict] = list(zip_errors)
        for item_id, path, rel in image_files:
            r = results.get(item_id)
            m = meta[item_id]
            if r is None or r["status"] == "error":
                errors.append({"filename": m["filename"], "rel_path": rel, "error": (r or {}).get("error", "unknown")})
                continue
            if r["status"] == "out_of_scope":
                if not r.get("counted"):
                    out_of_scope += 1
                continue
            if r["status"] == "ok" and cache_con is not None:
                cache_put(cache_con, r["sha256"], r)
            items.append({
                **m,
                "width": r["width"], "height": r["height"], "datetime": r["datetime"],
                "datetime_source": r.get("datetime_source"),
                "phash": r["phash"], "embedding": r["embedding"], "sharpness": r["sharpness"],
                "faces": r["faces"], "thumb": r.get("thumb") or f"{item_id:04d}.jpg",
            })
        if cache_con is not None:
            cache_con.commit()
            cache_con.close()
        items, input_duplicates = dedupe_input_duplicates(items)
        datetime_unknown = sum(1 for it in items if it["datetime"] is None)
        t_features = time.time() - t0
        print(f"photos={len(items)} videos={len(videos)} errors={len(errors)} out_of_scope={out_of_scope} datetime_unknown={datetime_unknown} cache_hits={cache_hits}")
        print(f"features phase: {t_features:.1f}s")

        g = group_phase(items, args)
        groups, excluded = g["groups"], g["excluded"]
        total_savings = round(sum(gr["savings_kb"] for gr in groups), 1)
        result = {
            "label": args.label,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "thresholds": {
                "phash_max_distance": args.phash_threshold,
                "clip_tier1_min_cos": args.clip_tier1,
                "clip_tier2_min_cos": args.clip_tier2,
                "time_window_sec": args.time_window_sec,
                "seq_window": args.seq_window,
                "context_gap_sec": args.context_gap_sec,
                "same_moment_sec": args.same_moment_sec,
                "same_moment_clip": args.same_moment_clip,
                "blur_absolute_below": args.blur_absolute,
                "blur_relative_bottom5pct_below": args.blur_relative_max,
                "max_group_size_tier2": args.max_group_size,
                "group_gap_sec": args.group_gap_sec,
                "date_from": args.date_from,
                "date_to": args.date_to,
            },
            "counts": {
                "photos": len(items),
                "videos": len(videos),
                "groups": len(groups),
                "group_members": sum(len(gr["members"]) for gr in groups),
                "excluded_groups": len(excluded),
                "context_groups": len(g["context_groups"]),
                "same_moment_groups": len(g["same_moment_groups"]),
                "people_warnings": len(g["people_warnings"]),
                "tier2_applied": g["tier2_applied"],
                "tier2_blocked_by_cap": g["tier2_blocked"],
                "blurry": len(g["blurry"]),
                "errors": len(errors),
                "out_of_scope": out_of_scope,
                "datetime_unknown": datetime_unknown,
                "datetime_from_filename": sum(1 for it in items if it.get("datetime_source") == "filename"),
                "cache_hits": cache_hits,
                "input_duplicates": len(input_duplicates),
                "savings_kb": total_savings,
            },
            "items": [
                {
                    "item_id": it["item_id"], "filename": it["filename"], "rel_path": it["rel_path"],
                    "size_kb": it["size_kb"], "datetime": it["datetime"],
                    "datetime_source": it.get("datetime_source"),
                    "width": it.get("width"), "height": it.get("height"),
                    "sharpness": it["sharpness"],
                    "faces": it["faces"], "thumb": it["thumb"], "sha256": it["sha256"],
                }
                for it in items
            ],
            "groups": groups,
            "excluded_groups": excluded,
            "context_groups": g["context_groups"],
            "same_moment_groups": g["same_moment_groups"],
            "people_warnings": g["people_warnings"],
            "blurry": g["blurry"],
            "videos": videos,
            "errors": errors,
            "input_duplicates": input_duplicates,
        }

        os.makedirs(args.out, exist_ok=True)
        out_path = os.path.join(args.out, f"candidates-{args.label}.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1)
        md = [
            f"# 解析概要 {args.label}",
            "",
            f"- 写真: {len(items)}件 / 動画: {len(videos)}件（対象外として分離） / 読み取りエラー: {len(errors)}件",
            f"- 期間外: {out_of_scope}件 / 日時不明: {datetime_unknown}件 / 特徴量キャッシュ再利用: {cache_hits}件",
            f"- 入力の重複（同名・同一内容を1件に畳んだ）: {len(input_duplicates)}件",
            f"- 候補グループ: {len(groups)}組・{result['counts']['group_members']}件（Tier1確実 {sum(1 for gr in groups if gr['tier'] == 1)}組 / Tier2連写 {sum(1 for gr in groups if gr['tier'] == 2)}組）",
            f"- 節約見込み: 約 {total_savings / 1024:.1f} MB",
            f"- 候補外（10件以上）: {len(excluded)}組",
            f"- 文脈層クラスタ（候補外）: {len(g['context_groups'])}件",
            f"- 人物が異なる可能性の警告: {len(g['people_warnings'])}ペア（該当グループは既定で全て残す）",
            f"- 不鮮明候補: {len(g['blurry'])}件",
            "",
        ]
        with open(os.path.join(args.out, "overview.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(md))
        print("\n".join(md))
        print(f"grouping phase: {time.time() - t0 - t_features:.1f}s / total {time.time() - t0:.1f}s")
        print(f"wrote: {out_path}")
        return result


def main():
    ap = argparse.ArgumentParser(description="Googleフォト整理ツール 解析CLI")
    ap.add_argument("--input", action="append", required=True, help="入力フォルダ/ZIP（複数可）")
    ap.add_argument("--out", required=True, help="出力ディレクトリ")
    ap.add_argument("--label", required=True, help="出力ファイル名の接頭辞（例: 2022）")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--face-model", default=DEFAULT_FACE_MODEL)
    ap.add_argument("--no-clip", action="store_true", help="CLIPを使わない（pHashのみ）")
    ap.add_argument("--no-faces", action="store_true", help="顔検出と人物ゲートを無効化")
    ap.add_argument("--workers", type=int, default=4, help="特徴量抽出の並列ワーカー数")
    ap.add_argument("--cache", default=DEFAULT_CACHE, help="特徴量キャッシュDBのパス")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--progress-every", type=int, default=20)
    ap.add_argument("--date-from", default=None, help="対象開始日 YYYY-MM-DD（撮影日基準）")
    ap.add_argument("--date-to", default=None, help="対象終了日 YYYY-MM-DD（同上）")
    ap.add_argument("--phash-threshold", type=int, default=6)
    ap.add_argument("--clip-tier1", type=float, default=0.94)
    ap.add_argument("--clip-tier2", type=float, default=0.86)
    ap.add_argument("--time-window-sec", type=int, default=300)
    ap.add_argument("--seq-window", type=int, default=10)
    ap.add_argument("--context-gap-sec", type=int, default=600)
    ap.add_argument("--same-moment-sec", type=int, default=120)
    ap.add_argument("--same-moment-clip", type=float, default=0.72)
    ap.add_argument("--blur-threshold", type=float, default=50.0, help="互換用（未使用）")
    ap.add_argument("--max-group-size", type=int, default=9, help="Tier2連鎖防止: 合体後のグループ上限")
    ap.add_argument("--group-gap-sec", type=int, default=300, help="グループ内時刻ギャップ分割の閾値（秒）。数分おきの撮り直しも候補に残すため300")
    ap.add_argument("--blur-absolute", type=float, default=20.0, help="不鮮明: この値未満は無条件で候補")
    ap.add_argument("--blur-relative-max", type=float, default=35.0, help="不鮮明: 下位5％かつこの値未満も候補")
    args = ap.parse_args()
    if not args.no_clip and not os.path.isfile(args.model):
        print(f"error: CLIPモデルがありません: {args.model}", file=sys.stderr)
        sys.exit(2)
    analyze(args)


if __name__ == "__main__":
    main()

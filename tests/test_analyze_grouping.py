"""解析CLI（analyze.py）のグルーピング規則のテスト。

過去に実際に起きた誤判定（2022-G28: pHash距離0でも別タイミングの写真を
重複と決めつけた）の回帰テストを含む。
"""
import argparse
import math
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import analyze  # noqa: E402


def make_args(**over):
    base = dict(
        phash_threshold=6, clip_tier1=0.94, clip_tier2=0.86, time_window_sec=300,
        seq_window=10, context_gap_sec=600, same_moment_sec=120, same_moment_clip=0.72,
        max_group_size=9, group_gap_sec=300, blur_absolute=20.0, blur_relative_max=35.0,
        label="TEST",
    )
    base.update(over)
    return argparse.Namespace(**base)


def emb_cos(c, dim=4):
    """単位ベクトル [1,0,...] との cos が c になるベクトル。"""
    v = np.zeros(dim)
    v[0] = c
    v[1] = math.sqrt(max(0.0, 1 - c * c))
    return v


E1 = np.array([1.0, 0.0, 0.0, 0.0])


def make_item(item_id, filename="IMG_0001.jpg", sha=None, size_kb=100.0, dt=None,
              emb=None, ham_flips=(), faces=None, sharpness=100.0):
    ph = np.zeros(64, dtype=bool)
    for b in ham_flips:
        ph[b] = True
    prefix, num = analyze.seq_key(filename)
    return {
        "item_id": item_id, "filename": filename, "rel_path": filename,
        "size_bytes": int(size_kb * 1024), "size_kb": size_kb,
        "seq_prefix": prefix, "seq_num": num,
        "sha256": sha or f"sha{item_id}", "width": 100, "height": 100,
        "datetime": dt, "phash": ph, "embedding": emb, "sharpness": sharpness,
        "faces": faces, "thumb": f"{item_id:04d}.jpg",
    }


class GroupPhaseTest(unittest.TestCase):
    def test_exact_duplicate_keeps_smallest(self):
        items = [
            make_item(1, "IMG_0001.jpg", sha="X", size_kb=300.0),
            make_item(2, "IMG_0002.jpg", sha="X", size_kb=100.0),
        ]
        g = analyze.group_phase(items, make_args())
        self.assertEqual(len(g["groups"]), 1)
        grp = g["groups"][0]
        self.assertEqual(grp["keep_item_id"], 2)
        self.assertEqual(grp["savings_kb"], 300.0)
        self.assertFalse(grp["duplicate_upload"])

    def test_duplicate_upload_pattern_a(self):
        items = [
            make_item(1, "IMG_0001.jpg", emb=E1),
            make_item(2, "IMG_0002.jpg", emb=emb_cos(0.97), ham_flips=(0, 1)),
        ]
        g = analyze.group_phase(items, make_args())
        self.assertEqual(len(g["groups"]), 1)
        self.assertTrue(g["groups"][0]["duplicate_upload"])

    def test_phash_alone_is_not_duplicate(self):
        # pHash距離0でも CLIP 0.867 のペアは別タイミングの撮影として扱い、
        # 重複にも候補グループにもならないこと。
        items = [
            make_item(1, "LINE_a.jpg", emb=E1),
            make_item(2, "LINE_b.jpg", emb=emb_cos(0.867)),
        ]
        g = analyze.group_phase(items, make_args())
        self.assertEqual(g["groups"], [])
        self.assertEqual(g["excluded"], [])

    def test_tier1_by_clip(self):
        items = [
            make_item(1, "IMG_0001.jpg", emb=E1),
            make_item(2, "IMG_0002.jpg", emb=emb_cos(0.95), ham_flips=tuple(range(40))),
        ]
        g = analyze.group_phase(items, make_args())
        self.assertEqual(len(g["groups"]), 1)
        self.assertEqual(g["groups"][0]["tier"], 1)

    def test_ten_or_more_excluded(self):
        items = [make_item(i + 1, f"IMG_{i + 1:04d}.jpg", sha="X") for i in range(11)]
        g = analyze.group_phase(items, make_args())
        self.assertEqual(g["groups"], [])
        self.assertEqual(len(g["excluded"]), 1)

    def test_tier2_group_size_cap(self):
        # 互いの cos が 0.90（Tier2帯）になる5枚。合体は上限3で止まること。
        items = []
        for i in range(5):
            v = np.zeros(8)
            v[0] = math.sqrt(0.9)
            v[i + 1] = math.sqrt(0.1)
            items.append(make_item(i + 1, f"IMG_{1001 + i}.jpg", emb=v, dt="2022-01-01T10:00:00"))
        g = analyze.group_phase(items, make_args(max_group_size=3))
        self.assertTrue(g["groups"])
        for grp in g["groups"]:
            self.assertLessEqual(len(grp["members"]), 3)

    def test_time_gap_split(self):
        items = [
            make_item(1, "IMG_0001.jpg", sha="X", dt="2022-01-01T10:00:00"),
            make_item(2, "IMG_0002.jpg", sha="X", dt="2022-01-01T10:00:10"),
            make_item(3, "IMG_0003.jpg", sha="X", dt="2022-01-01T10:16:40"),
            make_item(4, "IMG_0004.jpg", sha="X", dt="2022-01-01T10:16:50"),
        ]
        g = analyze.group_phase(items, make_args())
        self.assertEqual(len(g["groups"]), 2)

    def test_same_moment_proposal(self):
        items = [
            make_item(1, "IMG_0001.jpg", emb=E1, dt="2022-01-01T10:00:00"),
            make_item(2, "DSC_0002.jpg", emb=emb_cos(0.80), dt="2022-01-01T10:00:30"),
        ]
        g = analyze.group_phase(items, make_args())
        self.assertEqual(g["groups"], [])
        self.assertEqual(len(g["same_moment_groups"]), 1)
        ids = {m["item_id"] for m in g["same_moment_groups"][0]["members"]}
        self.assertEqual(ids, {1, 2})

    def test_people_warning_flag(self):
        faces_a = [[0.05, 0.05, 0.2, 0.2], [0.55, 0.05, 0.2, 0.2]]
        faces_b = [[0.05, 0.55, 0.2, 0.2], [0.55, 0.55, 0.2, 0.2]]
        items = [
            make_item(1, "IMG_0001.jpg", emb=E1, dt="2022-01-01T10:00:00", faces=faces_a),
            # 人物ゲートは Tier2 リンクに適用される。Tier1（pHash経路）に入らないよう
            # ham を閾値より大きくし、cos は Tier2 帯（0.86〜0.94）に置く
            make_item(2, "IMG_0002.jpg", emb=emb_cos(0.90), ham_flips=tuple(range(10)), dt="2022-01-01T10:00:10", faces=faces_b),
        ]
        g = analyze.group_phase(items, make_args())
        self.assertEqual(len(g["groups"]), 1)
        self.assertTrue(g["groups"][0]["people_warning"])
        self.assertGreaterEqual(len(g["people_warnings"]), 1)

    def test_blur_rules(self):
        items = [
            make_item(1, "a.jpg", sharpness=10.0),
            make_item(2, "b.MP.jpg", sharpness=5.0),
            make_item(3, "c.jpg", sharpness=500.0),
        ]
        g = analyze.group_phase(items, make_args())
        names = {b["filename"] for b in g["blurry"]}
        self.assertEqual(names, {"a.jpg"})


class FacesMismatchTest(unittest.TestCase):
    def test_no_faces_no_warning(self):
        self.assertFalse(analyze.faces_mismatch(None, None))
        self.assertFalse(analyze.faces_mismatch([[0.1, 0.1, 0.2, 0.2]], None))

    def test_single_face_no_warning(self):
        a = [[0.05, 0.05, 0.2, 0.2]]
        b = [[0.6, 0.6, 0.2, 0.2]]
        self.assertFalse(analyze.faces_mismatch(a, b))

    def test_matching_centers_no_warning(self):
        a = [[0.05, 0.05, 0.2, 0.2], [0.55, 0.05, 0.2, 0.2]]
        b = [[0.06, 0.06, 0.2, 0.2], [0.56, 0.04, 0.2, 0.2]]
        self.assertFalse(analyze.faces_mismatch(a, b))

    def test_mismatched_centers_warn(self):
        a = [[0.05, 0.05, 0.2, 0.2], [0.55, 0.05, 0.2, 0.2]]
        b = [[0.05, 0.55, 0.2, 0.2], [0.55, 0.55, 0.2, 0.2]]
        self.assertTrue(analyze.faces_mismatch(a, b))


class SeqKeyTest(unittest.TestCase):
    def test_seq_key(self):
        self.assertEqual(analyze.seq_key("IMG_1234.jpg"), ("IMG_", 1234))
        # 連番が無い場合は、渡されたファイル名そのものが接頭辞になる（現行仕様）
        self.assertEqual(analyze.seq_key("photo.jpg"), ("photo.jpg", None))


class FilenameDatetimeTest(unittest.TestCase):
    def test_compact_with_time(self):
        self.assertEqual(
            analyze.filename_datetime("IMG_20210529_195932.jpg"),
            analyze.datetime(2021, 5, 29, 19, 59, 32),
        )

    def test_screenshot_style(self):
        self.assertEqual(
            analyze.filename_datetime("Screenshot_2021-05-29-19-59-32-123.jpg"),
            analyze.datetime(2021, 5, 29, 19, 59, 32),
        )

    def test_date_only(self):
        self.assertEqual(
            analyze.filename_datetime("photo_20211010.jpg"),
            analyze.datetime(2021, 10, 10),
        )

    def test_no_date(self):
        self.assertIsNone(analyze.filename_datetime("IMG_5388.JPG"))
        self.assertIsNone(analyze.filename_datetime("IMG_2021052.jpg"))
        # 日付と時刻が区切りなく続く名前は、日付だけを誤って拾わない
        self.assertIsNone(analyze.filename_datetime("IMG_20210529195932.jpg"))

    def test_invalid_date_rejected(self):
        self.assertIsNone(analyze.filename_datetime("IMG_20211301.jpg"))

    def test_future_date_rejected(self):
        # 未来の日付は撮影日ではあり得ないので採用しない
        self.assertIsNone(analyze.filename_datetime("IMG_20990101_120000.jpg"))


class ResolveDatetimeTest(unittest.TestCase):
    """Takeout サイドカーの日時の解決。

    - '.supplemental-metadata.json' 形式のサイドカー名でも見つけること。
    - photoTakenTime は UTC の epoch 秒。Googleフォトの表示（利用者の
      タイムゾーン）に合わせ、ローカル時刻に変換すること
      （以前は UTC のままで、表示と9時間ずれていた）。
    """

    def test_sidecar_supplemental_metadata_local_time(self):
        import json as _json
        import tempfile
        from datetime import datetime as _dt, timezone as _tz
        from PIL import Image as _Image

        ts = int(_dt(2025, 4, 12, 1, 27, 26, tzinfo=_tz.utc).timestamp())
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "UUID-TEST.jpeg")
            _Image.new("RGB", (8, 8)).save(p, "JPEG")
            with open(p + ".supplemental-metadata.json", "w", encoding="utf-8") as f:
                _json.dump({"photoTakenTime": {"timestamp": str(ts)}}, f)
            dt, source = analyze.resolve_datetime(p)
        self.assertEqual(source, "sidecar")
        self.assertEqual(dt, _dt.fromtimestamp(ts))



class DedupeInputDuplicatesTest(unittest.TestCase):
    """入力の重複（同名・同一内容）の畳み込み。同じライブラリ項目を
    二重に取り込んだファイルが「重複アップロード」と誤判定され、
    実在しないもう1枚を削除対象にする事故を防ぐ。"""

    def item(self, filename, sha, rel):
        return {"filename": filename, "sha256": sha, "rel_path": rel}

    def test_same_name_same_content_collapses(self):
        items = [self.item("a.jpg", "S1", "src0/a.jpg"),
                 self.item("a.jpg", "S1", "src1/a.jpg"),
                 self.item("b.jpg", "S2", "src1/b.jpg")]
        kept, dropped = analyze.dedupe_input_duplicates(items)
        self.assertEqual([i["rel_path"] for i in kept], ["src0/a.jpg", "src1/b.jpg"])
        self.assertEqual(len(dropped), 1)
        self.assertEqual(dropped[0]["kept_rel_path"], "src0/a.jpg")

    def test_same_content_different_name_is_kept(self):
        items = [self.item("a.jpg", "S1", "src0/a.jpg"),
                 self.item("a (1).jpg", "S1", "src0/a (1).jpg")]
        kept, dropped = analyze.dedupe_input_duplicates(items)
        self.assertEqual(len(kept), 2)
        self.assertEqual(dropped, [])

    def test_same_name_different_content_is_kept(self):
        items = [self.item("a.jpg", "S1", "src0/a.jpg"),
                 self.item("a.jpg", "S2", "src1/a.jpg")]
        kept, dropped = analyze.dedupe_input_duplicates(items)
        self.assertEqual(len(kept), 2)
        self.assertEqual(dropped, [])

if __name__ == "__main__":
    unittest.main()

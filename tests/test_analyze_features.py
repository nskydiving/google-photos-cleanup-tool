"""特徴量抽出まわりの回帰テスト。

- EXIF の向き（Orientation）を画素に適用すること（適用漏れがあると
  横向き・逆さに表示される）。
- 特徴量キャッシュのヒット時に日時を実ファイルから解決し直すこと
  （キャッシュ済みの日時がサイドカーの日時を隠さないこと）。
"""
import argparse
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)
import analyze  # noqa: E402

from PIL import Image  # noqa: E402


class ExifOrientationTest(unittest.TestCase):
    def test_orientation_applied_to_dimensions_and_thumb(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "rot.jpg")
            im = Image.new("RGB", (40, 20), (200, 30, 30))
            exif = im.getexif()
            exif[274] = 6  # 要・時計回り90度回転（縦向き撮影）
            im.save(p, "JPEG", exif=exif)
            thumbs = os.path.join(d, "thumbs")
            os.makedirs(thumbs)
            r = analyze._extract_one({
                "item_id": 1, "path": p, "thumbs_dir": thumbs,
                "date_from": None, "date_to": None,
            })
            self.assertEqual(r["status"], "ok", r)
            self.assertEqual((r["width"], r["height"]), (20, 40))
            with Image.open(os.path.join(thumbs, r["thumb"])) as t:
                self.assertEqual(t.size, (20, 40))


def make_args(indir, outdir, cache):
    return argparse.Namespace(
        input=[indir], out=outdir, label="t",
        model=analyze.DEFAULT_MODEL, face_model=analyze.DEFAULT_FACE_MODEL,
        no_clip=True, no_faces=True, workers=1, cache=cache, no_cache=False,
        progress_every=20, date_from=None, date_to=None,
        phash_threshold=6, clip_tier1=0.94, clip_tier2=0.86,
        time_window_sec=300, seq_window=10, context_gap_sec=600,
        same_moment_sec=120, same_moment_clip=0.72, blur_threshold=50.0,
        max_group_size=9, group_gap_sec=300,
        blur_absolute=20.0, blur_relative_max=35.0,
    )


class CacheDatetimeTest(unittest.TestCase):
    def test_sidecar_datetime_wins_over_cached_none(self):
        ts = int(datetime(2025, 4, 12, 1, 27, 26, tzinfo=timezone.utc).timestamp())
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "src")
            os.makedirs(src)
            p = os.path.join(src, "UUID-CACHE.jpeg")
            Image.new("RGB", (16, 16), (10, 10, 10)).save(p, "JPEG")
            cache = os.path.join(d, "features.db")
            # 1回目: サイドカーなし（日時は付かない）→ 特徴量がキャッシュされる
            first = analyze.analyze(make_args(src, os.path.join(d, "out1"), cache))
            self.assertIsNone(first["items"][0]["datetime"])
            # サイドカーを追加して同じキャッシュで再解析:
            # キャッシュヒットでも日時だけは実ファイルから解決し直す
            with open(p + ".supplemental-metadata.json", "w", encoding="utf-8") as f:
                json.dump({"photoTakenTime": {"timestamp": str(ts)}}, f)
            second = analyze.analyze(make_args(src, os.path.join(d, "out2"), cache))
            item = second["items"][0]
            self.assertEqual(item["datetime_source"], "sidecar")
            self.assertEqual(item["datetime"], datetime.fromtimestamp(ts).isoformat())


if __name__ == "__main__":
    unittest.main()

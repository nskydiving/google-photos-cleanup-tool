"""analyze() 全体の統合テスト（PoC で実証した配線の回帰防止）。

部品（グルーピング・特徴量）のテストでは届かない、analyze() 本体の配線:
- 複数入力にまたがる同名・同一内容ファイルの畳み込みが効き、
  畳んだ1件が自分自身とグループを作らないこと
- 壊れたファイルが errors に記録され、処理が落ちないこと
- 期間フィルタがファイル名日時にも効き、日時なしは仕様どおり残ること

CLIP なし（pHash のみ）・顔検出なしで軽く回す。
"""
import argparse
import io
import os
import random
import sys
import tempfile
import unittest
import zipfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)
import analyze  # noqa: E402

from PIL import Image  # noqa: E402


def noise_image(seed):
    rnd = random.Random(seed)
    data = bytes(rnd.randrange(256) for _ in range(64 * 48 * 3))
    return Image.frombytes("RGB", (64, 48), data)


def make_args(inputs, outdir, cache, date_from=None, date_to=None):
    return argparse.Namespace(
        input=inputs, out=outdir, label="itest",
        model=analyze.DEFAULT_MODEL, face_model=analyze.DEFAULT_FACE_MODEL,
        no_clip=True, no_faces=True, workers=1, cache=cache, no_cache=False,
        progress_every=20, date_from=date_from, date_to=date_to,
        phash_threshold=6, clip_tier1=0.94, clip_tier2=0.86,
        time_window_sec=300, seq_window=10, context_gap_sec=600,
        same_moment_sec=120, same_moment_clip=0.72, blur_threshold=50.0,
        max_group_size=9, group_gap_sec=300,
        blur_absolute=20.0, blur_relative_max=35.0,
    )


def _jpeg_bytes(img):
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    return buf.getvalue()


class AnalyzeIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.a = os.path.join(self.tmp, "a")
        self.b = os.path.join(self.tmp, "b")
        os.makedirs(self.a)
        os.makedirs(self.b)
        dup = noise_image(1)
        dup.save(os.path.join(self.a, "dup.jpg"), "JPEG")
        dup.save(os.path.join(self.b, "dup.jpg"), "JPEG")  # 同名・同一バイト
        noise_image(2).save(os.path.join(self.b, "other.jpg"), "JPEG")
        noise_image(3).save(os.path.join(self.a, "Screenshot_20210529-195932.jpg"), "JPEG")
        with open(os.path.join(self.a, "broken.jpg"), "wb") as f:
            f.write(b"this is not a jpeg")
        self.cache = os.path.join(self.tmp, "features.db")

    def test_zip_entry_errors_do_not_abort(self):
        # ZIP の1エントリを取り出せなくても、残りは返り、エラーとして記録されること
        # （Windows で使えないファイル名のエントリを想定し、ここではファイルの下の階層で再現する）
        src = os.path.join(self.tmp, "bad.zip")
        good = _jpeg_bytes(noise_image(7))
        with zipfile.ZipFile(src, "w") as z:
            z.writestr("good.jpg", good)
            z.writestr("good.jpg/child.jpg", good)
        errors_out = []
        workdir = os.path.join(self.tmp, "work")
        os.makedirs(workdir)
        files = analyze.collect_files([src], workdir, errors_out)
        self.assertEqual([os.path.basename(p) for p, _ in files], ["good.jpg"])
        self.assertEqual(len(errors_out), 1)
        self.assertEqual(errors_out[0]["filename"], "child.jpg")

    def run_analyze(self, label, **kw):
        out = os.path.join(self.tmp, label)
        return analyze.analyze(make_args([self.a, self.b], out, self.cache, **kw))

    def test_inputs_deduped_and_errors_recorded(self):
        result = self.run_analyze("out1")
        counts = result["counts"]
        self.assertEqual(counts["input_duplicates"], 1)
        names = sorted(i["filename"] for i in result["items"])
        self.assertEqual(names, ["Screenshot_20210529-195932.jpg", "dup.jpg", "other.jpg"])
        self.assertEqual(counts["photos"], 3)
        self.assertEqual(len(result["errors"]), 1)
        # 畳み込まれた1件は、自分自身と重複グループを作らない
        self.assertEqual(result["groups"], [])

    def test_date_filter_applies_to_filename_datetime(self):
        result = self.run_analyze("out2", date_from="2022-01-01", date_to="2022-12-31")
        self.assertEqual(result["counts"]["out_of_scope"], 1)
        names = sorted(i["filename"] for i in result["items"])
        self.assertEqual(names, ["dup.jpg", "other.jpg"])  # 日時なしは仕様どおり残る
        self.assertEqual(result["counts"]["input_duplicates"], 1)


if __name__ == "__main__":
    unittest.main()

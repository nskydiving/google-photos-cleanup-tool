"""e2e: 実サーバーを起動し、HTTP越しに作成→解析→状態取得→削除リスト書き出しを通す。

検証する流れ:
- 入力ごとの batch（取得した時期・まとまり）が、状態取得の items と削除リストの locator に届く
- ファイル名の日付（Screenshot_20210529-195932）が datetime_source="filename" で拾われる
- 削除リストの各アイテムに寸法と locator.group_filenames / thumb_url が入る

DB・実行フォルダ・特徴量キャッシュは一時ディレクトリに差し替える（実データには触らない）。
解析は実物の analyze.py をサブプロセスで使うため、モデル読み込みを含めて数十秒かかる。
"""
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)
sys.path.insert(0, os.path.join(REPO_ROOT, "app"))
import server  # noqa: E402

from PIL import Image  # noqa: E402


def jpeg_bytes(color, size=(64, 48)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


class E2EWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        server.DB_PATH = os.path.join(self.tmp, "app.db")
        server.RUNS_DIR = os.path.join(self.tmp, "runs")
        server.FEATURES_DB = os.path.join(self.tmp, "features.db")
        server.PORT = 18765
        os.makedirs(server.RUNS_DIR, exist_ok=True)
        server.db_init()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", server.PORT), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{server.PORT}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def call(self, method, path, body=None):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json"},
            method=method,
        )
        with urllib.request.urlopen(req) as r:
            return json.load(r)

    def expect_error(self, method, path, body, code):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.call(method, path, body)
        self.assertEqual(cm.exception.code, code)

    def wait_reviewing(self, run_id):
        data = None
        for _ in range(60):
            time.sleep(5)
            data = self.call("GET", f"/api/runs/{run_id}")
            if data["run"]["status"] != "running":
                break
        self.assertEqual(data["run"]["status"], "reviewing", data["run"])
        return data

    def test_batch_free_text(self):
        # batch（取得した時期・まとまり）は自由な文字列を許可し、長すぎる値だけを拒否する
        src = os.path.join(self.tmp, "one.jpg")
        with open(src, "wb") as f:
            f.write(jpeg_bytes((10, 10, 10)))
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.call("POST", "/api/runs", {
                "label": "BAD", "inputs": [{"path": src, "batch": "あ" * 101}], "options": {},
            })
        self.assertEqual(cm.exception.code, 400)
        created = self.call("POST", "/api/runs", {
            "label": "FREE", "inputs": [{"path": src, "batch": "結婚式アルバム"}], "options": {},
        })
        data = self.wait_reviewing(created["run_id"])
        desc = json.loads(data["run"]["input_desc"])
        inputs = desc["inputs"] if isinstance(desc, dict) else desc
        self.assertEqual(inputs[0]["batch"], "結婚式アルバム")
        self.call("DELETE", f"/api/runs/{created['run_id']}")

    def test_full_workflow_with_batch(self):
        src = os.path.join(self.tmp, "src")
        os.makedirs(src)
        # 同一バイトの2枚（重複アップロードになる）と、日付なしの1枚を ZIP に入れる
        dup = jpeg_bytes((200, 30, 30))
        zip_path = os.path.join(src, "may.zip")
        with zipfile.ZipFile(zip_path, "w") as z:
            z.writestr("IMG_9001.jpg", dup)
            z.writestr("IMG_9002.jpg", dup)
            z.writestr("IMG_9003.jpg", jpeg_bytes((30, 30, 200)))
        # ファイル名に日付を持つスクリーンショット風の1枚（単独ファイル）
        shot_path = os.path.join(src, "Screenshot_20210529-195932.jpg")
        with open(shot_path, "wb") as f:
            f.write(jpeg_bytes((30, 200, 30)))

        created = self.call("POST", "/api/runs", {
            "label": "E2E",
            "inputs": [
                {"path": zip_path, "batch": "2021-05"},
                {"path": shot_path, "batch": "2021-05"},
            ],
            "options": {"date_from": "2021-01-01", "date_to": "2021-12-31"},
        })
        run_id = created["run_id"]

        data = self.wait_reviewing(run_id)

        items = {i["filename"]: i for i in data["candidates"]["items"]}
        self.assertEqual(len(items), 4)
        # batch が状態取得の items に届いている
        for i in items.values():
            self.assertEqual(i.get("batch"), "2021-05", i["filename"])
            self.assertIsNotNone(i.get("width"), i["filename"])
        # ファイル名の日付が推定として拾われている
        shot = items["Screenshot_20210529-195932.jpg"]
        self.assertEqual(shot["datetime"], "2021-05-29T19:59:32")
        self.assertEqual(shot["datetime_source"], "filename")
        # 重複グループができている
        self.assertTrue(data["candidates"]["groups"])

        exp = self.call("POST", f"/api/runs/{run_id}/export", {})
        dl = json.load(open(exp["file"], encoding="utf-8"))
        self.assertTrue(dl["items"])
        for item in dl["items"]:
            self.assertIsNotNone(item["width"])
            self.assertIsNotNone(item["height"])
            self.assertEqual(item["locator"]["batch"], "2021-05")
            self.assertTrue(item["locator"]["thumb_url"].endswith(".jpg"))
            self.assertIn(item["filename"], item["locator"]["group_filenames"])
        # 書き出し後は承認済みになる
        after = self.call("GET", f"/api/runs/{run_id}")
        self.assertEqual(after["run"]["status"], "approved")

    def test_japanese_label_and_filenames(self):
        # 日本語の名前（ラベル）・ファイル名・batch が、状態取得と削除リストまでそのまま届くこと
        src = os.path.join(self.tmp, "srcjp")
        os.makedirs(src)
        dup = jpeg_bytes((200, 30, 30))
        zip_path = os.path.join(src, "結婚式.zip")
        with zipfile.ZipFile(zip_path, "w") as z:
            z.writestr("結婚式の写真1.jpg", dup)
            z.writestr("結婚式の写真2.jpg", dup)
        created = self.call("POST", "/api/runs", {
            "label": "2026年12月",
            "inputs": [{"path": zip_path, "batch": "結婚式アルバム"}],
            "options": {},
        })
        data = self.wait_reviewing(created["run_id"])
        names = {i["filename"] for i in data["candidates"]["items"]}
        self.assertEqual(names, {"結婚式の写真1.jpg", "結婚式の写真2.jpg"})
        for i in data["candidates"]["items"]:
            self.assertEqual(i.get("batch"), "結婚式アルバム")
        exp = self.call("POST", f"/api/runs/{created['run_id']}/export", {})
        dl = json.load(open(exp["file"], encoding="utf-8"))
        self.assertTrue(dl["items"])
        for item in dl["items"]:
            self.assertEqual(item["locator"]["batch"], "結婚式アルバム")
            self.assertIn(item["filename"], {"結婚式の写真1.jpg", "結婚式の写真2.jpg"})

    def test_approval_state_machine(self):
        # 承認まわりの状態遷移ガード（削除の安全規則）:
        # 未承認では実行結果を記録できない / 承認中は選択変更も再承認もできない /
        # 承認を取り消すと再び変更できる / 実行済みには二重に記録できない
        src = os.path.join(self.tmp, "sm")
        os.makedirs(src)
        dup = jpeg_bytes((120, 120, 30))
        zip_path = os.path.join(src, "pair.zip")
        with zipfile.ZipFile(zip_path, "w") as z:
            z.writestr("IMG_8001.jpg", dup)
            z.writestr("IMG_8002.jpg", dup)
        created = self.call("POST", "/api/runs", {
            "label": "SM", "inputs": [{"path": zip_path}], "options": {},
        })
        run_id = created["run_id"]
        data = self.wait_reviewing(run_id)
        grp = data["candidates"]["groups"][0]
        gid, iid = grp["group_id"], grp["members"][0]["item_id"]

        # 不正な action は 400
        self.expect_error("PUT", f"/api/runs/{run_id}/selections",
                          {"group_id": gid, "item_id": iid, "action": "bogus"}, 400)
        # 未承認では実行結果を記録できない
        self.expect_error("POST", f"/api/runs/{run_id}/executed", {"result": {"results": {}}}, 400)
        # 承認する
        self.call("POST", f"/api/runs/{run_id}/export", {})
        # 承認中は選択変更も再承認もできない
        self.expect_error("PUT", f"/api/runs/{run_id}/selections",
                          {"group_id": gid, "item_id": iid, "action": "keep"}, 400)
        self.expect_error("POST", f"/api/runs/{run_id}/export", {}, 400)
        # 承認を取り消すと再び変更でき、失効した削除リストはファイルごと消える
        run_dir = os.path.join(server.RUNS_DIR, run_id)
        lists = [f for f in os.listdir(run_dir) if f.startswith("delete-list-")]
        self.assertEqual(len(lists), 1)
        self.call("POST", f"/api/runs/{run_id}/unapprove", {})
        self.assertFalse(os.path.exists(os.path.join(run_dir, lists[0])))
        ok = self.call("PUT", f"/api/runs/{run_id}/selections",
                       {"group_id": gid, "item_id": iid, "action": "keep"})
        self.assertTrue(ok["ok"])
        # 再承認 → 実行記録 → 二重記録は不可
        self.call("POST", f"/api/runs/{run_id}/export", {})
        self.call("POST", f"/api/runs/{run_id}/executed", {"result": {"results": {}}})
        self.expect_error("POST", f"/api/runs/{run_id}/executed", {"result": {"results": {}}}, 400)
        after = self.call("GET", f"/api/runs/{run_id}")
        self.assertEqual(after["run"]["status"], "executed")


if __name__ == "__main__":
    unittest.main()

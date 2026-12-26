"""アプリサーバ（app/server.py）の実効状態と削除リスト生成のテスト。

「推奨と違う選択のときだけ手動（user）扱い」という仕様の
回帰テストを含む。DBは一時ファイルを使う（実データには触らない）。
"""
import json
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)
sys.path.insert(0, os.path.join(REPO_ROOT, "app"))
import server  # noqa: E402


def member(item_id, filename, size_kb):
    return {
        "item_id": item_id, "filename": filename, "size_kb": size_kb,
        "datetime": "2022-01-01T10:00:00", "thumb": f"{item_id:04d}.jpg", "rel_path": filename,
    }


def cand(groups=None, moments=None, contexts=None, blurry=None):
    return {
        "groups": groups or [],
        "same_moment_groups": moments or [],
        "context_groups": contexts or [],
        "blurry": blurry or [],
        "items": [],
    }


def group(gid, members, keep_id, **kw):
    g = {
        "group_id": gid, "members": members, "keep_item_id": keep_id,
        "people_warning": False, "sequence_run": False, "duplicate_upload": False,
    }
    g.update(kw)
    return g


class ServerStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        server.DB_PATH = os.path.join(self.tmp, "app.db")
        server.db_init()
        with server.db() as con:
            con.execute(
                "INSERT INTO runs (id, label, status, created_at) VALUES ('T1', 'TEST', 'reviewing', '2026-01-01T00:00:00')"
            )
        with server.db() as con:
            self.run = con.execute("SELECT * FROM runs WHERE id='T1'").fetchone()

    def select(self, gid, item_id, action):
        with server.db() as con:
            con.execute(
                "INSERT INTO selections (run_id, group_id, item_id, action, updated_at) VALUES ('T1', ?, ?, ?, '2026-01-01T00:00:00')",
                (gid, item_id, action),
            )

    def test_defaults(self):
        c = cand(groups=[group("TEST-G01", [member(1, "a.jpg", 100.0), member(2, "b.jpg", 250.0)], keep_id=1)])
        st = server.effective_state(self.run, c)
        acts = st["groups"][0]["actions"]
        self.assertEqual(acts[1], {"action": "keep", "source": "default"})
        self.assertEqual(acts[2], {"action": "delete", "source": "default"})
        self.assertFalse(st["groups"][0]["reviewed"])

    def test_user_source_only_when_different_from_default(self):
        self.select("TEST-G01", 2, "keep")   # 既定 delete → 手動
        self.select("TEST-G01", 1, "keep")   # 既定 keep と同じ → 既定扱い
        c = cand(groups=[group("TEST-G01", [member(1, "a.jpg", 100.0), member(2, "b.jpg", 250.0)], keep_id=1)])
        acts = server.effective_state(self.run, c)["groups"][0]["actions"]
        self.assertEqual(acts[2]["source"], "user")
        self.assertEqual(acts[1]["source"], "default")

    def test_people_warning_defaults_all_keep(self):
        c = cand(groups=[group("TEST-G01", [member(1, "a.jpg", 100.0), member(2, "b.jpg", 250.0)], keep_id=1, people_warning=True)])
        acts = server.effective_state(self.run, c)["groups"][0]["actions"]
        self.assertEqual(acts[1]["action"], "keep")
        self.assertEqual(acts[2]["action"], "keep")

    def test_moment_adoption(self):
        with server.db() as con:
            con.execute(
                "INSERT INTO moment_decisions (run_id, cluster_idx, adopted, group_id, updated_at) VALUES ('T1', 0, 1, 'TEST-SM01', '2026-01-01T00:00:00')"
            )
        c = cand(moments=[{"members": [member(10, "x.jpg", 100.0), member(11, "y.jpg", 400.0)]}])
        st = server.effective_state(self.run, c)
        self.assertEqual([m["group_id"] for m in st["moments"]], ["TEST-SM01"])
        acts = st["groups"][0]["actions"]
        self.assertEqual(acts[10]["action"], "keep")   # 容量最小が推奨keep
        self.assertEqual(acts[11]["action"], "delete")

    def test_context_adoption_defaults_all_keep(self):
        with server.db() as con:
            con.execute(
                "INSERT INTO context_decisions (run_id, cluster_idx, adopted, group_id, updated_at) VALUES ('T1', 0, 1, 'TEST-CT01', '2026-01-01T00:00:00')"
            )
        c = cand(contexts=[{"members": [member(20, "p.jpg", 100.0), member(21, "q.jpg", 400.0)]}])
        acts = server.effective_state(self.run, c)["groups"][0]["actions"]
        self.assertEqual(acts[20]["action"], "keep")
        self.assertEqual(acts[21]["action"], "keep")

    def test_delete_list_basic(self):
        c = cand(groups=[group("TEST-G01", [member(1, "a.jpg", 100.0), member(2, "b.jpg", 250.0)], keep_id=1)])
        st = server.effective_state(self.run, c)
        dl = server.build_delete_list(self.run, c, st)
        self.assertEqual(len(dl["items"]), 1)
        item = dl["items"][0]
        self.assertEqual(item["filename"], "b.jpg")
        self.assertEqual(item["reason"], "similar_burst")
        self.assertEqual(item["keep_filenames"], ["a.jpg"])
        self.assertEqual(dl["summary"]["total_size_kb"], 250.0)

    def test_delete_list_all_delete_has_group_members(self):
        self.select("TEST-G01", 1, "delete")
        c = cand(groups=[group("TEST-G01", [member(1, "a.jpg", 100.0), member(2, "b.jpg", 250.0)], keep_id=1)])
        st = server.effective_state(self.run, c)
        dl = server.build_delete_list(self.run, c, st)
        self.assertEqual(len(dl["items"]), 2)
        for item in dl["items"]:
            self.assertEqual(item["keep_filenames"], [])
            self.assertEqual(sorted(item["group_members"]), ["a.jpg", "b.jpg"])

    def test_delete_list_dedupes_across_groups(self):
        c = cand(groups=[
            group("TEST-G01", [member(1, "a.jpg", 100.0), member(2, "b.jpg", 250.0)], keep_id=1),
            group("TEST-G02", [member(2, "b.jpg", 250.0), member(3, "c.jpg", 50.0)], keep_id=3),
        ])
        st = server.effective_state(self.run, c)
        dl = server.build_delete_list(self.run, c, st)
        ids = [i["item_id"] for i in dl["items"]]
        self.assertEqual(ids.count(2), 1)
        self.assertEqual(len(ids), 1)

    def test_delete_list_blur_decision(self):
        c = cand(blurry=[{"item_id": 9, "filename": "blur.jpg", "size_kb": 80.0, "datetime": "2022-01-01T10:00:00", "thumb": "0009.jpg"}])
        with server.db() as con:
            con.execute(
                "INSERT INTO blur_decisions (run_id, item_id, action, updated_at) VALUES ('T1', 9, 'delete', '2026-01-01T00:00:00')"
            )
        st = server.effective_state(self.run, c)
        dl = server.build_delete_list(self.run, c, st)
        self.assertEqual(len(dl["items"]), 1)
        self.assertEqual(dl["items"][0]["reason"], "blurry")

    def test_delete_list_locator_enrichment(self):
        # 実行時の手がかり: items の寸法と、入力の batch（取得した時期・まとまり）が削除リストに入る
        with server.db() as con:
            con.execute(
                "UPDATE runs SET input_desc=? WHERE id='T1'",
                (json.dumps({
                    "inputs": [{"path": "/x/may.zip", "batch": "2021-05"}],
                    "originals_roots": [{"prefix": "src0", "root": "/x/src0"}],
                }),),
            )
            run = con.execute("SELECT * FROM runs WHERE id='T1'").fetchone()
        m1 = member(1, "a.jpg", 100.0)
        m2 = member(2, "b.jpg", 250.0)
        m2["rel_path"] = "src0/b.jpg"
        m2["datetime"] = None
        c = cand(groups=[group("TEST-G01", [m1, m2], keep_id=1)])
        c["items"] = [{
            "item_id": 2, "filename": "b.jpg", "rel_path": "src0/b.jpg", "size_kb": 250.0,
            "datetime": None, "datetime_source": None, "width": 1706, "height": 960,
            "thumb": "0002.jpg",
        }]
        st = server.effective_state(run, c)
        dl = server.build_delete_list(run, c, st)
        item = dl["items"][0]
        self.assertEqual(item["width"], 1706)
        self.assertEqual(item["height"], 960)
        self.assertEqual(item["locator"]["batch"], "2021-05")
        self.assertEqual(item["locator"]["group_filenames"], ["a.jpg", "b.jpg"])
        self.assertTrue(item["locator"]["thumb_url"].endswith("/runs/T1/thumbs/0002.jpg"))
        # 照合ルール: Googleフォトの表示時刻はファイルの時刻と数秒ずれることがあるため、
        # 日時の許容差（秒）がリストに入る（一律 -2秒ずれのようなケースへの対処）
        self.assertEqual(item["verify"]["datetime_tolerance_sec"], 5)

    def test_delete_list_locator_album_hint(self):
        # Takeout 由来の入力では、rel_path の親フォルダ名（アルバム名）が
        # 削除リストの locator.album に入る。ZIP 直下のファイルは手がかりなし（None）。
        with server.db() as con:
            run = con.execute("SELECT * FROM runs WHERE id='T1'").fetchone()
        m1 = member(1, "a.jpg", 100.0)
        m2 = member(2, "b.jpg", 250.0)
        c = cand(groups=[group("TEST-G01", [m1, m2], keep_id=1)])
        c["items"] = [{
            "item_id": 2, "filename": "b.jpg",
            "rel_path": "takeout.zip!/Takeout/Google Photos/サンプルアルバム/b.jpg",
            "size_kb": 250.0, "datetime": None, "datetime_source": "sidecar",
            "width": 100, "height": 100, "thumb": "0002.jpg",
        }]
        st = server.effective_state(run, c)
        dl = server.build_delete_list(run, c, st)
        self.assertEqual(dl["items"][0]["locator"]["album"], "サンプルアルバム")
        c["items"][0]["rel_path"] = "may.zip!/b.jpg"
        st = server.effective_state(run, c)
        dl = server.build_delete_list(run, c, st)
        self.assertIsNone(dl["items"][0]["locator"]["album"])


class UtilTest(unittest.TestCase):
    def test_slugify(self):
        self.assertEqual(server.slugify("2022"), "2022")
        self.assertEqual(server.slugify("a b/c"), "a-b-c")
        self.assertEqual(server.slugify(""), "")

    def test_json_io_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.json")
            server.write_json_file(p, {"a": 1, "b": "あ"})
            self.assertEqual(server.read_json_file(p), {"a": 1, "b": "あ"})
            self.assertIsNone(server.read_json_file(os.path.join(d, "none.json")))

    def test_executed_actual_kb_counts_done_only(self):
        # 実行済みランの実績容量は、実行結果で done の項目だけを合計する
        with tempfile.TemporaryDirectory() as d:
            old_runs_dir = server.RUNS_DIR
            server.RUNS_DIR = os.path.join(d, "runs")
            try:
                os.makedirs(os.path.join(server.RUNS_DIR, "T1"))
                fp = os.path.join(server.RUNS_DIR, "T1", "delete-list-test.json")
                server.write_json_file(fp, {
                    "summary": {"items": 4, "total_size_kb": 1000.0},
                    "items": [
                        {"id": 1, "item_id": 101, "size_kb": 100.0},
                        {"id": 2, "item_id": 102, "size_kb": 200.0},
                        {"id": 3, "item_id": 103, "size_kb": 300.0},
                        {"id": 4, "item_id": 104, "size_kb": 400.0},
                    ],
                })
                # 実行結果のキーは連番（id）の時期と item_id の時期があるため、両方を混在させる
                server.write_json_file(os.path.join(server.RUNS_DIR, "T1", "delete-result.json"), {
                    "results": {"1": {"status": "done"}, "102": {"status": "skip"}, "3": {"status": "done"}, "104": {"status": "done"}},
                })
                run = {"id": "T1", "export_file": fp}
                self.assertEqual(server.executed_actual_kb(run), 800.0)
                # 実行結果がない場合は、承認された削除リストの合計を返す
                os.remove(os.path.join(server.RUNS_DIR, "T1", "delete-result.json"))
                self.assertEqual(server.executed_actual_kb(run), 1000.0)
            finally:
                server.RUNS_DIR = old_runs_dir


class FrontendBatchContractTest(unittest.TestCase):
    """画面の配線の静的契約: 新規実行フォームが batch（取得した時期・まとまり）を入力欄として持ち、
    作成リクエストに含めて送ること。ブラウザ操作の e2e は持たないため、
    送信ペイロードの形が壊れたらここで気付けるようにする。"""

    def test_app_js_sends_batch(self):
        js = open(os.path.join(REPO_ROOT, "app", "static", "app.js"), encoding="utf-8").read()
        self.assertIn("data-batch", js)
        self.assertIn("batch: p.batch || undefined", js)


class SafeUploadRelTest(unittest.TestCase):
    def test_plain_and_nested(self):
        self.assertEqual(server.safe_upload_rel("a.zip"), "a.zip")
        self.assertEqual(server.safe_upload_rel("folder/sub/b.jpg"), os.path.join("folder", "sub", "b.jpg"))

    def test_traversal_rejected(self):
        self.assertIsNone(server.safe_upload_rel("../evil.jpg"))
        self.assertIsNone(server.safe_upload_rel("folder/../../evil.jpg"))
        self.assertIsNone(server.safe_upload_rel(""))


class HttpApiTest(unittest.TestCase):
    """ハンドラを実際にHTTPで叩くテスト（アップロードの受け取り経路と、解析中の409）。
    DBとアップロード先は一時ディレクトリに差し替え、実データには触らない。"""

    def setUp(self):
        import threading
        from http.server import ThreadingHTTPServer
        self.tmp = tempfile.mkdtemp()
        self._orig_db = server.DB_PATH
        self._orig_upload = server.UPLOAD_DIR
        self._orig_running = server._running["run_id"]
        server.DB_PATH = os.path.join(self.tmp, "app.db")
        server.UPLOAD_DIR = os.path.join(self.tmp, "uploads")
        server.db_init()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        self.th = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        server.DB_PATH = self._orig_db
        server.UPLOAD_DIR = self._orig_upload
        server._running["run_id"] = self._orig_running

    def post(self, path, body=b"", headers=None):
        import http.client
        con = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        con.request("POST", path, body=body, headers=headers or {})
        res = con.getresponse()
        data = res.read()
        con.close()
        return res.status, (json.loads(data) if data else {})

    def test_upload_stores_file(self):
        status, payload = self.post(
            "/api/upload", body=b"JPEGDATA",
            headers={"X-Upload-Id": "testup01", "X-Relpath": "sub/a.jpg"},
        )
        self.assertEqual(status, 200)
        dest = os.path.join(self.tmp, "uploads", "testup01", "sub", "a.jpg")
        self.assertEqual(payload["stored_path"], dest)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), b"JPEGDATA")

    def test_create_run_conflict_while_analyzing(self):
        server._running["run_id"] = "OTHER-RUN"
        status, payload = self.post(
            "/api/runs",
            body=json.dumps({"inputs": [{"path": "/nonexistent.zip"}]}).encode(),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 409)
        self.assertIn("解析中です", payload["error"])



if __name__ == "__main__":
    unittest.main()

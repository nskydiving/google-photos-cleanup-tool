"""execute_delete_list.py の結果照合（result_status_by_item）と、
コマンド動作（record / check / summary）、brief 生成のテスト。

結果ファイルのキーは、リストの id（record で記録）と item_id（アプリ側の
実行記録）の2形式があり、id 空間が重なるため、ファイル全体で優勢な
形式を1つ選んで照合する。
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)
import execute_delete_list as edl  # noqa: E402


def dl(*pairs):
    return {"items": [{"id": i, "item_id": t} for i, t in pairs]}


class ResultStatusByItemTest(unittest.TestCase):
    def test_list_id_convention(self):
        res = {"results": {"1": {"status": "done"}, "2": {"status": "skipped"}}}
        by_item = edl.result_status_by_item(dl((1, 10), (2, 20)), res)
        self.assertEqual(by_item[1]["status"], "done")
        self.assertEqual(by_item[2]["status"], "skipped")

    def test_item_id_convention(self):
        res = {"results": {"10": {"status": "done"}, "20": {"status": "done"}}}
        by_item = edl.result_status_by_item(dl((1, 10), (2, 20)), res)
        self.assertEqual(set(by_item), {1, 2})

    def test_collision_does_not_cross_attribute(self):
        # item 1 has item_id 2, item 2 has id 2: key "2" is ambiguous.
        # Tie goes to the list-id convention, so only item 2 is marked.
        res = {"results": {"2": {"status": "done"}}}
        by_item = edl.result_status_by_item(dl((1, 2), (2, 3)), res)
        self.assertEqual(set(by_item), {2})


def _brief_item(id_, item_id, filename, dt, date, size, keeps=None, loc=None):
    return {
        "id": id_, "item_id": item_id, "action": "trash", "filename": filename,
        "datetime": dt, "date": date, "size_kb": size, "width": 4032, "height": 3024,
        "reason": "duplicate",
        "keep_filenames": [k["filename"] for k in (keeps or [])],
        "keeps": keeps or [], "locator": loc or {},
    }


def _brief_list():
    keep = {"filename": "KEEP1.jpeg", "size_kb": 100.0, "width": 3024, "height": 4032}
    items = [
        _brief_item(1, 11, "A.HEIC", "2026-09-10T10:00:00", "2026-09-10", 200.0,
                    keeps=[keep], loc={"date_label": "2026年9月10日"}),
        _brief_item(2, 12, "B.HEIC", "2026-09-10T10:01:00", "2026-09-10", 210.0,
                    keeps=[keep], loc={"date_label": "2026年9月10日"}),
        _brief_item(3, 13, "C.jpeg", None, None, 150.0,
                    keeps=[keep], loc={"album": "サンプルアルバム",
                                       "anchor_datetime": "2026-09-10T09:33:00",
                                       "group_filenames": ["C.jpeg", "KEEP1.jpeg"]}),
        _brief_item(4, 14, "D.jpeg", None, None, 160.0,
                    keeps=[keep], loc={"batch": "2026-10"}),
    ]
    return {
        "format": "google-photos-delete-list", "format_version": 2,
        "export_id": "exp-test", "run_id": "run-test",
        "approved_at": "2026-12-04T00:00:00+09:00",
        "summary": {"items": 4, "total_size_kb": 720.0, "by_reason": {"duplicate": 4}},
        "items": items,
    }


class BriefTest(unittest.TestCase):
    def test_strategies_and_clusters(self):
        self.assertEqual(edl.validate(_brief_list()), [])
        text = edl.render_brief(_brief_list())
        self.assertIn("未完了 4件", text)
        self.assertIn("2026年9月10日 へタイムラインで移動", text)
        self.assertIn("写真群全体の時刻ずれ", text)
        self.assertIn("アルバム「サンプルアルバム」", text)
        self.assertIn("目印の日時 2026-09-10T09:33:00", text)
        self.assertIn("ダウンロードしたまとまり「2026-10」", text)
        self.assertIn("残す: KEEP1.jpeg（100.0 KB / 3024x4032）", text)
        self.assertIn("## 日付なし（2件）", text)

    def test_srcn_album_is_not_a_hint(self):
        dl = _brief_list()
        dl["items"][3]["locator"] = {"album": "src0", "batch": "2026-09"}
        text = edl.render_brief(dl)
        self.assertNotIn("アルバム「src0」", text)
        self.assertIn("ダウンロードしたまとまり「2026-09」", text)

    def test_done_items_excluded(self):
        res = {"results": {"1": {"status": "done"}}}
        text = edl.render_brief(_brief_list(), res)
        self.assertIn("未完了 3件", text)
        self.assertNotIn("A.HEIC", text)
        self.assertIn("B.HEIC", text)

    def test_no_clues_fallback(self):
        # 日時・アルバム・目印・取得した時期・グループの手がかりが一切ない写真は、
        # 汎用の探し方（ファイル名と寸法・容量、特定できなければスキップ）になる
        dl = _brief_list()
        keep = {"filename": "KEEP1.jpeg", "size_kb": 100.0, "width": 3024, "height": 4032}
        dl["items"].append(_brief_item(5, 15, "E.jpeg", None, None, 170.0, keeps=[keep], loc={}))
        dl["summary"] = {"items": 5, "total_size_kb": 890.0, "by_reason": {"duplicate": 5}}
        self.assertEqual(edl.validate(dl), [])
        text = edl.render_brief(dl)
        self.assertIn("日付・アルバム・目印・取得した時期の手がかりがない。ファイル名と寸法・容量で探し、特定できなければスキップにする", text)
        self.assertIn("## 日付なし（3件）", text)


class CommandTest(unittest.TestCase):
    """record -> check / summary の往復と、拒否パス（PoC で手作業確認した範囲）。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.list_path = os.path.join(self.tmp, "list.json")
        self.result_path = os.path.join(self.tmp, "result.json")
        with open(self.list_path, "w", encoding="utf-8") as f:
            json.dump(_brief_list(), f, ensure_ascii=False)

    def run_cmd(self, fn, **kw):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = fn(types.SimpleNamespace(**kw))
        return rc, buf.getvalue()

    def test_record_check_summary_roundtrip(self):
        rc, _ = self.run_cmd(edl.cmd_record, list=self.list_path, result=self.result_path,
                             id=1, status="done", note="")
        self.assertEqual(rc, 0)
        rc, _ = self.run_cmd(edl.cmd_record, list=self.list_path, result=self.result_path,
                             id=2, status="skipped", note="見つからない")
        self.assertEqual(rc, 0)
        saved = json.load(open(self.result_path, encoding="utf-8"))
        self.assertEqual(saved["results"]["1"]["status"], "done")
        self.assertEqual(saved["results"]["2"]["status"], "skipped")
        self.assertEqual(saved["export_id"], "exp-test")
        rc, out = self.run_cmd(edl.cmd_check, list=self.list_path, result=self.result_path)
        self.assertEqual(rc, 0)
        self.assertIn("実行済み 1 件 / 残り 3 件", out)
        rc, out = self.run_cmd(edl.cmd_summary, list=self.list_path, result=self.result_path)
        self.assertEqual(rc, 0)
        self.assertIn("done 1 / failed 0 / skipped 1", out)
        self.assertIn("B.HEIC", out)

    def test_record_unknown_id_rejected(self):
        rc, out = self.run_cmd(edl.cmd_record, list=self.list_path, result=self.result_path,
                               id=999, status="done", note="")
        self.assertEqual(rc, 1)
        self.assertIn("NG", out)
        self.assertFalse(os.path.exists(self.result_path))

    def test_check_rejects_unapproved_list(self):
        dl = _brief_list()
        dl["approved_at"] = None
        with open(self.list_path, "w", encoding="utf-8") as f:
            json.dump(dl, f, ensure_ascii=False)
        rc, out = self.run_cmd(edl.cmd_check, list=self.list_path, result=None)
        self.assertEqual(rc, 1)
        self.assertIn("NG", out)


if __name__ == "__main__":
    unittest.main()

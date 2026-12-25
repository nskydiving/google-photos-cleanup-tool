"""削除リスト実行支援（execute_delete_list.py）の安全検証のテスト。

安全規約: 未承認・失効リストは実行不可、削除対象が残す写真と一致したら全体停止。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import execute_delete_list as edl  # noqa: E402


def make_list(**over):
    d = {
        "format": "google-photos-delete-list",
        "approved_at": "2026-01-01T00:00:00",
        "export_id": "exp-1",
        "run_id": "T1",
        "summary": {"items": 1, "total_size_kb": 10.0, "by_reason": {"duplicate": 1}},
        "items": [
            {"id": 1, "item_id": 2, "action": "trash", "filename": "b.jpg", "size_kb": 10.0, "keep_filenames": ["a.jpg"]},
        ],
    }
    d.update(over)
    return d


class ValidateTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(edl.validate(make_list()), [])

    def test_unapproved_rejected(self):
        self.assertTrue(edl.validate(make_list(approved_at=None)))

    def test_superseded_rejected(self):
        self.assertTrue(edl.validate(make_list(superseded=True)))

    def test_wrong_format_rejected(self):
        self.assertTrue(edl.validate(make_list(format="something-else")))

    def test_keep_clash_stops_everything(self):
        d = make_list(items=[
            {"id": 1, "item_id": 1, "action": "trash", "filename": "a.jpg", "keep_filenames": []},
            {"id": 2, "item_id": 2, "action": "trash", "filename": "b.jpg", "keep_filenames": ["a.jpg"]},
        ])
        errs = edl.validate(d)
        self.assertTrue(any("keep_filenames" in e for e in errs))

    def test_duplicate_ids_rejected(self):
        d = make_list(items=[
            {"id": 1, "item_id": 2, "action": "trash", "filename": "b.jpg", "keep_filenames": []},
            {"id": 1, "item_id": 3, "action": "trash", "filename": "c.jpg", "keep_filenames": []},
        ])
        self.assertTrue(edl.validate(d))

    def test_duplicate_item_ids_rejected(self):
        d = make_list(items=[
            {"id": 1, "item_id": 2, "action": "trash", "filename": "b.jpg", "keep_filenames": []},
            {"id": 2, "item_id": 2, "action": "trash", "filename": "c.jpg", "keep_filenames": []},
        ])
        self.assertTrue(edl.validate(d))

    def test_non_trash_action_rejected(self):
        # action は trash のみが正（ゴミ箱移動以外の操作を持ち込ませない）
        d = make_list(items=[
            {"id": 1, "item_id": 2, "action": "delete_permanently", "filename": "b.jpg", "keep_filenames": []},
        ])
        self.assertTrue(edl.validate(d))

    def test_summary_count_mismatch_rejected(self):
        dl = make_list()
        dl["summary"] = {"items": 2, "total_size_kb": 10.0, "by_reason": {"duplicate": 1}}
        self.assertTrue(any("summary" in e for e in edl.validate(dl)))

    def test_summary_total_mismatch_rejected(self):
        dl = make_list()
        dl["summary"] = {"items": 1, "total_size_kb": 9999.0, "by_reason": {"duplicate": 1}}
        self.assertTrue(any("summary" in e for e in edl.validate(dl)))

    def test_missing_export_id_rejected(self):
        self.assertTrue(edl.validate(make_list(export_id=None)))


if __name__ == "__main__":
    unittest.main()

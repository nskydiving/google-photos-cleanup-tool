"""削除リストの形式（format_version 2）のテスト。

実行時の並べ替えと手がかり（日付の検索ラベル、残す写真のサムネイル）を
削除リスト自体が持つことを確認する。
"""
import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)
sys.path.insert(0, os.path.join(REPO_ROOT, "app"))
import server  # noqa: E402


def member(item_id, filename, size_kb, dt):
    return {
        "item_id": item_id, "filename": filename, "size_kb": size_kb,
        "datetime": dt, "thumb": f"{item_id:04d}.jpg", "rel_path": filename,
    }


class BuildDeleteListFormatTest(unittest.TestCase):
    def build(self):
        keep = member(1, "keep.jpg", 500.0, "2025-04-05T10:00:00")
        d_new = member(2, "del-new.jpg", 100.0, "2025-04-05T10:00:01")
        d_old = member(3, "del-old.jpg", 200.0, "2024-01-01T09:00:00")
        d_nodate = member(4, "del-nodate.jpg", 300.0, None)
        cand = {
            "items": [keep, d_new, d_old, d_nodate],
            "groups": [
                {"group_id": "G1", "members": [keep, d_new]},
                {"group_id": "G2", "members": [d_old, d_nodate]},
            ],
            "same_moment_groups": [],
            "context_groups": [],
            "blurry": [],
        }
        state = {
            "groups": [
                {"group_id": "G1", "actions": {1: {"action": "keep"}, 2: {"action": "delete"}}},
                {"group_id": "G2", "actions": {3: {"action": "delete"}, 4: {"action": "delete"}}},
            ],
            "moments": [],
            "contexts": [],
            "blur": {},
        }
        run = {"id": "R1", "input_desc": "{}"}
        return server.build_delete_list(run, cand, state)

    def test_items_sorted_in_execution_order_with_renumbered_ids(self):
        dl = self.build()
        self.assertEqual(dl["format_version"], 2)
        self.assertEqual([i["item_id"] for i in dl["items"]], [3, 2, 4])
        self.assertEqual([i["id"] for i in dl["items"]], [1, 2, 3])

    def test_date_label_and_keep_thumbs_inline(self):
        dl = self.build()
        item = next(i for i in dl["items"] if i["item_id"] == 2)
        self.assertEqual(item["locator"]["date_label"], "2025年4月5日")
        self.assertEqual(item["keeps"], [
            {"filename": "keep.jpg",
             "thumb_url": "http://127.0.0.1:8765/runs/R1/thumbs/0001.jpg",
             "size_kb": 500.0, "width": None, "height": None},
        ])
        nodate = next(i for i in dl["items"] if i["item_id"] == 4)
        self.assertIsNone(nodate["locator"]["date_label"])



class KeepsAndAnchorTest(unittest.TestCase):
    """keeps の容量・寸法と、日時なし対象への目印
    （locator.anchor_datetime）。"""

    def test_album_hint_only_below_input_root(self):
        keep = member(21, "k2.jpg", 100.0, "2025-04-05T10:00:00")
        flat = member(22, "flat.jpg", 200.0, "2025-04-05T10:00:01")
        flat["rel_path"] = "src0/flat.jpg"
        deep = member(23, "deep.jpg", 300.0, None)
        deep["rel_path"] = "src0/アルバム名/deep.jpg"
        cand = {"items": [keep, flat, deep],
                "groups": [{"group_id": "G7", "members": [keep, flat, deep]}],
                "same_moment_groups": [], "context_groups": [], "blurry": []}
        state = {"groups": [{"group_id": "G7", "actions": {21: {"action": "keep"}, 22: {"action": "delete"}, 23: {"action": "delete"}}}],
                 "moments": [], "contexts": [], "blur": {}}
        run = {"id": "R1", "input_desc": "{}"}
        dl = server.build_delete_list(run, cand, state)
        by_item = {i["item_id"]: i for i in dl["items"]}
        self.assertIsNone(by_item[22]["locator"]["album"])
        self.assertEqual(by_item[23]["locator"]["album"], "アルバム名")

    def test_keeps_carry_size_and_dimensions(self):
        keep = member(1, "keep.jpg", 500.0, "2025-04-05T10:00:00")
        dele = member(2, "del.jpg", 100.0, "2025-04-05T10:00:01")
        cand = {"items": [keep, dele],
                "groups": [{"group_id": "G1", "members": [keep, dele]}],
                "same_moment_groups": [], "context_groups": [], "blurry": []}
        state = {"groups": [{"group_id": "G1", "actions": {1: {"action": "keep"}, 2: {"action": "delete"}}}],
                 "moments": [], "contexts": [], "blur": {}}
        run = {"id": "R1", "input_desc": "{}"}
        dl = server.build_delete_list(run, cand, state)
        item = next(i for i in dl["items"] if i["item_id"] == 2)
        self.assertEqual(item["keeps"][0]["filename"], "keep.jpg")
        self.assertEqual(item["keeps"][0]["size_kb"], 500.0)
        self.assertIn("width", item["keeps"][0])
        self.assertIn("height", item["keeps"][0])
        self.assertIsNone(item["locator"]["anchor_datetime"])

    def test_anchor_datetime_from_dated_group_member(self):
        keep = member(11, "k.jpg", 100.0, "2025-04-05T10:00:00")
        dele = member(12, "d.jpg", 200.0, None)
        cand = {"items": [keep, dele],
                "groups": [{"group_id": "G9", "members": [keep, dele]}],
                "same_moment_groups": [], "context_groups": [], "blurry": []}
        state = {"groups": [{"group_id": "G9", "actions": {11: {"action": "keep"}, 12: {"action": "delete"}}}],
                 "moments": [], "contexts": [], "blur": {}}
        run = {"id": "R1", "input_desc": "{}"}
        dl = server.build_delete_list(run, cand, state)
        item = next(i for i in dl["items"] if i["item_id"] == 12)
        self.assertEqual(item["locator"]["anchor_datetime"], "2025-04-05T10:00:00")

if __name__ == "__main__":
    unittest.main()

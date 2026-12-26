"""日本語ファイル名の扱い。

- フォルダ入力と UTF-8 の ZIP では、日本語のファイル名がそのまま保持されること
- 日本語 Windows で作られた ZIP（ファイル名が cp932 で、UTF-8 フラグなし）では、
  文字化けした名前が復旧されること
"""
import io
import os
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)
import analyze  # noqa: E402

from PIL import Image  # noqa: E402

JP_NAME = "結婚式の写真.jpg"


def jpeg_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (32, 24), (200, 30, 30)).save(buf, "JPEG")
    return buf.getvalue()


def write_legacy_zip(path, name_cp932: bytes, data: bytes):
    """UTF-8 フラグなし・cp932 の名前を持つ ZIP を最小構成で書く（日本語 Windows 製の再現）"""
    crc = zlib.crc32(data)
    local = struct.pack(
        "<IHHHHHIIIHH",
        0x04034B50, 20, 0, 0, 0, 0, crc, len(data), len(data), len(name_cp932), 0,
    ) + name_cp932 + data
    central = struct.pack(
        "<IHHHHHHIIIHHHHHII",
        0x02014B50, 20, 20, 0, 0, 0, 0, crc, len(data), len(data),
        len(name_cp932), 0, 0, 0, 0, 0, 0,
    ) + name_cp932
    end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(central), len(local), 0)
    with open(path, "wb") as f:
        f.write(local + central + end)


class JapaneseFilenameTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.work = os.path.join(self.tmp, "work")
        os.makedirs(self.work)

    def test_directory_input_keeps_japanese_names(self):
        src = os.path.join(self.tmp, "写真フォルダ")
        os.makedirs(src)
        with open(os.path.join(src, JP_NAME), "wb") as f:
            f.write(jpeg_bytes())
        files = analyze.collect_files([src], self.work)
        self.assertEqual([os.path.basename(p) for p, _ in files], [JP_NAME])
        self.assertTrue(files[0][1].endswith(JP_NAME))

    def test_utf8_zip_keeps_japanese_names(self):
        zp = os.path.join(self.tmp, "utf8.zip")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr(JP_NAME, jpeg_bytes())
        files = analyze.collect_files([zp], self.work)
        self.assertEqual([os.path.basename(p) for p, _ in files], [JP_NAME])
        self.assertTrue(files[0][1].endswith(JP_NAME))

    def test_legacy_cp932_zip_names_recovered(self):
        zp = os.path.join(self.tmp, "legacy.zip")
        write_legacy_zip(zp, JP_NAME.encode("cp932"), jpeg_bytes())
        with zipfile.ZipFile(zp) as z:  # 前提の確認: この ZIP は素では文字化けして読める
            self.assertNotEqual(z.infolist()[0].filename, JP_NAME)
        files = analyze.collect_files([zp], self.work)
        self.assertEqual([os.path.basename(p) for p, _ in files], [JP_NAME])
        self.assertTrue(files[0][1].endswith(JP_NAME))
        self.assertTrue(os.path.isfile(files[0][0]))


if __name__ == "__main__":
    unittest.main()

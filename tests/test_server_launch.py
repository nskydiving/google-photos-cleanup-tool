"""サーバー本体を別プロセスで起動するスモークテスト。

テスト内蔵のサーバーで代替する e2e では通らない、main() の起動経路を確認する。
DB・実行フォルダ・ポートは環境変数で一時ディレクトリと予備ポートに差し替える
（実データと使用中のサーバーには触らない）。
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_PY = os.path.join(REPO_ROOT, "app", "server.py")
PORT = 18767


class ServerLaunchTest(unittest.TestCase):
    def test_server_starts_and_responds(self):
        tmp = tempfile.mkdtemp()
        env = dict(os.environ)
        env.update({
            "GPT_PORT": str(PORT),
            "GPT_APP_DB": os.path.join(tmp, "app.db"),
            "GPT_RUNS_DIR": os.path.join(tmp, "runs"),
            "GPT_FEATURES_DB": os.path.join(tmp, "features.db"),
        })
        proc = subprocess.Popen(
            [sys.executable, SERVER_PY], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
        )
        try:
            body = None
            for _ in range(60):
                if proc.poll() is not None:
                    out = proc.stdout.read() if proc.stdout else ""
                    self.fail(f"サーバーが起動前に終了しました:\n{out}")
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/runs", timeout=2) as r:
                        body = json.load(r)
                    break
                except Exception:
                    time.sleep(0.5)
            self.assertIsNotNone(body, "サーバーが応答しませんでした")
            self.assertIsInstance(body, list)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    unittest.main()

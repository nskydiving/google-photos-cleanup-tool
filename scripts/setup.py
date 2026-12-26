# -*- coding: utf-8 -*-
"""Googleフォト整理ツール セットアップ（OS 共通の後半処理）。

setup.sh / setup.ps1 が Python 3.12 を用意したうえで、このスクリプトを実行する。
担当範囲: 診断、仮想環境、依存パッケージ、モデル取得（scripts/models.txt が定義の正本）、起動確認。
結果は最後の SETUP_RESULT 行で示す: SUCCESS / FAILED / CHECK_DONE

使い方:
  python3.12 scripts/setup.py           導入する（済んだ段階は飛ばす）
  python3.12 scripts/setup.py --check   診断だけを行う（何も変更しない）
"""
import hashlib
import os
import platform
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
MODELS_TXT = os.path.join(ROOT, "scripts", "models.txt")
SERVER_URL = "http://127.0.0.1:8765/api/runs"


def ok(m):
    print(f"[OK] {m}", flush=True)


def ng(m):
    print(f"[NG] {m}", flush=True)


def info(m):
    print(f"[..] {m}", flush=True)


def finish(result, code):
    print(f"SETUP_RESULT: {result}", flush=True)
    sys.exit(code)


def venv_python():
    for cand in (
        os.path.join(ROOT, ".venv", "Scripts", "python.exe"),
        os.path.join(ROOT, ".venv", "bin", "python"),
    ):
        if os.path.isfile(cand):
            return cand
    return None


def server_up():
    try:
        with urllib.request.urlopen(SERVER_URL, timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def load_models():
    models = []
    with open(MODELS_TXT, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            label, fname, url, sha, size, tag = [p.strip() for p in line.split("|")]
            models.append({
                "label": label, "file": os.path.join("models", fname),
                "url": url, "sha": sha, "size": int(size), "tag": tag,
            })
    return models


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ssl_context():
    # python.org 版の Python では、標準の証明書ストアが空でモデルの
    # ダウンロードが証明書エラーになることがある（Windows の更地で発生）。
    # 依存パッケージに含めた certifi の証明書束があればそれを使う。
    # setup.py 自体はシステムの Python で動くため、certifi は仮想環境側に
    # しか入っていないことがある。両方を探す。
    candidates = []
    try:
        import certifi
        candidates.append(certifi.where())
    except Exception:
        pass
    venv = os.path.join(ROOT, ".venv")
    candidates.append(os.path.join(venv, "Lib", "site-packages", "certifi", "cacert.pem"))
    candidates.append(os.path.join(venv, "lib", "python3.12", "site-packages", "certifi", "cacert.pem"))
    for cafile in candidates:
        if cafile and os.path.isfile(cafile):
            return ssl.create_default_context(cafile=cafile)
    return None


def fetch_model(m):
    path = os.path.join(ROOT, m["file"])
    if os.path.isfile(path) and sha256_of(path) == m["sha"]:
        ok(f"{m['label']}: 既にあります（照合済み）")
        return True
    info(f"{m['label']} をダウンロードします")
    tmp = path + ".tmp"
    try:
        req = urllib.request.Request(m["url"], headers={"User-Agent": "gpt-setup"})
        with urllib.request.urlopen(req, context=ssl_context()) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or m["size"])
            done = 0
            next_mark = 0.25
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if total and done / total >= next_mark:
                    info(f"{m['label']}: {int(done / total * 100)}%")
                    next_mark += 0.25
    except Exception as e:
        print(f"download error: {e}", file=sys.stderr)
        return False
    if os.path.getsize(tmp) != m["size"] or sha256_of(tmp) != m["sha"]:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False
    os.replace(tmp, path)
    ok(f"{m['label']} を配置しました")
    return True


def runtime_importable(vpy):
    # 解析に使う部品が実際に読み込めるかを確認する。
    # Windows で VC++ ランタイムが無いと、サーバーは起動しても
    # 解析の部品（onnxruntime）が読み込めず、解析が全て失敗する。
    code = "import onnxruntime, cv2, numpy, PIL, pillow_heif"
    return subprocess.run([vpy, "-c", code], capture_output=True).returncode == 0


def main():
    check_only = "--check" in sys.argv

    info("診断を開始します")
    info(f"OS: {platform.system()}")
    free_gb = shutil.disk_usage(ROOT).free // (1024 ** 3)
    info(f"空き容量: 約 {free_gb}GB")
    if free_gb < 3:
        ng("空き容量が不足しています（3GB以上必要）")
        finish("FAILED: disk", 1)
    if sys.version_info[:2] == (3, 12):
        ok(f"Python 3.12: Python {platform.python_version()}")
    else:
        ng(f"Python 3.12 が必要です（現在: {platform.python_version()}）")
        finish("FAILED: python", 1)
    if server_up():
        info("サーバーは既に起動しています（http://127.0.0.1:8765/）")

    models = load_models()
    vpy = venv_python()

    if check_only:
        if vpy:
            ok("仮想環境: あり")
            if runtime_importable(vpy):
                ok("解析部品: 読み込み可能")
            else:
                ng("解析部品: 読み込めません（VC++ ランタイム不足の可能性があります）")
        else:
            info("仮想環境: なし")
        for m in models:
            if os.path.isfile(os.path.join(ROOT, m["file"])):
                ok(f"{m['label']}: あり")
            else:
                info(f"{m['label']}: なし")
        finish("CHECK_DONE", 0)

    # --- 仮想環境 ---
    if vpy:
        ok("仮想環境: 既にあります")
    else:
        info("仮想環境を作ります")
        if subprocess.run([sys.executable, "-m", "venv", ".venv"]).returncode != 0:
            ng("仮想環境の作成に失敗しました")
            finish("FAILED: venv", 1)
        vpy = venv_python()
        if not vpy:
            ng("仮想環境の作成に失敗しました")
            finish("FAILED: venv", 1)
        ok("仮想環境を作成しました")

    # --- 依存パッケージ ---
    info("依存パッケージを入れます（数分かかることがあります）")
    if subprocess.run([vpy, "-m", "pip", "install", "--quiet", "--upgrade", "pip"]).returncode != 0:
        ng("pip の更新に失敗しました")
        finish("FAILED: pip", 1)
    if subprocess.run([vpy, "-m", "pip", "install", "-r", "requirements.txt"]).returncode != 0:
        ng("依存パッケージの導入に失敗しました")
        finish("FAILED: pip", 1)
    ok("依存パッケージを入れました")

    # --- 解析部品の読み込み確認 ---
    if runtime_importable(vpy):
        ok("解析部品の読み込みを確認しました")
    else:
        ng("解析に必要な部品が読み込めませんでした（Windows の場合は VC++ ランタイム不足の可能性があります）")
        finish("FAILED: runtime", 1)

    # --- モデル ---
    os.makedirs("models", exist_ok=True)
    for m in models:
        if not fetch_model(m):
            ng(f"{m['label']}の取得・照合に失敗しました")
            finish(f"FAILED: {m['tag']}", 1)

    # --- 起動確認 ---
    if server_up():
        ok("サーバーは起動中です")
    else:
        info("サーバーを起動して確認します")
        log_path = os.path.join(tempfile.gettempdir(), "gp-setup-server.log")
        with open(log_path, "wb") as logf:
            proc = subprocess.Popen([vpy, os.path.join("app", "server.py")], stdout=logf, stderr=subprocess.STDOUT, cwd=ROOT)
            started = False
            for _ in range(30):
                time.sleep(1)
                if server_up():
                    started = True
                    break
                if proc.poll() is not None:
                    break
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        if started:
            ok("サーバーの起動を確認しました")
        else:
            ng(f"サーバーが起動しませんでした（{log_path} を確認してください）")
            finish("FAILED: server", 1)

    print("導入が完了しました。起動用のファイルから起動できます: http://127.0.0.1:8765/", flush=True)
    finish("SUCCESS", 0)


if __name__ == "__main__":
    main()

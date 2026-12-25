# AI向け導入手順書（セットアップ）

この文書は、ユーザーの PC に Googleフォト整理ツールを導入する AI アシスタント（Muse）が読む手順書です。セットアップが済んでいる環境では不要で、導入後の運用は `../ai-operations.md`、削除の実行は `../delete-execution.md` を読みます。

## 原則

- ユーザーに技術的な判断を求めない。ユーザーの操作は「許可」「ログイン」「写真の選択」「削除の承認」だけ。それ以外は AI が行う
- 各段階の終わりに、書かれた方法で成功を確認してから次へ進む。失敗したら、まず末尾のトラブル対応表を見る
- パスワードや認証コードを、ユーザーにチャットで送らせない。ログインはブラウザ上でユーザー本人が行う
- ユーザーへの説明は技術用語を使わず、「どの画面で何を押すか」で伝える（文例は末尾）
- 推奨する Python は 3.12（依存パッケージの配布が Windows / Mac ともに揃っているため）。開発時の動作確認環境は macOS / Python 3.9.6

## 段階0: 環境確認

1. OS を確認する（Windows か Mac か）。以降の手順は OS 側の節を読む
2. 空き容量を確認する。写真データの分に加えて、数 GB の余裕が要る（モデルのダウンロード約90MB、依存パッケージ数百 MB、解析用の一時ファイル）
3. ツールの配置場所を決める。ユーザーのホームフォルダ直下の `google-photos-cleanup-tool` フォルダとする（Windows: `C:\Users\<ユーザー名>\google-photos-cleanup-tool`、Mac: `~/google-photos-cleanup-tool`）。OneDrive や Dropbox の同期フォルダの中は避ける（ファイル数が多く、同期と競合するため）
4. Python の有無を確認する
   - Windows: `py --version`（なければ `python --version`）
   - Mac: `python3 --version`
   - 3.12 系が入っていれば段階2を飛ばして段階3へ。それ以外（未導入、または 3.13 以降しかない）は段階2で 3.12 を入れる

## 段階1: コードの取得

git は前提にしない。ZIP で取得する。

1. https://github.com/nskydiving/google-photos-cleanup-tool/archive/refs/heads/main.zip をダウンロードする
2. 展開し、中身（`google-photos-cleanup-tool-main` フォルダ）を段階0で決めた配置場所へ移す
3. 配置場所の直下に `analyze.py`、`app/`、`requirements.txt` が見えることを確認する

git が使える環境では `git clone https://github.com/nskydiving/google-photos-cleanup-tool.git` でもよい。

## 段階2: Python の導入

### Windows

1. まず winget で試す: `winget install --id Python.Python.3.12 -e --accept-source-agreements --accept-package-agreements`
   - 途中で「このアプリがデバイスに変更を加えることを許可しますか？」が出たら、ユーザーに「はい」を押してもらう（事前に文例で予告する）
2. winget がない、または失敗したら、https://www.python.org/downloads/windows/ から Python 3.12 の「Windows installer (64-bit)」をダウンロードして起動し、ユーザーに「Install Now」を押してもらう。「Add python.exe to PATH」のチェックがあれば付けてから進める
3. 新しいターミナルを開き、`py --version` が 3.12.x と表示されることを確認する
   - Microsoft Store 版の Python は使わない（パスの扱いが通常と違うため）。`python` コマンドで Store が開く環境では、`py` コマンドを使う

### Mac

1. https://www.python.org/downloads/macos/ から Python 3.12 の macOS インストーラーをダウンロードして開き、ユーザーにウィザードを進めてもらう（途中で PC のパスワード入力がある）
2. 新しいターミナルで `python3 --version` が 3.12.x と表示されることを確認する
3. Homebrew が入っている環境では `brew install python@3.12` でもよい

## 段階3: 仮想環境と依存パッケージ

配置場所のフォルダで実行する。

- Windows:
  ```
  py -3.12 -m venv .venv
  .venv\Scripts\python.exe -m pip install --upgrade pip
  .venv\Scripts\python.exe -m pip install -r requirements.txt
  ```
- Mac:
  ```
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
  ```

Windows で `py -3.12` とするのは、複数の Python がある環境で 3.12 を確実に選ぶため。Mac で `python3` が 3.12 以外を指す場合は `python3.12 -m venv .venv` とする。

数分かかることがある。成功の確認: 最後のコマンドがエラーなく終わること。失敗したらトラブル対応表（wheel / ネットワーク）を見る。

## 段階4: モデルファイルの配置

`models/` フォルダを作り、2つのファイルを置く。入手元と照合値の正本は `../README.md` のセットアップ節の表。

1. CLIP モデル: https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/vision_model_quantized.onnx をダウンロードし、ファイル名を `clip-vit-b32-vision-quantized.onnx` に変えて `models/` に置く（89,117,001 bytes）
2. 顔検出モデル: https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx をダウンロードし、そのままの名前で `models/` に置く（232,589 bytes）
ダウンロードには、Windows では PowerShell の `Invoke-WebRequest -Uri <URL> -OutFile <保存先>`、Mac では `curl -L -o <保存先> <URL>` が使える。

3. 照合する（AI が行い、ユーザーには求めない）
   - Windows: `Get-FileHash models\*.onnx -Algorithm SHA256`
   - Mac: `shasum -a 256 models/*.onnx`
   - CLIP: `583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299`
   - YuNet: `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`
   - 一致しない場合はダウンロードに失敗している。再ダウンロードする（サイズも確認する）

CLIP モデルがないと解析はエラーで止まる。YuNet がない場合は顔検出だけが無効になるが、原則として両方を入れる。

## 段階5: 起動と動作確認

- Windows: PowerShell で `Start-Process -FilePath .venv\Scripts\python.exe -ArgumentList app\server.py -WorkingDirectory <配置場所> -WindowStyle Hidden` のように、別プロセスとして起動する
- Mac: `app/run.sh`（ブラウザも開く）。AI が裏側で起動する場合は `nohup .venv/bin/python app/server.py > app/server.log 2>&1 &`
- 確認: `http://127.0.0.1:8765/api/runs` にアクセスし、JSON が返ること
- ファイアウォールの許可画面が出たら、ユーザーに許可してもらう（事前に予告する）
- ユーザーに `http://127.0.0.1:8765/` をブラウザ（Chrome または Edge）で開いてもらい、トップ画面が表示されれば導入完了。その旨をユーザーに伝える

PC を再起動するとサーバーは止まる。再開するときはこの段階だけをやり直せばよい。

## 段階6: 写真の用意と解析

`../ai-operations.md` の「◯◯年のデータを解析して」「◯◯を Takeout で取り込んで」の手順に従う。

- 初回は、1か月分など小さな単位で試すことを勧める（動作確認を兼ねる）
- Google へのログインが必要な場面では、ユーザー本人がブラウザ上で行う
- 解析が終わったら、グループ数と節約できる容量の見込みをユーザーに伝える

## 段階7: 選択・承認・削除

- 写真の選択と削除リストの承認は、ユーザーが画面で行う（AI は代行しない）
- 削除の実行は `../ai-operations.md` と `../delete-execution.md` の手順で行う。前提として、ユーザーの Google アカウントにログインしたブラウザを AI が操作できることが要る（Muse 自身のブラウザ、または Muse の拡張機能が入った Chrome / Edge）。ログイン操作はユーザー本人が行う

## トラブル対応表

| 症状 | 対処 |
|---|---|
| `py` / `python3` が見つからない | ターミナルを開き直す（設定は新しい画面で反映される）。それでも駄目なら段階2をやり直す |
| pip で「wheel がない」趣旨のエラー | Python のバージョンを確認する。3.13 以降なら 3.12 を入れ直して段階3から |
| pip がネットワークのエラーで失敗 | 時間を置いて再試行する。職場などの管理されたネットワークでは失敗することがあり、その場合は使えないことをユーザーに伝える |
| モデルの照合値が一致しない | 再ダウンロードする（ファイルサイズも表と比べる） |
| サーバーが起動しない（ポート使用中） | 既に起動している可能性がある。`http://127.0.0.1:8765/` を開いて確認する。開かなければ、前のプロセスを止めてから起動し直す |
| 解析が極端に遅い・止まって見える | 写真が多いと時間がかかる。解析 CLI は `--workers 1` で安定した直列実行に切り替えられる |
| ブラウザで画面が開けない | サーバーの起動を確認する（段階5の確認方法）。PC 再起動後はサーバーの再起動が要る |

## ユーザーへの文例

- 許可ダイアログの予告: 「これから部品（Python）を入れます。途中で『このアプリがデバイスに変更を加えることを許可しますか？』という画面が出たら、『はい』を押してください」
- ログインの案内: 「Google のログイン画面を出しました。パスワードなどの入力は、あなた自身でお願いします（チャットに送らないでください）」
- 進捗の報告: 節目ごとに短く伝える（例:「準備ができました」「解析が終わりました。◯件のグループが見つかり、約◯GB 空けられそうです」）

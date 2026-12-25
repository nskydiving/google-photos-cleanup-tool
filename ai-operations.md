# AI向け運用手順（チャット指示での使い方）

Googleフォト整理ツールは、画面操作だけでなく、チャットでAIアシスタントに指示しても使える。
ユーザーが言うことの例と、AIアシスタントの動き方を対応づける。

## 指示の例と動き方

### 「承認済みの削除はある？」
1. Mac で `cd ~/work/google-photos-cleanup-tool && .venv/bin/python ai_ops.py pending` を実行する
2. あれば、各ランの export ファイルに対して `.venv/bin/python execute_delete_list.py check <export_file>` を実行し、件数・容量（リストの summary）を確認して報告する。なければ「ありません」と答える

### 「◯◯（ラベル名）の削除を実行して」
1. `ai_ops.py list` でラベルからランを特定する。status が approved でなければ実行せず、現在の状態を伝える（レビュー中なら画面での確認と承認が必要）
2. `delete-execution.md` の手順で実行する:
   - リスト（export_file）を取得し `execute_delete_list.py check` で検証（未承認・失効・残す写真との一致があれば全体停止して報告）
   - 作業指示は `.venv/bin/python execute_delete_list.py brief <export_file> --result <結果ファイル>` で生成し、その内容をブラウザ作業に渡す（手書きで転記しない。転記漏れの防止）
   - 件数と容量をユーザーに伝えてから開始する。削除リストは実行順に並んでいるので、先頭から順に進める
   - ブラウザで1件ずつ照合してゴミ箱へ。結果は delete-result.json に件ごとに記録
   - skipped / failed がある場合は、再挑戦が決着してから executed にする（完了処理の詳細は `delete-execution.md` §4）
   - 完了後、結果ファイルの内容を `{"result": <delete-result.json のオブジェクト>}` の形で包んで `POST /api/runs/<run_id>/executed` に送り、状態を「削除実行済み」にする（包まずに送ると空の結果が保存されるので厳禁）。送信前に、結果ファイルの export_id / run_id が対象リストと一致することを確認する。送信後は `ai_ops.py show <run_id>` で status が executed になったことを確認し、集計を報告する
3. ゴミ箱は空にしない（30日後の自動削除）

### 「◯◯年のデータを解析して」
1. 対象年の原画ZIPが Mac の Downloads 等にあるか確認する。なければブラウザで月別にダウンロードする（削除はしない、動画は再生しない）
   - ダウンロード後に画面上の選択チェックが残って見えることがあり、同じ写真を念のため再ダウンロードして入力が重なるケースがある。重なっても実害はない: ラン作成前にZIPの中身（件数・月）を照合することに加え、解析側で同名・同一内容のファイルは1件に畳まれる
2. アプリの API（http://127.0.0.1:8765、認証なし）でランを作成する。作成は `POST /api/runs` に `{"label": "<ラベル>", "inputs": [{"path": "<ZIPやフォルダの絶対パス>"}], "options": {"date_from": "<年>-01-01", "date_to": "<年>-12-31"}}` を送る。期間はその年の1月1日〜12月31日
   - 月別にダウンロードした入力には、各 input に `"batch": "<年>-<月>"`（例: `"batch": "2021-05"`）を付ける。撮影日時のない写真を削除実行時に探す手がかり（Googleフォト上では取得した月に並んでいる）として、削除リストの `locator.batch` に書き出される。形式は `YYYY-MM` のみ有効で、それ以外はサーバーが 400 で拒否する
   - 解析では、ファイル名と内容（SHA-256）が同じファイルが複数の入力に含まれていたら、同じライブラリ項目の二重取り込みとみなして1件に畳む（候補JSON の counts.input_duplicates に件数、input_duplicates に記録）。同じ月を2回ダウンロードして入力が重なっていても、偽の重複候補にはならない
   - 日付のない写真が多い流入（LINE経由など）では、可能なら Takeout を入力にする。サイドカーでGoogleフォトの表示日時が確定し、日時不明がほぼなくなるため、削除時の特定が速くなる
   - LINE経由の写真の日時は、本人が後から合わせた設定値で撮影日時ではない（日付は目安になるが、時刻は照合に使えない）。ファイルには残らないため、解析では日時不明として扱われる
3. 解析完了後、グループ数・節約見込みを報告する。選択と承認はユーザーが画面で行う

### 「◯◯を Takeout で取り込んで」
1. Google Takeout でエクスポートを作成する（対象アルバムだけ、または Google フォト全体）。作成には時間がかかるため、完了メールを待ってからダウンロードする
2. ダウンロードした ZIP を入力に、通常どおりランを作成する（ZIP はそのまま入力にできる）
   - Takeout の .json サイドカー（`<ファイル名>.supplemental-metadata.json`）の `photoTakenTime` が、Googleフォトの表示日時そのもの（秒まで一致）。EXIF のない写真でも日時が確定し、削除実行時の特定が格段に確実になる
   - 削除リストの `locator.album` にアルバム名が入る（Takeout のフォルダ構成から導出）
3. ダウンロード時の本人確認は、普段のサインイン方法（パスキー等）で行うこと。普段と違う方法（認証アプリ等）に切り替えると、Google がアカウント復元手続きに入ることがある（その場合はユーザーが復元リクエストをキャンセルする）

### 「◯◯の実行はどうなっている？」
- `.venv/bin/python ai_ops.py show <run_id>` でランの状態を確認し、削除の進捗は `.venv/bin/python execute_delete_list.py summary <delete-list.json> <delete-result.json>` の集計で答える

## 安全規約（再掲）
- **共有写真（他の人が所有・追加した写真）は削除対象にしない**。ダウンロードしたファイルからは判別できないため、実行時にGoogleフォト上で共有と判明したものは消さず、skipped（共有写真のため対象外）として報告する。「ビューから削除」もしない
- 実行するのは承認済み（approved）のリストだけ。失効したリストはアプリがファイルを削除するので通常は残らない（万一 superseded の印があるファイルを見つけても実行しない）
- 削除対象が keep_filenames（残す写真）と一致したら全体停止
- 特定できない写真は推測で消さず skipped にする
- リスト外の写真は消さない。ゴミ箱は空にしない。動画は再生しない

## ファイルの場所
- アプリ: Mac `~/work/google-photos-cleanup-tool/app/`（状態は `~/work/google-photos-cleanup-tool/app.db`）
- 削除リスト: `app/runs/<run_id>/delete-list-<export_id>.json`、結果: 同じ場所の `delete-result.json`
- 手順書: `delete-execution.md`（正本はこのリポジトリ。workspace 側のコピーは作業用）
- 支援スクリプト: `execute_delete_list.py`（検証・記録・集計）、`ai_ops.py`（状態確認）

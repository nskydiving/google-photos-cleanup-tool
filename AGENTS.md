# AGENTS.md（このプロジェクトの作業ルール）

## 初めてこのリポジトリで作業するAIへ
- ユーザーからツールの利用（セットアップ・運用）を頼まれたら、まず `docs/ai-setup.md`（導入）と `ai-operations.md`（運用）を読む。削除の実行手順は `delete-execution.md`
- パスやコマンドは環境（OS）で変わる。このファイルに書かれた特定環境の前提を持ち込まないこと

- 実行データ（app.db / features.db / app/runs/ / test-*/ / models/*.onnx / .venv）は Git 管理外。force add しない。
- アプリ起動は app/run.sh（macOS / Linux）。Windows では `.venv\Scripts\python.exe app\server.py`。URLは http://127.0.0.1:8765/ （合言葉（token）はない）。
- サーバー再起動: 既存プロセスを止めてから、リポジトリのルートで `nohup .venv/bin/python app/server.py > app/server.log 2>&1 &`（macOS / Linux）。Windows では `.venv\Scripts\python.exe app\server.py` をバックグラウンドで起動する。`--open` は付けない（ブラウザを開くのは通常起動の run.sh だけ）。
- 削除まわりの仕様を変えるときは、docs/ai-setup.md / docs/analyzer-readme.md と delete-execution.md / ai-operations.md も合わせて直す。
- 静的ファイル（app/static/）はサーバー再起動なしで再読み込みすれば反映される。server.py と analyze.py の変更は再起動・再実行が必要。
- テストは `.venv/bin/python -m unittest discover -s tests`（標準ライブラリのみ。Windows では `.venv\Scripts\python.exe`）。コードを変更したら実行する。
- ドキュメントの区分: 現行は README.md / AGENTS.md / ai-operations.md / delete-execution.md と docs/ai-setup.md / docs/analyzer-readme.md。索引は docs/README.md。文書が矛盾したら、現行文書とコードを優先する。

## Git と push のルール（管理用）

このリポジトリを開発・保守する側のルール。利用者のAIは対象外（利用の入口は上の「初めてこのリポジトリで作業するAIへ」）。

- コミットメッセージは Conventional Commits の type ＋ 日本語の件名（例: `docs: AI向け導入手順書を追加`）。コードコメント・コミットメッセージに仕様書の節番号やフェーズ番号を書かない
- 1コミット1目的とし、コミット時点でテストが通る状態にする。作業途中のコミットを残さない
- シークレット（キー・トークン・パスワード等の値）は、コミット・リポジトリ内ファイル・チャットに出さない
- コード・文書の変更は `<type>/<slug>` 形式の作業ブランチで行い、main への統合後にブランチを削除して残存を確認する。worktree は使わない（アプリの実行データ `app.db` / `app/runs/` が main のチェックアウトに紐づくため。サイト群との意図的な差異）
- push はユーザーの明示的な指示がある場合だけ行う。方法は `mac-push google-photos-cleanup-tool`（リポジトリ専用のデプロイキーで SSH push する。サイト群の一括対象 `all` には含めない）
- push の確認を取る際は、未 push コミットの一覧（ハッシュ＋件名）を必ず表示する。件数だけの報告で確認を取らない
- push 前に、未 push コミットの履歴を点検し、作業過程の変更経緯（試行錯誤・修正の繰り返し・レビュー指摘への追随など）を残さず、最終形として意味のある変更単位に整理する。整理後はツリーが整理前と同一であることを確認し、テスト全件の通過を確認する
- push 後は、リモートの先頭がローカルと一致することを確認してから完了とする（mac-push が自動で照合する）。このリポジトリには CI・デプロイがないため、サイト群の「CI・デプロイ・本番表示の確認」は対象外


## サーバーの起動
- 通常は app/run.sh で起動する（macOS / Linux。ターミナルで実行し、ブラウザも開く）。Windows では `.venv\Scripts\python.exe app\server.py` を直接起動する。入力はブラウザのファイル選択＋アップロードなので、起動方法による機能差はない。
- AIが裏側で起動・再起動する場合は nohup で app/server.py を直接実行する（GUIセッションは不要）。
- LaunchAgent は使わない（入力はブラウザ経由に統一）。

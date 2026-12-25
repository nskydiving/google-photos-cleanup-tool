# AGENTS.md（このプロジェクトの作業ルール）

- 実行データ（app.db / features.db / app/runs/ / test-*/ / models/*.onnx / .venv）は Git 管理外。force add しない。
- アプリ起動は app/run.sh。URLは http://127.0.0.1:8765/ （合言葉（token）はない）。
- サーバー再起動: `pkill -f "app/server.py"` のあと、`cd ~/work/google-photos-cleanup-tool && (nohup .venv/bin/python app/server.py > app/server.log 2>&1 &)`（`--open` は付けない。ブラウザを開くのは通常起動の run.sh だけ）。
- 削除まわりの仕様を変えるときは、docs/ の設計ドキュメントと delete-execution.md / ai-operations.md も合わせて直す。
- 静的ファイル（app/static/）はサーバー再起動なしで再読み込みすれば反映される。server.py と analyze.py の変更は再起動・再実行が必要。
- テストは `.venv/bin/python -m unittest discover -s tests`（標準ライブラリのみ）。コードを変更したら実行する。
- ドキュメントの区分: 現行は README.md / AGENTS.md / ai-operations.md / delete-execution.md。docs/ は設計・検証の記録で、索引と区分は docs/README.md。文書が矛盾したら、現行文書とコードを優先する。


## サーバーの起動
- 通常は app/run.sh で起動する（ターミナルで実行。ブラウザも開く）。入力はブラウザのファイル選択＋アップロードなので、起動方法による機能差はない。
- AIが裏側で起動・再起動する場合は nohup で app/server.py を直接実行する（GUIセッションは不要）。
- LaunchAgent は使わない（入力はブラウザ経由に統一）。

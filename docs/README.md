# ドキュメント索引

このツールのドキュメントの区分です。文書とコードが矛盾したら、現行文書（下記）とコードを正とします。

## 現行（仕様・運用の正本）

| 文書 | 内容 |
|---|---|
| `../README.md` | 入口。セットアップ（モデル入手を含む）、起動、使い方、安全ルール |
| `../AGENTS.md` | AI・開発者向けの作業ルール（再起動、テスト） |
| `ai-setup.md` | AI向けの導入手順書（未セットアップの環境にツールを導入する手順。Windows / Mac 両対応） |
| `../ai-operations.md` | チャット指示とAIの動き方の対応、削除実行の入口 |
| `../delete-execution.md` | 承認済み削除リストを実行する手順と安全規約 |
| `analyzer-readme.md` | 解析CLIのマニュアル（現行の既定値は `analyze.py --help` が最終情報源） |

## 読む順番（初めてのAI・開発者向け）

1. `../README.md` — 全体像
2. 未セットアップの環境では `ai-setup.md` — AI向けの導入手順
3. `../AGENTS.md` — 作業ルール
4. 運用は `../ai-operations.md`、削除の実行は `../delete-execution.md`
5. 解析の判定規則を変えるときは `analyzer-readme.md`

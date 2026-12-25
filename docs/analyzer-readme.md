# 解析CLI（analyze.py）マニュアル

写真の実ファイル（フォルダ / ZIP / Takeout ZIP）から類似グループ候補を作る CLI です。現行の既定値は `analyze.py --help` が最終情報源です。

## 使い方

```
./analyze.sh --input <フォルダ|ZIP> [--input ...] --out <出力先> --label <ラベル>
```

`analyze.sh` は macOS / Linux 用のラッパーです。Windows では `.venv\Scripts\python.exe analyze.py ...` のように直接実行してください。

出力は `candidates-<label>.json`（items / groups / excluded_groups / context_groups / same_moment_groups / people_warnings / blurry / videos / errors / input_duplicates）、`thumbs/`（最大480pxのサムネイル）、`overview.md` です。

## 判定の仕組み（3層）

- Tier1 確実層: SHA-256一致 / CLIP cos>=0.94 / pHash距離<=6（CLIPが測れている場合は cos>=0.90 の裏付けが必須。pHash単独では決めない）
- Tier2 連写層: CLIP cos>=0.86 かつ 撮影時刻が5分以内、またはファイル名連番が10以内
- Tier3 文脈層: グループ化されなかった写真の時刻クラスタ（10分間隔、3件以上）。候補にはせず別枠で出力する
- パターンB（同時刻・他カメラ）: 撮影時刻120秒以内＋別カメラ＋CLIP cos>=0.72 を、別枠 `same_moment_groups` として出力する
- 連鎖防止: Tier2は類似度順に適用し、合体後が `--max-group-size`（既定9）を超える合体をしない。グループ化後は時刻ギャップ（`--group-gap-sec`、既定300秒）で分割する
- 時間幅120秒超のグループには `sequence_run: true` を付ける（UIでは既定で全て残す）
- 10件以上のグループは候補外（`excluded_groups`）
- keep推奨は容量最小の写真。savings はそれ以外の合計

## 日時の決定

- 決定順位: EXIF → Takeout サイドカー（`<ファイル名>.json` / `<ファイル名>.supplemental-metadata.json`）→ ファイル名
- サイドカーの `photoTakenTime`（UTC の epoch 秒）はローカル時刻に変換して使う（Googleフォトの表示日時と一致する）
- LINE経由の写真は、撮影日時がファイルに残っていないため日時不明として扱う（Googleフォトで表示される日時は、本人が後から合わせた設定値で撮影日時ではない）。グループ化は内容の類似とファイル名が頼りになる
- EXIFの向き（Orientation）は、サムネイル・CLIP・pHash・顔検出の前にピクセルへ適用する

## 不鮮明候補

- 原画中心クロップのラプラシアン分散で判定する。「絶対閾値20未満」または「下位5%かつ35未満」
- モーションフォト（.MP.jpg）は対象外

## 顔と人物警告

- YuNet（幅640統一）で顔の相対ボックスを抽出する。人物の特定はしない
- Tier2 / 同時刻ペアで「両方に顔が2つ以上あり、中心距離0.20以内で対応づく顔が1組もない」ものを `people_warnings` に記録する（リンク自体は残す）
- グループの `people_warning` は「大きな顔（幅8%以上）のペアで食い違う場合」のみ立てる。`people_warning` のグループは UI では既定で全て残す
- 硬い除外ではなく警告にしているのは、除外すると正しいペアまで消えてしまうため

## 入力の前処理

- 入力の重複の畳み込み: ファイル名と内容（SHA-256）が同じファイルが複数の入力に含まれていたら、同じライブラリ項目の二重取り込みとみなして1件に畳む（`dedupe_input_duplicates`、グルーピングの前処理）。候補にすると実在しない「もう1枚」を削除対象にしてしまうため。畳んだ記録は候補JSONの `input_duplicates`（件数は `counts.input_duplicates`）に出る。ファイル名が異なる同一内容は本物の重複アップロードの可能性があるので畳まない
- 期間フィルタ: `--date-from` / `--date-to`（撮影日基準）。日時不明は除外せず含める
- 動画は分離のみ（再生・サムネイル生成なし）

## 特徴量キャッシュと並列処理

- 特徴量（SHA / pHash / CLIP / ブレ / 顔レイアウト）は SHA-256 キーで SQLite（features.db、既定はツールと同じフォルダ）に保存し、2回目以降は再利用する。閾値変更はグルーピングのみの再実行で済む
- 日時はキャッシュの対象外で、キャッシュヒット時も実ファイルから解決し直す（サイドカーの有無など入力側の事情で変わり、キャッシュ済みの日時がサイドカーの日時を隠してしまう問題もあるため）
- プロセス並列: `--workers`（既定4）。ONNXセッション内スレッドは2に抑制する
- ペア候補は cos / pHash距離を行列演算（ブロック処理）で事前列挙し、ルール判定は候補ペアだけに適用する
- 出力では `item_id` をキーにし、元の相対パス（`rel_path`）を保持する。サムネイルは item_id 連番（0001.jpg…）
- 進捗出力: 特徴量フェーズは20件ごとに `features: n/N` を表示する

## 構成

- analyze.py 本体 / analyze.sh ラッパー / .venv（onnxruntime, pillow, numpy, pillow-heif, opencv-python-headless ※顔検出用）
- モデル: `models/clip-vit-b32-vision-quantized.onnx`（CLIP ViT-B/32 量子化、89MB）、`models/face_detection_yunet_2023mar.onnx`（YuNet）。入手方法は README のセットアップを参照

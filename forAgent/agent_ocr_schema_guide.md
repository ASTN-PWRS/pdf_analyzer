# Agent OCR出力仕様（ナレッジ用）

この文書と `agent_ocr_response.schema.json` は、画像解析エージェントの応答契約です。画像内容の事実を提供する資料ではありません。

## 入出力
PNG1枚と、その画像に対応する page JSON の images[] 項目（または同等のImageBlock JSON）を受け取る。1つの画像につき1つのJSONオブジェクトを返す。
返却JSONは画像ブロック全体ではなく、Python側のマージ用差分データである。

必須キー：`image_id` （入力IDを厳密にコピー）、`kind`、`status`、`engine`（`copilot_studio`固定）、`text`、`blocks`。
オプション：`error`（解析失敗などの理由）。他のトップレベルキーは禁止。

`kind`：unknown, photo, table, flowchart, diagram, scan, text_image, composite。
`status`：completed, needs_review, failed。

## blocks（再帰ノード）
全ノード必須：`id`, `kind`, `text`。
`kind`：group, section, text, heading, table, flowchart, diagram, photo, image, list, list_item, key_value, unknown。
`children` は再帰配列。`group`/`section`には必須。
`table`は`rows`または`cells`が必要。
`flowchart`は`nodes`が必要。`edges`は任意で、画像で明確に判読できる接続のみ。
`key_value`には`key`,`value`が必須。
`list`は`items`または`children`が必要。
`bbox`は任意、正確な画像座標のみ。推測しない。

### 表
通常の表：`rows: [["項目","内容"],["処理","確認"]]`。
セル結合を記録する場合：`cells`の各要素は`row`, `column`, `text`が必須、`row_span`,`col_span`,`is_header`は任意。行列は0始まり。

### フローチャート
`nodes`各要素は`id`,`text`必須、`shape`任意。`edges`各要素は`from`,`to`必須、その他はJSON Schemaに従う。矢印は検索テキストに含めない。

### 文字と検索
画像上の文字を忠実に保持。①・㈱・全角／半角は勝手に正規化しない。`text`は検索用の本文、`children`は構造表現。親子両方の全文を検索インデックスに登録しない。
見出し、段落、Word由来の枠なしテキストボックスらしいまとまりや、表・図を独立ブロックとして表現する。
画像全体がスキャン複合文書の場合はルート`kind=composite`、見出し・節・表・フローなどを`blocks`の階層で表現。

## 厳守
出力はJSONのみ。マークダウンや説明は出さない。入力`image_id`の改変は禁止。読めない部分を創作しない。

## サンプル
`agent_result_fullscan_example.json` と `agent_result_flowchart_example.json` は構造例であり、画像の事実ではない。

### 統一済みページJSONへのマージ規約（追記）

- Pythonの正規化済み出力は `parsed.structure` → `Document` → `children` に統一されている。`Document` には `id`、`type`、`children` のみを残す。
- Agent返却は従来どおり **画像1枚の解析差分** とし、ページJSON全体は返さない。トップレベルの `image_id` を `images[].id` と照合する。`images[]` の元の `bbox`、`file`、`dpi` は維持する。
- OCRの`kind` は意味ラベル。既存構造ノードの `type`（`P`/`Sect`/`Figure`/`LayoutTextBlock` など）や `method`（`structure_tree`/`layout_heuristic`）をAgent側で勝手に置き換えない。統合時にPython側で対応付ける。
- Agent内のノードID `n001` 等は**画像内のみ**で一意。ページ構造へ追加する場合はPython側で `image_id + ':' + node.id` のようなグローバル識別子に変換する。既存のページblock_idを変更しない。
- 子bboxを省略した場合、ページbboxをAgentに推定させない。元の画像bboxはPython側に残るため、画像全体への枠表示には使える。
- 子bboxを返したときだけ、Python側でページ全体の0～1座標へ変換する。元画像ページbbox `[X0,Y0,X1,Y1]`、画像内の正規化bbox `[x0,y0,x1,y1]` の場合：

  `page_bbox = [X0 + x0*(X1-X0), Y0 + y0*(Y1-Y0), X0 + x1*(X1-X0), Y0 + y1*(Y1-Y0)]`

  切り出し画像に追加の余白や別トリミング、回転が適用されていないことを確認する。該当する場合は変換を調整する。
- `text` の原文字を保持する。Unicode正規化、`replacements`、重複検索対象の除外はPython側で実施する。
- RAGへは `image_id` と元ページ・構造block_idの参照を保持し、親・子・画像全体のテキストを無条件にすべて登録しない。
- この5ファイルは **Agent出力契約の更新** 。Python側の既存マージ処理が`blocks`と`bbox`を取り込むかどうかは別途確認が必要で、差し替えだけでページJSONに自動統合されるわけではない。

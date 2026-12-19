# 元のプログラムへの最小追加版

このZIPは今回添付された5本を基にしています。元のファイルを残し、以下のみを追加しています。

- `geometry.py`: MCIDあり/なしの `bbox` と `lines[].bbox` を左上原点の0～1座標へ変換。
- `main.py`: 解析結果、画像切り出し結果、分類 `regions[].bbox` を同じ基準で変換し、ページ全体PNGを出力。
- `pdf_parser.py`: **添付された既存の内容をそのまま維持**。すでにMCIDあり/なし共通の `parsed.structure[0]` の `Document.children` に配置される実装です。
- `layout_parser.py`, `pdf_classifier.py`, `image_extractor.py`: **添付された既存コードを維持**。
- 既存のテキスト正規化、`replacements`、構造解析、画像領域切り出し、verboseログを保持。

## 必須依存物

`text_normalizer.py` は今回の添付に含まれないためZIPには含めていません。**お手元の既存の `text_normalizer.py` を同じフォルダに置いてください。**

`pdfplumber` などの既存依存パッケージが利用できる環境で実行してください。

```sh
uv pip install 'pdfplumber>=0.11,<0.12'
uv run --no-project python main.py input.pdf --dpi 600 --page-image-dpi 150
```

## 出力

`input/page_001.json` に `page`, `classification`, `parsed`, `images`, `replacements` を従来どおり出力。追加項目は `bbox_coordinate_system` と `page_image` です。

`input/pages/page_001.png` に全体画像を保存。従来の `input/images/` 下の領域画像も出力。

各bboxは `[x0,y0,x1,y1]` / 左上原点 / ページ画像全体に対する相対値（0～1）です。ページ画像にかぶせる場合、bboxの各X値に画像表示幅を、各Y値に画像表示高を掛けてください。

MCIDのないテキストは `Document.children` に `LayoutTextBlock` として入ります。MCIDのあるテキストはPDF由来の `P`, `Span` 等を残します。**論理タグの種類や、親のtext/bboxが必ず存在する、という統一ではありません。**

**注意：** 元のコードと同様、OCR機能は実装していません。画像主体PDFのテキストはOCR処理が別途必要です。ページ回転/CropBoxが特殊なPDFのbboxの重なりは、実ファイルで目視検証してください。


## 重複対策（今回の追加）

- `main.py`: 解析に渡すページだけ `page.dedupe_chars(tolerance=1, extra_attrs=())` を適用。文字の重ね描きを抑制します。6桁正規化bboxとDocument階層は従来仕様のままです。
- `image_extractor.py`: ページ画像オブジェクトの描画範囲が同一（元のbboxを小数3桁で比較）の場合は1件だけ抽出します。枠が偶然重なる別画像も統合されるため、レイヤーを個別に残したいPDFには適用しないでください。
- `ペペーージジ` のような繰返しは、PDF側で同じ字が重ね描きされるケースに対応するものです。異なる座標で交互に配置された字や、文字コードマップ由来の文字化けには効きません。
- 元のPDFページ画像の描画は変更しません。JSON中のbbox正規化、MCIDツリー、文字のUnicode正規化は維持します。


## Additional structured-PDF enhancements

- A `P` node's `text` combines its own text and descendant Span text. The
  original Span text remains available for detail display. For indexing,
  select P-level text **or** Span-level text, not both, to avoid duplicates.
- `P`, `Sect` and other tagged parent nodes receive the union of their own
  text bbox and children's bbox, in the same 0..1 top-left coordinate system.
  A parent bbox is an enclosing rectangle, not the exact occupied shape.
- A `Figure` bbox includes image/vector objects with a matching **MCID**,
  plus children and any tagged text. If the PDF does not expose matching
  MCIDs or usable geometry, bbox is omitted rather than guessed. Figure's
  `alt_text` is preserved when present.
- `Document` retains only `id`, `type`, `children`; layouts without a
  structure tree still use the same document hierarchy.
- Image object deduplication and char deduplication from the previous version
  are unchanged.

Note: Normalized bbox alignment on rotated/cropped PDFs should be checked
against the generated PNG; those edge cases are not verified by these tests.

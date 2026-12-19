# PDF解析プログラム追加検証レポート

## 検証方法
- 提出された10個のPythonソースをそのまま複製し、`main.py --dpi 100 --page-image-dpi 100` を各入力に実行。
- ReportLab、pypdfを使って条件が明確な検証用PDFを11種類作成。
- 修正前にCropBoxのbbox基準と180/270度回転時の文字順の不具合を検出。
- `geometry.py` および `layout_parser.py` のみ修正し、再実行。
- JSONのテキスト、bbox、画像数、OCR要否、出力ファイルの有無を確認。
- 文字bboxとPNGの位置一致は、元ページ画像のbbox内の暗色画素数を算出し、代表サンプルのmap画像を表示して確認。実際のWebブラウザでのHTML操作の全工程は未検証。

## 検証結果（修正後）
| テストPDF | 判定 | 確認結果 |
|---|---|---|
| base.pdf | PASS | 3つの既知テキストとbboxを抽出、JSON/PNG/map/HTML生成 |
| rotate90.pdf | PASS | 正しい文字列3件、bboxと画像位置を検査 |
| rotate180.pdf | PASS（修正後） | 逆順文字が直り、3件の期待文字列を確認 |
| rotate270.pdf | PASS（修正後） | 逆順文字が直り、3件の期待文字列を確認 |
| cropbox.pdf | PASS（修正後） | 画像のCropBoxをbbox正規化の基準に変更。文字領域内の暗色画素を確認 |
| table.pdf | PARTIAL | 4行に相当するテキストが抽出できた。セル・列構造までは構築していない |
| scan.pdf | PASS（判定） | テキスト0件、`requires_ocr_fallback=true`、画像1件。OCRそのものは未実行 |
| multiple_pages.pdf | PASS | 3ページを個別にJSON/PNG/HTML出力、PAGE_1/2/3が各ページに存在 |
| duplicate_text.pdf | PASS | 同位置に2重描画した17文字から、重複なしのテキスト1件を抽出 |
| duplicate_images.pdf | PASS | 元画像オブジェクト3件、bbox重複排除後2件、`image_count=2` |
| tagged.pdf | PASS（簡易タグ） | PDF構造ツリーのP(MCID=0)を認識、Document > P、P.textおよびbboxを生成 |

## 修正内容と理由
### geometry.py
もとの正規化は常に`page.bbox`を基準にしていた。一方、ページ画像はCropBoxの表示範囲で生成されていたため、CropBoxの変更時にJSONの位置がずれた。`page.cropbox`を利用して正規化し、ページ画像の範囲と合わせた。

### layout_parser.py
180/270度のテストPDFでは、pdfplumberベースの幾何学的テキスト順序が文字を逆順にした。該当角度では元PDFの文字ストリーム順で組み立て直すように変更した。文章の読み順や複数段組に対する汎用的な保証はない。

## 注意点・未検証
- `tagged.pdf` は単一P(MCID=0)の簡易PDF。複雑なタグ階層、MCIDに紐づくFigure、複雑な表構造は未検証。
- スキャンPDFはOCRが走るのではなく、後段のOCRが必要と判定されるところまでを検証。
- 回転時の文字順修正は、今回の検証PDFに対する修正。複数の文字方向が混在するPDFには追加試験が必要。
- 同一bboxに別画像が重なっているケースは重複排除で失われる可能性がある。
- HTMLファイルの生成は確認したが、ブラウザ各種のインタラクションやレイアウトの完全再現は未確認。
- テストは100dpi。通常設定の600dpiでの画像切り出し精度および高負荷は今回未試験。

## 実行例
`python main.py test_pdfs/base.pdf --dpi 100 --page-image-dpi 100`

## 収録
- `src/` 修正後の10ファイル
- `test_pdfs/` 再現可能な11個のPDF
- `test_results/` 各ケースのJSON、ページ画像、bboxマップ、検証用HTML、画像切り出し

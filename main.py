import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

import pdfplumber

from pdf_classifier import PDFClassifier, ClassifierConfig
from pdf_parser import parse_page
from image_extractor import extract_images
from text_normalizer import normalize_text
from sync_image_count import sync_image_count
from bbox_map import create_map
from layout_generator import generate_layout
from geometry import (normalize_structure_bboxes, normalize_image_bboxes,
                      normalize_classification_bboxes)


def save_json(data: dict, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=str)

def normalize_page(parsed: dict) -> list:
    """Normalize all searchable tree nodes, including layout text lines."""
    replacements = []
    seen = set()

    def update(obj: dict, key: str) -> None:
        text = obj.get(key)
        if not isinstance(text, str):
            return
        normalized = normalize_text(text)
        if not isinstance(normalized, str):
            raise TypeError("normalize_text() must return str")
        if text != normalized and (text, normalized) not in seen:
            seen.add((text, normalized))
            replacements.append({"before": text, "after": normalized})
        obj[key] = normalized

    for node in walk_structure(parsed.get("structure", [])):
        update(node, "text")
        for line in node.get("lines", []):
            update(line, "text")
    update(parsed, "unassigned_text")
    return replacements


def element_value(element, key, default=None):
    if isinstance(element, dict):
        return element.get(key, default)
    return getattr(element, key, default)


def walk_structure(elements):
    for element in elements or []:
        yield element
        yield from walk_structure(element_value(element, "children", []))


def print_verbose(page, classification: dict, parsed: dict,
                  images: list[dict], replacements: list[dict]) -> None:
    print("\n" + "=" * 60)
    print(f"PAGE {page.page_number}")
    print("=" * 60)

    features = classification.get("features", {})
    processing = classification.get("processing", {})
    print("\n[PDF判定]")
    print("  type:", classification.get("type"))
    print("  primary:", processing.get("primary"))
    print("  chars:", features.get("text_char_count"))
    print("  images:", features.get("image_count"))
    print("  image_coverage:", features.get("image_coverage"))

    structure = page.structure_tree or []
    chars = page.chars
    char_mcids = {c["mcid"] for c in chars if c.get("mcid") is not None}
    tree_mcids = set()
    for element in walk_structure(structure):
        tree_mcids.update(
            v for v in (element_value(element, "mcids", []) or [])
            if v is not None
        )
    tagged_count = sum(c.get("mcid") is not None for c in chars)
    print("\n[PDF構造診断]")
    print("  Structure Tree:", "あり" if structure else "なし")
    print(f"  全文字数: {len(chars)}")
    print(f"  MCIDあり: {tagged_count}")
    print(f"  MCIDなし: {len(chars) - tagged_count}")
    print(f"  MCID種類数(文字側): {len(char_mcids)}")
    print(f"  MCID種類数(構造側): {len(tree_mcids)}")
    print("  構造側にない文字MCID:", sorted(char_mcids - tree_mcids))
    print("  文字側にない構造MCID:", sorted(tree_mcids - char_mcids))
    if not structure:
        print("  注意: このページに論理構造ツリーがありません。")

    print("\n[MCIDサンプル(先頭20文字)]")
    for index, char in enumerate(chars[:20], 1):
        print(f"  {index:02d}: {char.get('text')!r} "
              f"mcid={char.get('mcid')} tag={char.get('tag')}")

    print("\n[Structure Tree]")
    if not structure:
        print("  Structure Treeなし")
    else:
        def print_structure(elements, level=0):
            for element in elements:
                indent = "  " * level
                print(f"{indent}- {element_value(element, 'type')} "
                      f"mcids={element_value(element, 'mcids', [])}")
                print_structure(element_value(element, "children", []) or [], level + 1)
        print_structure(structure)

    print("\n[解析結果]")
    print("  parser_mode:", parsed.get("parser_mode"))
    blocks = [node for node in walk_structure(parsed.get("structure", []))
              if node.get("text")]
    print(f"  ブロック数: {len(blocks)}")
    for index, block in enumerate(blocks, 1):
        print(f"\n--- block {index} ---")
        print("id:", block.get("id"))
        print("type:", block.get("type"))
        print("text:")
        print(block.get("text", ""))

    print("\n[構造タグに紐づかないテキスト]")
    print(parsed.get("unassigned_text") or "  なし")

    print("\n[画像抽出]")
    print(f"  抽出画像数: {len(images)}")
    for image in images:
        print(f"  id: {image.get('id')}")
        print(f"  file: {image.get('file')}")
        print(f"  bbox: {image.get('bbox')}")
        print(f"  dpi: {image.get('dpi')}")
        print(f"  size: {image.get('width')} x {image.get('height')}")

    print("\n[ページ内文字置換 (重複除去済み)]")
    if replacements:
        for entry in replacements:
            print(f"  {entry['before']!r} -> {entry['after']!r}")
    else:
        print("  なし")

    print("\n[pdfplumber 生テキスト行 (正規化前)]")
    for index, line in enumerate(page.extract_text_lines(), 1):
        print(f"  {index:03d}: {line.get('text')!r}")


def save_page_image(page, output_dir: Path, dpi: int) -> dict:
    """Render the displayed PDF page once; boxes are relative to this image."""
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = f"page_{page.page_number:03d}.png"
    rendered = page.to_image(resolution=dpi, antialias=True)
    rendered.save(str(output_dir / filename), format="PNG", quantize=False)
    return {
        "file": f"pages/{filename}",
        "width": rendered.original.width,
        "height": rendered.original.height,
        "dpi": dpi,
    }


def analyze_pdf(pdf_path: Path, output_dir: Path,
                dpi: int = 600, verbose: bool = False,
                page_image_dpi: int = 150) -> None:
    classifier = PDFClassifier(ClassifierConfig())
    classification_result = classifier.classify(str(pdf_path))
    classifications = classification_result.get("pages", [])

    with pdfplumber.open(str(pdf_path)) as pdf:
        total_pages = len(pdf.pages)
        if len(classifications) != total_pages:
            raise RuntimeError("PDFページ数と判定結果の件数が一致しません。")

        print(f"PDF: {pdf_path.name}")
        print(f"ページ数: {total_pages}")
        print(f"画像出力DPI: {dpi}")
        for index, page in enumerate(pdf.pages, 1):
            page_number = page.page_number
            print(f"\n[{index}/{total_pages}] ページ解析中: {page_number}")
            classification = classifications[index - 1]
            # PDFの同位置に重ね描きされた文字を解析前に除去する。
            # フォント名やサイズが異なる装飾レイヤーも重複候補にする。
            # 座標/MCIDを保持したFilteredPageを渡すので構造・bbox処理は共通。
            text_page = page.dedupe_chars(tolerance=1, extra_attrs=())
            parsed = parse_page(text_page)
            replacements = normalize_page(parsed)
            images = extract_images(page, output_dir / "images", dpi=dpi)
            # Preserve PDF-point coordinates until region image cropping completes.
            normalize_structure_bboxes(parsed.get("structure", []), page)
            normalize_image_bboxes(images, page)
            normalize_classification_bboxes(classification, page)
            page_image = (save_page_image(page, output_dir / "pages", page_image_dpi)
                          if page_image_dpi else None)

            result = {
                "page": page_number,
                "classification": classification,
                "parsed": parsed,
                "images": images,
                "replacements": replacements,
                "bbox_coordinate_system": "relative_top_left_xyxy",
                **({"page_image": page_image} if page_image is not None else {}),
            }
            sync_image_count(result)  # Sync counts after image deduplication.
            filename = f"page_{page_number:03d}.json"
            save_json(result, output_dir / filename)
            if page_image is not None:
                map_path = create_map(output_dir / filename)
                print(f"  bbox map: {map_path.name}")
                layout_path = generate_layout(output_dir / filename)
                print(f"  HTML layout: {layout_path.name}")
            print(f"  JSON保存: {filename}")
            print(f"  ブロック数: {sum(bool(node.get("text")) for node in walk_structure(parsed.get("structure", [])))}")
            print(f"  画像数: {len(images)}")
            print(f"  文字置換種類数: {len(replacements)}")
            if verbose:
                print_verbose(page, classification, parsed, images, replacements)

    print("\n全ページの解析が完了しました。")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="PDFをページ単位で解析し、構造付きJSONと画像PNGを出力します。"
    )
    parser.add_argument("pdf", help="入力PDFファイル")
    parser.add_argument("-v", "--verbose", action="store_true", help="詳細ログを表示")
    parser.add_argument("--dpi", type=int, default=600, help="画像領域切り出しDPI (default: 600)")
    parser.add_argument("--page-image-dpi", type=int, default=150,
                        help="ページ全体PNGのDPI (default: 150; 0で出力しない)")
    args = parser.parse_args()

    pdf_path = Path(args.pdf).resolve()
    if not pdf_path.is_file() or pdf_path.suffix.lower() != ".pdf":
        parser.error(f"有効なPDFファイルを指定してください: {pdf_path}")
    if not 72 <= args.dpi <= 1200:
        parser.error("DPIは72～1200で指定してください。")
    if args.page_image_dpi != 0 and not 72 <= args.page_image_dpi <= 600:
        parser.error("--page-image-dpiは0または72～600で指定してください。")

    output_dir = pdf_path.parent / pdf_path.stem
    if output_dir.exists() and not output_dir.is_dir():
        parser.error(f"出力先がフォルダではありません: {output_dir}")

    temp_dir = Path(tempfile.mkdtemp(prefix=f".{pdf_path.stem}_", dir=str(pdf_path.parent)))
    try:
        analyze_pdf(pdf_path, temp_dir, dpi=args.dpi, verbose=args.verbose,
                    page_image_dpi=args.page_image_dpi)
        if output_dir.exists():
            print(f"\n既存フォルダを削除: {output_dir}")
            shutil.rmtree(output_dir)
        temp_dir.rename(output_dir)
        print("\n" + "=" * 60)
        print("処理完了")
        print("=" * 60)
        print(f"出力先: {output_dir}")
        print(f"画像保存先: {output_dir / 'images'}")
        return 0
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        if temp_dir.exists():
            shutil.rmtree(temp_dir)


if __name__ == "__main__":
    sys.exit(main())

"""PDF page/region routing classifier. No OCR is performed here."""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pdfplumber

BBox = tuple[float, float, float, float]


@dataclass(frozen=True)
class ClassifierConfig:
    min_text_chars: int = 20
    full_page_image_ratio: float = 0.75
    mixed_image_ratio: float = 0.10
    min_region_image_ratio: float = 0.02
    min_ocr_region_area_ratio: float = 0.03
    # If meaningful selectable text coincides with an image, it may be an OCR layer.
    image_text_overlap_threshold: float = 0.60


def _intersect(a: BBox, b: BBox) -> BBox | None:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None


def _area(r: BBox) -> float:
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def _union_area(boxes: list[BBox]) -> float:
    """Exact union area of axis-aligned rectangles; prevents double counting."""
    if not boxes:
        return 0.0
    xs = sorted({x for b in boxes for x in (b[0], b[2])})
    total = 0.0
    for left, right in zip(xs, xs[1:]):
        if right <= left:
            continue
        intervals = sorted((b[1], b[3]) for b in boxes if b[0] < right and b[2] > left)
        covered = 0.0
        end = float('-inf')
        for top, bottom in intervals:
            covered += max(0.0, bottom - max(top, end))
            end = max(end, bottom)
        total += (right - left) * covered
    return total


def _box_from_image(image: dict[str, Any], page_box: BBox) -> BBox | None:
    try:
        box = (float(image['x0']), float(image['top']),
               float(image['x1']), float(image['bottom']))
        return _intersect(box, page_box)
    except (KeyError, TypeError, ValueError):
        return None


def _char_center_inside(character: dict[str, Any], box: BBox) -> bool:
    try:
        x = (float(character['x0']) + float(character['x1'])) / 2
        y = (float(character['top']) + float(character['bottom'])) / 2
        return box[0] <= x <= box[2] and box[1] <= y <= box[3]
    except (KeyError, TypeError, ValueError):
        return False


class PDFClassifier:
    def __init__(self, config: ClassifierConfig | None = None) -> None:
        self.config = config or ClassifierConfig()

    def classify_page(self, page: Any) -> dict[str, Any]:
        cfg = self.config
        page_box: BBox = (0.0, 0.0, float(page.width), float(page.height))
        page_area = _area(page_box)
        chars = [c for c in page.chars if str(c.get('text', '')).strip()]
        text_count = len(chars)
        has_text = text_count >= cfg.min_text_chars
        try:
            has_tags = bool(page.structure_tree)
        except (ValueError, KeyError, TypeError):
            has_tags = False

        image_boxes = [b for im in page.images if (b := _box_from_image(im, page_box))]
        image_coverage = min(1.0, _union_area(image_boxes) / page_area) if page_area else 0.0

        # Evidence per image. A region with selectable text is treated as uncertain
        # rather than blindly OCRed because the text may be an existing OCR layer.
        regions: list[dict[str, Any]] = []
        for i, box in enumerate(image_boxes, start=1):
            ratio = _area(box) / page_area if page_area else 0.0
            if ratio < cfg.min_region_image_ratio:
                continue
            region_chars = sum(_char_center_inside(c, box) for c in chars)
            if region_chars >= cfg.min_text_chars and ratio >= cfg.min_ocr_region_area_ratio:
                method = 'review_text_layer'
                reason = 'image_with_overlapping_text'
            elif ratio >= cfg.min_ocr_region_area_ratio and region_chars < cfg.min_text_chars:
                method = 'ocr'
                reason = 'image_without_sufficient_text'
            else:
                method = 'skip'
                reason = 'small_image'
            regions.append({
                'id': f'p{page.page_number}-img{i}',
                'bbox': [round(v, 2) for v in box],
                'page_area_ratio': round(ratio, 4),
                'text_char_count': region_chars,
                'method': method,
                'reason': reason,
            })

        if has_text:
            if image_coverage >= cfg.mixed_image_ratio:
                page_type = 'mixed'
            elif has_tags:
                page_type = 'tagged'
            else:
                page_type = 'text'
        elif image_coverage >= cfg.full_page_image_ratio:
            page_type = 'image'
        elif image_coverage > 0:
            page_type = 'image_or_graphics'
        else:
            page_type = 'unknown'

        if has_text:
            primary = 'tagged_extractor' if has_tags else 'text_extractor'
        elif page_type == 'image':
            primary = 'ocr'
        else:
            primary = 'layout_or_manual_review'

        ocr_regions = [r for r in regions if r['method'] == 'ocr']
        # Full scanned pages: OCR the whole page, not all individual tiles.
        if page_type == 'image':
            ocr_scope = 'page'
            ocr_regions = []
        elif ocr_regions:
            ocr_scope = 'regions'
        else:
            ocr_scope = 'none'

        warnings: list[str] = []
        if text_count and not has_text:
            warnings.append('too_few_selectable_characters')
        if has_tags:
            warnings.append('tag_tree_presence_does_not_guarantee_correct_grouping')
        if any(r['method'] == 'review_text_layer' for r in regions):
            warnings.append('overlapping_image_text_requires_quality_check')
        if page_type in ('unknown', 'image_or_graphics'):
            warnings.append('manual_or_layout_review_recommended')
        if has_text and image_coverage >= cfg.full_page_image_ratio:
            warnings.append('possible_scanned_pdf_with_ocr_text_layer')

        return {
            'page': page.page_number,
            'type': page_type,
            'features': {
                'text_char_count': text_count,
                'has_usable_text': has_text,
                'has_structure_tree': has_tags,
                'image_count': len(image_boxes),
                'image_coverage': round(image_coverage, 4),
                'vector_count': len(page.lines) + len(page.rects) + len(page.curves),
            },
            'processing': {
                'primary': primary,
                'ocr_scope': ocr_scope,
                'ocr_regions': [r['id'] for r in ocr_regions],
            },
            'regions': regions,
            'warnings': warnings,
        }

    def classify(self, pdf_path: str | Path, password: str | None = None) -> dict[str, Any]:
        path = Path(pdf_path)
        if not path.is_file():
            raise FileNotFoundError(f'PDF not found: {path}')
        results = []
        with pdfplumber.open(path, password=password) as pdf:
            for page in pdf.pages:
                results.append(self.classify_page(page))
                page.close()
        return {'file': str(path), 'config': asdict(self.config), 'pages': results}


def main() -> None:
    parser = argparse.ArgumentParser(description='Classify PDF pages for extraction/OCR routing')
    parser.add_argument('pdf', type=Path)
    parser.add_argument('-o', '--output', type=Path, help='write result JSON to this file')
    parser.add_argument('--password', help='password for encrypted PDF')
    args = parser.parse_args()
    try:
        result = PDFClassifier().classify(args.pdf, password=args.password)
        content = json.dumps(result, ensure_ascii=False, indent=2)
        if args.output:
            args.output.write_text(content + '\n', encoding='utf-8')
            print(f'Wrote {args.output}')
        else:
            print(content)
    except Exception as exc:
        parser.exit(1, f'Error: {exc}\n')


if __name__ == '__main__':
    main()

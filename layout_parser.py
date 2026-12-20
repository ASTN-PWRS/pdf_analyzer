"""Heuristic text-block grouping for PDFs without useful logical tags.

No OCR or document-semantic inference. Uses basic line geometry and font metadata.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import Any

from pdfplumber.utils import extract_text


@dataclass(frozen=True)
class LayoutConfig:
    # Adjacent lines closer than this multiple of typical line height can merge.
    max_gap_height_ratio: float = 0.75
    # Lines with noticeably different sizes are kept separate.
    max_font_ratio: float = 1.25
    # Left edges may differ by a small amount (points).
    x_start_tolerance: float = 18.0
    # Do not merge side-by-side text (requires horizontal overlap).
    min_horizontal_overlap: float = 0.18


def _bbox(chars: list[dict[str, Any]]) -> list[float]:
    return [round(min(c['x0'] for c in chars), 2),
            round(min(c['top'] for c in chars), 2),
            round(max(c['x1'] for c in chars), 2),
            round(max(c['bottom'] for c in chars), 2)]


def _font_size(chars: list[dict[str, Any]]) -> float:
    return float(median([float(c.get('size') or 0) for c in chars]))


def _overlap(a: list[float], b: list[float]) -> float:
    width = max(0.01, min(a[2] - a[0], b[2] - b[0]))
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) / width


def parse_layout_page(page: Any, chars: list[dict[str, Any]] | None = None,
                      config: LayoutConfig | None = None) -> list[dict[str, Any]]:
    """Extract text blocks with per-line text and bounding boxes.

    `chars` limits extraction to unassigned chars on partially tagged pages.
    Line finding is delegated to pdfplumber; grouping is our own heuristic.
    """
    config = config or LayoutConfig()
    selected = page.chars if chars is None else chars
    if not selected:
        return []

    allowed = {id(c) for c in selected}
    source_index = {id(c): i for i, c in enumerate(page.chars)}
    lines = []
    for line in page.extract_text_lines(return_chars=True, strip=True):
        line_chars = [c for c in line.get('chars', []) if id(c) in allowed]
        if not line_chars:
            continue
        text = (extract_text(line_chars, x_tolerance=3, y_tolerance=3) or '').strip()
        # For pages rotated 180/270 degrees, geometric reading order can
        # reverse each word. Recover the glyph order from the PDF content stream.
        # This is purposely local to layout blocks: MCID structure is unchanged.
        if getattr(page, 'rotation', 0) in (180, 270):
            text = ''.join(c.get('text', '') for c in
                           sorted(line_chars, key=lambda c: source_index[id(c)])).strip()
        if not text:
            continue
        lines.append({'text': text, 'bbox': _bbox(line_chars),
                      'font_size': _font_size(line_chars)})

    # Geometry-based reading order. This remains an approximation for columns.
    lines.sort(key=lambda l: (l['bbox'][1], l['bbox'][0]))
    blocks: list[list[dict[str, Any]]] = []
    for line in lines:
        if not blocks:
            blocks.append([line])
            continue
        prev = blocks[-1][-1]
        a, b = prev['bbox'], line['bbox']
        prev_height = max(1, a[3] - a[1])
        gap = b[1] - a[3]
        size_ratio = max(prev['font_size'], line['font_size'], 1) / max(
            min(prev['font_size'], line['font_size']), 1)
        same_column = (_overlap(a, b) >= config.min_horizontal_overlap
                       or abs(a[0] - b[0]) <= config.x_start_tolerance)
        # Strong negative gap suggests a side-by-side column, not a new line.
        is_following_line = gap >= -0.2 * prev_height
        if (is_following_line and gap <= max(3.0, prev_height * config.max_gap_height_ratio)
                and size_ratio <= config.max_font_ratio and same_column):
            blocks[-1].append(line)
        else:
            blocks.append([line])

    result = []
    for index, group in enumerate(blocks, 1):
        result.append({
            'id': f'layout-{index:04d}',
            'structure_id': None,
            'type': 'LayoutTextBlock',
            'text': '\n'.join(line['text'] for line in group),
            'bbox': [round(min(line['bbox'][0] for line in group), 2),
                     round(min(line['bbox'][1] for line in group), 2),
                     round(max(line['bbox'][2] for line in group), 2),
                     round(max(line['bbox'][3] for line in group), 2)],
            'lines': group,
            'mcids': [],
            'method': 'layout_heuristic',
        })
    return result

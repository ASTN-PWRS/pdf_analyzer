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
    # Text on one line is split where the horizontal gap between two visible
    # characters exceeds this many font sizes (table cells, flowchart shapes,
    # swimlane columns). 0 or less disables the split.
    max_char_gap_ratio: float = 2.0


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


def _split_line_by_gap(chars: list[dict[str, Any]],
                       config: LayoutConfig) -> list[list[dict[str, Any]]]:
    """Split the characters of one line where a wide horizontal gap separates them.

    pdfplumber joins everything at the same height into one line, even text
    that lives in different cells or shapes. The gap is measured between
    visible characters only, so a run of drawn spaces does not hide it.
    """
    if config.max_char_gap_ratio <= 0:
        return [chars]
    limit = config.max_char_gap_ratio * max(_font_size(chars), 1.0)
    segments: list[list[dict[str, Any]]] = [[]]
    last_x1: float | None = None
    for char in sorted(chars, key=lambda c: (c['x0'], c['x1'])):
        visible = bool(str(char.get('text', '')).strip())
        if visible and last_x1 is not None and char['x0'] - last_x1 > limit:
            segments.append([])
        segments[-1].append(char)
        if visible:
            last_x1 = char['x1'] if last_x1 is None else max(last_x1, char['x1'])
    return [segment for segment in segments if segment]


def _same_column(a: list[float], b: list[float], config: LayoutConfig) -> bool:
    return (_overlap(a, b) >= config.min_horizontal_overlap
            or abs(a[0] - b[0]) <= config.x_start_tolerance)


def _follows(prev: dict[str, Any], line: dict[str, Any], config: LayoutConfig) -> bool:
    """True when `line` continues the block whose last line is `prev`."""
    a, b = prev['bbox'], line['bbox']
    prev_height = max(1, a[3] - a[1])
    gap = b[1] - a[3]
    size_ratio = max(prev['font_size'], line['font_size'], 1) / max(
        min(prev['font_size'], line['font_size']), 1)
    # Strong negative gap suggests a side-by-side column, not a new line.
    is_following_line = gap >= -0.2 * prev_height
    return (is_following_line and gap <= max(3.0, prev_height * config.max_gap_height_ratio)
            and size_ratio <= config.max_font_ratio and _same_column(a, b, config))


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
        all_chars = [c for c in line.get('chars', []) if id(c) in allowed]
        if not all_chars:
            continue
        for line_chars in _split_line_by_gap(all_chars, config):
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
        # Lines are sorted top-to-bottom, so side-by-side text (cells, columns)
        # alternates between blocks. Look back past blocks in other columns for
        # the block this line continues; a block in the same column that it does
        # not continue ends the search.
        target = None
        for block in reversed(blocks):
            last = block[-1]
            if _follows(last, line, config):
                target = block
                break
            if _same_column(last['bbox'], line['bbox'], config):
                break
        if target is None:
            blocks.append([line])
        else:
            target.append(line)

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

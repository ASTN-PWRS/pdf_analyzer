"""Convert pdfplumber top-origin boxes into page-image-relative [0,1] boxes."""
from __future__ import annotations
from typing import Any
import math


def normalize_bbox(bbox: Any, page: Any) -> list[float] | None:
    """Normalize the (x0, top, x1, bottom) bbox relative to the page image.

    pdfplumber character/image `top` coordinates refer to the document's
    top-origin coordinates. `page.bbox` identifies the displayed page area;
    its offset matters for cropped/nonzero-origin pages.
    """
    if bbox is None:
        return None
    try:
        if len(bbox) != 4:
            return None
        values = [float(v) for v in bbox]
        if not all(math.isfinite(v) for v in values):
            return None
        # page.to_image() renders the visible CropBox, not always the MediaBox.
        # Use the same reference rectangle for JSON normalized coordinates.
        visible_box = getattr(page, "cropbox", None) or page.bbox
        left, top, right, bottom = map(float, visible_box)
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0:
            raise ValueError('Invalid page dimensions')
        x0, y0, x1, y1 = values
        # Normalize and clip to page boundaries. Preserve the xyxy order.
        n = [(x0-left)/width, (y0-top)/height,
             (x1-left)/width, (y1-top)/height]
        n = [round(min(1.0, max(0.0, v)), 6) for v in n]
        if n[2] < n[0] or n[3] < n[1]:
            return None
        return n
    except (TypeError, ValueError, OverflowError):
        return None


def normalize_structure_bboxes(nodes: list[dict], page: Any) -> None:
    """Modify only bbox fields, preserving MCID/text/method/tree semantics."""
    for node in nodes:
        if 'bbox' in node:
            node['bbox'] = normalize_bbox(node['bbox'], page)
        for line in node.get('lines', []):
            if 'bbox' in line:
                line['bbox'] = normalize_bbox(line['bbox'], page)
        normalize_structure_bboxes(node.get('children', []), page)


def normalize_image_bboxes(images: list[dict], page: Any) -> None:
    for image in images:
        if 'bbox' in image:
            image['bbox'] = normalize_bbox(image['bbox'], page)


def normalize_classification_bboxes(classification: dict, page: Any) -> None:
    for region in classification.get('regions', []):
        if 'bbox' in region:
            region['bbox'] = normalize_bbox(region['bbox'], page)

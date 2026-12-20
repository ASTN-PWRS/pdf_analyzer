"""Extract PDF content into a unified hierarchical structure (no OCR)."""
from __future__ import annotations

from collections import defaultdict
import math
from typing import Any

from pdfplumber.utils import extract_text
from layout_parser import parse_layout_page


def _text(chars: list[dict[str, Any]]) -> str:
    if not chars:
        return ""
    return (extract_text(chars, x_tolerance=3, y_tolerance=3) or "").strip()


def _geometry(chars: list[dict[str, Any]]) -> list[float] | None:
    if not chars:
        return None
    return [round(min(c["x0"] for c in chars), 2),
            round(min(c["top"] for c in chars), 2),
            round(max(c["x1"] for c in chars), 2),
            round(max(c["bottom"] for c in chars), 2)]



def _union_bboxes(boxes: list[list[float] | None]) -> list[float] | None:
    """Union valid pdfplumber top-left boxes, before page normalization."""
    valid = [b for b in boxes if b is not None and len(b) == 4
             and b[0] <= b[2] and b[1] <= b[3]]
    if not valid:
        return None
    return [min(b[0] for b in valid), min(b[1] for b in valid),
            max(b[2] for b in valid), max(b[3] for b in valid)]


def _object_bbox(obj: dict[str, Any]) -> list[float] | None:
    """Read the top-origin geometry of a drawable PDF object."""
    try:
        box = [float(obj[k]) for k in ("x0", "top", "x1", "bottom")]
        if any(not math.isfinite(v) for v in box):
            return None
        return box if box[0] <= box[2] and box[1] <= box[3] else None
    except (KeyError, ValueError, TypeError, OverflowError):
        return None


def _descendant_text(node: dict[str, Any]) -> list[str]:
    """Collect text once per branch, avoiding nested P aggregation duplication."""
    if node.get("type") == "P" and node.get("text"):
        return [node["text"]]
    parts = [node["text"]] if node.get("text") else []
    for child in node.get("children", []):
        parts.extend(_descendant_text(child))
    return parts


def parse_page(page: Any) -> dict[str, Any]:
    """Return a Document tree for tagged, untagged and mixed PDFs.

    Logical PDF tags are preserved when available. Text without usable
    structure tags is added as LayoutTextBlock children. The Document
    node has only id, type and children. No duplicate top-level blocks.
    """
    chars = page.chars
    by_mcid: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for char in chars:
        if isinstance(char.get("mcid"), int):
            by_mcid[char["mcid"]].append(char)

    # Figures usually have images, curves or vector paths rather than chars.
    # Associate drawable geometry only when the object's MCID matches.
    graphics_by_mcid: dict[int, list[list[float]]] = defaultdict(list)
    for obj in (list(page.images) + list(page.curves) +
                list(page.rects) + list(page.lines)):
        mcid = obj.get("mcid")
        if isinstance(mcid, int):
            box = _object_bbox(obj)
            if box is not None:
                graphics_by_mcid[mcid].append(box)

    used_mcids: set[int] = set()

    def walk(element: dict[str, Any], path: str) -> dict[str, Any]:
        own_mcids = list(dict.fromkeys(element.get("mcids") or []))
        used_mcids.update(own_mcids)
        own_chars = [c for mid in own_mcids for c in by_mcid.get(mid, [])]
        own_text = _text(own_chars)
        children = [walk(child, f"{path}.{i}")
                    for i, child in enumerate(element.get("children") or [], 1)]
        kind = element.get("type")
        node: dict[str, Any] = {"id": path, "type": kind, "children": children}
        if kind != "Document":
            if own_mcids:
                node["mcids"] = own_mcids
            if own_text:
                node["text"] = own_text

            geometry_sources = [_geometry(own_chars)]
            # Bounding-box union of children gives P/Sect/Table/etc. geometry.
            geometry_sources.extend(child.get("bbox") for child in children)
            if kind == "Figure":
                geometry_sources.extend(
                    box for mid in own_mcids for box in graphics_by_mcid.get(mid, [])
                )
            bbox = _union_bboxes(geometry_sources)
            if bbox is not None:
                node["bbox"] = [round(value, 2) for value in bbox]

            if kind == "P":
                # P serves as the searchable paragraph; Span text remains intact.
                parts = ([own_text] if own_text else [])
                for child in children:
                    parts.extend(_descendant_text(child))
                if parts:
                    node["text"] = "\n".join(parts)

            node["method"] = "structure_tree"
            for prop in ("title", "lang", "alt_text", "actual_text"):
                val = element.get(prop)
                if val is not None:
                    node[prop] = val
        return node

    tree = page.structure_tree or []
    has_structure_tree = bool(tree)
    if len(tree) == 1 and tree[0].get("type") == "Document":
        document = walk(tree[0], "s1")
    else:
        document = {
            "id": "s1", "type": "Document",
            "children": [walk(el, f"s1.{i}") for i, el in enumerate(tree, 1)],
        }

    # Any unrepresented characters are added as layout-based blocks.
    remaining = [c for c in chars if c.get("mcid") not in used_mcids]
    orphan_text = _text(remaining)
    layout_blocks = parse_layout_page(page, chars=remaining) if remaining else []
    for block in layout_blocks:
        path = f"s1.{len(document['children']) + 1}"
        layout_node = {
            "id": path,
            "type": "LayoutTextBlock",
            "text": block["text"],
            "bbox": block["bbox"],
            "lines": block["lines"],
            "method": "layout_heuristic",
            "children": [],
        }
        document["children"].append(layout_node)

    return {
        "page": page.page_number,
        "has_structure_tree": has_structure_tree,
        "structure": [document],
        "unassigned_text": orphan_text if has_structure_tree else "",
        "parser_mode": ("tagged_with_layout_fallback" if remaining else "tagged")
                       if has_structure_tree else "layout",
        "requires_ocr_fallback": not bool(chars),
        "notes": ["OCR not performed; image-only text remains unavailable"] if not chars else [],
    }

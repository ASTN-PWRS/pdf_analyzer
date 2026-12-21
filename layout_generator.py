"""Generate a JavaScript-free PDF extraction inspection page.

Text blocks: hover/focus reveals ID and extracted text.
Images: permanent colored bbox + small ID label, as in bbox_map.py.

CLI: python layout_generator.py OUTPUT_DIR [--all-types]
     python layout_generator.py OUTPUT_DIR/page_001.json
"""
from __future__ import annotations

import argparse
import html
import json
import math
from pathlib import Path
from typing import Any

COLORS = {
    "P": "#16a34a", "LayoutTextBlock": "#2563eb",
    "Span": "#0d9488", "H1": "#16a34a", "H2": "#16a34a",
    "Table": "#a16207", "Figure": "#db2777", "Image": "#ea580c",
    "Sect": "#ca8a04", "default": "#64748b",
}
MAIN_TEXT = {"P", "LayoutTextBlock", "H1", "H2", "H3", "H4", "H5", "H6", "Caption", "L", "LI", "Table"}
IMAGE_TYPES = {"image", "figure", "photo", "picture"}


def _bbox(value: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        a, b, c, d = (float(x) for x in value)
    except (ValueError, TypeError):
        return None
    if not all(math.isfinite(x) for x in (a,b,c,d)):
        return None
    # Expected input: page-normalized bbox, not raw PDF points.
    a, b, c, d = max(0, a), max(0, b), min(1, c), min(1, d)
    if a >= c or b >= d:
        return None
    return a,b,c,d


def _walk(items: Any):
    if isinstance(items, dict):
        yield items
        for child in items.get("children") or []:
            yield from _walk(child)
    elif isinstance(items, list):
        for item in items:
            yield from _walk(item)


def _elements(data: dict, all_types: bool = False) -> list[dict]:
    structure = (data.get("parsed") or {}).get("structure") or data.get("structure") or []
    nodes = list(_walk(structure))
    result = []
    for n in nodes:
        typ = str(n.get("type") or "")
        if typ.lower() == "document":
            continue
        coords = _bbox(n.get("bbox"))
        if not coords:
            continue
        text = str(n.get("text") or n.get("own_text") or "").strip()
        is_image = typ.lower() in IMAGE_TYPES
        if not is_image and not text:
            continue
        if not is_image and not all_types and typ not in MAIN_TEXT:
            # Allow a leaf Span if no P wrapper exists (handled separately below).
            continue
        result.append({"id": str(n.get("id") or ""), "type": typ, "bbox": coords,
                       "text": text, "is_image": is_image})

    # Include spans that are not enclosed by any displayed text bbox.
    if not all_types:
        for n in nodes:
            if n.get("type") != "Span":
                continue
            coords = _bbox(n.get("bbox"))
            text = str(n.get("text") or "").strip()
            if not coords or not text:
                continue
            cx, cy = (coords[0]+coords[2])/2, (coords[1]+coords[3])/2
            wrapped = any(not e["is_image"] and e["type"] != "Span" and
                          e["bbox"][0] <= cx <= e["bbox"][2] and
                          e["bbox"][1] <= cy <= e["bbox"][3] for e in result)
            if not wrapped:
                result.append({"id": str(n.get("id") or ""), "type": "Span", "bbox": coords,
                               "text": text, "is_image": False})

    for image in data.get("images") or []:
        coords = _bbox(image.get("bbox"))
        if coords:
            result.append({"id": str(image.get("id") or image.get("image_id") or ""),
                           "type": "Image", "bbox": coords, "text": "", "is_image": True})
    # Deduplicate only identical type/id/coordinates; do not conflate distinct overlapping items.
    unique: dict[tuple, dict] = {}
    for e in result:
        unique[(e["id"], e["type"], e["bbox"])] = e
    return list(unique.values())


def _find_image(json_file: Path, data: dict, image_path: str | Path | None) -> Path:
    if image_path:
        path = Path(image_path)
        return path if path.is_absolute() else (json_file.parent / path).resolve()
    name = json_file.stem.removeprefix("page_")
    info = data.get("page_image") or {}
    candidates = []
    if isinstance(info, dict):
        for key in ("file", "path", "filename"):
            if info.get(key):
                candidates.extend([json_file.parent / info[key], json_file.parent / "pages" / Path(info[key]).name])
    candidates.extend([json_file.parent / "pages" / f"page_{name}.png", json_file.parent / f"page_{name}.png"])
    for p in candidates:
        if p.is_file():
            return p.resolve()
    raise FileNotFoundError(f"Page PNG not found for {json_file.name}")


def generate_layout(json_path: str | Path | dict, image_path: str | Path | None = None,
                    output_path: str | Path | None = None, all_types: bool = False) -> Path:
    """Generate layout_NNN.html. Source JSON dict is accepted if output_path is given."""
    if isinstance(json_path, dict):
        data = json_path
        if not output_path:
            raise ValueError("output_path required when JSON data is a dict")
        json_file = Path(output_path).parent / "page_001.json"
    else:
        json_file = Path(json_path).resolve()
        data = json.loads(json_file.read_text(encoding="utf-8"))
    png = _find_image(json_file, data, image_path)
    num = json_file.stem.removeprefix("page_")
    target = Path(output_path).resolve() if output_path else png.parent / f"layout_{num}.html"
    target.parent.mkdir(parents=True, exist_ok=True)

    # SVG-free percentage positioning follows the normalized page image coordinates.
    image_url = html.escape(Path(__import__("os").path.relpath(png, target.parent)).as_posix(), quote=True)
    fragments = []
    for e in _elements(data, all_types):
        x0,y0,x1,y1 = e["bbox"]
        style = (f"left:{x0*100:.6f}%;top:{y0*100:.6f}%;"
                 f"width:{(x1-x0)*100:.6f}%;height:{(y1-y0)*100:.6f}%;")
        kind = e["type"]
        color = COLORS.get(kind, COLORS["default"])
        label = html.escape(e["id"] or "(IDなし)")
        if e["is_image"]:
            # Decorative only: never intercept hover for text inside an image rectangle.
            fragments.append(f'<div class="box image-box" style="{style}--line:{color};" '
                             f'aria-label="{html.escape(kind)}: {label}">'
                             f'<span class="image-tag">{label}</span></div>')
        else:
            text = html.escape(e["text"])
            typ = html.escape(kind)
            fragments.append(f'<div class="box text-box" style="{style}--line:{color};" '
                             f'tabindex="0" aria-label="{label}: {text}">'
                             f'<div class="tip"><strong>{label}</strong><small>{typ}</small>'
                             f'<div class="tip-text">{text}</div></div></div>')
    doc = f'''<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PDF抽出結果の確認</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;padding:16px;background:#e2e8f0;color:#0f172a;font-family:system-ui,sans-serif}}
h1{{font-size:1rem;margin:0 0 10px}}
.note{{font-size:.82rem;margin:0 0 12px;color:#334155}}
.page{{position:relative;display:block;width:min(100%,1100px);margin:auto;background:white;isolation:isolate}}
.page>img{{display:block;width:100%;height:auto}}
.box{{position:absolute;border:2px solid var(--line);background:transparent}}
.image-box{{pointer-events:none;z-index:2}}
.image-tag{{position:absolute;top:0;left:0;transform:translateY(-100%);max-width:100%;
 overflow:hidden;text-overflow:ellipsis;white-space:nowrap;padding:2px 4px;
 font:bold 10px/1.2 system-ui,sans-serif;color:white;background:var(--line);pointer-events:none}}
.text-box{{pointer-events:auto;z-index:10;cursor:help;outline-offset:2px}}
.text-box:hover,.text-box:focus-visible{{z-index:100;background:rgba(59,130,246,.12);outline:2px solid var(--line)}}
.tip{{display:none;position:absolute;top:100%;left:0;width:max-content;min-width:180px;max-width:min(360px,85vw);
 padding:8px 10px;background:#0f172a;color:white;border-radius:5px;
 box-shadow:0 3px 12px #0005;font:13px/1.45 system-ui,sans-serif;
 white-space:normal;overflow-wrap:anywhere;pointer-events:none}}
.tip small{{display:block;color:#93c5fd;margin-top:3px}}
.tip-text{{white-space:pre-wrap;margin-top:6px}}
.text-box:hover .tip,.text-box:focus-visible .tip{{display:block}}
</style></head><body>
<h1>PDF抽出結果の確認</h1>
<p class="note">文字ブロック: hover / TabでIDとtext表示。画像: 色枠とIDを常時表示。</p>
<div class="page"><img src="{image_url}" alt="PDFページ画像">{''.join(fragments)}</div>
</body></html>'''
    target.write_text(doc, encoding="utf-8")
    return target


def main() -> None:
    p = argparse.ArgumentParser(description="Create CSS only PDF layout inspection HTML")
    p.add_argument("input", type=Path, help="page_NNN.json or directory with page_*.json")
    p.add_argument("--all-types", action="store_true", help="include nested Span and Sect text if present")
    args = p.parse_args()
    paths = sorted(args.input.glob("page_*.json")) if args.input.is_dir() else [args.input]
    if not paths:
        p.error("No page_*.json files found")
    for path in paths:
        print(generate_layout(path, all_types=args.all_types))


if __name__ == "__main__":
    main()

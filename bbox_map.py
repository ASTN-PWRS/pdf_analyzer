"""Draw normalized JSON bounding boxes over existing PDF page PNG files.

CLI: python bbox_map.py output_folder [--all]
Additional dependency: Pillow
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

COLORS = {
    "P": (13, 148, 136),
    "Figure": (219, 39, 119),
    "LayoutTextBlock": (37, 99, 235),
    "image": (234, 118, 24),
    "Sect": (115, 70, 210),
    "Table": (170, 95, 25),
}
DEFAULT_TYPES = {"P", "Figure", "LayoutTextBlock", "Table"}


def iterate_nodes(nodes):
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        yield node
        yield from iterate_nodes(node.get("children", []))


def pixel_bbox(value, width, height):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    if not all(isinstance(v, (float, int)) and math.isfinite(v) and 0 <= v <= 1 for v in value):
        return None
    x0, y0, x1, y1 = value
    if x1 <= x0 or y1 <= y0:
        return None
    return (round(x0 * (width - 1)), round(y0 * (height - 1)),
            round(x1 * (width - 1)), round(y1 * (height - 1)))


def load_font(size):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "C:/Windows/Fonts/arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def create_map(json_path: Path, include_all: bool = False) -> Path:
    with json_path.open(encoding="utf-8") as file:
        data = json.load(file)
    image_info = data.get("page_image") or {}
    relative = image_info.get("file", f"pages/page_{int(data['page']):03d}.png")
    # Relative paths in JSON are relative to the output root.
    input_image = json_path.parent / relative
    if not input_image.is_file():
        alternative = json_path.parent / f"page_{int(data['page']):03d}.png"
        if alternative.is_file():
            input_image = alternative
        else:
            raise FileNotFoundError(f"Page PNG not found: {input_image}")
    if data.get("bbox_coordinate_system") != "relative_top_left_xyxy":
        raise ValueError(f"Unexpected bbox coordinate system: {json_path}")

    with Image.open(input_image) as source:
        base = source.convert("RGBA")
    width, height = base.size
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    fontsize = max(12, min(22, round(width / 85)))
    font = load_font(fontsize)
    stroke = max(2, round(width / 620))
    entries = []

    for node in iterate_nodes((data.get("parsed") or {}).get("structure", [])):
        kind = node.get("type", "")
        if kind == "Document" or (not include_all and kind not in DEFAULT_TYPES):
            continue
        coords = pixel_bbox(node.get("bbox"), width, height)
        if coords is not None and node.get("id"):
            entries.append((str(node["id"]), str(kind), coords))
    for image in data.get("images", []):
        coords = pixel_bbox(image.get("bbox"), width, height)
        if coords is not None and image.get("id"):
            entries.append((str(image["id"]), "image", coords))

    # Larger boxes first so smaller, nested boxes remain visible.
    entries.sort(key=lambda e: -(e[2][2] - e[2][0]) * (e[2][3] - e[2][1]))
    for label, kind, coords in entries:
        color = COLORS.get(kind, (120, 90, 175))
        x0, y0, x1, y1 = coords
        draw.rectangle(coords, outline=(*color, 235), width=stroke)
        # Small color badge inside top-left corner. It is semi-transparent.
        textbbox = draw.textbbox((0, 0), label, font=font)
        text_w = textbbox[2] - textbbox[0]
        text_h = textbbox[3] - textbbox[1]
        badge_w, badge_h = text_w + 10, text_h + 8
        badge_x = min(max(x0 + 1, 0), max(width - badge_w - 1, 0))
        badge_y = min(max(y0 + 1, 0), max(height - badge_h - 1, 0))
        draw.rectangle((badge_x, badge_y, badge_x + badge_w, badge_y + badge_h),
                       fill=(*color, 175))
        draw.text((badge_x + 5, badge_y + 3 - textbbox[1]), label,
                  font=font, fill=(255, 255, 255, 255),
                  stroke_width=1, stroke_fill=(0, 0, 0, 130))

    result = Image.alpha_composite(base, overlay).convert("RGB")
    map_path = input_image.with_name(f"map_{int(data['page']):03d}.png")
    result.save(map_path)
    return map_path


def main():
    parser = argparse.ArgumentParser(description="Draw bbox IDs over page PNGs")
    parser.add_argument("output_dir", type=Path, help="Folder containing page_*.json")
    parser.add_argument("--all", action="store_true", help="Draw all node types including Span and Sect")
    args = parser.parse_args()
    files = sorted(args.output_dir.glob("page_*.json"))
    if not files:
        parser.error("No page_*.json files found")
    for item in files:
        print(create_map(item, include_all=args.all))


if __name__ == "__main__":
    main()

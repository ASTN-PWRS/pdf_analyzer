from pathlib import Path
import pdfplumber


def extract_images(
    page,
    output_dir: str | Path,
    dpi: int = 600,
    padding: float = 2.0,
) -> list[dict]:

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    results = []
    # 同じ描画位置のPDF画像オブジェクトは1領域として扱う。
    # 画像IDの欠番を避け、採用分のみ連番にする。
    seen_bounds = set()

    for image in page.images:

        # PDF上の画像領域
        x0 = max(0, image["x0"] - padding)
        top = max(0, image["top"] - padding)
        x1 = min(page.width, image["x1"] + padding)
        bottom = min(page.height, image["bottom"] + padding)

        bbox = (x0, top, x1, bottom)

        if x1 <= x0 or bottom <= top:
            continue

        # 描画領域が同一の画像だけを除外する（近接画像は残す）。
        # x0/top/x1/bottom は元の画像 bbox を使い、paddingの影響を回避。
        source_bounds = (image["x0"], image["top"], image["x1"], image["bottom"])
        key = tuple(round(float(v), 3) for v in source_bounds)
        if key in seen_bounds:
            continue
        seen_bounds.add(key)
        image_id = f"p{page.page_number:03d}_img{len(results) + 1:03d}"

        # 指定領域を切り出す
        cropped = page.crop(bbox)

        # 600dpiでレンダリング
        rendered = cropped.to_image(
            resolution=dpi,
            antialias=True,
        )

        filename = f"{image_id}.png"
        output_path = output_dir / filename

        rendered.save(
            str(output_path),
            format="PNG",
            quantize=False,
        )

        results.append({
            "id": image_id,
            "type": "image",
            "page": page.page_number,
            "bbox": list(bbox),
            "dpi": dpi,
            "file": f"images/{filename}",
            "width": rendered.original.width,
            "height": rendered.original.height,
            "ocr_required": True,
        })

    return results

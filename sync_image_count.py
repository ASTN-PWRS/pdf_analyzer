"""Synchronize classification.image_count with actually emitted image records.

This does not change image extraction or deduplication. It should run only AFTER
image deduplication and BEFORE saving each page JSON.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any


def sync_image_count(page_data: dict[str, Any]) -> tuple[int, int]:
    """Update image_count in place; return (old_count, new_count).

    Supports the known schema with an `images` list at the page root or inside
    `parsed`. If both exist, requires them to have the same number of records.
    """
    if not isinstance(page_data, dict):
        raise ValueError("Page data must be a JSON object")
    candidates = []
    for obj in (page_data, page_data.get("parsed")):
        if isinstance(obj, dict) and isinstance(obj.get("images"), list):
            candidates.append(obj["images"])
    if not candidates:
        raise ValueError("Image records not found at images or parsed.images")
    counts = {len(items) for items in candidates}
    if len(counts) != 1:
        raise ValueError("images and parsed.images have different counts; refusing to guess")
    new_count = counts.pop()
    classification = page_data.get("classification")
    if not isinstance(classification, dict):
        raise ValueError("classification object is missing")
    old_count = classification.get("image_count")
    classification["image_count"] = new_count
    features = classification.get("features")
    if isinstance(features, dict):
        features["image_count"] = new_count
    # Preserve any other existing image_count fields, keeping them in sync.
    for obj in (page_data, page_data.get("parsed")):
        if isinstance(obj, dict) and "image_count" in obj:
            obj["image_count"] = new_count
    return old_count, new_count


def update_json_file(path: Path, *, backup: bool = False) -> tuple[int, int]:
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    old, new = sync_image_count(data)
    if data == json.loads(raw):
        return old, new
    if backup:
        copy = path.with_name(path.name + ".bak")
        if not copy.exists():
            copy.write_text(raw, encoding="utf-8")
    # Atomic replace, so a failed write does not truncate the original file.
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                            prefix=".image_count_", suffix=".tmp", delete=False) as tmp:
        temp_file = Path(tmp.name)
        try:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
            tmp.write("\n")
        except BaseException:
            temp_file.unlink(missing_ok=True)
            raise
    os.replace(temp_file, path)
    return old, new


def main() -> int:
    parser = argparse.ArgumentParser(description="Fix JSON image_count after image deduplication")
    parser.add_argument("target", type=Path, help="One page JSON file or output directory")
    parser.add_argument("--no-backup", action="store_true", help="Do not save .bak files")
    args = parser.parse_args()
    files = sorted(args.target.glob("page_*.json")) if args.target.is_dir() else [args.target]
    if not files:
        parser.error("No page_*.json files found")
    failures = 0
    for path in files:
        try:
            old, new = update_json_file(path, backup=not args.no_backup)
            print(f"{path}: image_count {old} -> {new}")
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            failures += 1
            print(f"ERROR {path}: {exc}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

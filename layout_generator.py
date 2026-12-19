"""Generate an offline visual PDF extraction review page from JSON and page PNG.

Run: python layout_generator.py output/page_001.json
No third-party packages needed.
"""
from __future__ import annotations

import argparse
import os
import html
import json
import math
from pathlib import Path
from urllib.parse import quote


COLORS = {
    "P": "#16803c", "Figure": "#bd4ea5", "LayoutTextBlock": "#1f71cc",
    "Table": "#a56a13", "Span": "#5b8793", "Image": "#d97706",
}


def _box(value):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        a, b, c, d = (float(v) for v in value)
    except (ValueError, TypeError):
        return None
    if not all(math.isfinite(v) for v in (a, b, c, d)):
        return None
    if not (0 <= a < c <= 1 and 0 <= b < d <= 1):
        return None
    return a, b, c, d


def _items(data):
    # Show semantic paragraph blocks only once, not again as child Span.
    def walk(nodes, in_paragraph=False):
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            kind = str(node.get("type") or "")
            text = node.get("text") if isinstance(node.get("text"), str) else ""
            box = _box(node.get("bbox"))
            is_paragraph = kind == "P" and bool(text.strip())
            # Figure nodes can contain no text but still represent a geometry.
            show = kind in {"P", "LayoutTextBlock", "Figure", "Table"}
            if kind == "Span" and not in_paragraph and text.strip():
                show = True
            if show and box:
                yield {"id": str(node.get("id", "")), "type": kind,
                       "text": text, "bbox": box, "method": str(node.get("method", ""))}
            yield from walk(node.get("children", []), in_paragraph or is_paragraph)

    yield from walk(data.get("parsed", {}).get("structure", []))
    for image in data.get("images", []):
        if isinstance(image, dict) and _box(image.get("bbox")):
            yield {"id": str(image.get("id", "")), "type": "Image", "text": "",
                   "bbox": _box(image["bbox"]), "method": "image_extraction"}


def generate_layout(json_path: str | Path, output_path: str | Path | None = None) -> Path:
    json_path = Path(json_path).resolve()
    data = json.loads(json_path.read_text(encoding="utf-8"))
    if data.get("bbox_coordinate_system") != "relative_top_left_xyxy":
        raise ValueError("JSONのbbox座標系はrelative_top_left_xyxyである必要があります")
    page_image = data.get("page_image") or {}
    image_file = page_image.get("file")
    if not isinstance(image_file, str) or not image_file:
        raise ValueError("JSONにpage_image.fileがありません")
    image_path = (json_path.parent / image_file).resolve()
    if not image_path.is_file():
        raise FileNotFoundError(f"ページ画像が見つかりません: {image_path}")
    width, height = int(page_image.get("width", 0)), int(page_image.get("height", 0))
    if width < 1 or height < 1:
        raise ValueError("page_image.width/heightが不正です")
    if output_path is None:
        page_no = int(data["page"])
        output_path = image_path.parent / f"layout_{page_no:03d}.html"
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    path_url = quote(Path(os.path.relpath(image_path, output_path.parent)).as_posix(), safe="/.-_~")
    blocks = list(_items(data))
    sections = []
    for idx, item in enumerate(blocks):
        left, top, right, bottom = item["bbox"]
        kind = item["type"]
        color = COLORS.get(kind, "#586578")
        ident = html.escape(item["id"], quote=True)
        text = html.escape(item["text"], quote=True)
        method = html.escape(item["method"], quote=True)
        box_text = html.escape(json.dumps(item["bbox"], ensure_ascii=False), quote=True)
        label = html.escape(f'{kind} {item["id"]}')
        # Text is rendered in a fixed, page-relative rectangle. This is a diagnostic view,
        # not a claim about original font/paragraph reflow accuracy.
        pos = (f'left:{left*100:.6f}%;top:{top*100:.6f}%;'
               f'width:{(right-left)*100:.6f}%;height:{(bottom-top)*100:.6f}%;')
        sections.append(
            f'<button type="button" class="item" style="{pos}--color:{color}" '
            f'data-type="{html.escape(kind, quote=True)}" data-id="{ident}" '
            f'data-text="{text}" data-method="{method}" data-bbox="{box_text}" '
            f'aria-label="{label}">'
            f'<span class="tag">{label}</span>'
            f'<span class="item-text">{text}</span>'
            '</button>')
    markup = "\n".join(sections)
    title = f'ページ {data.get("page", "?")} 抽出結果の位置検証'
    page_html = '''<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
:root { color-scheme:light dark; font-family:system-ui,"Yu Gothic",sans-serif; }
body { margin:0; background:#f5f6f8; color:#182433; }
header { padding:12px 18px; background:#fff; border-bottom:1px solid #ced5df; }
h1 { margin:0 0 8px; font-size:1.15rem; }
.controls { display:flex; flex-wrap:wrap; align-items:center; gap:12px; font-size:.9rem; }
.controls label { display:inline-flex; align-items:center; gap:5px; }
main { display:grid; grid-template-columns:minmax(0,1fr) minmax(220px,310px); gap:12px; margin:12px; align-items:start; }
.canvas-wrap { overflow:auto; background:#dce3eb; padding:10px; }
.page { position:relative; width:100%; line-height:1; background:white; }
.page-image { display:block; width:100%; height:auto; }
.layer { position:absolute; inset:0; }
.item { position:absolute; box-sizing:border-box; padding:0; margin:0; display:block; overflow:visible;
  border:2px solid var(--color); color:#10202b; background:rgba(255,255,255,.48);
  text-align:left; cursor:pointer; font:inherit; min-width:0; min-height:0; }
.item[hidden] { display:none; }
.item-text { display:block; width:100%; height:100%; overflow:hidden; white-space:pre-wrap;
 font-size:clamp(5px,.85vw,13px); line-height:1.05; overflow-wrap:anywhere; }
.tag { position:absolute; left:0; top:0; transform:translateY(-100%); z-index:2;
 background:var(--color); color:white; font:10px/1.3 sans-serif; white-space:nowrap;
 max-width:190px; overflow:hidden; text-overflow:ellipsis; padding:1px 3px; }
.item:hover,.item:focus-visible,.item.selected { outline:2px solid #dc2626; outline-offset:1px; z-index:4; }
.page.hide-boxes .item { border-color:transparent; }
.page.hide-labels .tag { display:none; }
.page.hide-text .item-text { display:none; }
.page.mode-image .layer { display:none; }
.page.mode-text .page-image { opacity:0; }
.page.mode-text { background:#fff; }
aside { background:#fff; border:1px solid #ccd5e0; padding:12px; overflow-wrap:anywhere; }
aside p { margin:.6em 0; } pre { white-space:pre-wrap; word-break:break-word; max-height:45vh; overflow:auto; font-size:.85rem; }
.legend { display:flex; flex-wrap:wrap; gap:8px; font-size:.78rem; margin-top:10px; }
.legend span { border-left:4px solid var(--color); padding-left:5px; }
@media(max-width:720px){main { grid-template-columns:minmax(0,1fr); } .canvas-wrap{padding:3px;} }
@media(prefers-color-scheme:dark){body{background:#171f2c;color:#eef2f8;} header,aside{background:#273345;color:#fff;border-color:#536276;}}
</style></head><body>
<header><h1>__TITLE__</h1>
<div class="controls">
<label>表示 <select id="mode"><option value="overlay">重ね合わせ</option><option value="image">原本画像のみ</option><option value="text">抽出結果のみ</option></select></label>
<label>原本の濃さ <input id="opacity" type="range" min="0" max="100" value="65"><output id="opacity-out">65%</output></label>
<label><input id="show-boxes" type="checkbox" checked> 枠</label>
<label><input id="show-labels" type="checkbox" checked> ID</label>
<label><input id="show-text" type="checkbox" checked> 抽出文字</label>
<label>種類 <select id="filter"><option value="all">すべて</option>__FILTER__</select></label>
</div><div class="legend">__LEGEND__</div></header>
<main><section class="canvas-wrap" aria-label="ページの比較表示">
<div id="page" class="page mode-overlay">
<img id="original" class="page-image" src="__IMAGE__" width="__WIDTH__" height="__HEIGHT__" alt="PDFから描画したページ画像">
<div id="layer" class="layer">__BLOCKS__</div></div>
</section><aside aria-live="polite"><strong>ブロック詳細</strong><p id="selection">枠をクリックすると詳細が表示されます（全__TOTAL__件）。</p><pre id="details"></pre>
<p><small>枠はJSON内の正規化bboxを使用。文字の大きさ・改行・図表の形は元PDFと一致しない場合があります。</small></p></aside></main>
<script>
(() => {
  const el = id => document.getElementById(id);
  const page=el('page'), image=el('original'), items=Array.from(document.querySelectorAll('.item'));
  const mode=el('mode'), opacity=el('opacity'), out=el('opacity-out');
  function refresh(){
    page.classList.remove('mode-overlay','mode-image','mode-text');
    page.classList.add('mode-'+mode.value);
    page.classList.toggle('hide-boxes',!el('show-boxes').checked);
    page.classList.toggle('hide-labels',!el('show-labels').checked);
    page.classList.toggle('hide-text',!el('show-text').checked);
    image.style.opacity=mode.value === 'text' ? '0' : mode.value === 'image' ? '1' : String(Number(opacity.value)/100);
    out.textContent=opacity.value+'%';
    const type=el('filter').value;
    items.forEach(item => item.hidden=type!=='all' && item.dataset.type!==type);
  }
  [mode,opacity,el('show-boxes'),el('show-labels'),el('show-text'),el('filter')]
    .forEach(c=>c.addEventListener('input',refresh));
  items.forEach(item=>item.addEventListener('click',()=>{
    items.forEach(x=>x.classList.remove('selected'));
    item.classList.add('selected');
    el('selection').textContent=item.dataset.type+' / '+item.dataset.id;
    el('details').textContent='bbox: '+item.dataset.bbox+'\\nmethod: '+item.dataset.method+'\\n\\ntext:\\n'+(item.dataset.text||'(なし)');
  }));
  refresh();
})();
</script></body></html>'''
    kinds = sorted({item["type"] for item in blocks})
    filters = ''.join(f'<option value="{html.escape(k, quote=True)}">{html.escape(k)}</option>' for k in kinds)
    legend = ''.join(f'<span style="--color:{COLORS.get(k, "#586578")}">{html.escape(k)}</span>' for k in kinds)
    replacements = {"__TITLE__": html.escape(title), "__IMAGE__": html.escape(path_url, quote=True),
                    "__WIDTH__": str(width), "__HEIGHT__": str(height), "__BLOCKS__": markup,
                    "__FILTER__": filters, "__LEGEND__": legend, "__TOTAL__": str(len(blocks))}
    for placeholder, replacement in replacements.items():
        page_html = page_html.replace(placeholder, replacement)
    output_path.write_text(page_html, encoding="utf-8")
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description="JSONとページPNGから位置検証用HTMLを生成")
    parser.add_argument("json", type=Path, help="page_001.jsonのパス")
    parser.add_argument("-o", "--output", type=Path, help="HTML保存先（省略時は画像と同じフォルダ）")
    args = parser.parse_args()
    print(generate_layout(args.json, args.output))


if __name__ == "__main__":
    main()

"""What the PDF itself holds, page by page (runs in the dev image, which has pymupdf):

    docker run --rm --memory 2g -v <pdf-dir>:/in:ro -v <out>:/out -v <qa/v2>:/qa:ro \
        publishpdf-ninechecks-qa:base python /qa/pdf_facts.py /in/<file.pdf> /out

Writes /out/facts.json and /out/page-NN.png (each page rendered 1100 px wide, for the gallery).
facts.json = {"pdf", "pages": [{"page", "w", "h", "lines": [...], "furniture": [line idx...]}]}
Each line: text, bbox, size, bold, block, order (content-stream order) and gorder (top-to-bottom,
left-to-right). Text a reader can't see (invisible render mode, fully transparent, under 1.5 pt)
is left out, as is small white text on an entirely white printed patch. "furniture" = running headers/footers and page numbers: a line in the top or
bottom 12% / 8% of the page (where the line starts / ends) whose text (digits ignored) repeats on at least 3 pages, or a bare page
number there. No drawings are read (memory hazard).
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pymupdf

pdf, out = sys.argv[1], Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
doc = pymupdf.open(pdf)
WIDTH = 1100


def hidden_boxes(page):
    boxes = []
    for t in page.get_texttrace():
        x0, y0, x1, y1 = t["bbox"]
        tiny = t["size"] * max(abs(t["dir"][0]), abs(t["dir"][1]), 1e-6) < 1.5 or (y1 - y0) < 1.5
        if t.get("type") == 3 or t.get("opacity", 1) == 0 or tiny:
            boxes.append((x0, y0, x1, y1))
    return boxes


def inside(b, boxes):
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return any(x0 <= cx <= x1 and y0 <= cy <= y1 for x0, y0, x1, y1 in boxes)


def is_bold(s):
    return bool(s["flags"] & 16) or bool(re.search(r"bold|black|heavy|semibold|demi", s["font"], re.I))


def unpainted_white_text(page, span):
    """A small white label on a uniformly white printed patch has no visible glyphs."""
    if span["color"] != 0xffffff or span["size"] > 3:
        return False
    box = (pymupdf.Rect(span["bbox"]) + (-0.25, -0.25, 0.25, 0.25)) & page.rect
    if box.is_empty:
        return False
    pixels = page.get_pixmap(matrix=pymupdf.Matrix(8, 8), clip=box, colorspace=pymupdf.csRGB, alpha=False)
    # Include the entire glyph box and a margin. A single contrasting pixel preserves the span.
    data = pixels.samples
    return bool(data) and data.count(255) == len(data)


def visible_lines(page):
    """(block index, visible spans) per text line of the page."""
    hidden, R = hidden_boxes(page), page.rect
    out = []
    for bi, blk in enumerate(page.get_text("dict")["blocks"]):
        if blk.get("type") != 0:
            continue
        for ln in blk["lines"]:
            spans = [s for s in ln["spans"] if s["text"].strip() and s.get("alpha", 255) != 0 and s["size"] >= 1.5
                     and pymupdf.Rect(s["bbox"]).intersects(R) and not inside(s["bbox"], hidden) and not unpainted_white_text(page, s)]
            if spans:
                out.append((bi, spans))
    return out


def mark_fonts(doc_lines) -> set[str]:
    """Fonts that draw list marks under a letter's code (a symbol font's bullet the text layer
    reads as "z"): a font the document uses for nothing but one and the same single character,
    every time at the head of its line and followed by text in another font (or alone on its
    line), at least 3 times. Told by how the document uses the font, never by its name; a font
    that sets any other text, or a lettered list, is left as it is (as the app's extractor does)."""
    uses = {}
    for page_lines_ in doc_lines:
        for _, spans in page_lines_:
            for i, s in enumerate(spans):
                t = s["text"].strip()
                nxt = spans[i + 1] if i + 1 < len(spans) else None
                ok = i == 0 and len(t) == 1 and (nxt is None or nxt["font"] != s["font"])
                uses.setdefault(s["font"], []).append((t, ok))
    out = set()
    for font, us in uses.items():
        texts = {t for t, _ in us}
        one = next(iter(texts)) if len(texts) == 1 else ""
        letter = len(one) == 1 and (one.isalpha() or 0xE000 <= ord(one) <= 0xF8FF)
        if len(us) >= 3 and letter and all(ok for _, ok in us):
            out.add(font)
    return out


def page_lines(page, page_lines_, marks):
    lines = []
    for bi, spans in page_lines_:
        if True:
            bb = pymupdf.Rect(spans[0]["bbox"])
            for s in spans[1:]:
                bb.include_rect(s["bbox"])
            parts = ["\u2022 " if s["font"] in marks else s["text"] for s in spans]
            text = " ".join("".join(parts).split())
            lines.append({"text": text, "bbox": [round(v, 1) for v in bb], "block": bi,
                          "size": round(max(s["size"] for s in spans), 1),
                          "bold": all(is_bold(s) for s in spans),
                          "color": "#%06x" % spans[0]["color"]})
    for i, l in enumerate(lines):
        l["order"] = i
    for i, l in enumerate(sorted(lines, key=lambda l: (round(l["bbox"][1] / 4), l["bbox"][0]))):
        l["gorder"] = i
    return lines


doc_lines = [visible_lines(page) for page in doc]
MARKS = mark_fonts(doc_lines)
pages = []
for page in doc:
    n = page.number + 1
    pages.append({"page": n, "w": round(page.rect.width, 1), "h": round(page.rect.height, 1),
                  "lines": page_lines(page, doc_lines[page.number], MARKS),
                  "images": [[round(v, 1) for v in i["bbox"]] for i in page.get_image_info()
                             if (i["bbox"][2] - i["bbox"][0]) * (i["bbox"][3] - i["bbox"][1]) > 400]})
    pix = page.get_pixmap(matrix=pymupdf.Matrix(WIDTH / page.rect.width, WIDTH / page.rect.width), alpha=False)
    pix.save(str(out / f"page-{n:02d}.png"))


def key(t):
    return re.sub(r"\d+", "#", t.lower()).strip()


band = {}
for p in pages:
    for i, l in enumerate(p["lines"]):
        y0, y1 = l["bbox"][1], l["bbox"][3]
        if y0 < p["h"] * 0.12 or y1 > p["h"] * 0.92:
            band.setdefault(key(l["text"]), set()).add(p["page"])
repeat = {k for k, v in band.items() if len(v) >= 3}
for p in pages:
    fur = []
    for i, l in enumerate(p["lines"]):
        y0, y1 = l["bbox"][1], l["bbox"][3]
        if y0 < p["h"] * 0.12 or y1 > p["h"] * 0.92:
            if key(l["text"]) in repeat or re.fullmatch(r"\d{1,3}", l["text"].strip()):
                fur.append(i)
    p["furniture"] = fur
(out / "facts.json").write_text(json.dumps({"pdf": Path(pdf).name, "mark_fonts": sorted(MARKS), "pages": pages}, ensure_ascii=False))
print(f"{Path(pdf).name}: {len(pages)} pages, {sum(len(p['lines']) for p in pages)} lines, "
      f"{sum(len(p['furniture']) for p in pages)} furniture lines, list-mark fonts {sorted(MARKS)}")

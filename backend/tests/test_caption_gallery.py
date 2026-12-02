"""Pictures each with its own caption set right under it (a grid of product photos, each named
under it) are separate figures, never merged into one strip with their neighbours: each picture
is shown over its own caption, row by row in the PDF's order and column count
(web_layout.caption_grid). A row of pictures with no captions (a logo wall) stays one strip."""
from __future__ import annotations

import re

import pymupdf

from app.render import ai_layout, web_layout
from app.render.elements import _merge_rows, page_elements


def _texture(w: int = 60, h: int = 40, seed: int = 1) -> pymupdf.Pixmap:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), False)
    for x in range(w):
        for y in range(h):
            pix.set_pixel(x, y, ((x * 37 + y * 11 * seed) % 256, (x * 5 * seed + y * 23) % 256, (x * y + seed) % 256))
    return pix


ROWS = [["Choco Fills", "Juice Pack", "Round Noodles", "Bite Minis"], ["Ruby Bar", "Shape Chips", "Body Wash"]]


def _gallery_page(captions: bool = True) -> pymupdf.Document:
    """Rows of photos set 10pt apart (close enough to read as one strip), each over its name."""
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((20, 40), "First to Market Innovations", fontsize=28)
    for r, names in enumerate(ROWS):
        y = 100 + 180 * r
        for k, name in enumerate(names):
            x = 40 + 110 * k
            page.insert_image(pymupdf.Rect(x, y, x + 100, y + 80), pixmap=_texture(seed=1 + k + 4 * r), keep_proportion=False)
            if captions:
                page.insert_text((x + 8, y + 96), name, fontsize=11)
    return doc


def _els(doc):
    return page_elements(doc[0], {"figures": {}, "sections": []}, 1)


def test_a_row_of_captioned_photos_is_separate_figures_each_over_its_own_caption():
    els = _els(_gallery_page())
    pics = [e for e in els if e.kind == "picture"]
    assert len(pics) == 7, [(e.kind, e.bbox, e.meta) for e in els]
    by_id = {e.id: e for e in els}
    for p in pics:
        cap = by_id[p.meta["caption"]]
        # its caption is the line set right under it, within its width
        assert p.bbox[0] - 1 <= cap.bbox[0] and cap.bbox[2] <= p.bbox[2] + 1 and 0 <= cap.bbox[1] - p.bbox[3] <= 20
    assert sorted(by_id[p.meta["caption"]].text for p in pics) == sorted(n for r in ROWS for n in r)


def test_captioned_photos_scattered_by_a_layout_are_a_gallery_per_row_in_order():
    els = _els(_gallery_page())
    by_id = {e.id: e for e in els}
    pics = [e.id for e in els if e.kind == "picture"]
    title = next(e.id for e in els if e.kind == "text" and "Market" in e.text)
    caps = [by_id[p].meta["caption"] for p in pics]
    # a layout that grouped two photos into one picture and listed their captions apart
    secs = [{"type": "heading", "level": 1, "ids": [title]},
            {"type": "gallery", "items": [{"picture": p, "caption": []} for p in reversed(pics[:3])]},
            {"type": "paragraph", "ids": caps},
            {"type": "picture", "picture": pics[5], "caption": []},
            {"type": "gallery", "items": [{"picture": p, "caption": []} for p in (pics[6], pics[3], pics[4])]}]
    out = web_layout.structure(secs, els)
    assert [s["type"] for s in out] == ["heading", "gallery", "gallery"]
    assert [s["cols"] for s in out[1:]] == [4, 3]
    shown = [[by_id[it["caption"][0]].text for it in s["items"]] for s in out[1:]]
    assert shown == ROWS                                           # row by row, left to right
    html_ = ai_layout.render(out, els, crop_url=lambda e: f"/x/{e.id}.webp", W=960, H=540)
    figs = re.findall(r'<figure class="ai-tile">(.*?)</figure>', html_, re.S)
    assert len(figs) == 7
    for fig, name in zip(figs, [n for r in ROWS for n in r]):
        assert "<img" in fig and re.search(r"<figcaption>.*" + re.escape(name) + r".*</figcaption>", fig, re.S)


def test_the_built_in_layout_shows_each_photo_over_its_caption():
    els = _els(_gallery_page())
    secs, drawn = web_layout.auto_layout(els)
    by_id = {e.id: e for e in drawn}
    gals = [s for s in secs if s["type"] == "gallery"]
    assert [[by_id[i].text for it in g["items"] for i in it["caption"]] for g in gals] == ROWS
    assert all(by_id[it["picture"]].kind == "picture" and not by_id[it["picture"]].meta.get("members")
               for g in gals for it in g["items"])


def test_photos_over_one_shared_caption_keep_it_once():
    # two photos side by side over one name: the name is shown once, under the first of them
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((20, 40), "Regional Tastes", fontsize=28)
    for k, x in enumerate((40, 145)):
        page.insert_image(pymupdf.Rect(x, 100, x + 100, 180), pixmap=_texture(seed=k + 1), keep_proportion=False)
    page.insert_text((110, 196), "Twin Pack", fontsize=11)
    page.insert_image(pymupdf.Rect(300, 100, 400, 180), pixmap=_texture(seed=7), keep_proportion=False)
    page.insert_text((320, 196), "Solo Pack", fontsize=11)
    els = _els(doc)
    secs, drawn = web_layout.auto_layout(els)
    by_id = {e.id: e for e in drawn}
    caps = [by_id[i].text for s in secs if s["type"] == "gallery" for it in s["items"] for i in it["caption"]]
    assert caps.count("Twin Pack") == 1 and caps.count("Solo Pack") == 1


def test_a_row_of_photos_without_captions_stays_one_strip():
    els = _els(_gallery_page(captions=False))
    pics = [e for e in els if e.kind == "picture"]
    assert len(pics) == 2 and not any(p.meta.get("caption") for p in pics)


def test_merge_rows_stops_at_a_picture_that_owns_a_caption():
    row = [(10, 10, 60, 60), (62, 10, 112, 60), (114, 10, 164, 60)]
    assert len(_merge_rows(row)) == 1
    assert len(_merge_rows(row, None, [(10, 64, 60, 74), (62, 64, 112, 74), (114, 64, 164, 74)])) == 3
    # two pictures over one shared caption are still one item
    assert len(_merge_rows(row[:2], None, [(30, 64, 90, 74), (30, 64, 90, 74)])) == 1

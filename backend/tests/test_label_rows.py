"""A column of rows, each a label drawn as a picture (a dark pill with its name on it, an icon
before it) right beside a box of text that explains it, is read row by row (elements._label_rows):
each row's label is its own picture — two labels stacked edge to edge are never joined — and the web
page shows each row as one card, its label's picture first and its box's text beside it
(web_layout.row_cards). A label beside no box, or a single row, changes nothing."""
from __future__ import annotations

import pymupdf

from app.render import ai_layout, web_layout
from app.render.elements import page_elements

ROWS = [(["Retail", "Tech"], ["App for online ordering with top outlets", "Virtual Salesman App for ordering"]),
        (["POS", "Solutions"], ["AI driven consumer offers integrated with POS"]),
        (["Payments &", "Financing"], ["Channel Financing, Direct Payments"]),
        (["B2B2C"], ["Store locator and ordering on chat"])]


def _texture(w: int = 40, h: int = 40) -> pymupdf.Pixmap:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), False)
    for x in range(w):
        for y in range(h):
            pix.set_pixel(x, y, ((x * 37 + y * 11) % 256, (x * 5 + y * 23) % 256, (x * y) % 256))
    return pix


def _dark() -> pymupdf.Pixmap:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 50), False)
    pix.set_rect(pix.irect, (16, 37, 63))
    return pix


def _page(rows=ROWS, boxes: bool = True) -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((20, 50), "Building A Robust FMCG Business", fontsize=24)
    icon, dark = _texture(), _dark()
    for k, (label, lines) in enumerate(rows):
        y0 = 118 + 63 * k                       # each label overlaps the next by a hair, as printed
        lab = pymupdf.Rect(579, y0, 652, y0 + 66)
        page.insert_image(pymupdf.Rect(549, y0 + 14, 574, y0 + 46), pixmap=icon, keep_proportion=False)
        page.insert_image(lab, pixmap=dark, keep_proportion=False)
        for i, w in enumerate(label):
            page.insert_text((lab.x0 + 10, lab.y0 + 28 + 14 * i), w, fontsize=12, color=(1, 1, 1))
        if boxes:
            box = pymupdf.Rect(652, y0 + 1, 891, y0 + 58)
            page.draw_rect(box, color=(0.11, 0.28, 0.49), fill=(0.86, 0.9, 0.95), width=0.78)
            for i, ln in enumerate(lines):
                page.insert_text((box.x0 + 10, box.y0 + 22 + 16 * i), ln, fontsize=12)
    return doc


def test_each_label_is_its_own_picture_with_its_icon_and_its_box_beside_it():
    doc = _page()
    els = page_elements(doc[0], {"figures": {}, "sections": []}, 1)
    rows = [e for e in els if e.kind == "picture" and e.meta.get("lrow")]
    assert len(rows) == 4, [(e.kind, [round(v) for v in e.bbox], e.text, e.meta) for e in els]
    rows.sort(key=lambda e: e.meta["lrow"][1])
    assert [" ".join(lb.text for lb in e.meta["labels"]) for e in rows] == [" ".join(r[0]) for r in ROWS]
    # the icon before each label is in its row's picture
    assert all(e.bbox[0] <= 550 for e in rows)
    for e, (_label, lines) in zip(rows, ROWS):
        mine = [t.text for t in els if t.kind == "text" and t.meta.get("lrow") == e.meta["lrow"]]
        assert mine == lines or " ".join(mine) == " ".join(lines), (mine, lines)


def test_the_rows_are_one_stack_of_label_and_box_cards():
    doc = _page()
    els = page_elements(doc[0], {"figures": {}, "sections": []}, 1)
    secs, drawn = web_layout.auto_layout(els)
    stack = [s for s in secs if s["type"] == "cards" and s.get("rows")]
    assert len(stack) == 1, secs
    by_id = {e.id: e for e in drawn}
    cards = stack[0]["cards"]
    assert [" ".join(lb.text for lb in by_id[c["picture"]].meta["labels"]) for c in cards] == [" ".join(r[0]) for r in ROWS]
    assert [" ".join(by_id[i].text for i in c["body"]) for c in cards] == [" ".join(r[1]) for r in ROWS]
    html_ = ai_layout.render(secs, drawn, crop_url=lambda e: f"/x/{e.id}.webp", W=960, H=540)
    assert 'class="ai-cards ai-rows"' in html_ and html_.count('class="ai-row-body"') == 4
    # the box's words follow their own label
    assert html_.index("Retail") < html_.index("App for online ordering") < html_.index("POS") \
        < html_.index("AI driven") < html_.index("Payments") < html_.index("Channel Financing")


def test_labels_beside_no_box_or_a_single_row_are_no_rows():
    els = page_elements(_page(boxes=False)[0], {"figures": {}, "sections": []}, 1)
    assert not [e for e in els if e.meta.get("lrow")]
    els = page_elements(_page(ROWS[:1])[0], {"figures": {}, "sections": []}, 1)
    assert not [e for e in els if e.meta.get("lrow")]

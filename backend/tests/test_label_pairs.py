"""A picture with a short label set right beside it (a brand's logo and its ranking pill) is one
item (elements._label_pairs): the picture and its label kept together, the label as the page's
text, the items read row by row in the PDF's column count (web_layout.pair_grid). A photo beside a
caption box and an arrow drawn on a pyramid's tier are no such pairs."""
from __future__ import annotations

import pymupdf

from app.render import ai_layout, web_layout
from app.render.elements import page_elements


def _texture(w: int = 60, h: int = 40) -> pymupdf.Pixmap:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), False)
    for x in range(w):
        for y in range(h):
            pix.set_pixel(x, y, ((x * 37 + y * 11) % 256, (x * 5 + y * 23) % 256, (x * y) % 256))
    return pix


def _flat() -> pymupdf.Pixmap:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 20), False)
    pix.set_rect(pix.irect, (250, 210, 220))
    return pix


LABELS = [["Top in Atta"], ["Top in Notebooks"], ["Top in Biscuits", "Third Overall"],
          ["Second in Deodorants"], ["Second in Noodles"], ["Top in Dhoop"]]


def _pairs_page(logo_h: float = 60) -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((20, 40), "Market standing in a short span of time", fontsize=28)
    logo, pill = _texture(), _flat()
    for k, lines in enumerate(LABELS):
        x, y = 50 + 420 * (k % 2), 90 + 140 * (k // 2)
        page.insert_image(pymupdf.Rect(x, y + (66 - logo_h) / 2, x + 140, y + (66 + logo_h) / 2), pixmap=logo, keep_proportion=False)
        r = pymupdf.Rect(x + 150, y, x + 390, y + 66)
        page.insert_image(r, pixmap=pill, keep_proportion=False)
        for i, ln in enumerate(lines):
            page.insert_text((r.x0 + 16, r.y0 + 28 + 18 * i), ln, fontsize=14, color=(0.75, 0, 0))
    return doc


def test_logo_and_the_label_beside_it_are_one_item_read_row_by_row():
    doc = _pairs_page()
    els = page_elements(doc[0], {"figures": {}, "sections": []}, 1)
    pairs = [e for e in els if e.kind == "picture" and e.meta.get("pair")]
    assert len(pairs) == 6, [(e.kind, e.bbox, e.meta) for e in els]
    # each holds its logo and its pill, its label's words as its own text
    assert [" ".join(lb.text for lb in e.meta["labels"]) for e in pairs] == [" ".join(x) for x in LABELS]
    assert all(e.bbox[0] <= 50 + 420 * (k % 2) + 1 and e.bbox[2] >= 50 + 420 * (k % 2) + 389 for k, e in enumerate(pairs))
    # no label is left as a loose line, and no logo as a picture of its own
    assert not [e for e in els if e.kind == "picture" and not e.meta.get("pair")]
    assert not [e for e in els if e.kind == "text" and "Top in" in e.text]


def test_pairs_scattered_by_a_layout_are_one_grid_in_the_pdf_columns():
    doc = _pairs_page()
    els = page_elements(doc[0], {"figures": {}, "sections": []}, 1)
    pics = [e.id for e in els if e.kind == "picture"]
    title = next(e.id for e in els if e.kind == "text")
    # a layout that put them out of order, some on their own, some in a three-wide gallery
    secs = [{"type": "heading", "level": 1, "ids": [title]},
            {"type": "gallery", "items": [{"picture": p, "caption": []} for p in reversed(pics[:3])]},
            {"type": "picture", "picture": pics[4], "caption": []},
            {"type": "gallery", "items": [{"picture": p, "caption": []} for p in (pics[5], pics[3])]}]
    out = web_layout.structure(secs, els)
    assert [s["type"] for s in out] == ["heading", "gallery"]
    assert out[1]["cols"] == 2
    assert [it["picture"] for it in out[1]["items"]] == pics           # row by row, as printed
    html_ = ai_layout.render(out, els, crop_url=lambda e: f"/x/{e.id}.webp", W=960, H=540)
    assert 'class="ai-gallery ai-pairs" style="--cols:2"' in html_
    # the label is HTML text with its picture; the picture's alt adds nothing to it
    assert "Second in Deodorants" in html_ and "Third Overall" in html_
    assert 'alt="Top' not in html_ and 'alt="Second' not in html_


def test_a_photo_beside_a_caption_box_is_no_pair():
    # the picture is far taller than the label beside it: a photo, not a logo
    doc = _pairs_page(logo_h=120)
    els = page_elements(doc[0], {"figures": {}, "sections": []}, 1)
    assert not [e for e in els if e.meta.get("pair")]


def test_an_arrow_on_a_tier_is_no_pair():
    """A pyramid's tier with an arrow drawn over its edge to a value box: the arrow overlaps the
    tier, so it stands with the tier, not as a picture of its own beside the value."""
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((20, 40), "Annual spends", fontsize=28)
    tier, arrow, box = _texture(120, 40), _texture(20, 10), _flat()
    page.insert_image(pymupdf.Rect(260, 200, 500, 270), pixmap=tier, keep_proportion=False)
    page.insert_image(pymupdf.Rect(490, 215, 550, 245), pixmap=arrow, keep_proportion=False)
    page.insert_image(pymupdf.Rect(565, 205, 685, 258), pixmap=box, keep_proportion=False)
    page.insert_text((590, 237), "Over 3800 cr.", fontsize=16)
    els = page_elements(page, {"figures": {}, "sections": []}, 1)
    assert not [e for e in els if e.meta.get("pair")]


def test_a_photo_with_a_few_words_on_it_is_no_label():
    """A tall photo with a short line set on it, beside a small logo: the photo is no label box."""
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_image(pymupdf.Rect(100, 230, 230, 290), pixmap=_texture(), keep_proportion=False)
    page.insert_image(pymupdf.Rect(250, 0, 960, 540), pixmap=_texture(80, 60), keep_proportion=False)
    page.insert_text((300, 260), "Powered by Data", fontsize=14)
    els = page_elements(page, {"figures": {}, "sections": []}, 1)
    assert not [e for e in els if e.meta.get("pair")]


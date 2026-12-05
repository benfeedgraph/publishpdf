"""A grid of cells, each headed by a title underlined by a rule drawn across its cell, is read cell by
cell (elements._ruled_heads, elements._mark_ruled): everything under a rule, within its span and down
to the next title below, is that title's — a logo set beside a picture of the next cell stays with its
own cell, and a title set under the pictures of the cell above is never their caption. The web page
shows each cell as one card, the grid's rows as rows of cards (web_layout.ruled_cards). A word
underline (a line no wider than its words) heads nothing."""
from __future__ import annotations

import pymupdf

from app.render import web_layout
from app.render.elements import page_elements

# (title, rule x0..x1, rule y, pictures under it)
CELLS = [("Globally acclaimed credentials", (7, 317), 275, [(10, 290, 90, 340), (100, 290, 230, 340), (240, 285, 316, 345)]),
         ("Digital capabilities", (324, 457), 275, [(340, 285, 435, 365)]),
         ("New Opportunities blending R&D", (8, 220), 415, [(10, 420, 220, 475)]),
         ("Sourcing quality products", (231, 455), 415, [(235, 425, 330, 475), (335, 425, 450, 475)])]


def _texture(seed: int) -> pymupdf.Pixmap:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    for x in range(40):
        for y in range(30):
            pix.set_pixel(x, y, ((x * 37 + y * 11 + seed * 50) % 256, (x * 5 + y * 23 + seed * 20) % 256, (x * y + seed) % 256))
    return pix


def _page(rule_wide: bool = True) -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((20, 50), "Synergistic Growth", fontsize=26)
    for k, (title, (x0, x1), y, pics) in enumerate(CELLS):
        w = pymupdf.get_text_length(title, fontsize=14)
        tx = (x0 + x1 - w) / 2
        page.insert_text((tx, y - 6), title, fontsize=14, color=(0, 0.2, 0.5))
        a, b = (x0, x1) if rule_wide else (tx, tx + w)
        page.draw_line((a, y), (b, y), color=(0.27, 0.45, 0.77), width=1.5)
        for j, r in enumerate(pics):
            page.insert_image(pymupdf.Rect(r), pixmap=_texture(k * 3 + j), keep_proportion=False)
    return doc


def _name(cell: list) -> str:
    """A cell's title: its heading, or the title of the picture it holds (a title set right over a
    picture is that picture's own)."""
    head = [e for e in cell if e.meta["ruled"][1] == "head"]
    if head:
        return head[0].text
    return next(e.meta["title"].text for e in cell if e.kind == "picture" and e.meta.get("title") is not None)


def test_each_underlined_title_heads_what_its_rule_spans():
    els = page_elements(_page()[0], {"figures": {}, "sections": []}, 1)
    cells: dict[int, list] = {}
    for e in els:
        if e.meta.get("ruled"):
            cells.setdefault(e.meta["ruled"][0], []).append(e)
    got = {_name(c): sorted(round(p.bbox[0]) for p in c if p.kind == "picture") for c in cells.values()}
    assert set(got) == {c[0] for c in CELLS}, got
    # (a picture may be merged with a neighbour of its own cell, never with one of another cell)
    assert max(got["Globally acclaimed credentials"]) >= 230 or len(got["Globally acclaimed credentials"]) == 1
    assert all(x >= 324 for x in got["Digital capabilities"])
    assert all(x >= 231 for x in got["Sourcing quality products"])
    # no title became a caption of the pictures over it
    assert not [e for e in els if e.kind == "picture" and e.meta.get("caption")]


def test_the_cells_are_cards_in_the_grid_rows():
    els = page_elements(_page()[0], {"figures": {}, "sections": []}, 1)
    secs, drawn = web_layout.auto_layout(els)
    by_id = {e.id: e for e in drawn}

    def name(c: dict) -> str:
        if c["title"]:
            return by_id[c["title"][0]].text
        pics = [by_id[i] for f in c["flow"] for i in web_layout._section_ids(f) if i in by_id and by_id[i].kind == "picture"]
        return next(p.meta["title"].text for p in pics if p.meta.get("title") is not None)
    rows = [[name(c) for c in s["cards"]] for s in secs if s["type"] == "cards"]
    assert rows == [["Globally acclaimed credentials", "Digital capabilities"],
                    ["New Opportunities blending R&D", "Sourcing quality products"]], secs
    # every picture of the first cell is in its card's flow, none of another cell's
    first = next(s for s in secs if s["type"] == "cards")
    pics = [i for f in first["cards"][0]["flow"] for i in web_layout._section_ids(f) if i in by_id]
    assert pics and all(by_id[i].kind == "picture" and by_id[i].bbox[2] <= 320 for i in pics)


def test_a_line_under_its_words_alone_heads_nothing():
    els = page_elements(_page(rule_wide=False)[0], {"figures": {}, "sections": []}, 1)
    assert not [e for e in els if e.meta.get("ruled")]

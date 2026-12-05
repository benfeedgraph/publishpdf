"""Boxes joined by drawn lines to the parts of a drawing (a box of points beside each quadrant of a
framework, a dashed elbow running from each box to its quadrant) are each paired with the part the
line points at (elements._connector_lines, elements._mark_keys): the web page sets the boxes under
the drawing as one grid of cards in the drawing's order and columns, each accented with its part's
colour and named after it (web_layout.keyed_cards). Lines that join nothing, or a single callout
line, change nothing."""
from __future__ import annotations

import pymupdf

from app.render import ai_layout, web_layout
from app.render.elements import _connector_lines, _rgb_hex, page_elements

QUADS = [((343, 177, 470, 303), (0.21, 0.79, 0.47), "Synchronised Planning"),
         ((484, 175, 610, 301), (0.14, 0.64, 0.65), "Agile Supply Chain"),
         ((342, 316, 469, 442), (0.06, 0.38, 0.69), "Smart Demand Capture"),
         ((484, 314, 610, 441), (0.34, 0.42, 0.49), "Smart Manufacturing")]
BOXES = [((5, 100, 328, 195), ["Integrated planning processes", "Advanced forecasting models"]),
         ((628, 93, 954, 206), ["Automated end-to-end processes", "Flexible design"]),
         ((2, 417, 325, 512), ["Mobile Apps for Salesmen", "Retailer Apps"]),
         ((619, 433, 951, 512), ["Digital Factory", "Digital Sourcing platforms"])]
# each an elbow of two dashed strokes: (quadrant edge point, corner, box edge point)
ELBOWS = [((389, 177), (389, 132), (326, 132)),
          ((564, 175), (564, 132), (628, 132)),
          ((385, 442), (385, 492), (327, 492)),
          ((575, 444), (575, 494), (620, 494))]


def _page(elbows=ELBOWS) -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((20, 50), "Integrated Real Time Operations", fontsize=24)
    for r, colour, words in QUADS:
        page.draw_rect(pymupdf.Rect(r), color=None, fill=colour)
    page.draw_circle((476.5, 305.5), 61.5, color=None, fill=(0.85, 0.85, 0.85))
    page.insert_text((432, 309), "Smart Operations", fontsize=11, color=(0.03, 0.13, 0.3))
    for r, colour, words in QUADS:
        page.insert_text((r[0] + 10, r[1] + 30), words, fontsize=11, color=(1, 1, 1))
    for r, lines in BOXES:
        page.draw_rect(pymupdf.Rect(r), color=None, fill=(0.92, 0.94, 0.87))
        for i, ln in enumerate(lines):
            page.insert_text((r[0] + 30, r[1] + 22 + 22 * i), ln, fontsize=12)
    for a, b, c in elbows:
        page.draw_line(a, b, color=(0.5, 0.5, 0.5), width=0.78, dashes="[2.34 0.78] 0")
        page.draw_line(b, c, color=(0.5, 0.5, 0.5), width=0.78, dashes="[2.34 0.78] 0")
    return doc


def test_elbows_drawn_in_pieces_are_one_line_each_with_two_ends():
    doc = _page()
    lines = _connector_lines(doc[0])
    ends = sorted(tuple(sorted((tuple(round(v) for v in a), tuple(round(v) for v in b)))) for a, b in lines)
    want = sorted(tuple(sorted((a, c))) for a, _b, c in ELBOWS)
    assert ends == want


def test_each_box_is_keyed_to_the_quadrant_its_line_points_at():
    doc = _page()
    els = page_elements(doc[0], {"figures": {}, "sections": []}, 1)
    texts = [e for e in els if e.kind == "text"]
    names = [q[2] for q in QUADS]
    for (_r, lines), name in zip(BOXES, names):
        mine = [e for e in texts if e.text.startswith(lines[0])]
        assert mine, (lines, [e.text for e in texts])
        for e in mine:
            key = e.meta.get("key")
            assert key is not None and key[3] == name and key[1] == names.index(name), (e.text, key)
    keys = {e.text: e.meta.get("key") for e in texts}
    # the page's title is no box of a quadrant
    assert keys.get("Integrated Real Time Operations") is None


def test_the_boxes_follow_the_drawing_as_its_grid_of_cards():
    doc = _page()
    els = page_elements(doc[0], {"figures": {}, "sections": []}, 1)
    secs, drawn = web_layout.auto_layout(els)
    grid = [s for s in secs if s["type"] == "cards" and s.get("keyed")]
    assert len(grid) == 1, secs
    by_id = {e.id: e for e in drawn}
    cards = grid[0]["cards"]
    assert [c["key"] for c in cards] == [q[2] for q in QUADS]          # the drawing's rows, left to right
    assert grid[0]["cols"] == 2
    assert [" ".join(by_id[i].text for i in c["body"]) for c in cards] == [" ".join(b[1]) for b in BOXES]
    # right after the drawing
    pic = next(k for k, s in enumerate(secs) if any(by_id[i].kind == "picture" for i in web_layout._section_ids(s)
                                                    if i in by_id))
    assert secs[pic + 1] is grid[0]
    html_ = ai_layout.render(secs, drawn, crop_url=lambda e: f"/x/{e.id}.webp", W=960, H=540)
    assert 'class="ai-cards ai-keyed" style="--cols:2' in html_
    assert 'aria-label="Agile Supply Chain"' in html_
    assert f"border-top:6px solid {_rgb_hex(QUADS[1][1])}" in html_


def test_one_callout_line_or_lines_joining_nothing_change_nothing():
    # one box joined: a callout, read where it stands
    doc = _page(ELBOWS[:1])
    els = page_elements(doc[0], {"figures": {}, "sections": []}, 1)
    assert not [e for e in els if e.meta.get("key")]
    # lines that stop short of the boxes and quadrants join nothing
    loose = [((a[0], a[1] - 20 if a[1] < 300 else a[1] + 20), b, (c[0] + (40 if c[0] < 400 else -40), c[1]))
             for a, b, c in ELBOWS]
    doc = _page(loose)
    els = page_elements(doc[0], {"figures": {}, "sections": []}, 1)
    assert not [e for e in els if e.meta.get("key")]

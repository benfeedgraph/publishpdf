"""A timeline — a long bar with round markers on it, each with its badge (a decade) on a stem over
or under it — is read period by period (elements._timeline_bar, elements._mark_timeline): the names
and photos set between one marker and the next belong to the first marker's period, and the web page
shows one card a period, left to right, its badge first (web_layout.timeline_cards). A bar with fewer
markers, or a plain strip, changes nothing."""
from __future__ import annotations

import pymupdf

from app.render import web_layout
from app.render.elements import page_elements

# (marker x, badge above?, decade, names, photo xs)
PERIODS = [(61, True, "2000s", ["Maratha (2001)", "Sonar (2003)"], [15, 100, 185]),
           (304, False, "2010s", ["Grand Chola (2012)", "Bengaluru (2014)"], [337, 422, 508]),
           (777, True, "2020s", ["Bhubaneswar (2021)", "Narmada (2022)"], [814])]


def _texture(seed: int) -> pymupdf.Pixmap:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    for x in range(40):
        for y in range(30):
            pix.set_pixel(x, y, ((x * 37 + y * 11 + seed * 50) % 256, (x * 5 + y * 23 + seed * 20) % 256, (x * y + seed) % 256))
    return pix


def _page(markers: int = 3) -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((20, 50), "Investment-led Growth phase", fontsize=24)
    page.draw_rect(pymupdf.Rect(26, 354, 908, 374), color=None, fill=(0.75, 0.75, 0.75))
    for k, (mx, above, decade, names, photos) in enumerate(PERIODS):
        if k < markers:
            page.draw_circle((mx, 363), 9, color=None, fill=(0.2, 0.3, 0.5))
            cy = 297 if above else 430
            page.draw_circle((mx, cy), 28, color=None, fill=(0.75, 0.56, 0.0))
            page.insert_text((mx - 20, cy + 5), decade, fontsize=14, color=(1, 1, 1))
        x0 = mx + 70 if above else mx + 45
        for i, nm in enumerate(names):
            page.insert_text((x0, 295 + 17 * i), nm, fontsize=12)
        for j, px in enumerate(photos):
            page.insert_image(pymupdf.Rect(px, 385, px + 80, 458), pixmap=_texture(k * 3 + j), keep_proportion=False)
    return doc


def test_each_period_holds_what_stands_between_its_marker_and_the_next():
    els = page_elements(_page()[0], {"figures": {}, "sections": []}, 1)
    heads = {e.meta["tline"][0]: e.text for e in els if (e.meta.get("tline") or (None, None))[1] == "head"}
    assert heads == {0: "2000s", 1: "2010s", 2: "2020s"}, [(e.text, e.meta.get("tline")) for e in els]
    for k, (_mx, _a, _d, names, photos) in enumerate(PERIODS):
        mine = [e for e in els if (e.meta.get("tline") or (None, None)) == (k, "item")]
        assert sorted(e.text for e in mine if e.kind == "text") == sorted(names)
        # (photos packed edge to edge may be one picture: all of the period's, none of another's)
        pics = [e for e in mine if e.kind == "picture"]
        assert pics and all(photos[0] - 2 <= p.bbox[0] and p.bbox[2] <= photos[-1] + 82 for p in pics)


def test_the_periods_are_one_row_of_cards_left_to_right():
    els = page_elements(_page()[0], {"figures": {}, "sections": []}, 1)
    secs, drawn = web_layout.auto_layout(els)
    by_id = {e.id: e for e in drawn}
    rows = [s for s in secs if s["type"] == "cards" and any(c["title"] and by_id[c["title"][0]].text in ("2000s", "2010s", "2020s")
                                                             for c in s["cards"])]
    assert len(rows) == 1, secs
    cards = rows[0]["cards"]
    assert [by_id[c["title"][0]].text for c in cards] == ["2000s", "2010s", "2020s"]
    first = [by_id[i].text for f in cards[0]["flow"] for i in web_layout._section_ids(f) if i in by_id and by_id[i].kind == "text"]
    assert first == PERIODS[0][3]


def test_a_bar_with_two_markers_is_no_timeline():
    els = page_elements(_page(markers=2)[0], {"figures": {}, "sections": []}, 1)
    assert not [e for e in els if e.meta.get("tline")]

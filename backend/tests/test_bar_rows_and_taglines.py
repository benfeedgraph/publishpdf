"""Built-in web layout (render/web_layout.py): a title bar's smaller second phrase follows the
title as text, never as a heading of its own; and a row of title bars heads the columns under it,
never closes the row above it."""

from __future__ import annotations

from app.render import web_layout
from app.render.elements import Element


def txt(i, text, box, size=10.0, **meta):
    return Element(i, "text", box, text=text, html=text, size=size, bold=True, color="#ffffff", meta=dict(meta))


def pic(i, box):
    return Element(i, "picture", box)


def test_a_title_bars_smaller_phrase_beside_the_title_is_its_tagline_not_a_heading():
    title = txt("t1", "Smart Consumer", (7, 27, 159, 49), size=22.0)
    tag = txt("t2", "Personalised Consumer Journey across Touchpoints", (428, 30, 856, 50), size=20.0)
    assert web_layout._tagline_of([title], [tag])
    # the same phrase in the title's own size is a title of its own (two titles side by side)
    same = txt("t3", "Smart & Agile Value Chain", (514, 30, 775, 50), size=22.0)
    assert not web_layout._tagline_of([title], [same])
    # a smaller line under the title, not beside it, is no tagline (a heading's text under it)
    under = txt("t4", "Personalised Consumer Journey", (7, 55, 300, 70), size=20.0)
    assert not web_layout._tagline_of([title], [under])
    # a line of two or more lines beside it is a passage, not the bar's phrase
    two = Element("t5", "text", (428, 30, 856, 70), text="a b", html="a b", size=12.0, lines=2)
    assert not web_layout._tagline_of([title], [two])


def test_the_tagline_reads_as_text_under_the_title():
    # read in one run (the line over a slide's panels: web_layout._frame_cols), the title stays
    # a heading and its tagline follows it as text
    body = Element("b1", "text", (40, 100, 900, 160), text="Running text of the page body. " * 8,
                   html="Running text of the page body. " * 8, size=10.0, lines=4)
    title = txt("t1", "Smart Consumer", (7, 27, 159, 49), size=22.0)
    tag = txt("t2", "Personalised Consumer Journey across Touchpoints", (428, 30, 856, 50), size=20.0)
    out = web_layout._Builder([title, tag, body]).flow([title, tag])
    assert [(s["type"], s["ids"]) for s in out] == [("heading", ["t1"]), ("paragraph", ["t2"])]


def test_a_row_of_title_bars_heads_the_row_under_it():
    text = txt("t1", "Moulded Fibre Products", (41, 395, 182, 415))
    body = txt("t2", "ITC Fibre Innovations Limited has forayed into moulded fibre products", (41, 415, 215, 549))
    photo = pic("p1", (224, 384, 545, 571))               # its box reaches down to the bars
    left = txt("t3", "New Offerings", (47, 572, 141, 594), bg="#3f8bca", bg_box=(42, 571, 296, 593))
    right = txt("t4", "Value-accretive Acquisition", (312, 572, 500, 594), bg="#3f8bca", bg_box=(302, 571, 545, 593))
    under_l, under_r = pic("p2", (110, 597, 286, 668)), pic("p3", (303, 595, 546, 774))
    rows = [[text, body, photo, left, right], [under_l, under_r]]
    out = web_layout._bars_head_below(rows)
    assert [e.id for e in out[0]] == ["t1", "t2", "p1"]
    assert {e.id for e in out[1]} == {"t3", "t4", "p2", "p3"}
    # one bar alone, or bars with nothing right under them, stay where they are
    assert web_layout._bars_head_below([[text, photo, left], [under_l]]) == [[text, photo, left], [under_l]]
    far = [pic("p4", (110, 640, 286, 700)), pic("p5", (303, 640, 546, 774))]
    assert web_layout._bars_head_below([[text, photo, left, right], far])[0][-1] is right
    # bars with something of their own row lower than them are no row of title bars over the next
    low = txt("t5", "a note under the bars", (40, 600, 200, 612))
    assert web_layout._bars_head_below([[text, left, right, low], [under_l, under_r]])[0][-1] is low


def _block(box, *lines):
    h = (box[3] - box[1]) / len(lines)
    return {"bbox": box, "lines": [{"bbox": (box[0], box[1] + k * h, box[2], box[1] + (k + 1) * h),
                                    "spans": [{"text": t, "size": 12.0}]} for k, t in enumerate(lines)]}


def test_a_picture_under_its_own_title_never_joins_the_next_columns_logo():
    from app.render import elements
    logo, wheel = (238.0, 279.0, 317.0, 344.0), (338.0, 282.0, 434.0, 363.0)
    title = _block((352.0, 236.0, 428.0, 271.0), "Digital", "capabilities")      # two lines over the wheel
    assert elements._own_title(wheel, [title], [logo, wheel], lines=2)
    assert not elements._own_title(wheel, [title], [logo, wheel])               # one line only: as before
    assert not elements._own_title(logo, [title], [logo, wheel], lines=2)
    assert len(elements._merge_rows([logo, wheel], [False, True])) == 2
    assert len(elements._merge_rows([logo, wheel], [False, False])) == 1       # untitled: one strip, as before
    # a small mark pressed right up against a titled picture still joins it
    mark = (432.0, 300.0, 440.0, 340.0)
    assert len(elements._merge_rows([wheel, mark], [True, False])) == 1


def test_two_texts_on_one_bar_are_no_row_of_title_bars():
    # a contents entry: its title and page range on one bar, the entries under it right below
    intro = txt("t1", "Contents", (61, 90, 221, 139))
    title = txt("t2", "ITC: Building a Future-Forward Enterprise", (63, 152, 390, 167), bg="#0c6f6c", bg_box=(55, 147, 539, 174))
    pages = txt("t3", "i-xxiv", (480, 152, 530, 167), bg="#0c6f6c", bg_box=(55, 147, 539, 174))
    entry = txt("t4", "Board of Directors and Committees", (63, 176, 255, 190))
    rows = [[intro, title, pages], [entry]]
    assert web_layout._bars_head_below(rows) == rows

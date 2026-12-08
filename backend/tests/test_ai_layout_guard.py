"""An AI layout is held to the page's own structure (ai_layout.checked): validate() puts its groups
back in the page's reading order (in_reading_order), and what still doesn't read like the page —
groups that pair words from far apart, a scattered panel, a page the model mostly left out — gives
way to the built-in layout of the same elements. No model is called here."""

from __future__ import annotations

from app.render import ai_layout, web_layout
from app.render.elements import Element

W, H = 600.0, 800.0


def _page() -> list[Element]:
    """A title, then eight paragraphs one under another (blocks far enough apart to stay apart)."""
    els = [Element("t1", "text", (40, 30, 400, 60), text="Sustainability performance highlights", size=24, bold=True)]
    for k in range(2, 10):
        y = 60 + 70 * (k - 1)
        els.append(Element(f"t{k}", "text", (40, y, 560, y + 30), size=10, lines=2,
                           text=f"Paragraph {k} explains one part of the year's programme in a full sentence of its own."))
    return els


def _auto(els):
    secs, drawn = web_layout.auto_layout(els)
    return secs, drawn[len(els):]


def _flat(secs):
    return ai_layout._flat_ids(secs, {})


def test_the_built_in_layout_reads_the_page_in_order():
    els = _page()
    secs, _ = _auto(els)
    assert _flat(secs) == [e.id for e in els]


def test_an_answer_that_keeps_the_page_is_used_as_it_is():
    els = _page()
    auto, extra = _auto(els)
    layout = {"sections": [{"type": "heading", "level": 1, "ids": ["t1"]},
                           {"type": "paragraph", "ids": ["t2", "t3"]},
                           {"type": "cards", "cards": [{"title": [], "body": ["t4", "t5"], "picture": None},
                                                       {"title": [], "body": ["t6", "t7"], "picture": None}]},
                           {"type": "list", "items": [["t8"], ["t9"]]}]}
    secs, why = ai_layout.checked(layout, els, auto, extra)
    assert why == "" and _flat(secs) == [f"t{k}" for k in range(1, 10)]


def test_sound_sections_out_of_turn_are_put_back_in_the_pages_order():
    els = _page()
    auto, extra = _auto(els)
    layout = {"sections": [{"type": "paragraph", "ids": ["t8", "t9"]},
                           {"type": "paragraph", "ids": ["t6", "t7"]},
                           {"type": "heading", "level": 1, "ids": ["t1"]},
                           {"type": "paragraph", "ids": ["t4", "t5"]},
                           {"type": "paragraph", "ids": ["t2", "t3"]}]}
    secs, why = ai_layout.checked(layout, els, auto, extra)
    assert secs is not None and why == ""
    assert _flat(secs) == [f"t{k}" for k in range(1, 10)]
    assert [s["type"] for s in secs][:2] == ["heading", "paragraph"]        # the model's own sections, kept


def test_a_scrambled_answer_gives_way_to_the_built_in_layout():
    """Cards that each pair a line from the top of the page with one from the bottom: no order of
    those cards reads like the page."""
    els = _page()
    auto, extra = _auto(els)
    layout = {"sections": [{"type": "heading", "level": 1, "ids": ["t1"]},
                           {"type": "cards", "cards": [{"title": [], "body": ["t2", "t9"], "picture": None},
                                                       {"title": [], "body": ["t3", "t8"], "picture": None},
                                                       {"title": [], "body": ["t4", "t7"], "picture": None},
                                                       {"title": [], "body": ["t5", "t6"], "picture": None}]}]}
    secs, why = ai_layout.checked(layout, els, auto, extra)
    assert secs is None and "read like the page" in why


def test_an_answer_that_leaves_most_of_the_page_out_gives_way():
    els = _page()
    auto, extra = _auto(els)
    secs, why = ai_layout.checked({"sections": [{"type": "heading", "level": 1, "ids": ["t1"]},
                                                {"type": "paragraph", "ids": ["t2"]}]}, els, auto, extra)
    assert secs is None and "left out" in why


def test_a_panels_words_interrupted_by_outside_content_give_way():
    """A filled box's two lines with a line from outside the box placed between them: the unit is
    scattered (the built-in layout keeps them together)."""
    els = _page()
    box = (30, 190, 570, 310)
    for e in els:
        if e.id in ("t3", "t4"):
            e.meta["panel"] = ("P1", "#eef2ee")
            e.meta["panel_box"] = box
    auto, extra = _auto(els)
    o = _flat(auto)
    assert o.index("t4") == o.index("t3") + 1
    # (a paragraph joining the box's first line to a line under the box: even in the page's
    # order, that line now stands between the box's two lines)
    layout = {"sections": [{"type": "heading", "level": 1, "ids": ["t1"]},
                           {"type": "paragraph", "ids": ["t2"]},
                           {"type": "paragraph", "ids": ["t3", "t5"]},
                           {"type": "paragraph", "ids": ["t4"]},
                           {"type": "paragraph", "ids": ["t6", "t7", "t8", "t9"]}]}
    secs, why = ai_layout.checked(layout, els, auto, extra)
    assert secs is None and "panel" in why


def test_a_picture_group_of_the_built_in_layout_is_compared_by_its_pictures():
    """The built-in layout shows pictures set together as one group; the answer names them one by
    one. Their order is compared picture by picture."""
    els = _page()[:4] + [Element("p1", "picture", (40, 400, 290, 600)), Element("p2", "picture", (300, 400, 560, 600))]
    auto, extra = _auto(els)
    layout = {"sections": [{"type": "heading", "level": 1, "ids": ["t1"]},
                           {"type": "paragraph", "ids": ["t2", "t3", "t4"]},
                           {"type": "gallery", "items": [{"picture": "p1", "caption": []}, {"picture": "p2", "caption": []}]}]}
    secs, why = ai_layout.checked(layout, els, auto, extra)
    assert secs is not None and why == ""

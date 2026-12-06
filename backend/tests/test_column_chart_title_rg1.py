"""A chart's title set first under a heading set inside its page is no second heading (app/render/story.py
heading_like). On the acquisition deck's industry slide each column's label on its colour bar is a
section heading; under "Immense headroom for Growth" the column's chart has its own title, "Per
capita consumption (in Kgs)". Made a heading too, the two stood stacked over the one chart. Under the
heading that opens the page (the slide's own title), a chart's title stays a heading.
Pure-function tests on a schema: no PDF, no database."""

from __future__ import annotations

from app.render import story


def _para(i, text, box, page=5, bold=True):
    return {"id": i, "type": "paragraph", "runs": [{"t": text, **({"b": True} if bold else {})}],
            "source": {"page": page, "bbox": box}}


def _chart(i, box, page=5):
    return {"id": i, "type": "chart", "points": [], "source": {"page": page, "bbox": box}}


def _sec(i, heading, box, blocks, page=5):
    return {"id": i, "heading": [{"t": heading}], "heading_text": heading,
            "source": {"page": page, "bbox": box}, "blocks": blocks}


def _slide():
    title = _sec("s1", "Indian Paper & Paperboard Industry Overview", [18, 22, 477, 47], [])
    left = _sec("s2", "Employment", [22, 320, 126, 340], [
        _para("b1", "Direct employment to over 5 Lakh persons", [30, 380, 340, 398], bold=False),
        _para("b2", "Indirect employment to 15 lakh", [30, 424, 260, 442], bold=False)])
    right = _sec("s3", "Immense headroom for Growth", [509, 85, 767, 105], [
        _para("b3", "Per capita consumption (in Kgs)", [622, 155, 831, 171]),
        _chart("b4", [576, 200, 870, 382]),
        _para("b5", "Growth Drivers : FMCG, Food Service/QSR Packaging, Pharma", [524, 409, 915, 470], bold=False)])
    return {"sections": [title, left, right], "figures": {}}


def test_a_chart_title_first_under_a_column_label_is_no_heading():
    assert "b3" not in story.heading_like(_slide())


def test_a_chart_title_under_the_heading_that_opens_its_page_is_still_a_heading():
    schema = _slide()
    # the column's section is the page's only one: its heading opens the page
    schema["sections"] = schema["sections"][2:]
    assert "b3" in story.heading_like(schema)
    # nor does a heading opening the next page count as set inside it
    schema = _slide()
    schema["sections"][2]["source"]["page"] = 6
    for b in schema["sections"][2]["blocks"]:
        b["source"]["page"] = 6
    assert "b3" in story.heading_like(schema)


def test_a_chart_title_after_other_text_in_its_section_is_still_a_heading():
    schema = _slide()
    blocks = schema["sections"][2]["blocks"]
    blocks.insert(0, _para("b0", "India is among the fastest growing paper markets in the world today", [524, 120, 915, 140],
                           bold=False))
    assert "b3" in story.heading_like(schema)

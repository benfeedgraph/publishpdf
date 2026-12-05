"""A box's text on the web page keeps the PDF's paragraphs and phrases:
  - lines of a block parted by a blank line's worth of space are two paragraphs
    (elements._split_blank);
  - a line set a paragraph's step further down than its paragraph's own line spacing is the next
    paragraph, never joined on as a wrapped line, inside a drawn box too (elements._next_paragraph);
  - a dash-led line going on in lower case under a line that closes nothing ("Strong presence in
    North" / "– large market") carries that line on: no bullet point (elements._dash_goes_on).
Web elements and block dicts only: no PDF, no database."""
from __future__ import annotations

from app.render import elements as E
from app.render.elements import Element


def t(i, bbox, text, **meta):
    return Element(i, "text", bbox, text=text, html=text, size=18.0, meta=meta)


def _ln(y, x1=300.0):
    return {"bbox": (70.0, y, x1, y + 18.5), "spans": [{"size": 18.0, "text": "w", "chars": []}]}


def test_a_blank_line_in_a_block_parts_two_paragraphs():
    blk = {"lines": [_ln(316), _ln(337), _ln(381)], "bbox": (70, 316, 351, 399)}
    parts = E._split_blank(blk)
    assert [len(p["lines"]) for p in parts] == [2, 1] and parts[1].get("_after_break")
    even = {"lines": [_ln(316), _ln(337), _ln(358)], "bbox": (70, 316, 351, 376)}
    assert E._split_blank(even) == [even]


def test_a_paragraph_step_down_is_the_next_paragraph():
    two = t("a", (70, 315, 351, 355), "Wood & Bagasse based in-house pulp manufacturing capability", pitch=21.6)
    nxt = t("b", (70, 380, 292, 398), "Robust fibre sourcing linkages")
    assert E._next_paragraph(two, nxt) and not E._wraps(two, nxt)
    wrapped = t("c", (70, 358, 292, 376), "and more of the same sentence")
    assert not E._next_paragraph(two, wrapped)


def test_a_lower_case_dash_line_carries_the_line_above_on():
    above = t("a", (70, 194, 256, 212), "Strong presence in North", bold=True)
    dash = t("b", (70, 215, 176, 233), "– large market")
    assert E.is_bullet(dash) and E._dash_goes_on(above, dash) and E._wraps(above, dash)
    # (a point of a dash list, in capitals or after a full stop, stays a point)
    assert not E._dash_goes_on(above, t("c", (70, 215, 176, 233), "– Large market"))
    assert not E._dash_goes_on(t("d", (70, 194, 256, 212), "Strong presence in North."), dash)

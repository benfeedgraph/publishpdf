"""A box's text on the web page keeps the PDF's paragraphs and phrases:
  - a line set a paragraph's step further down than its paragraph's own line spacing is the next
    paragraph of a drawn box, never joined on as a wrapped line (elements._next_paragraph);
  - a dash-led line going on in lower case under a line that closes nothing ("Strong presence in
    North" / "– large market") carries that line on: no bullet point (elements._dash_goes_on).
Web elements only: no PDF, no database."""
from __future__ import annotations

from app.render import elements as E
from app.render.elements import Element


def t(i, bbox, text, **meta):
    return Element(i, "text", bbox, text=text, html=text, size=18.0, meta=meta)


def test_a_paragraph_step_down_is_the_next_paragraph():
    box = (60, 300, 360, 410)
    two = t("a", (70, 315, 351, 355), "Wood & Bagasse based in-house pulp manufacturing capability", pitch=21.6, node=box)
    nxt = t("b", (70, 380, 292, 398), "Robust fibre sourcing linkages", node=box)
    assert E._next_paragraph(two, nxt) and not E._wraps(two, nxt)
    wrapped = t("c", (70, 358, 292, 376), "and more of the same sentence", node=box)
    assert not E._next_paragraph(two, wrapped) and E._wraps(two, wrapped)
    # (running text outside a box keeps joining as before: its columns stay one block each)
    free = t("d", (70, 315, 351, 355), "Wood & Bagasse based in-house pulp manufacturing capability", pitch=21.6)
    assert E._wraps(free, t("e", (70, 380, 292, 398), "Robust fibre sourcing linkages"))
    # (nor a box's running sentences: its columns stay one block each, read one after the other)
    prose = t("f", (70, 315, 351, 355), "The Business is a leader in the segment.", pitch=21.6, node=box)
    assert not E._next_paragraph(prose, nxt)


def test_a_lower_case_dash_line_carries_the_line_above_on():
    above = t("a", (70, 194, 256, 212), "Strong presence in North", bold=True)
    dash = t("b", (70, 215, 176, 233), "– large market")
    assert E.is_bullet(dash) and E._dash_goes_on(above, dash) and E._wraps(above, dash)
    # (a point of a dash list, in capitals or after a full stop, stays a point)
    assert not E._dash_goes_on(above, t("c", (70, 215, 176, 233), "– Large market"))
    assert not E._dash_goes_on(t("d", (70, 194, 256, 212), "Strong presence in North."), dash)

"""A line set beside a chart's top-right corner, sharing none of its width, is no title of the chart
(app/render/elements.py _titles_over). On the Kotak deck's revenue slide the unit key "(₹ cr.)" sits
just past the bar chart's right edge, a little above its top. Once its rupee sign was read as text,
the title test (which lets a title run a fifth of the picture's width past its right edge) took it
as the chart's title, and the web page showed it as a chart heading over the chart. Pure-function
tests on element boxes."""

from __future__ import annotations

from app.render.elements import Element, _titles_over


def _t(i, box, text, size=14.0):
    return Element(i, "text", box, text=text, html=text, size=size, lines=1, safe=True)


CHART = (89, 123, 861, 458)
SLIDE_TITLE = _t("t9", (499, 27, 775, 51), "Rapid Scale up in Revenues", size=24.0)


def test_a_unit_key_set_past_the_chart_right_edge_is_no_title():
    key = _t("t1", (867, 106, 906, 120), "(₹ cr.)")
    assert _titles_over([CHART], [key, SLIDE_TITLE]) == {}


def test_a_title_starting_over_the_chart_may_still_run_past_its_right_edge():
    # a line starting over the chart's right part and running a little past its edge shares its width
    title = _t("t1", (700, 106, 900, 120), "Revenue growth over the decade")
    assert _titles_over([CHART], [title, SLIDE_TITLE]) == {0: title}
    # and a line set over the chart's left part is its title as before
    left = _t("t2", (92, 106, 300, 120), "Gross Revenue")
    assert _titles_over([CHART], [left, SLIDE_TITLE]) == {0: left}

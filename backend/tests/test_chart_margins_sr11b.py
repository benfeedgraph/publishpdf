"""Round 11 (sr11b): the margin a drawn chart's region takes round its shapes (app/extraction/layout.py):

  - the opening lines of a passage set in that margin under the shapes (the chairman's message
    starting right under his photo's panel), the passage running on below the region in the same
    type at the same left edge, stay the page's text: the region ends over them;
  - a chart's own last line (a row of values, a line with nothing under it) stays the chart's.
Pure-function tests on word boxes: no PDF, no database."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word

SIZE = 9.0


def _line(x0, y, text):
    out, x = [], x0
    for t in text.split():
        out.append(Word(t, (x, y, x + 5 * len(t), y + 10), size=SIZE))
        x += 5 * len(t) + 3
    return out


PASSAGE = ["It gives me great pleasure to present", "ITC's 23rd Sustainability Report, reaffirming",
           "our commitment to sustainable growth and", "inclusive development. It is indeed"]


def test_a_passage_opening_in_the_margin_under_a_chart_region_stays_text():
    region = (20, 100, 390, 407)
    words = [w for k, t in enumerate(PASSAGE) for w in _line(40, 388 + 12 * k, t)]
    # (the second line also falls inside: centre 405 above the region's foot)
    cut, inside = layout._whole_lines(region, words, False, 14.0)
    assert inside == []
    assert cut[3] < 388


def test_a_chart_s_last_line_with_nothing_under_it_stays_the_chart_s():
    region = (20, 100, 390, 407)
    words = _line(40, 390, "Brand value of the year") + _line(40, 460, "A paragraph far below the chart")
    cut, inside = layout._whole_lines(region, words, False, 14.0)
    assert [w.text for w in inside] == ["Brand", "value", "of", "the", "year"] and cut == region
    # a row of values at the foot, a passage under it: values stay the chart's
    values = _line(40, 392, "12 45 67 89") + [w for k, t in enumerate(PASSAGE[1:]) for w in _line(40, 404 + 12 * k, t)]
    cut, inside = layout._whole_lines(region, values, False, 14.0)
    assert [w.text for w in inside] == ["12", "45", "67", "89"]


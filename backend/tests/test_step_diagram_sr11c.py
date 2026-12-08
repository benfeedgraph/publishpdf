"""Round 11 (sr11c): a drawn region that is a diagram of numbered steps (each step's number in its
badge before its title, a passage under it: the sustainability report's "Step-by-step Approach for
Assessing Double Materiality") is the page's text, not a chart (app/extraction/layout.py
_step_diagram). A chart's lone values (bars' values, a matrix's numbered dots) and a region with no
value keep it a chart. Pure-function tests on word boxes."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word

SIZE = 7.5


def _piece(x0, y, text, size=SIZE):
    out, x = [], x0
    for t in text.split():
        out.append(Word(t, (x, y, x + 3.6 * len(t), y + size + 1), size=size))
        x += 3.6 * len(t) + 2
    return out


PASSAGE = ["ESG topics to be contextualised to ITC's business", "and strategy including operations, products,",
           "services and markets including value chain."]


def _step(x, y, n, title):
    words = _piece(x, y, str(n), size=10) + _piece(x + 24, y + 1, title)
    for k, ln in enumerate(PASSAGE):
        words += _piece(x, y + 24 + 10 * k, ln)
    return words


REGION = (598, 184, 1170, 576)


def test_numbered_steps_with_their_passages_are_no_chart():
    words = _step(665, 310, 1, "Identification of ESG Topics") + _step(925, 238, 5, "Review & Reassessment") + \
        _step(925, 402, 4, "Strategise, Disclose & Assure")
    assert layout._step_diagram(REGION, words)


def test_a_value_with_no_title_beside_it_keeps_the_chart():
    words = _step(665, 310, 1, "Identification of ESG Topics") + _step(925, 238, 5, "Review & Reassessment") + \
        _piece(700, 520, "17", size=10) + _piece(800, 470, "9", size=10)     # a matrix's numbered dots
    assert not layout._step_diagram(REGION, words)
    # a bar's value (not a step's short number) keeps it too
    words = _step(665, 310, 1, "Identification of ESG Topics") + _piece(700, 520, "₹808.67") + _piece(760, 520, "Revenue")
    assert not layout._step_diagram(REGION, words)


def test_no_value_or_no_passage_leaves_the_region_alone():
    words = []
    for k, ln in enumerate(PASSAGE):
        words += _piece(665, 330 + 10 * k, ln)
    assert not layout._step_diagram(REGION, words)                  # no value at all
    labels = _piece(665, 310, "1", size=10) + _piece(685, 311, "Inputs") + _piece(925, 238, "2", size=10) + \
        _piece(945, 239, "Outputs")
    assert not layout._step_diagram(REGION, labels)                  # short labels, no passage

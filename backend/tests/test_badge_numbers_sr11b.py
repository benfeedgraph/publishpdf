"""Round 11 (sr11b): a topic's number in its badge before a heading (the sustainability report's
material topics: "9" | "R&D and Innovation", app/extraction/layout.py):

  - the number, set level with the heading's first line right before it, is read right after the
    heading: it goes with the topic it numbers, never ending the section above;
  - a step's number before a paragraph keeps its place (read on that paragraph's row, before it);
  - a number far from the heading, or under it, is left where it is.
Pure-function tests on word boxes: no PDF, no database."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word


def _el(x0, y0, text, kind="paragraph", size=9.0, h=10.0):
    words, x = [], x0
    for t in text.split():
        words.append(Word(t, (x, y0, x + 5 * len(t), y0 + h), size=size, bold=kind == "heading"))
        x += 5 * len(t) + 3
    return layout.TextEl(kind, [words], size)


def _texts(order):
    return [" ".join(w.text for w in e.words) for e in order]


def test_a_badge_number_before_a_heading_is_read_after_it():
    above = _el(646, 100, "Public perception of a business and its brand is influenced by performance")
    badge = _el(653, 150, "9", h=8)
    head = _el(664, 147, "R&D and Innovation", "heading", 11, h=12)
    body = _el(646, 178, "Innovation enables long term competitiveness by driving product and process change")
    blocks = [above, badge, head, body]
    layout._figures_under_headings(blocks)
    assert badge.follows is head
    assert _texts(layout._order(blocks)) == [_texts([above])[0], "R&D and Innovation", "9", _texts([body])[0]]


def test_a_step_number_before_a_paragraph_or_far_from_a_heading_keeps_its_place():
    step = _el(653, 150, "2", h=8)
    para = _el(664, 147, "Engage stakeholders for assessing impact and financial materiality")
    far = _el(400, 300, "3", h=8)
    head = _el(664, 297, "Climate Smart Agriculture", "heading", 11, h=12)
    blocks = [step, para, far, head]
    layout._figures_under_headings(blocks)
    assert step.follows is None and far.follows is None

"""Round 11 (sr11b): titled cards in a row, each a title tab drawn over its body (the sustainability
report's stakeholder cards: app/extraction/layout.py):

  - a tab and the body under it — two boxes of one width, the tab's foot over the body's top —
    are one card: each card is read whole, its title first, then its body, before the next card;
    never the row of titles across all the cards first;
  - a box that runs into two others (a stack of boxes) makes no card, nor does an upper box holding
    a figure or an icon (two tiles stacked, the upper's shadow over the lower);
  - a heading line opening with a joining sign ("/ Shareholders") carries on the line before it;
Pure-function tests on word boxes: no PDF, no database."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word

SIZE = 9.0


def _el(x0, y0, text, kind="paragraph", size=SIZE):
    words, x = [], x0
    for t in text.split():
        words.append(Word(t, (x, y0, x + 6 * len(t), y0 + size + 2), size=size, bold=kind == "heading"))
        x += 6 * len(t) + 3
    return layout.TextEl(kind, [words], size)


def _card(x0, title):
    """A card at x0: its title in the tab (221–301), the body box from 288, three points in the body."""
    els = [_el(x0 + 48, 231, title, "heading", 12), _el(x0 + 8, 280, "Frequency")]
    els += [_el(x0 + 6, 308 + 60 * k, f"{title[:4]} point {k}") for k in range(3)]
    tab, body = (x0, 221, x0 + 246, 301), (x0, 288, x0 + 246, 791)
    return els, [tab, body]


def _texts(order):
    return [" ".join(w.text for w in e.words) for e in order]


def test_a_row_of_tabbed_cards_reads_card_by_card_title_first():
    a, ba = _card(40, "Providers")
    b, bb = _card(297, "Government")
    order = _texts(layout._order(a + b, [], ba + bb))
    assert order.index("Providers") < order.index("Prov point 2") < order.index("Government") < order.index("Gove point 0"), order


def test_tabbed_cards_pairs_a_tab_with_its_body_only():
    tab, body = (40, 221, 286, 301), (40, 288, 286, 791)
    title = [_el(88, 231, "Providers", "heading", 12)]
    out = layout._tabbed_cards([tab, body, (300, 10, 320, 30)], title)
    assert (40, 221, 286, 288) in out and (40, 221, 286, 791) in out and body in out
    # a stack of three boxes, each run into the next: no card
    stack = [(40, 100, 286, 150), (40, 145, 286, 400), (40, 395, 286, 800)]
    assert layout._tabbed_cards(stack, [_el(50, 110, "Title", "heading"), _el(50, 300, "Title", "heading")]) == stack
    # boxes of different widths, or merely touching: no card
    assert layout._tabbed_cards([(40, 221, 200, 301), body], title) == [(40, 221, 200, 301), body]
    assert layout._tabbed_cards([(40, 221, 286, 288), body], title) == [(40, 221, 286, 288), body]
    # an upper box with no title, or holding a picture beside its text: two tiles, no card
    assert layout._tabbed_cards([tab, body], [_el(88, 231, "41.3% of energy")]) == [tab, body]
    icon = layout.ChartEl((200, 230, 260, 280), False, [], [])
    assert layout._tabbed_cards([tab, body], title + [icon]) == [tab, body]


def test_a_heading_line_opening_with_a_slash_carries_on_the_line_before():
    b = _el(88, 231, "Providers of Financial Capital", "heading", 12)
    seg = layout.Segment([Word(t, (88 + 50 * k, 249, 130 + 50 * k, 263), size=12, bold=True)
                          for k, t in enumerate(["/", "Shareholders"])])
    assert layout._heading_continues(b, seg, 12)
    plain = layout.Segment([Word("Shareholders", (88, 249, 160, 263), size=12, bold=True)])
    assert not layout._heading_continues(b, plain, 12)


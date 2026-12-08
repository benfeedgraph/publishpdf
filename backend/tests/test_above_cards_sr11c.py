"""Round 11 (sr11c): a drawn chart's region whose foot runs through a card of text hanging out of its
lower half (the sustainability report's p15: the region round the SustaiNext photo panel ended
mid-way down the Media card under it, so the card's title and first points were only a picture)
ends above the card and its title tab (app/extraction/layout.py _above_cards). Pure-function tests
on word boxes."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word


def _line(x0, y, text, size=7.5):
    out, x = [], x0
    for t in text.split():
        out.append(Word(t, (x, y, x + 3.6 * len(t), y + size + 1), size=size))
        x += 3.6 * len(t) + 2
    return out


REGION = (30, 110, 554, 590)
TAB = (40, 480, 289, 560)
BODY = (40, 502, 544, 792)


def _media():
    words = _line(60, 490, "Media") + _line(48, 540, "Frequency of Engagement") + _line(49, 570, "Consultation Mechanism")
    for k in range(10):
        words += _line(49, 600 + 18 * k, f"Point number {k} of the card")
    return words


def test_a_card_hanging_out_of_the_region_is_left_out_with_its_tab():
    assert layout._above_cards(REGION, _media(), [TAB, BODY]) == (30, 110, 554, 479)


def test_a_chart_drawn_in_a_card_or_a_card_mostly_inside_keeps_its_region():
    words = _media()
    # the card's top in the region's upper half: a chart drawn inside its card
    assert layout._above_cards(REGION, words, [(40, 150, 544, 792)]) == REGION
    # most of the card inside the region: the region's own panel running a little past its foot
    assert layout._above_cards(REGION, words, [(40, 400, 544, 600)]) == REGION
    # no words of the card below the region: nothing to keep whole
    assert layout._above_cards(REGION, [w for w in words if w.yc <= 590], [TAB, BODY]) == REGION

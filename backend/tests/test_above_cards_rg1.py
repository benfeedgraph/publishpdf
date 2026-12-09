"""A drawn chart's region is cut above a card of text hanging out under it (layout._above_cards) only when
the card holds words of its own under the region. On the annual report's ITC Hotels page the region
round the title tiles ran into a strip of brand logos framed under them; the only words under the
region within the strip's width were the next banner's label, set across the strip's foot. Read as
a card, the region was cut above the strip, a line of the tiles' panel became text, and the page's
untitled top no longer went with the heading under it, so its anchor landed on the page before.
Pure-function tests on word boxes."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word


def _line(x0, y, text, size=7.5):
    out, x = [], x0
    for t in text.split():
        out.append(Word(t, (x, y, x + 3.6 * len(t), y + size + 1), size=size))
        x += 3.6 * len(t) + 2
    return out


REGION = (0, 0, 558, 254)          # the title tiles' panel, its foot inside the logo strip
STRIP = (52, 236, 548, 349)        # the strip of brand logos framed under the tiles


def _hotels(banner_top: float):
    words = _line(170, 238, "7 Distinct Hotel Brands: Iconic Luxury to Boutique Leisure", size=10)
    words += _line(165, banner_top, "Expanding Footprint: Select New Openings in 2025-26", size=11)
    return words


def test_a_line_set_across_the_box_foot_is_not_the_box_text():
    # the next banner's label sits over the strip's foot (its middle in the strip, its foot below)
    assert layout._above_cards(REGION, _hotels(339), [STRIP]) == REGION


def test_words_wholly_inside_the_box_still_make_it_a_card():
    # the same line set wholly inside the strip: the strip holds text of its own under the region
    assert layout._above_cards(REGION, _hotels(330), [STRIP]) == (0, 0, 558, 235)


def test_a_card_whose_last_line_runs_past_its_foot_is_still_cut_for_its_other_lines():
    # a card with its points inside it, one stray word crossing its foot: the points are the card's
    words = _hotels(339) + _line(60, 280, "First point of the card") + _line(60, 300, "Second point of the card")
    assert layout._above_cards(REGION, words, [STRIP]) == (0, 0, 558, 235)

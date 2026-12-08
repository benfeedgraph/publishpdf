"""Coloured bands stacked down a page and painted one over the next (a value-creation model:
"Inputs" over "Business Activities" over "Outcomes", each band's head hidden under the band
painted after it): each band is only the part the page shows, a line in the overlap belongs to
the band drawn there, a band's tab set on its border heads that band, and the page is read band
by band. Two panels side by side, a card inside a panel, or a panel that does not reach across
the other's width cut nothing."""

from __future__ import annotations

from app.render.elements import Element, _panel_at, _panels
from app.render.web_layout import _flat, _panel_bands, xy_cut

W, H = 1191.0, 842.0

# the order the PDF paints them: Outcomes first, then Inputs, then Business Activities over both
OUTCOMES = ((41, 519, 906, 791), "#fee6d9")
INPUTS = ((40, 143, 1151, 429), "#e5f1e8")
ACTIVITIES = ((40, 335, 1151, 573), "#e4deeb")


def _blocks(*boxes):
    return [{"bbox": b} for b in boxes]


def _t(id, box, text="word word", size=9.0, meta=None) -> Element:
    return Element(id, "text", box, text=text, html=text, size=size, bold=False, color="#111111",
                   safe=True, lines=1, meta=dict(meta or {}))


def _stacked():
    blocks = _blocks((57, 164, 160, 285), (424, 164, 516, 312), (648, 356, 750, 369), (676, 513, 814, 545),
                     (57, 623, 135, 681), (427, 623, 545, 762))
    return _panels([OUTCOMES, INPUTS, ACTIVITIES], blocks, W, H)


def test_bands_painted_one_over_the_next_show_only_their_own_part():
    boxes = {colour: f for _pid, f, colour in _stacked()}
    assert boxes["#e5f1e8"] == (40, 143, 1151, 335)       # Inputs: down to where Activities is painted over it
    assert boxes["#e4deeb"] == (40, 335, 1151, 573)       # Activities: drawn last, whole
    assert boxes["#fee6d9"] == (41, 573, 906, 791)        # Outcomes: from Activities' foot down


def test_a_line_in_the_overlap_is_in_the_band_drawn_there():
    panels = _stacked()
    # "Sourcing and supply operations…" under "Agri Business Division", inside Activities but
    # inside Outcomes' hidden head too
    assert _panel_at((676, 513, 814, 545), panels)[1] == "#e4deeb"
    assert _panel_at((57, 623, 135, 681), panels)[1] == "#fee6d9"


def test_a_tab_set_on_the_border_two_bands_share_heads_the_lower_band():
    panels = _stacked()
    assert _panel_at((237, 327, 367, 345), panels)[1] == "#e4deeb"   # "Business Activities"
    assert _panel_at((658, 564, 731, 582), panels)[1] == "#fee6d9"   # "Outcomes"
    assert _panel_at((139, 134, 183, 152), panels)[1] == "#e5f1e8"   # "Inputs": nothing above it


def test_a_lower_panel_painted_over_the_foot_of_the_one_above_cuts_it_there():
    upper, lower = ((37, 303, 560, 578), "#e7f1f1"), ((37, 539, 560, 802), "#cae3ee")
    panels = _panels([upper, lower], _blocks((60, 428, 166, 508), (189, 428, 298, 518), (53, 558, 192, 575),
                                             (53, 675, 302, 784)), 595, 842)
    boxes = {colour: f for _pid, f, colour in panels}
    assert boxes["#e7f1f1"] == (37, 303, 560, 539) and boxes["#cae3ee"] == (37, 539, 560, 802)
    assert _panel_at((53, 558, 192, 575), panels)[1] == "#cae3ee"    # "Risk Assessment Modelling"
    assert _panel_at((60, 428, 166, 508), panels)[1] == "#e7f1f1"


def test_cards_inside_a_panel_and_panels_side_by_side_cut_nothing():
    outer, card = ((20, 80, 580, 400), "#102A54"), ((60, 120, 300, 300), "#E8F0FF")
    panels = _panels([outer, card], _blocks((80, 140, 280, 180), (80, 200, 280, 280), (320, 140, 560, 380)), 600, 800)
    assert {colour: f for _pid, f, colour in panels}["#102A54"] == (20, 80, 580, 400)
    # a narrower panel painted over the other's foot does not reach across it: no cut
    left, narrow = ((20, 80, 580, 400), "#102A54"), ((300, 350, 580, 600), "#E8F0FF")
    panels = _panels([left, narrow], _blocks((40, 100, 280, 180), (40, 200, 280, 280), (320, 420, 560, 560),
                                             (320, 570, 560, 590)), 600, 800)
    assert {colour: f for _pid, f, colour in panels}["#102A54"] == (20, 80, 580, 400)


def test_stacked_bands_are_read_band_by_band_each_tab_first():
    inputs, activities, outcomes = (40, 143, 1151, 335), (40, 335, 1151, 573), (41, 573, 906, 791)
    els = [_t("title", (40, 77, 336, 113), "Value Creation Model", 32),
           _t("i0", (139, 134, 183, 152), "Inputs", 16, {"panel_box": inputs}),
           _t("i1", (57, 164, 160, 285), "Financial ₹699+ billion", meta={"panel_box": inputs}),
           _t("i2", (424, 164, 516, 312), "Social ₹5 billion", meta={"panel_box": inputs}),
           _t("a0", (237, 327, 367, 345), "Business Activities", 16, {"panel_box": activities}),
           _t("a1", (68, 371, 152, 397), "Multiple Drivers of Growth", meta={"panel_box": activities}),
           _t("a2", (233, 371, 334, 410), "Agile, Resilient and Efficient Supply Chains", meta={"panel_box": activities}),
           _t("a3", (676, 513, 814, 545), "Sourcing and supply operations", meta={"panel_box": activities}),
           _t("o0", (658, 564, 731, 582), "Outcomes", 16, {"panel_box": outcomes}),
           _t("o1", (57, 623, 135, 681), "₹267.68 billion PBT", meta={"panel_box": outcomes}),
           _t("o2", (427, 623, 545, 762), "270 million Person-days", meta={"panel_box": outcomes})]
    bands = _panel_bands(els)
    assert [[e.id for e in g] for g in bands] == [["title", "i0"], ["i1", "i2"], ["a0"], ["a1", "a2", "a3"],
                                                  ["o0"], ["o1", "o2"]]
    order = [e.id for e in _flat(xy_cut(els))]
    assert order.index("a0") < min(order.index("a1"), order.index("a2"), order.index("a3"))
    assert order.index("o0") < min(order.index("o1"), order.index("o2"))
    assert max(order.index(i) for i in ("i1", "i2")) < order.index("a0") < order.index("o0")


def test_a_picture_across_a_band_border_still_stops_the_bands():
    top, bottom = (40, 100, 560, 300), (40, 300, 560, 500)
    els = [_t("a", (60, 120, 300, 160), meta={"panel_box": top}), _t("b", (60, 320, 300, 360), meta={"panel_box": bottom}),
           Element("p", "picture", (320, 250, 540, 350))]
    assert _panel_bands(els) is None

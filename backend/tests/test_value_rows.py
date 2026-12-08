"""Figures set beside or under the words that name them keep their reading order:

- a line alone on its row centred over the middle one of a row of values set alike ("Growing
  Urbanization" over "2010 31%" | "2021 35%" | "2031 40%") heads the whole row: the values read
  left to right after it, never the middle one first (elements.reading_order);
- a label set beside a figure larger than it on the figure's row ("2X" | "Large scale Programme…")
  is that figure's label, never the wrapped line of the text above it (elements._join_wrapped);
- in a box made a card, a figure set beside its label reads before it, though the label's box
  starts a point higher (web_layout panel cards read each column in reading order)."""
from __future__ import annotations

from app.render.elements import Element, _join_wrapped, reading_order


def _t(i: str, box: tuple, words: str, size: float, bold: bool = False) -> Element:
    return Element(i, "text", box, text=words, html=words, size=size, bold=bold, safe=True, lines=1)


def test_a_line_centred_over_a_row_of_values_heads_the_whole_row():
    head = _t("h", (107, 431, 235, 445), "Growing Urbanization", 14, bold=True)
    a = _t("a", (74, 460, 103, 491), "2010 31%", 12)
    b = _t("b", (152, 460, 181, 491), "2021 35%", 12)
    c = _t("c", (230, 461, 259, 491), "2031 40%", 12)
    assert [e.id for e in reading_order([b, head, c, a])] == ["h", "a", "b", "c"]


def test_a_line_over_a_single_value_still_reads_with_it():
    # (a title over one value of its own, with nothing beside the value, is that value's)
    head = _t("h", (100, 100, 200, 114), "Annual CSR Spend", 12, bold=True)
    v = _t("v", (110, 125, 190, 150), "Rs. 350 Cr.", 24)
    other = _t("o", (400, 90, 520, 104), "Sustainable Livelihoods", 12)
    assert [e.id for e in reading_order([v, other, head])] == ["o", "h", "v"]


def test_a_label_beside_a_larger_figure_is_never_the_wrapped_line_of_the_title_above():
    title = _t("t", (505, 451, 622, 463), "Baareh Mahine Hariyali", 12)
    fig = _t("f", (510, 485, 535, 509), "2X", 24)
    label = _t("l", (552, 470, 627, 525), "Large scale Programme on Doubling Farm Income", 12)
    label.lines = 4
    out = _join_wrapped([title, fig, label])
    assert sorted(e.text for e in out) == sorted(["Baareh Mahine Hariyali", "2X", "Large scale Programme on Doubling Farm Income"])
    # (a plain wrapped paragraph still joins)
    p1 = _t("p", (50, 100, 300, 114), "A paragraph whose first line runs on", 12)
    p2 = _t("q", (50, 116, 260, 130), "into its second line here.", 12)
    assert [e.text for e in _join_wrapped([p1, p2])] == ["A paragraph whose first line runs on into its second line here."]


def test_a_figure_beside_its_label_reads_first_in_its_column():
    fig = _t("f", (196, 272, 222, 296), "3X", 24, bold=True)
    label = _t("l", (230, 269, 309, 296), "ITC's Net Water Consumption", 12)
    label.lines = 2
    assert [e.id for e in reading_order([label, fig])] == ["f", "l"]


def test_in_a_row_of_boxes_a_figure_beside_its_label_reads_first():
    from app.render import web_layout
    left, right = (180, 95, 335, 520), (340, 95, 485, 520)
    els = [_t("a", (196, 105, 320, 140), "Water Security for All", 16, bold=True),
           _t("b", (196, 200, 317, 224), "40 million kl", 24, bold=True),
           _t("c", (230, 269, 309, 296), "ITC's Net Water Consumption", 12),
           _t("d", (196, 272, 222, 296), "3X", 24, bold=True),
           _t("e", (355, 105, 475, 140), "Approach to Plastic Waste", 16, bold=True),
           _t("f", (360, 191, 459, 227), "15 million Citizens", 24, bold=True)]
    for e in els:
        e.meta["panel_box"] = left if e.bbox[0] < 335 else right
    secs = [{"type": "paragraph", "ids": [e.id]} for e in els]
    out = web_layout.panel_cards(secs, els)
    cards = next(s for s in out if s["type"] == "cards")["cards"]
    assert cards[0]["title"] == ["a"] and cards[0]["body"] == ["b", "d", "c"]

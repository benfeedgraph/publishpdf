"""A page's photo rows, decorative shapes and page columns as the sustainability report sets them
(app/render/elements.py, app/render/web_layout.py):

  - rows that each hold one photo with its text beside it read row by row, each photo with its
    own text (not when the texts are one panel running down past one row);
  - a big shape painted over a photo's tile of its own colour, sticking out past both its sides
    (its box runs far past what the page shows), frames no text as a panel;
  - a page column holding two photos or more is never one card.

Pure-function tests: no PDF, no database."""

from __future__ import annotations

from app.render.elements import Element, _panels
from app.render.web_layout import _Builder, _grid_cols, xy_cut


def _t(id, box, text="word word", size=8.0) -> Element:
    return Element(id, "text", box, text=text, html=text, size=size, bold=False, color="#111111",
                   safe=True, lines=1, meta={})


def _p(id, box) -> Element:
    return Element(id, "picture", box)


def test_rows_of_a_photo_beside_its_text_are_read_row_by_row():
    agri, agri_a, agri_b = _p("p3", (645, 105, 824, 297)), _t("a1", (836, 109, 992, 293)), _t("a2", (1002, 109, 1156, 293))
    others, it, food = _p("p4", (645, 342, 824, 534)), _t("o1", (836, 341, 985, 500)), _t("o2", (1001, 341, 1149, 572))
    els = [agri, agri_a, agri_b, others, it, food]
    assert _grid_cols(els) is None

    def ids(n):
        return [e.id for e in n["leaf"]] if "leaf" in n else [i for k in n.get("rows") or n.get("cols") for i in ids(k)]
    order = ids(xy_cut(els))
    assert order.index("p3") < order.index("a1") < order.index("p4") < order.index("o1")


def test_a_shape_cut_to_a_photos_tile_frames_no_text():
    W, H = 1191.0, 842.0
    tile, circle = ((646, 106, 823, 296), "#45559c"), ((571, -142, 977, 264), "#45559c")
    page = ((631, -20, 1166, 587), "#ececf5")
    blocks = [{"bbox": (660, 120, 800, 140)}, {"bbox": (836, 109, 975, 250)}, {"bbox": (1002, 109, 1156, 293)},
              {"bbox": (836, 341, 985, 500)}]
    colours = [c for _pid, _f, c in _panels([page, tile, circle], blocks, W, H)]
    assert "#45559c" not in colours and "#ececf5" in colours


def test_a_page_column_of_two_photos_is_not_one_card():
    # a spread's left page (title, text, two photo tiles with their text) beside a right page of
    # two coloured boxes of text (cards of its own)
    left = [_t("h", (40, 77, 300, 113), "About ITC", 32), _t("i", (40, 140, 540, 200), "ITC is one of India's foremost"),
            _p("f", (38, 378, 218, 570)), _t("ft", (229, 380, 540, 470), "India's leading FMCG marketer"),
            _p("b", (38, 600, 218, 792)), _t("bt", (229, 600, 540, 700), "ITC's Paperboards and Specialty Papers")]
    box1, box2 = (631, 100, 1166, 300), (631, 400, 1166, 600)
    right = [_t("r1", (640, 110, 900, 130), "Agri Business"), _t("r2", (640, 140, 900, 280), "A pioneer in rural"),
             _t("r3", (640, 410, 900, 430), "Others"), _t("r4", (640, 440, 900, 580), "ITC Infotech is a")]
    for e in right[:2]:
        e.meta["panel_box"] = box1
    for e in right[2:]:
        e.meta["panel_box"] = box2
    els = left + right
    b = _Builder(els)
    secs = b.columns([left, right], [xy_cut(left, 1), xy_cut(right, 1)])
    # the left page is not one card holding both photos
    assert not any(s["type"] == "cards" and any({"f", "b"} <= set(c["body"] + [c.get("picture")]) for c in s["cards"])
                   for s in secs)

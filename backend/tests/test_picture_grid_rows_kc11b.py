"""A regular grid of picture panels is read row by row, left to right."""
from app.render import elements as E
from app.render import web_layout


def _pic(i, bbox):
    return E.Element(i, "picture", bbox)


def _order(node):
    if "leaf" in node:
        return [e.id for e in node["leaf"]]
    return [i for k in ("rows", "cols") for c in node.get(k, []) for i in _order(c)]


def test_four_charts_in_a_grid_read_row_by_row():
    tl, tr = _pic("tl", (138.5, 70.4, 472.3, 291.5)), _pic("tr", (478.7, 70.7, 812.8, 291.2))
    bl, br = _pic("bl", (138.5, 292.6, 473.0, 513.7)), _pic("br", (477.7, 293.5, 812.3, 514.6))
    key = E.Element("key", "text", (169, 107, 220, 117), text="Owned keys", html="Owned keys", size=7.0)
    got = _order(web_layout.xy_cut([tl, tr, bl, br, key]))
    assert [i for i in got if i != "key"] == ["tl", "tr", "bl", "br"]


def test_unequal_panes_are_left_to_the_cut():
    # a tall picture beside two short ones is no regular grid
    a, b = _pic("a", (0, 0, 300, 400)), _pic("b", (310, 0, 610, 195))
    c, d = _pic("c", (310, 205, 610, 400)), _pic("d", (620, 0, 920, 195))
    assert web_layout._picture_grid_rows([a, b, c, d]) is None
    # two columns of panes far apart, each a story of its own (a wide gutter between them)
    e, f = _pic("e", (0, 0, 300, 200)), _pic("f", (400, 0, 700, 200))
    g, h = _pic("g", (0, 205, 300, 405)), _pic("h", (400, 205, 700, 405))
    assert web_layout._picture_grid_rows([e, f, g, h]) is None

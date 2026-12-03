"""A diagram (framework, value chain, cycle) stays one unit on the web page: a box's label is
never split, nothing outside a box is joined onto it, and the boxes are shown group by group in
the drawing's own order (render/elements.py diagram rules, web_layout.diagram_cards)."""

from __future__ import annotations

import re

from app.render import ai_layout, elements, web_layout
from app.render.elements import Element

W, H = 960.0, 540.0
BLUE, GREEN, GREY = "#0070c0", "#00b050", "#bfbfbf"


def txt(i, text, box, **meta):
    return Element(i, "text", box, text=text, html=text, size=10.0, color="#ffffff", meta=dict(meta))


def test_a_box_with_a_short_label_is_a_node_a_panel_or_a_figure_is_not():
    fills = [((40, 170, 150, 270), GREEN),            # a box: two lines of one label
             ((30, 90, 160, 430), GREY),              # a column round boxes: a panel, not a node
             ((200, 170, 300, 270), BLUE),            # a box with a figure: a stat tile
             ((0, 0, 960, 80), "#032a55"),            # the title bar
             ((400, 170, 500, 270), "#ffffff")]       # a white fill draws nothing
    texts = [((55, 200, 140, 230), "ITC's Sustainability"), ((80, 235, 115, 250), "Vision"),
             ((50, 100, 140, 120), "Foundation"), ((210, 200, 290, 230), "Revenue 1,234 cr"),
             ((300, 30, 660, 50), "The page title"), ((410, 200, 490, 230), "White")]
    assert elements._node_boxes(fills, texts, W) == [(40, 170, 150, 270)]


def test_a_box_label_written_in_pieces_is_one_and_nothing_outside_joins_it():
    node = (40.0, 170.0, 150.0, 270.0)
    a = txt("t1", "ITC's Sustainability", (55, 200, 140, 230), bg="#92d050")
    b = txt("t2", "Vision", (80, 235, 115, 250))
    out = elements._join_node_labels([a, b], [node])
    assert [e.text for e in out] == ["ITC's Sustainability Vision"] and out[0].meta["node"] == node
    # a box's label and the loose text under the box are never one paragraph
    under = txt("t3", "Enablers", (80, 275, 115, 288))
    assert not elements._wraps(out[0], under)
    # two things side by side in one box stay two
    left, right = txt("t4", "Left", (45, 200, 90, 212)), txt("t5", "Right", (100, 200, 145, 212))
    assert len(elements._join_node_labels([left, right], [node])) == 2


def test_shapes_drawn_into_each_other_are_one_drawing_boxes_side_by_side_are_not():
    arcs = [(67, 103, 244, 291), (2, 213, 161, 409), (67, 330, 252, 524)]
    assert elements._interlocked(arcs) == [(2, 103, 252, 524)]
    grid = [(150, 110, 478, 162), (470, 110, 587, 162), (587, 110, 690, 162)]    # a shared border strip
    assert elements._interlocked(grid) == []


def _framework():
    """Two columns drawn as boxes round boxes, each with its name, and a backdrop whose edge runs
    through a box (no group)."""
    fills = [((30, 90, 160, 430), GREY), ((170, 90, 300, 430), GREY), ((0, 0, 240, 540), "#00153e")]
    boxes = [(40, 150, 150, 220), (40, 230, 150, 300), (40, 310, 150, 380),
             (180, 150, 290, 220), (180, 230, 290, 300), (180, 310, 290, 380)]
    fills += [(b, BLUE) for b in boxes]
    els = [txt("t1", "Foundation", (60, 100, 130, 115)), txt("t2", "Management", (200, 100, 270, 115))]
    for k, b in enumerate(boxes):
        els.append(txt(f"t{k + 3}", f"Box {k}", (b[0] + 10, b[1] + 20, b[2] - 10, b[1] + 35), node=b))
    return els, fills, boxes


def test_boxes_inside_columns_group_under_each_columns_name():
    els, fills, boxes = _framework()
    groups = elements._diagram_groups(els, boxes, fills, W, H)
    assert [([h.text for h in head], [i.text for i in items]) for head, items in groups] == [
        (["Foundation"], ["Box 0", "Box 1", "Box 2"]), (["Management"], ["Box 3", "Box 4", "Box 5"])]


def test_a_row_of_stages_owns_the_columns_under_it_read_column_by_column():
    heads = [(30, 110, 150, 160), (150, 110, 370, 160), (370, 110, 480, 160)]
    under = [(35, 170, 145, 230), (35, 235, 145, 295),          # stage 1: one column
             (155, 170, 255, 230), (265, 170, 365, 230), (155, 235, 255, 295),   # stage 2: two columns
             (375, 170, 475, 230)]
    nodes = heads + under
    els = [txt(f"t{k + 1}", f"N{k}", (b[0] + 5, b[1] + 10, b[2] - 5, b[1] + 25), node=b) for k, b in enumerate(nodes)]
    groups = elements._diagram_groups(els, nodes, [(b, BLUE) for b in nodes], W, H)
    assert [([h.text for h in head], [i.text for i in items]) for head, items in groups] == [
        (["N0"], ["N3", "N4"]), (["N1"], ["N5", "N7", "N6"]), (["N2"], ["N8"])]


def test_cards_of_different_heights_are_no_row_of_stages():
    # a cycle's arcs beside cards: tops nearly level, bottoms far apart — no stage row
    nodes = [(626, 96, 952, 359), (268, 99, 593, 362), (67, 103, 244, 291),
             (274, 363, 569, 532), (640, 375, 952, 528), (2, 213, 161, 409)]
    els = [txt(f"t{k + 1}", f"N{k}", (b[0] + 5, b[1] + 10, b[2] - 5, b[1] + 25), node=b) for k, b in enumerate(nodes)]
    assert elements._diagram_groups(els, nodes, [(b, BLUE) for b in nodes], W, H) == []


def test_a_scattered_diagram_is_shown_as_one_unit_group_by_group():
    els, fills, boxes = _framework()
    elements._mark_diagram(els, boxes, fills, W, H)
    els.append(txt("t9", "A note under the diagram", (30, 450, 400, 465)))
    # whatever the layout made of it: labels scattered over cards, a heading glued onto a box
    secs = [{"type": "cards", "cards": [{"title": ["t3"], "body": ["t6"], "picture": None},
                                        {"title": ["t1"], "body": [], "picture": None}]},
            {"type": "paragraph", "ids": ["t5", "t2"]},
            {"type": "list", "items": [["t4"], ["t7"], ["t8"]]},
            {"type": "paragraph", "ids": ["t9"]}]
    out = web_layout.structure(secs, els)
    assert out[0]["type"] == "cards" and out[-1] == {"type": "paragraph", "ids": ["t9"]} and len(out) == 2
    cards = out[0]["cards"]
    assert [c["title"] for c in cards] == [["t1"], ["t2"]]
    assert [c["flow"][0]["items"] for c in cards] == [[["t3"], ["t4"], ["t5"]], [["t6"], ["t7"], ["t8"]]]
    out = web_layout.checked_headings(out, els)
    assert [c["title"] for c in out[0]["cards"]] == [["t1"], ["t2"]]     # names stay the cards' titles
    html = ai_layout.render(out, els, crop_url=lambda e: f"{e.id}.webp", W=W, H=H)
    assert re.search(r"<h4[^>]*>Foundation</h4>", html)
    words = re.sub(r"<[^>]+>", " ", html).split()
    assert [w for w in words if w in {"Foundation", "Management"} or w.isdigit()] == \
        ["Foundation", "0", "1", "2", "Management", "3", "4", "5"]          # in order, each once


def test_a_diagram_label_placed_twice_by_earlier_passes_is_listed_once_and_flat():
    els, fills, boxes = _framework()
    elements._mark_diagram(els, boxes, fills, W, H)
    # a card that keeps its words both as its body and in its flow
    secs = [{"type": "cards", "cards": [{"title": ["t1"], "body": ["t3", "t4"], "picture": None,
                                         "flow": [{"type": "paragraph", "ids": ["t3", "t4"]}]}]},
            {"type": "paragraph", "ids": ["t2", "t5", "t6", "t7", "t8"]}]
    out = web_layout.structure(secs, els)
    html = ai_layout.render(out, els, crop_url=lambda e: f"{e.id}.webp", W=W, H=H)
    words = re.sub(r"<[^>]+>", " ", html).split()
    assert sorted(w for w in words if w.isdigit()) == ["0", "1", "2", "3", "4", "5"]
    assert html.count("<ul") == 2                       # one flat list a group: no box nested under another


def test_a_peer_box_label_never_rides_in_another_boxs_card():
    a, b = (268.0, 99.0, 593.0, 362.0), (274.0, 363.0, 569.0, 532.0)
    els = [Element("t1", "text", (294, 117, 572, 162), text="Embedding Sustainability", html="Embedding Sustainability",
                   size=16.0, bold=True, meta={"node": a}),
           Element("t2", "text", (316, 421, 534, 475), text="Public-Private-People Partnerships",
                   html="Public-Private-People Partnerships", size=16.0, bold=True, meta={"node": b}),
           Element("t3", "text", (300, 300, 560, 320), text="a small note", html="a small note", size=9.0, meta={"node": a}),
           Element("p1", "picture", (281, 177, 580, 344))]
    secs = [{"type": "cards", "cards": [{"title": ["t1"], "body": ["t3", "t2"], "picture": "p1"}]}]
    out = web_layout.node_cards(secs, els)
    assert [(c["title"], c["body"], c["picture"]) for c in out[0]["cards"]] == [
        (["t1"], ["t3"], "p1"), (["t2"], [], None)]
    # a smaller explanation in a box under its title's box stays the title's body
    els[1].size = 10.0
    assert web_layout.node_cards(secs, els) == secs


def test_a_row_of_overlapping_tabs_or_shapes_unlike_in_size_are_no_cycle():
    tabs = [(33, 445, 210, 479), (190, 445, 380, 479), (360, 445, 548, 479)]          # middles level
    assert elements._interlocked(tabs) == []
    mixed = [(0, 0, 400, 300), (300, 200, 500, 400), (100, 350, 150, 380)]           # not drawn alike
    assert elements._interlocked(mixed) == []


def test_a_grids_first_row_set_apart_is_no_row_of_stages():
    # four boxes of one size in a 2x2 grid, the top two apart (a gap wider than a seam)
    nodes = [(380, 90, 560, 150), (566, 90, 746, 150), (380, 156, 560, 216), (566, 156, 746, 216),
             (380, 300, 560, 360), (566, 300, 746, 360)]
    els = [txt(f"t{k + 1}", f"N{k}", (b[0] + 5, b[1] + 10, b[2] - 5, b[1] + 25), node=b) for k, b in enumerate(nodes)]
    assert elements._diagram_groups(els, nodes, [(b, BLUE) for b in nodes], W, H) == []

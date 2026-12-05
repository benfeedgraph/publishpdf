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


# ------------------------------------------------------------------ pillars, box lists, overlays

def test_a_pillar_drawn_as_a_column_with_its_body_panel_over_its_foot_is_a_tile():
    # four pillars: each one coloured column, a grey panel laid over its lower part; the name on
    # the colour, the points on the panel (no fill holds the name alone)
    els, fills = [], []
    for k, (x, colour) in enumerate(((37, "#c55a11"), (264, "#548235"), (492, "#002060"), (716, "#bf9000"))):
        fills += [((x, 77, x + 212, 511), colour), ((x + 1, 219, x + 214, 523), "#a5a5a5")]
        els.append(Element(f"t{3 * k + 1}", "text", (x + 24, 160, x + 190, 200), text=f"Pillar {k} name", html=f"Pillar {k} name", size=18, bold=True, lines=2))
        els += [Element(f"t{3 * k + j}", "text", (x + 30, 250 + 60 * j, x + 200, 290 + 60 * j), text=f"• point {k}.{j}",
                        html=f"point {k}.{j}", size=16, meta={"bullet": "#000000"}) for j in (2, 3)]
    elements._mark_tiles(els, fills)
    assert [e.meta["tile"][2] for e in els[:3]] == ["title", "body", "body"]
    assert {e.meta["tile"][0] for e in els} == {1, 2, 3, 4}
    assert all(len({e.meta["tile"][0] for e in els[3 * k:3 * k + 3]}) == 1 for k in range(4))
    # a column with nothing laid over it holding all its text is no tile (as before)
    plain = [Element("a", "text", (60, 160, 200, 200), text="Name", html="Name", size=18),
             Element("b", "text", (60, 300, 200, 340), text="text", html="text", size=16)]
    elements._mark_tiles(plain, [((37, 77, 249, 511), "#c55a11"), ((264, 77, 476, 511), "#548235")])
    assert not any("tile" in e.meta for e in plain)


def test_a_pillar_keeps_its_icon_named_by_caption_and_the_photo_over_its_points():
    # five pillars as in a strategy slide: the name on the colour; two pillars carry an icon over
    # the name, one of which took the name as its caption; each has a photo on its points panel
    els, fills, pics = [], [], {}
    for k, (x, colour) in enumerate(((10, "#002060"), (201, "#c55a11"), (392, "#548235"), (583, "#bf9000"), (774, "#333f50"))):
        fills += [((x, 76, x + 181, 510), colour), ((x, 218, x + 181, 513), "#a5a5a5")]
        name = Element(f"n{k}", "text", (x + 20, 124, x + 160, 142), text=f"PILLAR {k}", html=f"PILLAR {k}", size=14, bold=True)
        photo = Element(f"ph{k}", "picture", (x + 20, 245, x + 150, 328))
        els += [photo] + [Element(f"{c}{k}", "text", (x + 30, y0, x + 170, y1), text=f"• point {c}{k}", html=f"point {c}{k}", size=12,
                                  meta={"bullet": "#000000"}) for c, y0, y1 in (("b", 353, 384), ("c", 392, 406))]
        pics[k] = photo
        if k == 4:
            els.insert(0, Element("icon4", "picture", (x + 80, 82, x + 116, 117), meta={"caption": [name]}))
        else:
            els.append(name)
    elements._mark_tiles(els, fills)
    by = {e.id: e for e in els}
    assert all(by[f"ph{k}"].meta["tile"][2] == "picture" for k in range(5))
    assert by["icon4"].meta["tile"][0] == by["b4"].meta["tile"][0] == by["c4"].meta["tile"][0] == by["ph4"].meta["tile"][0]
    assert "tile" not in by["icon4"].meta["caption"][0].meta          # (the name stays the icon's caption)
    secs = [{"type": "paragraph", "ids": [e.id for e in els if e.kind == "text"]},
            {"type": "gallery", "items": [{"picture": e.id, "caption": []} for e in els if e.kind == "picture"]}]
    cards = web_layout.tile_cards(secs, els)[0]["cards"]
    # one card per pillar, left to right — the one named by its icon's caption last, as printed
    assert [c["title"] for c in cards] == [["n0"], ["n1"], ["n2"], ["n3"], []]
    assert cards[4]["picture"] == "icon4" and cards[4]["body"] == ["ph4", "b4", "c4"]
    assert cards[0]["picture"] == "ph0" and cards[0]["body"] == ["b0", "c0"]


def test_a_picture_is_cut_clear_of_all_the_points_of_a_box_or_none():
    node = (392.0, 221.0, 573.0, 513.0)
    pts = [Element(f"t{j}", "text", (427, y0, 530, y1), text=f"• point {j}", html=f"point {j}", size=12,
                   meta={"bullet": "#002060", "node": node}) for j, (y0, y1) in enumerate(((353, 384), (392, 406), (415, 446)))]
    assert elements._node_blocks(pts) == [(427, 353, 530, 446)]
    # the panel's picture is cut where its points start, as when they were one text
    assert elements._trim((386, 219, 574, 519), [e.bbox for e in pts] + elements._node_blocks(pts)) == (386, 219, 574, 352)


def test_the_points_of_a_list_in_one_box_stay_one_point_each():
    node = (494.0, 219.0, 704.0, 523.0)
    a = Element("t1", "text", (525, 298, 697, 333), text="• Multi-site operations", html="Multi-site operations", size=16, meta={"bullet": "#000000"})
    b = Element("t2", "text", (525, 348, 699, 402), text="• Portfolio diversification", html="Portfolio diversification", size=16, meta={"bullet": "#000000"})
    out = elements._join_node_labels([a, b], [node])
    assert [e.text for e in out] == ["• Multi-site operations", "• Portfolio diversification"]
    assert all(e.meta["node"] == node for e in out)


class _Q:
    def __init__(self, text, x0, baseline, size=10.0):
        self.text, self.x0, self.x1, self.baseline, self.size = text, x0, x0 + 6 * len(text), baseline, size


def test_words_on_a_framework_picture_read_column_by_column_each_box_whole():
    # two groups far apart, each a name over two rows of boxes; a box's label on two lines
    words = [_Q("Key", 100, 60), _Q("Positives", 100, 72), _Q("Key", 500, 60), _Q("Monitorables", 500, 72),
             _Q("Stable", 60, 120), _Q("growth", 60, 132), _Q("Strong", 160, 120), _Q("Capex", 160, 132),
             _Q("Inflation", 460, 120), _Q("Rural", 560, 120), _Q("Incomes", 560, 132),
             _Q("Credit", 60, 180), _Q("Fiscal", 460, 180), _Q("Deficit", 460, 192)]
    blocks = [(98, 50, 160, 75), (498, 50, 580, 75), (58, 110, 110, 135), (158, 110, 200, 135),
              (458, 110, 520, 135), (558, 110, 610, 135), (58, 170, 100, 183), (458, 170, 510, 195)]
    old = " ".join(q.text for q in sorted(words, key=lambda q: (round(q.baseline / 4), q.x0)))
    assert old.startswith("Key Key Positives Monitorables")                # row by row: the columns run together
    new = " ".join(q.text for q in web_layout.words_in_order(words, blocks))
    assert new == ("Key Positives Stable growth Strong Capex Credit "
                   "Key Monitorables Inflation Rural Incomes Fiscal Deficit")


def test_labelled_shapes_drawn_into_each_other_are_one_drawing_with_its_heading():
    # a chain of hexagons, staggered up and down, some drawn as fills with a label, some as
    # pictures: each runs into the next
    nodes = [(192, 170, 339, 294), (302, 233, 449, 357), (412, 172, 559, 296), (520, 234, 668, 358)]
    pics = [(78, 232, 227, 363), (188, 238, 297, 300), (660, 171, 782, 302), (149, 425, 481, 472)]
    got = elements._drawn_into(nodes, pics)
    assert got == [(78, 170, 782, 363)]                   # the bar under it stays its own
    # a framework's boxes set as pictures edge to edge, a box's label laid into the strip under
    # them; its name box set right over it is its heading
    row = [(72, 167, 187, 243), (188, 167, 306, 246), (3, 244, 451, 274)]
    labels = [(8, 245, 118, 316), (129, 245, 239, 316), (247, 245, 357, 316)]
    head = (122, 78, 250, 143)
    assert elements._drawn_into(labels, row + [head]) == [(3, 78, 451, 316)]


def test_tiles_set_edge_to_edge_or_a_row_of_chevrons_are_no_drawing():
    grid = [(x, y, x + 100, y + 60) for x in (0, 101, 202) for y in (100, 161)]
    assert elements._drawn_into(grid, []) == []
    chevrons = [(x, 100, x + 120, 160) for x in (0, 100, 200, 300, 400)]   # overlapping, one level
    assert elements._drawn_into(chevrons, []) == []


def test_words_on_a_cycle_read_round_it_clockwise_from_the_first_block_hub_first():
    # a heading over four quadrants round a middle
    words = [_Q("Smart", 200, 40), _Q("Continuous", 100, 120), _Q("Superior", 300, 120),
             _Q("Enhanced", 100, 260), _Q("Impactful", 300, 260)]
    blocks = [(198, 30, 240, 45), (98, 110, 170, 125), (298, 110, 350, 125), (98, 250, 150, 265), (298, 250, 355, 265)]
    got = " ".join(q.text for q in web_layout.words_in_order(words, blocks))
    assert got == "Smart Continuous Superior Impactful Enhanced"
    # a wheel round a hub: the hub, then round from the top
    hub = [_Q("FOODS", 300, 300, 28)] + [_Q(t, 300 + 150 * dx, 300 + 150 * dy) for t, dx, dy in
                                         (("Left", -1, 0), ("Top", 0, -1), ("Bottom", 0, 1), ("Right", 1, 0))]
    blocks = [(q.x0 - 2, q.baseline - q.size - 2, q.x1 + 2, q.baseline + 3) for q in hub]
    assert " ".join(q.text for q in web_layout.words_in_order(hub, blocks)) == "FOODS Top Right Bottom Left"
    # a grid of three columns is no ring: read as xy_cut reads it
    grid = [_Q(f"c{r}{c}", 100 + 150 * c, 100 + 80 * r) for r in range(2) for c in range(3)]
    blocks = [(q.x0 - 2, q.baseline - 12, q.x1 + 2, q.baseline + 3) for q in grid]
    assert web_layout._ring([Element(str(k), "text", b, size=10) for k, b in enumerate(blocks)]) is None


def test_boxes_laid_like_bricks_are_one_drawing_a_grid_and_a_corner_touch_are_not():
    # a framework's pyramid: two boxes over the joins of three, each box with its label
    top = [(72, 167, 190, 246), (188, 167, 306, 246)]
    bottom = [(3, 244, 122, 323), (125, 244, 243, 323), (243, 244, 361, 323)]
    words = [((96, 195, 166, 215), "Stable growth outlook"), ((212, 195, 282, 215), "Improved Credit Growth"),
             ((28, 272, 98, 292), "Resilient Demand"), ((149, 272, 219, 292), "Strategic Reserves"),
             ((267, 272, 337, 292), "Strong Balance Sheets")]
    assert elements._drawn_into([], top + bottom, words) == [(3, 167, 361, 323)]
    assert elements._drawn_into([], top + bottom) == []                   # boxes with no labels: no drawing
    # rows of cells sharing whole edges (a grid), or a tile touching the next row by its corner
    grid = [(x, y, x + 110, y + 70) for x in (0, 110, 220) for y in (100, 170)]
    assert elements._drawn_into(grid, []) == []
    rows = [(579, 118, 652, 184), (575, 244, 659, 309), (579, 181, 652, 246), (579, 307, 652, 372)]
    boxes = [(652, 182, 891, 239), (652, 244, 891, 303), (652, 308, 890, 366)]
    assert elements._drawn_into(boxes, rows) == []


def test_a_chart_on_a_picture_keeps_its_words_row_by_row():
    words = [_Q("12844", 100, 100), _Q("10512", 200, 120), _Q("8122", 300, 140),
             _Q("2018", 100, 200), _Q("2019", 200, 200), _Q("2020", 300, 200)]
    blocks = [(q.x0 - 2, q.baseline - 12, q.x1 + 2, q.baseline + 3) for q in words]
    assert [q.text for q in web_layout.words_in_order(words, blocks)] == ["12844", "10512", "8122", "2018", "2019", "2020"]


def test_a_box_scattered_by_the_layout_is_gathered_its_pictures_never_dropped():
    box = (179.0, 88.0, 913.0, 255.0)
    pts = [Element(f"t{k}", "text", (200, 100 + 30 * k, 800, 120 + 30 * k), text=f"• point {k}", html=f"point {k}",
                   size=12, meta={"bullet": "#000000", "in_box": box}) for k in (1, 2, 3)]
    logos = [Element("p1", "picture", (10, 60, 130, 170)), Element("p2", "picture", (10, 200, 130, 270))]
    secs = [{"type": "media", "picture": "p1", "body": [{"type": "list", "items": [["t1"], ["t2"]]}]},
            {"type": "media", "picture": "p2", "body": [{"type": "paragraph", "ids": ["t3"]}]}]
    out = web_layout.box_units(secs, [logos[0], pts[0], pts[1], logos[1], pts[2]])
    # the logos stay; the box's card stands where the page reads it (after the first logo, before the next)
    assert [s.get("picture") for s in out] == ["p1", None, "p2"]
    assert out[1] == {"type": "cards", "cards": [{"title": [], "body": ["t1", "t2", "t3"], "picture": None}]}
    # a box of a table's figures is no box of points
    nums = [Element(f"n{k}", "text", (300, 100 + 20 * k, 360, 115 + 20 * k), text=f"– {k}0.5{k}", html="x", size=9,
                    meta={"in_box": box}) for k in (1, 2, 3)]
    secs = [{"type": "paragraph", "ids": ["n1", "p1"]}, {"type": "paragraph", "ids": ["n2", "n3"]}]
    assert web_layout.box_units(secs, nums + logos) == secs


def test_a_wheel_segment_whose_words_hold_a_figure_still_closes_the_wheel():
    # (kotak p24: 'Strong Farm Linkage in 22 States' is no node — it holds a figure — but it is
    # drawn as large as the other four segments; without it the wheel is open and never joined)
    strong, multi = (11, 150, 145, 273), (153, 150, 287, 273)
    geo, crop, attr = (-1, 260, 101, 419), (197, 260, 299, 419), (69, 368, 231, 453)
    nodes = [geo, attr, multi, crop]
    assert elements._interlocked(nodes) == []
    fills = [(f, "#3e8e99") for f in [strong, *nodes]] + [((236, 171, 508, 471), "#d9d9d9")]
    texts = [((48, 189, 117, 221), ""), ((178, 189, 253, 238), ""), ((10, 308, 79, 323), ""),
             ((214, 298, 284, 330), ""), ((90, 395, 210, 427), "")]
    like = elements._like_nodes(fills, nodes, texts)
    assert like == [strong]
    segs: list = []
    assert elements._interlocked(nodes, like, segs) == [(-1, 150, 299, 453)]
    assert sorted(segs) == sorted([strong, *nodes])
    # a shape as large as a node but holding no words is no segment
    assert elements._like_nodes(fills, nodes, texts[1:]) == []


def test_a_wheel_segment_label_written_as_several_lines_is_one_label_so_the_wheel_reads_round():
    seg = (153, 150, 287, 273)
    a = txt("l1", "Multi", (202, 189, 229, 204))
    b = txt("l2", "Modal Transportation", (178, 206, 253, 238))
    out = elements._join_node_labels([a, b], [seg])
    assert [e.text for e in out] == ["Multi Modal Transportation"]


def test_a_model_drawn_round_a_disc_with_its_hub_box_and_photos_on_the_rim_is_one_drawing():
    # (acquisition p8: a grey disc, the hub box at its middle, five photos set on its rim)
    disc, hub = (232, 95, 731, 465), (365, 292, 598, 343)
    top, left, right = (334, 68, 626, 209), (90, 228, 317, 378), (621, 228, 906, 378)
    bottom, under = (413, 414, 553, 481), (365, 482, 594, 519)          # logos on the rim, their label bar
    pics = [top, left, right, bottom, under, (700, 20, 760, 60)]
    assert elements._round_models([disc], [hub], pics) == [(90, 68, 906, 519)]
    # no hub box at the disc's middle: a photo laid over a panel's edge is no model
    assert elements._round_models([disc], [(240, 100, 300, 130)], pics) == []
    # pictures on one side of it only: no model
    assert elements._round_models([disc], [hub], [left, (100, 100, 240, 200), (90, 400, 300, 470)]) == []


def test_words_over_an_image_only_chart_region_are_read_block_by_block_a_charts_own_words_row_by_row():
    from types import SimpleNamespace as NS
    from app.render import site
    own = (0, 0, 400, 300)
    photo = (0, 0, 200, 150)                                  # an image the extractor kept as a chart, no words on it
    words = [NS(x0=10, x1=60, baseline=200, size=10), NS(x0=210, x1=260, baseline=40, size=10)]
    lab = [txt("l1", "Fibre chain", (10, 190, 60, 202)), txt("l2", "HPRB", (210, 30, 260, 42))]
    blocks = [lb.bbox for lb in lab]
    assert site.read_by_blocks(own, lab, blocks, words, [photo])
    chart = (200, 0, 400, 150)                                # a chart with a word of the picture on it
    assert not site.read_by_blocks(own, lab, blocks, words, [chart])

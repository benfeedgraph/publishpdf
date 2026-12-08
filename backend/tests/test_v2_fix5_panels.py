"""Fix round 5, panels: a panel's photos that the labels set aside as decoration are never lost (an empty
heading's grid of photos is cut as printed under it; a grid shown in part takes them back); a KPI tile's
stray line is shown by the panel it is printed on, and a panel's closing notes stay text."""

from __future__ import annotations

from app.render import cutouts, site_v2

P = cutouts.Piece


def _doc(blocks: list[dict], page=(960.0, 540.0), hf=()) -> dict:
    return {"pages": [{"page": 1, "width": page[0], "height": page[1], "header_footer_ids": list(hf)}],
            "sections": [{"id": "s1", "heading_ids": ["p1-t1"], "blocks": blocks}], "figures": {}}


def _blk(bid, typ, ids, **kw):
    return {"id": bid, "type": typ, "ids": ids, "source": {"page": 1, "bbox": [0, 0, 1, 1]}, **kw}


def _pic(pid, box, f=None):
    return P(pid, "image", box, {"xref": 1, "file": f or f"images/{pid}.png"})


def _txt(pid, box, text):
    return P(pid, "text", box, {"text": text})


def _panels():
    """Four panels side by side, each under its heading: the first two photos stacked (and their
    reflections under them) per panel."""
    pieces = [_txt("p1-t1", (10, 27, 338, 49), "Creating Communications")]
    for k in range(3):
        x = 20 + 300 * k
        pieces += [_txt(f"p1-t{k + 2}", (x + 20, 110, x + 200, 135), f"Panel {'ABC'[k]}"),
                   _pic(f"p1-i{4 * k + 1}", (x + 20, 196, x + 190, 394)), _pic(f"p1-i{4 * k + 2}", (x + 20, 393, x + 190, 540)),
                   _pic(f"p1-i{4 * k + 3}", (x, 325, x + 212, 469)), _pic(f"p1-i{4 * k + 4}", (x, 468, x + 212, 540))]
    return pieces


def test_an_empty_headings_photos_left_in_decoration_are_cut_as_printed_under_it():
    """Panel B's heading is read with nothing after it, its four photos set aside as the page's
    decoration: they are one cut read right after the heading (none lost); panel A, labelled, is as it was."""
    pieces = _panels()
    blocks = [_blk("s1b1", "heading", ["p1-t2"], level=2),
              _blk("s1b2", "image", ["p1-i1", "p1-i2"], image_kind="photo"),
              _blk("s1b3", "image", ["p1-i3", "p1-i4"], image_kind="photo"),
              _blk("s1b4", "heading", ["p1-t3"], level=2),
              _blk("s1b5", "heading", ["p1-t4"], level=2),
              _blk("s1b6", "image", ["p1-i9", "p1-i10", "p1-i11", "p1-i12"], image_kind="photo")]
    doc = _doc(blocks)
    units: dict = {}
    site_v2.plan_collages(doc, {1: pieces}, units, set())
    got = [b["id"] for b in doc["sections"][0]["blocks"]]
    assert got == ["s1b1", "s1b2", "s1b3", "s1b4", "s1b4o", "s1b5", "s1b6"]
    new = doc["sections"][0]["blocks"][4]
    assert new["type"] == "image" and sorted(new["ids"]) == ["p1-i5", "p1-i6", "p1-i7", "p1-i8"]
    assert {p.id for p in units["s1b4o"]["own"]} >= {"p1-i5", "p1-i6", "p1-i7", "p1-i8"}
    # (panel A is a grid of two picture blocks: one cut, as before; panel C, one block holding all, stays)
    assert "s1b2" in units and blocks[2].get("taken_into") == "s1b2" and "s1b6" not in units


def test_a_grid_shown_in_part_takes_back_its_photos_left_in_decoration():
    """Panel C's block shows two of its four photos; the other two were set aside: the panel is one cut
    led by that block, every photo in it."""
    pieces = _panels()
    blocks = [_blk("s1b1", "heading", ["p1-t4"], level=2), _blk("s1b2", "image", ["p1-i9", "p1-i10"], image_kind="photo")]
    doc = _doc(blocks)
    units: dict = {}
    site_v2.plan_collages(doc, {1: [p for p in pieces if not p.id.startswith(("p1-i1", "p1-i2", "p1-i3", "p1-i4", "p1-i5",
                                                                                   "p1-i6", "p1-i7", "p1-i8"))
                                    or p.id in ("p1-i10", "p1-i11", "p1-i12")]}, units, set())
    assert list(units) == ["s1b2"]
    assert {p.id for p in units["s1b2"]["own"]} >= {"p1-i9", "p1-i10", "p1-i11", "p1-i12"}
    assert [b["id"] for b in doc["sections"][0]["blocks"]] == ["s1b1", "s1b2"]


def test_photos_in_decoration_under_no_heading_a_corner_logo_or_under_words_stay_as_they_are():
    """No heading over the grid: nothing to read them after — left as they are. A picture printed on
    page after page (a corner logo the labels set aside) is never a lost photo; nor is a photo with
    words printed on it (a backdrop)."""
    pics = [_pic(f"p1-i{k}", (40 + 300 * k, 200, 330 + 300 * k, 400)) for k in range(3)]
    doc = _doc([_blk("s1b1", "paragraph", ["p1-t2"], role="paragraph")])
    units: dict = {}
    site_v2.plan_collages(doc, {1: [_txt("p1-t2", (40, 450, 400, 470), "Our year in pictures.")] + pics}, units, set())
    assert units == {} and len(doc["sections"][0]["blocks"]) == 1
    # a grid under a heading, but one of its pictures is printed on every page and one carries words
    pp = {1: [_txt("p1-t2", (40, 120, 300, 140), "Highlights")] + pics[:1]
          + [_pic("p1-i1", pics[1].bbox, "images/corner.png"), pics[2], _txt("p1-t3", (660, 280, 900, 300), "A caption on it")]}
    for m in (2, 3):
        pp[m] = [_pic(f"p{m}-i1", (0, 0, 50, 50), "images/corner.png")]
    doc = _doc([_blk("s1b1", "heading", ["p1-t2"], level=2), _blk("s1b2", "paragraph", ["p1-t3"], role="caption")])
    units = {}
    site_v2.plan_collages(doc, pp, units, set())
    assert units == {} and len(doc["sections"][0]["blocks"]) == 2


def test_photos_left_in_decoration_inside_a_charts_area_are_the_charts_cut_not_a_panel():
    """A slide's second chart drawn as pictures the labels set aside (its bars, its legend), under the
    page's subtitle, lying in the area of the chart block that holds its words: the chart's cut shows
    them as printed; no panel of their own is made under the subtitle."""
    pieces = [_txt("p1-t2", (8, 22, 654, 46), "Global Growth"), _txt("p1-t3", (704, 26, 894, 46), "India Resilient"),
              _pic("p1-i3", (11, 114, 525, 330)), _txt("p1-t11", (839, 346, 861, 358), "FY27"),
              _pic("p1-i6", (571, 132, 718, 322)), _pic("p1-i2", (720, 140, 941, 322)), _pic("p1-i9", (784, 325, 908, 344)),
              _pic("p1-i7", (614, 323, 717, 346)), _pic("p1-i8", (564, 323, 612, 343))]
    blocks = [_blk("s1b1", "heading", ["p1-t3"], level=2),
              _blk("s1b2", "chart", ["p1-i3", "p1-t11"], chart_kind="bar_grouped")]
    doc = _doc(blocks)
    units: dict = {}
    site_v2.plan_collages(doc, {1: pieces}, units, set())
    assert units == {} and [b["id"] for b in doc["sections"][0]["blocks"]] == ["s1b1", "s1b2"]


def _words(pid, box, n):
    return _txt(pid, box, " ".join(["word"] * n))


def test_tiles_with_a_stray_badge_across_the_spread_and_notes_under_the_other_panel_are_cut_per_panel():
    """Left panel: two tiles, the first given a badge printed on the right panel (across the spread);
    right panel: two tiles, its legend and a long footnote under them, on its ground's box. Each panel is
    one cut; the stray badge is the right panel's (shown in its cut, never stretching the left one), and
    the footnote read after the right panel's tiles stays text, out of the cut."""
    lft = P("p1-d3", "drawing", (40, 294, 544, 569), {"fill": "#efe5e8"})
    rgt = P("p1-d1", "drawing", (646, 294, 1151, 794), {"fill": "#efe5e8"})
    pieces = [lft, rgt, _txt("p1-t1", (40, 75, 404, 109), "Ambitions")]
    a1 = [_txt("p1-t10", (50, 304, 150, 314), "Energy from Renewables"), _txt("p1-t11", (51, 337, 86, 346), "Achieved"),
          _txt("p1-t12", (100, 356, 132, 373), "50%"), _txt("p1-t13", (100, 374, 152, 383), "of Total Energy"),
          _txt("p1-t14", (100, 414, 127, 430), "51%")]
    stray = _txt("p1-t15", (657, 364, 693, 373), "Achieved")
    a2 = [_txt("p1-t20", (222, 304, 324, 314), "Reduction in Emissions"), _txt("p1-t21", (273, 356, 304, 373), "50%"),
          _txt("p1-t22", (273, 374, 344, 383), "reduction"), _txt("p1-t23", (273, 416, 296, 429), "53%")]
    b1 = [_txt("p1-t30", (657, 304, 789, 314), "Rainwater Harvesting"), _txt("p1-t31", (706, 380, 726, 397), "5X"),
          _txt("p1-t32", (706, 398, 769, 407), "Ratio"), _txt("p1-t33", (706, 453, 726, 470), "6X")]
    b2 = [_txt("p1-t40", (828, 304, 931, 314), "Water Consumption"), _txt("p1-t41", (880, 380, 911, 397), "40%"),
          _txt("p1-t42", (880, 398, 923, 407), "Reduction"), _txt("p1-t43", (880, 442, 902, 454), "42%")]
    legend = _words("p1-t50", (646, 695, 810, 743), 21)
    foot = _words("p1-t51", (646, 750, 810, 805), 44)
    pieces += a1 + [stray] + a2 + b1 + b2 + [legend, foot]
    tiles = lambda bid, ps: _blk(bid, "kpi_tiles", [p.id for p in ps], tiles=[{"value": [], "label": []}])  # noqa: E731
    para = lambda bid, p, n: _blk(bid, "paragraph", [p.id], role="paragraph", runs=[{"t": " ".join(["word"] * n)}])  # noqa: E731
    blocks = [tiles("s1b1", a1 + [stray]), tiles("s1b2", a2), tiles("s1b3", b1), tiles("s1b4", b2),
              para("s1b5", legend, 21), para("s1b6", foot, 44)]
    units: dict = {}
    site_v2.plan_panels(_doc(blocks, page=(1190.55, 841.89)), {1: pieces}, units, set())
    assert sorted(units) == ["s1b1", "s1b3"]
    assert [b.get("taken_into") for b in blocks] == [None, "s1b1", None, "s1b3", "s1b3", None]
    left, right = units["s1b1"], units["s1b3"]
    assert "p1-t15" not in {p.id for p in left["own"]} and max(p.bbox[2] for p in left["own"]) <= 544
    assert "p1-t15" not in right["content"] and "p1-t51" in right["content"]

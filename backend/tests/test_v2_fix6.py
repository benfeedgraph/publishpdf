"""fix6 (round 8): panel headings centred on their own banners."""

from app.v2 import label as lb


def _t(n, k, text, box, size=16):
    return {"id": f"p{n}-t{k}", "text": text, "bbox": box, "size": size, "bold": False, "italic": False,
            "colour": "#000000", "font": "F"}


def _im(n, k, box):
    return {"id": f"p{n}-i{k}", "bbox": box, "xref": k, "pixels": [9, 9], "format": "png", "name": f"{k}.png"}


def _banner_page(banners: bool = True) -> dict:
    # three framed panels side by side, each heading centred on a banner picture of its own; a dark
    # ground painted under the first panel and part of the second (covered by the page's white ground)
    # leaves no clear gutter between the first two panels; the second panel's left photo starts well
    # left of its heading
    n = 11
    text = [_t(n, 2, "Consumer Intimacy", [14, 31, 204, 55], 24), _t(n, 11, "Indulgence", [135, 91, 216, 109], 18),
            _t(n, 12, "Skin Care", [471, 91, 540, 109], 18), _t(n, 17, "Interactive Education", [732, 89, 889, 107], 18),
            _t(n, 7, "Fabelle", [75, 272, 122, 288]), _t(n, 3, "Sunfeast Dark Fantasy", [22, 477, 168, 493]),
            _t(n, 13, "Charmis", [486, 259, 540, 275]), _t(n, 15, "Dermafique", [469, 484, 548, 500]),
            _t(n, 16, "Bio Cellulose Face Masks", [438, 503, 578, 517], 14),
            _t(n, 18, "Classmate Interaktiv", [746, 465, 881, 481])]
    images = [_im(n, 6, [20, 141, 171, 249]), _im(n, 10, [403, 112, 623, 266]), _im(n, 12, [517, 325, 653, 474]),
              _im(n, 13, [367, 322, 503, 472]), _im(n, 16, [689, 156, 938, 404])]
    if banners:
        images += [_im(n, 9, [67, 81, 284, 125]), _im(n, 11, [397, 81, 614, 125]), _im(n, 14, [702, 79, 919, 124])]
    d = lambda k, box, fill, stroke=None: {"id": f"p{n}-d{k}", "bbox": box, "fill": fill, "stroke": stroke, "paths": 1}  # noqa: E731
    drawings = [d(1, [0, 0, 960, 540], "#ffffff"), d(3, [0, 0, 399, 540], "#00153e"), d(4, [0, 76, 960, 540], "#fdfdfd"),
                d(6, [8, 96, 342, 524], None, "#385d8a"), d(7, [353, 96, 664, 524], None, "#385d8a"),
                d(9, [671, 96, 952, 524], None, "#385d8a")]
    return {"page": n, "width": 960, "height": 540, "text": text, "images": images, "drawings": drawings}


def _blocks(banners: bool = True) -> list[dict]:
    b = lambda typ, ids, **kw: {"type": typ, "ids": [f"p11-{i}" for i in ids], **kw}  # noqa: E731
    return [b("heading", ["t2"], level=1), b("heading", ["t11"], level=2),
            b("image", ["i6"], caption_ids=["p11-t7"]), b("paragraph", ["t3"]),
            b("heading", ["t12"], level=2), b("image", ["i10"], caption_ids=["p11-t13"]),
            b("image", ["i12", "i13"], caption_ids=["p11-t15", "p11-t16"]),      # (the model's: both masks, Skin Care's)
            b("heading", ["t17"], level=2), b("image", ["i16"], caption_ids=["p11-t18"]),
            b("decoration", ["d1", "d3", "d4", "d6", "d7", "d9"] + (["i9", "i11", "i14"] if banners else []))]


def test_a_heading_centred_on_its_banner_owns_its_panel_from_the_banners_edge():
    page, blocks = _banner_page(), _blocks()
    labelled = {"page": 11, "title_ids": ["p11-t2"], "blocks": [dict(x) for x in blocks]}
    _heads, _hbox, home = lb._heading_homes(page, labelled)
    skin = labelled["blocks"][4]
    assert home([367, 322, 503, 472]) is skin                       # (the left mask photo: Skin Care's, not Indulgence's)
    assert home([20, 141, 171, 249]) is labelled["blocks"][1]       # (Indulgence's photos from its banner's edge)
    assert lb.blocks_in_their_regions(page, labelled) == 0          # (the model's block stays whole under Skin Care)
    assert [x["ids"] for x in labelled["blocks"]] == [x["ids"] for x in blocks]


def test_headings_with_no_banner_keep_their_columns_from_their_own_left_edges():
    page, blocks = _banner_page(banners=False), _blocks(banners=False)
    labelled = {"page": 11, "title_ids": ["p11-t2"], "blocks": [dict(x) for x in blocks]}
    heads, hbox, _home = lb._heading_homes(page, labelled)
    spans = lb._own_spans(page, heads, hbox)
    assert all(spans[id(h)] == (hbox[id(h)].x0, hbox[id(h)].x1) for h in heads)


def test_a_heading_set_at_the_left_of_its_banner_keeps_its_own_span():
    # a left-aligned heading on a bar as wide as its column: not centred on it, so its own box counts
    page = {"page": 3, "width": 600, "height": 800, "drawings": [
                {"id": "p3-d1", "bbox": [30, 95, 290, 125], "fill": "#203060", "stroke": None, "paths": 1}],
            "images": [], "text": [_t(3, 1, "Water", [40, 100, 100, 118]), _t(3, 2, "Energy", [320, 100, 390, 118])]}
    heads = [{"type": "heading", "level": 2, "ids": ["p3-t1"]}, {"type": "heading", "level": 2, "ids": ["p3-t2"]}]
    hbox = {id(h): lb._union([lb._boxes(page)[i] for i in h["ids"]]) for h in heads}
    spans = lb._own_spans(page, heads, hbox)
    assert spans[id(heads[0])] == (40, 100)


def test_a_removed_legend_mark_flush_with_the_tiles_ground_goes_whole():
    # sust p25: the legend's marks (a circle with an arrow in it, a ring in a ring) are removed from the
    # tiles' cut; the tiles' ground starts at the marks' own left edge, so the mark's box widened by half
    # a point reached past it: the ground counted as a shape lying among the mark and kept its inner paths
    from app.render import cutouts
    P = cutouts.Piece
    ground = P("p25-d1", "drawing", (646.3, 360.89, 1150.87, 794.5), {"fill": "#efe5e8"})
    tiles = P("p25-d2", "drawing", (646.4, 293.58, 1150.87, 684.88), {"fill": "#9c416f"})
    mark = P("p25-d11", "drawing", (646.3, 695.0, 654.3, 703.0), {"fill": "#e6e7e8", "paths": 2})
    ring = P("p25-d13", "drawing", (646.23, 708.63, 654.4, 717.42), {"fill": "#9c416f", "paths": 3})
    clip = (644.3, 291.58, 1152.87, 796.5)
    drop = cutouts.shape_dropper([ground, tiles], [mark, ring], clip)
    ox, oy = clip[0], clip[1]
    at = lambda b: (b[0] - ox, b[1] - oy, b[2] - ox, b[3] - oy)  # noqa: E731
    assert drop(at((648.27, 696.93, 652.33, 701.07)))           # (the arrow inside the circle)
    assert drop(at((648.13, 710.46, 652.51, 714.84)))           # (the inner ring)
    assert not drop(at((700.0, 400.0, 800.0, 500.0)))           # (a path of the ground's own stays)
    # (a one-path shape flush with the ground owns nothing inside it: what lies there may be the ground's)
    dot = P("p25-d12", "drawing", (646.3, 720.0, 654.3, 728.0), {"fill": "#e6e7e8", "paths": 1})
    assert not cutouts.shape_dropper([ground, tiles], [dot], clip)(at((648.3, 722.0, 652.3, 726.0)))


def test_a_diagrams_panel_behind_the_page_title_does_not_stretch_its_cut():
    # sust p28: the labels gave the org chart the left page's pink panel (from the page's top, behind
    # the running line, the "Governance" heading and the page title) and a sparkle printed off the
    # panel at the page's edge: the cut is the chart's own area, the panel its backdrop there
    from app.render import cutouts, site_v2
    P = cutouts.Piece
    on_page = {p.id: p for p in [
        P("p28-t166", "text", (44, 34, 170, 44)), P("p28-t5", "text", (40, 76, 128, 94)),
        P("p28-t1", "text", (182, 142, 401, 167)), P("p28-t128", "text", (226, 196, 365, 214)),
        P("p28-t147", "text", (63, 311, 106, 324)), P("p28-t140", "text", (423, 401, 472, 414)),
        P("p28-d1", "drawing", (28, 0, 562, 647), {"fill": "#efe5e8"}),
        P("p28-d4", "drawing", (43, 240, 550, 620), {"fill": "#ffffff"}),
        P("p28-d5", "drawing", (205, 190, 386, 221), {"fill": "#00a361"}),
        P("p28-d7", "drawing", (0, 165, 38, 184), {"fill": "#9c416f"})]}
    b = {"id": "s17b514", "type": "diagram", "ids": ["p28-t128", "p28-t147", "p28-t140", "p28-d1", "p28-d4", "p28-d5", "p28-d7"]}
    own = [on_page[i] for i in b["ids"]]
    kept = site_v2._off_grounds(own, (0.0, 165.32, 550.25, 620.0), b, on_page, ["p28-t1"])
    assert sorted(p.id for p in kept) == ["p28-d4", "p28-d5", "p28-t128", "p28-t140", "p28-t147"]
    assert cutouts.area_of(kept, (0, 0, 1190.55, 841.89))[1] > 180          # (the cut starts at the chart)
    # (a stroked frame round the page's heading and the diagram, no fill, is its look, never a ground)
    frame = P("p28-d9", "drawing", (28, 0, 562, 647), {"fill": None, "stroke": "#45559c"})
    on3 = {**on_page, "p28-d9": frame}
    b3 = dict(b, ids=[i for i in b["ids"] if i != "p28-d1"] + ["p28-d9"])
    assert "p28-d9" in [p.id for p in site_v2._off_grounds([on3[i] for i in b3["ids"]], (0.0, 165.32, 550.25, 620.0), b3, on3, ["p28-t1"])]
    # (a panel behind other blocks' words but not the page's title — a paragraph, a heading set in the
    # same composition — stays the unit's; so does one whose title the unit's area takes in: a slide cut whole)
    assert site_v2._off_grounds(own, (0.0, 165.32, 550.25, 620.0), b, on_page, []) == own
    assert site_v2._off_grounds(own, (0.0, 0.0, 560.0, 640.0), b, on_page, ["p28-t1"]) == own
    # (a frame round the diagram's own words only is its look: kept)
    b2 = dict(b, ids=["p28-t128", "p28-t147", "p28-t140", "p28-d4", "p28-d5"])
    own2 = [on_page[i] for i in b2["ids"]]
    assert site_v2._off_grounds(own2, (40.0, 188.0, 552.0, 622.0), b2, on_page, ["p28-t1"]) == own2


def _bp(n: int, above: list[str], title: str, below: list[str], title_y: float) -> tuple[dict, dict]:
    # a report page: lines printed above its title (read before it), the title, the lines under it
    pieces, blocks, k = [], [], 0
    y = 60.0
    for line in above:
        k += 1
        pieces.append({"id": f"p{n}-t{k}", "text": line, "bbox": [50, y, 50 + 5 * len(line), y + 12], "size": 10})
        blocks.append({"type": "paragraph", "ids": [f"p{n}-t{k}"]})
        y += 20
    k += 1
    tid = f"p{n}-t{k}"
    pieces.append({"id": tid, "text": title, "bbox": [50, title_y, 50 + 9 * len(title), title_y + 20], "size": 18, "bold": True})
    blocks.append({"type": "heading", "level": 1, "ids": [tid]})
    y = title_y + 40
    for line in below:
        k += 1
        pieces.append({"id": f"p{n}-t{k}", "text": line, "bbox": [50, y, 50 + 5 * len(line), y + 12], "size": 10})
        blocks.append({"type": "paragraph", "ids": [f"p{n}-t{k}"]})
        y += 20
    return ({"page": n, "width": 600, "height": 800, "pieces": pieces},
            {"page": n, "page_title": title, "title_ids": [tid], "blocks": blocks})


META = {"company": "Demo", "currency": "INR", "reporting_unit": "crore"}


def test_what_a_page_prints_above_its_new_title_ends_the_section_before():
    # BRSR p4: the end of Principle 3 (an item and its answer) is printed above "Principle 4"
    from app.v2.assemble import assemble
    from app.v2.verify import verify
    pages = [_bp(3, [], "Principle 3", ["Businesses should respect the well-being of employees."], 40),
             _bp(4, ["6. Provide details of any corrective actions taken.", "ITC conducts periodic audit of its partners."],
                 "Principle 4", ["Businesses should respect the interests of all stakeholders."], 300)]
    pieces, labels = [p for p, _ in pages], [lb for _, lb in pages]
    doc = assemble(pieces, labels, META)
    assert [(s["heading_text"], s["pages"]) for s in doc["sections"]] == [("Principle 3", [3, 4]), ("Principle 4", [4])]
    first = [i for b in doc["sections"][0]["blocks"] for i in b.get("ids") or []]
    assert "p4-t1" in first and "p4-t2" in first
    assert {p["page"]: p["join"] for p in doc["pages"]}[4] == "split"
    rep = verify(doc, pieces, labels)
    own = next(c for c in rep["checks"] if c["key"] == "own_title")
    assert own["pass"], own


def test_a_single_line_over_a_new_title_stays_with_it():
    # a kicker (one line over the title) is no end of the section before
    from app.v2.assemble import assemble
    pages = [_bp(3, [], "Principle 3", ["Businesses should respect the well-being of employees."], 40),
             _bp(4, ["Section B"], "Principle 4", ["Businesses should respect the interests of all stakeholders."], 90)]
    doc = assemble([p for p, _ in pages], [lb for _, lb in pages], META)
    assert [(s["heading_text"], s["pages"]) for s in doc["sections"]] == [("Principle 3", [3]), ("Principle 4", [4])]


def test_a_passage_the_page_opens_with_its_own_heading_stays_with_its_title():
    # FY26 standalone p7: a heading and its paragraph at the page's top, over the notes' first policy, open
    # the notes (the company's information): they stay with the page's own section, not the statement before
    from app.v2.assemble import assemble
    pages = [_bp(6, [], "Statement of Cash Flows", ["Net cash from operating activities."], 40),
             _bp(7, ["Company Information", "ITC Limited is a public limited company incorporated in India."],
                 "Material Accounting Policies", ["Statement of compliance with the standards."], 300)]
    pages[1][1]["blocks"][0] = {"type": "heading", "level": 2, "ids": ["p7-t1"]}
    doc = assemble([p for p, _ in pages], [lb for _, lb in pages], META)
    assert [(s["heading_text"], s["pages"]) for s in doc["sections"]] == [
        ("Statement of Cash Flows", [6]), ("Material Accounting Policies", [7])]


def test_a_line_larger_than_the_title_over_it_opens_a_part_of_its_own():
    # BRSR p19: the end of Principle 6, then "Principle 7" (18 pt) over the subtitle the page is labelled by
    # (14 pt): what is printed above that title stays with it, not with the section before
    from app.v2.assemble import assemble
    pages = [_bp(18, [], "Principle 6", ["Businesses should respect and protect the environment."], 40),
             _bp(19, ["7. Percentage of value chain partners assessed.", "Principle 7"],
                 "Essential Indicators", ["1 a. Number of affiliations with trade chambers."], 300)]
    for p in pages[1][0]["pieces"]:
        if p["text"] == "Principle 7":
            p["size"] = 18
        elif p["text"] == "Essential Indicators":
            p["size"] = 14
    doc = assemble([p for p, _ in pages], [lb for _, lb in pages], META)
    assert [(s["heading_text"], s["pages"]) for s in doc["sections"]] == [
        ("Principle 6", [18]), ("Essential Indicators", [19])]


def test_a_numbered_item_over_a_new_title_goes_with_the_items_before_it():
    # BRSR p22: item 3 (its heading and answer) printed above the page's labelled title, after item 2 on the
    # page before: the passage opens with a heading, but it is the next numbered item of that page's list
    from app.v2.assemble import assemble
    pages = [_bp(21, [], "Principle 8", ["2. Describe the mechanisms to receive grievances.", "ITC has a policy."], 40),
             _bp(22, ["3. Do you have a preferential procurement policy?", "ITC procures from farmers."],
                 "Intellectual Property", ["The benefits derived from traditional knowledge."], 300)]
    pages[1][1]["blocks"][0] = {"type": "heading", "level": 2, "ids": ["p22-t1"]}
    doc = assemble([p for p, _ in pages], [lb for _, lb in pages], META)
    assert [(s["heading_text"], s["pages"]) for s in doc["sections"]] == [
        ("Principle 8", [21, 22]), ("Intellectual Property", [22])]
    # (the same heading not next in the page before's numbering — a "5." after its "2." — stays)
    pages[1][0]["pieces"][0]["text"] = "5. Do you have a preferential procurement policy?"
    doc = assemble([p for p, _ in pages], [lb for _, lb in pages], META)
    assert [(s["heading_text"], s["pages"]) for s in doc["sections"]] == [
        ("Principle 8", [21]), ("Intellectual Property", [22])]

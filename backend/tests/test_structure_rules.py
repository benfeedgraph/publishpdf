"""The structure of a page's content on the web page:

  - a label/value grid (row names on the left, one value per column under column names, the
    values with a direction mark "▲ 16%") is one table, with its group rows;
  - bullet points and the points nested under them stay separate list items with their level,
    and a wrapped line ("(high-teens growth)") belongs to its item, never a heading;
  - nested list items are drawn as one nested <ul>;
  - coloured tiles side by side (a title on a fill of its own colour, its explanation under it)
    are one text card each, with the tile's colour as the card's accent;
  - words set bold or in a colour of their own inside a block keep that emphasis, on pages
    rebuilt as web sections and on text pages alike (run flags b / i / em in the schema);
  - a table of percentages with no unit line of its own says its values' unit, not crore/INR.
"""

from __future__ import annotations

import re

from app.extraction import layout
from app.extraction.pdf import PageData, Word, lead_mark
from app.render import ai_layout, elements, story, web_layout
from app.render.elements import Element

W, H = 960.0, 540.0
BODY = 16.0


def word(text, x, y, *, size=BODY, bold=False, w=None):
    w = w if w is not None else 0.55 * size * len(text)
    return Word(text, (x, y, x + w, y + size), 1.0, size, bold)


def line(text, x, y, **kw) -> list[Word]:
    out, cx = [], x
    for t in text.split():
        wd = word(t, cx, y, **kw)
        out.append(wd)
        cx = wd.bbox[2] + 0.3 * kw.get("size", BODY)
    return out


def page(words) -> PageData:
    return PageData(1, W, H, "text_layer", words, "usable text layer")


def texts(els):
    return [e for e in els if isinstance(e, layout.TextEl)]


# ------------------------------------------------------------------ marks and values


def test_marks_before_a_value_or_a_word():
    assert lead_mark("▲") and lead_mark("▼") and lead_mark("↑") and lead_mark("▪")
    assert not lead_mark("-") and not lead_mark("−") and not lead_mark("+") and not lead_mark("A")
    assert layout.is_numeric_cell("▲ 16%") and layout.is_numeric_cell("▼17%")
    assert not layout.is_numeric_cell("▲") and not layout.is_numeric_cell("▲ Overall")


# ------------------------------------------------------------------ grid -> table


def _grid() -> list[Word]:
    ws = line("Standalone", 413, 128, bold=True) + line("Consolidated", 686, 128, bold=True)
    ws += line("Net Revenue", 83, 158, bold=True)
    y = 196
    for name, a, b in (("Overall", "3%", "5%"), ("FMCG Others Segment", "16%", "19%"), ("Non-Cigarette Segments", "18%", "20%")):
        ws += line(name, 104, y) + [word("▲", 432, y, w=14), word(a, 459, y, w=20), word("▲", 713, y, w=14), word(b, 740, y, w=20)]
        y += 48
    ws += line("EBITDA", 83, 349, bold=True)
    y = 392
    for name, a, b in (("Overall", "17%", "16%"), ("Non-Cigarette Segments", "23%", "22%")):
        ws += line(name, 104, y) + [word("▼", 432, y, w=14), word(a, 459, y, w=20), word("▼", 713, y, w=14), word(b, 740, y, w=20)]
        y += 47
    return ws


def test_label_value_grid_is_one_table_with_its_group_rows():
    els = layout.analyse_page(page(_grid()), set(), BODY)
    tables = [e for e in els if isinstance(e, layout.TableEl)]
    assert len(tables) == 1
    t = tables[0]
    assert layout.table_problems(t) == []
    assert [" ".join(w.text for w in c.words) for c in t.header_rows[0]] == ["Standalone", "Consolidated"]
    names = [" ".join(w.text for w in lab) for lab, _ in t.rows]
    assert names == ["Net Revenue", "Overall", "FMCG Others Segment", "Non-Cigarette Segments",
                     "EBITDA", "Overall", "Non-Cigarette Segments"]
    # each row's values stay on that row, in their own column, with their mark
    assert [[" ".join(w.text for w in c) if c else None for c in cells] for _, cells in t.rows][3] == ["▲ 18%", "▲ 20%"]
    assert not texts(els)


def test_a_title_over_a_table_is_not_taken_in_as_a_group_row():
    ws = line("Segment results", 83, 100, bold=True)
    ws += line("Revenue", 104, 140) + [word("120", 459, 140, w=20), word("130", 740, 140, w=20)]
    ws += line("Profit", 104, 170) + [word("20", 459, 170, w=20), word("30", 740, 170, w=20)]
    els = layout.analyse_page(page(ws), set(), BODY)
    t = next(e for e in els if isinstance(e, (layout.TableEl, layout.ChartEl)))
    if isinstance(t, layout.TableEl):
        assert [" ".join(w.text for w in lab) for lab, _ in t.rows] == ["Revenue", "Profit"]
    assert any("Segment results" in " ".join(w.text for w in e.words) for e in texts(els))


# ------------------------------------------------------------------ lists


def _list_page() -> list[Word]:
    ws = [word("▪", 16, 90, size=20, w=9)] + line("FMCG Others: consecutive quarter of double-digit Revenue Growth", 39, 90, size=20, bold=True)
    ws += line("Consolidated Revenue up YoY strongly", 65, 146, size=18, bold=True)
    ws += line("Biscuits, Snacks, Noodles, Spices, Salt, Frozen Snacks, Homecare & Notebooks | Dairy & Personal Wash", 65, 186, size=18)
    ws += line("(high-teens growth)", 65, 207, size=18, bold=True)
    ws += line("Segment EBITDA margin expands on YoY & QoQ basis", 65, 247, size=18)
    ws += [word("▪", 63, 284, size=17, w=8)] + line("Sharp input cost escalation mitigated through mix enrichment", 84, 284, size=17)
    ws += line("Robust growth across NewGen channels | Strong performance rebound", 65, 325, size=18)
    ws += line("Digital-first & Organic portfolio sustains high growth momentum", 65, 364, size=18)
    return ws


def test_bullets_and_nested_points_are_separate_items_with_their_level():
    ts = texts(layout.analyse_page(page(_list_page()), set(), BODY))
    items = [(e.list_level, " ".join(w.text for w in e.words)) for e in sorted(ts, key=lambda e: e.bbox[1])]
    assert [lv for lv, _ in items] == [0, 1, 1, 1, 2, 1, 1]
    # the wrapped line stays with its item, and is no heading
    assert items[2][1].endswith("Personal Wash (high-teens growth)")
    assert all(e.kind == "paragraph" for e in ts)


def test_lines_at_the_pages_own_spacing_stay_one_paragraph():
    ws = line("The company reported a strong quarter with growth across", 50, 100, size=10)
    ws += line("all of its segments and markets during the period under", 50, 112, size=10)
    ws += line("review, ahead of the plan set at the start of the year.", 50, 124, size=10)
    ws += line("A second paragraph follows after a wider space here.", 50, 146, size=10)
    ts = texts(layout.analyse_page(page(ws), set(), 10.0))
    assert len(ts) == 2 and len(ts[0].lines) == 3
    assert all(e.list_level is None for e in ts)


def test_nested_list_html_is_balanced():
    def para(i, lv, text):
        return {"id": f"b{i}", "type": "paragraph", "runs": [{"t": text}], "list": lv, "source": {"page": 1, "bbox": [0, i * 20, 100, i * 20 + 10]}}
    blocks = [para(1, 0, "▪ Top"), para(2, 1, "Child one"), para(3, 1, "Child two"), para(4, 2, "▪ Grandchild"),
              para(5, 1, "Child three"), {"id": "b6", "type": "paragraph", "runs": [{"t": "After."}], "source": {"page": 1, "bbox": [0, 200, 100, 210]}}]
    out = story.nest_lists(blocks)
    html = "".join(b.get("list_open", "") + ("<li>" if "list_open" in b else "<p>") + "x" + b.get("list_close", "</p>")
                   for b in out)
    assert html == ('<ul class="doc-list"><li>x<ul><li>x</li><li>x<ul><li>x</li></ul></li><li>x</li></ul></li></ul><p>x</p>')
    assert story.bullet_runs(blocks[1]) == [{"t": "Child one"}]          # a nested point is an item too
    assert story.bullet_runs(blocks[0]) == [{"t": "Top"}]
    assert story.bullet_runs(para(7, 0, "➢ Embed sustainability")) == [{"t": "Embed sustainability"}]


def test_ai_layout_lists_keep_their_nesting():
    els = [Element("t1", "text", (16, 90, 600, 110), text="▪ Top", size=18),
           Element("t2", "text", (60, 120, 600, 140), text="― Child", size=16),
           Element("t3", "text", (60, 150, 600, 170), text="― Child two", size=16),
           Element("t4", "text", (16, 180, 600, 200), text="▪ Next", size=18)]
    html = ai_layout.nested_list("<ul>", [(e.text, e) for e in els])
    assert html == "<ul><li>▪ Top<ul><li>― Child</li><li>― Child two</li></ul></li><li>▪ Next</li></ul>"


# ------------------------------------------------------------------ tiles


def _tile_page():
    els, fills = [], []
    for k, (x, colour) in enumerate(((25, "#224088"), (256, "#e24a32"), (488, "#bf9a4a"), (721, "#667c6f"))):
        fills.append(((x, 184, x + 216, 299), colour))
        fills.append(((x, 184, x + 216, 436), "#f2f2f2"))
        els.append(Element(f"t{2 * k + 1}", "text", (x + 30, 268, x + 180, 285), text=f"Tile title {k}", html=f"Tile title {k}", size=17, bold=True))
        els.append(Element(f"t{2 * k + 2}", "text", (x + 20, 350, x + 190, 400), text=f"What tile {k} means", html=f"What tile {k} means", size=15))
        els.append(Element(f"p{k + 1}", "picture", (x + 80, 203, x + 120, 240)))
    els.append(Element("t9", "text", (344, 130, 616, 158), text="Navigating Tax Increase", html="Navigating Tax Increase", size=28, bold=True))
    fills.append(((25, 111, 935, 172), "#002060"))
    return els, fills


def test_coloured_tiles_become_one_card_each_with_their_colour():
    els, fills = _tile_page()
    elements._mark_tiles(els, fills)
    assert els[0].meta["tile"] == (1, "#224088", "title") and els[1].meta["tile"][2] == "body"
    assert "tile" not in els[-1].meta                     # a single banner is no tile
    # whatever the layout made of them (here: one paragraph a line, pictures in a strip)
    secs = [{"type": "heading", "level": 2, "ids": ["t9"]},
            {"type": "gallery", "items": [{"picture": f"p{k}", "caption": []} for k in range(1, 5)]},
            *({"type": "paragraph", "ids": [f"t{k}"]} for k in range(1, 9))]
    out = web_layout.tile_cards(secs, els)
    assert out[0]["type"] == "heading"
    cards = out[1]["cards"]
    assert [(c["title"], c["body"], c["picture"], c["accent"]) for c in cards] == [
        (["t1"], ["t2"], "p1", "#224088"), (["t3"], ["t4"], "p2", "#e24a32"),
        (["t5"], ["t6"], "p3", "#bf9a4a"), (["t7"], ["t8"], "p4", "#667c6f")]
    assert len(out) == 2                                   # nothing left over, nothing twice
    html = ai_layout.render(out, els, crop_url=lambda e: f"{e.id}.webp", W=W, H=H)
    assert html.count("ai-tile-card") == 4 and "border-top:6px solid #e24a32" in html
    assert re.search(r"<h4[^>]*>Tile title 0</h4>", html) and "What tile 0 means" in html


# ------------------------------------------------------------------ emphasis


def test_bold_and_coloured_words_keep_their_emphasis():
    from app.render.pages import Piece
    ps = [Piece(10, 100, 20, 12, 0, "c", 400, False, "f", "Revenue up"),
          Piece(102, 120, 20, 12, 0x0000FF, "c", 700, False, "f", "strongly"),
          Piece(122, 160, 20, 12, 0, "c", 400, True, "f", "this year")]
    html = elements._join(ps, {}, bold=False, color=0, italic=False)
    assert html == "Revenue up <strong>strongly</strong> <em>this year</em>"


# ------------------------------------------------------------------ emphasis on text pages


def _styled(text, x, y, style, **kw):
    out = line(text, x, y, **kw)
    for w in out:
        w.style = style
    return out


def test_text_page_runs_keep_emphasis_and_the_same_text():
    from app.extraction.schema_builder import Builder
    from app.extraction.tokens import tokenize
    plain, blue, bold = (False, False, 0), (False, False, 0x0000FF), (True, False, 0)
    ws = _styled("Consolidated Revenue up", 65, 146, plain) + _styled("19%", 260, 146, blue) \
        + _styled("YoY driven by", 300, 146, plain) + _styled("strong brands", 420, 146, bold)
    b = Builder({"reporting_unit_canonical": "crore", "currency": "INR"}, [page(ws)])
    runs = b.emphasised_runs(ws, 1, section_id="s1")
    shown = "".join(b.figures[r["f"]]["raw"] if "f" in r else r["t"] for r in runs)
    plain_runs = Builder({"reporting_unit_canonical": "crore", "currency": "INR"}, [page(ws)]).runs(tokenize(ws), 1, section_id="s1")
    assert shown == "".join(b.figures[r["f"]]["raw"] if "f" in r else r["t"] for r in plain_runs)
    assert [(("f" in r), r.get("em"), r.get("b")) for r in runs] == [
        (False, None, None), (True, True, None), (False, None, None), (False, None, True)]
    # a passage set all in bold is bold on a plain page, and on a page where all text is bold too:
    # the web page shows the PDF's weight, whatever the rest of the document is set in
    allbold = _styled("All of this is bold", 65, 200, bold)
    assert all(r.get("b") for r in b.emphasised_runs(allbold, 1, section_id="s1"))
    boldpage = _styled("A page set all in bold type from top to bottom", 65, 300, bold)
    b2 = Builder({"reporting_unit_canonical": "crore", "currency": "INR"}, [page(allbold + boldpage)])
    assert all(r.get("b") for r in b2.emphasised_runs(allbold, 1, section_id="s1"))


def test_emphasis_flags_are_valid_schema_and_render_as_strong_and_em():
    import json as _json

    import jsonschema

    from app.extraction.jsonschema_check import SCHEMA_PATH
    from app.render import site
    defs = _json.loads(SCHEMA_PATH.read_text())["$defs"]
    runs = [{"t": "up "}, {"f": "p1f1", "em": True}, {"t": " and "}, {"t": "more", "b": True, "i": True}]
    jsonschema.validate(runs, {"$defs": defs, "$ref": "#/$defs/runs"})
    try:
        jsonschema.validate([{"t": "x", "b": False}], {"$defs": defs, "$ref": "#/$defs/runs"})
        raise AssertionError("a false flag is not a flag")
    except jsonschema.ValidationError:
        pass
    figs = {"p1f1": {"id": "p1f1", "kind": "percent", "raw": "19%", "value": "19", "status": "active"}}
    tpl = site._ENV.from_string('{% import "_macros.html" as m %}{{ m.runs(rs, figs) }}')
    html = tpl.render(rs=runs, figs=figs)
    assert html == 'up <strong><data value="19" data-fig="p1f1">19%</data></strong> and <strong><em>more</em></strong>'
    assert story.bullet_runs({"runs": [{"t": "• Lead", "b": True}, {"t": " rest"}]}) == [{"t": "Lead", "b": True}, {"t": " rest"}]


def test_a_table_of_percentages_takes_its_values_unit_not_the_reports():
    from app.extraction.schema_builder import Builder
    els = layout.analyse_page(page(_grid()), set(), BODY)
    t = next(e for e in els if isinstance(e, layout.TableEl))
    blk = Builder({"reporting_unit_canonical": "crore", "currency": "INR"}, [page(_grid())]).table_block(t, 1, "s1", "b1")
    assert (blk["unit"], blk["currency"], blk["unit_source"]) == ("percent", "", "values")
    # money amounts keep the report's unit
    ws = line("Revenue", 104, 140) + [word("1,200", 440, 140, w=40), word("1,300", 720, 140, w=40)]
    ws += line("Profit", 104, 170) + [word("200", 459, 170, w=20), word("300", 740, 170, w=20)]
    ws = line("FY26", 440, 110) + line("FY27", 730, 110) + ws
    t2 = next(e for e in layout.analyse_page(page(ws), set(), BODY) if isinstance(e, layout.TableEl))
    blk2 = Builder({"reporting_unit_canonical": "crore", "currency": "INR"}, [page(ws)]).table_block(t2, 1, "s1", "b2")
    assert (blk2["unit"], blk2["currency"]) == ("crore", "INR")


# ------------------------------------------------------------------ round 3: depth, groups, whole tables, marks


def test_list_depth_goes_back_to_each_points_own_level():
    # "▪ Paperboards" / "– CPP" (indent 2) / "▪ LTL" (3) / "– Improving" (2) …: the dash points stay
    # siblings of "– CPP", not children of "▪ LTL"
    assert layout.list_depths([0, 2, 3, 2, 2, 2, 3, 0, 2, 2]) == [0, 1, 2, 1, 1, 1, 2, 0, 1, 1]
    assert layout.list_depths([1, 1, 0]) == [0, 0, 0]

    def para(i, lv):
        return {"id": f"b{i}", "type": "paragraph", "runs": [{"t": "• x"}], "list": lv, "source": {"page": 1, "bbox": [0, 0, 1, 1]}}
    out = story.nest_lists([para(1, 0), para(2, 2), para(3, 3), para(4, 2)])
    html = "".join(b["list_open"] + "<li>x" + b["list_close"] for b in out)
    assert html == '<ul class="doc-list"><li>x<ul><li>x<ul><li>x</li></ul></li><li>x</li></ul></li></ul>'


def test_points_a_little_off_their_fellows_are_one_level():
    ws = [word("▪", 22, 96, size=20, w=9)] + line("Paperboards and Packaging strong recovery", 44, 96, size=20)
    ws += line("CPP acquisition completed", 80, 135, size=18)
    ws += [word("▪", 31, 175, size=20, w=9)] + line("Fresh Food Business robust growth", 54, 175, size=20)
    ws += line("Footprint expanded to cloud kitchens", 80, 214, size=18)
    ts = sorted(texts(layout.analyse_page(page(ws), set(), BODY)), key=lambda e: e.bbox[1])
    assert [e.list_level for e in ts] == [0, 1, 0, 1]


def test_a_table_with_a_note_beside_it_stays_whole_and_its_column_names_apart():
    ws = line("Rs. Cr.", 324, 97, bold=True) + line("Q2 FY27", 438, 97, bold=True, w=None)
    ws += line("Q2 FY26", 514, 97, bold=True) + line("Goly(%)", 590, 97, bold=True)
    rows = [("Gross Revenue", "30431", "21047", "44.6%", None), ("Net revenue", "20454", "19455", "5.1%", None),
            ("EBITDA", "5645", "6695", "-15.7%", None), ("PBT (bei)", "5720", "6891", "-17.0%", "Strong performance by Group entities"),
            ("PAT (bei)", "4249", "5121", "-17.0%", "ITC Infotech, SNPL, Sproutlife and ITCHL"),
            ("Exceptional Item", "-26", "88", None, None), ("PBT", "5695", "6979", "-18.4%", None)]
    y = 132
    for name, a, b2, c, note in rows:
        ws += line(name, 265, y) + [word(a, 445, y, w=40), word(b2, 521, y, w=40)]
        if c:
            ws.append(word(c, 594, y, w=44))
        if note:
            ws += line(note, 672, y, size=14)
        y += 31
    els = layout.analyse_page(page(ws), set(), BODY)
    t = next(e for e in els if isinstance(e, layout.TableEl))
    assert [" ".join(w.text for w in c.words) for c in t.header_rows[0]] == ["Q2 FY27", "Q2 FY26", "Goly(%)"]
    assert [" ".join(w.text for w in lab) for lab, _ in t.rows] == [r[0] for r in rows]
    assert [" ".join(w.text for w in c) if c else None for c in t.rows[4][1]] == ["4249", "5121", "-17.0%"]
    notes = [" ".join(w.text for w in e.words) for e in texts(els)]
    assert any("Strong performance by Group entities" in n for n in notes)
    assert any("ITC Infotech, SNPL" in n for n in notes)


def _box_page():
    els = [Element("t1", "text", (105, 111, 177, 127), text="Innovation", html="Innovation", size=16, bold=True),
           Element("t2", "text", (104, 148, 311, 164), text="▪ Classic World Series", html="Classic World Series", size=12),
           Element("t3", "text", (104, 166, 277, 182), text="▪ Indie Paan Sleek", html="Indie Paan Sleek", size=12),
           Element("t4", "text", (453, 111, 596, 127), text="Portfolio Fortification", html="Portfolio Fortification", size=16, bold=True),
           Element("t5", "text", (454, 148, 529, 164), text="▪ Gold Flake", html="Gold Flake", size=12),
           Element("t6", "text", (608, 148, 661, 164), text="▪ Bristol", html="Bristol", size=12),
           Element("t7", "text", (454, 166, 507, 182), text="▪ Classic", html="Classic", size=12)]
    for e in els[:3]:
        e.meta.update(panel=(0, "#dae3f3"), panel_box=(36, 86, 367, 212))
    for e in els[3:]:
        e.meta.update(panel=(1, "#dae3f3"), panel_box=(385, 86, 924, 212))
    return els


def test_boxes_side_by_side_keep_their_own_points():
    els = _box_page()
    merged = [{"type": "chips", "items": [["t1"], ["t4"]]},
              {"type": "list", "cols": 3, "items": [["t2"], ["t3"], ["t5"], ["t7"], ["t6"]]}]
    out = web_layout.structure(merged, els)
    assert out == [{"type": "cards", "cards": [{"title": ["t1"], "body": ["t2", "t3"], "picture": None},
                                               {"title": ["t4"], "body": ["t5", "t7", "t6"], "picture": None}]}]


def test_one_item_lists_one_under_another_are_one_list():
    els = [Element("t1", "text", (33, 99, 467, 122), text="▪ EBITDA Margin expands", size=20),
           Element("t2", "text", (61, 138, 372, 154), text="- Sharp input cost escalation", size=16),
           Element("t3", "text", (82, 164, 645, 183), text="• Portfolio mix enrichment", size=17),
           Element("t4", "text", (61, 198, 805, 214), text="- Trade & marketing investments", size=16)]
    secs = [{"type": "list", "items": [[e.id]]} for e in els]
    out = web_layout.join_lists(secs, els)
    assert out == [{"type": "list", "items": [["t1"], ["t2"], ["t3"], ["t4"]]}]
    assert ai_layout.list_levels(els) == [0, 1, 2, 1]


def test_direction_marks_keep_their_colour():
    from app.extraction.schema_builder import Builder
    up = word("▲", 432, 196, w=14)
    up.style = (True, False, 0x1E9E5A)
    val = word("16%", 459, 196, w=20)
    b = Builder({"reporting_unit_canonical": "crore", "currency": "INR"}, [page([up, val])])
    runs = b.emphasised_runs([up, val], 1, tok={"table_cell": True}, emphasis=False, section_id="s1", role="cell")
    assert runs[0] == {"t": "▲", "c": "#1e9e5a"} and "f" in runs[-1]
    import json as _json

    import jsonschema

    from app.extraction.jsonschema_check import SCHEMA_PATH
    from app.render import site
    defs = _json.loads(SCHEMA_PATH.read_text())["$defs"]
    jsonschema.validate(runs, {"$defs": defs, "$ref": "#/$defs/runs"})
    tpl = site._ENV.from_string('{% import "_macros.html" as m %}{{ m.runs(rs, figs) }}')
    figs = {runs[-1]["f"]: {**b.figures[runs[-1]["f"]]}}
    assert '<span class="dir" style="color:#1e9e5a">▲</span>' in tpl.render(rs=runs, figs=figs)
    # on a page rebuilt as web sections too
    from app.render.pages import Piece
    ps = [Piece(10, 20, 20, 12, 0xDC3545, "c", 700, False, "f", "▼"), Piece(24, 50, 20, 12, 0, "c", 700, False, "f", "Margin")]
    assert elements._join(ps, {}, bold=True, color=0, italic=False).startswith('<span class="dir" style="color:#dc3545">▼</span>')


def test_no_chart_is_drawn_from_a_table():
    from app.render.site import TEMPLATES
    src = (TEMPLATES / "_document.html").read_text()
    assert "{{ chart_of(b, figures) }}{{ table(" not in src


def test_a_point_with_another_mark_is_its_own_level_even_close_by():
    assert layout.list_indents([(308, "▪", 17), (321, "-", 15.5), (308, "▪", 17), (321, "-", 15.5)]) == [0, 1, 0, 1]
    assert layout.list_indents([(44, "▪", 20), (54, "▪", 20), (80, None, 18)]) == [0, 0, 1]


def test_points_set_in_columns_are_not_nested():
    els = [Element("t5", "text", (454, 148, 529, 164), text="▪ Gold Flake", size=12),
           Element("t7", "text", (454, 166, 507, 182), text="▪ Classic", size=12),
           Element("t6", "text", (608, 148, 661, 164), text="▪ Bristol", size=12),
           Element("t8", "text", (608, 166, 713, 182), text="▪ Players & Wave", size=12)]
    assert ai_layout.list_levels(els) == [0, 0, 0, 0]


def test_one_item_lists_beside_a_picture_are_one_list():
    els = [Element("t1", "text", (255, 113, 368, 133), text="▪ Leaf Tobacco", size=17),
           Element("t2", "text", (275, 148, 732, 163), text="- Lower domestic demand", size=15.5),
           Element("p1", "picture", (4, 86, 242, 295))]
    secs = [{"type": "media", "picture": "p1", "side": "left",
             "body": [{"type": "list", "items": [["t1"]]}, {"type": "list", "items": [["t2"]]}]}]
    assert web_layout.join_lists(secs, els)[0]["body"] == [{"type": "list", "items": [["t1"], ["t2"]]}]


# ------------------------------------------------------------------ round 4: strips, chart axis, drawn marks


def test_a_drawn_triangle_is_read_by_the_way_it_points():
    from app.extraction.pdf import _triangle
    up = {"rect": (151.4, 146.0, 171.1, 168.2), "fill": (0.0, 0.69, 0.31),
          "items": [("l", (151.4, 168.2), (161.2, 146.0)), ("l", (161.2, 146.0), (171.1, 168.2)), ("l", (171.1, 168.2), (151.4, 168.2))]}
    down = {"rect": (10, 10, 30, 30), "fill": (0.86, 0.2, 0.2),
            "items": [("l", (10, 10), (30, 10)), ("l", (30, 10), (20, 30)), ("l", (20, 30), (10, 10))]}
    square = {"rect": (10, 10, 20, 20), "fill": (0, 0, 0), "items": [("re", (10, 10, 20, 20))]}
    assert _triangle(up)[0] == "▲" and _triangle(down)[0] == "▼" and _triangle(square) is None


def test_stacked_strips_stay_whole_in_order():
    els = [Element("p1", "picture", (0, 75, 929, 221)),
           Element("p2", "picture", (0, 231, 561, 377)), Element("p3", "picture", (635, 234, 702, 359)),
           Element("t4", "text", (441, 378, 555, 388), text="Rocky Rolls Brownie Almond", size=10),
           Element("t5", "text", (638, 362, 703, 377), text="Aashirvaad", size=14),
           Element("p4", "picture", (0, 395, 406, 535)), Element("p5", "picture", (463, 394, 512, 507)),
           Element("t9", "text", (426, 507, 538, 533), text="Sunfeast Protein Choco Mocha", size=10)]
    fills = [((0, 73, 960, 226), "#fff6e3"), ((0, 227, 960, 391), "#ffffff"), ((0, 391, 963, 540), "#e8f5ec")]
    elements._mark_bands(els, fills, 960, 540)
    assert [e.meta.get("band") for e in els] == [0, 1, 1, 1, 1, 2, 2, 2]
    # a layout that carried a product of the second strip into the third strip's cards
    secs = [{"type": "picture", "picture": "p1", "caption": []},
            {"type": "cards", "cards": [{"title": [], "body": ["t4"], "picture": "p2"},
                                        {"title": [], "body": ["t9", "t5"], "picture": "p5"}]},
            {"type": "gallery", "items": [{"picture": "p3", "caption": []}, {"picture": "p4", "caption": []}]}]
    out = web_layout.band_groups(secs, els)
    assert out == [{"type": "picture", "picture": "p1", "caption": []},
                   {"type": "gallery", "items": [{"picture": "p2", "caption": ["t4"]}, {"picture": "p3", "caption": ["t5"]}]},
                   {"type": "gallery", "items": [{"picture": "p4", "caption": []}, {"picture": "p5", "caption": ["t9"]}]}]


def test_a_charts_axis_under_its_area_is_read_right_after_it():
    chart = layout.ChartEl((55, 243, 443, 478), extracted=False, labels=[], axis=[])
    side = layout.TextEl("paragraph", [line("Digital-First Organic Portfolio", 570, 249)], BODY)
    axis = layout.TextEl("paragraph", [line("FY20 FY21 FY22 FY23", 65, 476, size=13.9)], 13.9)
    assert layout._order([side, axis, chart]) == [chart, axis, side]


def test_a_thin_strip_of_logos_is_a_strip_and_a_bar_without_pictures_is_not():
    els = [Element("p1", "picture", (20, 80, 900, 110)), Element("p2", "picture", (20, 130, 900, 160)),
           Element("t1", "text", (920, 525, 954, 539), text="| 19 |", size=14),
           Element("t2", "text", (40, 112, 300, 122), text="Our brands", size=10)]
    fills = [((0, 75, 960, 125), "#fff6e3"), ((0, 126, 960, 165), "#e8f5ec"), ((0, 522, 960, 540), "#1f4e79")]
    elements._mark_bands(els, fills, 960, 540)
    assert [e.meta.get("band") for e in els] == [0, 1, None, 0]


def test_a_large_drawn_triangle_beside_a_large_value_is_its_mark():
    from app.extraction.pdf import _triangle
    big = {"rect": (100, 100, 160, 150), "fill": (0.0, 0.69, 0.31),
           "items": [("l", (100, 150), (130, 100)), ("l", (130, 100), (160, 150)), ("l", (160, 150), (100, 150))]}
    assert _triangle(big)[0] == "▲"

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
    # a passage set all in bold is bold on a plain page, and carries no marks where all text is bold
    allbold = _styled("All of this is bold", 65, 200, bold)
    assert all(r.get("b") for r in b.emphasised_runs(allbold, 1, section_id="s1"))
    boldpage = _styled("A page set all in bold type from top to bottom", 65, 300, bold)
    b2 = Builder({"reporting_unit_canonical": "crore", "currency": "INR"}, [page(allbold + boldpage)])
    assert all(set(r) <= {"t", "f"} for r in b2.emphasised_runs(allbold, 1, section_id="s1"))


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

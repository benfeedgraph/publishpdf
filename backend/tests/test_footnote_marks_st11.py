"""Round 11 (st): a note's reference number set raised, and a one-page PDF's folio strip.

  - a digit set smaller and raised against the word before it ("ARR" + raised "2") is a note's
    reference number: the word keeps its digit as printed, the number is a figure of its own marked
    raised, and the web page sets it in <sup> ("ARR<sup>2</sup>"), never the name "ARR2";
  - a digit on the line, or a value set small but not raised, is not one;
  - a page number set alone in a box that bleeds off the foot of the page is a folio: it and the
    running title set level with it are page furniture, even on a one-page PDF.
"""

from __future__ import annotations

import pymupdf

from app.extraction import layout
from app.extraction.pdf import PageData, Word, raised_digits, text_layer_words
from app.extraction.schema_builder import Builder
from app.extraction.tokens import tokenize

META = {"company_name": "Acme Ltd", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore", "reporting_unit_canonical": "crore"}


def _page_with(lines) -> pymupdf.Page:
    doc = pymupdf.open()
    page = doc.new_page()
    for (x, y), text, size in lines:
        page.insert_text((x, y), text, fontname="helv", fontsize=size)
    return pymupdf.open("pdf", doc.tobytes())[0]


def _raised_line(word: str, mark: str, after: str, *, size=10.6, small=7.0, rise=3.5, y=100.0):
    w = pymupdf.get_text_length(word, "helv", size)
    m = pymupdf.get_text_length(mark, "helv", small)
    return [((50, y), word, size), ((50 + w, y - rise), mark, small), ((50 + w + m + 3, y), after, size)]


def test_a_raised_digit_after_a_word_is_a_note_reference_kept_as_printed():
    page = _page_with(_raised_line("growth; ARR", "2", "clocking appx. 1500 cr."))
    words, _, _ = text_layer_words(page)
    arr = next(w for w in words if w.text.startswith("ARR"))
    assert arr.text == "ARR2" and arr.sup[:2] == (3, 4)          # the digit as printed, marked raised
    assert abs(arr.size - 10.6) < 0.01                           # the word keeps its own type size
    b = Builder(META, [PageData(1, 595, 842, "text_layer", words, "test")])
    runs = b.runs(tokenize(words), 1, section_id="s1")
    figs = [b.figures[r["f"]] for r in runs if "f" in r]
    ref = next(f for f in figs if f.get("sup"))
    assert ref["raw"] == "2" and ref["kind"] == "identifier"
    text = "".join(b.figures[r["f"]]["raw"] if "f" in r else r["t"] for r in runs)
    assert "ARR2 clocking" in text                               # set against "ARR", no space
    assert any(f["raw"] == "1500" and not f.get("sup") for f in figs)   # other figures unchanged


def test_a_raised_number_opening_a_footnote_is_its_reference_too():
    page = _page_with([((50, 700), "2", 6.5), ((50 + pymupdf.get_text_length("2", "helv", 6.5) + 2, 703.5),
                                                "Annual Revenue Run rate", 9.0)])
    words, _, _ = text_layer_words(page)
    assert words[0].text == "2" and words[0].sup[:2] == (0, 1)
    assert words[0].size == 9.0                                  # read in its line's type


def test_digits_on_the_line_or_set_small_without_a_rise_are_no_references():
    # a value set small on the line ("(₹ in Crores) 2026"), a raised word that is no number ("30th"),
    # and a raised value too long to be a note's number
    page = _page_with([((50, 100), "Total", 10.0), ((80, 100), "12", 7.0)]
                      + _raised_line("ended 30", "th", "June", y=150)
                      + _raised_line("Revenue", "12345", "grew", y=200))
    words, _, _ = text_layer_words(page)
    assert not any(w.sup for w in words), [(w.text, w.sup) for w in words if w.sup]


def test_raised_digits_needs_the_mark_set_against_its_word():
    span = lambda t, x0, x1, size, base: {"size": size, "origin": (x0, base),  # noqa: E731
                                          "chars": [{"c": c, "origin": (x0 + k, base), "bbox": (x0 + k, base - size, x0 + k + 1, base)}
                                                    for k, c in enumerate(t)]}
    near = [span("ARR", 10, 13, 10.0, 100), span("2", 13.5, 14.5, 6.0, 96.5)]
    far = [span("ARR", 10, 13, 10.0, 100), span("2", 40, 41, 6.0, 96.5)]
    assert raised_digits(near) == {1: 10.0} and raised_digits(far) == {}


def test_a_raised_reference_renders_as_sup_in_the_page_and_in_markdown():
    from app.render.pages import Piece, _inline
    from app.render.site import _md_runs
    figs = {"f1": {"id": "f1", "kind": "identifier", "raw": "2", "sup": True}}
    p = Piece(0, 1, 0, 6, 0, "arimo", 400, False, "sans", "2", "f1", [])
    assert _inline(p, figs) == '<sup class="fn-ref"><span data-fig="f1">2</span></sup>'
    assert _md_runs([{"t": "ARR"}, {"f": "f1"}], figs) == "ARR<sup>2</sup>"


def test_a_folio_tab_bleeding_off_the_foot_is_page_furniture_on_a_one_page_pdf():
    W, H = 595.0, 842.0
    folio = Word("130", (36.5, 817, 54, 830), 1.0, 10.5, True)
    title = [Word(t, (x, 815, x + 30, 830), 1.0, 8.0) for t, x in (("ITC", 62), ("Limited", 84), ("REPORT", 125))]
    sign = Word("Kolkata,", (34, 788, 66, 798), 1.0, 8.75)           # the last line of the page's own text
    body = [Word(f"Body{k}", (40 + 60 * k, 300, 90 + 60 * k, 312), 1.0, 9.0) for k in range(4)]
    boxes = [(34.0, 812.0, 57.0, 842.0), (58.0, 812.0, 248.0, 842.0)]
    p = PageData(1, W, H, "text_layer", [folio, *title, sign, *body], "test", boxes=boxes)
    out = layout.header_footer_words([p])[1]
    assert {id(folio), *map(id, title)} <= out and id(sign) not in out and not any(id(w) in out for w in body)
    # a number in a box that stops short of the page's edge is a value in a box, not a folio
    p2 = PageData(1, W, H, "text_layer", [folio, *title, sign], "test", boxes=[(34.0, 812.0, 57.0, 835.0)])
    assert not layout.header_footer_words([p2])[1]


def _bold(text: str, x: float, y: float, size: float = 7.0, bold: bool = True) -> list[Word]:
    out, cx = [], x
    for t in text.split():
        w = Word(t, (cx, y, cx + 0.5 * size * len(t), y + size), 1.0, size, bold, style=(bold, False, 0))
        out.append(w)
        cx = w.bbox[2] + 0.25 * size
    return out


def test_a_numbered_note_title_row_is_the_notes_heading_inside_its_table():
    """Notes 3A–3G of a statement share one table: each title row stays a row (the table is never
    cut), marked "title", and the page shows it as a heading (role="heading") with an anchor."""
    from app.render import site
    rows = [(_bold("3A. Property, Plant and Equipment", 40, 100), [None, None]),
            (_bold("Land", 40, 110, bold=False), [_bold("2005.14", 300, 110, bold=False), _bold("58.31", 360, 110, bold=False)]),
            (_bold("Buildings", 40, 120, bold=False), [_bold("9993.02", 300, 120, bold=False), _bold("401.44", 360, 120, bold=False)]),
            (_bold("3B. Capital work-in-progress", 40, 130), [_bold("1077.97", 300, 130), _bold("1738.49", 360, 130)]),
            (_bold("Total", 40, 140), [_bold("100.00", 300, 140), _bold("200.00", 360, 140)])]
    el = layout.TableEl((40, 90, 400, 150), [330.0, 390.0], [], [[], []], rows)
    p = PageData(1, 595, 842, "text_layer", [w for lab, cells in rows for w in lab + [x for c in cells if c for x in c]], "t")
    b = Builder(META, [p])
    blk = b.table_block(el, 1, "s1", "b1")
    assert [bool(r.get("title")) for r in blk["rows"]] == [True, False, False, True, False]
    src = '{% from "_macros.html" import table with context %}{{ table(b, figures, sec, m) }}'
    out = site._ENV.from_string(src).render(b=blk, figures=b.figures, sec={"id": "s1", "heading": None, "type": "other"}, m={})
    assert out.count('role="heading"') == 2 and out.count("<table") == 1 and 'id="b1-n0"' in out
    import re
    heads = re.findall(r'<th scope="(\w+)"><span role="heading" aria-level="3">(.*?)</span></th>', out)
    plain = [(scope, re.sub(r"<[^>]+>", "", h)) for scope, h in heads]
    assert plain == [("rowgroup", "3A. Property, Plant and Equipment"),      # a title over its rows
                     ("row", "3B. Capital work-in-progress")], plain       # a title with its values


def test_a_table_of_numbered_items_is_no_table_of_titles():
    rows = [(_bold(f"{k}. Item number {k}", 40, 100 + 10 * k), [_bold("1.00", 300, 100 + 10 * k)]) for k in range(1, 5)]
    el = layout.TableEl((40, 90, 400, 150), [330.0], [], [[]], rows)
    b = Builder(META, [PageData(1, 595, 842, "text_layer", [], "t")])
    assert not any(r.get("title") for r in b.table_block(el, 1, "s1", "b1")["rows"])


def test_a_footnote_goes_with_the_section_that_refers_to_it():
    from app.extraction.schema_builder import _notes_with_their_references
    figs = {"r3": {"id": "r3", "raw": "3", "kind": "identifier", "sup": True, "section_id": "s2"},
            "n3": {"id": "n3", "raw": "3", "kind": "identifier", "sup": True, "section_id": "s3"}}
    src = lambda pg: {"page": pg, "bbox": [0, 0, 1, 1]}  # noqa: E731
    ref = {"id": "b1", "type": "paragraph", "runs": [{"t": "with ARR"}, {"f": "r3"}, {"t": " clocking"}], "source": src(11)}
    q14 = {"id": "b2", "type": "paragraph", "runs": [{"t": "Margin expansion"}], "source": src(11)}
    note = {"id": "b3", "type": "paragraph", "footnote": True, "runs": [{"f": "n3"}, {"t": " Annual Revenue Runrate"}], "source": src(11)}
    sections = [{"id": "s1", "blocks": [{"id": "b0", "type": "paragraph", "runs": [{"t": "x"}], "source": src(10)}]},
                {"id": "s2", "blocks": [ref]}, {"id": "s3", "blocks": [q14, note]}]
    _notes_with_their_references(sections, figs)
    assert [x["id"] for x in sections[1]["blocks"]] == ["b1", "b3"] and [x["id"] for x in sections[2]["blocks"]] == ["b2"]
    assert figs["n3"]["section_id"] == "s2"
    # a note referred to from nowhere on its page stays where it is
    sections[1]["blocks"] = [ref, note := {**note, "runs": [{"f": "n3"}, {"t": " Other"}]}]
    figs["r3"]["raw"] = "4"
    before = [[x["id"] for x in s["blocks"]] for s in sections]
    _notes_with_their_references(sections, figs)
    assert [[x["id"] for x in s["blocks"]] for s in sections] == before


def test_a_grid_of_rules_drawn_cell_by_cell_is_a_table_its_logo_column_the_row_names():
    """"Brand | Offerings | Market Standing" over rows of a logo, a wrapped phrase and a centred
    standing, ruled cell by cell: a table read cell by cell (the wrapped phrase stays whole), its
    first column's logos the rows' names as pictures."""
    xs = [(73.0, 161.0), (161.0, 373.0), (374.0, 522.0)]
    ys = [467.0, 484.0, 533.0, 564.0, 590.0]
    rules = [(a, y, b) for y in ys for a, b in xs]
    ws = (_bold("Brand", 102, 471, 12) + _bold("Offerings", 244, 471, 12) + _bold("Market Standing", 407, 471, 12)
          + _bold("- Staples (Atta, Spices), Fresh Dairy,", 166, 496, 12, bold=False) + _bold("Ghee & RTE", 174, 511, 12, bold=False)
          + _bold("#1 in Branded Atta", 402, 504, 12, bold=False)
          + _bold("- Biscuits & Cakes", 166, 544, 12, bold=False) + _bold("#1 in Cream Biscuits", 399, 544, 12, bold=False)
          + _bold("- Noodles & Pasta", 166, 572, 12, bold=False) + _bold("#2 in Noodles", 415, 572, 12, bold=False))
    logos = [(86.0, 488.0, 147.0, 530.0), (96.0, 536.0, 135.0, 561.0), (100.0, 567.0, 135.0, 588.0)]
    ((tbl, ids),) = layout.ruled_grid_tables(ws, rules, logos)
    assert [" ".join(w.text for w in c.words) for c in tbl.header_rows[0]] == ["Offerings", "Market Standing"]
    assert " ".join(w.text for w in tbl.corner_words) == "Brand"
    assert [" ".join(w.text for w in cells[0]) for _lab, cells in tbl.rows][0] == "- Staples (Atta, Spices), Fresh Dairy, Ghee & RTE"
    assert all(not lab for lab, _c in tbl.rows) and len(tbl.row_pictures) == 3 and tbl.row_pictures[0] == (73.0, 484.0, 161.0, 533.0)
    assert ids == {id(w) for w in ws}
    # no bold column names over it, or a picture missing from a row of an empty name column: no table
    assert not layout.ruled_grid_tables([w for w in ws if not w.bold] + _bold("Brand Offerings", 102, 471, 12, bold=False), rules, logos)
    assert not layout.ruled_grid_tables(ws, rules, logos[:2])


def test_group_names_ruled_off_over_the_column_names_head_their_columns():
    """"Reserves and Surplus" | "Items of Other Comprehensive Income" set over eight and four value
    columns, a rule drawn under them cell by cell: each name heads the columns it is centred on."""
    from app.extraction.layout import Row, Segment, _group_names, _group_parts
    left = [214.0 + 43 * c for c in range(12)]
    right = [x + 38 for x in left]
    res = Segment(_bold("Reserves and Surplus", 0, 156, 8.0))
    oci = Segment(_bold("Items of Other Comprehensive Income", 0, 156, 8.0))
    # centre each name on its group
    def centre(seg, lo, hi):
        w = seg.x1 - seg.x0
        x = (lo + hi) / 2 - w / 2
        return Segment([Word(v.text, (v.bbox[0] - seg.x0 + x, v.bbox[1], v.bbox[2] - seg.x0 + x, v.bbox[3]), 1.0, v.size, True)
                        for v in seg.words])
    res, oci = centre(res, 210, left[8] - 2.5), centre(oci, left[8] - 2.5, right[11] + 2.5)
    row = Row([res, oci])
    rules = [(a, row.y1 + 2, a + 43) for a in range(210, 726, 43)]
    reach = _group_names(row, row.y1 + 6, rules, left[0] - 40)
    assert reach is not None
    assert _group_parts([res, oci], reach, right, left) == [list(range(8)), list(range(8, 12))]
    assert _group_names(row, row.y1 + 6, [], left[0] - 40) is None          # no rule under them: not group names


def test_a_charts_values_over_their_names_are_read_column_by_column():
    """Bar values set at heights of their own over a row of years ("14728" high over "FY21", "3642"
    low over "FY10"): the words laid over the chart read "3642 FY10 … 14728 FY21", each value
    with its year, never the tallest bar's value first and the years after them."""
    from app.render.pages import Piece, overlay_order
    def pc(text, x, base, fid=None):
        return Piece(x, x + 6 * len(text), base, 10.0, 0, "arimo", 400, False, "sans", text, fid, [])
    title = pc("Revenue (Rs. cr.)", 40, 20)
    years = [pc(f"FY{y}", 40 + 50 * k, 200) for k, y in enumerate((19, 20, 21))]
    values = [pc(v, 40 + 50 * k, 150 - 40 * k, fid=f"f{k}") for k, v in enumerate(("3642", "4482", "14728"))]
    out = [q.text for q in overlay_order([*reversed(values), *years])]
    assert out == ["3642", "FY19", "4482", "FY20", "14728", "FY21"], out
    # any other word over the chart (its title, a callout): row by row, as before
    out = [q.text for q in overlay_order([title, *reversed(values), *years])]
    assert out == ["Revenue (Rs. cr.)", "14728", "4482", "3642", "FY19", "FY20", "FY21"], out
    # values on one row (a table-like strip) keep reading row by row
    flat = [pc(v, 40 + 50 * k, 150, fid=f"g{k}") for k, v in enumerate(("1", "2", "3"))]
    assert [q.text for q in overlay_order([*flat, *years])] == ["1", "2", "3", "FY19", "FY20", "FY21"]


def test_notes_numbered_one_after_another_are_an_ordered_list():
    """"1. The unaudited …", "2. The continuing …", "3. The Group …", each number set apart from its
    text (a hanging number), at one edge: a numbered list, its numbers kept as printed; a paragraph
    set under item 2 at its text's edge does not end it. A lone numbered paragraph is no list."""
    from app.render.story import nest_lists

    def item(no: str, text: str, y: float) -> layout.TextEl:
        num = Word(no, (45.0, y, 52.0, y + 7), 1.0, 7.0)
        return layout.TextEl("paragraph", [[num] + _bold(text, 60, y, 7.0, bold=False)], 7.0)
    a, b = item("1.", "The unaudited results were reviewed", 70), item("2.", "The continuing costs are shown", 90)
    more = layout.TextEl("paragraph", [_bold("In accordance with the standard", 60, 110, 7.0, bold=False)], 7.0)
    c = item("3.", "The Group acquired shares", 130)
    alone = item("7.", "A note on its own", 300)
    blocks = [a, b, more, c, alone]
    layout._numbered_items(blocks)
    assert [(x.list_level, x.numbered) for x in blocks] == [(0, True), (0, True), (None, False), (0, True), (None, False)]
    # numbers that skip ("1, 2, 5") or start again (a second "1."): no list, the paragraphs stay
    for nos in (("1.", "2.", "5."), ("1.", "2.", "1.")):
        skip = [item(no, "A note of its own", 400 + 20 * k) for k, no in enumerate(nos)]
        layout._numbered_items(skip)
        assert all(x.list_level is None and not x.numbered for x in skip), nos
    paras = [{"id": f"b{k}", "type": "paragraph", "runs": [{"t": "x"}], "list": 0, "numbered": True,
              "source": {"page": 1, "bbox": [45, 70 + 20 * k, 300, 80 + 20 * k]}} for k in range(2)]
    out = nest_lists(paras)
    assert out[0]["list_open"].startswith("<ol") and out[-1]["list_close"].endswith("</ol>")

"""Financial statements (a statement of profit and loss, a balance sheet, a ten-year summary)
come out as one real table: every row's name with its values in their columns, never KPI
cards, headings or one-line number dumps.

  - a short reference column between the names and the values ("Note": "22A, 22B", "29(i)")
    and a dash for nil do not end the table;
  - rows with a name and no values (group names, names wrapped over lines) inside the table,
    and group names between the column names and the first values, stay in it;
  - a name wrapped over two lines is one row (values on its last or its first line);
  - a statement's sparse subtotal columns don't make it "not a table";
  - each column name sits over its own columns (a unit set over the last column stays there);
  - table column shading is not a chart;
  - a page the PDF turns (/Rotate 90) is read as shown; a document with no words at all
    doesn't crash extraction.
"""

from __future__ import annotations

import pymupdf

from app.extraction import layout
from app.extraction.pdf import PageData, Word, read_pages, text_layer_words
from app.extraction.schema_builder import extract

W, H = 595.0, 842.0
S = 8.0
META = {"company_name": "Acme Ltd", "report_type": "annual_report", "fiscal_year": 2026,
        "period": "fy", "currency": "INR", "reporting_unit": "₹ crore"}


def line(text, x, y, *, size=S, bold=False, right=None) -> list[Word]:
    """Words of `text` from x (or ending at `right`, right-aligned like a value)."""
    widths = [0.5 * size * len(t) for t in text.split()]
    gap = 0.3 * size
    if right is not None:
        x = right - sum(widths) - gap * (len(widths) - 1)
    out, cx = [], x
    for t, w in zip(text.split(), widths):
        out.append(Word(t, (cx, y, cx + w, y + size), 1.0, size, bold))
        cx += w + gap
    return out


def row(y, name, note, v26, v25, *, x=60):
    ws = line(name, x, y) if name else []
    if note:
        ws += line(note, 0, y, right=300)
    if v26:
        ws += line(v26, 0, y, right=420)
    if v25:
        ws += line(v25, 0, y, right=520)
    return ws


def page(words, number=1) -> PageData:
    return PageData(number, W, H, "text_layer", words, "test")


def statement_words():
    ws = line("For the year ended", 0, 100, right=420) + line("For the year ended", 0, 100, right=520)
    ws += line("Note", 0, 110, right=300) + line("31st March, 2026", 0, 110, right=420) + \
        line("31st March, 2025", 0, 110, right=520)
    ws += line("(₹ in Crores)", 0, 120, right=420) + line("(₹ in Crores)", 0, 120, right=520)
    y = 134
    spec = [
        ("Continuing Operations", None, None, None),
        ("I Revenue From Operations", "22A, 22B", "81640.11", "74238.13"),
        ("II Other Income", "23", "3287.18", "3454.97"),
        ("III Total Income (I+II)", None, "84927.29", "77693.10"),
        ("IV EXPENSES", None, None, None),
        ("Cost of materials consumed", None, "25939.49", "23440.61"),
        ("Changes in inventories of finished goods,", None, None, None),
        ("work-in-progress and intermediates", "24", "(2482.79)", "(640.50)"),
        ("VI Exceptional Items", "29(i)", "(183.87)", "527.96"),
        ("XI Exceptional Items of discontinued operations", "29(x)", "–", "15163.06"),
        ("XVII Earnings per share (₹ 1 each):", "29(ii)", None, None),
        ("For Continuing Operations", None, None, None),
        ("(a) Basic (in ₹)", None, "16.20", "16.07"),
        ("(b) Diluted (in ₹)", None, "16.19", "16.05"),
    ]
    for name, note, a, b in spec:
        ws += row(y, name, note, a, b)
        y += 10
    return ws


def tables(els):
    return [e for e in els if isinstance(e, layout.TableEl)]


def test_statement_is_one_table_with_note_column_nil_and_name_only_rows():
    els = layout.analyse_page(page(statement_words()), set(), S)
    ts = tables(els)
    assert len(ts) == 1, [type(e).__name__ for e in els]
    t = ts[0]
    assert layout.table_problems(t) == []
    assert not any(isinstance(e, layout.StatEl) for e in els)        # no KPI cards cut from their rows
    names = [" ".join(w.text for w in lab) for lab, _ in t.rows]
    cells = {" ".join(w.text for w in lab): [" ".join(w.text for w in c) if c else "" for c in cs] for lab, cs in t.rows}
    assert names[0] == "Continuing Operations"
    assert cells["I Revenue From Operations"] == ["22A, 22B", "81640.11", "74238.13"]
    assert cells["VI Exceptional Items"] == ["29(i)", "(183.87)", "527.96"]
    assert cells["XI Exceptional Items of discontinued operations"] == ["29(x)", "–", "15163.06"]
    assert cells["IV EXPENSES"] == ["", "", ""]                      # a group name stays its own row
    # a name wrapped over two lines, values on its last line, is one row
    assert cells["Changes in inventories of finished goods, work-in-progress and intermediates"] == \
        ["24", "(2482.79)", "(640.50)"]
    assert cells["(b) Diluted (in ₹)"] == ["", "16.19", "16.05"]
    # the unit is in the header, over the value columns, not over the note column
    unit_row = [(" ".join(w.text for w in c.words), c.colspan) for c in t.header_rows[-1]]
    assert unit_row == [("", 1), ("(₹ in Crores)", 1), ("(₹ in Crores)", 1)]


def test_name_wrapped_with_values_on_its_first_line_is_one_row():
    ws = line("FY25", 0, 100, right=420) + line("FY26", 0, 100, right=520)
    ws += row(112, "Total Income", None, "57434", "46460")
    ws += row(122, "Cash and cash equivalents and", None, "2747", "2595")
    ws += line("other bank balances", 60, 132)
    ws += row(142, "Total Assets", None, "54216", "62381")
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    names = [" ".join(w.text for w in lab) for lab, _ in t.rows]
    assert names == ["Total Income", "Cash and cash equivalents and other bank balances", "Total Assets"]


def test_unit_over_last_column_stays_over_it_and_period_row_with_corner_is_the_header():
    ws = line("(₹ in Crores)", 0, 90, right=520)
    ws += line("Year ended 31st March", 60, 100)
    for k, fy in enumerate(("FY22", "FY23", "FY24", "FY25", "FY26")):
        ws += line(fy, 0, 100, right=320 + 50 * k)
    for j, name in enumerate(("Gross Sales Value", "EBITDA", "PBT", "PAT")):
        ws += line(name, 60, 112 + 10 * j)
        for k in range(5):
            ws += line(str(1000 + 37 * k + j), 0, 112 + 10 * j, right=320 + 50 * k)
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    assert layout.table_problems(t) == []
    assert [" ".join(w.text for w in c.words) for c in t.header_rows[-1]] == ["FY22", "FY23", "FY24", "FY25", "FY26"]
    assert [(" ".join(w.text for w in c.words), c.colspan) for c in t.header_rows[0]] == [("", 4), ("(₹ in Crores)", 1)]
    assert " ".join(w.text for w in t.corner_words) == "Year ended 31st March"
    assert [" ".join(w.text for w in lab) for lab, _ in t.rows] == ["Gross Sales Value", "EBITDA", "PBT", "PAT"]


def test_sparse_subtotal_columns_and_group_names_over_first_values():
    """A balance sheet: a sub-item column, a subtotal column and a total column for each year,
    most cells empty; "ASSETS" / "Non-current assets" between the column names and the values."""
    ws = line("Note", 0, 100, right=250) + line("31st March, 2026", 0, 100, right=400) + \
        line("31st March, 2025", 0, 100, right=550)
    ws += line("ASSETS", 40, 112) + line("Non-current assets", 40, 122)
    cols26, cols25 = (320, 360, 400), (470, 510, 550)
    spec = [("(a) Property, Plant and Equipment", "3A", 1, "16501.73", "16446.08"),
            ("(b) Capital work-in-progress", "3B", 1, "1472.56", "1067.79"),
            ("(i) Investments", "4", 0, "19409.05", "20692.67"),
            ("(ii) Loans", "5", 0, "3.69", "6.28"),
            ("(iii) Others", "6", 0, "324.21", "1575.07"),
            ("(c) Other non-current assets", "7", 1, "1009.55", "912.12"),
            ("TOTAL ASSETS", None, 2, "88915.86", "84004.71")]
    y = 132
    for name, note, c, a, b in spec:
        ws += line(name, 40, y)
        if note:
            ws += line(note, 0, y, right=250)
        ws += line(a, 0, y, right=cols26[c]) + line(b, 0, y, right=cols25[c])
        if name == "(iii) Others":
            ws += line("19736.95", 0, y, right=cols26[1]) + line("22274.02", 0, y, right=cols25[1])
        if name == "(c) Other non-current assets":
            ws += line("42772.47", 0, y, right=cols26[2]) + line("44246.59", 0, y, right=cols25[2])
        y += 10
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    assert layout.table_problems(t) == []
    names = [" ".join(w.text for w in lab) for lab, _ in t.rows]
    assert names[:3] == ["ASSETS", "Non-current assets", "(a) Property, Plant and Equipment"]
    # the year's name is set over all three of its columns (the unnamed sub-item column joins it)
    assert [(" ".join(w.text for w in c.words), c.colspan) for c in t.header_rows[-1]] == \
        [("Note", 1), ("31st March, 2026", 3), ("31st March, 2025", 3)]


def test_column_shading_is_not_a_chart():
    """Coloured bands behind a statement's year columns (one cluster of shapes) don't make it a
    chart: its words are a sound table's rows."""
    ws = line("2026", 0, 100, right=420) + line("2025", 0, 100, right=520)
    names = ("Equity", "Net Worth", "Borrowings", "Provisions", "Total")
    for j, name in enumerate(names):
        ws += row(112 + 10 * j, name, None, f"{100 + j}.50", f"{90 + j}.25")
    region = (330.0, 70.0, 530.0, 190.0)              # the shaded bands' cluster (pdf._chart_regions)
    els = layout.analyse_page(PageData(1, W, H, "text_layer", ws, "test", chart_regions=[region]), set(), S)
    assert not any(isinstance(e, layout.ChartEl) for e in els)
    assert len(tables(els)) == 1


def test_turned_page_is_read_as_shown():
    doc = pymupdf.open()
    pg = doc.new_page(width=400, height=600)
    # set on the sheet running up the page, as a landscape table on a portrait sheet is; the PDF
    # tells viewers to turn the page a quarter turn, so it reads left to right as shown
    pg.insert_text((100, 500), "Key Ratios 2021", fontsize=12, rotate=90)
    pg.set_rotation(90)
    words, total, _bad = text_layer_words(pg)
    assert [w.text for w in words] == ["Key", "Ratios", "2021"]
    # in the shown page's space (600 wide x 400 tall), left to right on one line
    assert all(0 <= w.bbox[0] < w.bbox[2] <= pg.rect.width and 0 <= w.bbox[1] < w.bbox[3] <= pg.rect.height for w in words)
    assert words[0].bbox[0] < words[1].bbox[0] < words[2].bbox[0]
    assert abs(words[0].yc - words[2].yc) < 1
    assert read_pages(doc)[0].words


def test_control_characters_part_words():
    doc = pymupdf.open()
    pg = doc.new_page(width=400, height=600)
    pg.insert_text((50, 100), "\x07Equity instruments", fontsize=12)
    words, _t, _b = text_layer_words(pg)
    assert all("\x07" not in w.text for w in words)


def test_document_with_no_words_does_not_crash():
    doc = pymupdf.open()
    doc.new_page(width=400, height=600)
    schema, _art = extract(doc.tobytes(), dict(META))
    assert schema["sections"] is not None


def test_column_read_as_two_is_one_column_and_nameless_values_take_the_name_above():
    ws = line("30.06.2026", 0, 100, right=420) + line("30.06.2025", 0, 100, right=520)
    y = 112
    for j, (name, a, b) in enumerate((("Revenue", "29409.82", "23007.49"), ("Other income", "655.71", "682.21"),
                                       ("TOTAL INCOME", "30179.01", "23811.56"), ("Excise duty", "10408.93", "1634.56"))):
        ws += line(name, 60, y)
        # the bold total is set a little left of the column's other values
        ws += line(a, 0, y, right=420 - (9 if name.isupper() else 0)) + line(b, 0, y, right=520)
        y += 10
    ws += line("c) Changes in inventories of finished goods,", 60, y)
    ws += line("(957.34)", 0, y + 10, right=420) + line("97.99", 0, y + 10, right=520)
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    assert len(t.anchors) == 2 and layout.table_problems(t) == []
    cells = {" ".join(w.text for w in lab): [" ".join(w.text for w in c) if c else "" for c in cs] for lab, cs in t.rows}
    assert cells["TOTAL INCOME"] == ["30179.01", "23811.56"]
    assert cells["c) Changes in inventories of finished goods,"] == ["(957.34)", "97.99"]


def test_rows_set_apart_start_a_group():
    ws = line("Q2 FY27", 0, 100, right=420) + line("Q2 FY26", 0, 100, right=520)
    y = 112
    for name, a, b, extra in (("Gross Revenue", "30431", "21047", 0), ("Net revenue", "20454", "19455", 0),
                              ("EBITDA", "5645", "6695", 0), ("PAT (bei)", "4249", "5121", 0),
                              ("Exceptional Item", "-26", "88", 8), ("PBT", "5695", "6979", 8), ("PAT", "4229", "5187", 0)):
        y += extra
        ws += row(y, name, None, a, b)
        y += 11
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    names = [" ".join(w.text for w in lab) for lab, _ in t.rows]
    assert [names[k] for k in t.group_starts] == ["Exceptional Item", "PBT"]


def test_wrapped_name_ending_just_short_of_the_note_column_stays_in_the_table():
    """A long row name wrapped with no values on its first line, that line ending right before the
    Note column ("(B) total outstanding dues of creditors other" / "than micro and small enterprises
    4925.93"), is still a row name: the table runs on to its last row instead of ending there."""
    ws = line("As at 2026", 0, 100, right=420) + line("As at 2025", 0, 100, right=520)
    ws += row(112, "(iii) Trade Payables", "19", None, None)
    ws += row(122, "(A) total dues of micro and small enterprises", None, "345.97", "178.26")
    note_left = min(w.bbox[0] for w in row(0, None, "15", None, None))
    ws += line("(B) total outstanding dues of creditors other", 0, 132, right=note_left - 1)
    ws += row(142, "than micro and small enterprises", None, "4925.93", "4311.67", x=72)
    ws += row(152, "(iv) Other financial liabilities", "15", "1598.79", "1391.41")
    ws += row(162, "TOTAL EQUITY AND LIABILITIES", None, "88915.86", "84004.71")
    els = layout.analyse_page(page(ws), set(), S)
    ts = tables(els)
    assert len(ts) == 1 and not any(isinstance(e, layout.ChartEl) for e in els), [type(e).__name__ for e in els]
    names = [" ".join(w.text for w in lab) for lab, _ in ts[0].rows]
    assert "(B) total outstanding dues of creditors other" in " ".join(names)
    assert names[-1] == "TOTAL EQUITY AND LIABILITIES"


def _render(src: str, **ctx) -> str:
    from app.render import site
    return site._ENV.from_string(src).render(**ctx)


def test_heading_line_in_the_front_section_is_h2_and_in_a_section_h3():
    """A heading-like line in the front section (no heading of its own, right under the page's
    h1) is an h2, so the outline skips no level; inside a headed section it stays one level below."""
    b = {"id": "b1", "type": "paragraph", "runs": [{"t": "KEY RATIOS (STANDALONE)"}], "source": {"page": 1}}
    src = '{% from "_document.html" import doc_block with context %}'
    ctx = dict(b=b, figures={}, sec={"id": "s1", "heading": None, "type": "other"}, heading_ids={"b1"},
               index_links={}, qparts={})
    front = _render(src + "{{ doc_block(b, figures, sec, 'h2') }}", **ctx)
    inner = _render(src + "{{ doc_block(b, figures, sec) }}", **ctx)
    assert front.startswith('<h2 class="doc-h">') and "KEY RATIOS (STANDALONE)</h2>" in front
    assert inner.startswith('<h3 class="doc-h">')


def test_table_in_a_section_with_no_heading_gets_no_invented_caption():
    """A table's caption is its section's heading or its own caption, never a section-type label
    ("Overview") the page doesn't print."""
    b = {"id": "b2", "type": "table", "rows": [{"label": [{"t": "Equity"}], "label_text": "Equity",
                                                 "cells": [{"runs": [{"t": "378"}]}]}],
         "header_rows": [], "columns": [{"label": "2009"}], "unit": None, "caption": None, "corner": None}
    src = '{% from "_macros.html" import table with context %}{{ table(b, figures, sec, m) }}'
    bare = _render(src, b=b, figures={}, sec={"id": "s1", "heading": None, "type": "other"}, m={})
    assert "<caption" not in bare and "Overview" not in bare and "aria-labelledby" not in bare
    headed = _render(src, b=b, figures={}, sec={"id": "s1", "heading": [{"t": "Key Ratios"}], "type": "other"}, m={})
    assert '<caption id="b2-cap" class="cap-sr">' in headed and "Key Ratios" in headed and 'aria-labelledby="b2-cap"' in headed

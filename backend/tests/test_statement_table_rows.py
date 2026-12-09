"""A statement page's table stays one table, every row in the PDF's order:

  - a group numbered with a bare number set before its name ("1  Non-current assets",
    "2  Current assets") is a row of the table, not a value: the table neither ends there nor
    gets a column of 1, 2, 3; a sub-group name with no values ("(i) Financial Assets") stays a
    row inside it, so the rest of the balance sheet is never cut off into pieces;
  - a section row ("1. Segment Revenue", "EXPENSES") stays its own row: the next line's letter
    number ("a) FMCG - Cigarettes") opens an item, it doesn't carry the line above on;
  - a name wrapped over two lines whose note number sits on its second line ("… of ₹ 1/-  1253.05"
    / "each)  13") is one row, as is a name whose row number and values are set between its two
    lines ("Income tax relating to items that will not be reclassified" / "(ii)  23.44" / "to
    profit or loss");
  - a numbered note ("(2)  The business groups comprise …") and a list of names and descriptions
    with a dash between them hold no figures: they are text, not a table.
"""

from __future__ import annotations

import re

import pytest

from app.extraction import layout
from app.extraction.pdf import PageData, Word

W, H = 612.0, 792.0
S = 8.0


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


def page(words) -> PageData:
    return PageData(1, W, H, "text_layer", words, "test")


def tables(els):
    return [e for e in els if isinstance(e, layout.TableEl)]


def names(t):
    return [" ".join(w.text for w in lab) for lab, _ in t.rows]


def cells(t):
    return {" ".join(w.text for w in lab): [" ".join(w.text for w in c) if c else "" for c in cs] for lab, cs in t.rows}


def balance_sheet_words():
    """A balance sheet: a column of group letters/numbers (A, 1, 2) left of the names, sub-items
    indented under name-only sub-groups, two year columns."""
    ws = line("As at 30th September, 2026", 0, 60, right=430) + line("As at 31st March, 2026", 0, 60, right=520)
    ws += line("A", 50, 74) + line("ASSETS", 70, 74)
    spec = [  # (number, name, indent, 2026, 2025)
        ("1", "Non-current assets", 70, None, None),
        (None, "(a) Property, Plant and Equipment", 80, "20010.38", "17471.20"),
        (None, "(b) Capital work-in-progress", 80, "1924.26", "1499.41"),
        (None, "(c) Goodwill", 80, "1514.65", "993.29"),
        (None, "(d) Financial Assets", 80, None, None),
        (None, "(i) Investments", 96, "7475.13", "12089.55"),
        (None, "(ii) Loans", 96, "3.66", "4.87"),
        (None, "(e) Other non-current assets", 80, "1291.44", "1088.45"),
        (None, "Non-current assets", 250, "42930.80", "43083.97"),
        ("2", "Current assets", 70, None, None),
        (None, "(a) Inventories", 80, "22975.37", "18622.96"),
        (None, "(b) Financial Assets", 80, None, None),
        (None, "(i) Investments", 96, "17509.81", "20750.64"),
        (None, "(ii) Trade receivables", 96, "4753.79", "3922.86"),
        (None, "Current assets", 250, "53424.72", "50708.41"),
        (None, "Total Assets", 250, "96355.52", "93792.38"),
    ]
    y = 84
    for num, name, x, a, b in spec:
        if num:
            ws += line(num, 52, y)
        ws += line(name, x, y)
        if a:
            ws += line(a, 0, y, right=430) + line(b, 0, y, right=520)
        y += 10
    return ws


def test_numbered_groups_and_name_only_sub_groups_keep_the_balance_sheet_one_table():
    els = layout.analyse_page(page(balance_sheet_words()), set(), S)
    ts = tables(els)
    assert len(ts) == 1, [type(e).__name__ for e in els]
    t = ts[0]
    assert layout.table_problems(t) == []
    assert not any(isinstance(e, layout.ChartEl) for e in els)     # no piece of it shown as a picture
    assert len(t.anchors) == 2                                     # no column of group numbers 1, 2
    assert names(t) == ["A ASSETS", "1 Non-current assets", "(a) Property, Plant and Equipment",
                        "(b) Capital work-in-progress", "(c) Goodwill", "(d) Financial Assets", "(i) Investments",
                        "(ii) Loans", "(e) Other non-current assets", "Non-current assets", "2 Current assets",
                        "(a) Inventories", "(b) Financial Assets", "(i) Investments", "(ii) Trade receivables",
                        "Current assets", "Total Assets"]
    c = cells(t)
    assert c["2 Current assets"] == ["", ""]
    assert c["(ii) Trade receivables"] == ["4753.79", "3922.86"]
    assert c["Total Assets"] == ["96355.52", "93792.38"]


def test_a_number_before_a_name_is_never_a_value_but_a_value_after_it_is():
    a, b = line("2", 52, 100), line("Current assets", 70, 100)
    segs = [layout.Segment(a), layout.Segment(b)]
    assert layout._item_number(segs, 0)
    assert layout.Row(segs).numeric == []
    # an amount is no item number ("1253.05", "(72.58)"), nor is a number after the name
    for amount in ("1253.05", "(72.58)", "12%"):
        assert not layout._item_number([layout.Segment(line(amount, 52, 100)), layout.Segment(b)], 0)
    v = layout.Segment(line("17", 400, 100))
    assert layout.Row([layout.Segment(b), v]).numeric == [v]


def test_section_row_stays_its_own_row_above_a_lettered_item():
    ws = line("3 Months", 0, 60, right=430) + line("6 Months", 0, 60, right=520)
    ws += line("1. Segment Revenue", 50, 74, bold=True)
    ws += line("a) FMCG - Cigarettes", 60, 84) + line("16237.11", 0, 84, right=430) + line("32833.78", 0, 84, right=520)
    ws += line("- Others", 90, 94) + line("7218.36", 0, 94, right=430) + line("13906.26", 0, 94, right=520)
    ws += line("b) Agri Business", 60, 104) + line("4550.60", 0, 104, right=430) + line("12688.41", 0, 104, right=520)
    ws += line("EXPENSES", 50, 114)
    ws += line("a) Cost of materials consumed", 60, 123) + line("7729.01", 0, 123, right=430) + line("14711.16", 0, 123, right=520)
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    assert names(t) == ["1. Segment Revenue", "a) FMCG - Cigarettes", "- Others", "b) Agri Business", "EXPENSES",
                        "a) Cost of materials consumed"]
    assert cells(t)["1. Segment Revenue"] == ["", ""]
    assert cells(t)["EXPENSES"] == ["", ""]


def test_letter_numbers_are_marks_and_words_are_not():
    for mark in ("a)", "(b)", "iv)", "(viii)", "c."):
        assert layout._letter_mark(mark), mark
    for word in ("each)", "etc)", "and", "work-in-progress", "(ab"):
        assert not layout._letter_mark(word), word
    assert layout._continues("work-in-progress and intermediates")
    assert layout._continues("each)")
    assert not layout._continues("a) FMCG - Cigarettes")


def test_wrapped_name_with_its_note_number_on_the_second_line_is_one_row():
    ws = line("Note", 0, 60, right=250) + line("Q2 FY27", 0, 60, right=430) + line("Q2 FY26", 0, 60, right=520)
    ws += line("TOTAL COMPREHENSIVE INCOME", 50, 74) + line("12", 0, 74, right=250) + \
        line("4096.24", 0, 74, right=430) + line("5051.18", 0, 74, right=520)
    ws += line("PAID UP EQUITY SHARE CAPITAL (Ordinary Shares of ₹ 1/-", 50, 84) + \
        line("1253.05", 0, 84, right=430) + line("1252.71", 0, 84, right=520)
    ws += line("each)", 50, 92) + line("13", 0, 92, right=250)
    ws += line("RESERVES EXCLUDING REVALUATION RESERVES", 50, 102) + line("14", 0, 102, right=250) + \
        line("71254.35", 0, 102, right=520)
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    c = cells(t)
    assert "each)" not in c
    assert c["PAID UP EQUITY SHARE CAPITAL (Ordinary Shares of ₹ 1/- each)"] == ["13", "1253.05", "1252.71"]
    assert names(t)[-1] == "RESERVES EXCLUDING REVALUATION RESERVES"


def test_row_number_and_values_set_between_the_names_two_lines_make_one_row():
    ws = line("Q2 FY27", 0, 60, right=430) + line("Q2 FY26", 0, 60, right=520)
    ws += line("A (i) Items that will not be reclassified to profit or loss", 35, 74) + \
        line("(179.03)", 0, 74, right=430) + line("(96.23)", 0, 74, right=520)
    ws += line("Income tax relating to items that will not be reclassified", 52, 86.5)
    ws += line("(ii)", 34, 90.5) + line("23.44", 0, 90.5, right=430) + line("12.88", 0, 90.5, right=520)
    ws += line("to profit or loss", 52, 94.7)
    ws += line("B (i) Items that will be reclassified to profit or loss", 35, 107) + \
        line("(26.80)", 0, 107, right=430) + line("(138.62)", 0, 107, right=520)
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    assert names(t) == ["A (i) Items that will not be reclassified to profit or loss",
                        "(ii) Income tax relating to items that will not be reclassified to profit or loss",
                        "B (i) Items that will be reclassified to profit or loss"]
    assert cells(t)[names(t)[1]] == ["23.44", "12.88"]


def test_numbered_note_and_dash_separated_descriptions_are_a_text_table_not_figures():
    """The note's number is no value, and names with a dash and a description lined up on each line
    are a two-column table of words (names, descriptions in reading order), never a figures table
    (its only "values" would be dashes) nor loose paragraphs."""
    ws = line("(2)", 30, 128) + line("The business groups comprise the following :", 63, 128)
    rows = [("FMCG : Cigarettes", "Cigarettes, Cigars etc."),
            ("Paperboards, Paper & Packaging", "Paperboards, Paper including Specialty Paper & Packaging."),
            ("Agri Business", "Agri commodities such as wheat, rice, spices and potato."),
            ("Others", "Information Technology services; Fresh Food etc.")]
    y = 147
    for name, desc in rows:
        ws += line(name, 63, y) + line("-", 216, y) + line(desc, 276, y)
        y += 20
    ws += line(": Others", 100, y) + line("-", 216, y)                 # a name whose description wraps under it
    ws += line("Branded Packaged Foods Businesses (Staples & Meals;", 276, y + 7) + line("Snacks; Dairy & Beverages).", 276, y + 16)
    els = layout.analyse_page(page(ws), set(), S)
    assert not any(isinstance(e, layout.ChartEl) for e in els)
    t = tables(els)[0]
    assert t.text_cells and layout.table_problems(t) == []
    assert names(t) == ["FMCG : Cigarettes", "Paperboards, Paper & Packaging", "Agri Business", "Others", ": Others"]
    assert cells(t)["Agri Business"] == ["Agri commodities such as wheat, rice, spices and potato."]
    assert cells(t)[": Others"] == ["Branded Packaged Foods Businesses (Staples & Meals; Snacks; Dairy & Beverages)."]
    text = [" ".join(w.text for w in e.words) for e in els if isinstance(e, layout.TextEl)]
    # (the note's number reads with its text: one line, "(2) The business groups …")
    assert "(2) The business groups comprise the following :" in text and not any(tx in ("-", "(2)") for tx in text)
    # fewer than three such lines are just text
    few = line("Agri Business", 63, 147) + line("-", 216, 147) + line("Agri commodities.", 276, 147)
    assert not tables(layout.analyse_page(page(few), set(), S))


def test_a_text_table_renders_its_descriptions_as_text():
    from app.render import site
    b = {"id": "b3", "type": "table", "text": True, "header_rows": [], "columns": [{"label": ""}], "unit": None,
         "caption": None, "rows": [{"label": [{"t": "Agri Business"}], "label_text": "Agri Business",
                                     "cells": [{"runs": [{"t": "Agri commodities such as wheat."}]}]}]}
    src = '{% from "_macros.html" import table with context %}{{ table(b, figures, sec, m) }}'
    html = site._ENV.from_string(src).render(b=b, figures={}, sec={"id": "s1", "heading": None, "type": "other"}, m={})
    assert 'class="t-text"' in html and '<th scope="col"></th>' not in html      # no empty header band
    assert "table.t-text td{text-align:left;white-space:normal}" in site.BASE_CSS

def header(t):
    return [[(" ".join(w.text for w in c.words), c.colspan) for c in hr] for hr in t.header_rows]


def results_header_words(group_gap: float = 6.0):
    """A results statement's column names, each over four or five lines, under a unit line and
    a name set over all the columns ("CONSOLIDATED", a little apart from the names)."""
    rights = (300, 360, 420, 480)
    ws = line("(₹ in Crores)", 0, 40, right=480)
    ws += line("CONSOLIDATED", 330, 50)                       # centred over 260..480
    y = 58 + group_gap
    ws += line("Corresponding", 0, y, right=360)
    ws += line("Particulars", 50, y + 9)
    for r in rights:
        ws += line("3 Months", 0, y + 9, right=r) + line("ended", 0, y + 18, right=r)
    ws += line("30.09.2026", 0, y + 27, right=300) + line("30.09.2025", 0, y + 27, right=360) + \
        line("30.06.2026", 0, y + 27, right=420) + line("31.03.2026", 0, y + 27, right=480)
    for r in rights:
        ws += line("(Unaudited)", 0, y + 36, right=r)
    yb = y + 50
    for k, name in enumerate(("Revenue from operations", "Other income", "Total income")):
        ws += line(name, 50, yb + 10 * k)
        for j, r in enumerate(rights):
            ws += line(f"{1000 + 37 * k + j}.25", 0, yb + 10 * k, right=r)
    return ws


def test_a_column_name_over_several_lines_is_one_header_cell():
    t = tables(layout.analyse_page(page(results_header_words()), set(), S))[0]
    assert layout.table_problems(t) == []
    assert header(t) == [
        [("(₹ in Crores)", 4)],
        [("CONSOLIDATED", 4)],
        [("3 Months ended 30.09.2026 (Unaudited)", 1), ("Corresponding 3 Months ended 30.09.2025 (Unaudited)", 1),
         ("3 Months ended 30.06.2026 (Unaudited)", 1), ("3 Months ended 31.03.2026 (Unaudited)", 1)]]
    assert " ".join(w.text for w in t.corner_words) == "Particulars"


def test_name_over_two_columns_heads_the_names_stacked_under_it():
    ws = line("As at 31st March, 2026", 0, 60, right=430) + line("As at 31st March, 2025", 0, 60, right=560)
    ws += line("Face Value", 0, 60, right=290) + line("(Fully Paid", 0, 69, right=290)
    ws += line("(₹ in", 0, 69, right=430) + line("(₹ in", 0, 69, right=560)
    ws += line("Number", 0, 73, right=370) + line("Number", 0, 73, right=500)
    ws += line("otherwise)", 0, 78, right=290) + line("Crores)", 0, 78, right=430) + line("Crores)", 0, 78, right=560)
    for k, (name, a, b, c, d) in enumerate((("Zero Coupon Stock 2026", "31,17,000", "28.84", "31,17,000", "27.01"),
                                            ("Zero Coupon Stock 2027", "48,54,400", "44.22", "48,54,400", "41.37"),
                                            ("Government Stock 2035", "25,00,000", "24.01", "–", "–"))):
        y = 92 + 10 * k
        ws += line(name, 40, y) + line("100", 0, y, right=290) + line(a, 0, y, right=370) + line(b, 0, y, right=430) + \
            line(c, 0, y, right=500) + line(d, 0, y, right=560)
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    assert header(t) == [
        [("", 1), ("As at 31st March, 2026", 2), ("As at 31st March, 2025", 2)],
        [("Face Value (Fully Paid otherwise)", 1), ("Number", 1), ("(₹ in Crores)", 1), ("Number", 1), ("(₹ in Crores)", 1)]]


def test_group_name_set_between_columns_stays_its_own_row():
    """"Previous GAAP" centred over a block of years, lined up with none of them, names the block:
    it is not stacked onto one year's name."""
    ws = line("Previous GAAP", 330, 50)
    years = ("2012", "2013", "2014", "2015")
    for k, yr in enumerate(years):
        ws += line(yr, 0, 60, right=300 + 60 * k)
    for j, name in enumerate(("Net Worth", "EBITDA", "PAT")):
        ws += line(name, 40, 72 + 10 * j)
        for k in range(4):
            ws += line(f"{100 + 7 * j + k}.5", 0, 72 + 10 * j, right=300 + 60 * k)
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    assert [c for c, _ in header(t)[-1]] == list(years)
    assert len(t.header_rows) == 2 and any(c == "Previous GAAP" for c, _ in header(t)[0])


def test_name_line_ending_on_a_comma_carries_on_into_the_next_line_whatever_its_first_letter():
    ws = line("2026", 0, 60, right=430) + line("2025", 0, 60, right=520)
    ws += line("Purchase of current investments", 50, 72) + line("(59977.83)", 0, 72, right=430) + \
        line("(59302.87)", 0, 72, right=520)
    ws += line("Purchase of property, plant and equipment, Intangibles,", 50, 84)
    ws += line("ROU asset etc.", 50, 93) + line("(2069.30)", 0, 93, right=430) + line("(1788.64)", 0, 93, right=520)
    ws += line("Sale of investments", 50, 105) + line("1500.00", 0, 105, right=430) + line("1400.00", 0, 105, right=520)
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    assert names(t) == ["Purchase of current investments",
                        "Purchase of property, plant and equipment, Intangibles, ROU asset etc.", "Sale of investments"]
    assert not layout._open_ended("Total Assets") and layout._open_ended("Investments (at fair value")


def test_a_wider_line_printed_under_a_name_is_that_names_next_line_not_a_group_over_it():
    """"As at" right over a year's total column, "31st March, 2026" under it over the year's sub-item
    and total columns: one name, "As at 31st March, 2026", over both — not "31st March" above "As at"."""
    ws = []
    for yr, right in (("2026", 400), ("2025", 550)):
        ws += line("As at", 0, 60, right=right) + line(f"31st March, {yr}", right - 60, 70)
    cols26, cols25 = (360, 400), (510, 550)
    for k, (name, c) in enumerate((("(i) Investments", 0), ("(ii) Loans", 0), ("(a) Property, Plant and Equipment", 1),
                                   ("(b) Goodwill", 1))):
        y = 84 + 10 * k
        ws += line(name, 40, y) + line(f"{1000 + k}.50", 0, y, right=cols26[c]) + line(f"{900 + k}.25", 0, y, right=cols25[c])
        if k == 1:              # the sub-items' subtotal, set in the total column on their last row
            ws += line("2001.00", 0, y, right=cols26[1]) + line("1801.25", 0, y, right=cols25[1])
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    assert [c for c, _ in header(t)[-1] if c] == ["As at 31st March, 2026", "As at 31st March, 2025"]
    assert not any(c == "31st March, 2026" for row in header(t) for c, _ in row)


def test_a_stacked_column_name_keeps_its_printed_lines_on_the_web_page():
    """The web header cell breaks where the PDF's name does, so the column is as narrow as printed
    (run into one line, seven such names made the table twice the page's width)."""
    from app.extraction.schema_builder import Builder
    from app.render import site
    words = results_header_words()
    p = page(words)
    t = tables(layout.analyse_page(p, set(), S))[0]
    meta = {"company_name": "Acme Ltd", "report_type": "annual_report", "fiscal_year": 2026, "period": "fy",
            "currency": "INR", "reporting_unit": "₹ crore", "reporting_unit_canonical": "crore"}
    b = Builder(meta, [p])
    block = b.table_block(t, 1, "s1", "b1")
    last = block["header_rows"][-1]
    texts = ["".join(b.figures[r["f"]]["raw"] if "f" in r else r["t"] for r in c["runs"]) for c in last]
    assert texts[1] == "Corresponding\n3 Months\nended\n30.09.2025\n(Unaudited)"
    src = '{% from "_macros.html" import table with context %}{{ table(b, figures, sec, m) }}'
    html = site._ENV.from_string(src).render(b=block, figures=b.figures, sec={"id": "s1", "heading": None, "type": "other"}, m={})
    assert "Corresponding\n3 Months\nended\n30.09.2025\n(Unaudited)" in re.sub(r"<[^>]+>", "", html)
    # the header cell honours those breaks and wraps a long line rather than widening its column
    assert "white-space:pre-line" in re.search(r"thead th\{[^}]*\}", site.BASE_CSS).group(0)


def test_a_column_name_spans_the_columns_its_drawn_frame_holds():
    """A year's name between the lines drawn down the table either side of that year's sub-item
    and total columns spans both (a cash flow statement); a group name in a drawn box spans the
    years under the box (Previous GAAP / Ind AS). A box round a whole row of names names none."""
    from dataclasses import replace
    ws = []
    for yr, right in (("2026", 430), ("2025", 520)):
        ws += line("Half year ended", 0, 60, right=right) + line(f"30th Sept, {yr}", 0, 69, right=right)
    rows = [("Depreciation", 0, "491.00", "434.00"), ("Finance costs", 0, "38.27", "20.05"),
            ("Operating profit", 1, "6100.10", "5900.20"), ("Inventories", 0, "(180.69)", "(1.74)"),
            ("Cash generated", 1, "5200.30", "4800.40")]
    sub, tot = (385, 475), (430, 520)
    for k, (name, c, a, b) in enumerate(rows):
        y = 84 + 10 * k
        ws += line(name, 130, y) + line(a, 0, y, right=(sub, tot)[c][0]) + line(b, 0, y, right=(sub, tot)[c][1])
        if c:
            ws += line("1.00", 0, y, right=385) + line("2.00", 0, y, right=475)
    p = replace(page(ws), dividers=[(343, 55, 344, 140), (432, 55, 433, 140), (521, 55, 522, 140)])
    t = tables(layout.analyse_page(p, set(), S))[0]
    assert len(t.anchors) == 4
    assert header(t) == [[("Half year ended 30th Sept, 2026", 2), ("Half year ended 30th Sept, 2025", 2)]]

    ws = line("Previous GAAP", 330, 50) + line("Ind AS", 470, 50)
    years = ("2012", "2013", "2014", "2015")
    for k, yr in enumerate(years):
        ws += line(yr, 0, 60, right=300 + 60 * k)
    for j, name in enumerate(("Net Worth", "EBITDA", "PAT")):
        ws += line(name, 40, 72 + 10 * j)
        for k in range(4):
            ws += line(f"{100 + 7 * j + k}.5", 0, 72 + 10 * j, right=300 + 60 * k)
    boxes = [(30, 48, 388, 59), (392, 48, 500, 59), (30, 59, 500, 69)]    # the two groups' boxes, the years' row
    t = tables(layout.analyse_page(replace(page(ws), boxes=boxes), set(), S))[0]
    assert header(t) == [[("Previous GAAP", 2), ("Ind AS", 2)], [(y, 1) for y in years]]
    # without the boxes nothing says how far each group runs: the names stay a row of their own
    t0 = tables(layout.analyse_page(page(ws), set(), S))[0]
    assert header(t0) != header(t)


def test_values_centred_in_their_column_stay_in_it():
    """A face-value column centres its values ("10", "1,000", "1,00,000"): the widest ends well past
    the edge the narrow ones set, and is still that column's value, not part of the row's name."""
    ws = line("Face Value", 0, 60, right=300) + line("Number", 0, 60, right=380) + line("₹ Crores", 0, 60, right=440)
    spec = [("Aditya Birla Mutual Fund", "10", "2,19,98,900", "28.02"), ("Nippon India Mutual Fund", "10", "1,49,99,250", "19.40"),
            ("Power Finance Bond 2030", "1,00,000", "5,000", "48.96"), ("SIDBI Bond 2028", "1,00,000", "15,000", "147.96"),
            ("Edelweiss Mutual Fund", "1,000", "28,65,706", "447.56"), ("HDFC Mutual Fund", "10", "7,61,50,000", "96.21")]
    for k, (name, fv, num, amt) in enumerate(spec):
        y = 72 + 10 * k
        w = 0.5 * S * len(fv)
        ws += line(name, 40, y) + line(fv, 296 - w / 2, y) + line(num, 0, y, right=380) + line(amt, 0, y, right=440)
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    assert layout.table_problems(t) == []
    assert cells(t)["Power Finance Bond 2030"] == ["1,00,000", "5,000", "48.96"]
    assert names(t)[2] == "Power Finance Bond 2030"


def test_column_names_ending_in_years_are_the_header_not_a_row_of_values():
    """"As at 31st March, | 2024" over one column, "Additions" over the next: the line of column
    names holds years, and is still the header; the section name under it is the first group row."""
    rights = (300, 360, 420)
    ws = line("As at", 0, 60, right=300) + line("As at", 0, 60, right=420)
    ws += line("31st March,", 0, 69, right=300) + line("31st March,", 0, 69, right=420)
    ws += line("Particulars", 40, 78) + line("2024", 0, 78, right=300) + line("Additions", 0, 78, right=360) + \
        line("2025", 0, 78, right=420)
    ws += line("3A. Property, Plant and Equipment", 40, 92)
    for k, name in enumerate(("Land", "Buildings", "Vehicles")):
        y = 102 + 10 * k
        ws += line(name, 40, y)
        for j, r in enumerate(rights):
            ws += line(f"{1000 + 37 * k + j}.14", 0, y, right=r)
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    assert layout.table_problems(t) == []
    assert [c for c, _ in header(t)[-1]] == ["As at 31st March, 2024", "Additions", "As at 31st March, 2025"]
    assert names(t)[0] == "3A. Property, Plant and Equipment"
    assert " ".join(w.text for w in t.corner_words) == "Particulars"


def test_a_second_table_under_the_same_column_names_joins_the_first():
    """Two notes on one page under one row of column names ("5. Loans", then "6. Other Financial
    Assets"): the second has no names of its own and its values stand in the first one's columns,
    so it is the same table, the note's title a group row; a second table in other columns is not."""
    rights = (380, 431, 485, 536)
    ws = []
    for r, nm in zip(rights, ("Current", "Non-Current", "Current", "Non-Current")):
        ws += line(nm, 0, 60, right=r)
    ws += line("5. Loans", 34, 74)
    for k, name in enumerate(("Employees", "TOTAL")):
        ws += line(name, 51, 86 + 10 * k) + [w for j, r in enumerate(rights) for w in line(f"{7 + j}.95", 0, 86 + 10 * k, right=r)]
    ws += line("6. Other Financial Assets", 34, 150)
    for k, name in enumerate(("Security Deposits", "Other Receivables", "TOTAL")):
        ws += line(name, 51, 166 + 10 * k) + [w for j, r in enumerate(rights) for w in line(f"{26 + j}.78", 0, 166 + 10 * k, right=r)]
    els = layout.analyse_page(page(ws), set(), S)
    ts = tables(els)
    assert len(ts) == 1 and not any(isinstance(e, layout.ChartEl) for e in els)
    assert names(ts[0]) == ["5. Loans", "Employees", "TOTAL", "6. Other Financial Assets", "Security Deposits",
                            "Other Receivables", "TOTAL"]
    assert [c for c, _ in header(ts[0])[-1]] == ["Current", "Non-Current", "Current", "Non-Current"]
    # values in other columns: a table of its own
    other = ws[: len(ws)] + line("7. Inventories", 34, 220) + line("Raw materials", 51, 232) + line("100.00", 0, 232, right=300) + \
        line("Finished goods", 51, 242) + line("200.00", 0, 242, right=300)
    assert len([t for t in tables(layout.analyse_page(page(other), set(), S))]) + \
        sum(1 for e in layout.analyse_page(page(other), set(), S) if isinstance(e, layout.ChartEl)) == 2


def test_a_cash_flow_with_its_sub_items_and_totals_in_rows_of_their_own_is_a_table():
    """Each year has a sub-item column and a total column under one name (the lines drawn down the
    table frame them); the sub-items sit in rows of their own and the total in the row under them,
    so a year's two columns never share a row. Each column still shares rows with the same column
    of the other year: a statement, not offset rows."""
    from dataclasses import replace
    ws = line("2026", 0, 60, right=448) + line("2025", 0, 60, right=553)
    spec = [("Proceeds from issue of share capital", "404.85", None, "797.33", None),
            ("Repayment of borrowings", "(41.52)", None, "(1.52)", None),
            ("Interest paid", "(49.94)", None, "(44.84)", None),
            ("Dividend paid", "(17967.58)", None, "(17496.65)", None),
            ("NET CASH USED IN FINANCING ACTIVITIES", None, "(17654.19)", None, "(16745.81)"),
            ("OPENING CASH AND CASH EQUIVALENTS", None, "222.41", None, "198.07")]
    for k, (name, a, b, c, d) in enumerate(spec):
        y = 72 + 10 * k
        ws += line(name, 51, y)
        for v, r in ((a, 400), (b, 448), (c, 502), (d, 553)):
            if v:
                ws += line(v, 0, y, right=r)
    framed = replace(page(ws), dividers=[(340, 55, 341, 140), (452, 55, 453, 140), (557, 55, 558, 140)])
    els = layout.analyse_page(framed, set(), S)
    t = tables(els)[0]
    assert layout.table_problems(t) == [] and not any(isinstance(e, layout.ChartEl) for e in els)
    assert header(t) == [[("2026", 2), ("2025", 2)]]
    assert cells(t)["Dividend paid"] == ["(17967.58)", "", "(17496.65)", ""]
    assert cells(t)["OPENING CASH AND CASH EQUIVALENTS"] == ["", "222.41", "", "198.07"]


def test_a_schedule_whose_face_values_read_as_two_columns_keeps_its_column_names_and_group_rows():
    """A schedule of investments: the face-value column holds short values ("100") and long ones
    ("10,00,000") set a few points apart, first read as two columns and then joined into one. Its
    group names ("9. Current Investments", "Quoted", "Government of India Stock") sit between the
    column names and the first values. They are looked for with the columns as they finally stand,
    so the column names are found: one table under its names, every row from the note's title to
    "Carried over", never a picture of the page with loose year columns."""
    ws = line("Face Value", 279, 120) + line("As at 31st March, 2026", 0, 120, right=427) + \
        line("As at 31st March, 2025", 0, 120, right=534)
    ws += line("(Fully Paid)", 279, 131) + line("Number", 0, 131, right=382) + line("(₹ in Crores)", 0, 131, right=430) + \
        line("Number", 0, 131, right=490) + line("(₹ in Crores)", 0, 131, right=538)
    ws += line("9. Current Investments (at fair value)", 38, 146) + line("Quoted", 47, 157) + \
        line("Government of India Stock", 61, 168)
    spec = [("6.01% - Stock - 2030", "100", "40,00,000", "38.93", "–", "–"),
            ("6.33% - Stock - 2035", "100", "55,00,000", "52.83", "–", "–"),
            ("5.70% - Series 22 D", "10,00,000", "–", "–", "2,800", "275.19"),
            ("7.25% - Series 23 C", "10,00,000", "–", "–", "1,000", "98.75"),
            ("7.48% - Series 25 G", "1,00,000", "25,000", "243.99", "–", "–"),
            ("8.46% - Series P016", "1,00,00,000", "50", "50.08", "–", "–")]
    y = 181
    for name, fv, a, b, c, d in spec:
        ws += line(name, 61, y)
        for v, r in ((fv, 304 if len(fv) <= 3 else 316), (a, 382), (b, 430), (c, 490), (d, 538)):
            ws += line(v, 0, y, right=r)
        y += 11
    ws += line("Carried over", 200, y + 4) + line("1760.66", 0, y + 4, right=430) + line("487.57", 0, y + 4, right=538)
    els = layout.analyse_page(page(ws), set(), S)
    assert not any(isinstance(e, layout.ChartEl) for e in els)
    [t] = tables(els)
    assert layout.table_problems(t) == []
    assert names(t)[0] == "9. Current Investments (at fair value)" and names(t)[-1] == "Carried over"
    assert cells(t)["Carried over"] == ["", "", "1760.66", "", "487.57"]
    assert cells(t)["6.01% - Stock - 2030"][0] == "100" and cells(t)["5.70% - Series 22 D"][0] == "10,00,000"
    heads = [" ".join(w.text for w in c.words) for hr in t.header_rows for c in hr]
    assert any("As at 31st March, 2026" in h for h in heads) and any("As at 31st March, 2025" in h for h in heads)


def lease_table_page(shaded=True):
    """A lease table of two years, four columns each; the second year's column names and values
    sit on a tinted band (a vector chart region over its half), and the years' names are set in a
    band of their own over the column names, a little apart from them."""
    right = [228, 272, 317, 361, 406, 450, 495, 539]
    ws = line("As at 31st March, 2025", 209, 620) + line("2025", 345, 620) + \
        line("As at 31st March, 2026", 387, 620) + line("2026", 523, 620)
    for k, r in enumerate(right):
        ws += line("Accum.", 0, 642, right=r) if k % 4 == 1 else []
        ws += line(["Gross", "Depr.", "Net", "Charge"][k % 4], 0, 652, right=r)
    ws += line("Particulars", 55, 652)
    spec = [("Land", ["1.48", "–", "1.48", "–", "1.48", "–", "1.48", "–"]),
            ("Buildings", ["1.82", "1.07", "0.75", "0.55", "48.58", "3.23", "45.35", "1.17"]),
            ("Plant and Equipment", ["285.90", "196.72", "89.18", "12.95", "308.20", "205.13", "103.07", "12.81"]),
            ("TOTAL", ["289.20", "197.79", "91.41", "13.50", "358.26", "208.36", "149.90", "13.98"])]
    y = 670
    for name, vals in spec:
        ws += line(name, 55, y)
        for v, r in zip(vals, right):
            ws += line(v, 0, y, right=r)
        y += 13
    # the page's notes run on under the table, across the band's foot
    for k, note in enumerate(["b) The amount of expenditure recognised in the carrying amount of property plant",
                              "and equipment in the course of its construction is shown in the note on the",
                              "2. Land includes certain lands with Gross Block which stood vested with the State",
                              "under the Land Reforms Act for which no compensation has yet been determined as",
                              "the matter is still pending before the courts and the amount is not yet known to",
                              "the Company which has filed its claim with the authorities in the year under note"]):
        ws += line(note, 240, 735 + 10 * k)
    return PageData(1, W, H, "text_layer", ws, "test", chart_regions=[(356, 600, 554, 770)] if shaded else [])


def test_one_years_columns_shaded_on_a_band_are_the_tables_not_a_chart():
    """The band cuts across the table's rows (each row's name and first year outside it, the
    second year inside): it is the table's shading. One table, all eight columns, every value."""
    els = layout.analyse_page(lease_table_page(), set(), S)
    assert not any(isinstance(e, layout.ChartEl) for e in els)
    [t] = tables(els)
    assert layout.table_problems(t) == [] and len(t.anchors) == 8
    assert cells(t)["TOTAL"] == ["289.20", "197.79", "91.41", "13.50", "358.26", "208.36", "149.90", "13.98"]


def test_the_years_band_set_apart_over_the_column_names_is_the_headers_top_row():
    t = tables(layout.analyse_page(lease_table_page(shaded=False), set(), S))[0]
    top = [" ".join(w.text for w in c.words) for c in t.header_rows[0]]
    assert "As at 31st March, 2025" in top and "As at 31st March, 2026" in top
    # (each year's name centred over its three columns, Gross to Net, not only the two it overlaps)
    assert [c.colspan for c in t.header_rows[0] if c.words] == [3, 3]
    last = [" ".join(w.text for w in c.words) for c in t.header_rows[-1]]
    assert last == ["Gross", "Accum. Depr.", "Net", "2025 Charge", "Gross", "Accum. Depr.", "Net", "2026 Charge"]


def test_a_bracketed_qualifier_in_lower_case_carries_the_row_name_on():
    """"Redemption / maturity of bank deposits" / "(original maturity more than 3 months)  2815.61":
    the bracket goes on in lower case, so it is the name's second line, one row with its values.
    A bracketed row number ("(b) Loans") still opens a row of its own."""
    ws = line("2026", 0, 60, right=380) + line("2025", 0, 60, right=485)
    rows = [("Interest received", "856.51", "987.14"), ("Redemption / maturity of bank deposits", None, None),
            ("(original maturity more than 3 months)", "2815.61", "5920.74"), ("(b) Loans", None, None),
            ("(i) Loans to employees", "1.20", "1.10"), ("Dividend received", "972.16", "1019.59")]
    for k, (name, a, b) in enumerate(rows):
        y = 72 + 12 * k
        ws += line(name, 62, y)
        if a:
            ws += line(a, 0, y, right=380) + line(b, 0, y, right=485)
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    assert cells(t)["Redemption / maturity of bank deposits (original maturity more than 3 months)"] == ["2815.61", "5920.74"]
    assert "(b) Loans" in names(t)


def test_words_standing_for_a_value_in_a_face_value_column_are_that_columns_cells():
    """An investments schedule: a face value given in words ("No par value"), or a currency's name
    wrapped over the name's lines ("Nepalese" / "Rupee (NRs)" over the face value "50" on the
    name's last line). They are the face-value column's cells: one table to "Carried over", the
    wrapped words and the value one cell, never a second table headed by "Rupee (NRs)"."""
    ws = line("Face Value", 290, 60) + line("Number", 0, 60, right=399) + line("Crores", 0, 60, right=447) + \
        line("Number", 0, 60, right=507) + line("Crores", 0, 60, right=555)

    def row(name, fv, a, b, c, d, y, fv_x=None):
        out = line(name, 78, y) if name else []
        if fv:
            out += line(fv, fv_x, y) if fv_x else line(fv, 0, y, right=319)
        for v, r in ((a, 399), (b, 447), (c, 507), (d, 555)):
            if v:
                out += line(v, 0, y, right=r)
        return out
    ws += row("Gold Flake Corporation Limited", "10", "1,59,98,385", "16.00", "1,59,98,385", "16.00", 74)
    ws += row("ITC Infotech India Limited", "10", "9,08,50,000", "1014.06", "9,08,50,000", "1014.50", 90)
    ws += row("Surya Nepal Private Limited", "Nepalese", None, None, None, None, 106, fv_x=297)
    ws += row(None, "Rupee (NRs)", None, None, None, None, 116, fv_x=293)
    ws += row(None, "50", "2,45,95,200", "164.37", "2,37,88,800", "10.15", 126)
    ws += row("Technico Agri Sciences Limited", "10", "3,79,62,800", "121.00", "3,79,62,800", "121.00", 142)
    ws += row("Fyve Elements LLC", "No par value", None, "94.00", None, "–", 158, fv_x=291)
    ws += row("Sresta Global FZE", "No par value", None, "0.98", None, "–", 174, fv_x=291)
    ws += row("ITC Hotels Limited", "1", "83,00,00,000", "4298.32", "83,00,00,000", "4298.32", 190)
    ws += row("Carried over", None, None, "7142.32", None, "6706.73", 206)
    els = layout.analyse_page(page(ws), set(), S)
    assert not any(isinstance(e, layout.ChartEl) for e in els)
    [t] = tables(els)
    assert layout.table_problems(t) == []
    assert cells(t)["Surya Nepal Private Limited"] == ["Nepalese Rupee (NRs) 50", "2,45,95,200", "164.37", "2,37,88,800", "10.15"]
    assert cells(t)["Fyve Elements LLC"] == ["No par value", "", "94.00", "", "–"]
    assert names(t)[-1] == "Carried over" and "" not in names(t)


def useful_lives_page(framed=True):
    """A two-column page: on the left, the useful lives of assets in a frame of banded rows (name
    | life in words), one life wrapped over two lines; on the right, running text level with it."""
    ws = []
    spec = [("Buildings", ["30-60 Years"]), ("Leasehold Improvements", ["Shorter of lease period or", "estimated useful lives"]),
            ("Plant and Equipment", ["3-25 Years"]), ("Furniture and Fixtures", ["8-10 Years"]), ("Vehicles", ["8-10 Years"])]
    y = 203
    for name, life in spec:
        ws += line(name, 57, y)
        for k, part in enumerate(life):
            ws += line(part, 177, y + 11 * k)
        y += 11 * len(life) + 4
    text = ["The useful life of an intangible asset is", "considered finite where the rights to such",
            "assets are limited to a specified period", "of time by contract or law and the asset",
            "is amortised over that period on a straight", "line basis from the date it is ready"]
    for k, t in enumerate(text):
        ws += line(t, 320, 203 + 13 * k)
    return PageData(1, W, H, "text_layer", ws, "test", boxes=[(51, 201, 292, 290), (51, 216, 292, y + 2)] if framed else [])


def test_names_and_their_values_in_words_in_a_drawn_frame_are_a_table():
    els = layout.analyse_page(useful_lives_page(), set(), S)
    [t] = tables(els)
    assert t.text_cells and names(t) == ["Buildings", "Leasehold Improvements", "Plant and Equipment",
                                          "Furniture and Fixtures", "Vehicles"]
    assert cells(t)["Leasehold Improvements"] == ["Shorter of lease period or estimated useful lives"]
    assert cells(t)["Vehicles"] == ["8-10 Years"]
    prose = [" ".join(w.text for ln in e.lines for w in ln) for e in els if isinstance(e, layout.TextEl)]
    assert any(p.startswith("The useful life of an intangible asset is considered finite") for p in prose)


def test_without_a_frame_the_lines_are_not_taken_for_a_table():
    assert not tables(layout.analyse_page(useful_lives_page(framed=False), set(), S))


def test_a_name_repeated_over_each_years_columns_heads_all_of_them():
    """An ageing schedule: each year's five columns (four periods and a Total) under the year's
    name and "Amount in CWIP for a period of", set in a band of their own over the column names.
    The names are the header's top row, each over its year's five columns (Total among them)."""
    right = [208, 244, 281, 318, 355, 392, 429, 466, 502, 539]
    ws = line("Ageing schedule", 34, 124)
    ws += line("At March, 2025", 241, 145) + line("At March, 2026", 425, 145)
    ws += line("Amount for a period of", 222, 158) + line("Amount for a period of", 406, 158)
    for k, r in enumerate(right):
        ws += line(["<1y", "1-2y", "2-3y", ">3y", "Total"][k % 5], 0, 182, right=r)
    ws += line("Particulars", 40, 182)
    for k, (name, vals) in enumerate([("Projects in Progress", ["803.32", "172.34", "61.25", "30.88", "1067.79",
                                                                 "914.98", "356.39", "131.95", "69.24", "1472.56"]),
                                      ("Projects suspended", ["–"] * 10),
                                      ("TOTAL", ["803.32", "172.34", "61.25", "30.88", "1067.79",
                                                 "914.98", "356.39", "131.95", "69.24", "1472.56"])]):
        y = 200 + 13 * k
        ws += line(name, 40, y)
        for v, r in zip(vals, right):
            ws += line(v, 0, y, right=r)
    t = tables(layout.analyse_page(page(ws), set(), S))[0]
    top = [(" ".join(w.text for w in c.words), c.colspan) for c in t.header_rows[0]]
    assert top == [("At March, 2025 Amount for a period of", 5), ("At March, 2026 Amount for a period of", 5)]
    assert len(t.header_rows[-1]) == 10


def test_two_cards_side_by_side_in_one_box_are_no_table():
    """One box round two event cards ("Immunology / Pipeline Update / October 30, 2025" beside
    "Meet Novartis / Management / November 19-20, 2025"): a panel, not a table — a table's frame
    is drawn in bands, two or more shapes across its width."""
    p = useful_lives_page()
    one = PageData(1, W, H, "text_layer", p.words, "test", boxes=[(51, 201, 292, 330)])
    assert not tables(layout.analyse_page(one, set(), S))


def test_first_note_number_under_notes_label_is_no_stat_tile():
    """"Notes:" set over "(1)", whose note's text is a tab away on the same line: the bracketed
    number is that note's number, read with its text ("(1) The Group's corporate …"), never a KPI
    value under the "Notes:" label (a tile would read "(1)" as the figure -1)."""
    ws = line("Notes:", 30, 29, bold=True) + line("(1)", 30, 45) \
        + line("The Group's corporate strategy aims at creating multiple drivers of growth.", 63, 45) \
        + line("The Group is currently focused on three business processes.", 63, 55) \
        + line("(2)", 30, 128) + line("The business groups comprise the following :", 63, 128)
    els = layout.analyse_page(page(ws), set(), S)
    assert not any(isinstance(e, layout.StatEl) for e in els)
    texts = [" / ".join(" ".join(w.text for w in ln) for ln in e.lines) for e in els if hasattr(e, "lines")]
    assert any(t.startswith("(1) The Group's corporate") for t in texts), texts
    assert any(t.startswith("Notes:") for t in texts), texts


def test_a_note_number_in_brackets_is_its_number_never_a_negative_amount():
    """"(1)" opening a note is the note's number 1, its brackets text; the same "(1)" anywhere else
    keeps the accounting reading (a negative amount)."""
    from app.extraction.tokens import tokenize
    ws = line("(1)", 30, 45) + line("The Group's corporate strategy", 63, 45)
    t = tokenize(ws, note_number=True)
    toks = [r.token for r in t.runs if r.token is not None]
    assert [(k.raw, k.parsed.value_str, k.parsed.negative) for k in toks] == [("1", "1", False)]
    assert toks[0].note_number                         # (marked: re-read without its brackets)
    assert "".join(r.text or "" for r in t.runs).startswith("()")
    [plain] = [r.token for r in tokenize(ws).runs if r.token is not None]
    assert plain.parsed.negative


def numbered_results_words():
    """A results statement as the quarter's consolidated results print it: a column numbering the
    rows ("(i)", "(ii)", "1", "2", "3") between the names and the amounts, the unit line set over
    the last column only, and column names with words before their "… ended <date>" phrase and
    the audit status under it."""
    cols = (("", "3 Months", "30.09.2026", "(Unaudited)", 300), ("Corresponding", "3 Months", "30.09.2025", "(Unaudited)", 360),
            ("Preceding", "3 Months", "30.06.2026", "(Unaudited)", 420), ("", "6 Months", "30.09.2026", "(Unaudited)", 480),
            ("", "6 Months", "30.09.2025", "(Unaudited)", 540), ("Twelve", "Months", "31.03.2026", "(Audited)", 600))
    ws = line("(₹ in Crores)", 0, 50, right=600)
    y = 62
    ws += line("Particulars", 20, y + 9)
    for before, length, date, note, r in cols:
        if before:
            ws += line(before, 0, y, right=r)
        ws += line(length, 0, y + 9, right=r) + line("ended", 0, y + 18, right=r) + line(date, 0, y + 27, right=r) \
            + line(note, 0, y + 36, right=r)
    yb = y + 50
    for k, (name, mark) in enumerate((("Gross Revenue from sale of products", "(i)"), ("Other operating revenue", "(ii)"),
                                      ("REVENUE FROM OPERATIONS", "1"), ("OTHER INCOME", "2"), ("TOTAL INCOME", "3"))):
        ws += line(name, 20, yb + 10 * k) + line(mark, 0, yb + 10 * k, right=235)
        for j, (*_, r) in enumerate(cols):
            ws += line(f"{3000 + 37 * k + j}.25", 0, yb + 10 * k, right=r)
    return ws


def _results_block(words):
    from app.extraction.schema_builder import Builder
    p = page(words)
    t = tables(layout.analyse_page(p, set(), S))[0]
    meta = {"company_name": "Acme Ltd", "report_type": "quarterly_results", "fiscal_year": 2027, "period": "q2",
            "currency": "INR", "reporting_unit": "₹ crore", "reporting_unit_canonical": "crore"}
    b = Builder(meta, [p])
    return b.table_block(t, 1, "s1", "b1"), b.figures, meta


def test_a_column_name_with_words_before_its_period_and_notes_in_brackets_has_that_period():
    """"Corresponding 3 Months ended 30.09.2025 (Unaudited)" is the quarter ending 30.09.2025; the
    unit line "(₹ in Crores)" set over the last column is the table's unit, not part of a period."""
    block, figures, _ = _results_block(numbered_results_words())
    keys = [(c["period"] or {}).get("key") for c in block["columns"]]
    assert keys == [None, "quarter@2026-09-30", "quarter@2025-09-30", "quarter@2026-06-30", "half@2026-09-30",
                    "half@2025-09-30", "year@2026-03-31"]
    assert (block["unit"], block["currency"], block["unit_source"]) == ("crore", "INR", "caption")
    # each amount carries its column's period: the period check finds no value against its column
    amount = next(f for f in figures.values() if f["raw"] == "3000.25")
    assert amount["period"]["key"] == "quarter@2026-09-30"


@pytest.mark.parametrize("labels,unit", [
    (["", "(₹ in Crores) Twelve Months ended 31.03.2026 (Audited)"], ("crore", "INR", "(₹ in Crores)")),
    (["For the half year ended 30th September, 2026 (₹ in Crores)"], ("crore", "INR", "(₹ in Crores)")),
    (["(Rs. in Lakhs) Q2 FY27"], ("lakh", "INR", "(Rs. in Lakhs)")),
    (["3 Months ended 30.09.2026 (Unaudited)", "Corresponding 3 Months ended 30.09.2025 (Refer Note 4)"], (None, None, None)),
    (["Revenue in crore"], (None, None, None)),               # words, not a note in brackets
])
def test_a_unit_note_in_brackets_in_a_column_name_is_the_tables_unit(labels, unit):
    from app.extraction.schema_builder import header_unit
    assert header_unit(labels) == unit


def test_the_period_check_reads_these_columns_and_skips_the_row_numbers():
    from app import validation
    block, figures, meta = _results_block(numbered_results_words())
    schema = {"metadata": {**meta, "reporting_unit": "₹ crore"}, "sections": [{"id": "s1", "blocks": [block]}],
              "figures": figures, "units_mentioned": ["crore"]}
    assert [i.message for i in validation.check_period_unit(schema)] == []


def _block_with_column(texts, labels=None):
    """A table block whose first column holds `texts` (one per row) and whose second a period's amounts."""
    figures, rows = {}, []
    for k, t in enumerate(texts):
        cells = [{"runs": [{"t": t}] if t else []}, {"runs": [{"f": f"f{k}"}]}]
        figures[f"f{k}"] = {"id": f"f{k}", "kind": "number", "raw": f"{100 + k}.00", "status": "active",
                            "period": {"raw": "Q2 FY27", "key": "quarter2:FY2027"}, "source": {"page": 1, "bbox": [0, 0, 1, 1]}}
        rows.append({"label_text": (labels or [f"Row {k}"] * len(texts))[k], "cells": cells})
    blk = {"type": "table", "unit": "crore", "unit_source": "caption", "source": {"page": 1, "bbox": [0, 0, 1, 1]},
           "columns": [{"label": "", "period": None}, {"label": "Q2 FY27", "period": {"raw": "Q2 FY27", "key": "quarter2:FY2027"}}],
           "rows": rows}
    return {"metadata": {"reporting_unit": "₹ crore", "reporting_unit_canonical": "crore"},
            "sections": [{"id": "s1", "blocks": [blk]}], "figures": figures, "units_mentioned": ["crore"]}


@pytest.mark.parametrize("texts,numbering", [
    (["(i)", "(ii)", "1", "2", "", "a)", "b)", "3", "4"], True),      # the statement's numbering
    (["1", "2", "3", "4"], True),
    (["(a)", "(b)", "(c)"], True),
    (["1", "4", "9", "16"], False),                                  # whole numbers that don't count up
    (["1", "2", "2", "3"], False),
    (["30431.01", "147.39", "507.36"], False),                       # amounts with no column name
    (["1", "Total"], False),
    (["3"], False),                                                   # one mark numbers nothing
])
def test_a_column_that_numbers_the_rows_has_no_period_to_find(texts, numbering):
    from app import validation
    flagged = any("no identifiable period" in i.message for i in validation.check_period_unit(_block_with_column(texts)))
    assert flagged is not numbering


def test_a_mark_on_a_row_with_no_name_is_not_row_numbering():
    from app import validation
    schema = _block_with_column(["1", "2", "3"], labels=["Revenue", "", "Total"])
    assert any("no identifiable period" in i.message for i in validation.check_period_unit(schema))


def test_a_note_column_holds_no_values_to_check():
    # a statement's Note column (tables.py marks it): no period to find, no total to add up
    from app import validation
    schema = _block_with_column(["3A", "3B", "22A, 22B"], labels=["Property", "Capital work", "Revenue"])
    blk = schema["sections"][0]["blocks"][0]
    assert any("no identifiable period" in i.message for i in validation.check_period_unit(schema))
    blk["columns"][0]["role"] = "note"
    assert not any("no identifiable period" in i.message for i in validation.check_period_unit(schema))


def _v1(columns: list[dict], rows: list[tuple[list, list[str]]]) -> dict:
    """A one-table v1 document: rows of (label runs, cell raws) — "–" a nil, "(x)" a negative."""
    figures, out, k = {}, [], 0
    def fig(raw: str, kind: str = "number") -> str:
        nonlocal k
        k += 1
        neg = raw.startswith("(")
        figures[f"f{k}"] = {"id": f"f{k}", "kind": "nil" if raw == "–" else kind, "raw": raw, "status": "active",
                            "value": None if raw == "–" or kind == "date" else ("-" if neg else "") + raw.strip("()"),
                            "source": {"page": 1, "bbox": [0, 0, 1, 1]}}
        return f"f{k}"
    for label, cells in rows:
        runs = [{"f": fig(x[1:], "date")} if x.startswith("@") else {"t": x} for x in label]
        out.append({"label": runs, "label_text": "".join(r.get("t") or figures[r["f"]]["raw"] for r in runs),
                    "cells": [{"runs": [{"f": fig(c)}] if c else []} for c in cells]})
    blk = {"type": "table", "unit": "crore", "unit_source": "caption", "source": {"page": 1, "bbox": [0, 0, 1, 1]},
           "columns": columns, "rows": out}
    return {"metadata": {"reporting_unit": "₹ crore", "reporting_unit_canonical": "crore"},
            "sections": [{"id": "s1", "blocks": [blk]}], "figures": figures, "units_mentioned": ["crore"]}


def test_an_equity_statements_periods_are_its_rows_and_its_total_adds_the_years_movements():
    # (a statement of changes in equity: its columns the reserves, its periods in its rows; the
    # year's total comprehensive income is its profit and other income, not the opening balance)
    from app import validation
    schema = _v1([{"label": "Retained Earnings", "period": None}, {"label": "Hedging Reserve", "period": None}], [
        (["Balance as at ", "@1st April, 2025"], ["100.00", "–"]),
        (["Profit for the year"], ["20.00", "–"]),
        (["Other Comprehensive Income"], ["(5.00)", "3.00"]),
        (["Total Comprehensive Income for the year"], ["15.00", "3.00"]),
        (["Balance as at ", "@31st March, 2026"], ["115.00", "3.00"])])
    assert not [i for i in validation.check_period_unit(schema) if "no identifiable period" in i.message]
    assert not validation.check_arithmetic(schema)
    schema["figures"][next(k for k, f in schema["figures"].items() if f["raw"] == "15.00")].update({"raw": "16.00", "value": "16.00"})
    assert [(i.actual, i.expected) for i in validation.check_arithmetic(schema)] == [("16.00", "15.00")]   # (a wrong total is still found)


def test_a_table_with_period_columns_and_dates_in_its_row_names_is_checked_as_before():
    # (an investments note: maturity dates in the bonds' names, its periods in its columns)
    from app import validation
    p = {"raw": "As at 31st March, 2026", "key": "year:FY2026"}
    schema = _v1([{"label": "Face Value", "period": None}, {"label": "As at 31st March, 2026", "period": p}], [
        (["Bond A ", "@03-Sep-2026"], ["10", "100.00"]),
        (["Bond B ", "@05-Mar-2027"], ["10", "50.00"]),
        (["Total"], ["", "150.00"])])
    assert [i.message for i in validation.check_period_unit(schema) if "no identifiable period" in i.message] == \
        ["Column 1 (“Face Value”) has no identifiable period."]
    assert not validation.check_arithmetic(schema)


def test_one_header_over_two_columns_with_no_period_is_one_finding():
    from app import validation
    head = "前回見通し 2025.4-2026.3"
    schema = _v1([{"label": head, "period": None}, {"label": head, "period": None}, {"label": "前回比", "period": None}], [
        (["Sales"], ["10,400", "", "101.0%"]), (["Electrified"], ["5,123", "[49.3%]", "100.2%"])])
    assert [i.message for i in validation.check_period_unit(schema) if "no identifiable period" in i.message] == \
        [f"Column 1 (“{head}”) has no identifiable period.", "Column 3 (“前回比”) has no identifiable period."]


def test_a_column_cut_from_the_one_on_its_left_is_one_finding_with_it():
    # (a value's share in brackets set apart from it: one column the labels read, no header over it)
    from app import validation
    schema = _v1([{"label": "", "period": None}, {"label": "", "period": None, "part": True}, {"label": "", "period": None}], [
        (["Sales"], ["5,029", "", "104.7%"]), (["Electrified"], ["2,226", "[44.3%]", "110.5%"])])
    assert [i.message for i in validation.check_period_unit(schema) if "no identifiable period" in i.message] == \
        ["Column 1 (“no header”) has no identifiable period.", "Column 3 (“no header”) has no identifiable period."]


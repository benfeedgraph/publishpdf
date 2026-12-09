"""One figure, one record (app/v2/records.py): row, period, basis and the unit as the page prints it;
and the tokenizer keeping a value with a note's mark set against it ("12,334#") a number."""

from __future__ import annotations

import pytest

from app.extraction.pdf import Word
from app.extraction.tokens import _split_punct, tokenize
from app.v2 import records
from app.v2.records import header_period, is_unit_note, unit_column, unit_of


# ------------------------------------------------------------------ what reads as a unit

@pytest.mark.parametrize("note, table_level, bracketed, want", [
    ("in million kilolitres", False, True, True),
    ("in ₹", False, True, True),
    ("₹ in Crores", False, True, True),
    ("in Giga Joules/Crore INR", False, True, True),
    ("Rs. Cr.", True, False, True),                       # a table's corner, no brackets
    ("₹", False, True, True),                             # a currency alone
    ("A+B+C", False, True, False),                        # a formula
    ("Face Value ₹ 1.00 each", False, True, False),        # a number in it: never a unit
    ("Scope 1 and Scope 2 emissions", False, True, False),
    ("Current Financial Year", True, True, False),
    ("per one million-person hours worked", False, True, False),   # "million" scales a measure
    ("All quantities in TJ except where specified", True, True, True),
    ("All quantities in TJ except where specified", False, True, False),   # only for a whole table
    ("Investments in subsidiaries", True, False, False),  # a caption's words are no unit
    ("kilo tonnes of CO2 equivalent", False, True, False),  # (a unit only as a unit column's cell)
])
def test_is_unit_note(note, table_level, bracketed, want):
    assert is_unit_note(note, table_level=table_level, bracketed=bracketed) is want


@pytest.mark.parametrize("note, want", [
    ("in ₹", ("absolute", "INR", "₹")),
    ("₹ in Crores", ("crore", "INR", "₹ in Crores")),
    ("Rs. Cr.", ("crore", "INR", "Rs. Cr.")),
    ("Lakhs", ("lakh", None, "Lakhs")),                    # a scale alone names no currency
    ("₹ in crore, except per share data", ("₹ in crore, except per share data", None,
                                           "₹ in crore, except per share data")),   # two units: as printed
    ("in million kilolitres", ("million kilolitres", None, "million kilolitres")),
    ("in GJ/Million USD", ("GJ/Million USD", None, "GJ/Million USD")),            # a ratio of a measure
    ("tonnes of CO2 equivalent/ Crore INR", ("tonnes of CO2 equivalent/ Crore INR", None,
                                             "tonnes of CO2 equivalent/ Crore INR")),
])
def test_unit_of(note, want):
    assert unit_of(note) == want


def test_header_period_reads_the_header_words_around_the_period():
    p = header_period("FY 2025-26 Current Financial Year")
    assert p is not None and p.as_json()["fiscal_year"] == 2026
    assert header_period("Please Specify Unit") is None


# ------------------------------------------------------------------ tables

def _fig(fid, raw, kind="number", value=None, **kw):
    return {"id": fid, "raw": raw, "kind": kind, "value": value if value is not None else raw.replace(",", ""),
            "unit": "lakh", "currency": "INR", "source": {"page": 1, "bbox": [0, 0, 1, 1]}, "section_id": "s1",
            "method": "text_layer", "role": "cell", **kw}


def _cell(text=None, fid=None, ids=()):
    runs = ([{"t": text}] if text else []) + ([{"f": fid}] if fid else [])
    return {"runs": runs, "ids": list(ids)}


def _row(label, *cells, lid=None):
    return {"label_text": label, "cells": [_cell(label, ids=[lid] if lid else [])] + list(cells)}


def _doc(rows, figures, col_labels, caption=None):
    g = {"page": 1, "rows": rows, "header_rows": [], "col_labels": col_labels, "periods": [None] * len(col_labels)}
    if caption:
        g["caption"] = {"runs": [{"t": caption}]}
    b = {"id": "t1", "type": "table", "unit": "lakh", "unit_source": "report_metadata", "currency": "INR",
         "col_labels": col_labels, "periods": [None] * len(col_labels), "page_groups": [g], "source": {"page": 1}}
    return {"metadata": {"reporting_unit": "₹ lakh", "reporting_unit_canonical": "lakh", "currency": "INR"},
            "sections": [{"id": "s1", "heading_text": "Principle 6", "blocks": [b]}], "figures": figures}


def test_unit_column_names_each_rows_unit_and_the_period_comes_from_the_header():
    figs = {"a": _fig("a", "1,045"), "b": _fig("b", "151"), "c": _fig("c", "14.6")}
    rows = [_row("Total Scope 1 emissions", _cell("kilo tonnes of CO2 equivalent"), _cell(fid="a")),
            _row("Total Scope 2 emissions", _cell("kilo tonnes of CO2 equivalent"), _cell(fid="b")),
            _row("Intensity per rupee of turnover", _cell("tonnes of CO2 equivalent/ Crore INR"), _cell(fid="c"))]
    doc = records.attach(_doc(rows, figs, ["Parameter", "Please Specify Unit", "FY 2025-26 Current Financial Year"]))
    a = doc["figures"]["a"]
    assert (a["unit"], a["currency"], a["unit_from"]) == ("kilo tonnes of CO2 equivalent", None, "unit column")
    assert doc["figures"]["c"]["unit_text"] == "tonnes of CO2 equivalent/ Crore INR"
    assert a["period"]["fiscal_year"] == 2026
    row = next(r for r in records.export_rows(doc) if r["id"] == "a")
    assert row["unit"] == "kilo tonnes of CO2 equivalent" and row["scale"] is None and row["period"] == "FY 2025-26"


def test_a_column_naming_places_or_a_category_is_no_unit_column():
    figs = {k: _fig(k, "1") for k in "abcd"}
    places = [_row("Plant 1", _cell("Haridwar"), _cell(fid="a")), _row("Plant 2", _cell("Ranchi"), _cell(fid="b"))]
    assert unit_column([{"rows": places}], figs) is None
    # "Employees" then "Workers" under one row name (the second row has none of its own)
    cat = [_row("LTIFR", _cell("Employees"), _cell(fid="c")), _row("", _cell("Workers"), _cell(fid="d"))]
    assert unit_column([{"rows": cat}], figs) is None


def test_label_only_rows_head_the_rows_set_under_them():
    """EPS: "XVII Earnings per share" › "For Continuing Operations" › "(a) Basic (in ₹)": the row's
    unit is its own note (₹, an amount in rupees), its basis the two rows heading it; the next
    "For …" row at the same indent ends the first."""
    figs = {"a": _fig("a", "16.20"), "b": _fig("b", "28.15")}
    boxes = {"h0": (51, 0, 0, 0), "h1": (71, 0, 0, 0), "r1": (85, 0, 0, 0), "h2": (71, 0, 0, 0), "r2": (85, 0, 0, 0)}
    rows = [_row("XVII Earnings per equity share", _cell(), lid="h0"),
            _row("For Continuing Operations", _cell(), lid="h1"),
            _row("(a) Basic (in ₹)", _cell(fid="a"), lid="r1"),
            _row("For Continuing and Discontinued Operations", _cell(), lid="h2"),
            _row("(a) Basic (in ₹)", _cell(fid="b"), lid="r2")]
    doc = records.attach(_doc(rows, figs, ["Note", "For the year ended 31st March, 2026 (₹ in Crores)"],
                              caption="Statement of Profit and Loss"), boxes)
    a, b = doc["figures"]["a"], doc["figures"]["b"]
    assert a["basis"].endswith("XVII Earnings per equity share › For Continuing Operations")
    assert b["basis"].endswith("XVII Earnings per equity share › For Continuing and Discontinued Operations")
    assert (a["unit"], a["currency"], a["unit_text"]) == ("absolute", "INR", "₹")


def test_table_unit_from_its_corner_note_and_no_report_unit_in_the_export():
    figs = {"a": _fig("a", "12,334"), "b": _fig("b", "683")}
    rows = [_row("Total energy consumed from renewable sources (A+B+C)", _cell(fid="a"))]
    doc = records.attach(_doc(rows, figs, ["Parameter (All quantities in TJ except where specified)", "FY 2025-26"]))
    f = doc["figures"]["a"]
    assert f["unit_from"] == "table header" and "TJ" in f["unit_text"] and f["currency"] is None
    assert doc["sections"][0]["blocks"][0]["unit_source"] == "caption"
    # a table with no unit printed anywhere: the document's unit, marked as assumed
    doc2 = records.attach(_doc([_row("Number of employees", _cell(fid="b"))], {"b": _fig("b", "683")},
                               ["Category", "FY 2025-26"]))
    assert doc2["figures"]["b"]["unit_from"] == "report" and doc2["figures"]["b"]["unit"] == "lakh"
    row = records.export_rows(doc2)[0]
    assert (row["unit"], row["unit_from"], row["scale"]) == ("₹ lakh", "document (assumed)", "lakh")


def test_nearest_printed_unit_wins_and_a_two_unit_note_stays_unparsed():
    """Caption "(₹ in crore, except per share data)": a row's own "(in ₹)" wins for that row; a row
    with no unit of its own gets the caption's note as printed, with no scale guessed from it."""
    figs = {"a": _fig("a", "16.20"), "b": _fig("b", "81640.11")}
    rows = [_row("(a) Basic (in ₹)", _cell(fid="a")), _row("Revenue From Operations", _cell(fid="b"))]
    doc = records.attach(_doc(rows, figs, ["Particulars", "Year ended 31st March, 2026"],
                              caption="Statement of Profit and Loss (₹ in crore, except per share data)"))
    a, b = doc["figures"]["a"], doc["figures"]["b"]
    assert (a["unit"], a["unit_from"]) == ("absolute", "row label")
    assert (b["unit"], b["currency"], b["unit_text"], b["unit_from"]) == \
        ("₹ in crore, except per share data", None, "₹ in crore, except per share data", "caption")


def test_chart_with_periods_along_its_axis():
    figs = {"v": _fig("v", "6,967", role="chart_axis"), "c": _fig("c", "Q2", kind="period")}
    chart = {"id": "c1", "type": "chart", "unit": "Rs. cr.", "title": {"runs": [{"t": "Revenue"}]},
             "texts": [{"runs": [{"t": "Rs. cr."}]}], "series": [],
             "categories": [{"name": "Q2\nFY27"}], "points": [{"figure": "v", "category": 0, "series": None}],
             "source": {"page": 1}}
    doc = {"metadata": {"reporting_unit_canonical": "crore", "currency": "INR"},
           "sections": [{"id": "s1", "heading_text": "FMCG Others", "blocks": [chart]}], "figures": figs}
    f = records.attach(doc)["figures"]["v"]
    assert f["row_label"] == "Revenue" and f["col_label"] == "Q2 FY27" and f["period"]["raw"] == "Q2 FY27"
    assert (f["unit"], f["currency"], f["unit_from"]) == ("crore", "INR", "chart")
    assert f["basis"] == "FMCG Others › Revenue"


# ------------------------------------------------------------------ the tokenizer

@pytest.mark.parametrize("raw, want", [
    ("12,334#", ("", "12,334", "#")),
    ("7.6#", ("", "7.6", "#")),
    ("45^", ("", "45", "^")),
    ("12%#", ("", "12%", "#")),
    ("12%", ("", "12%", "")),
    ("1 &", ("", "1 &", "")),          # an ampersand joins words: never a mark
    ("150+", ("", "150+", "")),        # "more than": a maths sign stays
    ("(183.87)", ("", "(183.87)", "")),
])
def test_split_mark_after_value(raw, want):
    assert _split_punct(raw) == want


def test_value_with_a_note_mark_is_a_number():
    t = tokenize([Word("12,334#", (0, 0, 30, 10))], table_cell=True)
    tok = next(r.token for r in t.runs if r.token is not None)
    assert tok.kind == "number" and tok.raw == "12,334"
    assert "".join(r.text if r.text is not None else r.token.raw for r in t.runs) == "12,334#"

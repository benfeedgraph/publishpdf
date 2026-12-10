"""Printed parent dates on table headers and numbered statement notes."""
from copy import deepcopy

from app import validation
from app.v2 import records
from app.v2.verify import v1_view


def _doc():
    source = {"page": 1, "bbox": [0, 0, 100, 50]}
    columns = ["Particulars", "As at 31st March, 2025 Net Block",
               "As at 31st March, 2025 Ageing Total", "2026 Charge for the year", "Movements"]
    figures = {}

    def fig(fid, raw, kind="number"):
        figures[fid] = {"id": fid, "raw": raw, "value": raw if kind == "number" else None,
                        "kind": kind, "source": source, "status": "active", "method": "text_layer",
                        "table_id": "tb", "section_id": "s1", "role": "cell", "unit": "crore"}
        return {"f": fid}

    header = [[{"runs": []},
               {"colspan": 2, "runs": [{"t": "As at "}, fig("date", "31st March, 2025", "date"),
                                       {"t": " Ageing schedule"}]},
               {"runs": [fig("year", "2026")]}, {"runs": []}],
              [{"runs": [{"t": label}]} for label in ("Particulars", "Net Block", "Ageing Total",
                                                       "Charge for the year", "Movements")]]
    rows = []
    for n in range(3):
        title = f"Note {n}"
        rows.append({"label_text": title, "title": True, "cells": [{"runs": [{"t": title}]}]})
        rows.append({"label_text": "Assets", "cells": [{"runs": [{"t": "Assets"}]}] +
                     [{"runs": [fig(f"v{n}{c}", str(1000 + n * 11 + c))]} for c in range(4)]})
    group = {"page": 1, "source": source, "col_labels": columns, "periods": [None] * len(columns),
             "header_rows": header, "rows": rows}
    block = {"type": "table", "id": "tb", "source": source, "columns": len(columns),
             "col_labels": columns, "periods": [None] * len(columns), "page_groups": [group],
             "unit": "crore", "unit_source": "caption", "currency": "INR"}
    return {"metadata": {"reporting_unit": "crore", "reporting_unit_canonical": "crore"},
            "figures": figures, "pages": [{"page": 1, "method": "text_layer"}],
            "sections": [{"id": "s1", "blocks": [block]}]}


def test_saved_header_periods_and_distinct_undated_columns_on_each_physical_table():
    doc = _doc()
    original = deepcopy(doc)
    view = v1_view(doc, {})
    assert doc == original  # An old report can be revalidated without rewriting its saved figures.
    cols = view["sections"][0]["blocks"][0]["columns"]
    assert [(c["period"] or {}).get("key") for c in cols] == [
        "as_at@2025-03-31", "as_at@2025-03-31", "year:FY2026", None]
    checked = set()
    issues = validation.check_period_unit(view, checked)
    assert [i.message for i in issues] == ["Column 4 (“Movements”) has no identifiable period."]
    assert checked == {f"v{n}{c}" for n in range(3) for c in range(4)}
    # The same words in a second physical table still merit review at that table.
    second = deepcopy(doc["sections"][0]["blocks"][0])
    second.update(id="tb2", source={"page": 1, "bbox": [0, 50, 100, 100]})
    doc["sections"][0]["blocks"].append(second)
    issues = validation.check_period_unit(v1_view(doc, {}))
    assert [i.bbox for i in issues] == [[0, 0, 100, 50], [0, 50, 100, 100]]


def test_new_records_inherit_printed_header_period_and_a_preexisting_mismatch_stays_blocking():
    doc = _doc()
    wrong = {"key": "year:FY2024", "raw": "FY2024"}
    doc["figures"]["v00"]["period"] = wrong
    records.attach(doc)
    assert doc["figures"]["v01"]["period"]["key"] == "as_at@2025-03-31"
    assert doc["figures"]["v02"]["period"]["key"] == "year:FY2026"
    assert doc["figures"]["v00"]["period"] == wrong
    issues = validation.check_period_unit(v1_view(doc, {}))
    assert [(i.fid, i.actual) for i in issues if i.severity == "blocking"] == [("v00", "FY2024")]


def test_conflicting_header_periods_do_not_supply_a_guessed_period():
    doc = _doc()
    group = doc["sections"][0]["blocks"][0]["page_groups"][0]
    group["header_rows"][1][1]["runs"] = [{"f": "year"}]
    cols = v1_view(doc, {})["sections"][0]["blocks"][0]["columns"]
    assert cols[0]["period"] is None
    assert cols[1]["period"]["key"] == "as_at@2025-03-31"


def test_rendered_header_padding_keeps_a_spanning_date_above_its_columns():
    doc = _doc()
    group = doc["sections"][0]["blocks"][0]["page_groups"][0]
    labels = ["Particulars", "Opening", "Closing", "Movement", "Notes"]
    cells = group["header_rows"][0]
    raw = records.column_periods([], labels, [cells], doc["figures"])
    rendered = records.column_periods([], labels, [{"pad": 1, "cells": cells[1:]}], doc["figures"])
    assert rendered == raw
    assert [(p or {}).get("key") for p in rendered] == [
        None, "as_at@2025-03-31", "as_at@2025-03-31", "year:FY2026", None]


def test_bare_totals_compare_within_their_printed_basis():
    v = v1_view(_doc(), {})
    a = v["figures"]["v00"]
    a.update(period={"key": "year:FY2025", "raw": "FY2025"}, row_label="Total",
             basis="Fixed assets", table_id="A", value="123")
    b = deepcopy(a)
    b.update(id="other", table_id="B", basis="Projects in progress", value="234", raw="234")
    v["figures"] = {a["id"]: a, b["id"]: b}
    v["sections"] = []
    assert not validation.check_cross_tables(v)
    b["basis"] = "Fixed assets"
    assert [(i.fid, i.actual) for i in validation.check_cross_tables(v)] == [("other", "234")]


def test_quarter_header_keeps_its_printed_date_before_a_footnote_mark():
    doc = _doc()
    group = doc["sections"][0]["blocks"][0]["page_groups"][0]
    doc["figures"]["quarter"] = {**doc["figures"]["date"], "id": "quarter",
                                 "kind": "period", "raw": "3 Months ended 31.03.2026"}
    group["header_rows"][0][1]["runs"] = [{"t": "Preceding "}, {"f": "quarter"}, {"t": "# (Audited)"}]
    group["col_labels"][1] = "Preceding 3 Months ended 31.03.2026# (Audited)"
    cols = v1_view(doc, {})["sections"][0]["blocks"][0]["columns"]
    assert cols[0]["period"]["key"] == "quarter@2026-03-31"


def test_two_dates_in_one_header_do_not_turn_into_the_trailing_year():
    doc = _doc()
    group = doc["sections"][0]["blocks"][0]["page_groups"][0]
    doc["figures"]["date2"] = {**doc["figures"]["date"], "id": "date2", "raw": "31st March, 2026"}
    group["header_rows"][0][1]["runs"] = [{"f": "date"}, {"t": " to "}, {"f": "date2"}]
    group["col_labels"][1] = "31st March, 2025 to 31st March, 2026"
    assert v1_view(doc, {})["sections"][0]["blocks"][0]["columns"][0]["period"] is None


def test_subtotals_still_start_at_their_own_note_with_a_shared_header():
    doc = _doc()
    group = doc["sections"][0]["blocks"][0]["page_groups"][0]
    original_rows = group["rows"]
    value_rows = original_rows[1::2]
    group["rows"] = [original_rows[0], value_rows[0], original_rows[2], value_rows[1], value_rows[2]]
    total = {"label_text": "Total", "cells": [{"runs": [{"t": "Total"}]}]}
    for c in range(4):
        parts = [doc["figures"][f"v{n}{c}"] for n in (1, 2)]
        value = str(sum(int(f["value"]) for f in parts) + (5 if c == 1 else 0))
        fid = f"total{c}"
        doc["figures"][fid] = {**parts[0], "id": fid, "value": value, "raw": value}
        total["cells"].append({"runs": [{"f": fid}]})
    group["rows"].append(total)
    issues = validation.check_arithmetic(v1_view(doc, {}))
    assert [(i.fid, i.severity) for i in issues] == [("total1", "blocking")]


def test_extraction_and_final_checks_compare_revenue_only_for_matching_report_bases():
    from app.v2.verify import check_figures

    doc = _doc()
    template = doc["sections"][0]["blocks"][0]
    source = template["source"]
    sections = []
    for i, (basis, amount, other) in enumerate([("Group", "152", "Cash"),
                                                ("Standalone", "138", "Loans"),
                                                ("Group", "153", "Sales")]):
        fid, tid = f"revenue{i}", f"t{i}"
        section = f"s{i}"
        doc["figures"][fid] = {**doc["figures"]["v00"], "id": fid, "table_id": tid, "section_id": section,
                               "row_label": "Revenue", "period": {"key": "year:FY2025", "raw": "FY2025"},
                               "raw": amount, "value": amount}
        group = {"page": 1, "source": source, "header_rows": [], "rows": [
            {"label_text": "Revenue", "cells": [{"runs": [{"t": "Revenue"}]}, {"runs": [{"f": fid}]}]},
            {"label_text": other, "cells": [{"runs": [{"t": other}]}, {"runs": []}]}]}
        block = {**template, "id": tid, "columns": 2, "col_labels": ["Metric", "FY2025"],
                 "periods": [None, {"key": "year:FY2025", "raw": "FY2025"}], "page_groups": [group]}
        sections.append({"id": section, "heading_text": basis, "blocks": [block]})
    doc["sections"] = sections
    doc["figures"] = {k:f for k,f in doc["figures"].items() if k.startswith("revenue")}
    diag = check_figures(doc, {}, None)
    assert diag["by_check"]["cross_table"]["warning"] == 1
    assert any("153" in msg and "152" in msg for msg in diag["warnings_listed"])

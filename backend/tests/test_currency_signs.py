"""Currency signs the digit checks skip: a value shown with another currency's sign than its table's
printed unit (or the report's), and a rupee font's ₹ left as a backtick."""

from __future__ import annotations

from app import validation


def _fig(fid: str, raw: str, page: int = 2) -> dict:
    return {"id": fid, "raw": raw, "kind": "number", "status": "active", "section_id": "s1",
            "source": {"page": page, "bbox": [10, 10, 40, 20]}}


def _schema(figures: dict, blocks: list, currency: str = "INR") -> dict:
    return {"metadata": {"currency": currency}, "figures": figures,
            "sections": [{"id": "s1", "blocks": blocks}]}


def _table(cells: list, *, currency="INR", unit_source="caption") -> dict:
    return {"id": "t1", "type": "table", "unit": "crore", "unit_source": unit_source, "currency": currency,
            "columns": [{"label": "Q2"}], "source": {"page": 2, "bbox": [0, 0, 100, 100]},
            "rows": [{"cells": [{"runs": runs}]} for runs in cells]}


def test_the_sign_of_the_tables_currency_and_no_sign_are_fine():
    figs = {"a": _fig("a", "₹1,234"), "b": _fig("b", "1,234"), "c": _fig("c", "Rs. 450")}
    blocks = [_table([[{"f": "a"}], [{"f": "b"}], [{"f": "c"}]])]
    assert validation.check_currency_signs(_schema(figs, blocks)) == []


def test_another_currencys_sign_than_the_table_unit_is_a_note():
    figs = {"a": _fig("a", "$1,234")}
    found = validation.check_currency_signs(_schema(figs, [_table([[{"f": "a"}]])]))
    assert [(i.check, i.severity, i.fid, i.expected, i.actual) for i in found] == \
        [("period_unit", "warning", "a", "INR", "USD")]
    assert "its table's unit is in INR" in found[0].message


def test_outside_a_labelled_table_the_report_currency_is_the_reference():
    figs = {"a": _fig("a", "€12.5"), "b": _fig("b", "₹3")}
    para = {"id": "p1", "type": "paragraph", "source": {"page": 1, "bbox": [0, 0, 9, 9]},
            "runs": [{"t": "Revenue "}, {"f": "a"}, {"t": " and "}, {"f": "b"}]}
    found = validation.check_currency_signs(_schema(figs, [para]))
    assert [(i.fid, i.expected, i.actual) for i in found] == [("a", "INR", "EUR")]
    assert "the report's currency is INR" in found[0].message
    # a USD report quoting rupees is checked the same way
    assert [i.fid for i in validation.check_currency_signs(_schema(figs, [para], currency="USD"))] == ["a", "b"]


def test_a_backtick_before_a_value_or_a_number_is_a_rupee_to_check():
    figs = {"a": _fig("a", "1,234"), "b": _fig("b", "56")}
    para = {"id": "p1", "type": "paragraph", "source": {"page": 3, "bbox": [0, 0, 9, 9]},
            "runs": [{"t": "Revenue ` "}, {"f": "a"}, {"t": " crore; (` in lakhs) ` 12 and "}, {"f": "b"}]}
    found = validation.check_currency_signs(_schema(figs, [para]))
    assert [(i.fid, i.page, i.actual) for i in found] == [("a", 2, "`"), (None, 3, "`")]
    assert all("₹" in i.message for i in found)


def test_it_runs_with_the_period_and_unit_check():
    figs = {"a": _fig("a", "$1,234")}
    schema = {**_schema(figs, [_table([[{"f": "a"}]])]), "units_mentioned": []}
    schema["metadata"]["reporting_unit_canonical"] = "crore"
    assert any(i.fid == "a" and i.actual == "USD" for i in validation.check_period_unit(schema))

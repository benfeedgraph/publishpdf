"""Fix round 5, arithmetic: a row named like a total that starts a metric group of its own (its category rows
repeating the group above's, as a BRSR safety table sets Employees and Workers under each metric) is no total
of the rows above; a real total under its parts is still checked."""

from __future__ import annotations

from app import validation


def _schema(rows: list[list], ncols: int = 4) -> dict:
    """A table of `rows`: each a list of cells, a cell being words (str), a number (float/int, a figure) or None."""
    figures, out = {}, []
    for k, cells in enumerate(rows):
        cs = []
        for c, v in enumerate(cells):
            if isinstance(v, (int, float)):
                fid = f"f{k}_{c}"
                figures[fid] = {"id": fid, "status": "active", "kind": "number", "value": str(v), "raw": str(v),
                                "source": {"page": 2, "bbox": [0, 0, 1, 1]}}
                cs.append({"runs": [{"f": fid}]})
            else:
                cs.append({"runs": [{"t": v}] if v else []})
        # (as verify.v1_view gives a table: the row's name apart, its other columns its cells)
        out.append({"label_text": cells[0] or "", "cells": cs[1:]})
    cols = [{}, {"period": {"key": "year:FY2026"}}, {"period": {"key": "year:FY2025"}}][:ncols - 1]
    return {"figures": figures, "sections": [{"blocks": [{"type": "table", "rows": out, "columns": cols}]}]}


def test_a_metric_named_total_whose_category_rows_repeat_the_group_above_is_no_total():
    """BRSR p2: LTIFR for Employees and Workers, then "Total recordable work-related injuries" for
    Employees and Workers: the injuries are a metric of their own, never the sum of the LTIFR rows."""
    schema = _schema([["Lost Time Injury Frequency Rate (LTIFR)", "Employees", 0.02, 0.04],
                      [None, "Workers", 0.06, 0.16],
                      ["Total recordable work-related injuries", "Employees", 1, 2],
                      [None, "Workers", 4, 11],
                      ["No. of fatalities", "Employees", 0, 0],
                      [None, "Workers", 1, 2]])
    assert [i for i in validation.check_arithmetic(schema) if i.check == "arithmetic"] == []


def test_a_total_under_its_parts_that_does_not_add_up_still_blocks():
    """Employees and Workers, then their total: a wrong total is caught (one column adds up, one doesn't),
    and a category word set beside every row (the same each time) makes no group of its own."""
    schema = _schema([["Employees", "Permanent", 10, 12], ["Workers", "Permanent", 20, 25],
                      ["Total", "Permanent", 30, 40]])
    got = [i for i in validation.check_arithmetic(schema) if i.check == "arithmetic"]
    assert len(got) == 1 and got[0].severity == "blocking" and got[0].actual == "40" and got[0].expected == "37"


def test_a_total_under_its_parts_that_adds_up_passes():
    schema = _schema([["Employees", None, 10, 12], ["Workers", None, 20, 25], ["Total", None, 30, 37]])
    verified: set = set()
    assert [i for i in validation.check_arithmetic(schema, verified) if i.check == "arithmetic"] == []
    assert {"f2_2", "f2_3"} <= verified

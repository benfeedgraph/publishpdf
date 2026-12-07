"""The 46-figure benchmark as a permanent fixture: 46 figures an outside tester picked by hand from
three public ITC PDF slices (Q2 FY27 investor deck p1-30, FY26 standalone statements p158-187, FY26
BRSR p27-56), each with its value, row, basis, period and unit as the PDF prints it
(tests/fixtures/v2/bench46/figures46.json).

The fixture keeps, for the pages the 46 sit on, the pieces with their words and the labels the app's
model gave them (a stored build, no model calls here). Each test assembles those pages as the app
does and checks every figure twice, like the benchmark's questions (b) and (c):
  - in the document: it sits in a table row (or a chart's point) whose name starts with the row's
    name, under the column whose header names its period;
  - in the export (figures.csv / figures.json, records.export_rows): one record with its signed
    value, its row's name, its period, the basis it sits under (the EPS subsections), and the unit
    as the page prints it; never a money scale on a physical quantity.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from app.v2 import build as bd
from app.v2 import records
from app.v2.assemble import assemble

FIX = Path(__file__).parent / "fixtures" / "v2" / "bench46"
FIGURES = json.loads((FIX / "figures46.json").read_text())["figures"]
DOCS = ("q2", "annual", "sustainability")
_ENUM = re.compile(r"^(?:\(?[ivxlcdm]+[.)]?|\(?[a-z][.)]|\([a-z]\)|[ivxlcdm]+)\s+", re.I)


@pytest.fixture(scope="module")
def built() -> dict:
    out = {}
    for key in DOCS:
        d = json.loads((FIX / f"{key}.json").read_text())
        doc = assemble(d["pages"], d["labels"], bd.metadata(d["metadata"], d["sha256"] or "0" * 64, len(d["pages"])))
        out[key] = (doc, records.export_rows(doc))
    return out


def _norm(s: str) -> str:
    return " ".join((s or "").replace("`", "₹").lower().split())


def _names(label: str, metric: str) -> bool:
    a, b = _norm(label), _norm(metric)
    return a.startswith(b) or _ENUM.sub("", a, count=1).startswith(_ENUM.sub("", b, count=1))


def _period(text: str, tokens: list[str]) -> bool:
    t = _norm(text)
    return all(re.search(r"(?<![\w-])" + re.escape(x.lower()) + r"(?![\w-])", t) for x in tokens)


def _value(f: dict) -> Decimal | None:
    try:
        return Decimal(f.get("value"))
    except Exception:  # noqa: BLE001 - not a number
        return None


def _cases():
    return [pytest.param(f, id=f"{f['doc']}-p{f['page']}-{f['metric'][:24]}-{f['period']}") for f in FIGURES]


def test_the_fixture_holds_46_figures():
    assert len(FIGURES) == 46
    assert {f["doc"] for f in FIGURES} == set(DOCS)


@pytest.mark.parametrize("f", _cases())
def test_figure_sits_under_its_row_and_period(built, f):
    """(b) in the document: a table row named for it, the column of its period (a chart: the point
    whose axis label names the period)."""
    doc, _ = built[f["doc"]]
    want = Decimal(f["expected"])
    figs = doc["figures"]
    for s in doc["sections"]:
        for b in s["blocks"]:
            if b["type"] == "table":
                for g in b["page_groups"]:
                    if g.get("page") != f["page"]:
                        continue
                    labels = g.get("col_labels") or b.get("col_labels") or []
                    cols = [c for c, lab in enumerate(labels) if c and _period(lab, f["period_tokens"])]
                    for r in g["rows"]:
                        if not _names(r.get("label_text") or "", f["metric"]):
                            continue
                        for c in cols:
                            cell = r["cells"][c] if c < len(r["cells"]) else {"runs": []}
                            if any("f" in x and _value(figs[x["f"]]) == want for x in cell["runs"]):
                                return
            if b["type"] == "chart" and f["kind"] == "chart" and b["source"]["page"] == f["page"]:
                for p in b["points"]:
                    cat = b["categories"][p["category"]]["name"]
                    if _period(cat, f["period_tokens"]) and _value(figs[p["figure"]]) == want:
                        return
    pytest.fail(f"{f['expected']} is not under “{f['metric']}” / {f['period']} on page {f['page']}")


@pytest.mark.parametrize("f", _cases())
def test_figure_record_in_the_export(built, f):
    """(c) the export: value, row name, period, basis and the unit as printed, as one record."""
    _, rows = built[f["doc"]]
    want = Decimal(f["expected"])
    unit_re, not_re = re.compile(f["unit_re"]["export"], re.I), re.compile(f["unit_re"]["not"], re.I)
    cands = [r for r in rows if r["page"] == f["page"] and _value(r) == want]
    assert cands, f"no record of {f['expected']} on page {f['page']}"
    why = []
    for r in cands:
        if not _names(r["row_label"] or "", f.get("label") or f["metric"]):
            why.append(f"row {r['row_label']!r}")
            continue
        if not _period(r["period"] or "", f["period_tokens"]):
            why.append(f"period {r['period']!r}")
            continue
        if not r["unit"] or not unit_re.search(r["unit"]) or not_re.search(r["unit"]):
            why.append(f"unit {r['unit']!r}")
            continue
        if f.get("basis_re", "") and f["basis_re"].startswith("^"):
            inner = (r["basis"] or "").split("›")[-1].strip()
            if not re.search(f["basis_re"], inner, re.I):
                why.append(f"basis {inner!r}")
                continue
        return
    pytest.fail(f"{f['expected']} p{f['page']}: " + "; ".join(why))


def test_no_money_scale_on_a_physical_quantity(built):
    """The BRSR figures in TJ, million kilolitres and kilo tonnes of CO2 equivalent carry their own
    unit and no money scale or currency (the report's unit was lakh)."""
    _, rows = built["sustainability"]
    for f in (f for f in FIGURES if f["doc"] == "sustainability"):
        r = next(r for r in rows if r["page"] == f["page"] and _value(r) == Decimal(f["expected"])
                 and _names(r["row_label"] or "", f["metric"]))
        assert r["scale"] is None and r["currency"] is None, r


def test_per_share_amount_is_in_rupees_not_crore(built):
    _, rows = built["annual"]
    eps = [r for r in rows if r["page"] == 2 and _norm(r["row_label"] or "").startswith("(a) basic")]
    assert eps and all(r["scale"] == "absolute" and r["currency"] == "INR" for r in eps if r["value"])


def test_footnote_mark_keeps_the_value_a_number(built):
    """“12,334#”: the value is 12334 (a number, in its column), the mark its note."""
    _, rows = built["sustainability"]
    r = next(r for r in rows if r["page"] == 11 and r["raw"] == "12,334")
    assert r["kind"] == "number" and r["value"] == "12334"

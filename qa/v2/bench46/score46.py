"""Score the 46 benchmark figures on a v2 build's site bundle (stdlib only; run with python3 -I).

    python3 -I qa/v2/bench46/score46.py backend/tests/fixtures/v2/bench46/figures46.json \
        <q2|annual|sustainability> <bundle dir: the site files with figures.csv> [--json out.json]

The 46: figures an outside tester picked by hand from three public ITC PDF slices (Q2 FY27 investor
deck p1-30, FY26 standalone statements p158-187, FY26 BRSR p27-56); backend/tests/test_v2_bench46.py
checks the same 46 on the assembled document.

For every figure, three questions (written from scratch; the outside tester's scripts are not run):
 (a) text: the number is in the text (visible text, cut text layers, values tables) of the web page
     that holds its source page (the file with the page's anchor id="p<n>");
 (b) html: on that page a real table (a <table>: a data table or a chart's values table) has a row
     whose label starts with the metric, a column whose header names the period, and that cell
     holds the number (signed); the basis shows (the table's caption, the page headings, or the
     nearest label-only row above, as the fixture asks) and the unit as printed is visible in the
     table (caption, header, the row itself) or in the text just above it;
 (c) export: figures.csv (or figures.json) has one record of this figure: same page, same signed
     value, a label that starts with the metric, a period naming the period, the right unit (never
     a financial scale unit on a physical quantity), and the basis when the fixture asks for it.
Also reported (not part of the three): (c2) the table's own CSV (data/<block>.csv) holds the
value under the right row and column header.
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
from decimal import Decimal, InvalidOperation

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import htmltables as H  # noqa: E402

_NUM = re.compile(r"(?<![\w.])(\(\s*[\d,]+(?:\.\d+)?\s*\)|[-−–]?\s?[\d,]+(?:\.\d+)?)(?![\d])")


def dec(s) -> Decimal | None:
    try:
        return Decimal(str(s))
    except (InvalidOperation, ValueError, TypeError):
        return None


def numbers(s: str) -> list[Decimal]:
    out = []
    for m in _NUM.finditer((s or "").replace("−", "-")):
        t = m.group(1).replace(",", "").replace(" ", "").replace("–", "-").replace("−", "-")
        if t.startswith("("):
            t = "-" + t[1:-1]
        d = dec(t)
        if d is not None and re.search(r"\d", t):
            out.append(d)
    return out


def norm(s: str) -> str:
    s = (s or "").replace("’", "'").replace("`", "₹")
    return " ".join(s.lower().split())


_ENUM = re.compile(r"^(?:\(?[ivxlcdm]+[.)]?|\(?[a-z][.)]|\([a-z]\)|[ivxlcdm]+)\s+", re.I)


def label_matches(label: str, metric: str) -> bool:
    """The row's label starts with the metric, once its own enumerator ("I", "(a)", "XIV") is set
    aside (the metric may carry its enumerator too)."""
    lab, met = norm(label), norm(metric)
    if lab.startswith(met):
        return True
    lab2 = _ENUM.sub("", lab, count=1)
    met2 = _ENUM.sub("", met, count=1)
    return lab2.startswith(met2) and (lab2[len(met2):len(met2) + 1] in ("", " ", "^", "*", "#", "(", ",") or met2.endswith("("))


def period_matches(text: str, tokens: list[str]) -> bool:
    t = norm(text).replace("–", "-")
    return all(re.search(r"(?<![\w-])" + re.escape(tok.lower()) + r"(?![\w-])", t) for tok in tokens)


def page_files(bundle: str) -> dict[int, str]:
    out = {}
    for root, _, files in os.walk(bundle):
        for f in files:
            if f.endswith(".html"):
                p = os.path.join(root, f)
                for m in re.finditer(r'id="p(\d+)"', open(p, encoding="utf-8").read()):
                    out.setdefault(int(m.group(1)), p)
    return out


def all_text(node: H.Node) -> str:
    """Every text of the page's main content: visible text, SVG text layers, values tables (only
    scripts and styles left out)."""
    return node.text_content()


def preceding_text(table: H.Node, limit: int = 600) -> str:
    """The text set just before the table in its section (its siblings and its parents' earlier
    siblings), up to `limit` characters."""
    out = ""
    n = table
    while n.parent is not None and len(out) < limit:
        sib = n.parent.children
        i = sib.index(n)
        for c in reversed(sib[:i]):
            t = c if isinstance(c, str) else (c.text_content() if c.tag not in H.SKIP else "")
            out = (t + " " + out).strip()
            if len(out) >= limit:
                break
        if n.parent.tag in ("section", "article", "main"):
            break
        n = n.parent
    return out[-limit:]


def headings(root: H.Node) -> str:
    return " ".join(n.text_content() for n in root.iter() if n.tag in ("h1", "h2", "h3", "h4", "title"))


def table_parts(t: H.Node):
    g = H.grid(t)
    cap = " ".join(c.text_content() for c in t.children if isinstance(c, H.Node) and c.tag == "caption")
    # header rows: rows of th only (any th row before the first row holding a td)
    head, body = [], []
    for r in g:
        if not body and r and all(c["th"] for c in r) and not any(numbers(c["text"]) and not re.search(r"(19|20)\d\d|FY\s?\d", c["text"]) for c in r[1:]):
            head.append(r)
        else:
            body.append(r)
    return g, cap, head, body


def check_html(f: dict, root: H.Node) -> tuple[bool, str]:
    want = dec(f["expected"])
    unit_re = re.compile(f["unit_re"]["html"], re.I)
    basis_re = re.compile(f["basis_re"], re.I) if f.get("basis_re") else None
    heads = headings(root)
    why = "no table row with this label"
    for t in root.iter():
        if t.tag != "table":
            continue
        g, cap, head, body = table_parts(t)
        if not body:
            continue
        ncol = max(len(r) for r in g)
        # the column naming the period: its header cells (joined over the header rows)
        cols = []
        for c in range(1, ncol):
            htxt = " ".join(r[c]["text"] for r in head if c < len(r))
            if period_matches(htxt, f["period_tokens"]):
                cols.append(c)
        chart_mode = not cols
        for i, r in enumerate(body):
            if not r or not label_matches(r[0]["text"], f["metric"]) and not chart_mode:
                continue
            if chart_mode:
                # a chart's values table: one row per point (label, series, value): the row's
                # label (and series) name the period
                rowtxt = " ".join(c["text"] for c in r[:-1])
                if f["kind"] != "chart" or not period_matches(rowtxt, f["period_tokens"]):
                    continue
                vals = numbers(r[-1]["text"]) if r else []
            else:
                vals = [v for c in cols if c < len(r) for v in numbers(r[c]["text"])]
            if want not in vals:
                why = f"row found, value under the period column is {vals!r}"
                continue
            # the basis
            if basis_re:
                above = ""
                if f.get("basis_re", "").startswith("^"):
                    # the nearest label-only row above this one (a subsection's name)
                    for r2 in reversed(body[:i]):
                        if r2 and not any(numbers(c["text"]) for c in r2[1:]) and r2[0]["text"]:
                            above = r2[0]["text"]
                            break
                    ok_basis = bool(basis_re.search(above.strip()))
                else:
                    ok_basis = bool(basis_re.search(cap) or basis_re.search(heads) or basis_re.search(preceding_text(t)))
                if not ok_basis:
                    why = f"value right, basis not shown (above: {above!r})"
                    continue
            # the unit as printed
            unit_where = " ".join([cap] + [c["text"] for hr in head for c in hr] + [c["text"] for c in r]
                                  + [preceding_text(t, 300)])
            if chart_mode:
                fig = t
                while fig.parent is not None and fig.tag not in ("figure", "section"):
                    fig = fig.parent
                unit_where += " " + fig.text_content()
            if not unit_re.search(unit_where):
                why = "value right, unit not visible"
                continue
            return True, "ok"
    return False, why


def records(bundle: str) -> list[dict]:
    """figures.csv rows (or figures.json's) of the report."""
    for root, _, files in os.walk(bundle):
        if "figures.csv" in files:
            with open(os.path.join(root, "figures.csv"), encoding="utf-8") as fh:
                return list(csv.DictReader(fh))
    for root, _, files in os.walk(bundle):
        if "figures.json" in files:
            return json.load(open(os.path.join(root, "figures.json"), encoding="utf-8"))["figures"]
    return []


LABEL_KEYS = ("row_label", "label", "metric", "row")
PERIOD_KEYS = ("period", "period_label", "col_label", "column")
UNIT_KEYS = ("unit", "unit_label", "unit_text")
BASIS_KEYS = ("basis", "context", "group", "table_title", "section_title", "title", "section")


def _get(r: dict, keys) -> str:
    return " ".join(str(r.get(k) or "") for k in keys if r.get(k) not in (None, ""))


def check_export(f: dict, recs: list[dict], strict: bool = False) -> tuple[bool, str]:
    """`strict`: the record's own period field names the period (not only its column header)."""
    want = dec(f["expected"])
    ure, unot = re.compile(f["unit_re"]["export"], re.I), re.compile(f["unit_re"]["not"], re.I)
    cands = [r for r in recs if str(r.get("page") or r.get("source_page")) == str(f["page"]) and dec(r.get("value")) == want]
    if not cands:
        return False, "no record with this value on this page"
    why = "value found; no label/period/unit fields"
    for r in cands:
        lab = _get(r, LABEL_KEYS)
        if not lab or not label_matches(lab, f.get("label") or f["metric"]):
            why = f"label {lab[:50]!r}"
            continue
        per = _get(r, PERIOD_KEYS)
        if not period_matches(per, f["period_tokens"]):
            why = f"period {per[:50]!r}"
            continue
        unit = _get(r, UNIT_KEYS)
        if not ure.search(unit) or unot.search(unit):
            why = f"unit {unit[:50]!r}"
            continue
        if f.get("basis_re", "") and f["basis_re"].startswith("^"):
            b = _get(r, BASIS_KEYS).split("›")[-1].strip()     # the innermost basis
            if not re.search(f["basis_re"].strip("^$"), b, re.I):
                why = f"basis {b[:60]!r}"
                continue
        if strict and not period_matches(str(r.get("period") or ""), f["period_tokens"]):
            why = f"period field {str(r.get('period'))[:40]!r}"
            continue
        return True, "ok"
    return False, why


def check_table_csv(f: dict, bundle: str) -> bool:
    want = dec(f["expected"])
    for root, _, files in os.walk(bundle):
        if os.path.basename(root) != "data":
            continue
        for fn in files:
            rows = list(csv.reader(open(os.path.join(root, fn), encoding="utf-8")))
            if not rows:
                continue
            hdr = rows[0]
            if hdr[:3] == ["label", "series", "value"]:
                for r in rows[1:]:
                    if f["kind"] == "chart" and period_matches(" ".join(r[:2]), f["period_tokens"]) and want in numbers(r[2]):
                        return True
                continue
            cols = [i for i, h in enumerate(hdr) if i and period_matches(h, f["period_tokens"])]
            for r in rows[1:]:
                if r and r[-1] == str(f["page"]) and label_matches(r[0], f["metric"]):
                    if any(want in numbers(r[c]) for c in cols if c < len(r)):
                        return True
    return False


def main() -> int:
    fixture, key, bundle = sys.argv[1:4]
    out_json = sys.argv[sys.argv.index("--json") + 1] if "--json" in sys.argv else None
    figs = [f for f in json.load(open(fixture))["figures"] if f["doc"] == key]
    files = page_files(bundle)
    recs = records(bundle)
    roots: dict[str, H.Node] = {}
    results = []
    for f in figs:
        path = files.get(f["page"])
        res = {k: f[k] for k in ("doc", "page", "metric", "basis", "period", "unit", "expected")}
        if not path:
            res.update(text=False, html=False, export=False, why_html="page not on any web page")
        else:
            if path not in roots:
                roots[path] = H.parse(open(path, encoding="utf-8").read())
            root = roots[path]
            res["file"] = os.path.relpath(path, bundle)
            res["text"] = dec(f["expected"]) in numbers(all_text(root))
            res["html"], res["why_html"] = check_html(f, root)
        res["export"], res["why_export"] = check_export(f, recs)
        res["export_strict"] = check_export(f, recs, strict=True)[0]
        res["table_csv"] = check_table_csv(f, bundle)
        results.append(res)
    n = len(results)
    print(f"{key}: n={n} text={sum(r['text'] for r in results)} html={sum(r['html'] for r in results)} "
          f"export={sum(r['export'] for r in results)} (period field too: {sum(r['export_strict'] for r in results)}) table_csv={sum(r['table_csv'] for r in results)}")
    for r in results:
        if not (r["text"] and r["html"] and r["export"]):
            print(f"  p{r['page']} {r['metric'][:40]:40} {r['period']:12} {r['expected']:>10} "
                  f"text={int(r['text'])} html={int(r['html'])} ({r.get('why_html','')}) "
                  f"export={int(r['export'])} ({r['why_export']})")
    if out_json:
        json.dump(results, open(out_json, "w"), ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())

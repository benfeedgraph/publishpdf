"""One figure, one record: what a number is, read from its own page.

    attach(doc, boxes=None)   after assembly: every figure set in a table, a chart or a KPI tile gets
                              its record (below); a table that prints its own unit gets that unit
    export_rows(doc)          the rows of figures.csv / figures.json, one per figure

A figure's record, all from the page itself:
  row_label   the words that name its row (as assemble set them; a chart's category, a tile's label)
  col_label   the words over its column on its own page (a chart's series), and `period`, the
              period those words name
  basis       what it is a figure of beyond its row: the table's (or chart's) title, then the
              label-only rows it sits under ("XVII Earnings per equity share …" › "For Continuing
              Operations"). A label-only row heads the rows after it set at the indent of the first
              of them, or deeper (read from the label pieces' boxes); a row set left of that
              indent ends it, and so does the next label-only row set at or left of its own start.
  unit_text   the unit as the page prints it for this figure, and `unit_from`, where it was read.
              Nearest first: the figure's own cell ("1,800 cr."), its row's label ("Total volume
              of water withdrawal (in million kilolitres)"), its row's cell in a unit column
              ("kilo tonnes of CO2 equivalent"), the label-only row heading it ("Water withdrawal
              by source (in million kilolitres)"), its column's header ("… 31st March, 2026
              (₹ in Crores)"), the table's corner over the row names ("Rs. Cr.", "Parameter (All
              quantities in TJ except where specified)"), the table's caption, a line set just
              above the table that is only a bracketed note.
  unit, currency  from the printed unit: its scale and currency when it names a money amount
              ("crore", INR); "absolute" for a currency named alone ("(in ₹)": an amount in rupees,
              such as a per-share amount); else the printed unit itself (a physical quantity or a
              ratio: "million kilolitres", "GJ/Million USD"), with no currency. A percent, a
              multiple or bps keeps its own sign's unit.
  The nearest printed unit wins: a row's own "(in ₹)" over its column's "(₹ in Crores)", that over
  the table's caption. A note naming more than one unit ("₹ in crore, except per share data") is
  kept as printed, unparsed, as the unit of the figures nothing nearer names a unit for. When the
  page prints no unit: a table's figure has the document's unit, as an assumption
  (`unit_from: "report"`, exported as "document (assumed)"), which the figure checks flag; a
  chart's or a tile's figure has no unit.

What reads as a unit — no list of units or of metrics: the only words read are the preposition
"in" that opens a unit note, and the currency signs and money scales tokens.py already knows:
  - a bracketed note opening with "in": "(in million kilolitres)", "(in ₹)", "(in GJ/Million USD)";
  - a note naming a money scale ("₹ in Crores", "Rs. Cr.": tokens.detect_unit's forms), where the
    scale stands alone (not "million kilolitres", which scales a measure), or a currency alone ("(₹)");
  - for a whole table (its corner or caption), also a bracketed note with "in" inside it and a word
    after the "in": "(All quantities in TJ except where specified)";
  - a cell of a unit column: a column between the row names and the values whose cells are a few
    words with no number in them, in every row that has values.
A note with a number in it ("Face Value ₹ 1.00 each") is never a unit; digits set against letters
("CO2", "tCO2e") are part of a word, not a number.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from app.extraction.dates import Period, header_notes, parse_column_period, parse_period
from app.extraction.schema_builder import _period_from_label
from app.extraction.tokens import _UNIT_RE, CURRENCY_CODES, UNIT_CANON

UNIT_CELL_WORDS = 8     # a unit column's cell, or a caption read whole as a unit, is a short name: at most this many words
INDENT_TOL = 2.0        # lines set at one indent start within this many points of each other
_BRACKET = re.compile(r"\(([^()]*)\)")
_LOOSE_DIGIT = re.compile(r"(?<![^\W\d_])\d")          # a digit not set against a letter: a number
_WORD = re.compile(r"[^\W\d_]{2,}")                    # a word of two letters or more
_IN_START = re.compile(r"(?i)^in\s+")
_IN = re.compile(r"(?i)\sin\s")
_CUR = re.compile("(?i)(?<![^\\W\\d_])(" + "|".join(re.escape(k) for k in sorted(CURRENCY_CODES, key=len, reverse=True))
                  + ")(?![^\\W\\d_])")
VALUE_KINDS = ("number", "nil")
OWN_UNIT_KINDS = ("percent", "bps", "multiple")
MONEY = frozenset(UNIT_CANON.values()) | {"absolute"}


# ------------------------------------------------------------------ text helpers


def _runs(x: Any) -> list:
    if isinstance(x, dict):
        x = x.get("runs") or x.get("model_runs") or []
    return x if isinstance(x, list) else []


def _text(x: Any, figures: dict) -> str:
    if isinstance(x, str):
        return " ".join(x.split())
    out = []
    for r in _runs(x):
        if isinstance(r, dict):
            out.append(r["t"] if "t" in r else (figures.get(r.get("f")) or {}).get("raw") or "")
    return " ".join("".join(out).split())


def _fids(x: Any) -> list[str]:
    return [r["f"] for r in _runs(x) if isinstance(r, dict) and "f" in r]


def notes(text: str) -> list[str]:
    """The bracketed notes in a label, in order."""
    return [m.group(1).strip() for m in _BRACKET.finditer(text or "") if m.group(1).strip()]


def _scale(text: str) -> tuple[str | None, str | None, bool]:
    """(money scale, currency, the scale scales a measure) a text names, where the scale stands as
    a word of its own. A scale followed by a word ("million kilolitres", "million-person hours")
    scales that measure; with a currency named, it is money all the same ("₹ in crore except …")."""
    for m in _UNIT_RE.finditer(text or ""):
        a = m.start("unit")
        if a > 0 and text[a - 1].isalnum():
            continue
        cur = m["cur"] or m["cur2"]
        rest = text[m.end():]
        measure = bool(re.match(r"[\s-]+[^\W\d_]{2,}", rest))
        return UNIT_CANON[m["unit"].lower()], CURRENCY_CODES.get(cur.lower()) if cur else None, measure
    return None, None, False


def currency_of(text: str) -> str | None:
    m = _CUR.search(text or "")
    return CURRENCY_CODES.get(m.group(1).lower()) if m else None


def _money_scale(s: str) -> bool:
    scale, cur, measure = _scale(s)
    return bool(scale) and (bool(cur) or not measure)


def _currency_alone(s: str) -> bool:
    return bool(currency_of(s)) and not _WORD.search(_CUR.sub("", s))


def is_unit_note(note: str, *, table_level: bool = False, bracketed: bool = True) -> bool:
    """A note that states the unit of the numbers it heads (the module's docstring)."""
    s = " ".join((note or "").split())
    if not s or _LOOSE_DIGIT.search(s):
        return False
    if _money_scale(s) or _currency_alone(s):
        return True
    if not bracketed:
        return False
    if _IN_START.match(s):
        return bool(_WORD.search(_IN_START.sub("", s)) or currency_of(s))
    return table_level and bool(_IN.search(f" {s} ")) and bool(_WORD.search(re.split(r"(?i)\sin\s", f" {s} ", 1)[-1]))


def unit_of(note: str) -> tuple[str, str | None, str]:
    """(unit, currency, the unit as printed) of a unit note. Money: its scale and the currency the
    note names (none when it names none: "Lakhs" may count people), or "absolute" for a currency
    alone. Anything else is a measure, named as printed. A ratio ("GJ/Crore INR") is money only
    when its numerator is."""
    printed = " ".join((note or "").split())
    shown = _IN_START.sub("", printed)
    num = shown.split("/", 1)[0]
    ratio = "/" in shown
    scale, cur, measure = _scale(num)
    cur = cur or currency_of(num)
    if scale and (cur or not measure) and not (ratio and not cur):
        if _WORD.search(_UNIT_RE.sub("", num)):
            # more than one unit in it ("₹ in crore, except per share data"): kept as printed,
            # unparsed; a row's or a column's own unit, nearer, is read before it
            return shown, None, shown
        return scale, cur, shown
    if not ratio and _currency_alone(num):
        return "absolute", currency_of(num), shown
    return shown, None, shown


# ------------------------------------------------------------------ tables


def _phrase(text: str) -> str:
    """The unit phrase of a line that is not only a unit ("Key figures USD million" -> "USD
    million"): the money scale with its currency, else the line."""
    for m in _UNIT_RE.finditer(text):
        if m.start("unit") == 0 or not text[m.start("unit") - 1].isalnum():
            return " ".join(text[m.start():m.end()].split())
    return text


def _cells(row: dict) -> list[dict]:
    return row.get("cells") or []


def _label_x(cell: dict, boxes: dict | None) -> float | None:
    xs = [boxes[i][0] for i in cell.get("ids") or [] if boxes and i in boxes]
    return min(xs) if xs else None


def _has_value(cell: dict, figures: dict) -> bool:
    return any((figures.get(f) or {}).get("kind") in VALUE_KINDS + OWN_UNIT_KINDS for f in _fids(cell))


def unit_column(groups: list[dict], figures: dict) -> int | None:
    """The first column after the row names, when it is a unit column: in every row that has
    values after it, the row has its own name and this column's cell is a short name with no number
    in it; and its names recur from row to row (a few units for many rows), or each reads as a unit
    note. (A column naming what each row counts for — a place, a product, "Employees" then "Workers"
    under one row name — has a different name in each row, or rows without their own name.)"""
    texts: list[str] = []
    for g in groups:
        for r in g.get("rows") or []:
            cells = _cells(r)
            if not any(_has_value(cells[k], figures) for k in range(2, len(cells))):
                continue
            t = _text(cells[1], figures) if len(cells) > 1 else ""
            if not _text(cells[0], figures) or not t or _has_value(cells[1], figures) \
                    or len(t.split()) > UNIT_CELL_WORDS or not _WORD.search(t) or _LOOSE_DIGIT.search(t):
                return None
            texts.append(t.casefold())
    if not texts:
        return None
    if len(set(texts)) < len(texts) or all(is_unit_note(t, bracketed=False) for t in texts):
        return 1
    return None


def _cell_unit(x: Any, fid: str) -> str | None:
    """A money unit printed right after the figure, in its own cell or line ("1,800 cr."), that
    scales no measure of its own ("10 million tonnes" names tonnes, not money)."""
    runs = _runs(x)
    for k, r in enumerate(runs):
        if isinstance(r, dict) and r.get("f") == fid and k + 1 < len(runs) and "t" in runs[k + 1]:
            words = " ".join(runs[k + 1]["t"].split()[:3])
            m = _UNIT_RE.match(words)
            if m and _money_scale(words):
                return words[:m.end()]
    return None


def _set_unit(f: dict, found: tuple[str, str] | None, rep: tuple, *, assumed: bool) -> None:
    if f.get("kind") in OWN_UNIT_KINDS:
        f["unit_text"], f["unit_from"] = _own_sign(f), "number"
        return
    if f.get("kind") not in VALUE_KINDS:
        return
    if found:
        u, cur, shown = unit_of(found[1])
        f["unit"], f["currency"], f["unit_text"], f["unit_from"] = u, cur, shown, found[0]
    elif assumed:
        f["unit_text"], f["unit_from"] = None, "report"
    else:
        f["unit"], f["currency"], f["unit_text"], f["unit_from"] = None, None, None, None


def _own_sign(f: dict) -> str:
    """A percent's, a multiple's or a bps figure's own sign, as printed after its digits."""
    return re.sub(r"^[^\d]*[\d.,]+", "", f.get("raw") or "").strip(" )")


def header_period(label: str):
    """The period a column's header names (schema_builder._period_from_label), else the period its
    first or last words name, its other words set aside ("FY 2025-26 Current Financial Year")."""
    p = _period_from_label(label) if label else None
    if p or not label:
        return p
    words = header_notes(label)[1].split()
    for k in range(min(4, len(words) - 1), 0, -1):
        for part in (words[:k], words[-k:]):
            p = parse_period(" ".join(part))
            if p:
                return p
    return None


def _cell_periods(cell: dict, figures: dict) -> list[Period]:
    """Periods printed in one header cell, excluding any following metric or footnote."""
    runs = cell.get("runs") or []
    timed = [i for i, run in enumerate(runs)
             if (figures.get(run.get("f")) or {}).get("kind") in {"date", "period"}]
    if len(timed) > 1:
        return [p for i in timed if (p := parse_column_period(figures[runs[i]["f"]]["raw"]))]
    if timed:
        phrase = _text(runs[:timed[0] + 1], figures)
        period = parse_column_period(phrase)
        if period is None and re.match(r"^up\s*to\s+", phrase, re.I):
            period = _period_from_label(phrase)
        if period:
            return [period]
    text = _text(runs, figures)
    period = _period_from_label(text) if re.fullmatch(r"(?:19|20)\d{2}", text) else parse_column_period(text)
    return [period] if period else []


def column_periods(stored: list, labels: list[str], header: list, figures: dict) -> list:
    """Use a printed header cell only for columns its span covers and with one distinct period."""
    periods = list(stored) + [None] * (len(labels) - len(stored))
    if all(periods[1:]):
        return periods
    printed = [{} for _ in labels]
    for row in header:
        # The renderer wraps the saved cells with their leading empty-column count.
        if isinstance(row, dict):
            start, cells = row.get("pad", 0), _cells(row)
        else:
            start, cells = 0, row
        for cell in cells:
            end = start + cell.get("colspan", 1)
            for p in _cell_periods(cell, figures):
                for candidates in printed[start:end]:
                    candidates[p.key] = p
            start = end
    for c, label in enumerate(labels[1:], 1):
        if periods[c] is None:
            candidates = printed[c]
            if len(candidates) == 1:
                periods[c] = next(iter(candidates.values())).as_json()
            elif not candidates and (p := header_period(label)):
                periods[c] = p.as_json()
    return periods


def _table(b: dict, title: str, above: str, figures: dict, boxes: dict | None, rep: tuple) -> None:
    groups = b.get("page_groups") or []
    if not groups:
        return
    ucol = unit_column(groups, figures)
    table_unit = None
    for gi, g in enumerate(groups):
        labels = list(g.get("col_labels") or b.get("col_labels") or [])
        corner = labels[0] if labels else ""
        cap = _text(g.get("caption"), figures) or _text(b.get("caption"), figures)
        tlevel = [("table header", n) for n in notes(corner) if is_unit_note(n, table_level=True)]
        if corner and "(" not in corner and is_unit_note(corner, table_level=True, bracketed=False):
            tlevel.append(("table header", _phrase(corner)))
        tlevel += [("caption", n) for n in notes(cap) if is_unit_note(n, table_level=True)]
        if cap and "(" not in cap and len(cap.split()) <= UNIT_CELL_WORDS and is_unit_note(cap, bracketed=False):
            tlevel.append(("caption", _phrase(cap)))
        if above and gi == 0:
            tlevel += [("above the table", n) for n in notes(above) if is_unit_note(n, table_level=True)]
        col_unit = {c: next((n for n in notes(lab) if is_unit_note(n, table_level=True)), None)
                    for c, lab in enumerate(labels) if c}
        periods = column_periods(g.get("periods") or [], labels, g.get("header_rows") or [], figures)
        if "periods" in g:
            g["periods"] = periods
        if gi == 0 and "periods" in b:
            b["periods"] = column_periods(b["periods"] or [], b.get("col_labels") or labels,
                                          g.get("header_rows") or [], figures)
        if tlevel and table_unit is None:
            table_unit = tlevel[0]
        heads: list[dict] = []                     # the label-only rows heading this row, outermost first
        for r in g.get("rows") or []:
            cells = _cells(r)
            if not cells:
                continue
            label = r.get("label_text") or _text(cells[0], figures)
            lx = _label_x(cells[0], boxes)
            is_head = bool(label) and not any(_has_value(cells[k], figures) for k in range(1, len(cells)) if k != ucol)
            if lx is None:
                heads = []
            else:
                heads = [h for h in heads
                         if not (lx <= h["x"] + INDENT_TOL if is_head
                                 else h["child_x"] is not None and lx < h["child_x"] - INDENT_TOL)]
                for h in heads:
                    if h["child_x"] is None:
                        h["child_x"] = lx
            if is_head:
                if lx is not None:
                    heads.append({"x": lx, "child_x": None, "label": label,
                                  "unit": next((n for n in notes(label) if is_unit_note(n)), None)})
                continue
            row_note = next((n for n in notes(label) if is_unit_note(n)), None)
            head_unit = next((h["unit"] for h in reversed(heads) if h["unit"]), None)
            basis = " › ".join([title] * bool(title) + [h["label"] for h in heads]) or None
            ucell = _text(cells[ucol], figures) if ucol is not None and ucol < len(cells) else ""
            for k in range(1, len(cells)):
                if k == ucol:
                    continue
                for fid in _fids(cells[k]):
                    f = figures.get(fid)
                    if not f:
                        continue
                    f["basis"] = basis
                    if not f.get("period") and k < len(periods) and periods[k] and f.get("kind") in VALUE_KINDS + OWN_UNIT_KINDS:
                        f["period"] = periods[k]
                    own = _cell_unit(cells[k], fid)
                    found = (("cell", own) if own else ("row label", row_note) if row_note
                             else ("unit column", ucell) if ucell and ucol is not None and ucol < k
                             else ("row group", head_unit) if head_unit
                             else ("column header", col_unit[k]) if col_unit.get(k)
                             else tlevel[0] if tlevel else None)
                    _set_unit(f, found, rep, assumed=True)
    if table_unit:
        u, cur, _shown = unit_of(table_unit[1])
        b["unit"], b["currency"], b["unit_source"] = u, cur, "caption"


# ------------------------------------------------------------------ charts and tiles


def _name(x: Any, figures: dict) -> str:
    if isinstance(x, dict):
        return " ".join(str(x.get("name") or _text(x, figures)).split())
    return " ".join(str(x or "").split())


def _when(name: str):
    """The period a chart's axis or series label names ("Q2 FY27", "FY26", "2025"), if any."""
    return (_period_from_label(name) or parse_period(name)) if name else None


def _chart(b: dict, title: str, figures: dict, rep: tuple) -> None:
    printed = " ".join([_text(t, figures) for t in b.get("texts") or []] + [_text(b.get("title"), figures)]
                       + [_text(n, figures) for n in b.get("notes") or []])
    unit = b.get("unit")
    unit = unit if isinstance(unit, str) else _text(unit, figures)
    found = ("chart", unit) if unit and " ".join(unit.split()).lower() in printed.lower() \
        and not _LOOSE_DIGIT.search(unit) else None
    cats, series = b.get("categories") or [], b.get("series") or []
    ctitle = _text(b.get("title"), figures)
    basis = _path(title, ctitle) or None
    for p in b.get("points") or []:
        f = figures.get(p.get("figure") or "")
        if not f:
            continue
        ci, si = p.get("category"), p.get("series")
        cname = _name(cats[ci], figures) if isinstance(ci, int) and 0 <= ci < len(cats) else ""
        sname = _name(series[si], figures) if isinstance(si, int) and 0 <= si < len(series) else ""
        cper = _when(cname)
        sper = None if cper else _when(sname)
        # the figure's row is what is measured, its column the period it is measured for: a chart
        # with periods along its axis measures its series (or, with one series, its title)
        if cper:
            row, col, per = sname or ctitle, cname, cper
        else:
            row, col, per = cname, sname, sper
        f["row_label"] = row or f.get("row_label")
        f["col_label"] = col or f.get("col_label")
        if per and not f.get("period"):
            f["period"] = per.as_json()
        f["basis"] = basis
        _set_unit(f, found, rep, assumed=False)


def _tiles(b: dict, title: str, figures: dict, rep: tuple) -> None:
    for t in b.get("tiles") or []:
        label = _text(t.get("label"), figures)
        for fid in _fids(t.get("value")):
            f = figures.get(fid)
            if not f:
                continue
            f["basis"] = title or None
            f["row_label"] = label or f.get("row_label")
            own = _cell_unit(t.get("value"), fid)
            note = next((n for n in notes(label) if is_unit_note(n)), None)
            _set_unit(f, ("tile", own) if own else ("tile label", note) if note else None, rep, assumed=False)


def _prose(runs: list, figures: dict, rep: tuple) -> None:
    """A figure in running text: a money unit only when one is printed right after it; the unit
    the tokenizer read off the next word otherwise stays."""
    for fid in _fids(runs):
        f = figures.get(fid)
        if not f or "unit_from" in f:
            continue
        own = _cell_unit(runs, fid)
        if own:
            _set_unit(f, ("next to it", own), rep, assumed=False)
        elif f.get("kind") in OWN_UNIT_KINDS:
            f["unit_text"], f["unit_from"] = _own_sign(f), "number"
        else:
            f["unit_text"], f["unit_from"] = None, ("next to it" if f.get("unit") else None)


def _walk_runs(x: Any, figures: dict, rep: tuple) -> None:
    if isinstance(x, dict):
        if isinstance(x.get("runs"), list):
            _prose(x["runs"], figures, rep)
        for k, v in x.items():
            if k != "runs":
                _walk_runs(v, figures, rep)
    elif isinstance(x, list):
        for v in x:
            _walk_runs(v, figures, rep)


# ------------------------------------------------------------------ the document


def _above(prev: dict | None, b: dict, figures: dict) -> str:
    """A paragraph set just before the table on its page that is only a bracketed note."""
    if not prev or prev.get("type") != "paragraph" or (prev.get("source") or {}).get("page") != (b.get("source") or {}).get("page"):
        return ""
    t = _text(prev, figures)
    return t if re.fullmatch(r"\([^()]*\)", t.strip()) else ""


def _path(*names: str) -> str:
    """The section's heading › the heading over the block › the block's own title, each once."""
    out: list[str] = []
    for n in names:
        if n and not any(n.lower() in o.lower() for o in out):
            out.append(n)
    return " › ".join(out)


def attach(doc: dict, boxes: dict | None = None) -> dict:
    """Give every figure its record (the module's docstring). `boxes`: piece id -> bbox, for the
    indent of label-only rows; without it no row heads another."""
    figures = doc.get("figures") or {}
    meta = doc.get("metadata") or {}
    rep = (meta.get("reporting_unit_canonical"), meta.get("currency"))
    for s in doc.get("sections") or []:
        heading = s.get("heading_text") or _text(s.get("heading"), figures)
        last, prev = heading, None
        for b in s.get("blocks") or []:
            t = b.get("type")
            if t == "heading":
                last = _text(b, figures) or last
            elif t == "table":
                cap = _text(b.get("caption"), figures) or _text((b.get("page_groups") or [{}])[0].get("caption"), figures)
                _table(b, _path(heading, last, cap), _above(prev, b, figures), figures, boxes, rep)
            elif t == "chart":
                _chart(b, _path(heading, last), figures, rep)
            elif t == "kpi_tiles":
                _tiles(b, _path(heading, last), figures, rep)
            if t != "page_marker":
                prev = b
        _walk_runs(s.get("blocks") or [], figures, rep)
        _walk_runs({"runs": s.get("heading") or []}, figures, rep)
    for f in figures.values():                 # (every figure has its record, even an empty one)
        f.setdefault("basis", None)
        f.setdefault("unit_from", None)
    return doc


EXPORT_FIELDS = ["id", "page", "section", "table", "row_label", "column", "period", "basis", "raw", "value", "direction", "kind",
                 "unit", "unit_from", "scale", "currency", "method", "bbox"]


def export_rows(doc: dict) -> list[dict]:
    """figures.csv / figures.json: one row per figure, its record beside its value. `unit` is the
    unit as printed for it, `scale` its money scale ("crore", or "absolute" for an amount in the
    currency itself) when the printed unit names one, `unit_from` where it is printed. A table's
    figure whose page prints no unit for it has the document's unit, marked
    `unit_from: "document (assumed)"`; any other figure with no printed unit has none. `direction`:
    "up" or "down" for a figure printed by an arrow or triangle (marks.py; a down one's value is
    negative), else empty."""
    if any("unit_from" not in f for f in (doc.get("figures") or {}).values()):
        doc = attach(copy.deepcopy(doc))
    figures = doc.get("figures") or {}
    titles = {s["id"]: s.get("heading_text") or "" for s in doc.get("sections") or []}
    doc_unit = (doc.get("metadata") or {}).get("reporting_unit") or None
    rows = []
    for fid, f in figures.items():
        src = f.get("source") or {}
        per = f.get("period") if isinstance(f.get("period"), dict) else {}
        assumed = f.get("unit_from") == "report"
        unit = f.get("unit")
        rows.append({
            "id": fid, "page": src.get("page"), "section": titles.get(f.get("section_id")) or f.get("section_id"),
            "table": f.get("table_id"), "row_label": f.get("row_label"), "column": f.get("col_label"),
            "period": per.get("raw"), "basis": f.get("basis"), "raw": f.get("raw"), "value": f.get("value"),
            "direction": f.get("direction"),
            "kind": f.get("kind"), "unit": doc_unit if assumed else f.get("unit_text"),
            "unit_from": "document (assumed)" if assumed else f.get("unit_from"),
            "scale": unit if unit in MONEY and (assumed or f.get("unit_from")) else None,
            "currency": f.get("currency") if (assumed or f.get("unit_from")) and f.get("kind") in VALUE_KINDS else None,
            "method": f.get("method"), "bbox": src.get("bbox")})
    return rows

"""The v2 checks (v2/SPEC.md, "Checks"), run on every assembled document.

    verify(doc, pieces, labelled_pages=None, pdf_bytes=None) -> report (machine-readable)
    markdown(report) -> a short summary

1. pages     every page 1..N is present, in order, in a section; page titles equal the PDF's text
2. ids       every piece id is used exactly once (in the labels and in the document)
3. words     every word and number of page N lands in a section holding page N, in order, with
             its text exactly the pieces' (and no digit outside a figure)
4. charts    chart values with a value_id equal that piece's text; values read off the picture listed
5. tables    every table cell traces back to its piece ids
6. figures   the existing figure checks (app/validation.py) on the document's figures
7. own title no content of page N sits under another page's title unless it is a marked
             continuation (a paragraph's page break, a table's page group, a list's or a chart's
             notes' page start) of a block begun on an earlier page
8. figures'  every chart, diagram and table keeps its own explaining text (title, unit, callouts,
   text     notes, source): from its own page or a marked continuation (else it fails), next to
             its own area and inside no other figure's area (else it is listed for review)
9. hidden    text labelled header_footer or decoration (shown nowhere) must be a running line —
             the same words, digits aside, at a like place on another page, or in the margins of
             this page and another — or a bare page number at the page's top or bottom edge;
             anything else is text hidden (blocking)
Check 3 also holds each page's blocks (headings too) in the order the page's labels give them.

The checks read the document as the renderer does: every element that shows text is a dict with
"runs" and "ids" (assemble.py), so each is compared with the pieces it names.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Any, Iterator

from app.extraction.numbers import has_digit
from app.v2.assemble import block_ids, collapse, norm_title, normalise_pieces, same_value, squash

SKIP_KEYS = ("runs", "marker", "model_runs", "heading")
REPORT_TYPES = ("quarterly_results", "investor_presentation", "annual_report", "other")
PERIODS = ("q1", "q2", "q3", "q4", "h1", "h2", "9m", "fy")
MAX_LISTED = 40
RUNNING_PAGES = 3      # the same title at the same place on this many pages in a row: a running header?
RUNNING_AT = 1.0       # points: "the same place"
NEAR = 0.12            # a figure's text lies within this share of the page's height of its area
CROP_GROWTH = 2.5      # a crop this many times the area of the figure's own pieces is listed for review


def elements(x: Any) -> Iterator[dict]:
    """Every dict that shows text — {"runs": [...], "ids": [...]} — in display order."""
    if isinstance(x, dict):
        if isinstance(x.get("runs"), list) and isinstance(x.get("ids"), list):
            yield x
        for k, v in x.items():
            if k not in SKIP_KEYS:
                yield from elements(v)
    elif isinstance(x, list):
        for v in x:
            yield from elements(v)


def _element_text(el: dict, ids: list[str], pieces: dict) -> str:
    """The text an element's pieces print: all of them, or (a header cell cut from one line over
    several columns: assemble's _header_parts) the words of its one piece in its `part` range."""
    part = el.get("part")
    if isinstance(part, (list, tuple)) and len(part) == 2 and len(ids) == 1:
        return "".join(w.text for w in pieces[ids[0]].words[part[0]:part[1]])
    return "".join(pieces[i].text for i in ids)


def runs_text(runs: list[dict], figures: dict) -> str:
    return "".join(r["t"] if "t" in r else figures.get(r.get("f"), {}).get("raw", "�") for r in runs or [])


def _all_runs(x: Any) -> Iterator[tuple[str, list]]:
    """(key, run list) for every run list anywhere in the document."""
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ("runs", "marker", "model_runs", "heading") and isinstance(v, list):
                yield k, v
            else:
                yield from _all_runs(v)
    elif isinstance(x, list):
        for v in x:
            yield from _all_runs(v)


def _check(n: int, key: str, name: str, problems: list[str], total: int, **extra) -> dict:
    return {"n": n, "key": key, "name": name, "pass": not problems, "failed": len(problems), "total": total,
            "problems": problems[:MAX_LISTED], **extra}


_TYPO = str.maketrans({"‘": "'", "’": "'", "‛": "'", "“": '"', "”": '"', "–": "-", "—": "-", "‐": "-", "\u00a0": " "})


def same_text(a: str, b: str) -> bool:
    """Equal text, typed quotes and dashes aside (a label may type ' for the PDF's ’), as are the
    invisible format characters a PDF may set in its text (a zero-width space, a soft hyphen) and
    the compatibility forms of a character (full-width "３" and "（", a radical "⾦" for "金")."""
    return _plain(a) == _plain(b)


def _plain(s: str) -> str:
    s = "".join(ch for ch in s or "" if unicodedata.category(ch) != "Cf")
    return collapse(unicodedata.normalize("NFKC", s)).translate(_TYPO)


def _page_of(pid: str) -> int | None:
    m = re.match(r"^p(\d+)-", pid)
    return int(m.group(1)) if m else None


# ------------------------------------------------------------------ 1. pages and titles


def check_pages(doc: dict, pages: dict[int, dict], labels: dict[int, dict] | None, per_page: dict) -> dict:
    problems: list[str] = []
    want = sorted(pages)
    count = doc.get("metadata", {}).get("source_pdf", {}).get("page_count") or (max(want) if want else 0)
    have = [p["page"] for p in doc["pages"]]
    if have != list(range(1, count + 1)):
        problems.append(f"document pages {have[:5]}… are not 1..{count} in order")
    sec_pages: dict[int, list[str]] = {}
    last = 0
    for sec in doc["sections"]:
        ps = sec.get("pages") or []
        if ps != sorted(ps) or any(b - a != 1 for a, b in zip(ps, ps[1:])):
            problems.append(f"{sec['id']}: pages {ps} are not consecutive")
        if ps and ps[0] < last:
            problems.append(f"{sec['id']}: starts at page {ps[0]}, before the section ahead ended (page {last})")
        if ps:
            last = ps[-1]
        for p in ps:
            sec_pages.setdefault(p, []).append(sec["id"])
        if sec.get("heading_source") == "picture":
            continue                                   # (read from the page's picture: no pieces to compare)
        want_heading = collapse(" ".join(pages.get(_page_of(i) or 0, {}).get("pieces", {}).get(i).text
                                         for i in sec.get("heading_ids") or [] if pages.get(_page_of(i) or 0, {}).get("pieces", {}).get(i)))
        if collapse(sec.get("heading_text") or "") != want_heading:
            problems.append(f"{sec['id']}: heading “{sec.get('heading_text')}” is not its pieces' text “{want_heading}”")
    for n in range(1, count + 1):
        row = per_page.setdefault(n, {"page": n, "problems": []})
        row["section_ids"] = sec_pages.get(n, [])
        if n not in sec_pages:
            problems.append(f"page {n}: in no section")
            row["problems"].append("in no section")
        if labels is not None and n not in labels:
            problems.append(f"page {n}: no labelled page")
            row["problems"].append("no labelled page")
    for p in doc["pages"]:
        n = p["page"]
        row = per_page.setdefault(n, {"page": n, "problems": []})
        lab = (labels or {}).get(n) or {}
        model = collapse(str(lab.get("page_title") or p.get("model_title") or ""))
        ids = p.get("model_title_ids") or p.get("title_ids") or []      # the label's own title pieces
        printed = collapse(" ".join(pages[n]["pieces"][i].text for i in ids if i in pages.get(n, {}).get("pieces", {})))
        row["title"] = p.get("title")
        if p.get("title_source") not in (None, "model"):
            row["title_source"] = p["title_source"]
        ok = True
        if p.get("title_source") == "picture":
            row["title_source"] = "picture"            # a scan's title, as read from its picture: for review
        elif model and not ids:
            ok = False
            problems.append(f"page {n}: title “{model}” has no pieces on the page")
        elif model and not same_text(model, printed):
            ok = False
            problems.append(f"page {n}: title “{model}” is not the PDF's “{printed}”")
        row["title_ok"] = ok
        if not ok:
            row["problems"].append("title differs from the PDF")
    return _check(1, "pages", "Pages 1..N present, in order; titles as printed", problems, count,
                  warnings=running_titles(doc, pages))


def running_titles(doc: dict, pages: dict[int, dict]) -> list[str]:
    """A warning, not a failure: the same title on RUNNING_PAGES or more pages in a row, its piece
    printed at the same place on each — a running header the labels may have taken for the title."""
    rows = []
    for p in doc["pages"]:
        ids = p.get("title_ids") or []
        first = pages.get(p["page"], {}).get("pieces", {}).get(ids[0]) if ids else None
        rows.append((p["page"], collapse(p.get("title") or "").lower(), first.bbox if first else None))
    out, k = [], 0
    while k < len(rows):
        j = k
        while j + 1 < len(rows) and rows[j + 1][1] and rows[j + 1][1] == rows[k][1] and rows[k][2] and rows[j + 1][2] \
                and all(abs(a - b) <= RUNNING_AT for a, b in zip(rows[j + 1][2][:2], rows[k][2][:2])):
            j += 1
        if j - k + 1 >= RUNNING_PAGES:
            out.append(f"pages {rows[k][0]}-{rows[j][0]}: the same title “{rows[k][1][:60]}” at the same place on "
                       f"{j - k + 1} pages in a row (a running header taken for the title?)")
        k = j + 1
    return out


# ------------------------------------------------------------------ 2. ids used once


def _markers(x: Any) -> Iterator[dict]:
    """The page markers in a block: the block itself (a page_marker), a paragraph's breaks, a table
    group's or a list item's or a chart note's page_start. A repeated title rides on its marker."""
    if isinstance(x, dict):
        if x.get("type") == "page_marker":
            yield x
        for k, v in x.items():
            if k == "breaks":
                yield from (m for m in v or [] if isinstance(m, dict))
            elif k == "page_start" and isinstance(v, dict):
                yield v
            elif isinstance(v, (dict, list)) and k not in SKIP_KEYS:
                yield from _markers(v)
    elif isinstance(x, list):
        for v in x:
            yield from _markers(v)


def doc_id_uses(doc: dict) -> Counter:
    used: Counter[str] = Counter()
    for sec in doc["sections"]:
        used.update(sec.get("heading_ids") or [])
        for b in sec["blocks"]:
            used.update(b.get("ids") or [])
            used.update(i for m in _markers(b) for i in (m.get("title") or {}).get("ids") or [])
            used.update(i for m in _markers(b) for r in m.get("repeats") or [] for i in r.get("ids") or [])
    for p in doc["pages"]:
        used.update(p.get("header_footer_ids") or [])
        used.update(p.get("decoration_ids") or [])
        for d in p.get("dropped") or []:
            used.update(d.get("ids") or [])
    return used


def check_ids(doc: dict, pages: dict[int, dict], labels: dict[int, dict] | None, per_page: dict) -> dict:
    problems: list[str] = []
    used = doc_id_uses(doc)
    total = 0
    for n, pg in sorted(pages.items()):
        row = per_page.setdefault(n, {"page": n, "problems": []})
        bad = {"doubled": [], "missing": [], "unknown": [], "label_doubled": [], "label_missing": [], "label_unknown": []}
        for pid in pg["order"]:
            total += 1
            k = used.get(pid, 0)
            if k == 0:
                bad["missing"].append(pid)
            elif k > 1:
                bad["doubled"].append(pid)
        if labels is not None:
            counts: Counter[str] = Counter()
            for b in (labels.get(n) or {}).get("blocks") or []:
                if isinstance(b, dict):
                    counts.update(block_ids(b))
            bad["label_doubled"] = sorted(i for i, k in counts.items() if k > 1)
            bad["label_missing"] = [i for i in pg["order"] if i not in counts]
            bad["label_unknown"] = sorted(i for i in counts if i not in pg["pieces"])
        else:
            lp = next((p.get("label_problems") or {} for p in doc["pages"] if p["page"] == n), {})
            bad["label_doubled"] = list(lp.get("doubled") or [])
            bad["label_missing"] = list(lp.get("missing") or [])
            bad["label_unknown"] = list(lp.get("unknown") or [])
        for k, v in bad.items():
            if v:
                where = "labels" if k.startswith("label_") else "document"
                problems.append(f"page {n}: {len(v)} id(s) {k.replace('label_', '')} in the {where}: {', '.join(v[:6])}")
        row["ids"] = {k: len(v) for k, v in bad.items()}
        row["ids_ok"] = not any(bad.values())
        if not row["ids_ok"]:
            row["problems"].append("ids not used exactly once")
    for pid in used:
        n = _page_of(pid)
        if n is None or pid not in pages.get(n, {}).get("pieces", {}):
            problems.append(f"document uses an id that is no piece: {pid}")
    return _check(2, "ids", "Every piece id used exactly once", problems, total)


# ------------------------------------------------------------------ 3. words in their pages' sections


def block_order(doc: dict, pages: dict[int, dict], labels: dict[int, dict] | None) -> list[tuple[int, str]]:
    """(page, problem) for each block (a heading too) shown out of the order its page's labels set
    the blocks in. A block is placed by its first piece of the page; one carrying on a block of an
    earlier page (a continuation) is placed by that block."""
    if labels is None:
        return []
    pos: dict[str, int] = {}
    for n, lp in labels.items():
        k = 0
        for b in lp.get("blocks") or []:
            if not isinstance(b, dict) or b.get("type") in ("header_footer", "decoration"):
                continue
            for i in block_ids(b):
                pos.setdefault(i, k)
            k += 1
    seen: dict[int, tuple[int, str]] = {}
    out = []
    for sec in doc["sections"]:
        for b in sec["blocks"]:
            n = b["source"]["page"]
            here = [i for i in b.get("ids") or [] if _page_of(i) == n and i in pos]
            if b["type"] == "page_marker" or not here:
                continue
            # a figure is placed by its graphic (a title re-paired from another block doesn't move it),
            # any other block by most of its pieces
            pp = pages.get(n, {}).get("pieces", {})
            graphic = [i for i in here if i in pp and not pp[i].is_text]
            common = Counter(pos[i] for i in (graphic or here)).most_common()
            k = min(v for v, c in common if c == common[0][1])
            if n in seen and k < seen[n][0]:
                out.append((n, f"page {n}: {b['type']} {b['id']} shown after {seen[n][1]}, though the page sets it before"))
            if n not in seen or k >= seen[n][0]:
                seen[n] = (k, f"{b['type']} {b['id']}")
    return out


def check_words(doc: dict, pages: dict[int, dict], per_page: dict, labels: dict[int, dict] | None = None) -> dict:
    problems: list[str] = []
    figures = doc["figures"]
    pieces = {pid: p for pg in pages.values() for pid, p in pg["pieces"].items()}
    shown: set[str] = set()
    in_element: set[str] = set()
    last_page = 0
    bad_pages: Counter[int] = Counter()
    checked = 0
    for sec in doc["sections"]:
        holds = set(sec.get("pages") or [])
        heading = {"runs": sec.get("heading") or [], "ids": sec.get("heading_ids") or []}
        shown.update(i for i in heading["ids"] if i in pieces and pieces[i].is_text)
        for b in sec["blocks"]:
            shown.update(i for i in b.get("ids") or [] if i in pieces and pieces[i].is_text)
        for el in [heading, *elements(sec["blocks"])]:
            if el.get("from_picture") or (el is heading and sec.get("heading_source") == "picture"):
                continue                               # (read from a scan's picture: checked by review)
            ids = [i for i in el["ids"] if i in pieces and pieces[i].is_text]
            in_element.update(ids)
            checked += 1
            for pid in ids:
                n = pieces[pid].page
                if n not in holds:
                    problems.append(f"{pid} (page {n}) is in {sec['id']}, which holds pages {sorted(holds)}")
                    bad_pages[n] += 1
                if n < last_page:
                    problems.append(f"{pid} (page {n}) comes after page {last_page}'s words: out of order")
                    bad_pages[n] += 1
                last_page = max(last_page, n)
            want = squash(_element_text(el, ids, pieces))
            got = squash(runs_text(el.get("marker") or [], figures) + runs_text(el["runs"], figures))
            if want != got:
                where = pieces[ids[0]].page if ids else sec["pages"][0] if sec.get("pages") else 0
                problems.append(f"{sec['id']}: text “{got[:60]}” is not its pieces' “{want[:60]}” ({', '.join(ids[:4])})")
                bad_pages[where] += 1
    for pid in sorted(shown - in_element):
        problems.append(f"{pid} (page {pieces[pid].page}) is in a block but shown in none of its text")
        bad_pages[pieces[pid].page] += 1
    # every digit is a figure: no digit in plain text, every figure reference resolves
    for key, runs in _all_runs(doc["sections"]):
        for r in runs:
            if "t" in r and has_digit(r["t"]):
                problems.append(f"digit outside a figure: “{r['t'][:40]}”")
            if "f" in r and r["f"] not in figures:
                problems.append(f"figure {r['f']} referenced but missing")
    for n, msg in block_order(doc, pages, labels):
        problems.append(msg)
        bad_pages[n] += 1
    for n, row in per_page.items():
        row["words_ok"] = bad_pages.get(n, 0) == 0
        if not row["words_ok"]:
            row["problems"].append(f"{bad_pages[n]} word problem(s)")
    return _check(3, "words", "Each page's words in its own section, in order, as printed", problems, checked)


# ------------------------------------------------------------------ 4. charts


def check_charts(doc: dict, pages: dict[int, dict]) -> tuple[dict, list[dict], list[dict]]:
    problems: list[str] = []
    figures = doc["figures"]
    pieces = {pid: p for pg in pages.values() for pid, p in pg["pieces"].items()}
    per_chart, picture = [], []
    total = 0
    for sec in doc["sections"]:
        for b in sec["blocks"]:
            if b["type"] != "chart":
                continue
            row = {"chart": b["id"], "page": b["source"]["page"], "kind": b.get("chart_kind"), "points": 0,
                   "text_layer": 0, "picture": 0, "mismatches": [], "rematched": 0, "labels_from_picture": 0}
            cats, sers = b.get("categories") or [], b.get("series") or []
            row["labels_from_picture"] = sum(1 for c in cats + sers if c.get("from_picture") and c.get("name"))
            for pt in b.get("points") or []:
                row["points"] += 1
                total += 1
                cat = cats[pt["category"]]["name"] if pt.get("category") is not None and pt["category"] < len(cats) else ""
                ser = sers[pt["series"]]["name"] if pt.get("series") is not None and pt["series"] < len(sers) else None
                claimed = pt.get("labelled_value_id")
                if claimed:
                    # the label's value_id doesn't print the value (the document shows the piece
                    # that does, or the value as read from the picture)
                    printed = pieces[claimed].text if claimed in pieces else "(no such piece)"
                    fix = f"traced to {pt['value_id']}" if pt.get("value_id") else "shown as read from the picture"
                    msg = f"{b['id']} (page {row['page']}) {cat}/{ser}: value “{pt['value']}” but {claimed} prints “{printed}”; {fix}"
                    row["mismatches"].append(msg)
                    problems.append(msg)
                    row["rematched"] += 1 if pt.get("value_id") else 0
                if pt.get("source") == "text_layer":
                    row["text_layer"] += 1
                    vid = pt.get("value_id")
                    f = figures.get(pt.get("figure") or "", {})
                    printed = pieces[vid].text if vid in pieces else ""
                    if not (same_value(pt["value"], f.get("raw") or "") or squash(pt["value"]) == squash(printed)):
                        msg = f"{b['id']} (page {row['page']}) {cat}/{ser}: value “{pt['value']}” but {vid} prints “{printed}”"
                        row["mismatches"].append(msg)
                        problems.append(msg)
                else:
                    row["picture"] += 1
                    picture.append({"page": row["page"], "chart": b["id"], "label": cat, "series": ser,
                                    "value": pt.get("value"), "figure": pt.get("figure")})
            per_chart.append(row)
    return (_check(4, "charts", "Chart values equal their pieces; picture-read values listed", problems, total,
                   picture_values=len(picture)), per_chart, picture)


# ------------------------------------------------------------------ 5. tables


def check_tables(doc: dict, pages: dict[int, dict]) -> tuple[dict, list[dict]]:
    problems: list[str] = []
    figures = doc["figures"]
    pieces = {pid: p for pg in pages.values() for pid, p in pg["pieces"].items()}
    per_table = []
    total = 0
    for sec in doc["sections"]:
        for b in sec["blocks"]:
            if b["type"] != "table":
                continue
            row = {"table": b["id"], "pages": [g["page"] for g in b.get("page_groups") or []], "columns": b.get("columns"),
                   "rows": 0, "cells": 0, "traced": 0, "untraced": []}
            if b.get("read_from_picture"):
                row["read_from_picture"] = True       # (a scan's table, read from its picture: for review)
                row["rows"] = sum(len(g.get("rows") or []) for g in b.get("page_groups") or [])
                per_table.append(row)
                continue
            for g in b.get("page_groups") or []:
                cells = [c for r in g.get("header_rows") or [] for c in r] + [c for r in g.get("rows") or [] for c in r["cells"]]
                row["rows"] += len(g.get("rows") or [])
                for c in cells:
                    if not c.get("runs") and not c.get("ids"):
                        continue
                    row["cells"] += 1
                    total += 1
                    ids = c.get("ids") or []
                    texts = [i for i in ids if i in pieces and pieces[i].is_text]
                    ok = bool(ids) and all(i in pieces and pieces[i].page == g["page"] for i in ids) and \
                        squash(_element_text(c, texts, pieces)) == squash(runs_text(c.get("runs") or [], figures))
                    if ok:
                        row["traced"] += 1
                    else:
                        row["untraced"].append(", ".join(ids) or runs_text(c.get("runs") or [], figures)[:30])
            for u in row["untraced"]:
                problems.append(f"{b['id']}: cell not traced to its pieces: {u}")
            per_table.append(row)
    # a table that goes on over pages is one table: two tables of one section, the second on the next
    # page under the first's caption again, must not stay apart
    from app.v2.assemble import core_words
    for sec in doc["sections"]:
        tables = [b for b in sec["blocks"] if b["type"] == "table" and not b.get("read_from_picture")]
        for a, b in zip(tables, tables[1:]):
            ga, gb = a["page_groups"][-1], b["page_groups"][0]
            if gb["page"] != ga["page"] + 1:
                continue
            cap = lambda g: runs_text((g.get("caption") or {}).get("runs") or [], figures)
            ca = " ".join(cap(g) for g in a["page_groups"]) + " " + " ".join(
                runs_text(c.get("runs") or [], figures) for g in a["page_groups"] for r in g.get("header_rows") or [] for c in r)
            k = sec["blocks"].index(a) - 1                 # (and the headings set right above it)
            while k >= 0 and sec["blocks"][k]["type"] == "heading":
                ca += " " + runs_text(sec["blocks"][k].get("runs") or [], figures)
                k -= 1
            words_b = set(core_words(cap(gb)))
            same_caption = bool(words_b) and words_b <= set(norm_title(ca).split())
            nums = lambda r: [w for c in r["cells"][1:] for w in runs_text(c.get("runs") or [], figures).split() if has_digit(w)]
            last = next((r for g in reversed(a["page_groups"]) for r in reversed(g.get("rows") or [])), None)
            first = (gb.get("rows") or [None])[0]
            carried = bool(last and first and nums(last) and nums(last) == nums(first))
            if same_caption or carried:
                why = "under its caption" if same_caption else "from the row it closed on"
                problems.append(f"{b['id']} (page {gb['page']}) carries on {a['id']} {why}, but is a table of its own")
    return _check(5, "tables", "Every table cell traced to its pieces", problems, total), per_table


# ------------------------------------------------------------------ 7. pages under their own title


def _marked(x: Any, n: int) -> bool:
    """The block carries a page marker for page n inside it: a paragraph's break, a table's page
    group, a list item's or a chart note's page start."""
    if isinstance(x, dict):
        for k, v in x.items():
            if k == "breaks" and any(isinstance(b, dict) and b.get("page") == n for b in v or []):
                return True
            if k == "page_groups" and any(isinstance(g, dict) and g.get("page") == n for g in v or []):
                return True
            if k == "page_start" and isinstance(v, dict) and v.get("page") == n:
                return True
            if isinstance(v, (dict, list)) and _marked(v, n):
                return True
    elif isinstance(x, list):
        return any(_marked(v, n) for v in x)
    return False


def _bottom(b: dict, pieces: dict, n: int) -> float | None:
    """The lowest edge of a block's pieces on page n (every piece it references), None without any."""
    ys = [pieces[i].bbox[3] for i in block_ids(b) if i in pieces and pieces[i].page == n]
    return max(ys) if ys else None


def check_own_titles(doc: dict, pages: dict[int, dict], per_page: dict) -> dict:
    """A page with its own new title is its own section: its content may sit under another page's
    title only as a marked continuation of a block begun on an earlier page."""
    pieces = {pid: p for pg in pages.values() for pid, p in pg["pieces"].items()}
    own = {p["page"] for p in doc["pages"] if p.get("title") and p.get("join") in ("first", "new_title", "split")}
    # (the top of a page's own title, on a page whose top went to the section before)
    above = {p["page"]: min((pieces[i].bbox[1] for i in p.get("title_ids") or [] if i in pieces), default=None)
             for p in doc["pages"] if p.get("join") == "split"}
    problems: list[str] = []
    total = 0
    for sec in doc["sections"]:
        tpage = (sec.get("source") or {}).get("page")
        for b in sec["blocks"]:
            first = b["source"]["page"]
            here = {pieces[i].page for i in b.get("ids") or [] if i in pieces} | {first}
            for n in sorted(here):
                total += 1
                if n == tpage or n not in own:
                    continue
                if first < n and _marked(b, n):
                    continue
                if first == n and above.get(n) is not None and tpage is not None and tpage < n and (
                        b["type"] == "page_marker"
                        or (_bottom(b, pieces, n) is not None and _bottom(b, pieces, n) <= above[n] + 1.0)):
                    continue            # (where the page begins, and what it prints above its own title: the end of the section before)
                problems.append(f"page {n}'s {b['type']} {b['id']} sits under page {tpage}'s title ({sec['id']})")
                row = per_page.setdefault(n, {"page": n, "problems": []})
                row["problems"].append(f"content under page {tpage}'s title")
    return _check(7, "own_title", "Each page's content under its own title (or a marked continuation)", problems, total)


# ------------------------------------------------------------------ 8. figures keep their own text


def _box_of(ids: list[str], pieces: dict, n: int) -> tuple | None:
    bs = [pieces[i].bbox for i in ids if i in pieces and pieces[i].page == n]
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)) if bs else None


def _between(t: tuple, core: tuple) -> tuple | None:
    """The strip of page strictly between a text's box and its figure's area: above or below it
    (across the wider of the two), or beside it (down the taller); None when they touch."""
    if t[3] <= core[1] or core[3] <= t[1]:
        y0, y1 = (t[3], core[1]) if t[3] <= core[1] else (core[3], t[1])
        return (min(t[0], core[0]), y0, max(t[2], core[2]), y1)
    if t[2] <= core[0] or core[2] <= t[0]:
        x0, x1 = (t[2], core[0]) if t[2] <= core[0] else (core[2], t[0])
        return (x0, min(t[1], core[1]), x1, max(t[3], core[3]))
    return None


def _figure_parts(b: dict, pieces: dict) -> list[dict]:
    """A chart's, diagram's or table's parts per page: its own area on the page (the drawing and
    pictures of a chart; a diagram's nodes, drawing and pictures; a table's cells) and the text
    attached to it, each with the page its marker allows (a note carried from the next page)."""
    n = b["source"]["page"]
    out = []
    if b["type"] == "chart":
        att = []
        for key in ("title", "categories", "series", "points", "texts"):
            for el in elements(b.get(key)):
                att += [(i, n) for i in el["ids"]]
        notes = []
        for nb in b.get("notes") or []:
            allowed = (nb.get("page_start") or {}).get("page", n)
            notes += [(i, allowed) for i in nb.get("ids") or []]
        core = tuple(b["source"]["bbox"])
        out.append({"page": n, "core": core if core[2] > core[0] else _box_of(b.get("ids") or [], pieces, n),
                    "attached": att + notes})
    elif b["type"] == "diagram":
        node_ids = [i for nd in b.get("nodes") or [] for i in nd.get("ids") or []]
        own = node_ids + [im["id"] for im in b.get("images") or []] + list(b.get("decor_ids") or [])
        att = [(i, n) for key in ("title", "texts") for el in elements(b.get(key)) for i in el["ids"]]
        out.append({"page": n, "core": _box_of(own, pieces, n) or tuple(b["source"]["bbox"]), "attached": att})
    elif b["type"] == "table":
        for g in b.get("page_groups") or []:
            gn = g["page"]
            cells = [i for r in g.get("header_rows") or [] for c in r for i in c.get("ids") or []] + \
                    [i for r in g.get("rows") or [] for c in r["cells"] for i in c.get("ids") or []]
            att = [(i, gn) for el in elements(g.get("caption")) for i in el["ids"]] + \
                  [(i, gn) for nb in g.get("notes") or [] for i in nb.get("ids") or []]
            out.append({"page": gn, "core": _box_of(cells, pieces, gn) or tuple(g["source"]["bbox"]), "attached": att})
    return out


def check_figure_text(doc: dict, pages: dict[int, dict], per_page: dict) -> dict:
    pieces = {pid: p for pg in pages.values() for pid, p in pg["pieces"].items()}
    heights = {p["page"]: p.get("height") or 0 for p in doc["pages"]}
    figs = [(b, part) for sec in doc["sections"] for b in sec["blocks"] if not b.get("read_from_picture")
            for part in _figure_parts(b, pieces)]
    problems: list[str] = []
    review: list[str] = []
    total = 0
    from app.v2.assemble import chart_graphic, title_over, title_within
    # each chart's title directly over its own graphic (assemble re-pairs what the page's geometry
    # settles; what it can't settle fails here)
    for p in doc["pages"]:
        for msg in (p.get("label_problems") or {}).get("chart_pairing") or []:
            problems.append(f"page {p['page']}: {msg}")
        for mv in p.get("moves") or []:
            if "chart title moved" in mv or "inside another chart's picture" in mv:
                review.append(f"page {p['page']}: {mv}")
    charts = [b for sec in doc["sections"] for b in sec["blocks"] if b["type"] == "chart" and not b.get("read_from_picture")]
    heads: dict[int, list] = {}
    for b in charts:
        n = b["source"]["page"]
        ps = [pages[n]["pieces"][i] for i in (b.get("title") or {}).get("ids") or [] if i in pages.get(n, {}).get("pieces", {})]
        if ps:
            heads.setdefault(n, []).append((min(q.bbox[0] for q in ps), min(q.bbox[1] for q in ps),
                                            max(q.bbox[2] for q in ps), max(q.bbox[3] for q in ps)))
    by_page: dict[int, list] = {}
    for b in charts:
        n = b["source"]["page"]
        g = chart_graphic(b.get("ids") or [], pages.get(n, {}).get("pieces", {}), heads.get(n, []))
        by_page.setdefault(n, []).append((b, g))
    for n, items in by_page.items():
        boxes = [g for _, g in items if g]
        pp = pages.get(n, {}).get("pieces", {})
        for b, g in items:
            tids = [i for i in (b.get("title") or {}).get("ids") or [] if i in pp]
            if not tids or not g:
                continue
            total += 1
            ps = [pp[i] for i in tids]
            box = (min(q.bbox[0] for q in ps), min(q.bbox[1] for q in ps), max(q.bbox[2] for q in ps), max(q.bbox[3] for q in ps))
            if title_over(box, max(q.size or (q.bbox[3] - q.bbox[1]) for q in ps), g, boxes) is None \
                    and not title_within(box, g):
                text = collapse(" ".join(q.text for q in ps))[:50]
                problems.append(f"chart {b['id']} (page {n}): its title “{text}” ({tids[0]}) is not directly over its graphic")
    for b, part in figs:
        n, core = part["page"], part["core"]
        others = [o["core"] for ob, o in figs if ob is not b and o["page"] == n and o["core"]]
        pad = NEAR * heights.get(n, 0)
        for pid, allowed in part["attached"]:
            p = pieces.get(pid)
            if p is None or not p.is_text:
                continue
            total += 1
            if p.page not in (n, allowed):
                problems.append(f"{b['type']} {b['id']} (page {n}): its text {pid} is from page {p.page}")
                per_page.setdefault(p.page, {"page": p.page, "problems": []})["problems"].append(f"{pid} attached to a figure of page {n}")
                continue
            if p.page != n or not core:
                continue                                   # a marked continuation on the next page
            c = p.center
            near = core[0] - pad <= c[0] <= core[2] + pad and core[1] - pad <= c[1] <= core[3] + pad
            inside_own = core[0] <= c[0] <= core[2] and core[1] <= c[1] <= core[3]
            gap = None if inside_own else _between(p.bbox, core)
            between = [o for o in others if gap and gap[0] <= (o[0] + o[2]) / 2 <= gap[2] and gap[1] <= (o[1] + o[3]) / 2 <= gap[3]]
            if not inside_own and any(o[0] <= c[0] <= o[2] and o[1] <= c[1] <= o[3] for o in others):
                review.append(f"{b['type']} {b['id']} (page {n}): its text {pid} “{p.text[:40]}” lies inside another figure's area")
            elif between:
                review.append(f"{b['type']} {b['id']} (page {n}): its text {pid} “{p.text[:40]}” is parted from its area by another figure")
            elif not near:
                review.append(f"{b['type']} {b['id']} (page {n}): its text {pid} “{p.text[:40]}” lies away from its area")
    for b, part in figs:
        if b.get("cut") is False:
            review.append(f"{b['type']} {b['id']} (page {part['page']}): shown as its pieces, not cut (its area holds other blocks)")
            continue
        crop = b.get("crop_bbox") if b["type"] != "table" else None
        own = _box_of([i for i in b.get("ids") or [] if i in pieces and pieces[i].is_text], pieces, part["page"])
        own = own if own is None or part["core"] is None else \
            (min(own[0], part["core"][0]), min(own[1], part["core"][1]), max(own[2], part["core"][2]), max(own[3], part["core"][3]))
        if crop and own:
            area = (crop[2] - crop[0]) * (crop[3] - crop[1])
            base = max((own[2] - own[0]) * (own[3] - own[1]), 1.0)
            if area > CROP_GROWTH * base:
                review.append(f"{b['type']} {b['id']} (page {part['page']}): its crop is {area / base:.1f}x the area of its own pieces")
    return _check(8, "figure_text", "Each chart, diagram and table keeps its own text", problems, total,
                  warnings=review[:MAX_LISTED], review=len(review))


# ------------------------------------------------------------------ 9. no text hidden without reason


def check_hidden_text(doc: dict, pages: dict[int, dict], per_page: dict, labels: dict | None = None) -> dict:
    """Text shown nowhere (labelled header_footer or decoration) must be a running line or a page's
    number, outside its page's content area (assemble.RunningLines, the content area read from the
    labels as assemble reads it); anything else hidden fails. Text the labels called a running line
    but assemble showed (no other page repeats it, or it lies in the content area) is listed for
    review."""
    from app.v2.assemble import HIDDEN, RunningLines
    if labels:
        hidden = {n: {i for b in lp.get("blocks") or [] if isinstance(b, dict) and b.get("type") in HIDDEN
                      for i in block_ids(b)} for n, lp in labels.items()}
    else:
        hidden = {p["page"]: set(p.get("header_footer_ids") or []) | set(p.get("decoration_ids") or []) for p in doc["pages"]}
    lines = RunningLines(pages, hidden)
    problems: list[str] = []
    review: list[str] = []
    total = 0
    for p in doc["pages"]:
        n = p["page"]
        if p.get("read_from_picture"):
            continue                                   # (a scan: its text is the picture's reading, shown)
        for kind in ("header_footer_ids", "decoration_ids"):
            for pid in p.get(kind) or []:
                q = pages.get(n, {}).get("pieces", {}).get(pid)
                if q is None or not q.is_text or not q.text.strip():
                    continue
                total += 1
                if not lines.running(q):
                    what = kind.replace("_ids", "")
                    problems.append(f"page {n}: text hidden: “{q.text[:80]}” ({pid}, labelled {what})")
                    per_page.setdefault(n, {"page": n, "problems": []})["problems"].append(f"text hidden: {pid}")
    for sec in doc["sections"]:
        for b in sec["blocks"]:
            if b.get("unhidden"):
                words = collapse(" ".join(pages[b["source"]["page"]]["pieces"][i].text for i in b.get("ids") or []
                                          if i in pages.get(b["source"]["page"], {}).get("pieces", {})))
                review.append(f"page {b['source']['page']}: shown although labelled {b['unhidden']} "
                              f"(no other page repeats it): “{words[:80]}”")
    return _check(9, "hidden_text", "No text hidden without reason (running lines and page numbers only)", problems, total,
                  warnings=review[:MAX_LISTED], review=len(review))


# ------------------------------------------------------------------ 6. the existing figure checks


def v1_view(doc: dict, pages: dict[int, dict]) -> dict:
    """The document as today's report schema sees it, for app/validation.py: text-layer figures
    only (picture-read values are listed by check 4), a table's page groups as one table's rows,
    every other text element as a paragraph."""
    figs = {k: f for k, f in doc["figures"].items() if f.get("method") in ("text_layer", "ocr")}

    def keep(runs: list[dict]) -> list[dict]:
        return [r for r in runs or [] if "f" not in r or r["f"] in figs]
    sections = []
    for sec in doc["sections"]:
        blocks = []
        for b in sec["blocks"]:
            if b["type"] == "table":
                blocks += _v1_tables(b, keep)
                continue
            for k, el in enumerate(elements(b)):
                runs = keep((el.get("marker") or []) + el["runs"])
                if runs:
                    blocks.append({"id": f"{b['id']}e{k}", "type": "paragraph", "runs": runs, "source": b["source"]})
        sections.append({"id": sec["id"], "type": sec.get("type") or "other", "heading": keep(sec.get("heading") or []),
                         "heading_text": sec.get("heading_text") or "", "order": sec.get("order", 0),
                         "slug": sec.get("slug") or "section", "source": sec.get("source") or {}, "blocks": blocks})
    m = doc.get("metadata") or {}
    src = m.get("source_pdf") or {}
    meta = {"company": m.get("company") or m.get("company_name") or "unknown",
            "report_type": m.get("report_type") if m.get("report_type") in REPORT_TYPES else "other",
            "fiscal_year": int(m.get("fiscal_year") or 2000), "period": m.get("period") if m.get("period") in PERIODS else "fy",
            "currency": m.get("currency") if re.fullmatch(r"[A-Z]{3}", str(m.get("currency") or "")) else "XXX",
            "reporting_unit": m.get("reporting_unit") or "", "reporting_unit_canonical": m.get("reporting_unit_canonical") or "",
            "source_pdf": {"sha256": src.get("sha256") or "0" * 64, "filename": src.get("filename"),
                           "page_count": src.get("page_count") or len(doc["pages"])},
            "extraction": {"timestamp": (m.get("extraction") or {}).get("timestamp") or "", "pipeline_version": "v2",
                           "methods": {str(p["page"]): p["method"] for p in doc["pages"]}},
            "version": 1}
    v1_pages = [{"page": p["page"], "width": p.get("width") or 1, "height": p.get("height") or 1,
                 "method": p.get("method") if p.get("method") in ("text_layer", "ocr") else "text_layer",
                 "title": p.get("title"), "excluded_header_footer": p.get("excluded_header_footer") or []}
                for p in doc["pages"]]
    return {"schema_version": "1.0", "metadata": meta, "pages": v1_pages, "sections": sections, "figures": figs,
            "units_mentioned": doc.get("units_mentioned") or []}


def _v1_tables(b: dict, keep) -> list[dict]:
    """A table's page groups as one v1 table when their columns' periods agree (totals over pages
    are then checked whole), else one v1 table per page group, each with its own columns."""
    groups = b.get("page_groups") or []
    keys = {tuple((p or {}).get("key") for p in (g.get("periods") or b.get("periods") or [])) for g in groups}
    if len(keys) <= 1:
        tables = [_v1_table(b, keep, groups)]
    else:
        tables = [_v1_table({**b, "id": f"{b['id']}g{k}", "col_labels": g.get("col_labels") or b.get("col_labels"),
                             "periods": g.get("periods") or b.get("periods"), "changes": g.get("changes") or b.get("changes"),
                             "source": g.get("source") or b["source"]}, keep, [g])
                  for k, g in enumerate(groups)]
    return [part for t in tables for part in _split_at_titles(t)]


def _split_at_titles(t: dict) -> list[dict]:
    """Notes of a statement set in one table ("3A. Property, …" … TOTAL, "3F. Intangible assets under
    development", "3G. Right-of-use assets" … TOTAL): each numbered note's title row starts a part of
    its own, so no total adds up another note's rows."""
    rows = t["rows"]
    cuts = [k for k, r in enumerate(rows) if r.get("title") and k > 0]
    if not cuts:
        return [t]
    out, start = [], 0
    for k in cuts + [len(rows)]:
        if k > start:
            out.append({**t, "id": f"{t['id']}n{len(out)}", "rows": rows[start:k]})
        start = k
    return out


def _v1_table(b: dict, keep, groups: list[dict]) -> dict:
    ncols = int(b.get("columns") or 0)
    labels = list(b.get("col_labels") or []) + [""] * ncols
    periods = list(b.get("periods") or []) + [None] * ncols
    changes = list(b.get("changes") or []) + [None] * ncols
    notes, parts = set(b.get("note_columns") or ()), set(b.get("part_columns") or ())
    cols = [{"label": labels[c], "period": periods[c], "change": changes[c], **({"role": "note"} if c in notes else {}),
             **({"part": True} if c in parts else {})} for c in range(1, ncols)]
    rows = []
    for g in groups:
        for r in g.get("rows") or []:
            cells = r.get("cells") or []
            vals = [{"runs": keep(c.get("runs"))} for c in cells[1:ncols]]
            vals += [{"runs": []}] * (ncols - 1 - len(vals))
            rows.append({"label": keep(cells[0].get("runs")) if cells else [], "label_text": r.get("label_text") or "",
                         "cells": vals, **({"title": True} if r.get("title") else {})})
    first = groups[0] if groups else {}
    header = [[{"colspan": c.get("colspan", 1), "runs": keep(c.get("runs"))} for c in r] for r in first.get("header_rows") or []]
    return {"id": b["id"], "type": "table", "unit": b.get("unit") or "", "unit_source": b.get("unit_source") or "report_metadata",
            "currency": b.get("currency") or "", "columns": cols, "header_rows": header, "rows": rows, "source": b["source"]}


def check_figures(doc: dict, pages: dict[int, dict], pdf_bytes: bytes | None, *, reextract: bool = True,
                  threshold: float = 0.95) -> dict:
    from app import validation
    from app.extraction.jsonschema_check import schema_errors
    view = v1_view(doc, pages)
    if pdf_bytes is not None:
        artifact = {"pages": [{"page": p["page"], "method": p["method"], "image_regions": [],
                               "words": [{"t": w.text, "b": list(w.bbox)} for pid in pages[p["page"]]["order"]
                                         for w in pages[p["page"]]["pieces"][pid].words] if p["method"] == "ocr" else []}
                              for p in view["pages"] if p["page"] in pages]}
        issues, summary = validation.run_all(view, pdf_bytes, artifact, None, threshold=threshold, reextract=reextract)
        ran = [a["key"] for a in summary.get("agents") or [] if a.get("ran", True)]
    else:
        issues = [validation.Issue("schema", "blocking", f"Schema document invalid: {e}") for e in schema_errors(view)]
        for fn in (validation.check_arithmetic, validation.check_cross_tables):
            issues += fn(view)
        issues += validation.check_period_unit(view)
        issues += validation.check_low_confidence(view, threshold)
        ran = ["schema", "arithmetic", "cross_table", "period_unit", "low_confidence"]
    by: dict[str, dict[str, int]] = {}
    for i in issues:
        d = by.setdefault(i.check, {"blocking": 0, "warning": 0})
        d[i.severity] = d.get(i.severity, 0) + 1
    blocking = [i for i in issues if i.severity == "blocking"]
    listed = [f"[{i.check}] p{i.page or '-'} {i.fid or ''} {i.message[:140]}".replace("  ", " ") for i in blocking]
    out = _check(6, "figures", "The existing figure checks (validation.py)", listed, len(view["figures"]),
                 ran=ran, by_check=by, warning_count=sum(1 for i in issues if i.severity == "warning"),
                 figures=len(view["figures"]), picture_figures=len(doc["figures"]) - len(view["figures"]))
    out["warnings_listed"] = [f"[{i.check}] p{i.page or '-'} {i.message[:140]}" for i in issues
                              if i.severity == "warning"][:MAX_LISTED]
    return out


# ------------------------------------------------------------------ the report


def _safe(n: int, key: str, name: str, fn, *extra):
    """A check that can't run on this document is reported as failed with its reason, never raised."""
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        out = _check(n, key, name, [f"the check could not run: {type(e).__name__}: {str(e)[:200]}"], 0)
        return (out, *extra) if extra else out


def verify(doc: dict, pieces: Any, labelled_pages: list[dict] | None = None, *, pdf_bytes: bytes | None = None,
           figure_checks: bool = True, reextract: bool = True) -> dict:
    pages = normalise_pieces(pieces)
    labels = None
    if labelled_pages is not None:
        labels = {}
        for lp in labelled_pages:
            m = re.match(r"\s*(\d+)", str(lp.get("page") if isinstance(lp, dict) else ""))
            if m:
                labels[int(m.group(1))] = lp
    per_page: dict[int, dict] = {}
    c1 = _safe(1, "pages", "Pages 1..N present, in order; titles as printed", lambda: check_pages(doc, pages, labels, per_page))
    c2 = _safe(2, "ids", "Every piece id used exactly once", lambda: check_ids(doc, pages, labels, per_page))
    c3 = _safe(3, "words", "Each page's words in its own section, in order, as printed",
               lambda: check_words(doc, pages, per_page, labels))
    c4, per_chart, picture = _safe(4, "charts", "Chart values equal their pieces; picture-read values listed",
                                   lambda: check_charts(doc, pages), [], [])
    c5, per_table = _safe(5, "tables", "Every table cell traced to its pieces", lambda: check_tables(doc, pages), [])
    checks = [c1, c2, c3, c4, c5]
    if figure_checks:
        checks.append(_safe(6, "figures", "The existing figure checks (validation.py)",
                            lambda: check_figures(doc, pages, pdf_bytes, reextract=reextract)))
    checks.append(_safe(7, "own_title", "Each page's content under its own title (or a marked continuation)",
                        lambda: check_own_titles(doc, pages, per_page)))
    checks.append(_safe(8, "figure_text", "Each chart, diagram and table keeps its own text",
                        lambda: check_figure_text(doc, pages, per_page)))
    checks.append(_safe(9, "hidden_text", "No text hidden without reason (running lines and page numbers only)",
                        lambda: check_hidden_text(doc, pages, per_page, labels)))
    for p in doc.get("pages") or []:
        errs = p.get("block_errors") or []
        lp = p.get("label_problems") or {}
        row = per_page.setdefault(p["page"], {"page": p["page"], "problems": []})
        if errs:
            row["problems"].append(f"{len(errs)} block(s) whose labels couldn't be read: kept as unlabelled text")
        if lp.get("unlabelled_page") or lp.get("label_error"):
            row["problems"].append("page has no usable labels: its text kept unlabelled, for review")
    review = [{"page": p["page"], "message": f"Page {p['page']} is a scan: its text was read from the picture; please check it."}
              for p in doc.get("pages") or [] if p.get("read_from_picture")]
    m = doc.get("metadata") or {}
    return {"pdf": (m.get("source_pdf") or {}).get("filename"), "pages": len(doc["pages"]), "sections": len(doc["sections"]),
            "review": review,
            "section_pages": [{"id": s["id"], "pages": s["pages"], "heading": s.get("heading_text")} for s in doc["sections"]],
            "pass": all(c["pass"] for c in checks), "checks": checks,
            "per_page": [per_page[n] for n in sorted(per_page)], "per_chart": per_chart, "per_table": per_table,
            "picture_values": picture}


def markdown(report: dict) -> str:
    out = [f"# Verify: {report.get('pdf') or 'document'}", "",
           f"{report['pages']} pages, {report['sections']} sections. Overall: **{'PASS' if report['pass'] else 'FAIL'}**.", "",
           "| # | Check | Result | Failed / total |", "|---|---|---|---|"]
    for c in report["checks"]:
        out.append(f"| {c['n']} | {c['name']} | {'pass' if c['pass'] else 'FAIL'} | {c['failed']} / {c['total']} |")
    fig = next((c for c in report["checks"] if c["key"] == "figures"), None)
    if fig:
        out += ["", f"Figure checks ran: {', '.join(fig.get('ran') or [])}. "
                    f"{fig['figures']} text-layer figures, {fig['picture_figures']} read from pictures; "
                    f"{fig['failed']} blocking, {fig['warning_count']} warnings."]
        if fig.get("by_check"):
            out.append("By check: " + "; ".join(f"{k} {v.get('blocking', 0)}b/{v.get('warning', 0)}w"
                                                for k, v in sorted(fig["by_check"].items())))
    out += ["", "## Sections", "", "| Section | Pages | Heading |", "|---|---|---|"]
    for s in report["section_pages"]:
        out.append(f"| {s['id']} | {', '.join(map(str, s['pages']))} | {(s['heading'] or '').replace('|', '/')[:70]} |")
    bad = [p for p in report["per_page"] if p.get("problems")]
    out += ["", "## Pages with problems", ""]
    out += [f"- p{p['page']} ({', '.join(p.get('section_ids') or [])}): {'; '.join(p['problems'])}" for p in bad] or ["- none"]
    if report["per_chart"]:
        out += ["", "## Charts", "", "Points traced to the text layer, read from the picture (to be read again), and label "
                "value_ids that don't print their value (re-traced to the piece that does, else shown as picture-read).", "",
                "| Chart | Page | Kind | Points | Text layer | Picture | Bad value_id | Re-traced |", "|---|---|---|---|---|---|---|---|"]
        for c in report["per_chart"]:
            out.append(f"| {c['chart']} | {c['page']} | {c['kind']} | {c['points']} | {c['text_layer']} | {c['picture']} | "
                       f"{len(c['mismatches'])} | {c['rematched']} |")
    if report["per_table"]:
        out += ["", "## Tables", "", "| Table | Pages | Columns | Rows | Cells traced |", "|---|---|---|---|---|"]
        for t in report["per_table"]:
            out.append(f"| {t['table']} | {', '.join(map(str, t['pages']))} | {t['columns']} | {t['rows']} | {t['traced']} / {t['cells']} |")
    if report.get("review"):
        out += ["", "## For review", ""] + [f"- {r['message']}" for r in report["review"]]
    warns = [w for c in report["checks"] for w in c.get("warnings") or []]
    if warns:
        out += ["", "## Warnings", ""] + [f"- {w}" for w in warns]
    problems = [(c["n"], p) for c in report["checks"] for p in c["problems"]]
    if problems:
        out += ["", "## First problems", ""] + [f"- ({n}) {p}" for n, p in problems[:30]]
    return "\n".join(out) + "\n"

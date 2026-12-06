"""A labelled table's columns, set from where its pieces are printed (v2).

The model groups a table's text lines into rows and cells, but it can put two columns' figures into
one cell (a year's "Number" and "Amount" side by side). The page itself says where its columns are:
between two columns there is a strip of the page that no row prints anything in. So:

  - the column bands are the stretches across the table that its rows print in, cut where a gap
    stays empty all the way down. Only rows with two or more filled cells are looked at: a section
    label set alone on its row, or a header set over several sub-columns, may reach across a gap
    without closing it. A gap is a gap when it is wider than half the table's own median type size
    (wider than any space between two words of a line);
  - every line of the table goes to the band it is printed in (a line over several bands, to the
    first of them), so a cell holding lines of two bands is split, and every row gets one cell per
    band (empty cells where the row prints nothing). The rows and the lines' order inside each cell
    stay the model's;
  - a header line set over several bands is recorded in `header_spans` ([row, column, bands]);
  - a body row the model made of lines stacked one under another is cut where a line is set in
    another style (weight, slant or colour) than the line above it: a sub-heading ("Quoted",
    a lender's name) over an item's line is a row of its own, while a label wrapped onto a second
    line in the same style stays one row.

columns() returns the block's counts: cells whose lines lie in more than one band before and after
(after is 0 by construction), and the bands found.
"""

from __future__ import annotations

from statistics import median


def _bands(rows: list[list[list[str]]], box: dict, size: dict) -> list[tuple[float, float]]:
    pieces = [i for row in rows if sum(1 for c in row if any(i in box for i in c)) >= 2
              for c in row for i in c if i in box]
    if not pieces:
        return []
    gap = 0.5 * median(size[i] for i in pieces)
    spans = sorted((box[i][0], box[i][2]) for i in pieces)
    out = [list(spans[0])]
    for x0, x1 in spans[1:]:
        if x0 - out[-1][1] > gap:
            out.append([x0, x1])
        else:
            out[-1][1] = max(out[-1][1], x1)
    return [(a, b) for a, b in out]


def _band_of(b: list[float], bands: list[tuple[float, float]]) -> tuple[int, int]:
    """(first band, how many bands) a line's box reaches over; a line in a gap goes to the nearest."""
    hit = [k for k, (a, z) in enumerate(bands) if b[0] < z and b[2] > a]
    if hit:
        return hit[0], len(hit)
    cx = (b[0] + b[2]) / 2
    return min(range(len(bands)), key=lambda k: min(abs(cx - bands[k][0]), abs(cx - bands[k][1]))), 1


def columns(block: dict, page: dict) -> dict:
    """Set a table block's cells by its column bands (see the module's description), in place."""
    box = {t["id"]: t["bbox"] for t in page["text"]}
    size = {t["id"]: t["size"] or 1.0 for t in page["text"]}
    head = [list(r) for r in block.get("header_rows") or []]
    body = [list(r) for r in block.get("rows") or []]
    bands = _bands(body, box, size)
    if len(bands) < 2:
        return {"bands": len(bands), "cells_over_bands_before": 0, "cells_over_bands_after": 0}

    def over(rows) -> int:
        return sum(1 for r in rows for c in r if len({_band_of(box[i], bands)[0] for i in c if i in box}) > 1)
    before = over(head) + over(body)
    spans = []

    def rebuild(row: list[list[str]], r: int, header: bool) -> list[list[str]]:
        cells: list[list[str]] = [[] for _ in bands]
        rest: list[str] = []
        for c in row:
            for i in c:
                if i not in box:
                    rest.append(i)                  # (not a text line: kept, in the first cell)
                    continue
                k, n = _band_of(box[i], bands)
                cells[k].append(i)
                if header and n > 1 and [r, k, n] not in spans:
                    spans.append([r, k, n])
        cells[0] = rest + cells[0]
        return cells
    block["header_rows"] = [rebuild(row, r, True) for r, row in enumerate(head)]
    style = {t["id"]: (t["bold"], t["italic"], t["colour"]) for t in page["text"]}
    rows, split = [], 0
    for row in body:
        parts = _stacked(row, box, style)
        split += len(parts) - 1
        rows += parts
    block["rows"] = [rebuild(row, r, False) for r, row in enumerate(rows)]
    if spans:
        block["header_spans"] = spans
    else:
        block.pop("header_spans", None)
    after = over(block["header_rows"]) + over(block["rows"])
    return {"bands": len(bands), "cells_over_bands_before": before, "cells_over_bands_after": after,
            "rows_split": split}


def _stacked(row: list[list[str]], box: dict, style: dict) -> list[list[list[str]]]:
    """A row cut into the rows its lines make: its lines gathered into visual lines (boxes that
    overlap up and down by half the lower one), top to bottom; a new row starts at a visual line
    whose first line is set in another style than the first line of the visual line above it."""
    ids = [i for c in row for i in c if i in box]
    if len(ids) < 2:
        return [row]
    lines: list[list[str]] = []
    for i in sorted(ids, key=lambda i: (box[i][1], box[i][0])):
        b = box[i]
        last = lines[-1] if lines else None
        if last and any(min(b[3], box[j][3]) - max(b[1], box[j][1]) > 0.5 * min(b[3] - b[1], box[j][3] - box[j][1])
                        for j in last):
            last.append(i)
        else:
            lines.append([i])
    if len(lines) < 2:
        return [row]
    first = [min(ln, key=lambda i: box[i][0]) for ln in lines]
    cuts = [0] + [n for n in range(1, len(lines)) if style.get(first[n]) != style.get(first[n - 1])]
    if len(cuts) == 1:
        return [row]
    where = {i: n for n, ln in enumerate(lines) for i in ln}
    seg = {n: sum(1 for c in cuts if c <= n) - 1 for n in range(len(lines))}
    out: list[list[list[str]]] = [[[] for _ in row] for _ in cuts]
    for k, c in enumerate(row):
        for i in c:
            out[seg[where[i]] if i in where else 0][k].append(i)
    return out

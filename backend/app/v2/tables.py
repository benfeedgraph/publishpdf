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
  - a header line set over several bands is recorded in `header_spans` ([row, column, bands]).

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
    block["rows"] = [rebuild(row, r, False) for r, row in enumerate(body)]
    if spans:
        block["header_spans"] = spans
    else:
        block.pop("header_spans", None)
    after = over(block["header_rows"]) + over(block["rows"])
    return {"bands": len(bands), "cells_over_bands_before": before, "cells_over_bands_after": after}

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
  - a body row the model made of lines stacked one under another is cut where its label line is
    set in another style (weight, slant or colour) than the label line above it: a sub-heading ("Quoted",
    a lender's name) over an item's line is a row of its own, while a label wrapped onto a second
    line in the same style stays one row, and so does a label line carried on in another style (the
    line above leaves a bracket open, ends on a hyphen or comma, or the line starts in lower case).
    It is also cut where a line prints its own label AND its
    own figures after a line of the row that printed figures: items set one under another (a
    statement's sub-items, each with its numbers) are rows of their own, while a label wrapped
    above or below its figures stays one row.

  - a table whose row labels are printed on tiles (a picture or filled shape per row in its first
    column, one under another) has one row per tile: rows cut out of one tile's height are joined,
    and the tiles go to the table's own pieces (the labels' backdrops, shown as no picture).

columns() returns the block's counts: cells whose lines lie in more than one band before and after
(after is 0 by construction), and the bands found. A Note column of its own (_own_header_column)
is marked on the block: `note_columns`, its column's index.
"""

from __future__ import annotations

import re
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


OWN_COLUMN_ROWS = 2          # lines printed under a header line in the labels' band, in this many rows or more, are its column


def _own_header_column(head: list, body: list, box: dict, size: dict, bands: list, text: dict) -> list | None:
    """A header line printed over the right part of the labels' band ("Note"), with lines of their
    own under it (each its own line, apart from the row's label, set to the header's left, right
    or middle and at most twice its width, the last of its row in the band, only the row's worded
    label left of it: "3A", "22A, 22B") in OWN_COLUMN_ROWS rows or more,
    heads a column of its own: the labels' band is cut at the left edge of those lines (a label
    line reaching into it stays the label's). The new bands, or None."""
    a, z = bands[0]
    gap = 0.5 * median(size[i] for row in body for c in row for i in c if i in box) if body else 0.0
    for row in head:
        for c in row:
            for h in (i for i in c if i in box):
                hb = box[h]
                if not (a + 2 * gap < hb[0] and hb[2] <= z + gap):
                    continue
                w = hb[2] - hb[0]

                def aligned(b: list[float]) -> bool:
                    return b[2] - b[0] <= 2 * w and (abs(b[0] - hb[0]) <= gap or abs(b[2] - hb[2]) <= gap
                                                      or abs(b[0] + b[2] - hb[0] - hb[2]) <= 2 * gap)
                under = []
                for r in body:
                    lines = [i for cell in r for i in cell if i in box]
                    mine = [i for i in lines if aligned(box[i])]
                    rest = [i for i in lines if i not in mine and box[i][0] < hb[0]]
                    if len(mine) != 1 or not rest:
                        continue
                    m = box[mine[0]]
                    if any(i not in mine and i not in rest and box[i][0] < z and box[i][0] >= m[0] for i in lines) or \
                            any(not re.search(r"[^\W\d_]", text.get(i, "")) for i in rest):
                        continue                # (more of the row printed right of it in the band, or figures
                                                # left of it: columns of figures, no row's label and its note)
                    beside = [i for i in rest if min(box[i][3], m[3]) > max(box[i][1], m[1])]
                    # (apart from the row's label, and shorter than it: a note by its item)
                    if beside and all(box[i][2] + gap < m[0] for i in beside) and \
                            m[2] - m[0] < max(box[i][2] - box[i][0] for i in beside):
                        under.append(mine[0])
                if len(under) >= OWN_COLUMN_ROWS:
                    cut = min(min(box[i][0] for i in under), hb[0])
                    return [(a, cut - gap), (cut, z)] + list(bands[1:])
    return None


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
    words = {t["id"]: t["text"] or "" for t in page["text"]}
    head = [list(r) for r in block.get("header_rows") or []]
    tiled = _tile_rows(block, page, box)
    body = [list(r) for r in block.get("rows") or []]
    bands = _bands(body, box, size)
    noted = _own_header_column(head, body, box, size, bands, words) if bands else None
    if noted:
        bands = noted
    block.pop("note_columns", None)
    if len(bands) < 2:
        return {"bands": len(bands), "cells_over_bands_before": 0, "cells_over_bands_after": 0,
                **({"rows_by_tiles": tiled} if tiled else {})}

    def over(rows) -> int:
        return sum(1 for r in rows for c in r if len({_band_of(box[i], bands)[0] for i in c if i in box}) > 1)
    before = over(head) + over(body)
    head, tiers = _tiers(head, box, bands)
    merged = _merge_under_headers(head, body, box, bands)
    if merged:
        bands = merged
    head, groups = _centred_group_tier(head, box, bands)
    spans = []

    def rebuild(row: list[list[str]], r: int, header: bool) -> list[list[str]]:
        cells: list[list[str]] = [[] for _ in bands]
        rest: list[str] = []
        # (a header line stacked on a line set over several columns is that header's: its band)
        stuck = _stuck(row, box, bands) if header else {}
        # (the bands this row's lines stand over, and those the rows under it name: a line set over
        # several columns, centred over more of them than it reaches, heads those: _centred)
        taken = {k + j for c in row for i in c if i in box and i not in stuck
                 for k, n in [_band_of(box[i], bands)] for j in range(n)} if header else set()
        under = [i for x in head[r + 1:] for c in x for i in c if i in box and _band_of(box[i], bands)[1] == 1] if header else []
        named = {_band_of(box[i], bands)[0] for i in under}
        # (each column as printed: its band and the names over it)
        extent = [(min([a] + [box[i][0] for i in under if _band_of(box[i], bands)[0] == k]),
                   max([z] + [box[i][2] for i in under if _band_of(box[i], bands)[0] == k])) for k, (a, z) in enumerate(bands)]
        repeated = _repeated_header_groups(row, head[r + 1:], box, words, bands, extent) if header and not stuck else {}
        for c in row:
            for i in c:
                if i not in box:
                    rest.append(i)                  # (not a text line: kept, in the first cell)
                    continue
                k, n = (stuck[i], 1) if i in stuck else _band_of(box[i], bands)
                if header and n > 1 and i not in stuck:
                    known = groups.get(i) or repeated.get(i)
                    k, n = known or _centred(box[i], k, n, extent, (named - taken) - {0})
                    taken |= set(range(k, k + n))
                cells[k].append(i)
                if header and n > 1 and [r, k, n] not in spans:
                    spans.append([r, k, n])
        for k in {stuck[i] for i in stuck}:          # (that header's lines as printed, top to bottom)
            cells[k].sort(key=lambda i: (box[i][1], box[i][0]) if i in box else (0.0, 0.0))
        cells[0] = rest + cells[0]
        return cells
    block["header_rows"] = [rebuild(row, r, True) for r, row in enumerate(head)]
    style = {t["id"]: (t["bold"], t["italic"], t["colour"]) for t in page["text"]}
    rows, split = [], 0
    for row in body:
        parts = _stacked(row, box, style, words)
        split += len(parts) - 1
        rows += parts
    block["rows"] = [rebuild(row, r, False) for r, row in enumerate(rows)]
    moved = _figures_to_their_lines(block, box, words, bands)
    # (the notes' own column: a reference to the notes, no values; the value checks leave it out)
    note = [k for k, (a, _z) in enumerate(bands) if noted and a == noted[1][0]]
    if note:
        block["note_columns"] = note
    if spans:
        block["header_spans"] = spans
    else:
        block.pop("header_spans", None)
    after = over(block["header_rows"]) + over(block["rows"])
    return {"bands": len(bands), "cells_over_bands_before": before, "cells_over_bands_after": after,
            "rows_split": split, **({"rows_by_tiles": tiled} if tiled else {}),
            **({"figures_to_their_rows": moved} if moved else {}),
            **({"header_tiers_split": tiers} if tiers else {}), **({"bands_joined_under_headers": True} if merged else {}),
            **({"note_column": note[0]} if note else {})}


def _centred_group_tier(head: list, box: dict, bands: list) -> tuple[list, dict]:
    """A tier of centred group names over individually named data columns. Accept a partition
    only when each name admits one end column and together they account for every data column."""
    if len(head) != 2:
        return head, {}
    ids = [[i for cell in row for i in cell if i in box] for row in head]
    if not all(ids):
        return head, {}
    upper, lower = sorted(range(2), key=lambda r: min(box[i][1] for i in ids[r]))
    parents = sorted(ids[upper], key=lambda i: box[i][0])
    children = ids[lower]
    if len(parents) < 2 or max(box[i][1] for i in parents) >= min(box[i][3] for i in parents) \
            or max(box[i][3] for i in parents) > min(box[i][1] for i in children):
        return head, {}
    child_bands = {_band_of(box[i], bands) for i in children}
    if any(n != 1 for _, n in child_bands) or not all((k, 1) in child_bands for k in range(1, len(bands))):
        return head, {}
    groups = {}
    start = 1
    for i in parents:
        x0, y0, x1, y1 = box[i]
        k, n = _band_of(box[i], bands)
        if k < start or n < 2:
            return head, {}
        # Both edges are estimated from printed material inside the cells. Half a line height
        # allows for the blank margins between the values and the cell boundaries.
        ends = [end for end in range(k + n - 1, len(bands))
                if abs((bands[start][0] + bands[end][1]) / 2 - (x0 + x1) / 2) <= (y1 - y0) / 2]
        if len(ends) != 1:
            return head, {}
        end = ends[0]
        groups[i] = start, end - start + 1
        start = end + 1
    if start != len(bands):
        return head, {}
    return [head[upper], head[lower]], groups


def _repeated_header_groups(row: list, lower: list, box: dict, words: dict, bands: list,
                            extent: list) -> dict[str, tuple[int, int]]:
    """Spans proven by repeated sets of named subcolumns. Every upper line in the data columns
    must be centred over one complete set, and every set must have an upper line of its own."""
    parents = {i: _band_of(box[i], bands) for cell in row for i in cell if i in box}
    parents = {i: (k, n) for i, (k, n) in parents.items() if k or n > 1}
    if len(parents) < 2 or any(n < 2 for k, n in parents.values()):
        return {}
    for tier in lower:
        children = {i: _band_of(box[i], bands) for cell in tier for i in cell if i in box and words[i].strip()}
        if any(n != 1 for _, n in children.values()):
            continue
        names = [[] for _ in bands]
        for i, (k, _) in children.items():
            names[k].append(i)
        labels = [tuple(" ".join(words[i].casefold().split()) for i in sorted(col, key=lambda j: (box[j][1], box[j][0])))
                  for col in names[1:]]
        if not labels or not all(labels):
            continue
        for width in range(2, len(labels) // 2 + 1):
            if len(labels) % width or len(set(labels[:width])) < 2 or labels != labels[:width] * (len(labels) // width):
                continue
            spans = {}
            for i, (k, n) in parents.items():
                start = 1 + (k - 1) // width * width
                end = start + width - 1
                if start < 1 or k + n - 1 > end:
                    break
                middle = (extent[start][0] + extent[end][1]) / 2
                if abs(middle - (box[i][0] + box[i][2]) / 2) > box[i][3] - box[i][1]:
                    break
                spans[i] = (start, width)
            if len(spans) == len(parents) and len(set(spans.values())) == len(labels) // width:
                return spans
    return {}


def _centred(b: list[float], k: int, n: int, bands: list, free: set[int]) -> tuple[int, int]:
    """(first band, bands) of a header line set over several columns: the bands it reaches over,
    grown by a free band beside them (one the rows under it name and no line of its row stands over)
    while that sets the run's middle clearly nearer the line's own middle (by half at least): a
    header is printed centred over the columns it heads ("As at 31st March, 2025" centred over
    Gross Block, Accumulated Depreciation and Net Block reaches only over the first two). `bands`:
    each column's extent as printed (its band and its names)."""
    mid = (b[0] + b[2]) / 2

    def off(a: int, z: int) -> float:
        return abs((bands[a][0] + bands[z][1]) / 2 - mid)
    a, z = k, k + n - 1
    while True:
        here = off(a, z)
        steps = [(off(a2, z2), a2, z2) for a2, z2 in ((a - 1, z), (a, z + 1))
                 if 0 <= a2 and z2 < len(bands) and (a2 if a2 < a else z2) in free]
        best = min(steps, default=None)
        if best is None or best[0] > 0.5 * here:
            return a, z - a + 1
        _o, a, z = best
        free = free - {a, z}


STAGGERED = 0.8              # sub-columns one header heads, filled one at a time in at least this share of rows


def _tiers(head: list[list[list[str]]], box: dict, bands: list) -> tuple[list[list[list[str]]], int]:
    """A header row holding a line set over several columns (a year over its sub-columns) and,
    below every such line, lines set within one column (each column's own name): two header rows,
    the spanning lines' tier above the columns' names. A line under a spanning line that stands level
    with another header row's column name under it is a column's name too, not the spanning line's
    unit (_stuck: `others`); and lines split off that stand level with the next header row's lines
    are that row's, as printed ("Number | (₹ in Crores)" under "As at 31st March, 2026"): they join
    it (_carried). A column's own header wrapped over lines stays whole in the upper row, column by
    column: lines of its cell printed in another column are no part of it. Returns (the rows, how
    many were split)."""
    out, made = [], 0
    every = [i for r in head for c in r for i in c]
    carry: list[str] = []
    for n, row in enumerate(head):
        if carry:
            row, carry = _carried(row, carry, box, bands), []
        ids = [i for c in row for i in c if i in box]
        wide = [i for i in ids if _band_of(box[i], bands)[1] > 1]
        if not wide:
            out.append(row)
            continue
        cut = max(box[i][3] for i in wide)

        def under(i: str) -> bool:                # (set below every spanning line: the sub-columns' tier)
            h = box[i][3] - box[i][1]
            return i not in wide and box[i][1] >= cut - 0.25 * h
        low = {i for i in ids if under(i)} - set(_stuck(row, box, bands, every))
        # (a column's own header wrapped over lines, starting above the cut, stays whole in the upper row;
        # lines of the cell printed in another column are no part of it: "No. (E)", printed under "Equal
        # to Minimum Wage" level with "% (E/D)", read in the cell of "Total (D)" beside it)
        for c in row:
            lines = [i for i in c if i in box]
            if not lines or set(lines) & set(wide):
                continue
            for k in {_band_of(box[i], bands)[0] for i in lines}:
                own = [i for i in lines if _band_of(box[i], bands)[0] == k]
                if not all(i in low for i in own):
                    low -= set(own)
        if not low or len(low) == len(ids):
            out.append(row)
            continue
        out.append([[i for i in c if i not in low] for c in row])
        nxt = [i for c in head[n + 1] for i in c if i in box] if n + 1 < len(head) else []
        if nxt and all(any(min(box[i][3], box[j][3]) > max(box[i][1], box[j][1]) for j in nxt) for i in low):
            carry = [i for c in row for i in c if i in low]      # (level with the next row's lines: its own)
        else:
            out.append([[i for i in c if i in low] for c in row])
        made += 1
    return out, made


def _carried(row: list[list[str]], carry: list[str], box: dict, bands: list) -> list[list[str]]:
    """A header row with the lines carried into it from the row above: each joins the row's cell that
    holds a line of its own column (else a cell of its own at the row's end), and a cell given
    lines reads as printed, top to bottom."""
    row = [list(c) for c in row]
    for i in carry:
        k = _band_of(box[i], bands)[0]
        cell = next((c for c in row if any(j in box and _band_of(box[j], bands)[0] == k for j in c)), None)
        if cell is None:
            row.append([i])
        else:
            cell.append(i)
            cell.sort(key=lambda j: (box[j][1], box[j][0]) if j in box else (0.0, 0.0))
    return row


def _stuck(row: list[list[str]], box: dict, bands: list, others=()) -> dict[str, int]:
    """The lines of a header row that are part of a header set over several columns: lines stacked
    right on a spanning line (within a line's height, one over another), their middles within its
    width: those above it ("As at" set over "31st March, 2026"), and those under it when they
    stand in one column only (its unit, "(₹ in Crores)"; lines under it in two columns or more are
    the sub-columns' own names; so are those set level with a column's name under it that another
    header row holds: `others`, the lines of every header row). {line: the spanning line's first band}."""
    ids = [i for c in row for i in c if i in box]
    wide = [i for i in ids if _band_of(box[i], bands)[1] > 1]
    out: dict[str, int] = {}
    for w in wide:
        W, k = box[w], _band_of(box[w], bands)[0]
        inside = [i for i in ids if i not in wide and W[0] <= (box[i][0] + box[i][2]) / 2 <= W[2]]
        above = sorted((i for i in inside if box[i][3] <= W[1] + 0.5 * (box[i][3] - box[i][1])), key=lambda i: -box[i][1])
        below = sorted((i for i in inside if i not in above), key=lambda i: box[i][1])
        # (another header row's column names under it, level with those lines: the same tier)
        names = [i for i in others if i in box and i not in ids and W[0] <= (box[i][0] + box[i][2]) / 2 <= W[2]
                 and _band_of(box[i], bands)[1] == 1
                 and any(min(box[i][3], box[j][3]) > max(box[i][1], box[j][1]) for j in below)]
        edge = W[1]
        for i in above:
            if edge - box[i][3] > box[i][3] - box[i][1]:
                break
            out[i], edge = k, box[i][1]
        if len({_band_of(box[i], bands)[0] for i in below + names}) == 1:
            edge = W[3]
            for i in below:
                if box[i][1] - edge > box[i][3] - box[i][1]:
                    break
                out[i], edge = k, box[i][3]
    return out


def _merge_under_headers(head: list[list[list[str]]], body: list[list[list[str]]], box: dict, bands: list) -> list | None:
    """Columns one header cell is set over, that no header line names one by one, and that the rows
    fill one at a time (a year's items and its subtotals, set in two staggered columns under one
    year): one column, the header's. Returns the bands joined, or None when none are."""
    if not head:
        return None
    reach: dict[tuple[int, int], bool] = {}
    for row in head:
        for c in row:
            for i in c:
                if i in box:
                    k, n = _band_of(box[i], bands)
                    reach[(k, n)] = True
    groups = [(k, n) for k, n in reach if n > 1]
    join = []
    for k, n in groups:
        if any(a < k + n and a + m > k and (a > k or a + m < k + n) for a, m in reach if (a, m) != (k, n)):
            continue                              # (a header line names part of them)
        filled = [sum(1 for j in range(k, k + n) if any(i in box and _band_of(box[i], bands)[0] == j for c in r for i in c))
                  for r in body]
        used = [f for f in filled if f]
        if len(used) >= 3 and sum(1 for f in used if f == 1) >= STAGGERED * len(used):
            join.append((k, n))
    if not join:
        return None
    out, k = [], 0
    while k < len(bands):
        g = next(((a, m) for a, m in join if a == k), None)
        if g:
            out.append((bands[k][0], max(b[1] for b in bands[k:k + g[1]])))
            k += g[1]
        else:
            out.append(bands[k])
            k += 1
    return out


def _on_line(a: list[float], b: list[float]) -> bool:
    """Are two boxes printed on one line (overlapping up and down by half the lower one)?"""
    return min(a[3], b[3]) - max(a[1], b[1]) > 0.5 * min(a[3] - a[1], b[3] - b[1])


def _figures_to_their_lines(block: dict, box: dict, text: dict, bands: list) -> int:
    """A figure is the figure of the row whose label is printed on its line. A figure line in a
    value column (or among the table's pieces but in no cell) that is not on a label line (a worded
    line of the first cell) of its own row and is on the label line of exactly one other body row
    moves to that row's cell of its column, when that cell holds nothing else (a total printed at
    the foot of the page that the labels gave to a row at its top; a row's figures the labels set
    as a row of their own under a heading). Rows left with nothing go. Returns how many moved."""
    rows = block.get("rows") or []
    # (a row's label lines: its first cell's worded lines; a first cell of figures labels nothing)
    labels = [[box[i] for i in r[0] if i in box and not _FIGURE.match(text.get(i, ""))] if r else [] for r in rows]

    def home(i: str, r: int | None) -> int | None:
        if r is not None and any(_on_line(box[i], b) for b in labels[r]):
            return None
        hits = [s for s in range(len(rows)) if s != r and any(_on_line(box[i], b) for b in labels[s])]
        return hits[0] if len(hits) == 1 else None
    moves: dict[str, tuple[int, int, int | None]] = {}      # (id: to row, to column, from row)
    for r, row in enumerate(rows):
        for k in range(1, len(row)):
            for i in row[k]:
                if i in box and _FIGURE.match(text.get(i, "")) and (s := home(i, r)) is not None:
                    moves[i] = (s, k, r)
    held = {i for rs in (block.get("header_rows") or [], rows) for row in rs for c in row for i in c}
    for i in block.get("ids") or ():
        if i in box and i not in held and _FIGURE.match(text.get(i, "")) and (s := home(i, None)) is not None:
            k = _band_of(box[i], bands)[0]
            if k > 0:
                moves[i] = (s, k, None)
    # (only into a cell that holds nothing but other figures moving in)
    moves = {i: m for i, m in moves.items() if m[1] < len(rows[m[0]]) and all(j in moves for j in rows[m[0]][m[1]])}
    if not moves:
        return 0
    for i, (s, k, r) in moves.items():
        if r is None:
            block["ids"] = [j for j in block["ids"] if j != i]
        else:
            rows[r][k] = [j for j in rows[r][k] if j != i]
    for i, (s, k, r) in sorted(moves.items(), key=lambda m: (box[m[0]][0], box[m[0]][1])):
        rows[s][k].append(i)
    block["rows"] = [row for row in rows if any(row)]
    return len(moves)


def _mid_in(b: list[float], r: list[float]) -> bool:
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return r[0] <= cx <= r[2] and r[1] <= cy <= r[3]


def _tile_rows(block: dict, page: dict, box: dict) -> int:
    """A table whose row labels are printed on tiles (pictures or filled shapes in its first column,
    one per row, set one under another): each tile's height is one row. Rows the model cut out of
    one tile's height (a label or a description wrapped over several lines) are joined, cell by
    cell, in their order; and the tiles, the backdrops of their labels, leave the cells for the
    table's own pieces (shown as no picture). Returns how many rows were joined into others."""
    rows = [list(map(list, r)) for r in block.get("rows") or []]
    shapes = {p["id"]: p["bbox"] for kind in ("images", "drawings") for p in page.get(kind) or ()}
    labels = [i for r in rows if r for i in r[0] if i in box]
    tiles = [i for r in rows if r for i in r[0] if i in shapes and any(_mid_in(box[t], shapes[i]) for t in labels)]
    if len(tiles) < 2:
        return 0
    tb = [shapes[i] for i in tiles]
    # (one column of tiles, one under another)
    if any(min(a[2], b[2]) <= max(a[0], b[0]) for a in tb for b in tb):
        return 0
    if any(min(a[3], b[3]) - max(a[1], b[1]) > 0.5 * min(a[3] - a[1], b[3] - b[1]) for n, a in enumerate(tb) for b in tb[n + 1:]):
        return 0

    def tile_of(row: list[list[str]]) -> int | None:
        mids = [(box[i][1] + box[i][3]) / 2 for c in row for i in c if i in box]
        mids += [(shapes[i][1] + shapes[i][3]) / 2 for c in row for i in c if i in tiles]
        got = {k for y in mids for k, t in enumerate(tb) if t[1] <= y <= t[3]}
        inside = all(any(t[1] <= y <= t[3] for t in tb) for y in mids)
        return next(iter(got)) if len(got) == 1 and inside else None
    out: list[list[list[str]]] = []
    last = None
    joined = 0
    for row in rows:
        k = tile_of(row)
        if k is not None and k == last and out:
            prev = out[-1]
            prev += [[] for _ in range(len(row) - len(prev))]
            for c, ids in enumerate(row):
                prev[c] += ids
            joined += 1
        else:
            out.append(row)
        last = k
    gone = set(tiles)
    block["rows"] = [[[i for i in c if i not in gone] for c in r] for r in out]
    block["ids"] = list(block.get("ids") or []) + [i for i in tiles if i not in (block.get("ids") or [])]
    return joined


def wrapped_on(above: str, line: str) -> bool:
    """Does `line` carry on the label line `above` (one label wrapped onto two lines)? When `above`
    leaves a bracket open or ends on a hyphen, comma or slash, or `line` starts in lower case."""
    a, b = above.rstrip(), line.lstrip()
    if not a or not b:
        return False
    return a.count("(") > a.count(")") or a.count("[") > a.count("]") or a[-1] in "-‐–,/&" or b[0].islower()


_FIGURE = re.compile(r"^\s*[(\[]?[-–−+]?\s*\W{0,2}\s*[\d][\d.,\s]*[%)\]]?\s*$")


def _stacked(row: list[list[str]], box: dict, style: dict, text: dict | None = None) -> list[list[list[str]]]:
    """A row cut into the rows its lines make: its lines gathered into visual lines (boxes that
    overlap up and down by half the lower one), top to bottom; a new row starts at a visual line
    whose label line (its first line in the label cell) is set in another style than the label
    line above it, or where a visual line prints its own label and figures after one with figures."""
    text = text or {}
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
    cell = {i: k for k, c in enumerate(row) for i in c}
    label = [any(cell.get(i) == 0 for i in ln) for ln in lines]
    figures = [any(cell.get(i, 0) > 0 and i in text and _FIGURE.match(text[i]) for i in ln) for ln in lines]
    # (the style a visual line's label is set in: its first line in the label cell; a line of
    # figures or of another column's text alone says nothing of the label)
    lab_line = [next((i for i in sorted(ln, key=lambda i: box[i][0]) if cell.get(i) == 0), None) for ln in lines]
    cuts = [0]
    last = lab_line[0]
    for n in range(1, len(lines)):
        # (a visual line printing its own label and its own figures, after a line with figures of
        # its own in this row: an item of its own, not a label wrapped onto a second line)
        own_item = label[n] and figures[n] and any(figures[cuts[-1]:n])
        cur = lab_line[n]
        restyled = cur is not None and last is not None and style.get(cur) != style.get(last) \
            and not wrapped_on(text.get(last, ""), text.get(cur, ""))
        if restyled or own_item:
            cuts.append(n)
        if cur is not None:
            last = cur
    if len(cuts) == 1:
        return [row]
    where = {i: n for n, ln in enumerate(lines) for i in ln}
    seg = {n: sum(1 for c in cuts if c <= n) - 1 for n in range(len(lines))}
    out: list[list[list[str]]] = [[[] for _ in row] for _ in cuts]
    for k, c in enumerate(row):
        for i in c:
            out[seg[where[i]] if i in where else 0][k].append(i)
    return out

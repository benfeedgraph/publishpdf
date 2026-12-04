"""Built-in web layout of design-led pages: no AI, no credits.

A design-led PDF page (a cover spread, a strategy page with photos and coloured panels)
is rebuilt as web sections — headings, paragraphs, bullet lists, cards, picture rows,
picture-beside-text — from its own elements (app/render/elements.py). The arrangement
comes from the page's geometry: rows and columns found by cutting along the white space
between elements (XY-cut), headings from type size and weight.

The sections use the same shapes as the AI layout (app/render/ai_layout.py), so one
renderer draws both; an AI layout, when one has been paid for, replaces this one. Every
element is placed exactly once — nothing is dropped except page numbers and running
headers, and no text is written here.
"""

from __future__ import annotations

import html
import math
import re
from statistics import median

from app.extraction.layout import _period_word, not_a_title
from app.extraction.numbers import has_digit
from app.render.elements import TITLE_MAX_WORDS, Element, is_bullet, reading_order, stray

ROW_GAP = 5.0            # points of white space that separate two rows
COL_GAP = 10.0           # points of white space that separate two columns
CUT_SLACK = 8.0          # failing a clean cut, a picture may overlap its neighbour this much
CAPTION_GAP = 24.0       # a short line this close under a picture is its caption
PROSE_COLUMN_WORDS = 70  # columns this wordy, with no titles, are one text in columns, not cards


def _words(e: Element) -> int:
    return len(e.text.split())


def _body_size(els: list[Element]) -> float:
    sized = [(e.size, len(e.text)) for e in els if e.kind == "text" and e.size]
    if not sized:
        return 10.0
    pool = [s for s, n in sized for _ in range(max(1, min(n // 20, 50)))]
    return median(pool)


def heading_level(e: Element, body: float) -> int | None:
    """1-3 for a heading, None for running text."""
    if e.kind != "text" or not e.text.strip() or is_bullet(e):
        return None
    # a number ("315.5", "(997)") is never a title, nor a line that stops mid-phrase ("R&D and"),
    # the second half of a line, or a list item (layout.not_a_title)
    if not_a_title(e.text):
        return None
    w = _words(e)
    if w > 16 or e.lines > 3:
        return None
    if e.meta.get("bg") and w <= 10:                   # text on a coloured label bar
        return 2 if e.size >= body * 1.6 else 3
    if e.size >= body * 1.9:
        return 1
    if e.size >= body * 1.3:
        return 2
    # (a bold line under other text in its card is emphasis: elements.page_elements, "in_card")
    if (e.bold and not e.meta.get("mixed") and not e.meta.get("in_card") and e.size >= body * 0.98 and w <= 10) \
            or (e.text.isupper() and w <= 6 and e.size >= body * 0.9):
        return 3
    return None


LABELS_MIN = 3           # this many headings with nothing under them on one page: a graphic's labels
SIZE_SAME = 0.5          # type sizes within half a point are one size (elements._same_style)


def title_like(els: list[Element]) -> bool:
    """Text elements that can stand as a heading on the web page: words (by the extractor's rule,
    layout.not_a_title — not a number, a currency sign or a quote mark), text a reader can see,
    and text the page gives as text. A line shown as a picture of itself, because it holds a
    number not yet verified, can't give its words to a screen reader or a search engine: it
    isn't a heading. Judged on the PDF's words and on what the page would show of them."""
    text = " ".join(e.text for e in els)
    shown = " ".join(_plain(e.html) if e.safe else e.text for e in els)     # what the heading would read
    return bool(els) and all(e.kind == "text" for e in els) and not not_a_title(text) and not not_a_title(shown) \
        and not any(e.meta.get("unseen") for e in els) and not any(not e.safe and has_digit(e.text) for e in els)


def _plain(h: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", h))


def _as_text(c: dict) -> None:
    """A card's title, kept on the page as the first line of its text instead."""
    c["body"] = c["title"] + c["body"]
    if "flow" in c:
        c["flow"] = [{"type": "paragraph", "ids": c["title"]}] + c["flow"]
    c["title"] = []


def one_title(ids: list[str], by_id: dict) -> tuple[list[str], list[str]]:
    """A heading's lines split where the PDF sets them apart: (the title, the rest). The title is
    its first line and the lines stacked under it in the same type (size, weight and colour); a
    line set in other type ("Addressable Market Expansion Potential :" over a yellow "Amongst the
    highest in Indian FMCG space"), or beside it rather than under it, is the text that follows
    the title, not more of it — as a title bar's second phrase is its subheading
    (page_titles.first_phrase)."""
    els = [by_id[i] for i in ids if i in by_id]
    if len(els) < 2 or len(els) != len(ids):
        return ids, []

    def same_type(a, b) -> bool:
        return abs((a.size or 0) - (b.size or 0)) <= 0.5 and a.bold == b.bold and a.color == b.color
    k = 1
    # (stacked: the next line starts below the one before, give or take half a line)
    while k < len(els) and same_type(els[k], els[0]) and els[k].bbox[1] >= els[k - 1].bbox[3] - 0.5 * (els[k - 1].size or 1):
        k += 1
    return ids[:k], ids[k:]


def checked_headings(secs: list[dict], els: list[Element]) -> list[dict]:
    """The headings of a page rebuilt as web sections, whichever layout made them (built-in or
    AI), held to one rule before they are drawn: a heading or card title that isn't
    `title_like` is kept as text. And headings with nothing of their own under them — nothing
    before the next heading of the same or a higher level, or before the end of their column (not
    beside a picture); a card with only a title — are the labels of a diagram, map or list when the page has
    LABELS_MIN or more of them: they stay on the page as text, not as headings. Nothing is
    dropped."""
    by_id = {e.id: e for e in els}

    def ok(ids: list[str]) -> bool:
        return title_like([by_id[i] for i in ids if i in by_id]) and all(i in by_id for i in ids)

    empty: list[tuple[str, dict]] = []

    def visit(flow: list[dict], beside_picture: bool = False) -> list[dict]:
        out = []
        for s in flow:
            s = dict(s)
            t = s["type"]
            if t == "heading" and not ok(s["ids"]):
                s = {"type": "paragraph", "ids": s["ids"]}
            elif t == "heading":
                head, rest = one_title(s["ids"], by_id)
                if rest:
                    out += [{**s, "ids": head}, {"type": "paragraph", "ids": rest}]
                    continue
            elif t == "cards":
                s["cards"] = [dict(c) for c in s["cards"]]
                for c in s["cards"]:
                    if c["title"] and not ok(c["title"]):
                        _as_text(c)
                    elif c["title"]:
                        head, rest = one_title(c["title"], by_id)
                        if rest:
                            c["title"], c["body"] = head, rest + c["body"]
                            if "flow" in c:
                                c["flow"] = [{"type": "paragraph", "ids": rest}] + c["flow"]
                    if "flow" in c:
                        c["flow"] = visit(c["flow"])
                    if c["title"] and not c["body"] and not c["picture"] and not c.get("flow"):
                        empty.append(("card", c))
            elif t == "media":
                s["body"] = visit(s["body"], beside_picture=True)
            out.append(s)

        def bare(k: int) -> bool:
            """out[k], a heading, has nothing of its own under it."""
            nxt = out[k + 1] if k + 1 < len(out) else None
            # (text set beside a picture: the picture is what its last heading is about)
            return (nxt is None and not beside_picture) or (nxt is not None and nxt["type"] == "heading" and nxt["level"] <= out[k]["level"])

        for k, s in enumerate(out):
            if s["type"] == "heading" and bare(k):
                empty.append(("heading", s))
        # A heading with nothing of its own under it, set right under a heading of its level in
        # larger type and not on a label bar itself, is that heading's text: a bar's line of
        # explanation in smaller bold ("Platform: Inputs" over "On-demand service marketplace"),
        # never a second heading stacked on the first with neither holding anything. (Both still
        # count as headings with nothing under them: a page of LABELS_MIN such labels keeps them
        # all as text, as before.)
        for k in range(1, len(out)):
            s, prev = out[k], out[k - 1]
            if s["type"] == "heading" and prev["type"] == "heading" and s["level"] == prev["level"] and bare(k):
                e, p = by_id.get(s["ids"][0]), by_id.get(prev["ids"][0])
                if e is not None and p is not None and not e.meta.get("bg") and e.size < p.size - SIZE_SAME:
                    s["type"] = "paragraph"
                    s.pop("level", None)
        return out

    out = visit(secs)
    if len(empty) >= LABELS_MIN:
        for kind, x in empty:
            if kind == "card":
                _as_text(x)
            else:
                x["type"] = "paragraph"
                x.pop("level", None)
    return out


# ------------------------------------------------------------------ geometry


def _spans(els: list[Element], axis: int, gap: float, slack: float = 0.0) -> list[list[Element]]:
    """Groups of elements separated by at least `gap` of white space along an axis. With
    `slack`, a picture may also overlap its neighbour by that much and still be cut from
    it (a photo's edge reaching into the next row) — text never is."""
    lo, hi = (0, 2) if axis == 0 else (1, 3)
    order = sorted(els, key=lambda e: e.bbox[lo])
    groups: list[list[Element]] = []
    edge, edge_el = 0.0, None
    for e in order:
        join = bool(groups) and e.bbox[lo] < edge + gap
        if join and slack and (e.kind == "picture" or edge_el.kind == "picture") and e.bbox[lo] >= edge - slack:
            join = False
        if join:
            groups[-1].append(e)
            if e.bbox[hi] > edge:
                edge, edge_el = e.bbox[hi], e
        else:
            groups.append([e])
            edge, edge_el = e.bbox[hi], e
    return groups


GRID_GAP = 1.0           # columns of a grid may sit this close together
_PIC_INSET = 2.5         # photos set edge to edge: their boxes overlap by a hair


def _bands(row: list[Element]) -> list[tuple[float, float]]:
    def box(e: Element) -> tuple:
        if e.meta.get("bg_box"):                  # a label: the bar it sits on, not its words
            return e.meta["bg_box"]
        x0, y0, x1, y1 = e.bbox
        return (x0 + _PIC_INSET, y0, x1 - _PIC_INSET, y1) if e.kind == "picture" and x1 - x0 > 4 * _PIC_INSET else e.bbox
    shrunk = [Element(e.id, e.kind, box(e)) for e in row]
    return [(min(e.bbox[0] for e in g), max(e.bbox[2] for e in g)) for g in _spans(shrunk, 0, GRID_GAP)]


def _aligned(a: list[tuple[float, float]], b: list[tuple[float, float]]) -> bool:
    """Same number of columns, each centred within the other row's column (a caption or
    label centred under a photo; bullet text inset from the photo above it)."""
    if len(a) != len(b) or len(a) < 2:
        return False
    return all(x0 <= (y0 + y1) / 2 <= x1 and y0 <= (x0 + x1) / 2 <= y1 for (x0, x1), (y0, y1) in zip(a, b))


def _grid_rows(rows: list[list[Element]]) -> list[list[Element]]:
    """Rows whose columns line up (a header bar, a photo and a caption over each of three
    columns) are one grid: they are kept together so the cut below them goes down the
    columns, keeping each column's pieces with each other, as on the page."""
    out: list[list[Element]] = []
    bands_of = [_bands(r) for r in rows]
    k = 0
    while k < len(rows):
        j = k
        while j + 1 < len(rows) and _aligned(bands_of[k], bands_of[j + 1]):
            j += 1
        out.append([e for r in rows[k:j + 1] for e in r])
        k = j + 1
    return out


def _grid_cols(els: list[Element], rows: list[list[Element]] | None = None) -> list[list[Element]] | None:
    """A grid's columns: elements split down the gutters the rows share."""
    rows = rows or _spans(els, 1, ROW_GAP)
    if len(rows) < 2:
        return None
    bands = _bands(rows[0])
    if not all(_aligned(bands, _bands(r)) for r in rows[1:]):
        return None
    bands = [(min(b[0] for b in col), max(b[1] for b in col)) for col in zip(*(_bands(r) for r in rows))]
    cols: list[list[Element]] = [[] for _ in bands]
    for e in els:
        cx = (e.bbox[0] + e.bbox[2]) / 2
        cols[min(range(len(bands)), key=lambda i: 0 if bands[i][0] <= cx <= bands[i][1]
                 else min(abs(cx - bands[i][0]), abs(cx - bands[i][1])))].append(e)
    return cols if all(cols) else None


def _widest(groups: list[list[Element]], axis: int) -> float:
    """The widest white space between consecutive groups along an axis."""
    lo, hi = (0, 2) if axis == 0 else (1, 3)
    return max(min(e.bbox[lo] for e in b) - max(e.bbox[hi] for e in a) for a, b in zip(groups, groups[1:]))


def _panel_bands(els: list[Element]) -> list[list[Element]] | None:
    """Coloured panels set one above another (an "Inputs" band over a "Business Activities" band
    over an "Outcomes" band): the page is cut into rows at their borders first, so each band's
    pieces are read together and a cut down the columns never runs through a panel's border
    (the Outcomes figures never land under the Activities heading). Only when two or more panels
    hold text, none overlaps another top to bottom, and nothing on the page straddles a border."""
    boxes = sorted({tuple(e.meta["panel_box"]) for e in els if e.kind == "text" and e.meta.get("panel_box")},
                   key=lambda b: b[1])
    if len(boxes) < 2:
        return None
    if any(b[1] < a[3] - 1 for a, b in zip(boxes, boxes[1:])):
        # bands laid one over the next one's edge, each running on below the one before (the
        # page tags each text with the band it is seen on: elements._panel_at): cut between the
        # last text of one band and the first of the next, when no text of one runs past them
        if not all(b[1] < a[3] - 1 and b[3] > a[3] + 1 for a, b in zip(boxes, boxes[1:])):
            return None
        mem = {b: [e for e in els if e.kind == "text" and tuple(e.meta.get("panel_box") or ()) == b] for b in boxes}
        cuts = []
        for a, b in zip(boxes, boxes[1:]):
            lo, hi = max(e.bbox[3] for e in mem[a]), min(e.bbox[1] for e in mem[b])
            if lo > hi + 1:
                return None
            cuts.append((lo + hi) / 2)
    else:
        cuts = [(a[3] + b[1]) / 2 for a, b in zip(boxes, boxes[1:])]
    if any(e.bbox[1] < y - 1 and e.bbox[3] > y + 1 for y in cuts for e in els):
        return None
    groups: list[list[Element]] = [[] for _ in range(len(cuts) + 1)]
    for e in els:
        cy = (e.bbox[1] + e.bbox[3]) / 2
        groups[sum(1 for y in cuts if cy > y)].append(e)
    groups = [g for g in groups if g]
    return groups if len(groups) > 1 else None


def xy_cut(els: list[Element], depth: int = 0) -> dict:
    """{"rows": [...]} | {"cols": [...]} | {"leaf": [elements]} — rows first, the way a
    page is read; a leaf is one column of elements top to bottom."""
    if len(els) <= 1 or depth > 12:
        return {"leaf": reading_order(els)}
    bands = _panel_bands(els)
    if bands:
        return {"rows": [xy_cut(g, depth + 1) for g in bands]}
    grid = _grid_cols(els)
    if grid:
        return {"cols": [xy_cut(c, depth + 1) for c in grid]}
    # Cut along the widest white space, rows or columns — the way the page was designed
    # (a photo with its bullet column under it stays one column). A clean cut first; then
    # one that lets a picture's edge overlap its neighbour slightly.
    for slack in (0.0, CUT_SLACK):
        rows = _spans(els, 1, ROW_GAP, slack)
        cols = _spans(els, 0, COL_GAP, slack)
        if len(rows) > 1 and (len(cols) <= 1 or _widest(rows, 1) >= _widest(cols, 0)):
            groups = _grid_rows(rows)
            if len(groups) == 1:                      # the whole region is one grid
                grid = _grid_cols(groups[0], rows)
                if grid:
                    return {"cols": [xy_cut(c, depth + 1) for c in grid]}
                groups = rows
            return {"rows": [xy_cut(g, depth + 1) for g in groups]}
        if len(cols) > 1:
            return {"cols": [xy_cut(c, depth + 1) for c in cols]}
    # a region no cut divides: top to bottom, a value read with the label stacked under it
    return {"leaf": reading_order(els)}


def words_in_order(pieces: list, blocks: list[tuple]) -> list:
    """The positioned words laid over a picture (pages.Piece) in the order the drawing reads:
    each of the page's text blocks set on it (`blocks`: a box's label, a laurel's lines) whole,
    its words as the PDF writes them, and the blocks round a cycle or wheel as _ring reads them,
    else in the order xy_cut reads regions — along the widest white space first, so a framework's
    columns read one after another, each from its name down its boxes, and a grid of awards each
    award whole — never row by row across the whole picture, which runs the columns' words into
    each other. A word in no block is a block of its own. A chart's words stay row by row."""
    def mid(q) -> tuple[float, float]:
        return (q.x0 + q.x1) / 2, q.baseline - 0.3 * q.size
    own: dict[int, list] = {}
    for q in pieces:
        x, y = mid(q)
        hit = [k for k, b in enumerate(blocks) if b[0] - 1 <= x <= b[2] + 1 and b[1] - 1 <= y <= b[3] + 1]
        k = min(hit, key=lambda k: (blocks[k][2] - blocks[k][0]) * (blocks[k][3] - blocks[k][1])) if hit else None
        own.setdefault(k if k is not None else -1 - len(own), []).append(q)
    # a chart's words (more than half its blocks a figure or a period: values over an axis) read
    # row by row, as before: its values line up with its periods row by row
    def figure(qs) -> bool:
        return all(_period_word(w) or (has_digit(w) and len(w) <= 6) for q in qs for w in q.text.split())
    if 2 * sum(1 for qs in own.values() if figure(qs)) > len(own):
        return sorted(pieces, key=lambda q: (round(q.baseline / 4), q.x0))
    items = []
    for k, qs in own.items():
        x0, y0 = min(q.x0 for q in qs), min(q.baseline - q.size for q in qs)
        x1, y1 = max(q.x1 for q in qs), max(q.baseline + 0.25 * q.size for q in qs)
        items.append(Element(str(k), "text", (x0, y0, x1, y1), size=median(q.size for q in qs)))
    rank = {e.id: i for i, e in enumerate(_ring(items) or _flat(xy_cut(items)))}
    # (a block's words as the PDF writes them: two labels set as one text object side by side
    # read one after the other, never line by line across both)
    return [q for k in sorted(own, key=lambda k: rank[str(k)]) for q in own[k]]


RING_SPREAD = 1.5        # a ring's labels lie about one distance from its middle: the farthest at most this much farther than the nearest


def _ring(items: list[Element]) -> list[Element] | None:
    """Blocks set round a middle (a cycle, a wheel: words_in_order) in the order the drawing goes
    round: a heading set over all of them first, then a hub at the middle, then the ring clockwise
    from the block the page reads first (the top one, the left of two level ones). A ring is four
    blocks or more, each about one distance from their middle (within RING_SPREAD), all the way
    round it (no gap of half a turn), never three level with each other or in one column (rows
    and columns of a grid, which xy_cut reads). None when the blocks are no ring."""
    rest = sorted(items, key=lambda e: (e.bbox[1], e.bbox[0]))
    heads = []
    while len(rest) > 4 and all(rest[0].bbox[3] <= e.bbox[1] for e in rest[1:]):
        heads.append(rest.pop(0))
    # (a ring's own top block is set over the others too: when the blocks under the heading make
    # no ring, the top block is the ring's)
    return (_round(heads, rest) if heads else None) or _round([], items)


def _round(heads: list[Element], rest: list[Element]) -> list[Element] | None:
    """`heads`, then `rest` read round as _ring reads a ring, or None when `rest` is none."""
    if len(rest) < 4:
        return None

    def mid(e):
        return (e.bbox[0] + e.bbox[2]) / 2, (e.bbox[1] + e.bbox[3]) / 2
    cx = sum(mid(e)[0] for e in rest) / len(rest)
    cy = sum(mid(e)[1] for e in rest) / len(rest)
    r = {e.id: math.hypot(mid(e)[0] - cx, mid(e)[1] - cy) for e in rest}
    near = min(rest, key=lambda e: r[e.id])
    hub = [near] if r[near.id] <= 0.5 * sorted(r.values())[len(r) // 2] else []
    ring = [e for e in rest if e not in hub]
    if len(ring) < 4 or max(r[e.id] for e in ring) > RING_SPREAD * min(r[e.id] for e in ring):
        return None
    for axis in (0, 1):
        for e in ring:
            h = (e.bbox[3] - e.bbox[1]) if axis == 0 else (e.bbox[2] - e.bbox[0])
            if sum(1 for f in ring if abs(mid(f)[1 - axis] - mid(e)[1 - axis]) <= 0.5 * h) >= 3:
                return None
    # clockwise on the page (y runs down): the angle from the top, turning right
    ang = {e.id: math.atan2(mid(e)[0] - cx, -(mid(e)[1] - cy)) % (2 * math.pi) for e in ring}
    turn = sorted(ring, key=lambda e: ang[e.id])
    gaps = [(ang[b.id] - ang[a.id]) % (2 * math.pi) for a, b in zip(turn, turn[1:] + turn[:1])]
    if max(gaps) >= math.pi:
        return None
    first = min(ring, key=lambda e: (round(e.bbox[1] / max(1.0, 0.5 * (e.bbox[3] - e.bbox[1]))), e.bbox[0]))
    k = turn.index(first)
    return heads + hub + turn[k:] + turn[:k]


def _overlaps(a: tuple, b: tuple) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > 1 and min(a[3], b[3]) - max(a[1], b[1]) > 1


def _flat(node: dict) -> list[Element]:
    if "leaf" in node:
        return node["leaf"]
    return [e for k in node.get("rows") or node.get("cols") for e in _flat(k)]


# ------------------------------------------------------------------ sections


def _reading(p: Element) -> tuple:
    """Where a picture reads on the page: from its own title when it has one, in rows."""
    top = p.meta["title"].bbox[1] if p.meta.get("title") is not None else p.bbox[1]
    return (round(top / 6), p.bbox[0])          # the 6pt rows layout._order reads the page in


def _span(p: Element) -> tuple[float, float]:
    """A picture's extent top to bottom: from its own title, when it has one, to its bottom."""
    top = p.meta["title"].bbox[1] if p.meta.get("title") is not None else p.bbox[1]
    return min(top, p.bbox[1]), p.bbox[3]


def _level(a: Element, b: Element) -> bool:
    """Two pictures stand level: they overlap top to bottom over at least half of the shorter."""
    (a0, a1), (b0, b1) = _span(a), _span(b)
    return min(a1, b1) - max(a0, b0) >= 0.5 * min(a1 - a0, b1 - b0)


def _rows(pics: list[Element]) -> list[list[Element]]:
    """Pictures in rows, top to bottom, each row left to right. A row is the pictures that stand
    level with each other, every two of them (_level). Their tops may differ by more than a line:
    a row of titled product shots whose titles are set a few points apart ("Personal Care" over a
    tall pack, "Foods" over a lower one) is still one row. A tall picture beside two rows of small
    ones stands level with neither row as a whole: it joins the first, and the second follows."""
    rows: list[list[Element]] = []
    for p in sorted(pics, key=lambda p: (_span(p)[0], p.bbox[0])):
        if rows and all(_level(p, q) for q in rows[-1]):
            rows[-1].append(p)
        else:
            rows.append([p])
    return [sorted(r, key=lambda p: p.bbox[0]) for r in rows]


def _in_rows(pics: list[Element]) -> list[Element]:
    """Pictures read row by row (_rows), each row left to right."""
    return [p for r in _rows(pics) for p in r]


def _pictures_in_order(cols: list[list[Element]]) -> list[Element]:
    """The pictures of columns set side by side (the page cut down its gutters), in reading order.
    When the columns' rows line up — as many rows in each, the k-th row of each level with the
    k-th of the others (a grid of photos, a row of charts) — they read across, row by row. When
    they don't (a column of stacked strips beside a column of photos and banners), each column is
    read top to bottom before the next: reading across would interleave two separate columns."""
    cols = [[p for p in c if p.kind == "picture"] for c in cols]
    cols = [c for c in cols if c]
    every = [p for c in cols for p in c]
    if len(cols) < 2:
        return _in_rows(every)
    rows = [_rows(c) for c in cols]
    grid = len({len(r) for r in rows}) == 1 and all(
        _level(rows[0][k][0], r[k][0]) for k in range(len(rows[0])) for r in rows[1:])
    return _in_rows(every) if grid else [p for r in rows for row in r for p in row]


def _charted(p: Element) -> bool:
    """A chart, map or figure with its own title (or its own caption): never merged with other pictures."""
    return p.meta.get("title") is not None or bool(p.meta.get("labels")) or bool(p.meta.get("caption"))


class _Builder:
    def __init__(self, els: list[Element]):
        self.body = _body_size(els)
        self.extra: list[Element] = []          # picture groups made here

    def group(self, pics: list[Element]) -> str:
        """Several pictures set together (a logo beside a product strip): one picture."""
        if len(pics) == 1:
            return pics[0].id
        box = (min(p.bbox[0] for p in pics), min(p.bbox[1] for p in pics),
               max(p.bbox[2] for p in pics), max(p.bbox[3] for p in pics))
        labels = [lb for p in pics for lb in p.meta.get("labels") or []]      # the words set on them
        g = Element(f"g{len(self.extra) + 1}", "picture", box, meta={"labels": labels} if labels else {})
        g.meta["members"] = [p.id for p in pics]           # (ai_layout.checked maps the group back to them)
        caps = [c for p in pics for c in p.meta.get("caption") or []]          # (shown under the group)
        if caps:
            g.meta["caption"] = caps
        self.extra.append(g)
        return g.id

    def runs(self, els: list[Element]) -> list[list[Element]]:
        """Lines of one paragraph come out of many PDFs as one block per line: blocks of the
        same size that follow on directly (no gap, overlapping across) are one run."""
        out: list[list[Element]] = []
        for e in els:
            prev = out[-1][-1] if out else None
            # (a line kept as a crop of the page is never run on into text set as text: its
            # words and the text's would read as one sentence, the text's number inside it)
            if (prev is not None and e.kind == "text" and prev.kind == "text" and not is_bullet(e)
                    and e.safe == prev.safe and abs(e.size - prev.size) < 0.6 and -prev.size <= e.bbox[1] - prev.bbox[3] < max(4.0, prev.size * 0.9)
                    and min(e.bbox[2], prev.bbox[2]) - max(e.bbox[0], prev.bbox[0]) > 0):
                out[-1].append(e)
            else:
                out.append([e])
        return out

    def run_level(self, run: list[Element]) -> int | None:
        if len(run) > 2:
            return None
        if len(run) == 2 and run[0].size < self.body * 1.3:
            return None
        lv = [heading_level(e, self.body) for e in run]
        return lv[0] if lv[0] is not None and all(v == lv[0] for v in lv) else None

    # one column, top to bottom
    def flow(self, els: list[Element]) -> list[dict]:
        out: list[dict] = []
        rs = self.runs(els)
        i = 0
        while i < len(rs):
            run = rs[i]
            e = run[0]
            if e.kind == "picture":
                pics = [e]
                while i + 1 < len(rs) and rs[i + 1][0].kind == "picture" and rs[i + 1][0].bbox[1] < e.bbox[3]:
                    i += 1
                    pics.append(rs[i][0])
                cap = []
                nxt = rs[i + 1] if i + 1 < len(rs) else None
                bottom = max(p.bbox[3] for p in pics)
                if (nxt is not None and nxt[0].kind == "text" and self.run_level(nxt) is None
                        and sum(_words(x) for x in nxt) <= 40 and nxt[0].size <= self.body * 1.05
                        and nxt[0].bbox[1] - bottom <= CAPTION_GAP):
                    cap = [x.id for x in nxt]
                    i += 1
                if sum(1 for p in pics if _charted(p)) >= 2:          # charts: each its own figure
                    out.extend({"type": "picture", "picture": p.id, "caption": []} for p in pics[:-1])
                    pics = pics[-1:]
                out.append({"type": "picture", "picture": self.group(pics), "caption": cap})
            elif is_bullet(e):
                items = [[x.id for x in run]]
                while i + 1 < len(rs) and rs[i + 1][0].kind == "text" and is_bullet(rs[i + 1][0]):
                    i += 1
                    items.append([x.id for x in rs[i]])
                out.append({"type": "list", "items": items})
            else:
                lvl = self.run_level(run)
                if lvl:
                    out.append({"type": "heading", "level": lvl, "ids": [x.id for x in run]})
                else:
                    out.append({"type": "paragraph", "ids": [x.id for x in run]})
            i += 1
        return out

    def node(self, n: dict) -> list[dict]:
        if "leaf" in n:
            return self.flow(n["leaf"])
        if "rows" in n:
            out: list[dict] = []
            for k in n["rows"]:
                secs = self.node(k)
                # a row of labels over a row of untitled cards, one each: the cards' titles
                if (out and secs and out[-1]["type"] == "chips" and secs[0]["type"] == "cards"
                        and len(out[-1]["items"]) == len(secs[0]["cards"])
                        and not any(c["title"] for c in secs[0]["cards"])):
                    for c, it in zip(secs[0]["cards"], out.pop()["items"]):
                        c["title"] = it
                out.extend(secs)
            return out
        cols = [_flat(c) for c in n["cols"]]
        return self.columns(cols, n["cols"])

    def columns(self, cols: list[list[Element]], nodes: list[dict]) -> list[dict]:
        texts = [[e for e in c if e.kind == "text"] for c in cols]
        pics = [[e for e in c if e.kind == "picture"] for c in cols]
        # pictures only, side by side: one picture (they were designed as a set) — unless two or
        # more are charts or titled figures, each its own (elements._titles_over)
        if not any(texts):
            allp = _pictures_in_order(pics)
            if sum(1 for p in allp if _charted(p)) >= 2:
                return [{"type": "gallery", "items": [{"picture": p.id, "caption": []} for p in allp]}]
            return [{"type": "picture", "picture": self.group(allp), "caption": []}]
        # bullet points set in two or three columns: one list (after any title over them)
        flat = sorted((e for ts in texts for e in ts), key=lambda e: (e.bbox[1], e.bbox[0]))
        lead = []
        for e in flat:
            if is_bullet(e) or heading_level(e, self.body) is None:
                break
            lead.append(e)
        rest = [e for ts in texts for e in sorted(ts, key=lambda e: e.bbox[1]) if e not in lead]
        if not any(pics) and rest and all(is_bullet(e) for e in rest):
            out = self.flow(lead) if lead else []
            return out + [{"type": "list", "cols": len([t for t in texts if t]),
                           "items": [[x.id for x in run] for run in self.runs(rest)]}]
        # a row of short labels ("Future Tech | Consumer Centric | Inclusive")
        if not any(pics) and all(len(t) == 1 and _words(t[0]) <= 6 for t in texts):
            return [{"type": "chips", "items": [[t[0].id] for t in texts]}]
        # each column a picture with a caption: a picture row
        if all(len(ps) == 1 and sum(_words(t) for t in ts) <= 40 and not any(is_bullet(t) or t.meta.get("bg") for t in ts)
               for ps, ts in zip(pics, texts)):
            items = []
            for ps, ts in zip(pics, texts):
                items.append({"picture": ps[0].id, "caption": [t.id for t in sorted(ts, key=lambda e: e.bbox[1])]})
            return [{"type": "gallery", "items": items}]
        # a picture beside text: the two side by side on the web too
        if len(cols) == 2:
            only_pic = [bool(ps) and not ts for ps, ts in zip(pics, texts)]
            if any(only_pic):
                k = only_pic.index(True)
                other = nodes[1 - k]
                if sum(1 for p in pics[k] if _charted(p)) >= 2:
                    # a column of charts beside the text: each chart its own figure, then the text
                    side = [{"type": "picture", "picture": p.id, "caption": []}
                            for p in sorted(pics[k], key=_reading)]
                    return side + self.node(other) if k == 0 else self.node(other) + side
                return [{"type": "media", "picture": self.group(pics[k]), "side": "left" if k == 0 else "right",
                         "body": self.node(other)}]
        # text set in columns with no titles: one text, column after column
        titled = [bool(ts) and heading_level(sorted(ts, key=lambda e: e.bbox[1])[0], self.body) is not None for ts in texts]
        avg_words = sum(sum(_words(t) for t in ts) for ts in texts) / len(cols)
        if not any(titled) and avg_words >= PROSE_COLUMN_WORDS:
            return [s for k in nodes for s in self.node(k)]
        # otherwise each column is a card: its title, its picture, its text
        cards = []
        for c in cols:
            c = reading_order(c)
            # the card's pictures as one, when they sit together (a grid of food photos)
            ps = [e for e in c if e.kind == "picture"]
            together = None
            if len(ps) > 1:
                box = (min(p.bbox[0] for p in ps), min(p.bbox[1] for p in ps), max(p.bbox[2] for p in ps), max(p.bbox[3] for p in ps))
                if not any(e.kind == "text" and _overlaps(e.bbox, box) for e in c) and sum(1 for p in ps if _charted(p)) < 2:
                    together = self.group(ps)
                    c = [e for e in c if e.kind != "picture"] + [ps[0]]
            rs = self.runs(c)
            title: list[str] = []
            pic = None
            rest: list[Element] = []
            for k, run in enumerate(rs):
                if run[0].kind == "picture" and pic is None:
                    pic = together or run[0].id
                elif k <= 1 and not title and not rest and (run[0].meta.get("bg") or (
                        (lv := self.run_level(run)) is not None and (lv <= 2 or run[0].text.isupper()))):
                    title = [x.id for x in run]
                else:
                    rest.extend(run)
            cards.append({"title": title, "body": [e.id for e in rest], "picture": pic, "flow": self.flow(rest)})
        return [{"type": "cards", "cards": cards}]


def _section_ids(sec: dict) -> list[str]:
    t = sec["type"]
    if t in ("heading", "paragraph"):
        return list(sec["ids"])
    if t in ("list", "chips"):
        return [i for it in sec["items"] for i in it]
    if t == "stats":
        return [i for it in sec["items"] for i in (it if isinstance(it, list) else it.get("ids", []))]
    if t == "cards":
        return [i for c in sec["cards"] for i in c["title"] + c["body"] + ([c["picture"]] if c["picture"] else [])
                + [j for f in c.get("flow") or [] for j in _section_ids(f)]]
    if t == "gallery":
        return [i for it in sec["items"] for i in ([it["picture"]] if it["picture"] else []) + it["caption"]]
    if t == "picture":
        return [sec["picture"], *sec["caption"]]
    if t == "media":
        # (in the order the web page gives them: the column on the left first)
        body = [i for b in sec["body"] for i in _section_ids(b)]
        return [sec["picture"]] + body if sec.get("side") == "left" else body + [sec["picture"]]
    return []


def _without(sec: dict, drop: set[str]) -> dict | None:
    """A section with the given ids taken out; None when nothing of it is left."""
    t = sec["type"]
    s = dict(sec)
    if t in ("heading", "paragraph"):
        s["ids"] = [i for i in sec["ids"] if i not in drop]
        return s if s["ids"] else None
    if t in ("list", "chips"):
        s["items"] = [x for x in ([i for i in it if i not in drop] for it in sec["items"]) if x]
        return s if s["items"] else None
    if t == "stats":
        s["items"] = [x for x in ([i for i in (it if isinstance(it, list) else it.get("ids", [])) if i not in drop]
                                  for it in sec["items"]) if x]
        return s if s["items"] else None
    if t == "cards":
        cards = []
        for c in sec["cards"]:
            c = {**c, "title": [i for i in c["title"] if i not in drop], "body": [i for i in c["body"] if i not in drop],
                 "picture": None if c["picture"] in drop else c["picture"]}
            if "flow" in c:
                c["flow"] = [x for x in (_without(f, drop) for f in c["flow"]) if x]
            if c["title"] or c["body"] or c["picture"] or c.get("flow"):
                cards.append(c)
        s["cards"] = cards
        return s if cards else None
    if t == "gallery":
        items = []
        for it in sec["items"]:
            it = {"picture": None if it["picture"] in drop else it["picture"], "caption": [i for i in it["caption"] if i not in drop]}
            if it["picture"] or it["caption"]:
                items.append(it)
        s["items"] = items
        return s if items else None
    if t == "picture":
        if sec["picture"] in drop:
            return {"type": "paragraph", "ids": [i for i in sec["caption"] if i not in drop]} if any(i not in drop for i in sec["caption"]) else None
        s["caption"] = [i for i in sec["caption"] if i not in drop]
        return s
    if t == "media":
        body = [x for x in (_without(b, drop) for b in sec["body"]) if x]
        if sec["picture"] in drop:
            return {"type": "paragraph", "ids": [i for b in body for i in _section_ids(b)]} if body else None
        s["body"] = body
        # (its picture stays when all its text went elsewhere: a picture is never dropped)
        return s if body else {"type": "picture", "picture": sec["picture"], "caption": []}
    return s


def tile_cards(secs: list[dict], els: list[Element]) -> list[dict]:
    """The PDF's coloured tiles (elements._mark_tiles: a title on a coloured fill, its
    explanation under it, side by side) as one row of text cards, one card a tile: its title, its
    text and its icon together, each card accented with its own tile's colour. Whatever the
    layout (built-in or AI) made of them — a strip of labels, a picture row, cards that put one
    tile's title with another's text — gives way to this, at the place the first tile stood.
    Nothing is dropped: every id of a tile is placed in its card."""
    tiles: dict[int, dict] = {}
    for e in els:
        t = e.meta.get("tile")
        if not t:
            continue
        k, colour, role = t
        card = tiles.setdefault(k, {"title": [], "body": [], "picture": None, "accent": colour, "_x": e.bbox[0]})
        if role == "title":
            card["title"].append(e.id)
        elif role == "picture" and card["picture"] is None:
            card["picture"] = e.id
        elif role == "body":
            card["body"].append(e.id)
    if len(tiles) < 2:
        return secs
    by_id = {e.id: e for e in els}
    cards = []
    # tiles in rows, left to right: titles of one row start within a title's height of each other
    heights = sorted(by_id[t["title"][0]].bbox[3] - by_id[t["title"][0]].bbox[1] for t in tiles.values() if t["title"])
    row_h = max(1.0, heights[len(heights) // 2]) if heights else 1.0
    for k in sorted(tiles, key=lambda k: (round(by_id[tiles[k]["title"][0]].bbox[1] / row_h) if tiles[k]["title"] else 0, tiles[k]["_x"])):
        c = tiles[k]
        c["body"].sort(key=lambda i: (by_id[i].bbox[1], by_id[i].bbox[0]))
        c.pop("_x")
        cards.append(c)
    ids = {i for c in cards for i in c["title"] + c["body"] + ([c["picture"]] if c["picture"] else [])}
    out: list[dict] = []
    placed = False
    for sec in secs:
        hit = bool(ids & set(_section_ids(sec)))
        rest = _without(sec, ids) if hit else sec
        if hit and not placed:
            out.append({"type": "cards", "cards": cards})
            placed = True
        if rest:
            out.append(rest)
    if not placed:
        out.append({"type": "cards", "cards": cards})
    return out


PANEL_MATCH = 0.2        # boxes of one row start within, and are as tall as each other within, this share of their height


def panel_cards(secs: list[dict], els: list[Element]) -> list[dict]:
    """Boxes set side by side in one row (coloured panels of the same height, each holding its
    own heading and points: "Innovation" with its three brands beside "Portfolio Fortification"
    with its six) as one row of cards, one card a box: the box's first line its title (when it
    reads as one, not a bullet), everything else in it its text in reading order (column by
    column inside the box), its picture (an icon) with it. Whatever the layout made of them —
    one list across both boxes, the titles as a row of labels — gives way to this, at the place
    the first box stood. Nothing is dropped."""
    by_box: dict[tuple, list[Element]] = {}
    for e in els:
        if e.kind == "text" and e.meta.get("panel_box") and not e.meta.get("tile") and e.meta.get("band") is None:
            by_box.setdefault(tuple(e.meta["panel_box"]), []).append(e)
    # (a panel holding one text block is a box of the row too: elements._panels only takes it for
    # a panel when it is large — a tile of the row, never a label's bar; panels drawn into each
    # other — circles of one drawing — are no row of boxes)
    def into(a, b) -> bool:
        return _overlaps(a, b) and not (a[0] >= b[0] - 1 and a[1] >= b[1] - 1 and a[2] <= b[2] + 1 and a[3] <= b[3] + 1) \
            and not (b[0] >= a[0] - 1 and b[1] >= a[1] - 1 and b[2] <= a[2] + 1 and b[3] <= a[3] + 1)
    boxes = [b for b, ms in by_box.items() if len(ms) >= 2 or not any(into(b, c) for c in by_box if c != b)]
    done: set[tuple] = set()
    out = secs
    for b in sorted(boxes, key=lambda b: (b[1], b[0])):
        if b in done:
            continue
        h = b[3] - b[1]
        row = sorted((c for c in boxes if c not in done and abs(c[1] - b[1]) <= PANEL_MATCH * h
                      and abs((c[3] - c[1]) - h) <= PANEL_MATCH * h), key=lambda c: c[0])
        # side by side: no two of them overlap across
        if len(row) < 2 or any(min(a[2], c[2]) - max(a[0], c[0]) > 0 for a, c in zip(row, row[1:])):
            continue
        done.update(row)
        # a box of the row shown as a picture of itself (its words in the artwork) keeps its place
        # in the row, as a card holding that picture
        inside = lambda e, box: box[0] - 2 <= (e.bbox[0] + e.bbox[2]) / 2 <= box[2] + 2 and box[1] - 2 <= (e.bbox[1] + e.bbox[3]) / 2 <= box[3] + 2
        lone = [e for e in els if e.kind == "picture" and not e.meta.get("tile") and not any(inside(e, c) for c in row)
                and abs(e.bbox[1] - b[1]) <= PANEL_MATCH * h and abs((e.bbox[3] - e.bbox[1]) - h) <= PANEL_MATCH * h
                and not any(min(e.bbox[2], c[2]) - max(e.bbox[0], c[0]) > 0 for c in row)]
        cards = []
        for box in sorted(row + [tuple(e.bbox) for e in lone], key=lambda c: c[0]):
            pic_only = next((e for e in lone if tuple(e.bbox) == box), None)
            if pic_only is not None:
                cards.append({"title": [], "body": [], "picture": pic_only.id})
                continue
            ms = by_box[box]
            pics = [e for e in els if e.kind == "picture" and not e.meta.get("tile") and inside(e, box)]
            first = min(ms, key=lambda e: (e.bbox[1], e.bbox[0]))
            title = [first.id] if not is_bullet(first) and title_like([first]) and _words(first) <= TITLE_MAX_WORDS else []
            rest = [e for e in ms if e.id not in title]
            body = [e.id for col in _spans(rest, 0, COL_GAP) for e in sorted(col, key=lambda e: (e.bbox[1], e.bbox[0]))]
            cards.append({"title": title, "body": body, "picture": pics[0].id if pics else None})
        ids = {i for c in cards for i in c["title"] + c["body"] + ([c["picture"]] if c["picture"] else [])}
        new: list[dict] = []
        placed = False
        for sec in out:
            hit = bool(ids & set(_section_ids(sec)))
            rest_sec = _without(sec, ids) if hit else sec
            if hit and not placed:
                new.append({"type": "cards", "cards": cards})
                placed = True
            if rest_sec:
                new.append(rest_sec)
        if not placed:
            new.append({"type": "cards", "cards": cards})
        out = new
    return out


def box_units(secs: list[dict], els: list[Element]) -> list[dict]:
    """A box the PDF draws round some of its text (elements: meta["in_box"], a framed or filled box
    holding two texts or more, set one under another) is one unit: when the layout scattered its texts among other units
    (a bullet box's points set beside the logos of the next column, a panel's lines dealt out
    row by row with the panel beside it), they are gathered into one card — its first line its
    title when it reads as one, the rest in the page's reading order — set where its first text
    stood. Texts already placed as one unit (a tile, a diagram's group, a row of panels) are left
    as they are, and so is a box its texts already sit in alone."""
    by_box: dict[tuple, list[Element]] = {}
    for e in els:
        if e.kind == "text" and e.meta.get("in_box") and not (e.meta.get("tile") or e.meta.get("dg") or e.meta.get("band") is not None):
            by_box.setdefault(tuple(e.meta["in_box"]), []).append(e)
    order = {e.id: k for k, e in enumerate(els)}
    out = secs
    for box, ms in sorted(by_box.items(), key=lambda kv: min(order[e.id] for e in kv[1])):
        ids = {e.id for e in ms}
        # (one column of text, each block over the next: a box of points; a box holding columns
        # side by side is a panel of its own groups, left to the rules for those)
        col = sorted(ms, key=lambda e: e.bbox[1])
        if len(ids) < 2 or any(min(a.bbox[2], b.bbox[2]) <= max(a.bbox[0], b.bbox[0]) for a, b in zip(col, col[1:])):
            continue
        hits = [k for k, sec in enumerate(out) if ids & set(_section_ids(sec))]
        # (a box holding pictures keeps them with their captions as the layout set them)
        if not hits or any(e.kind == "picture" and box[0] <= (e.bbox[0] + e.bbox[2]) / 2 <= box[2]
                           and box[1] <= (e.bbox[1] + e.bbox[3]) / 2 <= box[3] for e in els):
            continue
        # scattered: its texts are dealt out to two units or more (sections, or cards of a row),
        # and a unit holding them holds another unit's words or pictures too, or a section of other
        # units comes between two of theirs
        units = [set(_section_ids(c if "type" in c else {"type": "cards", "cards": [c]}))
                 for k in hits for c in (out[k]["cards"] if out[k]["type"] == "cards" else [out[k]])]
        if sum(1 for u in units if u & ids) < 2:
            continue
        mixed = any(set(_section_ids(out[k])) - ids for k in hits)
        apart = any(k not in hits for k in range(hits[0], hits[-1] + 1))
        if not (mixed or apart):
            continue
        mine = sorted(ms, key=lambda e: order[e.id])
        first = mine[0]
        title = [first.id] if not is_bullet(first) and title_like([first]) and _words(first) <= TITLE_MAX_WORDS else []
        card = {"title": title, "body": [e.id for e in mine if e.id not in title], "picture": None}
        new: list[dict] = []
        for k, sec in enumerate(out):
            rest = _without(sec, ids) if k in hits else sec
            if k == hits[0]:
                new.append({"type": "cards", "cards": [card]})
            if rest:
                new.append(rest)
        out = new
    return out


def join_lists(secs: list[dict], els: list[Element]) -> list[dict]:
    """Bullet points one under another that a layout cut into separate one-item lists (each
    row of the page its own piece) are one list again, so their nesting shows: two lists next
    to each other join when the second starts right under the first (within two lines), in the
    same box, and not left of where the first starts."""
    by_id = {e.id: e for e in els}
    out: list[dict] = []
    for sec in secs:
        # the same inside a picture-beside-text section and inside a card
        if sec["type"] == "media":
            sec = {**sec, "body": join_lists(sec["body"], els)}
        elif sec["type"] == "cards":
            sec = {**sec, "cards": [{**c, "flow": join_lists(c["flow"], els)} if "flow" in c else c for c in sec["cards"]]}
        prev = out[-1] if out else None
        if prev is not None and prev["type"] == sec["type"] == "list" and prev.get("cols", 1) == sec.get("cols", 1) == 1:
            a, b = by_id.get(prev["items"][-1][-1]), by_id.get(sec["items"][0][0])
            first = by_id.get(prev["items"][0][0])
            if a and b and first:
                size = max(a.size, b.size, 1.0)
                same_box = (a.meta.get("panel") or (None,))[0] == (b.meta.get("panel") or (None,))[0]
                if same_box and -size <= b.bbox[1] - a.bbox[3] <= 2 * size and b.bbox[0] >= first.bbox[0] - 0.5 * size:
                    out[-1] = {**prev, "items": prev["items"] + sec["items"]}
                    continue
        out.append(sec)
    return out


def band_groups(secs: list[dict], els: list[Element]) -> list[dict]:
    """Full-width strips stacked down the page (elements._mark_bands) kept whole, in the PDF's
    order: each strip one group — its pictures left to right, each with the words set right under
    it as its caption (a strip of one picture: that picture), its other words after them. They
    take the place where the first strip's content stood; whatever the layout made of them (a
    product of one strip carried into the next strip's cards) gives way. Nothing is dropped."""
    by_band: dict[int, list[Element]] = {}
    for e in els:
        if e.meta.get("band") is not None:
            by_band.setdefault(e.meta["band"], []).append(e)
    if len(by_band) < 2:
        return secs
    groups: list[dict] = []
    for k in sorted(by_band):
        ms = by_band[k]
        pics = sorted((e for e in ms if e.kind == "picture"), key=lambda e: e.bbox[0])
        texts = [e for e in ms if e.kind == "text"]
        caps: dict[str, list[str]] = {p.id: [] for p in pics}
        rest = []
        for t in sorted(texts, key=lambda e: (e.bbox[1], e.bbox[0])):
            cx = (t.bbox[0] + t.bbox[2]) / 2
            th = t.bbox[3] - t.bbox[1]
            under = [p for p in pics if p.bbox[0] - 2 <= cx <= p.bbox[2] + 2 and p.bbox[3] - th <= t.bbox[1] <= p.bbox[3] + 2.5 * max(th, t.size)]
            if under:
                caps[min(under, key=lambda p: t.bbox[1] - p.bbox[3]).id].append(t.id)
            else:
                rest.append(t.id)
        if len(pics) == 1:
            groups.append({"type": "picture", "picture": pics[0].id, "caption": caps[pics[0].id]})
        else:
            groups.append({"type": "gallery", "items": [{"picture": p.id, "caption": caps[p.id]} for p in pics]})
        # a strip's other words keep what the layout made them (a heading stays a heading)
        heads = {i: sec.get("level", 2) for sec in secs if sec["type"] == "heading" for i in sec["ids"]}
        groups.extend({"type": "heading", "level": heads[i], "ids": [i]} if i in heads else {"type": "paragraph", "ids": [i]}
                      for i in rest)
    ids = {e.id for ms in by_band.values() for e in ms}
    out: list[dict] = []
    placed = False
    for sec in secs:
        hit = bool(ids & set(_section_ids(sec)))
        rest_sec = _without(sec, ids) if hit else sec
        if hit and not placed:
            out.extend(groups)
            placed = True
        if rest_sec:
            out.append(rest_sec)
    if not placed:
        out.extend(groups)
    return out


def pair_grid(secs: list[dict], els: list[Element]) -> list[dict]:
    """Two or more picture-and-label pairs (elements._label_pairs) are one grid, whatever a layout
    made of them: read row by row as the PDF sets them, in as many columns as the PDF's busiest
    row holds, placed where the first of them was."""
    pairs = [e for e in els if e.kind == "picture" and e.meta.get("pair")]
    if len(pairs) < 2:
        return secs
    rows: list[list[Element]] = []
    for e in sorted(pairs, key=lambda e: e.bbox[1]):
        # (one row: its top within half the row's first item's height)
        if rows and e.bbox[1] - rows[-1][0].bbox[1] <= 0.5 * (rows[-1][0].bbox[3] - rows[-1][0].bbox[1]):
            rows[-1].append(e)
        else:
            rows.append([e])
    order = [e for r in rows for e in sorted(r, key=lambda e: e.bbox[0])]
    grid = {"type": "gallery", "cols": max(len(r) for r in rows),
            "items": [{"picture": e.id, "caption": []} for e in order]}
    ids = {e.id for e in pairs}
    out: list[dict] = []
    placed = False
    for sec in secs:
        hit = bool(ids & set(_section_ids(sec)))
        rest = _without(sec, ids) if hit else sec
        if hit and not placed:
            out.append(grid)
            placed = True
        if rest:
            out.append(rest)
    if not placed:
        out.append(grid)
    return out


def diagram_cards(secs: list[dict], els: list[Element]) -> list[dict]:
    """A diagram's boxes (elements._mark_diagram: a framework's columns, a value chain's stages)
    shown as one unit wherever the layout scattered them: one card per group — its name as the
    card's title, its boxes' labels as a list in the drawing's order — set where the diagram's
    first word was placed. Only words the layout placed are moved; nothing is added."""
    marked = {e.id: e.meta["dg"] for e in els if e.meta.get("dg")}
    node = {e.id: e.meta.get("node") for e in els if e.kind == "text"}
    placed = list(dict.fromkeys(i for s in secs for i in _section_ids(s) if i in marked))
    if not placed:
        return secs
    drop = set(placed)
    # (set before the first section holding words the page reads after the diagram's first word:
    # the units the page reads before it stay before it, however the layout interleaved them)
    order = {e.id: k for k, e in enumerate(els)}
    first = min(order.get(i, len(els)) for i in placed)
    out: list[dict] = []
    for s in secs:
        rest = _without(s, drop)
        if rest is not None:
            out.append(rest)
    at = next((k for k, s in enumerate(out) if any(order.get(i, -1) > first for i in _section_ids(s))), None)
    groups: dict[int, dict[str, list]] = {}
    for i in placed:
        g, role, k = marked[i]
        groups.setdefault(g, {"head": [], "item": [], "pic": []})[role].append((k, i))
    cards = []
    for g in sorted(groups):
        head = [i for _k, i in sorted(groups[g]["head"])]
        items = [i for _k, i in sorted(groups[g]["item"])]
        pics = [i for _k, i in sorted(groups[g]["pic"])]
        # (a name bar drawn as a picture, its words on it, heads the card as its picture)
        card = {"title": head, "body": [], "picture": pics[0] if pics else None}
        if items:
            # one item a box (a box's title and its note together), each at one level: the boxes
            # stand side by side in the drawing, not indented under each other
            rows: list[list[str]] = []
            for i in items:
                n = node.get(i)
                if rows and n is not None and node.get(rows[-1][-1]) == n:
                    rows[-1].append(i)
                else:
                    rows.append([i])
            card["flow"] = [{"type": "list", "items": rows, "flat": True}]
        cards.append(card)
    out.insert(at if at is not None else len(out), {"type": "cards", "cards": cards})
    return out


def node_cards(secs: list[dict], els: list[Element]) -> list[dict]:
    """A box's label is its own unit (elements._join_node_labels): a card whose title is one box's
    label never carries in its body the label of another box set as large as that title (a peer
    box, not the title's explanation) — that label becomes its own card, right after it, as the
    two boxes stand in the PDF."""
    node = {e.id: e.meta.get("node") for e in els if e.kind == "text"}
    by_id = {e.id: e for e in els}
    out = []
    for s in secs:
        if s["type"] != "cards":
            out.append(s)
            continue
        cards = []
        for c in s["cards"]:
            own = {node.get(i) for i in c["title"]} - {None}
            if len(own) != 1 or "flow" in c or not all(i in by_id for i in c["title"]):
                cards.append(c)
                continue
            size = max(by_id[i].size for i in c["title"])
            other: dict = {}
            for i in c["body"]:
                n = node.get(i)
                if n is not None and n not in own and by_id[i].size >= size - 0.5:
                    other.setdefault(n, []).append(i)
            if not other:
                cards.append(c)
                continue
            moved = {i for ids in other.values() for i in ids}
            cards.append({**c, "body": [i for i in c["body"] if i not in moved]})
            for ids in other.values():
                head = title_like([by_id[i] for i in ids])
                cards.append({"title": ids if head else [], "body": [] if head else ids, "picture": None})
        out.append({**s, "cards": cards})
    return out


def structure(secs: list[dict], els: list[Element]) -> list[dict]:
    """The page's own groups, whichever layout arranged it: tiles, stacked strips and
    side-by-side boxes as groups, pictures with their labels as one grid, a box's text kept
    together, a list cut into pieces joined again, and a diagram's boxes as one unit, group by
    group."""
    return diagram_cards(node_cards(join_lists(box_units(pair_grid(panel_cards(band_groups(tile_cards(secs, els), els), els), els), els), els), els), els)


def auto_layout(elements: list[Element], band: tuple[float, float] | None = None) -> tuple[list[dict], list[Element]]:
    """(sections, elements to render with). The page's furniture (its page number), stray marks
    and anything in the page's running header/footer band are left out; everything else is
    placed — a short value or label ("30", "3X") is the page's text like any other."""
    keep = []
    for e in elements:
        if stray(e):
            continue
        if band and (e.bbox[3] <= band[0] + 0.5 or e.bbox[1] >= band[1] - 0.5):
            continue
        keep.append(e)
    b = _Builder(keep)
    sections = b.node(xy_cut(keep)) if keep else []
    return structure(sections, keep), elements + b.extra

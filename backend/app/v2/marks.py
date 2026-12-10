"""Direction marks: an arrow or a triangle printed by a number says which way it moved.

    find(page, pg, words)   the marks on one page: [{"id", "bbox", "points": "up" | "down"}], from the
                            page's small filled shapes (a red ▼ drawn as a path) and its direction
                            glyphs (a "▲" typed in the text), each set on the line of a number
    signs(doc, pages)       after assembly: each figure printed right by a down mark is a fall (its
                            value negative, as "(22.05)" is); one by an up mark stays a rise. Each
                            figure so read records the mark (`direction`, `mark`, and `mark_drawn`:
                            its colour, when the mark is a drawn shape rather than a typed glyph)

Which way a mark points is read from its own ink, never from its colour or a name: the mark is
drawn alone (the page cut to its box, only the pixels of its own colour kept) and its rows measured.
A pointing mark has one flat end (the base of a triangle, the end of an arrow's shaft: as wide at its
very edge as just inside) and one tip (narrowing to a point: much narrower at its edge than just
inside). The tip at the bottom points down; at the top, up. A circle, a pin, a diamond, a box or a
sideways triangle has no such pair of ends and says nothing.
"""

from __future__ import annotations

from typing import Any

MARK_PX = 48.0          # a mark is drawn about this many pixels tall to be measured
ZOOM_MIN, ZOOM_MAX = 2.0, 24.0
INK_NEAR = 120          # a pixel within this summed RGB distance (of 765) of the mark's own colour is its ink
END_BAND = 0.12         # a mark's ends are compared with its row this share of its height in
FLAT = 0.8              # a flat end is at least this share as wide at its edge as that far in
TIP = 0.3               # and at most this share of the mark's widest row
MIN_ROWS = 8            # a mark drawn this few pixel rows tall or fewer is too small to read
MARK_PATHS = 4          # a drawn mark is a shape of at most this many paths
MARK_SIZE = (0.4, 1.5)  # its height, as a share of the height of the number it sits by
WORD_MARK_SIZE = (0.4, 2.0)  # (and of the line of words it ends: an arrow after a driver's name stands taller)
MARK_GAP = 1.0          # at most this many of the number's heights from it, along its line
LINE_SHARE = 0.5        # and on its line: sharing at least this share of the smaller height
SIGNED_KINDS = ("number", "percent", "bps")
MARKER_SET = 3          # like shapes (one fill, one size) drawn this many times on a page, some pointing nowhere: a plot's markers


def _hex_rgb(colour: Any) -> tuple[int, int, int] | None:
    if isinstance(colour, int):
        return (colour >> 16) & 0xFF, (colour >> 8) & 0xFF, colour & 0xFF
    s = str(colour or "").lstrip("#")
    if len(s) != 6:
        return None
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return None


def pointing(rows: list[list[bool]]) -> str | None:
    """"up", "down" or None for a mark's ink (rows of pixels, True where its ink is). An end is a tip
    when its edge row is a point (at most TIP of the widest row) that widens steadily inward (the row
    END_BAND of the height in at least twice as wide: a triangle's apex, an arrow's head); it is flat
    when its edge row is as wide as the row that far in (FLAT of it: a triangle's base, an arrow's
    shaft). One tip and one flat end: the tip says which way it points."""
    rows = [r for r in rows if any(r)]
    if len(rows) < MIN_ROWS:
        return None
    widths = [float(sum(r)) for r in rows]
    widest = max(widths)
    if widest < 3:
        return None
    k = max(2, round(END_BAND * len(rows)))
    if 2 * k > len(rows):
        return None

    def tip(edge: float, inner: float) -> bool:
        return edge <= TIP * widest and inner >= 2 * edge

    def flat(edge: float, inner: float) -> bool:
        return edge > 0 and edge >= FLAT * inner
    top, top_in, bot, bot_in = widths[0], widths[k], widths[-1], widths[-1 - k]
    up_tip, down_tip = tip(top, top_in), tip(bot, bot_in)
    if flat(top, top_in) and down_tip and not up_tip:
        return "down"
    if flat(bot, bot_in) and up_tip and not down_tip:
        return "up"
    return None


def _ink(page, box, colour) -> list[list[bool]] | None:
    """The pixels of `box` (as the page is shown) within INK_NEAR of `colour`, rows top to bottom."""
    import pymupdf
    rgb = _hex_rgb(colour)
    if rgb is None:
        return None
    r = pymupdf.Rect(box)
    if r.is_empty or r.height <= 0 or r.width <= 0:
        return None
    zoom = min(max(MARK_PX / r.height, ZOOM_MIN), ZOOM_MAX)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=r, alpha=False, colorspace=pymupdf.csRGB)
    w, h, n, s = pix.width, pix.height, pix.n, pix.samples
    out = []
    for y in range(h):
        row = []
        base = y * pix.stride
        for x in range(w):
            o = base + x * n
            row.append(abs(s[o] - rgb[0]) + abs(s[o + 1] - rgb[1]) + abs(s[o + 2] - rgb[2]) <= INK_NEAR)
        out.append(row)
    return out


def _same_line(a, b) -> bool:
    lo, hi = max(a[1], b[1]), min(a[3], b[3])
    return hi - lo >= LINE_SHARE * min(a[3] - a[1], b[3] - b[1])


def _gap(a, b) -> float:
    return max(0.0, b[0] - a[2], a[0] - b[2])


def _beside(a, b) -> bool:
    """Neither box holds the other's centre: a mark set by a number, not a tag or a box holding it."""
    def holds(x, y) -> bool:
        cx, cy = (y[0] + y[2]) / 2, (y[1] + y[3]) / 2
        return x[0] <= cx <= x[2] and x[1] <= cy <= x[3]
    return not holds(a, b) and not holds(b, a)


def _stacked(box, w) -> bool:
    """A mark set right over or under a number, in its column: sharing at least half the mark's width,
    no further from it than the number's height."""
    share = min(box[2], w[2]) - max(box[0], w[0])
    dy = max(box[1] - w[3], w[1] - box[3])
    return share >= (box[2] - box[0]) / 2 and 0 <= dy <= w[3] - w[1]


def _sized(box, w) -> bool:
    h, wh = box[3] - box[1], w[3] - w[1]
    return wh > 0 and WORD_MARK_SIZE[0] * wh <= h <= WORD_MARK_SIZE[1] * wh


def _by_number(box, numbers: list) -> bool:
    """A mark of this box sits by a number (a word with a digit), at its size: on its line, close
    beside it, or set right over or under it."""
    for w in numbers:
        wh = w[3] - w[1]
        if not (MARK_SIZE[0] * wh <= box[3] - box[1] <= MARK_SIZE[1] * wh or _stacked(box, w)):
            continue
        if _same_line(box, w) and _gap(box, w) <= MARK_GAP * wh and _beside(box, w):
            return True
        if _stacked(box, w) and box[3] - box[1] <= MARK_SIZE[1] * wh:
            return True
    return False


def _by_words(box, words: list) -> bool:
    """A mark set at the end of a line of words, on that line, at its size (an arrow after a driver's
    name: "S. Acid Price ↑")."""
    return any(_sized(box, w) and _same_line(box, w) and _gap(box, w) <= 2 * MARK_GAP * (w[3] - w[1])
               and _beside(box, w) for w in words)


def find(page, pg: dict, words: list) -> list[dict]:
    """The direction marks on one page (`page` the PyMuPDF page, `pg` its pieces, `words` its
    text-layer words): its small filled shapes and its direction glyphs set beside a number."""
    from app.extraction.pdf import direction_mark
    numbers = [tuple(w.bbox) for w in words if any(ch.isdigit() for ch in w.text)]
    texts = [tuple(w.bbox) for w in words if any(ch.isalnum() for ch in w.text)]
    if not texts:
        return []
    out: list[dict] = []
    shapes = [d for d in pg.get("drawings") or [] if d.get("fill") and d.get("bbox") and int(d.get("paths") or 0) <= MARK_PATHS]

    def like(d) -> tuple:
        b = d["bbox"]
        return str(d["fill"]).lower(), round(2 * (b[2] - b[0])), round(2 * (b[3] - b[1]))
    sets: dict[tuple, list[dict]] = {}
    for d in shapes:
        sets.setdefault(like(d), []).append(d)
    ways: dict[str, str | None] = {}

    def way_of(d) -> str | None:
        if d["id"] not in ways:
            ink = _ink(page, d["bbox"], d["fill"])
            ways[d["id"]] = pointing(ink) if ink else None
        return ways[d["id"]]
    for d in shapes:
        box = d["bbox"]
        if not (_by_number(box, numbers) or _by_words(box, texts)):
            continue
        way = way_of(d)
        # (one of a set of like shapes some of which point nowhere — a line's markers, squares that a
        # line drawn through them can make look like a triangle — says no direction)
        same = sets[like(d)]
        if way and len(same) >= MARKER_SET and any(way_of(o) is None for o in same if o is not d):
            continue
        if way:
            out.append({"id": d["id"], "bbox": list(box), "points": way, "colour": str(d["fill"]).lower()})
    for k, w in enumerate(words):
        t = w.text.strip()
        if not t or not all(direction_mark(ch) for ch in t) or not _by_number(w.bbox, numbers):
            continue
        ink = _ink(page, w.bbox, w.style[2])
        way = pointing(ink) if ink else None
        if way:
            out.append({"id": f"p{pg['page']}-w{k + 1}", "bbox": list(w.bbox), "points": way, "glyph": t})
    return out


def signs(doc: dict, pages: list[dict], words: dict[int, list] | None = None) -> int:
    """Each figure printed right by a direction mark of its page (`pages`: the pages' pieces, each
    with its "marks") takes the mark's direction: a down mark makes it a fall (negative, as a
    bracketed amount is), an up mark keeps it a rise. A mark goes to the one number nearest it on its
    line (the one after it when two are as near), with no other word between. `words`: page ->
    the boxes of its words, for that last test. Returns the number of figures made negative."""
    figures = doc.get("figures") or {}
    by_page: dict[int, list[tuple[str, dict]]] = {}
    for fid, f in figures.items():
        src = f.get("source") or {}
        if f.get("kind") in SIGNED_KINDS and src.get("page") and src.get("bbox") and f.get("value") is not None:
            by_page.setdefault(int(src["page"]), []).append((fid, f))
    flipped = 0
    for pg in pages:
        n = pg.get("page")
        for m in pg.get("marks") or []:
            box = m["bbox"]
            best = None
            for fid, f in by_page.get(n, []):
                fb = f["source"]["bbox"]
                fh = fb[3] - fb[1]
                mh = box[3] - box[1]
                if fh <= 0:
                    continue
                stacked = _stacked(box, fb) and mh <= MARK_SIZE[1] * fh
                if not stacked and (not (MARK_SIZE[0] * fh <= mh <= MARK_SIZE[1] * fh) or not _same_line(box, fb)
                                    or not _beside(box, fb)):
                    continue
                gap = _gap(box, fb)
                if not stacked and gap > MARK_GAP * fh:
                    continue
                lo, hi = (box[2], fb[0]) if fb[0] >= box[2] else (fb[2], box[0])
                if not stacked and any(_same_line(w, box) and w[0] >= lo - 0.5 and w[2] <= hi + 0.5 and w[2] - w[0] > 0.5
                                       for w in (words or {}).get(n, [])):
                    continue                      # another word sits between them
                key = (round(gap, 1), 0 if fb[0] >= box[2] else 1)
                if best is None or key < best[0]:
                    best = (key, fid, f)
            if best is None:
                continue
            _, fid, f = best
            if f.get("mark"):
                continue                          # (one mark per number: the first found)
            f["direction"], f["mark"] = m["points"], m["id"]
            if not m.get("glyph"):
                # (a drawn mark is no text: the web page prints it as its glyph, in its colour)
                f["mark_drawn"] = m.get("colour") or True
            if m["points"] == "down" and not f.get("negative"):
                f["negative"] = True
                f["value"] = "-" + str(f["value"]).lstrip("+")
                flipped += 1
    return flipped

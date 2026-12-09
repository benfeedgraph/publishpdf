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

from app.extraction.layout import TILE_MAX_WORDS, _period_word, not_a_title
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


def _tagline_of(head: list[Element], run: list[Element]) -> bool:
    """`run` is the tagline of the heading `head` read just before it: one line set beside the
    heading (starting right of where it ends), level with it (sharing at least half the height of
    the lower of the two), in smaller type (by more than SIZE_SAME) — the second, smaller phrase
    of a slide's title bar ("Smart Consumer" | "Personalised Consumer Journey across
    Touchpoints"), as page_titles.taglines reads it. It follows the title as text, never as a
    heading of its own: two headings would make the bar's phrases two sections."""
    if len(head) != 1 or len(run) != 1 or head[0].kind != "text" or run[0].kind != "text" or run[0].lines != 1:
        return False
    a, b = head[0], run[0]
    shared = min(a.bbox[3], b.bbox[3]) - max(a.bbox[1], b.bbox[1])
    return b.bbox[0] >= a.bbox[2] and shared >= 0.5 * min(a.bbox[3] - a.bbox[1], b.bbox[3] - b.bbox[1]) \
        and (b.size or 0) < (a.size or 0) - SIZE_SAME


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
    `title_like`, or is a block of lines in two sizes, is kept as text. And headings with nothing of their own under them — nothing
    before the next heading of the same or a higher level, or before the end of their column (not
    beside a picture); a card with only a title — are the labels of a diagram, map or list when the page has
    LABELS_MIN or more of them: they stay on the page as text, not as headings. Nothing is
    dropped."""
    by_id = {e.id: e for e in els}

    def ok(ids: list[str]) -> bool:
        return title_like([by_id[i] for i in ids if i in by_id]) and all(i in by_id for i in ids)

    def sized(ids: list[str]) -> bool:
        return any(i in by_id and by_id[i].meta.get("sized") for i in ids)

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

        bare_now = [s["type"] == "heading" and bare(k) for k, s in enumerate(out)]
        # A heading with nothing of its own under it, set right under a heading of its level in
        # larger type and not on a label bar itself, is that heading's text: a bar's line of
        # explanation in smaller bold ("Platform: Inputs" over "On-demand service marketplace"),
        # never a second heading stacked on the first with neither holding anything. (Both still
        # count as headings with nothing under them: a page of LABELS_MIN such labels keeps them
        # all as text, as before — unless the first is a label bar and the line is set under the
        # bar, outside it: then the bar holds that line, as the bars beside it with their lines in
        # plain type do ("Crop Advisory & Forums" over its catalogue line), and one card's bars stay
        # alike, not two of them headings and two labels.)
        held: set[int] = set()
        for k in range(1, len(out)):
            s, prev = out[k], out[k - 1]
            if s["type"] == "heading" and prev["type"] == "heading" and s["level"] == prev["level"] and bare(k):
                e, p = by_id.get(s["ids"][0]), by_id.get(prev["ids"][0])
                if e is not None and p is not None and not e.meta.get("bg") and e.size < p.size - SIZE_SAME:
                    s["type"] = "paragraph"
                    s.pop("level", None)
                    bar = p.meta.get("bg_box") if p.meta.get("bg") else None
                    if bar and e.bbox[1] >= bar[3] - 1:
                        held.add(k - 1)
        for k, s in enumerate(out):
            if bare_now[k] and k not in held:
                empty.append(("heading", s))
        return out

    out = visit(secs)
    if len(empty) >= LABELS_MIN:
        for kind, x in empty:
            if kind == "card":
                _as_text(x)
            else:
                x["type"] = "paragraph"
                x.pop("level", None)

    # A block of lines in two sizes kept as one — a name over its smaller tagline, "Farmer" over
    # "The Central Figure", a value over its label ("8,344 cr." / "FY24 Revenue") — is a label read
    # whole, never a heading that runs the name into the line under it (elements.page_elements,
    # "sized"). Set as text last, so the page's count of labels above is as it was.
    def unsized(flow: list[dict]) -> None:
        for x in flow:
            if x["type"] == "heading" and sized(x["ids"]):
                x["type"] = "paragraph"
                x.pop("level", None)
            elif x["type"] == "cards":
                for c in x["cards"]:
                    if c["title"] and sized(c["title"]):
                        _as_text(c)
                    unsized(c.get("flow") or [])
            elif x["type"] == "media":
                unsized(x.get("body") or [])
    unsized(out)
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
    return _panels_whole(groups)


FLUSH_MIN = 3            # texts starting at one left edge (within FLUSH_PAD), at least, to be a column of their own
FLUSH_PAD = 1.5          # pt


def _flush_columns(els: list[Element]) -> list[list[Element]] | None:
    """A card's pieces set as two columns a gutter narrower than COL_GAP apart: a column of texts
    all starting at one left edge (FLUSH_MIN or more) and, beside it on the left, short pieces that
    all end before that edge (a status pill, a bar's year, "Baseline Year: 2018-19" under it).
    Returned as [what is set over both, the left column, the flush column, what is set under
    both], each part non-empty, so the card reads column by column — never the left pieces dealt
    in between the column's labels and values. Two left pieces or more, at least one of them
    text; not when every left piece sits level with a piece of the column (a label and its value
    on each row, read across), nor in a box of figures (most of its texts figures only: a
    table's columns, read row by row). None otherwise."""
    texts = [e for e in els if e.kind == "text"]
    if 2 * sum(1 for e in texts if _figure_text(e.text)) > len(texts):
        return None
    for x in sorted({round(e.bbox[0], 1) for e in texts}):
        flush = [e for e in texts if abs(e.bbox[0] - x) <= FLUSH_PAD]
        if len(flush) < FLUSH_MIN:
            continue
        top, bottom = min(e.bbox[1] for e in flush), max(e.bbox[3] for e in flush)
        head = [e for e in els if e.bbox[3] <= top + 1]
        foot = [e for e in els if e.bbox[1] >= bottom - 1 and e not in head]
        mid = [e for e in els if e not in head and e not in foot]
        left = [e for e in mid if e.bbox[0] < x - FLUSH_PAD]
        right = [e for e in mid if e.bbox[0] >= x - FLUSH_PAD]
        if len(left) < 2 or not any(e.kind == "text" for e in left) or any(e.bbox[2] > x - 1 for e in left):
            continue

        def level(a: Element) -> bool:
            cy = (a.bbox[1] + a.bbox[3]) / 2
            return any(abs(cy - (b.bbox[1] + b.bbox[3]) / 2) <= 0.25 * (a.bbox[3] - a.bbox[1]) for b in right)
        if all(level(a) for a in left):
            return None
        return [p for p in (head, left, right, foot) if p]
    return None


def _holds_cards(texts: list[Element]) -> bool:
    """Two or more coloured boxes among these texts each hold two of them or more: cards."""
    count: dict[tuple, int] = {}
    for e in texts:
        if e.meta.get("panel_box"):
            count[tuple(e.meta["panel_box"])] = count.get(tuple(e.meta["panel_box"]), 0) + 1
    return sum(1 for n in count.values() if n >= 2) >= 2


def _box_of(e: Element) -> tuple | None:
    """The coloured box a text is in, or heads (its title set over it: auto_layout)."""
    if e.kind != "text":
        return None
    b = e.meta.get("panel_box") or e.meta.get("head_of")
    return tuple(b) if b else None


def _panels_whole(groups: list[list[Element]]) -> list[list[Element]]:
    """Groups (_spans) joined so that no cut runs through a coloured box: the groups holding text
    of one box, and those between them, are one group — a box's title tab and its points, a
    card's left and right halves, stay one unit (cut apart only inside the box, once it is all
    that is left)."""
    if len(groups) < 2:
        return groups
    boxes = {_box_of(e) for g in groups for e in g} - {None}
    texts = [e for g in groups for e in g if e.kind == "text"]
    if len(boxes) == 1 and all(_box_of(e) for e in texts):
        return groups                                  # (inside the box: its own pieces)
    # ...and so for a drawn frame a column's contents are read in (elements.panel_order): a cut
    # across the page never runs through it (a left panel's points and the dark box at its foot,
    # with two framed panels stacked beside it, stay one column) — unless all is in that frame
    # (only a frame that holds all that lies in it on the page, elements.page_elements "frame_whole":
    # a chevron's box reaching over its neighbour's pictures, which its own outline doesn't hold,
    # keeps nothing together)
    whole = [e for g in groups for e in g]
    frames = {e.meta.get("panel_frame") for e in whole if e.meta.get("frame_whole")} - {None}
    inside = len(frames) == 1 and all(e.meta.get("panel_frame") for e in whole)
    out = [list(g) for g in groups]
    changed = True
    while changed:
        changed = False
        where: dict[tuple, list[int]] = {}
        for k, g in enumerate(out):
            for e in g:
                if _box_of(e):
                    where.setdefault(_box_of(e), []).append(k)
                if e.meta.get("panel_frame") in frames and not inside:
                    where.setdefault(("frame",) + tuple(e.meta["panel_frame"]), []).append(k)
        for ks in where.values():
            lo, hi = min(ks), max(ks)
            if hi > lo:
                out[lo:hi + 1] = [[e for g in out[lo:hi + 1] for e in g]]
                changed = True
                break
    return out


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
    boxes_of = [{_box_of(e) for e in r} - {None} for r in rows]
    k = 0
    while k < len(rows):
        j = k
        # (rows that each hold coloured boxes of their own, none running from one into the other,
        # are rows of boxes: read row by row, each box whole — never down columns through them)
        while j + 1 < len(rows) and _aligned(bands_of[k], bands_of[j + 1]) \
                and not (boxes_of[j] and boxes_of[j + 1] and not boxes_of[j] & boxes_of[j + 1]):
            j += 1
        out.append([e for r in rows[k:j + 1] for e in r])
        k = j + 1
    return out


def _panel_across_rows(rows: list[list[Element]]) -> bool:
    """Texts of two rows or more in one coloured box that holds none of the rows' pictures: a panel
    set beside the pictures, running down past one row (a slide's side panel beside its photo
    wall) — one unit, never dealt out row by row."""
    pics = [e for r in rows for e in r if e.kind == "picture"]
    seen: dict[tuple, set[int]] = {}
    for k, r in enumerate(rows):
        for e in r:
            if e.kind == "text" and e.meta.get("panel_box"):
                seen.setdefault(tuple(e.meta["panel_box"]), set()).add(k)
    return any(len(ks) >= 2 and not any(b[0] <= (p.bbox[0] + p.bbox[2]) / 2 <= b[2] and b[1] <= (p.bbox[1] + p.bbox[3]) / 2 <= b[3]
                                        for p in pics) for b, ks in seen.items())


def _grid_cols(els: list[Element], rows: list[list[Element]] | None = None) -> list[list[Element]] | None:
    """A grid's columns: elements split down the gutters the rows share. Not rows that each hold
    one picture with text beside it (a photo and its description, an icon and its label): those
    are read row by row, each picture with its own text — never every picture first (unless the
    texts are one panel running down past one row: _panel_across_rows)."""
    rows = rows or _spans(els, 1, ROW_GAP)
    if len(rows) < 2:
        return None
    if all(sum(1 for e in r if e.kind == "picture") == 1 and any(e.kind != "picture" for e in r) for r in rows) \
            and not _panel_across_rows(rows):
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
    hold text, none overlaps another top to bottom, and nothing on the page straddles a border —
    a band's own label set on its border (its tab, elements._panel_at) goes with its band."""
    boxes = sorted({tuple(e.meta["panel_box"]) for e in els if e.kind == "text" and e.meta.get("panel_box")},
                   key=lambda b: b[1])
    if len(boxes) < 2 or any(b[1] < a[3] - 1 for a, b in zip(boxes, boxes[1:])):
        return None
    cuts = [(a[3] + b[1]) / 2 for a, b in zip(boxes, boxes[1:])]

    def band(e: Element) -> int | None:
        box = tuple(e.meta["panel_box"]) if e.kind == "text" and e.meta.get("panel_box") else None
        return boxes.index(box) if box in boxes else None
    if any(band(e) is None and e.bbox[1] < y - 1 and e.bbox[3] > y + 1 for y in cuts for e in els):
        return None
    groups: list[list[Element]] = [[] for _ in range(len(cuts) + 1)]
    for e in els:
        cy = (e.bbox[1] + e.bbox[3]) / 2
        k = band(e)
        groups[sum(1 for y in cuts if cy > y) if k is None else k].append(e)
    # (a band with a tab — a piece set across its top border — has what it holds over that border,
    # the tab and the page's title over the first band, read as a row of its own before it: the tab
    # heads the whole band, never one column of it)
    out: list[list[Element]] = []
    for box, g in zip(boxes, groups):
        head = [e for e in g if (e.bbox[1] + e.bbox[3]) / 2 <= box[1] + 2]
        body = [e for e in g if (e.bbox[1] + e.bbox[3]) / 2 > box[1] + 2]
        if head and body and any(e.bbox[1] < box[1] - 1 and e.bbox[3] > box[1] + 1 for e in head):
            out += [head, body]
        elif g:
            out.append(g)
    return out if len(out) > 1 else None


FRAME_COL_MATCH = 0.6    # panels of one row of columns: each at least this share of the tallest's height, level with it


def _frame_cols(els: list[Element]) -> dict | None:
    """Drawn panels set side by side (two or more framed columns, elements.panel_order): the page
    is cut down the panels first — what lies over them (the slide's title and tagline) a row
    above, what lies under them a row below — so no row or card ever runs across a panel's
    border (a line over two panels can't join them into one column). A piece in no panel within
    their height goes to the panel its middle lies in; pieces in none (a panel whose frame
    isn't read: its photo bleeds past it) are columns of their own, by their gaps."""
    every = {e.meta["panel_frame"] for e in els if e.meta.get("panel_frame")}
    if len(every) < 2:
        return None
    # (the panels side by side: those level with the tallest one and nearly as tall — columns of
    # one row; a title bar framed over them, or a small box of a diagram beside a panel, is no
    # column of theirs)
    tall = max(every, key=lambda f: f[3] - f[1])
    th = tall[3] - tall[1]
    frames = sorted((f for f in every if f[3] - f[1] >= FRAME_COL_MATCH * th
                     and min(f[3], tall[3]) - max(f[1], tall[1]) >= FRAME_COL_MATCH * th), key=lambda f: f[0])
    if len(frames) < 2 or any(b[0] < a[2] for a, b in zip(frames, frames[1:])):
        return None
    # (panels of pictures: two of them or more hold a picture — framed tables and text boxes are
    # left to the cut as before)
    if sum(1 for f in frames if any(e.kind == "picture" and e.meta.get("panel_frame") == f for e in els)) < 2:
        return None
    top, bottom = min(f[1] for f in frames), max(f[3] for f in frames)
    above, below, loose = [], [], []
    cols: dict[tuple, list[Element]] = {f: [] for f in frames}
    for e in els:
        f = e.meta.get("panel_frame")
        cx, cy = (e.bbox[0] + e.bbox[2]) / 2, (e.bbox[1] + e.bbox[3]) / 2
        if f in cols:
            cols[f].append(e)
        elif cy < top:
            above.append(e)
        elif cy > bottom:
            below.append(e)
        else:
            home = next((g for g in frames if g[0] <= cx <= g[2]), None)
            (cols[home] if home else loose).append(e)
    groups = [g for g in cols.values() if g] + [g for g in _spans(loose, 0, COL_GAP) if g]
    if len(groups) < 2:
        return None
    groups.sort(key=lambda g: min(e.bbox[0] for e in g))
    mid = {"cols": [xy_cut(g, 1) for g in groups]}
    # (what lies over the panels — the slide's title, its tagline — is read column by column as
    # one run of lines, never cut into cards of its own)
    # (pictures over the panels — a banner of photos — are cut as any region is)
    head = None if not above else xy_cut(above, 1) if any(e.kind == "picture" for e in above) else \
        {"leaf": [e for g in _spans(above, 0, COL_GAP) for e in reading_order(g)]}
    rows = ([head] if head else []) + [mid] + ([xy_cut(below, 1)] if below else [])
    return {"rows": rows} if len(rows) > 1 else mid


COLS_PAST_TEXTS = 3      # texts a column holds, at least, to be cut past a picture set across its gap
COLS_PAST_SHARE = 0.5    # ... and the picture is at most this share of each column's width


def _cols_past_pictures(els: list[Element]) -> list[list[Element]] | None:
    """Columns of text with a small picture set across the gap between them (a logo standing
    between a column of points and the panel beside it): cut as the text alone sets them, each
    picture going with the column holding its middle — the picture never chains the columns
    into rows read across both. Only when no cut down the region exists with the pictures, the
    columns' gap is wider than any white space across the region, each column holds running
    text (COLS_PAST_TEXTS texts or more), and each picture across a gap is small against every
    column it reaches into (at most COLS_PAST_SHARE of its width) and has text of each of them
    beside it (no banner over the columns, no photo across them)."""
    pics = [e for e in els if e.kind == "picture"]
    text = [e for e in els if e.kind != "picture"]
    # (a region of text with a picture or two, not a diagram of pictures and labels)
    if not pics or len(pics) * COLS_PAST_TEXTS > len(text) or len(_spans(els, 0, COL_GAP)) > 1:
        return None
    cols = _spans(text, 0, COL_GAP)
    if len(cols) < 2 or any(len(c) < COLS_PAST_TEXTS for c in cols):
        return None
    rows = _spans(els, 1, ROW_GAP)
    if len(rows) > 1 and _widest(rows, 1) >= _widest(cols, 0):
        return None
    spans = [(min(e.bbox[0] for e in c), max(e.bbox[2] for e in c)) for c in cols]
    out = [list(c) for c in cols]
    for p in pics:
        hit = [k for k, (a, b) in enumerate(spans) if min(b, p.bbox[2]) > max(a, p.bbox[0])]
        if len(hit) > 1 and (
                any(p.bbox[2] - p.bbox[0] > COLS_PAST_SHARE * (spans[k][1] - spans[k][0]) for k in hit)
                or not all(any(min(e.bbox[3], p.bbox[3]) > max(e.bbox[1], p.bbox[1]) for e in cols[k]) for k in hit)):
            return None
        cx = (p.bbox[0] + p.bbox[2]) / 2
        k = min(range(len(spans)), key=lambda k: 0.0 if spans[k][0] <= cx <= spans[k][1]
                else min(abs(cx - spans[k][0]), abs(cx - spans[k][1])))
        out[k].append(p)
    return out


BARS_MIN = 2             # title bars set level side by side: a row of them heads the columns under it


def _bars_head_below(groups: list[list[Element]]) -> list[list[Element]]:
    """Rows (_spans) where a row ends in a row of title bars — BARS_MIN or more label bars
    (text on a filled bar) level with each other, nothing of their row lower than their tops —
    with the next row starting right under them (within half a bar's height), each bar standing
    on something of it: the bars head the columns under them ("New Offerings" | "Value-accretive
    Acquisition" over their photos), so they open the next row, never close the one above (a
    photo whose box reaches down to the bars would otherwise take the bar beside it as its
    card's title)."""
    out = [list(g) for g in groups]
    for k in range(len(out) - 1):
        g, h = out[k], out[k + 1]
        bars = [e for e in g if e.kind == "text" and e.meta.get("bg_box")]
        if len(bars) < BARS_MIN:
            continue
        top = min(e.meta["bg_box"][1] for e in bars)
        bh = min(e.meta["bg_box"][3] - e.meta["bg_box"][1] for e in bars)
        row = [e for e in bars if e.meta["bg_box"][1] <= top + 0.5 * bh]
        rest = [e for e in g if not any(e is b for b in row)]
        # (bars: distinct filled bars — a contents entry's title and its page range on one bar
        # are one bar)
        if len({tuple(e.meta["bg_box"]) for e in row}) < BARS_MIN or not rest \
                or any(e.bbox[3] > top + 0.5 * bh for e in rest):
            continue
        foot = max(e.meta["bg_box"][3] for e in row)

        def stands(b: Element) -> bool:
            bx = b.meta["bg_box"]
            return any(min(bx[2], e.bbox[2]) - max(bx[0], e.bbox[0]) > 0 and e.bbox[1] - foot <= 0.5 * bh for e in h)
        if all(stands(b) for b in row):
            out[k], out[k + 1] = rest, row + h
    return out


PANE_MATCH = 0.1        # panes of one grid: each side within this share of the largest pane's, edges lined up as close
PANE_SEAM = 2.0         # points: panes may overlap by a seam


def _picture_grid_rows(els: list[Element]) -> list[list[Element]] | None:
    """A regular grid of pictures — two rows or more of two or more panes, every pane the same size
    (PANE_MATCH), the rows' tops and the columns' left edges lined up, the gutters between rows and
    between columns alike (no two differing by more than PANE_MATCH of a pane's side) — is read row by row, left to right, as the page reads it
    (four charts in a 2x2 grid), never column by column because one gutter is a few points wider.
    Every other piece must lie on a pane (a chart's legend), and goes with its pane's row. Columns
    that are separate stories (panes of unequal size, a column under a heading of its own) are
    left to the cut."""
    pics = sorted((e for e in els if e.kind == "picture"), key=lambda e: (e.bbox[1], e.bbox[0]))
    if len(pics) < 4:
        return None
    w = max(e.bbox[2] - e.bbox[0] for e in pics)
    h = max(e.bbox[3] - e.bbox[1] for e in pics)
    if any(e.bbox[2] - e.bbox[0] < (1 - PANE_MATCH) * w or e.bbox[3] - e.bbox[1] < (1 - PANE_MATCH) * h for e in pics):
        return None
    rows: list[list[Element]] = []
    for e in pics:
        if rows and abs(e.bbox[1] - rows[-1][0].bbox[1]) <= PANE_MATCH * h:
            rows[-1].append(e)
        else:
            rows.append([e])
    if len(rows) < 2 or len({len(r) for r in rows}) != 1 or len(rows[0]) < 2:
        return None
    rows = [sorted(r, key=lambda e: e.bbox[0]) for r in rows]
    if any(abs(r[j].bbox[0] - rows[0][j].bbox[0]) > PANE_MATCH * w for r in rows for j in range(len(r))):
        return None
    gaps = [b.bbox[0] - a.bbox[2] for r in rows for a, b in zip(r, r[1:])] + \
        [min(e.bbox[1] for e in b) - max(e.bbox[3] for e in a) for a, b in zip(rows, rows[1:])]
    if min(gaps) < -PANE_SEAM or max(gaps) - min(gaps) > PANE_MATCH * min(w, h):
        return None
    out: list[list[Element]] = [list(r) for r in rows]
    for e in els:
        if e.kind == "picture":
            continue
        cx, cy = (e.bbox[0] + e.bbox[2]) / 2, (e.bbox[1] + e.bbox[3]) / 2
        k = next((k for k, r in enumerate(rows) if any(p.bbox[0] <= cx <= p.bbox[2] and p.bbox[1] <= cy <= p.bbox[3]
                                                     for p in r)), None)
        if k is None:
            return None
        out[k].append(e)
    return out


def xy_cut(els: list[Element], depth: int = 0) -> dict:
    """{"rows": [...]} | {"cols": [...]} | {"leaf": [elements]} — rows first, the way a
    page is read; a leaf is one column of elements top to bottom."""
    if len(els) <= 1 or depth > 12:
        return {"leaf": reading_order(els)}
    bands = _panel_bands(els)
    if bands:
        return {"rows": [xy_cut(g, depth + 1) for g in bands]}
    framed = _frame_cols(els)
    if framed:
        return framed
    panes = _picture_grid_rows(els)
    if panes:
        return {"rows": [xy_cut(r, depth + 1) for r in panes]}
    grid = _grid_cols(els)
    if grid:
        return {"cols": [xy_cut(c, depth + 1) for c in grid]}
    across = _cols_past_pictures(els)
    if across:
        return {"cols": [xy_cut(c, depth + 1) for c in across]}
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
            return {"rows": [xy_cut(g, depth + 1) for g in _bars_head_below(groups)]}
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


def _figure_text(t: str) -> bool:
    """Text of figures and periods only, list marks aside ("– 1589.30", "FY24 12.5%")."""
    ws = [w for w in t.split() if any(c.isalnum() for c in w)]
    return bool(ws) and all(_period_word(w) or (has_digit(w) and len(w) <= 10) for w in ws)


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


def _apart(pics: list[Element]) -> bool:
    """Pictures that are each their own figure, never one picture: two or more charts or titled
    figures, or one picture with its own title among others — one picture made of them has no
    title (_Builder.group), so the title set over its own picture ("High quality Talent Pool" over
    the people beside the hands of "Robust Governance") would be lost from the page. Pictures of
    two tiles (elements._mark_tiles, an icon grid's items) are each their own tile's: tile_cards
    sets each in its own card. A worded diagram and a picture clear beside it are two figures
    (_worded_beside)."""
    return sum(1 for p in pics if _charted(p)) >= 2 or (len(pics) > 1 and any(p.meta.get("title") is not None for p in pics)) \
        or len({p.meta["tile"][0] for p in pics if p.meta.get("tile")}) >= 2 or _worded_beside(pics)


def _worded_beside(pics: list[Element]) -> bool:
    """A picture with words laid over it (a diagram, its labels set on it as text) and another
    picture no wider than it standing clear beside it, across a column's gap (COL_GAP: a column of
    photos next to the diagram): two figures, never one. Made one picture, the pair is shown at the
    width of one picture, so the diagram's words shrink by the share of the row its neighbour
    takes ("Pilot Plants for all" on a hexagon squeezed to a third of a card). Pictures set closer
    than that — edge to edge, a logo against its name — are one artwork's parts and still go
    together, and so does a small worded piece beside a wider picture (a value's box at the end of
    the arrow from its tier of a pyramid): it is that picture's callout."""
    def w(e: Element) -> float:
        return e.bbox[2] - e.bbox[0]
    worded = [p for p in pics if p.meta.get("labels") and not p.meta.get("backdrop")]
    return any(q is not p and w(q) <= w(p) and (q.bbox[0] >= p.bbox[2] + COL_GAP or q.bbox[2] <= p.bbox[0] - COL_GAP)
               for p in worded for q in pics)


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
        # the title set over the group's top picture (a panel's heading over its photos) heads the
        # group: never lost with the picture it was read over
        titled = [p for p in pics if p.meta.get("title") is not None]
        if len(titled) == 1 and titled[0].bbox[1] <= min(p.bbox[1] for p in pics) + 1:
            g.meta["title"] = titled[0].meta["title"]
        self.extra.append(g)
        return g.id

    def runs(self, els: list[Element]) -> list[list[Element]]:
        """Lines of one paragraph come out of many PDFs as one block per line: blocks of the
        same size that follow on directly (no gap, overlapping across) are one run. Not the items
        of a column set one a line (meta "item": elements._item_breaks): each item is its own."""
        out: list[list[Element]] = []
        for e in els:
            prev = out[-1][-1] if out else None
            # (a line kept as a crop of the page is never run on into text set as text: its
            # words and the text's would read as one sentence, the text's number inside it)
            if (prev is not None and e.kind == "text" and prev.kind == "text" and not is_bullet(e)
                    and not e.meta.get("item") and e.safe == prev.safe and abs(e.size - prev.size) < 0.6 and -prev.size <= e.bbox[1] - prev.bbox[3] < max(4.0, prev.size * 0.9)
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
                if _apart(pics):                                      # charts: each its own figure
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
                if lvl and i and out and out[-1]["type"] == "heading" and _tagline_of(rs[i - 1], run):
                    lvl = None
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
            # one picture beside a column of pictures stacked one under another (a photo beside a
            # stack of framed cards, their words on them), level with it: the picture beside its
            # column, as the PDF sets them — one gallery would set the stack's items in rows
            # beside the picture and shrink them to a third of the page
            if len(cols) == 2 and sum(1 for p in allp if _charted(p)) >= 2:
                for k in (0, 1):
                    one, stack = pics[k], pics[1 - k]
                    if len(one) != 1 or len(stack) < 2 or any(len(r) > 1 for r in _rows(stack)):
                        continue
                    (a0, a1), b0, b1 = _span(one[0]), min(_span(p)[0] for p in stack), max(p.bbox[3] for p in stack)
                    if min(a1, b1) - max(a0, b0) >= 0.5 * min(a1 - a0, b1 - b0):     # level (_level)
                        return [{"type": "media", "picture": one[0].id, "side": "left" if k == 0 else "right",
                                 "body": self.node(nodes[1 - k])}]
            if _apart(allp):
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
        # (not when two or more columns are each headed by their own title: those are columns
        # of their own — cards, each title over its points — never one list under all the titles)
        own_titles = sum(1 for ts in texts if ts and min(ts, key=lambda e: e.bbox[1]) in lead)
        if not any(pics) and rest and all(is_bullet(e) for e in rest) and own_titles < 2:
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
                if _apart(pics[k]):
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
        # a column whose pictures lie in two or more drawn panels (two panels side by side under
        # one line set across both) is never one card: its panels are read as its own cut reads
        # them (elements.panel_order tags each picture with its panel), the columns around it
        # stay cards
        # ...nor is a column holding cards of its own (two or more coloured boxes, each with two
        # texts or more in it: a spread's page of cards): it is read in turn, its boxes its cards
        # (panel_cards)
        multi = [len({e.meta.get("panel_frame") for e in c if e.kind == "picture"} - {None}) >= 2 or _holds_cards(ts)
                 for c, ts in zip(cols, texts)]
        if any(multi):
            out: list[dict] = []
            run: list[int] = []
            for k in range(len(cols) + 1):
                if k < len(cols) and not multi[k]:
                    run.append(k)
                    continue
                # (a column alone between them is read as its cut reads it — unless it holds one
                # picture, which makes it a card: a column of two pictures or more, a spread's page,
                # is never one card with one picture pulled to its end)
                if run:
                    out += (self.node(nodes[run[0]]) if len(run) == 1 and sum(1 for e in cols[run[0]] if e.kind == "picture") != 1
                            else self.columns([cols[i] for i in run], [nodes[i] for i in run]))
                    run = []
                if k < len(cols):
                    out += self.node(nodes[k])
            return out
        # otherwise each column is a card: its title, its picture, its text
        # (a column cut further into side-by-side parts that each hold pictures — two labelled
        # groups of photos under one banner — keeps those parts: the card holds them as its own
        # cut reads them, never one run that interleaves them)
        # (the column is that split, or a line or two over it — its banner — and that split: a
        # column cut into more pieces than that is read as one run, as before)
        def split_inside(nd: dict) -> bool:
            if "cols" in nd:
                return sum(1 for k in nd["cols"] if any(e.kind == "picture" for e in _flat(k))
                           and any(e.kind == "text" for e in _flat(k))) >= 2
            rows = nd.get("rows") or []
            return len(rows) == 2 and "leaf" in rows[0] and all(e.kind == "text" for e in rows[0]["leaf"]) \
                and "cols" in rows[1] and split_inside(rows[1])
        # (a grid of tiles — each column cut into the same number of tiles, the k-th tile of each
        # column level with the others', every tile holding text and no column headed by a title
        # over the tiles under it — is read row by row, as the grid is: one card a tile, the
        # first row's tiles, then the next row's (the cards still sit three to a row))
        tiles = _tile_rows(nodes, self.body)
        if tiles:
            cols, nodes = [_flat(t) for t in tiles], tiles
        cards = []
        for ci, c in enumerate(cols):
            if split_inside(nodes[ci]):
                flow = self.node(nodes[ci])
                title = flow.pop(0)["ids"] if flow and flow[0]["type"] == "heading" else []
                cards.append({"title": title, "body": [], "picture": None, "flow": flow})
                continue
            # (a card of two columns a narrow gutter apart, one of them flush: column by column)
            c = [e for part in (_flush_columns(c) or [c]) for e in reading_order(part)]
            # the card's pictures as one, when they sit together (a grid of food photos)
            ps = [e for e in c if e.kind == "picture"]
            together = None
            if len(ps) > 1:
                box = (min(p.bbox[0] for p in ps), min(p.bbox[1] for p in ps), max(p.bbox[2] for p in ps), max(p.bbox[3] for p in ps))
                if not any(e.kind == "text" and _overlaps(e.bbox, box) for e in c) and not _apart(ps):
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


def _tile_rows(nodes: list[dict], body: float) -> list[dict] | None:
    """The tiles of a grid's columns (xy_cut nodes, one a column) in row order, when the columns
    are a grid of tiles: each column cut into rows (its tiles), the same number in each, two or
    more; the k-th tile of every column level with the others' (their heights overlapping by half
    the shorter one's); each tile holding text; and no column's first tile a heading over tiles
    that aren't (a column's title over its points makes the column one card). None otherwise."""
    if len(nodes) < 2 or any("rows" not in nd for nd in nodes):
        return None
    stacks = [nd["rows"] for nd in nodes]
    n = len(stacks[0])
    if n < 2 or any(len(st) != n for st in stacks):
        return None
    for st in stacks:
        els = [_flat(t) for t in st]
        if any(not any(e.kind == "text" for e in t) for t in els):
            return None
        # (a tile is short — a figure and its label, TILE_MAX_WORDS words at most — and never a
        # sentence carried on from the tile before it: paragraphs of two columns of running text
        # that happen to start level are no tiles, each column reads down)
        texts = [[e for e in t if e.kind == "text"] for t in els]
        if any(sum(_words(e) for e in t) > TILE_MAX_WORDS for t in texts) or \
                any(e.text.lstrip()[:1].islower() for t in texts for e in t):
            return None
        heads = [heading_level(next(e for e in reading_order(t) if e.kind == "text"), body) is not None for t in els]
        if heads[0] and not all(heads):
            return None
    for k in range(n):
        spans = [(min(e.bbox[1] for e in _flat(st[k])), max(e.bbox[3] for e in _flat(st[k]))) for st in stacks]
        if min(b for _a, b in spans) - max(a for a, _b in spans) < 0.5 * min(b - a for a, b in spans):
            return None
    return [st[k] for k in range(n) for st in stacks]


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


def nested_tiles(els: list[Element]) -> set[int]:
    """Tiles (elements._mark_tiles) set inside a larger coloured box that holds text of its own
    besides the tile (a "2030 / Baseline Year" bar inside an ambition card): parts of that box's
    card (panel_cards), not cards of their own."""
    out: set[int] = set()
    for e in els:
        t = e.meta.get("tile")
        box = e.meta.get("panel_box")
        if not t or not box:
            continue
        if any(o.kind == "text" and o.meta.get("panel_box") == box and (o.meta.get("tile") or (None,))[0] != t[0]
               for o in els):
            out.add(t[0])
    return out


def tile_cards(secs: list[dict], els: list[Element]) -> list[dict]:
    """The PDF's coloured tiles (elements._mark_tiles: a title on a coloured fill, its
    explanation under it, side by side) as one row of text cards, one card a tile: its title, its
    text and its icon together, each card accented with its own tile's colour. Whatever the
    layout (built-in or AI) made of them — a strip of labels, a picture row, cards that put one
    tile's title with another's text — gives way to this, at the place the first tile stood.
    Nothing is dropped: every id of a tile is placed in its card."""
    tiles: dict[int, dict] = {}
    nested = nested_tiles(els)
    for e in els:
        t = e.meta.get("tile")
        if not t or t[0] in nested:
            continue
        k, colour, role = t
        card = tiles.setdefault(k, {"title": [], "body": [], "picture": None, "accent": colour, "_x": e.bbox[0]})
        if role == "title":
            card["title"].append(e.id)
        elif role == "picture" and card["picture"] is None:
            card["picture"] = e.id
        elif role in ("body", "picture"):
            # (a second picture of the tile — a pillar's photo under its icon — stays in its
            # card, where it stands among the text)
            card["body"].append(e.id)
    if len(tiles) < 2:
        return secs
    by_id = {e.id: e for e in els}
    cards = []

    def name(t: dict):
        # the tile's title; or, its name read as its icon's caption, that caption
        if t["title"]:
            return by_id[t["title"][0]]
        caps = by_id[t["picture"]].meta.get("caption") if t["picture"] else None
        return caps[0] if caps else None
    # tiles in rows, left to right: titles of one row start within a title's height of each other
    heights = sorted(n.bbox[3] - n.bbox[1] for n in map(name, tiles.values()) if n is not None)
    row_h = max(1.0, heights[len(heights) // 2]) if heights else 1.0
    # (a row starts at its first title, top to bottom; a title starting more than a title's height
    # under it opens the next row — never a cut at fixed steps, which can part two titles a point
    # apart)
    tops = {k: (name(t).bbox[1] if name(t) is not None else 0.0) for k, t in tiles.items()}
    row_of: dict[int, int] = {}
    start, r = None, -1
    for k in sorted(tiles, key=lambda k: tops[k]):
        if start is None or tops[k] - start > row_h:
            start, r = tops[k], r + 1
        row_of[k] = r
    for k in sorted(tiles, key=lambda k: (row_of[k], tiles[k]["_x"])):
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


HEAD_GAP = 1.5           # a box's title set over it sits no further above it than this many of its type sizes


def _head_over(box: tuple, members: list[Element], els: list[Element], by_box: dict) -> Element | None:
    """The title set right over a coloured box (a column's name over its box of points, an
    ambition's name on the tab over its card): one short line of words within the box's width, with nothing
    between them, no further above it than HEAD_GAP of its size — or set on a tab of its own that
    reaches down to the box (a coloured header shape joined to the box under it) — and not in
    another box with text of its own (that box's title)."""
    best = None
    cands: list[Element] = []
    for e in els:
        # (its words, by the extractor's rule — a line shown as a crop of itself heads its box too)
        if e.kind != "text" or e in members or is_bullet(e) or not_a_title(e.text):
            continue
        own = e.meta.get("panel_box")
        if own and len(by_box.get(tuple(own), [])) >= 2:
            continue
        bar = own or e.meta.get("bg_box")             # (the tab: its box, or the bar it is set on)
        tab = bool(bar) and bar[3] >= box[1] - 2 and bar[1] < e.bbox[1] and bar[0] >= box[0] - 2 and bar[2] <= box[2] + 2
        # (a title's few words — a tab joined to the box is its title however long it runs)
        if not tab and _words(e) > TITLE_MAX_WORDS:
            continue
        # (a tab's words may reach a little over the box's top edge: its middle stays above it)
        foot = (e.bbox[1] + e.bbox[3]) / 2 if tab else e.bbox[3]
        if not (e.bbox[0] >= box[0] - 2 and e.bbox[2] <= box[2] + 2 and foot <= box[1] + 2
                and (tab or box[1] - e.bbox[3] <= HEAD_GAP * (e.size or 10.0))):
            continue
        if any(o is not e and o.bbox[1] >= e.bbox[3] - 1 and o.bbox[3] <= box[1] + 1
               and min(o.bbox[2], e.bbox[2]) > max(o.bbox[0], e.bbox[0]) for o in els):
            continue
        cands.append(e)
        if best is None or e.bbox[3] > best.bbox[3]:
            best = e
    # (one line of its own: texts side by side over the box — a row of captions over a bar —
    # are no one's title)
    if best is not None and any(c is not best and min(c.bbox[3], best.bbox[3]) - max(c.bbox[1], best.bbox[1]) > 0
                                for c in cands):
        return None
    return best


def panel_cards(secs: list[dict], els: list[Element]) -> list[dict]:
    """Boxes set side by side in one row (coloured panels of the same height, each holding its
    own heading and points: "Innovation" with its three brands beside "Portfolio Fortification"
    with its six) as one row of cards, one card a box: the box's first line its title (when it
    reads as one, not a bullet), everything else in it its text in reading order (column by
    column inside the box), its picture (an icon) with it. Whatever the layout made of them —
    one list across both boxes, the titles as a row of labels — gives way to this, at the place
    the first box stood. Nothing is dropped."""
    by_box: dict[tuple, list[Element]] = {}
    nested = nested_tiles(els)
    for e in els:
        if e.kind == "text" and e.meta.get("panel_box") and (not e.meta.get("tile") or e.meta["tile"][0] in nested) \
                and e.meta.get("band") is None:
            by_box.setdefault(tuple(e.meta["panel_box"]), []).append(e)
    heads = {b: h for b, ms in by_box.items() if (h := _head_over(b, ms, els, by_box)) is not None}
    boxes = [b for b, ms in by_box.items() if len(ms) + (b in heads) >= 2]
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
        lone_all = [e for e in els if e.kind == "picture" and not e.meta.get("tile") and not any(inside(e, c) for c in row)
                    and abs(e.bbox[1] - b[1]) <= PANEL_MATCH * h and abs((e.bbox[3] - e.bbox[1]) - h) <= PANEL_MATCH * h
                    and not any(min(e.bbox[2], c[2]) - max(e.bbox[0], c[0]) > 0 for c in row)]
        for run in _row_runs(sorted(row + [tuple(e.bbox) for e in lone_all], key=lambda c: c[0]), els, by_box, heads):
            lone = [e for e in lone_all if tuple(e.bbox) in run]
            row_run = [c for c in run if c in by_box]
            if len(run) < 2 or not row_run:
                continue
            out = _row_cards(out, row_run, lone, by_box, heads, els, inside)
    return out


def _row_runs(row: list[tuple], els: list[Element], by_box: dict, heads: dict) -> list[list[tuple]]:
    """A row of boxes cut where something else stands between two of them (its middle between
    them, across the row's height: a spread's fold, a box of another size, a photo): those are not
    one row of cards."""
    runs: list[list[tuple]] = [[row[0]]]
    for a, c in zip(row, row[1:]):
        lo, hi = max(a[1], c[1]), min(a[3], c[3])
        # (its middle between them: a photo set edge to edge with the next box still stands between)
        if any(a[2] <= (e.bbox[0] + e.bbox[2]) / 2 <= c[0] and min(e.bbox[3], hi) - max(e.bbox[1], lo) > 0
               and tuple(e.bbox) not in row and e is not heads.get(c) and e is not heads.get(a)
               and not (e.kind == "text" and e.meta.get("panel_box") and tuple(e.meta["panel_box"]) in row)
               for e in els):
            runs.append([c])
        else:
            runs[-1].append(c)
    return runs


def _row_cards(out: list[dict], row: list[tuple], lone: list[Element], by_box: dict, heads: dict,
               els: list[Element], inside) -> list[dict]:
    """One row of boxes made cards (panel_cards), placed where its first box stood."""
    cards = []
    for box in sorted(row + [tuple(e.bbox) for e in lone], key=lambda c: c[0]):
        pic_only = next((e for e in lone if tuple(e.bbox) == box), None)
        if pic_only is not None:
            # (its title tab over it, as a box's)
            h = _head_over(box, [pic_only], els, by_box)
            cards.append({"title": [h.id] if h is not None else [], "body": [], "picture": pic_only.id})
            continue
        ms = by_box[box]
        pics = [e for e in els if e.kind == "picture" and not e.meta.get("tile") and inside(e, box)]
        first = min(ms, key=lambda e: (e.bbox[1], e.bbox[0]))
        title = [first.id] if not is_bullet(first) and title_like([first]) and _words(first) <= TITLE_MAX_WORDS else []
        if box in heads:
            title = [heads[box].id]
            ms = [heads[box]] + ms
        # (every picture in the box stays in its card, where it stands: a second logo with
        # its caption under the first, never moved out of the row of boxes)
        rest = [e for e in ms if e.id not in title] + pics[1:]
        # (a column set a narrow gutter from a flush column beside it is still a column: _flush_columns;
        # each column top to bottom, pieces set level with each other read left to right: a figure
        # beside its label reads first, however a point higher the label's box starts — "3X" |
        # "ITC's Net Water Consumption")
        body = [e.id for col in _spans(rest, 0, COL_GAP) for part in (_flush_columns(col) or [col])
                for e in _level_rows(part)]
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
    return new


LEVEL_SHARE = 0.25       # pieces whose middles are this share of the shorter one's height apart are level (elements.ROW_CENTRE)


def _level_rows(col: list[Element]) -> list[Element]:
    """Pieces top to bottom; pieces set level with the first of a row (their middles within
    LEVEL_SHARE of the shorter one's height) are that row, read left to right."""
    rows: list[list[Element]] = []
    for e in sorted(col, key=lambda e: (e.bbox[1], e.bbox[0])):
        if rows:
            a = rows[-1][0]
            if abs((a.bbox[1] + a.bbox[3]) - (e.bbox[1] + e.bbox[3])) / 2 <= LEVEL_SHARE * min(a.bbox[3] - a.bbox[1], e.bbox[3] - e.bbox[1]):
                rows[-1].append(e)
                continue
        rows.append([e])
    return [e for r in rows for e in sorted(r, key=lambda e: e.bbox[0])]


def box_units(secs: list[dict], els: list[Element]) -> list[dict]:
    """A box the PDF draws round some of its text (elements: meta["in_box"], a framed or filled
    box holding two texts or more, set one under another, points among them) is one unit: when
    the layout scattered its texts among other units (a bullet box's points set beside the logos
    of the next column, a panel's points dealt out row by row with the panel beside it), they are
    gathered into one card — its first line its title when it reads as one, the rest in the
    page's reading order — set before the first section the page reads after its first text.
    Texts already placed as one unit (a tile, a diagram's group) are left as they are, and so is
    a box whose texts already sit in one unit."""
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
        if len(ids) < 2 or any(min(a.bbox[2], b.bbox[2]) <= max(a.bbox[0], b.bbox[0]) for a, b in zip(col, col[1:])) \
                or not any(is_bullet(e) for e in ms) or 2 * sum(1 for e in ms if _figure_text(e.text)) > len(ms):
            continue                                    # (points in words: a box of a table's figures is no unit of points)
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
        new = [r for r in ((_without(sec, ids) if k in hits else sec) for k, sec in enumerate(out)) if r]
        # (set before the first section the page reads after the box's first text: units the
        # page reads before the box stay before it)
        start = order[first.id]

        def after(sec) -> bool:
            known = [order[i] for i in _section_ids(sec) if i in order]
            return bool(known) and min(known) > start
        at = next((k for k, sec in enumerate(new) if after(sec)), len(new))
        new.insert(at, {"type": "cards", "cards": [card]})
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


def keyed_cards(secs: list[dict], els: list[Element]) -> list[dict]:
    """Boxes joined by a line each to a part of a drawing (elements._mark_keys) follow the drawing
    as one grid of cards: a card a box, in the order of the parts they point at (the drawing's
    rows, left to right), laid out in as many columns as the drawing has parts a row, each accented
    with its part's colour and named after it for screen readers — so each box stands at its part's
    place under the drawing, as the line joins them in the PDF. Whatever the layout made of the
    boxes gives way; the drawing stays where it was placed and the grid comes right after it.
    Nothing is dropped or added: every id of a box is placed in its card."""
    by_id = {e.id: e for e in els}
    order = {e.id: k for k, e in enumerate(els)}
    sets: dict[str, dict[int, dict]] = {}
    for e in els:
        key = e.meta.get("key") if e.kind == "text" else None
        if key and key[0] in by_id:
            pid, k, colour, words = key
            sets.setdefault(pid, {}).setdefault(k, {"title": [], "body": [], "picture": None, "accent": colour,
                                                    "key": words})["body"].append(e.id)
    out = secs
    for pid, parts in sets.items():
        cards = []
        for k in sorted(parts):
            c = parts[k]
            c["body"].sort(key=lambda i: order.get(i, 0))
            cards.append(c)
        grid = {"type": "cards", "cards": cards, "cols": by_id[pid].meta.get("keyed") or 1, "keyed": True}
        ids = {i for c in cards for i in c["body"]}
        new: list[dict] = []
        for sec in out:
            rest = _without(sec, ids) if ids & set(_section_ids(sec)) else sec
            if rest:
                new.append(rest)
        at = next((k + 1 for k, s in enumerate(new) if pid in _section_ids(s)), None)
        if at is None:
            # (the drawing itself went nowhere the layout shows: the grid stands where its first box stood)
            first = min(order.get(i, 0) for i in ids)
            at = next((k for k, s in enumerate(new) if any(order.get(i, -1) > first for i in _section_ids(s))), len(new))
        new.insert(at, grid)
        out = new
    return out


def _flat_secs(secs: list[dict]):
    """Every section, those inside cards and beside pictures too."""
    for s in secs:
        yield s
        if s["type"] == "cards":
            for c in s["cards"]:
                yield from _flat_secs(c.get("flow") or [])
        elif s["type"] == "media":
            yield from _flat_secs(s["body"])


def label_row_cards(secs: list[dict], els: list[Element]) -> list[dict]:
    """A column of rows, each a label drawn as a picture beside the box of text that explains it
    (elements._label_rows), as one stack of rows: a card a row, its label's picture first and its
    box's text beside it, rows in the PDF's order (top to bottom) — whatever the layout made of
    them (labels stacked in one strip, a box's text read as another label's caption) gives way, at
    the place the first row stood. Nothing is dropped: every id of a row is placed in its card."""
    order = {e.id: k for k, e in enumerate(els)}
    by_id = {e.id: e for e in els}
    sets: dict[int, dict[int, dict]] = {}
    for e in els:
        r = e.meta.get("lrow")
        if not r:
            continue
        card = sets.setdefault(r[0], {}).setdefault(r[1], {"title": [], "body": [], "picture": None})
        if e.kind == "picture" and card["picture"] is None:
            card["picture"] = e.id
        else:
            card["body"].append(e.id)
    out = secs
    for k in sorted(sets):
        cards = []
        for i in sorted(sets[k]):
            c = sets[k][i]
            c["body"].sort(key=lambda x: order.get(x, 0))
            cards.append(c)
        ids = {i for c in cards for i in c["body"] + ([c["picture"]] if c["picture"] else [])}
        # the line set right over the column of rows, within its width, heads them (its name bar):
        # it stays with them, never left beside a picture across the page
        mine = [by_id[i] for i in ids if i in by_id]
        x0, x1, top = min(e.bbox[0] for e in mine), max(e.bbox[2] for e in mine), min(e.bbox[1] for e in mine)
        step = min(e.bbox[3] - e.bbox[1] for e in mine if e.kind == "picture") if any(e.kind == "picture" for e in mine) else 0.0
        heads = [e for e in els if e.kind == "text" and e.id not in ids and x0 <= (e.bbox[0] + e.bbox[2]) / 2 <= x1
                 and 0 <= top - e.bbox[3] <= step and title_like([e])]
        head = max(heads, key=lambda e: e.bbox[3]) if heads else None
        held = next((s for s in _flat_secs(out) if head is not None and s["type"] in ("heading", "paragraph")
                     and head.id in _section_ids(s)), None)
        lead = [] if held is None else [{**held, "ids": [head.id]}]
        drop = ids | ({head.id} if lead else set())
        first = min(order.get(i, 0) for i in drop)
        new: list[dict] = []
        for sec in out:
            rest = _without(sec, drop) if drop & set(_section_ids(sec)) else sec
            if rest:
                new.append(rest)
        # (before the first section holding words the page reads after the first row)
        at = next((j for j, s in enumerate(new) if any(order.get(i, -1) > first for i in _section_ids(s))), len(new))
        new[at:at] = lead + [{"type": "cards", "cards": cards, "rows": True}]
        out = new
    return out


def _cell_rows(cells: list[tuple[tuple, int]]) -> list[list[int]]:
    """The cells of a grid (box, number) as rows in reading order: cut along clean gaps, across
    the whole set first (rows), else down it (columns, read one after another); cells cut apart
    side by side, one each, are one row."""
    if len(cells) <= 1:
        return [[k for _b, k in cells]]

    def split(axis: int) -> list[list[tuple[tuple, int]]]:
        groups: list[list[tuple[tuple, int]]] = []
        end = None
        for b, k in sorted(cells, key=lambda c: c[0][axis]):
            if groups and b[axis] < end - 1:
                groups[-1].append((b, k))
                end = max(end, b[axis + 2])
            else:
                groups.append([(b, k)])
                end = b[axis + 2]
        return groups
    rows = split(1)
    if len(rows) > 1:
        return [r for g in rows for r in _cell_rows(g)]
    cols = split(0)
    if len(cols) > 1:
        sub = [_cell_rows(g) for g in cols]
        if all(len(r) == 1 and len(r[0]) == 1 for r in sub):
            return [[r[0][0] for r in sub]]
        return [r for x in sub for r in x]
    return [[k for _b, k in sorted(cells, key=lambda c: (c[0][1], c[0][0]))]]


def _cell_cards(secs: list[dict], els: list[Element], extra, cell: dict[str, int], heads: dict[int, str],
                rows) -> list[dict]:
    """The cells of a unit (`cell`: element id -> its cell; `heads`: cell -> the id heading it) as
    cards: a card a cell — its head (a text as the card's title, a picture as its picture), then what
    the cell holds in the PDF's order (pictures side by side as one gallery, text as text) — one
    row of cards for each row of `rows(cells)` (lists of cell numbers in reading order). Whatever the
    layout made of them gives way, at the place where the first of them stood. A group of pictures
    the layout made (`extra`) stays whole when all of it is one cell's; otherwise its pictures go each
    to its cell."""
    by_id = {e.id: e for e in els}
    order = {e.id: k for k, e in enumerate(els)}

    def shown(sec: dict) -> list[str]:
        # (what the page shows of a section: a card with a flow shows its flow, its body only lists it)
        if sec["type"] == "cards":
            return [i for c in sec["cards"] for i in c["title"] + ([c["picture"]] if c["picture"] else [])
                    + ([j for f in c["flow"] for j in shown(f)] if c.get("flow") is not None else c["body"])]
        if sec["type"] == "media":
            return [sec["picture"]] + [i for b in sec["body"] for i in shown(b)]
        return _section_ids(sec)
    placed = list(dict.fromkeys(i for s in secs for i in shown(s)))
    groups = {g.id: g.meta.get("members") or [] for g in extra}
    use: dict[int, list[str]] = {k: [] for k in set(cell.values())}
    drop: set[str] = set()
    for i in placed:
        if i in cell:
            drop.add(i)
            if heads.get(cell[i]) != i:
                use[cell[i]].append(i)
        elif i in groups and groups[i] and any(m in cell for m in groups[i]):
            ks = {cell.get(m) for m in groups[i]}
            drop.add(i)
            drop |= {m for m in groups[i] if m in cell}
            if len(ks) == 1:
                k = ks.pop()
                use[k].append(i)
                order[i] = min(order.get(m, 0) for m in groups[i])
            else:
                for m in groups[i]:
                    if m in cell:
                        use[cell[m]].append(m)
    if not drop:
        return secs

    def flow(ids: list[str]) -> list[dict]:
        out: list[dict] = []
        # (in the cell's own reading order: its rows, each cut into its columns — two columns of
        # names read one after the other, never across)
        known = [by_id[i] for i in ids if i in by_id]
        seq = [e.id for e in _flat(xy_cut(known))] if len(known) > 1 else [e.id for e in known]
        rank = {i: k for k, i in enumerate(seq)}
        for i in sorted(ids, key=lambda i: (rank[i], 0) if i in rank else (
                min((rank.get(m, 0) for m in groups.get(i, ()) if m in rank), default=order.get(i, 0)), 1)):
            e = by_id.get(i)
            pic = e is None or e.kind == "picture"
            last = out[-1] if out else None
            if pic and last and last["type"] == "picture":
                out[-1] = {"type": "gallery", "items": [{"picture": last["picture"], "caption": last["caption"]},
                                                        {"picture": i, "caption": []}]}
            elif pic and last and last["type"] == "gallery":
                last["items"].append({"picture": i, "caption": []})
            elif pic:
                out.append({"type": "picture", "picture": i, "caption": []})
            elif is_bullet(e) and last and last["type"] == "list":
                last["items"].append([i])
            elif is_bullet(e):
                out.append({"type": "list", "items": [[i]]})
            else:
                out.append({"type": "paragraph", "ids": [i]})
        return out

    def card(k: int) -> dict:
        h = by_id.get(heads.get(k, ""))
        return {"title": [h.id] if h is not None and h.kind == "text" and h.id in drop else [],
                "body": [], "picture": h.id if h is not None and h.kind == "picture" and h.id in drop else None,
                "flow": flow(use[k])}
    grid = []
    for row in rows([k for k in use if use[k] or heads.get(k) in drop]):
        cards = [card(k) for k in row]
        if cards:
            grid.append({"type": "cards", "cards": cards})
    out: list[dict] = []
    at = None
    for sec in secs:
        hit = drop & set(_section_ids(sec))
        rest = _without(sec, drop) if hit else sec
        if at is None and hit:
            at = len(out)
        if rest:
            out.append(rest)
    out[at:at] = grid
    return out


def ruled_cards(secs: list[dict], els: list[Element], extra: list[Element] = ()) -> list[dict]:
    """A grid of cells each headed by a title underlined by its cell's rule (elements._mark_ruled)
    as cards in the grid's rows (_cell_cards): a card a cell, its title first, one row of cards for
    each row of cells, the rows read as the grid's gaps cut them (_cell_rows). A cell's title read
    as the caption of the picture over it, or a logo put with the next cell's picture, gives way."""
    cell: dict[str, int] = {}
    boxes: dict[int, tuple] = {}
    heads: dict[int, str] = {}
    for e in els:
        r = e.meta.get("ruled")
        if r:
            cell[e.id] = r[0]
            boxes[r[0]] = r[2]
            if r[1] == "head":
                heads[r[0]] = e.id
    if len(boxes) < 2:
        return secs
    return _cell_cards(secs, els, extra, cell, heads, lambda ks: _cell_rows([(boxes[k], k) for k in ks]))


def timeline_cards(secs: list[dict], els: list[Element], extra: list[Element] = ()) -> list[dict]:
    """A timeline's periods (elements._mark_timeline) as one row of cards, left to right as the
    bar runs: a card a period — its badge (a decade, a year) first, then the names and photos set
    between its marker and the next (_cell_cards). Whatever the layout made of them — the decades
    read across the rows of names, a badge shown twice — gives way."""
    cell: dict[str, int] = {}
    heads: dict[int, str] = {}
    ground: set[str] = set()
    for e in els:
        t = e.meta.get("tline")
        if t and t[1] == "ground":
            ground.add(e.id)
        elif t:
            cell[e.id] = t[0]
            if t[1] == "head":
                heads[t[0]] = e.id
    if len(heads) < 2:
        return secs
    # (a badge's ground — its picture with the words taken off — is shown by the badge's words)
    secs = [x for x in (_without(s, ground) if ground & set(_section_ids(s)) else s for s in secs) if x]
    return _cell_cards(secs, els, extra, cell, heads, lambda ks: [sorted(ks)])


def structure(secs: list[dict], els: list[Element], extra: list[Element] = ()) -> list[dict]:
    """The page's own groups, whichever layout arranged it: tiles, stacked strips and
    side-by-side boxes as groups, pictures with their labels as one grid, a box's text kept
    together, a list cut into pieces joined again, a diagram's boxes as one unit, group by
    group, boxes joined by lines to a drawing's parts as the drawing's grid of cards, rows of a
    label beside its box as one stack of rows, a grid of underlined titles as its cells' cards, and a
    timeline period by period (`extra`: the picture groups the built-in layout made)."""
    return label_row_cards(keyed_cards(diagram_cards(node_cards(join_lists(box_units(pair_grid(panel_cards(band_groups(
        tile_cards(timeline_cards(ruled_cards(secs, els, extra), els, extra), els), els), els), els), els), els), els), els),
        els), els)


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
    # each box's title set over it (_head_over) goes with its box: no cut parts them
    by_box: dict[tuple, list[Element]] = {}
    for e in keep:
        if e.kind == "text" and e.meta.get("panel_box"):
            by_box.setdefault(tuple(e.meta["panel_box"]), []).append(e)
    # (never the page's running bar: a box holding the page's furniture — its page number, its
    # running title — is no box of points, so a line set over it, on the photo above, is not its
    # title; joined to the bar, that line would pull the bar's footnote up the page with it)
    furniture = {tuple(e.meta["panel_box"]) for e in elements if e.meta.get("furniture") and e.meta.get("panel_box")}
    for bx, ms in by_box.items():
        if bx in furniture:
            continue
        h = _head_over(bx, ms, keep, by_box)
        if h is not None and not h.meta.get("panel_box"):
            h.meta["head_of"] = bx
    b = _Builder(keep)
    sections = b.node(xy_cut(keep)) if keep else []
    return structure(sections, keep, b.extra), elements + b.extra

"""Page layout analysis on word boxes: headers/footers, lines, tables, headings,
paragraphs and charts. Geometry-only, so text-layer and OCR pages go through the
same logic."""

from __future__ import annotations

import difflib
import re
import unicodedata
import statistics
from collections import Counter
from dataclasses import dataclass, field, replace as _replace

from app.extraction.dates import parse_date, parse_period
from app.extraction.numbers import try_parse_number
from app.extraction.pdf import PageData, Word, lead_list_mark, lead_mark, list_mark

BAND = 0.075                   # top/bottom fraction of the page treated as header/footer band
_PAGE_NO = re.compile(r"^(page\s*)?\d{1,4}(\s*(of|/)\s*\d{1,4})?$", re.I)


# ------------------------------------------------------------------ header / footer


def _sig(text: str) -> str:
    """Signature for repeated header/footer lines; letters only so OCR digit/symbol
    misreads ('FY26' vs 'F¥26') still match."""
    return re.sub(r"[^a-z]", "", text.lower())


def _band_lines(p: PageData) -> list[tuple[str, list[Word]]]:
    """The lines in the page's top and bottom bands, each line's pieces set a column gap apart
    taken one by one (split_segments, at the page's own gap): a spread's running header on the
    left and its chapter's name on the right ("ITC Sustainability Report 2026" | "Introduction")
    are two pieces, each repeated on its own pages, never one line that changes with the chapter."""
    band = [w for w in p.words if w.bbox[3] < p.height * BAND or w.bbox[1] > p.height * (1 - BAND)]
    if not band:
        return []
    med_h = statistics.median(w.h for w in p.words)
    gap = max(14.0, 2.2 * med_h)
    return [(" ".join(w.text for w in sg.words), sg.words) for ln in group_lines(band) for sg in split_segments(ln, gap)]


FOLIO_EDGE = 1.0   # points: a box running this close to the page's bottom edge, or past it, bleeds off it
FOLIO_TOUCH = 3.0  # points: boxes this close side by side are one strip


def folio_words(p: PageData) -> set[int]:
    """{id(word)} of a page's folio strip: its page number set alone in a box of its own that
    bleeds off the foot of the page (a folio tab), and the words in the boxes drawn on against it
    that bleed off the foot too — the running title set beside it ("130" | "ITC Limited REPORT AND
    ACCOUNTS 2026"). Page furniture told by how it is drawn, not by repetition: a one-page PDF has
    no other page to repeat it on. A note or a source line set at the foot beside the strip, on
    the page itself, stays."""
    def bleeds(b) -> bool:
        return b[3] >= p.height - FOLIO_EDGE and b[1] > p.height * (1 - BAND) - FOLIO_EDGE

    def holds(b, w) -> bool:
        return b[0] - 1 <= w.xc <= b[2] + 1 and b[1] - 1 <= w.yc <= b[3] + 1

    foot = [b for b in p.boxes if bleeds(b)]
    out: set[int] = set()
    for tab in foot:
        inside = [w for w in p.words if holds(tab, w)]
        if len(inside) != 1 or not _PAGE_NO.match(inside[0].text.strip()):
            continue
        strip = [tab]
        grew = True
        while grew:
            grew = False
            for b in foot:
                if b not in strip and any(b[0] - FOLIO_TOUCH <= s[2] and s[0] - FOLIO_TOUCH <= b[2] for s in strip):
                    strip.append(b)
                    grew = True
        out.update(id(w) for w in p.words if any(holds(b, w) for b in strip))
    return out


def header_footer_words(pages: list[PageData]) -> dict[int, set[int]]:
    """{page_no: {id(word)...}} of repeated headers/footers and page numbers to exclude, and of a
    page's folio strip (folio_words)."""
    counts: Counter[str] = Counter()
    per_page = {}
    for p in pages:
        lines = _band_lines(p)
        per_page[p.number] = lines
        for sig in {_sig(t) for t, _ in lines}:
            counts[sig] += 1
    threshold = max(2, len(pages) // 2)
    sigs = list(counts)

    def repeated(sig: str) -> bool:
        if len(sig) < 4:
            return False
        n = sum(c for other, c in counts.items() if other == sig or
                (abs(len(other) - len(sig)) <= 3 and difflib.SequenceMatcher(None, sig, other).ratio() >= 0.88))
        return n >= threshold

    del sigs
    out: dict[int, set[int]] = {}
    for p in pages:
        ex: set[int] = set()
        for text, ln in per_page[p.number]:
            if (len(pages) >= 2 and repeated(_sig(text))) or _PAGE_NO.match(text.strip()):
                ex.update(id(w) for w in ln)
        out[p.number] = ex | folio_words(p)
    return out


def spread_fold(p: PageData, excluded: set[int]) -> tuple[float, float, float, float] | None:
    """Two pages printed side by side on one sheet (a report's spread): the page sets two page
    numbers in its top or bottom band (header_footer_words), consecutive ("30" | "31"), one in each
    half, level with each other. The fold between them: a line down the page's middle (see
    spread_order)."""
    nums = []
    for w in p.words:
        t = w.text.strip()
        if id(w) in excluded and t.isdigit() and len(t) <= 4:
            nums.append((int(t), w))
    mid = p.width / 2
    for a, wa in nums:
        for b, wb in nums:
            if b == a + 1 and wa.bbox[2] < mid < wb.bbox[0] and abs(wa.yc - wb.yc) <= max(wa.h, wb.h):
                return (mid - 1, 0.0, mid + 1, p.height)
    return None


def spread_order(elements: list, fold: tuple | None, dividers: list | None = None, boxes: list | None = None) -> list:
    """Reading order of a page; of a spread (spread_fold), one page at a time: the elements whose
    middle lies left of the fold, read as a page of their own (_order), then those right of it — the
    left page whole before the right one, its foot before the right page's top, each page read as
    it would be alone."""
    if not fold:
        return _steps_in_turn(_order(elements, dividers, boxes), boxes)
    mid = (fold[0] + fold[2]) / 2
    left = [e for e in elements if (e.bbox[0] + e.bbox[2]) / 2 < mid]
    right = [e for e in elements if (e.bbox[0] + e.bbox[2]) / 2 >= mid]
    return _steps_in_turn([e for half in (left, right) if half for e in _order(half, dividers, boxes)], boxes)


STEPS_MIN = 3     # a numbered process: at least this many steps, numbered 1, 2, 3, ...


def _step_heads(texts: list) -> list[tuple[int, "TextEl", "TextEl"]]:
    """(number, badge, title) of each step set as a lone number in its badge right before its
    title: one to BADGE_CHARS digits alone on a line, the title a block of words whose lines run
    level with the badge, beside it to its right, no further than BADGE_GAP of a line's height
    ("1" | "Identification of" / "ESG Topics"); or a title that opens with its number set apart
    from the words after it ("5  Review & Reassessment …", read with its badge as one block)."""
    out = []
    for e in texts:
        mark = _text(e).strip()
        if len(e.lines) == 1 and mark.isdigit() and len(mark) <= BADGE_CHARS:
            beside = [f for f in texts if f is not e and f.bbox[0] >= e.bbox[2] and len(_text(f).strip()) > BADGE_CHARS
                      and _letters(_text(f)) and f.bbox[1] < e.bbox[3] and f.bbox[3] > e.bbox[1]]
            f = min(beside, key=lambda f: f.bbox[0], default=None)
            if f is not None and f.bbox[0] - e.bbox[2] <= BADGE_GAP * (f.lines[0][0].bbox[3] - f.lines[0][0].bbox[1]):
                out.append((int(mark), e, f))
            continue
        first = e.lines[0]
        if len(first) >= 2 and first[0].text.isdigit() and len(first[0].text) <= BADGE_CHARS \
                and first[1].bbox[0] - first[0].bbox[2] > 0.5 * (first[1].size or first[1].h) and _letters(_text(e)):
            out.append((int(first[0].text), e, e))
    return out


def _steps_in_turn(order: list, boxes) -> list:
    """A drawn diagram of numbered steps read in number order: where the steps' titles each carry
    a lone step number (_step_heads), the numbers one run 1, 2, … N (STEPS_MIN or more, no gap, no
    number twice) and each title heads a drawn card of its own — a box whose top lies within the
    title's lines or just under them, as wide as the title or wider — each step (its number, its
    title, the card's contents) is read whole, in number order, in the places the steps take in
    the reading order. A cycle laid out round the page (1 at the left, 5 at the top right, 4 under
    it, 2 under 1, 3 at the foot) then reads 1, 2, 3, 4, 5, never as laid out.
    The diagram's drawing (DrawingEl: the drawn regions the steps are set on, which take none of
    their words) is shown once, whole: one picture over those regions and every step's card, set
    right before the first step."""
    texts = [e for e in order if isinstance(e, TextEl)]
    heads = _step_heads(texts)
    nums = sorted(n for n, _b, _t in heads)
    if len(heads) < STEPS_MIN or nums != list(range(1, len(heads) + 1)):
        return order
    steps = []
    claimed: set[int] = set()
    step_cards = []
    for n, badge, title in sorted(heads, key=lambda h: h[0]):
        lh = title.lines[0][0].bbox[3] - title.lines[0][0].bbox[1]
        cards = [b for b in boxes or [] if b[0] <= title.bbox[0] + 1 and b[2] >= title.bbox[2] - 1
                 and title.bbox[1] - 1 <= b[1] <= title.bbox[3] + lh and b[3] - b[1] > 2 * (title.bbox[3] - title.bbox[1])]
        if not cards:
            return order
        card = min(cards, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
        step_cards.append(card)
        members = [badge] + ([title] if title is not badge else []) + \
            [e for e in order if e is not badge and e is not title and not isinstance(e, DrawingEl)
             and _inside_box(e.bbox, card, 2.0)]
        if any(id(m) in claimed for m in members):
            return order
        claimed |= {id(m) for m in members}
        steps.append(members)
    at = sorted(k for k, e in enumerate(order) if id(e) in claimed)
    pos = {id(e): k for k, e in enumerate(order)}
    seq = [m for st in steps for m in st[:2 if st[1] is not st[0] else 1]
           + sorted(st[2 if st[1] is not st[0] else 1:], key=lambda e: pos[id(e)])]
    out = list(order)
    for k, e in zip(at, seq):
        out[k] = e
    drawn = [e for e in out if isinstance(e, DrawingEl) and any(
        min(e.bbox[2], c[2]) > max(e.bbox[0], c[0]) and min(e.bbox[3], c[3]) > max(e.bbox[1], c[1]) for c in step_cards)]
    if drawn:
        parts = [e.bbox for e in drawn] + step_cards
        whole = DrawingEl((min(b[0] for b in parts), min(b[1] for b in parts), max(b[2] for b in parts),
                           max(b[3] for b in parts)), extracted=False, labels=[], axis=[])
        out = [e for e in out if not any(e is d for d in drawn)]
        out.insert(next(k for k, e in enumerate(out) if id(e) in claimed), whole)
    return out


# ------------------------------------------------------------------ lines & segments


def group_lines(words: list[Word]) -> list[list[Word]]:
    """Cluster words into visual lines by vertical centre."""
    lines: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (w.yc, w.bbox[0])):
        for ln in reversed(lines[-6:]):
            ref = statistics.median(x.yc for x in ln)
            tol = 0.45 * min(w.h, statistics.median(x.h for x in ln))
            if abs(w.yc - ref) <= tol:
                ln.append(w)
                break
        else:
            lines.append([w])
    lines = [run for ln in lines for run in _runs(ln)]
    for ln in lines:
        ln.sort(key=lambda w: w.bbox[0])
    lines.sort(key=lambda ln: statistics.median(w.yc for w in ln))
    return lines


def _runs(line: list[Word]) -> list[list[Word]]:
    """A line's words, one list per run of text drawn on it. Two phrases drawn over each other
    within one line's height (a title bar's title set over a phrase left beside or under it)
    are two runs, each set on its own baseline: read left to right together they would be
    woven word by word into one line ("ROBUST FINANCIAL Track PERFORMANCE Record"). So when a
    word of one baseline is printed over a word of another (`_overprints`), each baseline's
    words are a line of their own; a line whose words don't overlap (superscripts, a bold or
    coloured word inline) stays one line. Words share a baseline when their bottom edges are
    within a fifth of the smaller word's height (a drop shadow's copy, a point or two off,
    shares it). Only words the page draws count (`Word.seq`, the text layer): an OCR reading's
    boxes are estimates, and a misread word's box can run over its neighbour's."""
    if len(line) < 2:
        return [line]
    groups: list[list[Word]] = []
    for w in sorted(line, key=lambda w: w.bbox[3]):
        if groups and w.bbox[3] - groups[-1][-1].bbox[3] <= 0.2 * min(w.h, groups[-1][-1].h):
            groups[-1].append(w)
        else:
            groups.append([w])
    if len(groups) < 2 or not any(_overprints(a, b) for i, g in enumerate(groups) for h in groups[i + 1:]
                                  for a in g for b in h if a.seq and b.seq and not a.invisible and not b.invisible):
        return [line]
    return groups


def _overprints(a: Word, b: Word) -> bool:
    """Two words printed over each other: their boxes overlap across by more than a fifth of the
    smaller one's height and up and down by more than half of it (words of one line are a space
    apart, so their boxes don't overlap across)."""
    across = min(a.bbox[2], b.bbox[2]) - max(a.bbox[0], b.bbox[0])
    down = min(a.bbox[3], b.bbox[3]) - max(a.bbox[1], b.bbox[1])
    h = min(a.h, b.h)
    return across > 0.2 * h and down > 0.5 * h


@dataclass
class Segment:
    words: list[Word]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def x0(self) -> float:
        return self.words[0].bbox[0]

    @property
    def x1(self) -> float:
        return self.words[-1].bbox[2]

    @property
    def y0(self) -> float:
        return min(w.bbox[1] for w in self.words)

    @property
    def y1(self) -> float:
        return max(w.bbox[3] for w in self.words)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y0, self.x1, self.y1)

    @property
    def is_numeric(self) -> bool:
        return is_numeric_cell(self.text)

    @property
    def is_nil(self) -> bool:
        return is_nil_cell(self.text)


_NUMERIC_LIKE = re.compile(r"^[(\-−–]?[₹$€£]?\d[\d,.\-–]*\)?\s?%?[*#^]?$")


def _without_mark(text: str) -> str:
    """A value without the direction mark printed before it ("▲ 16%", "▼17%", "↑10%"): the
    mark says which way the value moved; the cell is still that value's."""
    t = text.strip()
    k = 0
    while k < len(t) and (lead_mark(t[k]) or (k and t[k].isspace())):
        k += 1
    return t[k:] if k and k < len(t) else t


def _reference_mark(ch: str) -> bool:
    """A mark set after a value to refer to a note ("75309*", "12.4^"): punctuation or a symbol by
    its Unicode category. Not a closing bracket (Pe ends a negative "(12.4)"), not a dash (Pd: "1/-"
    is how a value is written, not a reference), and not a character a number is written with
    (the number parser itself reads "1.000" / "1,000"): "1." numbers a row, it is no value."""
    cat = unicodedata.category(ch)
    if ch.isalnum() or cat[0] not in "PS" or cat in ("Pe", "Pd"):
        return False
    return try_parse_number("1" + ch + "000") is None


def is_numeric_cell(text: str) -> bool:
    """Structural test: does this look like a table value? True also for OCR misreads
    such as '55-00' so a table isn't split; those still become figures that fail
    parsing and are flagged for mandatory review. A direction mark before the value
    ("▲ 16%") doesn't stop it being one."""
    t = _without_mark(text)
    if try_parse_number(t) is not None:
        return True
    # a reference mark after the value ("75309*", "12.4^"): trailing punctuation or symbols, by
    # their Unicode category, not a list of marks
    t2 = t
    while t2 and _reference_mark(t2[-1]):
        t2 = t2[:-1]
    if t2 != t and try_parse_number(t2) is not None:
        return True
    return bool(_NUMERIC_LIKE.match(t)) and sum(ch.isdigit() for ch in t) >= 2


def is_nil_cell(text: str) -> bool:
    """A value cell that says "nothing here": a dash or a run of dots set on its own ("–", "-",
    "…", "..."), as statements print a nil value. Only punctuation (Unicode dash and dot marks),
    no letters or digits, at most three marks."""
    t = text.strip()
    return 0 < len(t) <= 3 and all(unicodedata.category(ch) == "Pd" or ch in ".\u2026" for ch in t)


def split_segments(line: list[Word], gap: float) -> list[Segment]:
    segs: list[list[Word]] = [[line[0]]]
    # A line set justified spreads all its word spaces alike, wide or not ("… Officer in February
    # 2017 and" set to the column's width): three or more spaces within a quarter of each other,
    # on a line of words (two in three of them words, not numbers: a table's row of values is
    # set evenly too), are word spaces — a number among them is a word of the sentence.
    spaces = [b.bbox[0] - a.bbox[2] for a, b in zip(line, line[1:])]
    even = len(spaces) >= 3 and min(spaces) > 0 and max(spaces) <= 1.25 * min(spaces) \
        and 3 * sum(1 for w in line if any(ch.isalpha() for ch in w.text)) >= 2 * len(line)
    for w in line[1:]:
        prev = segs[-1][-1]
        g = w.bbox[0] - prev.bbox[2]
        # Numbers never share a segment with a neighbour across a column-sized gap,
        # and two numeric tokens side by side are always separate cells. Nor does a value (with
        # digits: a list dash "- Biscuits" is none) run on into words set more than a type size
        # away from it ("-17.0%     ITC Infotech, …": a note beside a table), a gap no word space is.
        # (Only between words set in one type size: a figure set at twice the size of the words
        # after it, "1  › ADR Delisting", is a numbered point or a key figure, not a table's cell,
        # and the column gap above decides it. Half again as large is no longer one size.)
        sa, sb = prev.size or prev.h, w.size or w.h
        size = max(sa, sb, 1.0)
        alike = max(sa, sb) < 1.5 * max(min(sa, sb), 1.0)
        # (a list mark opening its line keeps the word after it, a number too, when words follow:
        # "-  7 new kitchens opened"; a nil "-" in a table's row is no line's first word)
        k = line.index(w)
        # (and so does an item's number opening its line, "3." | "10,48,850 Ordinary Shares …": a
        # note's numeral, not a table's value cell)
        opens = len(segs) == 1 and len(segs[-1]) == 1 and prev.text.strip() \
            and (all(list_mark(ch) for ch in prev.text.strip()) or bool(_ENUMERATOR.match(prev.text.strip()))) \
            and k + 1 < len(line) and any(ch.isalpha() for ch in line[k + 1].text)
        # (nor is a dash set between words of a sentence a table's nil value: "Ind AS 116 – Leases,"
        # — a dash a word space from the words after it is the sentence's punctuation)
        dash = is_nil_cell(w.text) and k + 1 < len(line) and any(ch.isalpha() for ch in line[k + 1].text) \
            and line[k + 1].bbox[0] - w.bbox[2] <= g + 1
        if g > gap or (g > 4 and is_numeric_cell(prev.text) and is_numeric_cell(w.text) and not opens and not even and not dash) \
                or (alike and g > size and not opens and not even
                    and any(is_numeric_cell(x.text) and any(ch.isdigit() for ch in x.text) for x in (prev, w))):
            segs.append([w])
        else:
            segs[-1].append(w)
    return [Segment(s) for s in segs]


@dataclass
class Row:
    segments: list[Segment]

    @property
    def y0(self) -> float:
        return min(s.y0 for s in self.segments)

    @property
    def y1(self) -> float:
        return max(s.y1 for s in self.segments)

    @property
    def numeric(self) -> list[Segment]:
        """The row's values: its numeric pieces, not counting the number of its name (_item_number)."""
        return [s for k, s in enumerate(self.segments) if s.is_numeric and not _item_number(self.segments, k)]

    @property
    def text(self) -> str:
        return " ".join(s.text for s in self.segments)


def _item_number(segs: list[Segment], k: int) -> bool:
    """segs[k] numbers the row's name instead of being one of its values: a whole number (digits
    only, perhaps in brackets: no sign, decimal point, grouping or per cent, so no amount) set
    first on its line with the name right after it ("1  Non-current assets", "2  Segment Results",
    "(2)  The business groups comprise …"). A table's values are set right of the row's name, never
    before it, so this number is part of the name column; read as a value it would end the table
    at every numbered group, make a column of 1, 2, 3, or make a numbered note a table's row."""
    if k != 0 or len(segs) < 2:
        return False
    return bool(_WHOLE_NUMBER.fullmatch(segs[0].text.strip())) and _letters(segs[1].text) and not segs[1].is_numeric


_WHOLE_NUMBER = re.compile(r"\(?\d+\)?")


# ------------------------------------------------------------------ elements


@dataclass
class TableCell:
    words: list[Word]
    colspan: int = 1


@dataclass
class TableEl:
    bbox: tuple[float, float, float, float]
    anchors: list[float]                     # right edges of numeric columns
    header_rows: list[list[TableCell]]       # one list per header row, spans across numeric columns
    header_label_words: list[list[Word]]     # per column: all header words stacked (for col labels)
    rows: list[tuple[list[Word], list[list[Word] | None]]]   # (label words, cells per column)
    caption_words: list[Word] = field(default_factory=list)
    kind: str = "table"
    corner_words: list[Word] = field(default_factory=list)   # the PDF's own header over the row labels
    unplaced: int = 0                        # numbers in the value columns that found no free cell
    stray_rows: list[int] = field(default_factory=list)   # rows whose name took a value (see _build_table)
    side_rows: list = field(default_factory=list)          # notes set beside the table (see _find_tables): text
    group_starts: list[int] = field(default_factory=list)  # rows set apart from the row above: a new group (_group_starts)
    # a table drawn as boxes (box_tables): its rows grouped under a box set beside them, as
    # (first row, number of rows, the box's words); its values may carry their unit's words
    row_groups: list[tuple[int, int, list[Word]]] = field(default_factory=list)
    boxed: bool = False
    group_corner_words: list[Word] = field(default_factory=list)   # the column name over row_groups' names
    # a list of names each with its description, set in columns with a mark between ("Agri
    # Business  -  Agri commodities such as …"): its one value column holds words (_mark_tables)
    text_cells: bool = False
    # a ruled grid whose name column holds pictures, not words (a brand's logo on each row,
    # ruled_grid_tables): per body row, the cell's box when it holds a picture and no word
    row_pictures: list = field(default_factory=list)


@dataclass
class TextEl:
    kind: str                                # 'heading' | 'paragraph'
    lines: list[list[Word]]
    size: float
    list_level: int | None = None            # a list item: 0 for the outer list, 1 for one nested in it, …
    tile: int | None = None                  # a scanned slide's tile: its place, row by row (ocr_tiles)
    numbered: bool = False                   # a list item opened by its own number ("1.", "(2)"): _numbered_items
    follows: "TextEl | None" = None          # a figure read right after this heading (_figures_under_headings)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        ws = [w for ln in self.lines for w in ln]
        return (min(w.bbox[0] for w in ws), min(w.bbox[1] for w in ws),
                max(w.bbox[2] for w in ws), max(w.bbox[3] for w in ws))

    @property
    def words(self) -> list[Word]:
        return [w for ln in self.lines for w in ln]


@dataclass
class StatEl:
    """A KPI tile: a short label directly above its value (common on slides)."""
    label: list[Word]
    value: list[Word]
    kind: str = "stat"

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        ws = self.label + self.value
        return (min(w.bbox[0] for w in ws), min(w.bbox[1] for w in ws),
                max(w.bbox[2] for w in ws), max(w.bbox[3] for w in ws))


@dataclass
class ChartEl:
    bbox: tuple[float, float, float, float]
    extracted: bool
    labels: list[Word]                       # numeric data labels inside the chart
    axis: list[Word]                         # non-numeric/period labels inside the chart
    kind: str = "chart"
    title: list[Word] = field(default_factory=list)   # the line over all its values (a small chart's name)
    from_table: bool = False                 # a table that failed the checks, kept as it looks in the PDF
    from_image: bool = False                 # read from a picture on the page (not drawn shapes)


class DrawingEl(ChartEl):
    """A drawing whose words are the page's text (a diagram of numbered steps drawn as boxes of
    text, _step_diagram): shown as a picture, its words laid over it where they are printed, read
    in the page's order. It takes none of the words: they stay the page's text blocks."""


Element = TableEl | TextEl | ChartEl | StatEl


def _inside(w: Word, r: tuple[float, float, float, float]) -> bool:
    return r[0] <= w.xc <= r[2] and r[1] <= w.yc <= r[3]


def _label_continuations(inside: list[Word], outside: list[Word]) -> list[Word]:
    """Lines set right under a chart's own category labels that go on with them: a label set on
    two lines ("Global" over "Average") whose second line falls just past the chart's region.
    A line is taken only when every word of it stands under one of the chart's worded labels
    (its centre within the label's width), within half a line of it: a caption or a passage
    under the chart is wider than its labels, and stays the page's text."""
    out: list[Word] = []
    above = [w for w in inside if any(c.isalpha() for c in w.text)]
    rest = list(outside)
    while above and rest:
        took = []
        for ln in group_lines(rest):
            def under(w: Word) -> bool:
                # (lines set tight may overlap a little: a quarter of a line)
                return any(a.bbox[0] <= w.xc <= a.bbox[2] and -0.25 * a.h <= w.bbox[1] - a.bbox[3] <= 0.5 * a.h for a in above)
            if all(any(c.isalpha() for c in w.text) and under(w) for w in ln):
                took += ln
        if not took:
            break
        out += took
        above = took
        rest = [w for w in rest if w not in took]
    return out


# A number or letter (one or two characters) set this many times larger than the word beside it
# is set apart from it (the step a heading's type takes over body text, as
# page_titles.TITLE_SIZE): a step's numeral or a drop letter set large, not a word of its line.
TYPE_STEP = 1.25


def _set_large(a: Word, b: Word) -> bool:
    """`a` is a number or letter set large beside the word `b` (`TYPE_STEP`)."""
    return len(a.text) <= 2 and (a.size or a.h) >= TYPE_STEP * (b.size or b.h)


def _same_type(segs: list) -> list:
    """Each segment cut beside a number or letter set large in it (`_set_large`): a numeral set
    large in a drawn circle ("2" by "Connectivity of") is no word of the label beside it, so a
    run is a caption's or label's own words."""
    out = []
    for sg in segs:
        ws = sg.words
        cuts = [k for k in range(1, len(ws)) if _set_large(ws[k], ws[k - 1]) or _set_large(ws[k - 1], ws[k])]
        if not cuts:
            out.append(sg)
            continue
        for a, b in zip([0] + cuts, cuts + [len(ws)]):
            out.append(Segment(ws[a:b]))
    return out


# A passage: at least PASSAGE_LINES lines of PASSAGE_WORDS words or more, one under another at one
# left edge, a line apart (a paragraph, not a tile's or a chart's labels of a few words a line)
PASSAGE_LINES = 3
PASSAGE_WORDS = 4


def _holds_passage(words: list[Word]) -> bool:
    if not words:
        return False
    gap = max(14.0, 2.2 * statistics.median(w.h for w in words))
    runs = sorted((sg.words for ln in group_lines(words) for sg in split_segments(ln, gap) if len(sg.words) >= PASSAGE_WORDS),
                  key=lambda r: min(w.bbox[1] for w in r))
    for k, run in enumerate(runs):
        chain = [run]
        for nxt in runs[k + 1:]:
            last, h = chain[-1], max(w.h for w in chain[-1])
            if abs(nxt[0].bbox[0] - run[0].bbox[0]) <= h and 0 <= min(w.bbox[1] for w in nxt) - max(w.bbox[3] for w in last) <= h:
                chain.append(nxt)
        if len(chain) >= PASSAGE_LINES:
            return True
    return False


def _step_diagram(region: tuple, words: list[Word]) -> bool:
    """A drawn region that is a diagram of numbered steps, not a chart: it holds running text (a
    passage, _holds_passage), and every value standing alone in it is a step's number — one to
    BADGE_CHARS digits with a line of words running level with it right beside it, no further than
    BADGE_GAP of that line's height (its badge before its title, "1" | "Identification of" /
    "ESG Topics"); it holds at least one. A chart's values stand alone with no title beside them (its
    bars' values, a matrix's numbered dots), and a region with no value at all is left as it is."""
    inside = [w for w in words if _inside(w, region)]
    if not inside or not _holds_passage(inside):
        return False
    gap = max(14.0, 2.2 * statistics.median(w.h for w in inside))
    segs = [sg for ln in group_lines(inside) for sg in split_segments(ln, gap)]
    lone = [sg for sg in segs if sg.is_numeric]
    if not lone:
        return False
    for sg in lone:
        mark = sg.text.strip().rstrip(".)")
        if len(sg.words) != 1 or len(mark) > BADGE_CHARS or not mark.isdigit():
            return False
        # (a badge is centred on its title's lines: a line beside it running level with any of it)
        beside = [t for t in segs if t is not sg and t.x0 >= sg.x1 and _letters(t.text) and t.y0 < sg.y1 and t.y1 > sg.y0]
        t = min(beside, key=lambda t: t.x0, default=None)
        if t is None or t.x0 - sg.x1 > BADGE_GAP * (t.y1 - t.y0):
            return False
    return True


def _above_cards(region: tuple, words: list[Word], boxes) -> tuple:
    """A drawn chart's region whose foot runs through a card of text — a drawn box starting in the
    region's lower half and running on below it, more of it below the region than in it, with
    lines of words both inside the region and below it (a stakeholder card under a photo panel,
    its title and first points inside, the rest under it) — ends above that card, and above any
    box crossing the new foot in turn (the card's title tab): the card is the page's text, whole,
    never a picture cut off mid-card. The words below the region are the card's own only when set
    wholly inside it: a line running out across the box's foot (the next banner's label set over
    the edge of a strip of logos under a slide's title tiles) is no text the box holds, and a box
    with nothing of its own under the region is no card cut through."""
    x0, y0, x1, y1 = region
    moved = True
    while moved:
        moved = False
        for b in boxes or ():
            # (a card hanging out of the region's lower half, more of it below the region than in
            # it: a chart drawn inside a card, the card's top at the chart's, is the card's own)
            if not (y0 < b[1] < y1 < b[3] and b[0] < x1 and b[2] > x0) or b[1] < (region[1] + region[3]) / 2 \
                    or b[3] - y1 <= y1 - b[1]:
                continue
            inside = [w for w in words if b[0] <= w.xc <= b[2] and b[1] <= w.yc <= y1]
            # (a word's foot past the box's, beyond a point's rounding, is set across its edge)
            below = [w for w in words if b[0] <= w.xc <= b[2] and y1 < w.yc <= b[3] and w.bbox[3] <= b[3] + 1]
            if inside and below and b[1] - 1 > y0:
                y1 = b[1] - 1
                moved = True
                break
    return region if y1 == region[3] else (x0, y0, x1, y1)


def _cut_at_fold(region: tuple, fold: tuple, words: list[Word], boxes=()) -> tuple:
    """A drawn chart's region on a spread (spread_fold) that runs across the fold, its part on the
    other page holding a passage of that page's own running text, set free of any drawn box
    (_holds_passage: a drawing's shapes reaching under the next page's columns, cut out of sight
    by its frame): a chart is drawn on one page — the region is cut at the fold, to the page
    holding more of it, and the other page's text stays that page's. (Tiles of one design set
    across both pages, a few words a line, or a diagram across the spread whose passages sit in
    its own boxes, leave it whole.)"""
    mid = (fold[0] + fold[2]) / 2
    if not (region[0] < fold[0] and region[2] > fold[2]):
        return region
    left, right = (region[0], region[1], mid, region[3]), (mid, region[1], region[2], region[3])
    keep, other = (left, right) if mid - region[0] >= region[2] - mid else (right, left)
    free = [w for w in words if _inside(w, other) and not any(b[0] <= w.xc <= b[2] and b[1] <= w.yc <= b[3] for b in boxes)]
    return keep if _holds_passage(free) else region


def _whole_lines(region: tuple, words: list[Word], picture: bool, gap: float) -> tuple[tuple, list[Word]]:
    """(region, its words): a run of words on one line (a caption, a label) is a region's whole or
    not at all. A run that only partly falls in the region — some of its words' centres inside,
    some outside — is set across the region's edge, not on it: it stays the page's text, whole
    ("Median age among | the lowest in the world" is never cut into a paragraph and a chart's
    name). A picture's edge is where the picture ends: a run whose box crosses its top or bottom
    edge (by more than a tenth of the run's height, the rounding of a font's box, on both sides of
    it) is set across the edge too (a caption bar under a picture and its shadow), and the
    picture's area is pulled back to clear it, as the web page trims a picture that runs into
    text (render/elements._trim): its crop shows no slice of the caption. (A trim that would leave
    less than a third of the picture is not made.)"""
    inside = [w for w in words if _inside(w, region)]
    held = {id(w) for w in inside}
    out_ids: set[int] = set()
    x0, y0, x1, y1 = region

    def touches(w: Word) -> bool:
        return w.bbox[0] < region[2] and w.bbox[2] > region[0] and w.bbox[1] < region[3] and w.bbox[3] > region[1]
    for ln in group_lines(words):
        if not any(id(w) in held or (picture and touches(w)) for w in ln):
            continue
        for sg in _same_type(split_segments(ln, gap)):
            mine = [w for w in sg.words if id(w) in held]
            lo, hi = min(w.bbox[1] for w in sg.words), max(w.bbox[3] for w in sg.words)
            slack = 0.1 * (hi - lo)
            over = picture and any(touches(w) for w in sg.words)
            below = over and lo < region[3] - slack and hi > region[3] + slack
            above = over and lo < region[1] - slack and hi > region[1] + slack
            if not (below or above) and len(mine) == len(sg.words):
                continue
            out_ids.update(id(w) for w in mine)
            if below:
                y1 = min(y1, lo - 1)
            elif above:
                y0 = max(y0, hi + 1)
    # A line a heading or passage wraps onto, set at the region's top right under its long first
    # line outside it ("Q7. What has been ... over the last" / "decade?" over a chart), is that
    # line's: set in the same type (size, weight), starting where one of its words starts, at most
    # half a line below it, and holding no value. It stays the page's text with the line it ends.
    outside = group_lines([w for w in words if id(w) not in held])
    wrapped = 0.0
    for ln in group_lines(inside):
        mine = [w for w in ln if id(w) not in out_ids]
        if not mine or any(_is_label(w) for w in mine):
            continue
        top, h = min(w.bbox[1] for w in mine), max(w.h for w in mine)
        if top - region[1] > h:
            continue                                     # only a line at the region's top
        first = min(mine, key=lambda w: w.bbox[0])
        over = [o for o in outside if -0.25 * h <= top - max(w.bbox[3] for w in o) <= 0.5 * h]
        for o in over:
            lead = min(o, key=lambda w: w.bbox[0])
            if abs((lead.size or lead.h) - (first.size or first.h)) <= 0.5 and lead.bold == first.bold \
                    and max(w.bbox[2] for w in o) - lead.bbox[0] >= 0.6 * (region[2] - region[0]) \
                    and any(abs(w.bbox[0] - first.bbox[0]) <= h for w in o):
                out_ids.update(id(w) for w in mine)
                wrapped = max(wrapped, max(w.bbox[3] for w in mine) + 1)
                break
    # ...and, at the region's foot, the first line of a passage that runs on under it ("It gives me
    # great pleasure to present" / "ITC's 23rd Sustainability Report, …" under a photo's panel, in
    # the margin a drawn chart's region takes round its marks): set in the type of the lines under
    # it, at their left edge, the next line at most half a line below and at least one more after
    # it, words rather than values (a figure or two in a sentence: "FSA 3.0 Silver benchmark for").
    # It stays the page's text with the passage it opens, and so does a line of it over that one
    # (read from the foot up). (Each column's run of words on its own.)
    opened = region[3]
    runs_under = [sg.words for o in outside for sg in split_segments(o, gap)]
    freed: list[list[Word]] = []
    for sg in sorted((sg for ln in group_lines(inside) for sg in split_segments(ln, gap)),
                     key=lambda sg: -max(w.bbox[3] for w in sg.words)):
        mine = [w for w in sg.words if id(w) not in out_ids]
        if not mine or 4 * sum(1 for w in mine if _is_label(w)) > len(mine):
            continue
        bottom, h = max(w.bbox[3] for w in mine), max(w.h for w in mine)
        first = min(mine, key=lambda w: w.bbox[0])

        def next_line(above_bottom: float, lead_x: float):
            for o in runs_under + freed:
                lead = min(o, key=lambda w: w.bbox[0])
                if -0.25 * h <= min(w.bbox[1] for w in o) - above_bottom <= 0.5 * h and abs(lead.bbox[0] - lead_x) <= h \
                        and abs((lead.size or lead.h) - (first.size or first.h)) <= 0.5 and lead.bold == first.bold \
                        and 4 * sum(1 for w in o if _is_label(w)) <= len(o):
                    return o
            return None
        o1 = next_line(bottom, first.bbox[0])
        # (a line at the region's foot, or over a line of the passage already taken out)
        if o1 is not None and (region[3] - bottom <= h or any(o1 is f for f in freed)) \
                and next_line(max(w.bbox[3] for w in o1), first.bbox[0]) is not None:
            out_ids.update(id(w) for w in mine)
            opened = min(opened, min(w.bbox[1] for w in mine) - 1)
            freed.append(mine)
    if picture and (y0, y1) != (region[1], region[3]) and y1 - y0 >= (region[3] - region[1]) / 3:
        region = (x0, y0, x1, y1)
    if opened < region[3] and opened - region[1] >= (region[3] - region[1]) / 3:
        region = (region[0], region[1], region[2], opened)     # (its area ends over that line)
    if wrapped > region[1] and region[3] - wrapped >= (region[3] - region[1]) / 3:
        region = (region[0], wrapped, region[2], region[3])     # (its area starts under that line)
    return region, [w for w in inside if id(w) not in out_ids]


def _names_beside(region: tuple, words: list[Word], gap: float) -> tuple:
    """A chart's region taken out to the names set just left of its bars (a bar chart drawn
    across, its categories on the left, each on the line of its bar's value): a run of words
    ending within a column gap of the region, on a line whose value is inside the region, in a
    column of at least two such names (one line beside a chart may be the page's text)."""
    names = []
    for ln in group_lines(words):
        # the bar's value is the first thing on the line inside the chart (a bar holds no words
        # before its value): a line whose part inside opens with words is running text beside
        # it, a column of a passage set across a drawing that runs under the page
        ins = sorted((w for w in ln if _inside(w, region)), key=lambda w: w.bbox[0])
        if not ins or not any(ch.isdigit() for ch in ins[0].text):
            continue
        out = [w for w in ln if w.xc < region[0]]
        if not out:
            continue
        sg = split_segments(sorted(out, key=lambda w: w.bbox[0]), gap)[-1]
        if region[0] - gap <= sg.words[-1].bbox[2] and all(any(ch.isalpha() for ch in w.text) for w in sg.words):
            names.append(sg.words)
    if len(names) < 2:
        return region
    return (min(w.bbox[0] for ws in names for w in ws) - 2, region[1], region[2], region[3])


def _bar_names(inside: list[Word], outside: list[Word], region) -> list[Word]:
    """The names of bars that run across the page, set in a column just left of the chart's
    drawn area, each on the line of one of its values ("Facewash" ... "24"): the words left of
    the area on a value's line, the nearest within a word's height of the area's edge and the
    rest of the name running on leftwards as closely. Taken only when two or more lines have
    one and they end on one right edge (a column of names set flush against the bars); a
    passage beside a chart is ragged, wider, or kept a gutter away, and stays the page's text.
    The chart's top line (its name) carries on leftwards the same way when cut by the edge."""
    edge = region[0]
    named: list[list[Word]] = []
    lines = group_lines(inside)
    for k, ln in enumerate(lines):
        valued = any(_is_label(w) for w in ln)
        if not valued and k:
            continue
        top, bot = min(w.bbox[1] for w in ln), max(w.bbox[3] for w in ln)
        row = sorted((w for w in outside if w.xc < edge and top <= w.yc <= bot), key=lambda w: -w.bbox[2])
        reach = edge if valued else min(w.bbox[0] for w in ln)
        took: list[Word] = []
        for w in row:
            if reach - w.bbox[2] > w.h or not _letters(w.text) and valued:
                break
            took.append(w)
            reach = w.bbox[0]
        if took and valued:
            named.append(took)
        elif took and not any(_is_label(w) for w in took):
            named.append([None] + took)          # the chart's name, cut by the edge
    title = [ws[1:] for ws in named if ws[0] is None]
    rows = [ws for ws in named if ws[0] is not None]
    if len(rows) < 2 or max(ws[0].bbox[2] for ws in rows) - min(ws[0].bbox[2] for ws in rows) > min(ws[0].h for ws in rows):
        rows = []
    return [w for ws in title + rows for w in ws] if rows else []


def _real_chart_regions(regions: list, words: list[Word], frames: tuple | None = None, rules: list | None = None) -> list:
    """Coloured shapes also shade table headers and banded rows. A vector region is table
    shading, not a chart, when a table found on the whole page runs through it and most of
    that table's rows lie outside it (a chart's own data labels stay inside its region)."""
    if not regions or not words:
        return regions
    med_h = statistics.median(w.h for w in words)
    rows = [Row(split_segments(ln, max(14.0, 2.2 * med_h))) for ln in group_lines(words)]
    found = [(t, idxs) for t, idxs in _find_tables(rows, med_h, rules, frames) if len(idxs) >= 4]
    tables = [idxs for _t, idxs in found]
    # Tables that read as tables (names on the left, values lined up under column names): the
    # words of their rows.
    sound = [{id(w) for i in idxs for sg in rows[i].segments for w in sg.words} for t, idxs in found if not table_problems(t)]
    sound_rows = [idxs for t, idxs in found if not table_problems(t)]
    keep = []
    for r in regions:
        shading = False
        for idxs in tables:
            inside = sum(1 for i in idxs if rows[i].y0 >= r[1] - 2 and rows[i].y1 <= r[3] + 2)
            if 0 < inside <= len(idxs) / 2:
                shading = True
                break
        # A statement's year columns and its header shaded in bands (with the page's logo near
        # them, all one cluster of coloured shapes): most of the words over the shapes are a
        # sound table's. A chart's words are its own labels, not a table's rows.
        over = [w for w in words if _inside(w, r)]
        if not shading and over and any(2 * sum(1 for w in over if id(w) in ws) > len(over) for ws in sound):
            shading = True
        # One year's columns shaded (the second half of a lease table, its column names and values
        # on a tinted band): the shape cuts across a sound table's rows, each row's name and first
        # values outside it and its last values inside. A chart's region holds its own words whole.
        if not shading:
            for idxs in sound_rows:
                level = [i for i in idxs if rows[i].y0 >= r[1] - 2 and rows[i].y1 <= r[3] + 2 and rows[i].numeric]
                cut = [i for i in level if any(_inside(w, r) for sg in rows[i].numeric for w in sg.words)
                       and any(not _inside(w, r) for sg in rows[i].segments for w in sg.words)]
                if len(cut) >= 2 and 2 * len(cut) >= len([i for i in idxs if rows[i].numeric]):
                    shading = True
                    break
        if not shading:
            keep.append(r)
    return keep


def analyse_page(p: PageData, exclude: set[int], body_size: float) -> list[Element]:
    words = [w for w in p.words if id(w) not in exclude]
    elements: list[Element] = []

    # A table drawn as boxes, one short text in each, read first: its arrows and coloured bands
    # would otherwise be taken for a chart, its boxes drawn as images for pictures.
    boxed: set[int] = set()
    for tbl, ids in box_tables(words, p.boxes):
        elements.append(tbl)
        boxed |= ids
    # A two-column table of words in a drawn frame ("Buildings | 30-60 Years"), read the same way.
    for tbl, ids in framed_text_tables([w for w in words if id(w) not in boxed], p.boxes):
        elements.append(tbl)
        boxed |= ids
    # A table of words under a bold row of column names ("Name of the entity | Committee | Position").
    for tbl, ids in text_tables([w for w in words if id(w) not in boxed], p.dividers, p.rules, p.boxes):
        elements.append(tbl)
        boxed |= ids
    # A table drawn as a band of column names over its body, a column of words among its figures
    # (a directors' table: name, category, then their numbers), read by its columns.
    for tbl, ids in banded_tables([w for w in words if id(w) not in boxed], p.boxes):
        elements.append(tbl)
        boxed |= ids
    # Lists of names with their roles under title bars, side by side ("Audit Committee" …).
    for tbl, ids in titled_lists([w for w in words if id(w) not in boxed], p.boxes):
        elements.append(tbl)
        boxed |= ids
    # A grid of rules drawn cell by cell, its column names in bold over centred or left-set cells,
    # its first column perhaps pictures ("Brand" over logos): its pictures are its rows' names.
    held: list = []
    for tbl, ids in ruled_grid_tables([w for w in words if id(w) not in boxed], p.rules,
                                      list(p.logo_regions) + list(p.image_regions) + list(p.chart_regions)):
        elements.append(tbl)
        boxed |= ids
        held += tbl.row_pictures
    if held:
        # (the pictures in its name column are shown in its cells, never as pictures of their own)
        def in_cells(r) -> bool:
            return sum(_overlap((r[0], r[2]), (c[0], c[2])) * _overlap((r[1], r[3]), (c[1], c[3])) for c in held) \
                >= GRID_PICTURE * (r[2] - r[0]) * (r[3] - r[1])
        p = _replace(p, chart_regions=[r for r in p.chart_regions if not in_cells(r)],
                     image_regions=[r for r in p.image_regions if not in_cells(r)],
                     logo_regions=[r for r in p.logo_regions if not in_cells(r)])
    if boxed:
        def mostly_table(r) -> bool:
            over = [w for w in words if _inside(w, r)]
            tab = sum(1 for w in over if id(w) in boxed)
            if not over or not tab:
                return False
            # (a cluster of coloured shapes holding such a table and, round it, lines of running
            # text — the table's panel among the page's text boxes, a spread's half — is no chart
            # either: most of its words are the table's and running text's lines, GUTTER_LONG
            # words or more, where a chart's are short labels)
            gap = max(14.0, 2.2 * statistics.median(w.h for w in over))
            running = sum(len(sg.words) for ln in group_lines([w for w in over if id(w) not in boxed])
                          for sg in split_segments(ln, gap) if len(sg.words) >= GUTTER_LONG)
            return 2 * tab > len(over) or 2 * (tab + running) > len(over)
        p = _replace(p, chart_regions=[r for r in p.chart_regions if not mostly_table(r)],
                     image_regions=[r for r in p.image_regions if not mostly_table(r)])
        words = [w for w in words if id(w) not in boxed]

    # Charts first: words inside chart/image regions belong to the chart. A picture that holds
    # running text is a text box drawn as an image: its text is the page's text, not a label.
    vector = _real_chart_regions(p.chart_regions, words, (p.dividers or [], p.boxes or []), p.rules)
    fold = spread_fold(p, exclude)
    if fold:
        vector = [_cut_at_fold(r, fold, words, seen_boxes(p)) for r in vector]
    # A diagram of numbered steps drawn as boxes of text (each step's number in its badge before
    # its title, its passage under it) is the page's text, not a chart (_step_diagram); its drawing
    # is still shown, a picture that takes none of the words (DrawingEl, joined at the end)
    steps_drawn = [r for r in vector if _step_diagram(r, words)]
    vector = [r for r in vector if r not in steps_drawn]
    drawings = [DrawingEl(tuple(r[:4]), extracted=False, labels=[], axis=[]) for r in steps_drawn]
    # (nor does a drawn chart's region end inside a card of text running out under it: _above_cards)
    vector = [_above_cards(r, words, seen_boxes(p)) for r in vector]
    # Overlapping pictures are one picture (a banner set inside a text box, a picture laid on its
    # own shadow or frame): one region, judged and shown once — the rule the web page builder
    # uses for pictures (render/elements._merge), so no part of the page is shown twice.
    # (Not when the merged box holds words no picture of it holds: photos laid round a title set
    # in the gaps between them are a collage around the page's text, each photo judged alone.)
    pictures = []
    for g in merge_overlapping(p.image_regions):
        parts = [r for r in p.image_regions if _inside_box(r, g)]
        if len(parts) > 1 and any(_inside(w, g) and not any(_inside(w, r) for r in parts) for w in words):
            pictures += [r for r in parts if r not in pictures]
        else:
            pictures.append(g)
    # A picture that overlaps a chart drawn with shapes (the chart's plot set as an image under
    # its drawn bars, or the drawing over its picture) is that chart: one region, the two together.
    def _ov(a, b) -> float:
        return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))

    def _area(a) -> float:
        return (a[2] - a[0]) * (a[3] - a[1])
    # (A picture holding running text is a text box drawn as an image, not a chart's plot: a small
    # drawing set on it, such as a rule or an icon, never makes its text a chart's labels.)
    for k, v in enumerate(vector):
        mine = [g for g in pictures if _ov(g, v) >= 0.3 * min(_area(g), _area(v))
                and not _holds_prose([w for w in words if _inside(w, g)])]
        if mine:
            pictures = [g for g in pictures if g not in mine]
            vector[k] = (min([v[0]] + [g[0] for g in mine]), min([v[1]] + [g[1] for g in mine]),
                         max([v[2]] + [g[2] for g in mine]), max([v[3]] + [g[3] for g in mine]))
    prose = [g for g in pictures if _holds_prose([w for w in words if _inside(w, g)])]
    regions = [(r, False) for r in vector] + [(r, True) for r in pictures if r not in prose]
    seg_gap = max(14.0, 2.2 * statistics.median(w.h for w in words)) if words else 14.0
    for region, is_image in regions:
        # (a chart drawn as a picture has its values and axis set over its edge: its own, gathered
        # with it below, so its edge is not pulled back from them)
        chart_picture = is_image and any(_is_label(w) for w in words if _inside(w, region))
        if not is_image:
            region = _names_beside(region, words, seg_gap)
        region, inside = _whole_lines(region, words, is_image and not chart_picture, seg_gap)
        if not is_image:
            more = _label_continuations(inside, [w for w in words if not _inside(w, region)])
            if more:
                # the chart's area holds its labels whole (its picture is cut from this area)
                inside += more
                region = (min([region[0]] + [w.bbox[0] for w in more]), region[1],
                          max([region[2]] + [w.bbox[2] for w in more]), max([region[3]] + [w.bbox[3] + 2 for w in more]))
        if not is_image:
            more = _bar_names(inside, [w for w in words if not _inside(w, region)], region)
            if more:
                inside += more
                region = (min([region[0]] + [w.bbox[0] for w in more]), region[1], region[2], region[3])
        if chart_picture:
            # A chart drawn as a picture: its name, the value over its tallest bar and its axis
            # sit just outside the image. Take them in with the margin a vector chart's region
            # gets (pdf._chart_regions), never from another picture (a text box's words stay
            # its own) or chart.
            others = [r for r in vector + pictures if r != region]
            own = region
            region = (max(0.0, region[0] - 10), max(0.0, region[1] - 30),
                      min(p.width, region[2] + 10), min(p.height, region[3] + 30))
            # Only what reads as the chart's own labels comes in from round it: numbers, a row of
            # years or periods, and one short line just over it (its name). Running text beside
            # the picture, and text set at heading size, stays the page's text.
            near = [w for w in words if _inside(w, region) and not _inside(w, own) and not any(_inside(w, o) for o in others)
                    and not (body_size and (w.size or w.h) >= 1.25 * body_size)]
            # ...and only a run of words wholly in that margin: the end of a passage's line that
            # reaches into it ("...a progressive | improvement in margins during FY26." over the
            # chart) is set across its edge, and stays the page's text, whole (_whole_lines)
            near_ids = {id(w) for w in near}
            across = {id(w) for ln in group_lines([w for w in words if not _inside(w, own)])
                      for sg in split_segments(ln, seg_gap)
                      if any(id(w) in near_ids for w in sg.words) and not all(id(w) in near_ids for w in sg.words)
                      for w in sg.words}
            near = [w for w in near if id(w) not in across]
            taken_near = []
            name_taken = False
            for ln in group_lines(near):
                if all(_is_label(w) or _period_word(w.text) for w in ln):
                    taken_near += ln
                elif not name_taken and len(ln) <= 5 and max(w.bbox[3] for w in ln) <= own[1] + 2 \
                        and not _carries_on(ln, [w for w in words if not any(w is x for x in ln)]):
                    taken_near += ln
                    name_taken = True
            inside = [w for w in _whole_lines(own, words, False, seg_gap)[1] if not any(_inside(w, o) for o in others)] + taken_near
            # its area is the picture and the words it took round it — never the margin it looked
            # in, where the page's own text left round it would be cut into its picture too
            region = (min([own[0]] + [w.bbox[0] for w in taken_near]), min([own[1]] + [w.bbox[1] for w in taken_near]),
                      max([own[2]] + [w.bbox[2] for w in taken_near]), max([own[3]] + [w.bbox[3] for w in taken_near]))
        if not is_image and inside:
            # a chart drawn with shapes holds the words it took whole (its name, a value past
            # its last bar): its cut-out never clips them
            region = (min([region[0]] + [w.bbox[0] for w in inside]), min([region[1]] + [w.bbox[1] for w in inside]),
                      max([region[2]] + [w.bbox[2] for w in inside]), max([region[3]] + [w.bbox[3] for w in inside]))
        labels = [w for w in inside if _is_label(w)]
        ticks = _axis_ticks(labels, inside)          # "2020 2025 2030" under the bars name them
        labels = [w for w in labels if w not in ticks]
        axis = [w for w in inside if w not in labels]
        title = _chart_title(axis, labels)
        axis = [w for w in axis if w not in title]
        elements.append(ChartEl(region, extracted=bool(labels), labels=labels, axis=axis, title=title,
                                from_image=is_image))
        taken = {id(w) for w in inside}
        words = [w for w in words if id(w) not in taken]
    # A small chart's name set beside it on its left ("PBT", "Market Cap." in a box left of each
    # of three stacked charts): the only words left of the chart within the height of its
    # values and axis, one or two short lines with letters and no number, nearer the chart than
    # the page's edge. A column of text beside a chart is more than that, and stays the page's.
    for c in elements:
        if not isinstance(c, ChartEl) or c.title or not c.labels or c.from_table:
            continue
        own = c.labels + c.axis
        top, bottom = min(w.bbox[1] for w in own), max(w.bbox[3] for w in own)
        side = [w for w in words if w.bbox[2] <= c.bbox[0] and top <= w.yc <= bottom]
        if side and len(side) <= 4 and len(group_lines(side)) <= 2 and _letters(" ".join(w.text for w in side)) \
                and not any(ch.isdigit() for w in side for ch in w.text) \
                and c.bbox[0] - max(w.bbox[2] for w in side) < min(w.bbox[0] for w in side):
            c.title = [w for ln in group_lines(side) for w in ln]
            c.bbox = (min(w.bbox[0] for w in side), min(c.bbox[1], min(w.bbox[1] for w in side)),
                      c.bbox[2], max(c.bbox[3], max(w.bbox[3] for w in side)))
            named = {id(w) for w in side}
            words = [w for w in words if id(w) not in named]
    # A line set running up or down beside its box (pdf.text_layer_words) is a label of its own
    # where it stands, never merged into the lines read across the page.
    elements += [TextEl("paragraph", [[w]], w.size) for w in words if w.turned]
    words = [w for w in words if not w.turned]
    # A scanned slide's tiles (a figure with its label under it, three to a row): each tile is
    # read whole, tile by tile along each row — never line by line straight across the page,
    # which would put one tile's label after another tile's figure.
    # (A tile is set in the type of its label, its smallest line: its figure, set larger, never
    # makes it the page's title.)
    if p.method == "ocr":
        tile_els = []
        for k, t in enumerate(ocr_tiles(words)):
            lines = group_lines(t)
            tile_els.append(TextEl("paragraph", lines, min(statistics.median(w.size or w.h for w in ln) for ln in lines),
                                   tile=k))
        tiled = {id(w) for t in tile_els for w in t.words}
        elements += tile_els
        words = [w for w in words if id(w) not in tiled]
    if not words:
        return _order(elements + drawings, grid_dividers(p), seen_boxes(p))

    # A list whose bullets are small pictures (a red dot, a chevron) reads as a list: each such
    # picture is the mark of the line it opens (picture_marks)
    words = words + picture_marks(p.logo_regions, words)
    words = letter_marks(words)
    heights = [w.h for w in words]
    med_h = statistics.median(heights)
    gap = max(14.0, 2.2 * med_h)
    lines = group_lines(words)
    rows = [Row(split_segments(ln, gap)) for ln in lines]

    # Lists of names with their numbers set side by side (a contents page's columns): each run
    # of entries is a table of its own, its pieces taken off the lines the lists share, so the
    # lines are never read as one table across both lists (_paired_lists)
    for tbl, where in _paired_lists(rows, med_h):
        elements.append(tbl)
        for k, sg in where:
            rows[k].segments[:] = [s for s in rows[k].segments if s is not sg]
    rows = [r for r in rows if r.segments]

    used = [False] * len(rows)
    for tbl, idxs in _under_one_header(_find_tables(rows, med_h, p.rules, (p.dividers or [], p.boxes or [])), rows):
        if table_problems(tbl):
            # Its numbers don't line up into rows and columns (a chart's data labels, a
            # diagram): kept as it looks in the PDF, its numbers still checked one by one.
            tw = [w for i in idxs for sg in rows[i].segments for w in sg.words]
            labels = [w for w in tw if _is_label(w)]
            elements.append(ChartEl(tbl.bbox, extracted=bool(labels), labels=labels,
                                    axis=[w for w in tw if w not in labels], from_table=True))
        else:
            elements.append(tbl)
        for i in idxs:
            used[i] = True
        # a note set beside the table is the page's text, read after it
        rows.extend(tbl.side_rows)
        used.extend(False for _ in tbl.side_rows)
    for tbl, idxs in _mark_tables(rows, used, med_h):
        elements.append(tbl)
        for i in idxs:
            used[i] = True

    # KPI tiles: a short text label directly above a short numeric value.
    consumed: set[int] = set()
    _UNITISH = {"cr", "cr.", "crore", "lakh", "mn", "bn", "million", "billion", "%", "x", "bps"}

    def valueish(seg: Segment) -> bool:
        ws = [w.text.lower().strip(",.") for w in seg.words]
        if any(_URLISH.search(w) for w in ws):          # a wrapped link, not a KPI value
            return False
        return 1 <= len(ws) <= 3 and any(any(ch.isdigit() for ch in w) for w in ws) and \
            all(any(ch.isdigit() for ch in w) or w in _UNITISH for w in ws)

    def labelish(seg: Segment, carded: bool = False) -> bool:
        """A short label of words. One with a number in it ("12 ITC units met more than") only
        when it shares a drawn card with the value under it (`carded`): there it is that value's
        label, as the card sets them."""
        t = seg.text
        return 1 <= len(seg.words) <= 6 and (carded or not any(ch.isdigit() for ch in t)) and sum(ch.isalpha() for ch in t) >= 3 \
            and not _URLISH.search(t)

    def same_card(a: Segment, b: Segment) -> bool:
        r = box_round(a.bbox, p.boxes)
        return r is not None and r == box_round(b.bbox, p.boxes)

    def tile_label(ls: Segment, vseg: Segment) -> bool:
        """`ls` is the label of the value `vseg` under it: a short label starting where the value
        starts, set over it. Inside the drawn card they share, the label may touch the value, even
        overlap its top by a quarter of the label's height (a large value set right under its
        label); with no card round both, two lines set that close are one block of type (a title
        set over two lines, "Apple" / "2030"), never a label over its value."""
        carded = same_card(ls, vseg)
        lowest = -0.25 * (ls.y1 - ls.y0) if carded else 0.0
        return id(ls) not in consumed and labelish(ls, carded) and abs(ls.x0 - vseg.x0) < 25 \
            and lowest <= vseg.y0 - ls.y1 < 2.2 * max(w.h for w in vseg.words) \
            and not _apart_boxes(ls.bbox, vseg.bbox, p.boxes)

    def owned_above(j: int, ls: Segment, vseg: Segment) -> bool:
        """`ls` ends the name set under a value above it — a number over its name ("62-67" over
        "Creating Sustained / Economic Value", then "68-135" under that): the name's lines, stacked
        at its left edge, hang from that value, nearer to it than `ls` is to `vseg` under it. Then
        `ls` names the value above, never the one under it."""
        top, lh = ls, ls.y1 - ls.y0
        for k in range(j - 1, -1, -1):
            if rows[k].y1 < top.y0 - 3 * lh:
                break
            sg = next((s for s in rows[k].segments if abs(s.x0 - top.x0) < 25 and s.y1 <= top.y0 + 0.5 * lh), None)
            if sg is None:
                continue                         # (a line of another column)
            if valueish(sg):
                return top.y0 - sg.y1 < vseg.y0 - ls.y1
            if top.y0 - sg.y1 <= 0.5 * lh and abs((sg.y1 - sg.y0) - lh) <= 0.25 * lh:
                top = sg                         # a line of the same name, right over it
                continue
            return False                         # other words over the name: it hangs from no value
        return False

    for i, row in enumerate(rows):
        if used[i]:
            continue
        for vseg in row.segments:
            if id(vseg) in consumed or not valueish(vseg):
                continue
            # (a note's number heading its line, "(1)" a tab before "The Group's corporate
            # strategy …", is that note's number, never a value under the "Notes:" set over it)
            if vseg is row.segments[0] and len(row.segments) > 1 and _note_number_head(vseg, row.segments[1]):
                continue
            for j in range(i - 1, max(-1, i - 3), -1):
                if used[j]:
                    continue
                # (never across a drawn box's edge: a label in one framed card and a value in the
                # card under it are two cards' words, not one tile — _apart_boxes)
                # (nor the last line of the name hanging under a value above it: owned_above)
                cand = next((ls for ls in rows[j].segments if tile_label(ls, vseg) and not owned_above(j, ls, vseg)), None)
                if cand is not None:
                    elements.append(StatEl(cand.words, vseg.words))
                    consumed.update({id(cand), id(vseg)})
                    break
    rows = [Row([sg for sg in r.segments if id(sg) not in consumed]) for r in rows]
    used = [u or not r.segments for u, r in zip(used, rows)]

    # A bold numbered question ("Q5.", "Q14. (a)") is one heading even when the marker
    # and the question text sit far enough apart to split into two segments.
    for r in rows:
        if len(r.segments) > 1 and _QMARK.match(r.segments[0].text) and all(w.bold for sg in r.segments for w in sg.words):
            r.segments[:] = [Segment([w for sg in r.segments for w in sg.words])]

    # A small figure printed right before a line set larger ("100.00%" in 8 pt beside the 12 pt
    # "Meeting Details") belongs to the text next to it, not to that line: it is its own piece.
    for r in rows:
        k = 0
        while k < len(r.segments):
            sg = r.segments[k]
            rest_sizes = [w.size or w.h for w in sg.words if not is_numeric_cell(w.text)]
            lead = []
            for w in sg.words:
                if rest_sizes and is_numeric_cell(w.text) and (w.size or w.h) < 0.8 * statistics.median(rest_sizes):
                    lead.append(w)
                else:
                    break
            if lead and len(lead) < len(sg.words) and _letters(" ".join(w.text for w in sg.words[len(lead):])):
                r.segments[k:k + 1] = [Segment(lead), Segment(sg.words[len(lead):])]
                k += 1
            k += 1

    # A line split in two by a wide gap ("Q2 FY26 Highlights (UltraTech existing assets –"
    # | "166.76 Mtpa)") is one line when its first piece is unfinished and both are set alike.
    for r in rows:
        k = 0
        while k + 1 < len(r.segments):
            a, b = r.segments[k], r.segments[k + 1]
            sa = statistics.median(w.size or w.h for w in a.words)
            sb = statistics.median(w.size or w.h for w in b.words)
            if unfinished(a.text) and abs(sa - sb) <= 1.0 and b.x0 - a.x1 <= max(sa, sb):
                r.segments[k:k + 2] = [Segment(a.words + b.words)]
            else:
                k += 1
    # A note's number (or its reference mark, "#") set alone at the head of its line, its text a
    # tab away on the same line ("(2)" | "The business groups comprise …"), is that note's number:
    # one line with its text
    # (a tab of at most NUMBER_TAB type sizes; words follow it, set the same size)
    for i, r in enumerate(rows):
        if used[i] or len(r.segments) < 2:
            continue
        if _note_number_head(r.segments[0], r.segments[1]):
            r.segments[0:2] = [Segment(r.segments[0].words + r.segments[1].words)]
    # ...and so is such a mark set raised and smaller, read as a line of its own, right before the
    # first word of its note's line ("#" | "The figures for the preceding 3 months …"): it joins
    # that line (its middle within that line's height, its text within NUMBER_TAB type sizes)
    for i, r in enumerate(rows):
        if used[i] or len(r.segments) != 1 or len(r.segments[0].words) != 1:
            continue
        m = r.segments[0].words[0]
        mark = m.text.strip()
        if not mark or not (_ENUMERATOR.match(mark) or all(_note_mark(ch) for ch in mark)):
            continue
        for j in (i + 1, i - 1):
            if not 0 <= j < len(rows) or used[j] or not rows[j].segments:
                continue
            sg = min(rows[j].segments, key=lambda s: s.x0)
            first = sg.words[0]
            if first.bbox[1] - 0.5 <= m.yc <= first.bbox[3] + 0.5 and any(ch.isalpha() for ch in sg.text) \
                    and 0 <= first.bbox[0] - m.bbox[2] <= NUMBER_TAB * (first.size or first.h):
                rows[j].segments[rows[j].segments.index(sg)] = Segment([m] + sg.words)
                r.segments.clear()
                used[i] = True
                break

    # Text set in columns: a line piece that runs across a column gutter is cut at it, so each
    # column's lines make that column's paragraphs.
    left_words = [w for i, r in enumerate(rows) if not used[i] for sg in r.segments for w in sg.words]
    # (on a spread, each page's columns are its own: looked for page by page, as each page is read,
    # spread_order — never a channel running from one page's column into the other page's)
    halves = [left_words] if not fold else \
        [[w for w in left_words if w.xc < (fold[0] + fold[2]) / 2], [w for w in left_words if w.xc >= (fold[0] + fold[2]) / 2]]
    gutters = [g for half in halves if half for g in column_gutters(half, _obstacles(elements, half))]
    # (a line drawn down between two cells or columns, with no word across it, parts them as well:
    # "Gross Revenue | Net Revenue" either side of a KPI grid's line is two names, not one)
    for x0, y0, x1, y1 in p.dividers or []:
        if not any(w.bbox[0] < x1 and w.bbox[2] > x0 and w.bbox[1] < y1 and w.bbox[3] > y0 for w in left_words):
            gutters.append(_Drawn((x0 - 1, y0, x1 + 1, y1)))
    if gutters:
        for i, r in enumerate(rows):
            if not used[i]:
                r.segments[:] = [piece for sg in r.segments for piece in _split_at_gutters(sg, gutters)]
    # ...and so is one run across a line the PDF draws down between columns (a grid's or a
    # panel's divider, pdf._dividers), set apart there by more than a word space: the words on
    # each side are two cells' ("Gross Revenue" | "Net Revenue", each over its own tile), never
    # one phrase (a title set across the line with a word space at it stays whole)
    if p.dividers:
        for i, r in enumerate(rows):
            if not used[i]:
                r.segments[:] = [piece for sg in r.segments for piece in _split_at_dividers(sg, p.dividers)]

    # Remaining rows -> headings and paragraphs, per column.
    blocks: list[TextEl] = []
    open_blocks: list[TextEl] = []
    leading = _leading(rows, used) if p.method == "text_layer" else None
    refs = page_reference_marks(words)
    measures = _measures(rows, used, p.boxes, [tuple(e.bbox) for e in elements])
    # each line's gap to the line set right under it, alike (same left edge, same size)
    under_gap: dict[int, float] = {}
    for i in range(len(rows) - 1):
        if used[i] or used[i + 1]:
            continue
        for a in rows[i].segments:
            sa = statistics.median(w.size or w.h for w in a.words)
            nxt = next((c for c in rows[i + 1].segments if abs(_text_x(a.words) - _text_x(c.words)) < 3
                        and abs(statistics.median(w.size or w.h for w in c.words) - sa) <= 0.5), None)
            if nxt is not None:
                under_gap[id(a)] = nxt.y0 - a.y1

    def wraps_on(b: TextEl, seg: Segment, size: float) -> bool:
        """`seg` is the next line of paragraph `b` as the PDF spaces lines: under its text, set
        alike, no further below it than the page's own line spacing allows. A wider gap is the
        space the PDF puts between two paragraphs or two list items; a bullet starts an item."""
        last = b.lines[-1]
        gap = seg.y0 - max(w.bbox[3] for w in last)
        # a point's second line set back under its mark, not under its text ("▪ Creating 160
        # million" over "person days of employment" starting where the "▪" starts)
        hangs = len(b.lines) == 1 and _mark_of(last) is not None and abs(last[0].bbox[0] - seg.x0) < 3
        # (a centred label's lines start at different edges, centred on one axis: "Business
        # Transfer" / "Agreement" in a row label's cell)
        centred = abs((last[0].bbox[0] + last[-1].bbox[2]) / 2 - (seg.x0 + seg.x1) / 2) <= 0.25 * size \
            and seg.x1 - seg.x0 < last[-1].bbox[2] - last[0].bbox[0] + 2 * size
        # a numbered note's next line set under its text, the number hanging in the margin ("1." |
        # "The unaudited … reviewed by the Audit" over "Committee, and approved …")
        under = _numbered_text_x(last)
        hangs = hangs or (len(b.lines) == 1 and under is not None and abs(under - seg.x0) < 3)
        if (_bullet(seg.text) and not _dash_carries_on(b, seg, size)) \
                or (abs(_text_x(last) - seg.x0) >= 18 and not hangs and not centred) \
                or gap >= 1.2 * med_h \
                or abs(size - b.size) >= 1.5 or opens_note(seg.words, refs) or _hanging_mark(seg.words, last) \
                or _small_mark(seg.words) or _bold_label_opens(seg.words, last):
            return False
        # a line in a column doesn't carry on a line above that runs across the column's gutter
        # (a full-width note over the auditor's and the Board's blocks)
        if any(g[1] - 1 <= seg.y0 <= g[3] and max(w.bbox[3] for w in last) <= g[1] + 1
               and min(w.bbox[0] for w in last) < g[0] and max(w.bbox[2] for w in last) > g[2] for g in gutters):
            return False
        if ends_short([max(w.bbox[2] for w in ln) for ln in b.lines], seg.words, size, " ".join(w.text for w in last),
                      measures.get(id(seg), 0.0)):
            return False
        # a sentence ended at the line above, and this line set further under it than the line
        # under this one is set under it (by LEADING_STEP of the type size: "… integral part of
        # the Standalone Financial Statements." then, a step further down, "In terms of our report
        # attached" over its block's closer lines): a new paragraph starts here
        if _text(b).rstrip()[-1:] in ".!?" and id(seg) in under_gap and gap - under_gap[id(seg)] > LEADING_STEP * size:
            return False
        return leading is None or gap <= (leading + WRAP_SLACK) * max(size, b.size)

    for i, row in enumerate(rows):
        if used[i]:
            open_blocks = []
            continue
        for seg in row.segments:
            size = statistics.median(w.size or w.h for w in seg.words)
            # a line that starts in lower case carries on the text above it: never a heading
            is_heading = (_is_heading(seg, size, body_size, med_h)
                          or _labels_bar(seg, p.colour_bars, p.words, p.image_regions, body_size)) and not _starts_lower(seg.text)
            # nor does a line that wraps on from an unfinished line of words right above it, wider
            # than it, set the same size at the same left edge ("… Notebooks (20%+ growth) | Dairy
            # & Personal Wash" / "(high-teens growth)"): it is that paragraph's next line
            if is_heading and leading is not None and any(
                    b.kind == "paragraph" and abs(size - b.size) <= 0.5 and abs(_text_x(b.lines[-1]) - seg.x0) < 3
                    and _letters(" ".join(w.text for w in b.lines[-1])) and b.lines[-1][-1].bbox[2] > seg.x1
                    and not " ".join(w.text for w in b.lines[-1]).rstrip().endswith((".", "!", "?", ":", ";"))
                    and wraps_on(b, seg, size) for b in open_blocks):
                is_heading = False
            target = None
            if all(w.bold for w in seg.words) and not _QMARK.match(seg.text):
                # A question that wraps: bold continuation lines join the heading above.
                for b in open_blocks:
                    if b.kind == "heading" and _QMARK.match(b.lines[0][0].text) \
                            and not " ".join(w.text for w in b.lines[-1]).rstrip().endswith("?") \
                            and seg.y0 - max(w.bbox[3] for w in b.lines[-1]) < 1.2 * med_h \
                            and abs(size - b.size) < 1.5:
                        target = b
                        break
            if target is None and (is_heading or _starts_lower(seg.text)):
                # A heading set on two lines ("Staples, Convenience Foods and" / "Health &
                # Hygiene Products", "… build and re-" / "invent …") is one heading, never two.
                target = next((b for b in open_blocks if b.kind == "heading" and _heading_continues(b, seg, size, p.boxes)), None)
            if target is None and not is_heading:
                target = next((b for b in open_blocks if b.kind == "paragraph" and wraps_on(b, seg, size)), None)
            if target:
                target.lines.append(seg.words)
            else:
                b = TextEl("heading" if is_heading else "paragraph", [seg.words], size)
                blocks.append(b)
                open_blocks = [x for x in open_blocks if abs(x.lines[-1][0].bbox[0] - seg.x0) >= 18] + [b]
    _mark_lists(blocks)
    _numbered_items(blocks)
    _demote_labels(blocks, elements, p.boxes)
    _steps_alike(blocks)
    _figures_under_headings(blocks)
    elements.extend(blocks)
    return _order(elements + drawings, grid_dividers(p), seen_boxes(p))


# A tile's lines sit closer than this many text heights; the rows of tiles are set further apart.
TILE_ROW_GAP = 1.5
# Tiles side by side are set further apart than this many text heights (wider than a word space).
TILE_GUTTER = 2.0
# A tile is short: a figure and a label of a few lines — more is a column of text or a table's.
TILE_MAX_LINES = 5
TILE_MAX_WORDS = 15


def ocr_tiles(words: list[Word]) -> list[list[Word]]:
    """The tiles of a scanned slide, row by row and left to right: the words cut apart by the
    page's blank space alone — rows of tiles by the blank bands across them, the tiles of a row by
    the blank gutters down between them. A row is tiles only when it holds two or more, each a
    few short lines, mostly words (not a column of numbers, as a table's are), and at least
    one holds a figure (two figures side by side, each over its note, are tiles too)."""
    if len(words) < 4:
        return []
    h = statistics.median(w.h for w in words)

    def cuts(ws, lo, hi, gap):
        spans = sorted(((lo(w), hi(w), w) for w in ws), key=lambda t: (t[0], t[1]))
        groups, end = [], None
        for a, b, w in spans:
            if end is not None and a - end > gap:
                groups.append([])
            if not groups:
                groups.append([])
            groups[-1].append(w)
            end = b if end is None else max(end, b)
        return groups

    def digits(w) -> bool:
        return any(ch.isdigit() for ch in w.text)

    def tile(ws) -> bool:
        # (a column of a small table is mostly numbers; a tile is mostly words: its label)
        lines = group_lines(ws)
        letters = sum(ch.isalpha() for w in ws for ch in w.text)
        return len(lines) <= TILE_MAX_LINES and len(ws) <= TILE_MAX_WORDS and letters >= 3 \
            and 2 * sum(1 for w in ws if digits(w)) <= len(ws)

    out: list[list[Word]] = []
    for band in cuts(words, lambda w: w.bbox[1], lambda w: w.bbox[3], TILE_ROW_GAP * h):
        cols = cuts(band, lambda w: w.bbox[0], lambda w: w.bbox[2], TILE_GUTTER * h)
        if len(cols) >= 2 and all(tile(c) for c in cols) and any(digits(w) for c in cols for w in c):
            out += cols
    return out


def _tiles_in_turn(order: list) -> list:
    """A scanned slide's tiles read in their own order (row by row, ocr_tiles) in the places the
    page's reading order gives them."""
    tiles = sorted((e for e in order if getattr(e, "tile", None) is not None), key=lambda e: e.tile)
    if not tiles:
        return order
    ids = {id(t) for t in tiles}
    slots = [i for i, e in enumerate(order) if id(e) in ids]
    for i, t in zip(slots, tiles):
        order[i] = t
    return order


WRAP_SLACK = 0.5   # a line further below the one above than the page's line spacing plus half a line starts a new paragraph
LEADING_STEP = 0.2  # type sizes: lines spaced wider than the lines under them by more than this are set apart
SHORT_ROOM = 0.5   # room for a word space and a little more, in type sizes, before a line counts as ended short


def ends_short(rights: list[float], nxt: list[Word], size: float, last_text: str, reach: float = 0.0) -> bool:
    if not nxt:
        return False
    ws = sorted(nxt, key=lambda w: w.bbox[0])
    # (the next line's first two words: a layout program that balances a paragraph's lines may
    # carry one word over to the next line, never two)
    return short_line(rights, max([w.bbox[2] for w in nxt] + [reach]), ws[min(1, len(ws) - 1)].bbox[2] - ws[0].bbox[0],
                      " ".join(w.text for w in ws), size, last_text)


def _measures(rows: list[Row], used: list[bool], boxes: list | tuple = (), taken: list | tuple = ()) -> dict[int, float]:
    """{id(segment): how far right its text block reaches}: the lines set one under the other at
    one left edge (their text's start) in one type size, each within one and a half lines of the
    one above, are one block, and the widest of them is the block's measure — how far any of its
    lines could run before it must wrap. A block set under a title bar of its own (_bar_reach:
    "Executive Directors" over the names of the directors, one a line) could run as far as the
    bar does: the bar marks out the column its block is set in."""
    segs = sorted(((sg, statistics.median(w.size or w.h for w in sg.words)) for i, r in enumerate(rows) if not used[i]
                   for sg in r.segments), key=lambda t: t[0].y0)
    runs: list[list] = []
    for sg, size in segs:
        x = _text_x(sg.words)
        run = next((r for r in reversed(runs) if abs(r[0] - x) <= 0.5 * size and abs(r[1] - size) <= 0.5
                    and -0.3 * size <= sg.y0 - r[2] <= 1.5 * size), None)
        if run is None:
            run = [x, size, sg.y1, sg.x1, []]
            runs.append(run)
        run[2], run[3] = sg.y1, max(run[3], sg.x1)
        run[4].append(sg)
    if boxes:
        for k, reach in _bar_reach(runs, boxes, [sg for sg, _ in segs], taken).items():
            runs[k][3] = max(runs[k][3], reach)
    return {id(sg): r[3] for r in runs for sg in r[4]}


BAR_LINES = 2.0   # a title bar is at most this many of its title's line heights tall (one line and its padding)


def _bar_reach(runs: list[list], boxes: list | tuple, segs: list[Segment], taken: list | tuple) -> dict[int, float]:
    """{index of a block (a _measures run: its text's left edge, type size, bottom, measure,
    lines): the right edge of the title bar it is set under}. A title bar: a drawn box that holds
    one line of text (the title) and nothing else, about one line high (BAR_LINES), with one block of two or more lines right under
    it (its top within one and a half of its lines below the bar's foot, as a heading sits over its
    text), set within its span and starting where the title starts (within a type size), with
    nothing else set beside the block before the bar's right edge. The bar marks out the block's
    column: its lines could run that far. Not when the block already fills its bar (it reaches
    within a word space, SHORT_ROOM, of the bar's edge: prose set to the bar's width measures
    itself). Two blocks side by side under one bar (a list of names in two columns) are left as
    they are: read one a line, the columns' lines, level with each other, would be read across
    the rows, as a table's, and the columns' order lost."""
    out: dict[int, float] = {}
    for b in boxes:
        inside = [sg for sg in segs if b[0] <= (sg.x0 + sg.x1) / 2 <= b[2] and b[1] <= (sg.y0 + sg.y1) / 2 <= b[3]]
        # (a bar is about one line high: a photo's box with a label tab set on its foot holds one
        # line too, but most of it is the photo)
        if len(inside) != 1 or b[3] - b[1] > BAR_LINES * (inside[0].y1 - inside[0].y0):
            continue
        hx = _text_x(inside[0].words)
        under = [k for k, r in enumerate(runs) if len(r[4]) >= 2 and b[0] <= r[0] and r[3] <= b[2]
                 and r[0] >= hx - r[1] and 0 <= min(sg.y0 for sg in r[4]) - b[3] <= 1.5 * r[1]]
        if len(under) != 1:
            continue
        x, size, bottom, right, lines = runs[under[0]]
        if abs(x - hx) > size or b[2] - right <= SHORT_ROOM * size:
            continue
        top = min(sg.y0 for sg in lines)
        own = {id(sg) for sg in lines}
        if any(id(sg) not in own and sg.y0 < bottom and sg.y1 > top and x < sg.x1 and sg.x0 < b[2] for sg in segs) \
                or any(t[1] < bottom and t[3] > top and x < t[2] and t[0] < b[2] for t in taken):
            continue
        out[under[0]] = b[2]
    return out


_ENUMERATOR = re.compile(r"^\(?(\d{1,2}|[a-z]|[ivx]{1,4})[.)]$")
NUMBER_TAB = 5.0      # type sizes: the widest tab a note's number is set from its text with (a column gap is wider)


def _note_number_head(a: Segment, b: Segment) -> bool:
    """`a` is a note's number (or its reference mark, "#") set alone at the head of its line, its
    text `b` a tab away on the same line ("(2)" | "The business groups comprise …"): a tab of at
    most NUMBER_TAB type sizes, and words that follow it set the same size."""
    sa, sb = a.words[0].size or a.words[0].h, b.words[0].size or b.words[0].h
    mark = a.text.strip()
    return len(a.words) == 1 and bool(mark) and bool(_ENUMERATOR.match(mark) or all(_note_mark(ch) for ch in mark)) \
        and any(ch.isalpha() for ch in b.text) \
        and abs(sa - sb) <= 0.5 and 0 < b.x0 - a.x1 <= NUMBER_TAB * max(sa, sb)


def page_reference_marks(words: list[Word]) -> set[str]:
    """The marks the page sets after a word or a value to refer to a note ("Per Share (Rs.) *",
    "2016-17^^", "Gross Sales Value$"): a run of reference marks (_reference_mark) ending a word
    after a letter, digit or bracket, or standing alone after another word on its line."""
    out: set[str] = set()
    for ln in group_lines(words):
        ln = sorted(ln, key=lambda w: w.bbox[0])
        for k, w in enumerate(ln):
            t = w.text.strip()
            j = len(t)
            while j > 0 and _note_mark(t[j - 1]):
                j -= 1
            # (a mark standing alone counts where it ends its run of words — "(Rs.) *" before the
            # row's values — not between two words, where it joins them: "Energy & Water")
            alone_at_end = j == 0 and k > 0 and (k + 1 == len(ln) or ln[k + 1].bbox[0] - w.bbox[2] > 2 * (w.size or w.h))
            if j < len(t) and ((j > 0 and (t[j - 1].isalnum() or t[j - 1] == ")")) or alone_at_end):
                out.add(t[j:])
    return out


def opens_note(line: list[Word], refs: set[str] = frozenset()) -> bool:
    """A line opened by a note's reference mark — one the page sets after a word or value to
    refer to it (page_reference_marks: "* Refer note 4", "^^ Figures are restated", "$ Gross
    Sales Value") — or by an item's number or letter ("3. Net Cash Flow", "a. for assets
    acquired", "(ii) Cash flow hedges"), then words: a note or an item of its own, never the
    wrapped line of the text above."""
    if len(line) < 2:
        return False
    first, nxt = line[0].text.strip(), line[1].text.strip()
    if not first or not nxt or not nxt[0].isalpha():
        return False
    if _ENUMERATOR.match(first):
        return True
    k = 0
    while k < len(first) and _note_mark(first[k]):
        k += 1
    return k > 0 and first[:k] in refs and (k == len(first) or first[k].isalpha())


def _hanging_mark(line: list[Word], above: list[Word]) -> bool:
    """A line opened by a note's mark alone ("#", "*", "**"), set out to the left of the text above
    it, its words starting where that text starts (a hanging indent: "# Additional Tier 1 bonds…"
    under the lines of the note before): a note of its own."""
    if len(line) < 2 or not above:
        return False
    first = line[0].text.strip()
    return bool(first) and all(_note_mark(ch) for ch in first) and line[1].text[:1].isalpha() \
        and line[0].bbox[0] < above[0].bbox[0] - 1 and abs(line[1].bbox[0] - above[0].bbox[0]) <= 2


LABEL_WORDS = 8      # words, at most, of a bold label opening a definition ("Retained Earnings:")


def _bold_label_opens(line: list[Word], above: list[Word]) -> bool:
    """A line opened by a label set in bold and ending in a colon ("Debt Instruments through Other
    Comprehensive Income:"), then words in the body's type, under a line ending a sentence in the
    body's type: a definition of its own, never the wrapped line of the one above (a list of
    reserves defined one after another, each in its own paragraph)."""
    if len(line) < 2 or not above or not line[0].bold or above[-1].bold:
        return False
    k = next((i for i, w in enumerate(line[:LABEL_WORDS]) if not w.bold), None)
    if not k or k >= len(line) or not line[k - 1].text.rstrip().endswith(":"):
        return False
    return above[-1].text.rstrip().endswith((".", "!", "?"))


MARK_SMALLER = 0.5   # points: a mark set this much smaller than the words after it is a reference mark


def _small_mark(line: list[Word]) -> bool:
    """A line opened by a mark set alone (no letter or digit in it) in type smaller than the words
    after it — a note's reference mark set small, whatever the mark ("#", "&" over "& includes Nil
    …") — then words: a note of its own, never the wrapped line of the text above. (A mark set at
    the words' own size, "& Sustainability", joins them.)"""
    if len(line) < 2:
        return False
    first, nxt = line[0].text.strip(), line[1].text.strip()
    return bool(first) and bool(nxt) and nxt[0].isalpha() and not any(ch.isalnum() for ch in first) \
        and bool(line[0].size) and bool(line[1].size) and line[0].size <= line[1].size - MARK_SMALLER


def _note_mark(ch: str) -> bool:
    """A reference mark (_reference_mark) that neither quotes nor joins words: a quote or an
    apostrophe opens or closes a quoted phrase ("'Reasonable Level' as per …"), an ampersand or a
    slash joins two words ("… Climate Action" / "& Sustainability", "and" / "/ or"); none refers
    to a note. (Told by the Unicode name of the character, as _em_dash is.)"""
    return _reference_mark(ch) and unicodedata.category(ch) not in ("Pi", "Pf", "Ps") \
        and not any(n in unicodedata.name(ch, "") for n in ("QUOTATION", "APOSTROPHE", "AMPERSAND", "SOLIDUS"))


def short_line(rights: list[float], next_right: float, first_width: float, next_text: str, size: float,
               last_text: str) -> bool:
    """The line above (its right edge `rights[-1]`; `rights` are the right edges of its
    paragraph's lines so far) ended short of where its paragraph's lines reach — the widest of
    them and of the next line `nxt` — by more than the next line's first words (`first_width`) and
    a word space (SHORT_ROOM): they would have fitted on it, so the PDF broke the line on purpose and the
    next line is no wrap of it but a line of its own (a definition, a note, an item of a list set
    one a line). Not when the next line goes on in lower case, nor when the line above stops
    unfinished (on a connector, a comma, an open bracket): a line broken by hand mid-phrase; nor
    after a label ending in a colon, whose value is the next line."""
    lead = next((ch for ch in next_text if ch.isalpha()), "")
    if not rights or not next_text.strip() or lead.islower() or unfinished(last_text) \
            or not any(ch.isalnum() for ch in last_text) or last_text.rstrip().endswith(":"):
        # (a mark set alone, raised over its note's first line, opens it; a label ending in a colon
        # — "Headquarters:" over "Kolkata (West Bengal)" — is one item with the value under it)
        return False
    return max(rights + [next_right]) - rights[-1] > first_width + SHORT_ROOM * size


def _text_x(line: list[Word]) -> float:
    """Where a line's text starts: after its bullet mark, when it has one ("▪" | "Sharp …"), or
    after a number or letter set large at its head (`_set_large`: "1" | "AI Strategy and" over
    "Engineering", a step's numeral beside its name, the name's next line under the name)."""
    k = 0
    while k + 1 < len(line) and all(list_mark(ch) for ch in line[k].text):
        k += 1
    if k + 1 < len(line) and _set_large(line[k], line[k + 1]):
        k += 1
    return line[k].bbox[0]


def _leading(rows: list[Row], used: list[bool]) -> float | None:
    """The page's own line spacing, as a share of the type size: the tightest gap between two
    lines set alike, one right under the other at the same left edge (a paragraph's wrapped
    lines). None when no two lines are set that way."""
    best = None
    for i in range(len(rows) - 1):
        if used[i] or used[i + 1]:
            continue
        for a in rows[i].segments:
            sa = statistics.median(w.size or w.h for w in a.words)
            for b in rows[i + 1].segments:
                sb = statistics.median(w.size or w.h for w in b.words)
                if abs(_text_x(a.words) - _text_x(b.words)) < 3 and abs(sa - sb) <= 0.5 and not _bullet(b.text):
                    gap = (b.y0 - a.y1) / max(sa, 1.0)
                    if gap >= -0.3 and (best is None or gap < best):
                        best = gap
    return None if best is None else max(0.0, best)


LIST_INDENT = 0.9        # points with the same mark starting within this many type sizes of each other are at one level
LIST_INDENT_OTHER = 0.4  # points with different marks (▪ and –) are at one level only this close


def _dash_carries_on(b: "TextEl", seg: Segment, size: float) -> bool:
    """A line opened by a dash that carries on the sentence above ("… audited by independent
    External Auditors" / "– Messrs. S R B C & CO LLP. ITC has …"), not a list's point: the text
    above is no dash-led point itself and has two lines or more, its last line runs to the
    paragraph's full width and stops mid-phrase (no closing punctuation), and the dash starts
    where that line starts."""
    lead = seg.text.lstrip()[:1]
    if not lead or unicodedata.category(lead) != "Pd":
        return False
    # (a dash set where the point above has its words — not out at its mark — and going on in
    # lower case after a line that closes nothing: "- Direct sourcing … (… Rural Services)" /
    # "– a crop-agnostic platform, has …" is that point's sentence going on, however few its lines)
    rest = seg.text.lstrip()[1:].lstrip()
    above = " ".join(w.text for w in b.lines[-1]).rstrip()
    if rest[:1].islower() and above and not above.endswith((".", "!", "?", ":", ";", ",")) \
            and _bullet(" ".join(w.text for w in b.lines[0])) and abs(seg.x0 - _text_x(b.lines[0])) < 3:
        return True
    if len(b.lines) < 2 or _bullet(" ".join(w.text for w in b.lines[0])):
        return False                             # (one line above: no width to tell a wrap by)
    last = b.lines[-1]
    text = " ".join(w.text for w in last).rstrip()
    full = max(w.bbox[2] for ln in b.lines for w in ln)
    return abs(seg.x0 - last[0].bbox[0]) < 3 and not text.endswith((".", "!", "?", ":", ";")) \
        and max(w.bbox[2] for w in last) >= full - 2 * size


def _numbered_text_x(line: list[Word]) -> float | None:
    """Where the text of a line opened by an item's number ("1.", "(2)", "a)") or a note's mark
    ("#") starts, when the number is set apart from it — wider than a word space (a tab to the
    note's text) — else None."""
    if len(line) < 2:
        return None
    k = 1
    head = line[0].text.strip()
    if len(line) > 2 and line[1].text.strip() in (".", ")") and line[1].bbox[0] - line[0].bbox[2] < 1.0:
        head, k = head + line[1].text.strip(), 2          # "1" "." read as two words
    if not (_ENUMERATOR.match(head) or head and all(_note_mark(ch) for ch in head)) \
            or not any(ch.isalpha() for w in line[k:] for ch in w.text):
        return None
    size = line[k].size or line[k].h
    return line[k].bbox[0] if line[k].bbox[0] - line[k - 1].bbox[2] > 0.6 * size else None


def _mark_of(line: list[Word]) -> str | None:
    """The bullet mark a list line opens with ("▪", "–"), or None."""
    t = line[0].text if line else ""
    return t if len(line) > 1 and t and all(list_mark(ch) for ch in t) else None


def list_indents(items: list[tuple[float, str | None, float]]) -> list[int]:
    """Each list item's level, from (where its text starts, its mark, its type size): the rank of
    its indent among the list's indents. Points with the same mark set a little apart ("▪ Fresh
    Food" a few points right of "▪ Paperboards") are one indent; a point with another mark (a dash
    under a square) is its own indent as soon as it starts clearly apart."""
    cl: list[tuple[float, str | None]] = []
    for x, mark, size in items:
        if not any(abs(x - v) <= (LIST_INDENT if mark == m else LIST_INDENT_OTHER) * size for v, m in cl):
            cl.append((x, mark))
    xs = sorted(cl)

    def level(x: float, mark: str | None, size: float) -> int:
        near = [i for i, (v, m) in enumerate(xs) if abs(x - v) <= (LIST_INDENT if mark == m else LIST_INDENT_OTHER) * size]
        return min(near or range(len(xs)), key=lambda i: (xs[i][1] != mark, abs(xs[i][0] - x)))
    return [level(*it) for it in items]


def list_depths(levels: list[int]) -> list[int]:
    """How deep each item of a list is drawn (0 = the outer list), from its level (the rank of
    its indent): a deeper indent opens a list inside the item before it, one step at a time; a
    shallower one goes back to the list at that indent, or, when no list was opened at exactly
    that indent, carries on the one it falls inside (levels 0, 2, 1 draw at depths 0, 1, 1)."""
    stack: list[int] = []
    out: list[int] = []
    for lv in levels:
        while stack and stack[-1] > lv:
            if len(stack) >= 2 and stack[-2] < lv:
                stack[-1] = lv
                break
            stack.pop()
        if not stack or stack[-1] < lv:
            stack.append(lv)
        out.append(len(stack) - 1)
    return out


_ITEM_NO = re.compile(r"^\(?(\d{1,2})[.)]$")
NUMBERED_MIN = 2   # notes numbered one after another: at least this many make a numbered list


def _item_no(line: list[Word]) -> int | None:
    """The number opening a line as a numbered item's ("1.", "(2)"), when it is set apart from the
    item's text (_numbered_text_x: a hanging number), else None."""
    if _numbered_text_x(line) is None:
        return None
    head = line[0].text.strip()
    if len(line) > 2 and line[1].text.strip() in (".", ")") and line[1].bbox[0] - line[0].bbox[2] < 1.0:
        head += line[1].text.strip()
    m = _ITEM_NO.match(head)
    return int(m.group(1)) if m else None


def _numbered_items(blocks: list[TextEl]) -> None:
    """Notes numbered one after another ("1. The unaudited …", "2. The continuing …"; "(1)",
    "(2)"): paragraphs each opened by its number set apart from its text (a hanging number), at
    one left edge, one under the other: when their numbers go up one by one, NUMBERED_MIN or more,
    a numbered list — each an item of its own, its number kept as printed. Numbers that skip or
    start again ("1, 2, 5", a second "1.") are no list: the paragraphs stay as they are. A
    paragraph set under an item at its text's edge (the item going on in a second paragraph) is
    part of the run. Not a list already."""
    paras = sorted((b for b in blocks if b.kind == "paragraph" and b.list_level is None),
                   key=lambda b: (b.bbox[1], b.bbox[0]))
    run: list[tuple[TextEl, int]] = []
    bottom = [0.0]                       # the foot of the run's last paragraph (an item or its text going on)

    def close() -> None:
        nums = [n for _b, n in run]
        if len(run) >= NUMBERED_MIN and all(b == a + 1 for a, b in zip(nums, nums[1:])):
            for b, _n in run:
                b.list_level, b.numbered = 0, True
        run.clear()

    for b in paras:
        n = _item_no(b.lines[0])
        left = b.bbox[0]
        near = bool(run) and b.bbox[1] - bottom[0] < 4 * max(b.size, 1.0)
        if n is not None and near and abs(left - run[-1][0].bbox[0]) <= 3:
            run.append((b, n))
        elif n is not None:
            close()
            run.append((b, n))
        elif near and left > run[-1][0].bbox[0] + 3:
            pass                         # (the item above going on, set at its text's edge)
        else:
            close()
            continue
        bottom[0] = b.bbox[3]
    close()


def _mark_lists(blocks: list[TextEl]) -> None:
    """Bullet points and the points nested under them, as list items with their level. A list
    starts at a paragraph that opens with a bullet mark. It goes on through the paragraphs right
    under it: more bullets at or right of its first mark, and lines indented under its first
    item's text (sub-points whose mark the PDF draws as a shape or a dash it doesn't give as
    text). Each item's level is the rank of where its text starts among the list's indents."""
    paras = sorted((b for b in blocks if b.kind == "paragraph" or not _QMARK.match(_text(b))), key=lambda b: (b.bbox[1], b.bbox[0]))
    done: set[int] = set()
    for k, first in enumerate(paras):
        if id(first) in done or first.kind != "paragraph" or not _bullet(_text(first)):
            continue
        run = [first]
        left, right = first.bbox[0], first.bbox[2]
        indent = _text_x(first.lines[0])
        for nb in paras[k + 1:]:
            if id(nb) in done:
                continue
            if nb.bbox[0] >= right or nb.bbox[2] <= left:
                continue                              # another column's text
            prev = run[-1]
            gap = nb.bbox[1] - prev.bbox[3]
            lh = max(prev.size, nb.size, 1.0)
            bullet = bool(_bullet(_text(nb)))
            # an item starts at most one indent step right of the deepest item so far: a line set
            # far further right (a centred heading under the list) is not one of its points
            deepest = max(_text_x(b.lines[0]) for b in run)
            if gap > 2.5 * lh or gap < -0.3 * lh or nb.bbox[0] < left - 3 \
                    or (not bullet and _text_x(nb.lines[0]) <= indent + 0.3 * lh) \
                    or nb.bbox[0] > deepest + 3 * lh:
                break
            # a bold line indented under the list's first item, set no larger than it, is one of
            # its points, not a heading ("Consolidated Revenue up 19% YoY" under "▪ FMCG Others")
            if nb.kind == "heading" and nb.size > first.size + 0.5:
                break
            nb.kind = "paragraph"
            run.append(nb)
            right = max(right, nb.bbox[2])
        indents = list_indents([(_text_x(b.lines[0]), _mark_of(b.lines[0]), b.size) for b in run])
        for b, lv in zip(run, indents):
            b.list_level = lv
            done.add(id(b))


# A list item, never a heading, and never the second line of one: a bullet mark ("❖Housing",
# "• Revenue"), or a dash followed by a space ("– Operating leverage"; "-5%" is a number). Not an em
# dash: some reports set it before their titles ("— Auf einen Blick"). A horizontal bar ("― Robust GMV
# growth …") is a list dash too.
def _bullet(text: str) -> bool:
    """A line opened by a list mark (pdf.list_mark): "• Revenue", "▪Sharp", "– Operating"."""
    return bool(lead_list_mark(text))


def _reads_as_text(b: "TextEl") -> bool:
    """A multi-line 'heading' that is really running text: longer than any heading, or with a
    sentence ending inside it. (Used to tell a page's title from a passage set large.)"""
    text = " ".join(w.text for w in b.words).strip()
    return len(b.words) > 18 or len(text) > 140 or text.endswith((".", ";")) or bool(re.search(r"[.!?;]\s+\S", text))


_URLISH = re.compile(r"https?:|www\.|/|\.(pdf|html?|aspx)\b", re.I)
_QMARK = re.compile(r"^(Q\s?\d{1,3}[.:)]|\([a-z]\)(\s|$))")


PICKED_OUT = 1.1    # a number set a tenth larger than the plainest words of its line is picked out (the step
                    # _is_heading takes for a bold line to stand out from body text)


def picked_figure(words: list[Word]) -> bool:
    """A line holding a number set in larger type than the line's words of letters (a figure
    called out: "250+ factories including", "support 90 lakh sustainable livelihoods" with the
    figure and its unit set larger). Type sizes of the text layer only: an OCR word's size is its
    glyphs' height, which differs between digits and letters of one size."""
    sized = [w for w in words if w.size and w.font]
    plain = [w.size for w in sized if not any(ch.isdigit() for ch in w.text) and _letters(w.text)]
    return bool(plain) and any(w.size >= PICKED_OUT * min(plain) for w in sized if any(ch.isdigit() for ch in w.text))


def _is_heading(seg: Segment, size: float, body_size: float, med_h: float) -> bool:
    text = seg.text.strip()
    bold = all(w.bold for w in seg.words)
    # FAQ documents: a bold numbered question is a heading at body size, whatever its length.
    if bold and _QMARK.match(text) and len(text) <= 320:
        return True
    if _bullet(text):                    # "• Revenue grew 12%", "– Operating leverage of 5.6%"
        return False
    if len(text) > 90 or len(seg.words) > 12 or text.endswith((".", ",", ";")):
        return False
    alpha_words = [w for w in seg.words if sum(ch.isalpha() for ch in w.text) >= 2]
    if len(alpha_words) < max(1, len(seg.words) / 2) or (len(seg.words) <= 2 and any(ch.isdigit() for ch in text) and len(alpha_words) < 2):
        return False
    if body_size and size >= body_size * 1.25:
        return True
    return all(w.bold for w in seg.words) and len(seg.words) <= 8 and size >= body_size * 1.1


# A label bar is one line of type and its padding: no taller than this many of the line's own
# heights (a box two lines tall or more holds a passage or a tile, not a label).
LABEL_BAR_LINES = 2.0
# Type set this many times smaller than the body is a note's (the step _is_heading takes for a
# heading over the body, taken down: a footnote under a banner is no text the banner heads).
NOTE_STEP = 1.25
# ... and it heads what is set under it: the first words within its width no further below it than
# this many of the label's line heights (a footer band at the page's foot heads nothing).
LABEL_BAR_REACH = 3.0


def _labels_bar(seg: Segment, bars: list, words: list[Word], pictures: list = (), body: float = 0.0) -> bool:
    """The line is set alone on a bar filled in a colour (pdf.PageData.colour_bars: a navy bar
    with "Employment" in white across a column's top) and text is set under the bar within its
    width, in type no larger than the line's: the column's label, a heading however small its step
    over the body (it is often set at the body's size: the bar sets it apart). Alone: every word on
    the bar is the line's — a bar holding a row of cells or a sentence is no label. Text: words,
    not only figures (a node of a diagram over the share its arrow carries labels no column). Not
    a bar hung at a picture's foot (`pictures`: the page's image regions; its top within its own
    height of the picture's bottom, its middle within the picture's width): that is the picture's
    caption bar. The line reads as a title (_is_heading's
    text tests). Nor a bar laid on a picture (a place name across a photo's foot), and the text
    under it is no other bar's label (a diagram's base bars stacked one under another)."""
    if not bars:
        return False
    text = seg.text.strip()
    if _bullet(text) or len(text) > 90 or len(seg.words) > 12 or text.endswith((".", ",", ";", ":")) \
            or not _letters(text) or any(ch.isdigit() for ch in text):
        return False
    h = max(w.h for w in seg.words)
    size = statistics.median(w.size or w.h for w in seg.words)
    cy = (seg.y0 + seg.y1) / 2
    mine = {id(w) for w in seg.words}
    for b in bars:
        if not (b[0] - 1 <= seg.x0 and seg.x1 <= b[2] + 1 and b[1] <= cy <= b[3]) or b[3] - b[1] > LABEL_BAR_LINES * h:
            continue
        if any(id(w) not in mine and b[0] <= w.xc <= b[2] and b[1] <= w.yc <= b[3] for w in words):
            continue
        bh, bx = b[3] - b[1], (b[0] + b[2]) / 2
        if any((r[0] <= bx <= r[2] and abs(b[1] - r[3]) <= bh)
               or (min(b[2], r[2]) > max(b[0], r[0]) and min(b[3], r[3]) > max(b[1], r[1])) for r in pictures):
            continue
        under = [w for w in words if b[0] <= w.xc <= b[2] and b[3] - 1 <= w.bbox[1] <= b[3] + LABEL_BAR_REACH * h
                 and sum(ch.isalpha() for ch in w.text) >= 2
                 and not any(o[0] <= w.xc <= o[2] and o[1] <= w.yc <= o[3] for o in bars)]
        if not under:
            continue
        # (set no smaller than the text it heads, to half a point: a tag set small on a pill over
        # a box's text — a step's name in a process diagram — names that box, no section; and that
        # text no note: a note set small under a banner, "* Total Productive Management" under a
        # pillar diagram's base bar, is the page's footnote, not what it heads — NOTE_STEP)
        first = min(w.bbox[1] for w in under)
        lead = max(w.size or w.h for w in under if w.bbox[1] <= first + 1)
        if size >= lead - 0.5 and lead * NOTE_STEP >= body:
            return True
    return False


# A heading that stops on one of these is cut off mid-phrase (it continues on the next line).
# The same words the web page's chapter list already uses to drop such titles (render/site.py).
DANGLING = re.compile(r"(\b(on|of|and|the|to|for|in|with|by|at|from|a|an)|&)\s*$", re.I)
_UNFINISHED = re.compile(r"[,、，/+\-–—]\s*$")
# a line opening with a sign that joins it to the line before ("Providers of Financial Capital" /
# "/ Shareholders"): carried on, as one ending on it is (_UNFINISHED). (Not a dash: it opens a list's point.)
_JOINERS = "/&+"
def list_item(text: str) -> bool:
    """"• CET1 ratio of 11.6%", "– Net charge-off ratio": a list mark and a space (pdf.list_mark)."""
    return bool(lead_list_mark(text, space=True))


def unfinished(text: str) -> bool:
    """A line that doesn't end as a title does: on a connector ("Connect &"), a comma or a dash
    ("Financial performance—"), or with a bracket still open ("Highlights (UltraTech assets")."""
    t = text.strip()
    return bool(DANGLING.search(t) or _UNFINISHED.search(t)) or t.count("(") > t.count(")")


def _starts_lower(text: str) -> bool:
    first = text.split()[0] if text.split() else ""
    return first.isalpha() and first.islower()


def not_a_title(text: str, words: list[Word] | None = None) -> bool:
    """Text that can't be a heading whatever its type: unfinished, the second half of a line
    (it starts in lower case, "customers to its franchise…"), a list item, no words at all (a
    number, a currency sign, a quote mark), or — given its words — text nobody can see on the
    page (an invisible text layer, such as an OCR layer over a scanned page or a stamp)."""
    t = text.strip()
    return unfinished(t) or _starts_lower(t) or list_item(t) or not _letters(t) \
        or bool(words) and all(w.invisible for w in words)


LABEL_MAX_WORDS = 6        # a heading this short, among several with nothing under them, is a label
HEADING_MAX_WORDS, HEADING_MAX_CHARS = 16, 120   # longer than this, a heading joined from lines is text


def _text(el: TextEl) -> str:
    return " ".join(w.text for w in el.words)


def _letters(text: str) -> bool:
    return any(sum(ch.isalpha() for ch in t) >= 2 for t in text.split())


def _carries_on(ln: list[Word], words: list[Word]) -> bool:
    """The line is the next line of a line of text set right over it ("Q7. What has been the
    financial performance track record of the Company over the last" / "decade?"): in the same
    type (size and weight), no more than a line's height under it, within its width, the line
    over it stopping short of its sentence's end, and the text running on — the line starts in
    lower case or the one over it stops mid-phrase ("… Environment, Social &"), as a title runs
    on (page_titles.title_continuation). Such a line is that text's, never the name of a
    picture set under it. (A chart's own name or value under a title is neither.)"""
    text = " ".join(w.text for w in ln).strip()
    h = max(w.h for w in ln)
    x0, y0, x1 = min(w.bbox[0] for w in ln), min(w.bbox[1] for w in ln), max(w.bbox[2] for w in ln)
    size, bold = max(w.size or w.h for w in ln), all(w.bold for w in ln)
    over = [w for w in words if y0 - 1.2 * h <= w.bbox[3] <= y0 + 0.25 * h and w.bbox[1] < y0]
    for above in group_lines(over):
        ax0, ax1 = min(w.bbox[0] for w in above), max(w.bbox[2] for w in above)
        last = max(above, key=lambda w: w.bbox[2]).text.rstrip()
        above_text = " ".join(w.text for w in sorted(above, key=lambda w: w.bbox[0]))
        if ax0 - h <= x0 and x1 <= ax1 + h and abs(max(w.size or w.h for w in above) - size) <= 0.5 \
                and all(w.bold for w in above) == bold and not last.endswith((".", "?", "!", ":", ";")) \
                and (text[:1].islower() or unfinished(above_text)):
            return True
    return False


def _is_label(w: Word) -> bool:
    """A number printed on a chart (a data label)."""
    return is_numeric_cell(w.text.rstrip("%")) or is_numeric_cell(w.text)


def reads_as_prose(lines: list[list[str]]) -> bool:
    """Words set on a picture that read as running text — phrases rather than one- or two-word
    labels (on average 2.5 words a line, or ten words or more), hardly any numbers — rather than
    a chart's or diagram's short labels: the picture is a text box drawn as an image, and its
    text is the page's text. Used by the extractor and by the web page builder
    (render/elements.py), so both treat the picture the same way."""
    toks = [t for ln in lines for t in ln]
    alpha = [[t for t in ln if sum(ch.isalpha() for ch in t) >= 2] for ln in lines]
    n_alpha = sum(len(a) for a in alpha)
    if n_alpha < 6 or sum(1 for t in toks if is_numeric_cell(t.rstrip("%")) or is_numeric_cell(t)) > 0.25 * len(toks):
        return False
    return n_alpha >= 10 or n_alpha / max(1, sum(1 for a in alpha if a)) >= 2.5


def merge_overlapping(boxes) -> list[tuple[float, float, float, float]]:
    """Boxes that overlap by at least 30% of the smaller one, as one box (the rule the web page
    builder uses for pictures, render/elements._merge)."""
    out = [list(b) for b in boxes]
    changed = True
    while changed:
        changed = False
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                a, b = out[i], out[j]
                small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
                ov = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
                if small and ov >= 0.3 * small:
                    out[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    out.pop(j)
                    changed = True
                    break
            if changed:
                break
    return [tuple(b) for b in out]


def _inside_box(a, b, pad: float = 1.0) -> bool:
    return a[0] >= b[0] - pad and a[1] >= b[1] - pad and a[2] <= b[2] + pad and a[3] <= b[3] + pad


def _holds_prose(words: list[Word]) -> bool:
    return bool(words) and reads_as_prose([[w.text for w in ln] for ln in group_lines(words)])


def _period_word(t: str) -> bool:
    t = t.strip("()*")
    return bool(re.fullmatch(r"(19|20)\d\d[A-Z]?", t) or parse_period(t) or parse_date(t))


def _axis_ticks(labels: list[Word], chart: list[Word] = ()) -> list[Word]:
    """A chart's axis: a line of two or more years/periods ("2020 2025 2030") under its values,
    or its category row however numeric it looks ("08-09 09-10 10-11"): the lowest line of the
    chart's numbers, two or more set on one shared baseline, with every other number standing
    over one of them (within its width) and nothing of the chart (`chart`, all its words) set
    under them — the values printed at the bars' ends sit at the heights of the bars, the
    category names along one line under them. Values set along the bars' foot ("265 688" over
    "FY17 FY19") have the names under them, and stay values."""
    out: list[Word] = []
    lines = group_lines(labels)
    for ln in lines:
        if len(ln) >= 2 and all(_period_word(w.text) for w in ln):
            out.extend(ln)
    if not out and len(lines) >= 2:
        low = lines[-1]
        rest = [w for w in labels if w not in low]
        if len(low) >= 2 and not any("%" in w.text for w in low) and max(w.bbox[3] for w in low) - min(w.bbox[3] for w in low) <= 0.25 * min(w.h for w in low) and \
                all(w.bbox[3] <= min(a.bbox[1] for a in low) and any(a.bbox[0] <= w.xc <= a.bbox[2] for a in low) for w in rest):
            # ...and no name stands under one of them (a value set along the bar's foot has its
            # category under it). A caption or a note set across the chart's foot, wider than
            # any one of them, names none of them: the row stays the axis.
            foot = max(a.bbox[3] for a in low)
            below = [w for w in chart if w not in low and w.bbox[1] >= foot - 1]
            if not any(any(a.bbox[0] - a.h <= min(w.bbox[0] for w in u) and max(w.bbox[2] for w in u) <= a.bbox[2] + a.h
                           for a in low) for u in label_units(below)):
                out = list(low)
    return out if len(out) < len(labels) else []


def _chart_title(axis: list[Word], labels: list[Word]) -> list[Word]:
    """The line of words over all of a chart's values: the name of a small chart ("Snacks")."""
    if not labels:
        return []
    top = min(w.bbox[1] for w in labels)
    above = [w for w in axis if w.yc < top and not any(ch.isdigit() for ch in w.text)]
    lines = group_lines(above)
    return lines[0] if lines and _letters(" ".join(w.text for w in lines[0])) else []


# A chart's value is named by a category only where the page's own geometry shows the pairing:
# the category axis is a row of short names set side by side on one line, with no number on that
# line among them (numbers set among names make a table's row or a list, not an axis), and the
# value stands straight over one of them — over its bar, with nothing else set between the two.
# One coincidence proves nothing: a row names values only when two or more of its names, and at
# least half of them, each have a value over them. A value no such row names is listed with no
# name (or not at all); its name is never guessed from the words that happen to lie near it.
CATEGORY_MAX_WORDS = 4     # a category is a short name ("FY21", "Handwash & Bodywash", "Q2 FY25"),
                           # a line of a sentence or a passage is longer (as ai_layout's label rule)
CATEGORY_MAX_LINES = 3     # ...set on a line or two (a third for a long name), never a paragraph
WORD_SPACE = 0.6           # words this close (in their type size) are one name; a category's
                           # neighbours on the axis stand further apart than a word space


_SPAN = re.compile(r"^[(]?(\d{2}|\d{4})[-–](\d{2})[)*]?$")


def names_a_period(text: str) -> bool:
    """A period ("FY24", "Sep-25") or a span of two years one after the other ("15-16", "2009-10",
    the second the first year's next): a date names a category, it is never a value. (A bare
    four-digit number, "2000", may be an amount — a market's size in crores — so it is not taken
    for a year here.)"""
    t = text.strip()
    m = _SPAN.match(t)
    return (_period_word(t) and not t.isdigit()) or bool(m and (int(m.group(1)) + 1) % 100 == int(m.group(2)))


def one_name(text: str) -> bool:
    """Words that can be one category's name: a short name (CATEGORY_MAX_WORDS in all, over its
    lines) with at most one number or period among them — "Q2
    FY25", "FY24 Gross Revenue" are one name each; "2009-10 2010-11 2011-12" (axis labels the
    PDF stored as one run of text) are several, never one name for a value."""
    return len(text.split()) <= CATEGORY_MAX_WORDS and sum(1 for t in text.split() if is_numeric_cell(t) or _period_word(t)) < 2


def label_units(words: list[Word]) -> list[list[Word]]:
    """A chart's words as the names it sets: on each line the words a word space apart are one
    name ("Handwash & Bodywash"), names further apart are two ("FY20" "FY21"); a name's second
    line ("Q2" over "FY20", "Global" over "Average"), set right under it (within half a line)
    and centred within its width, is the same name."""
    units: list[list[Word]] = []
    for ln in group_lines(words):
        ln = sorted(ln, key=lambda w: w.bbox[0])
        cur = [ln[0]]
        for a, b in zip(ln, ln[1:]):
            if b.bbox[0] - a.bbox[2] <= WORD_SPACE * min(a.size or a.h, b.size or b.h):
                cur.append(b)
            else:
                units.append(cur)
                cur = [b]
        units.append(cur)
    out: list[list[Word]] = []
    for u in sorted(units, key=lambda u: min(w.bbox[1] for w in u)):
        x0, x1 = min(w.bbox[0] for w in u), max(w.bbox[2] for w in u)
        y0 = min(w.bbox[1] for w in u)
        h = min(w.h for w in u)
        xc = (x0 + x1) / 2
        host = next((o for o in out
                     if -0.25 * h <= y0 - max(w.bbox[3] for w in o) <= 0.5 * h
                     and min(w.bbox[0] for w in o) - 0.25 * h <= xc <= max(w.bbox[2] for w in o) + 0.25 * h
                     and len(group_lines(o)) < CATEGORY_MAX_LINES), None)
        if host is not None:
            host.extend(u)
        else:
            out.append(list(u))
    return out


def category_pairs(values: list[tuple], units: list[tuple]) -> dict[int, int]:
    """{index of a value: index of its category} — only the pairings the geometry proves (see
    CATEGORY_MAX_WORDS). `values` are the values' boxes; `units` are (box, line height, short,
    numeric) for each name the chart sets (`short`: a category's length, CATEGORY_MAX_WORDS;
    `numeric`: the name is a bare number, as a category row's "08-09" may be — a row mixing
    bare numbers with words is a table's row, not an axis). The extractor (words, label_units)
    and the web page builder (text blocks) use this one rule."""
    def xc(b) -> float:
        return (b[0] + b[2]) / 2

    # rows: names whose first lines start on one line (tops within half a line)
    order = sorted(range(len(units)), key=lambda i: units[i][0][1])
    rows: list[list[int]] = []
    for i in order:
        b, lh = units[i][0], units[i][1]
        row = next((r for r in rows if abs(units[r[0]][0][1] - b[1]) <= 0.5 * min(lh, units[r[0]][1])), None)
        if row is None:
            rows.append([i])
        else:
            row.append(i)

    def axis(r: list[int]) -> bool:
        if len(r) < 2 or not all(units[i][2] for i in r) or len({bool(units[i][3]) for i in r}) > 1:
            return False
        top = min(units[i][0][1] for i in r)
        bottom = max(units[i][0][1] + units[i][1] for i in r)
        left, right = min(units[i][0][0] for i in r), max(units[i][0][2] for i in r)
        return not any(left <= xc(v) <= right and top <= (v[1] + v[3]) / 2 <= bottom for v in values)
    axes = [r for r in rows if axis(r)]

    def under_one(v, r: list[int]) -> list[int]:
        return [i for i in r if abs(xc(v) - xc(units[i][0])) <= 0.5 * max(units[i][0][2] - units[i][0][0], v[2] - v[0])
                + 0.5 * units[i][1]]

    def titles_band(r: list[int], nxt: list[int]) -> bool:
        """Row `r` titles the values set between it and row `nxt` under it: two or more of them,
        across its width, each right under one of its names, no name over two (a chart's axis
        row has the next chart's values scattered under it, some under none of its names)."""
        top, bottom = max(units[i][0][3] for i in r), min(units[i][0][1] for i in nxt)
        left, right = min(units[i][0][0] for i in r), max(units[i][0][2] for i in r)
        band = [v for v in values if v[1] >= top - 0.25 * (v[3] - v[1]) and v[3] <= bottom + 0.25 * (v[3] - v[1])
                and left <= xc(v) <= right]
        hits = [under_one(v, r) for v in band]
        return len(band) >= 2 and all(len(h) == 1 for h in hits) and len({h[0] for h in hits}) == len(hits)

    pairs: dict[int, int] = {}
    for vi, v in enumerate(values):
        vh = v[3] - v[1]
        # a number with a name set right beside it on its line ("1 Identification of", "15 Data
        # Security") is that name's number — a step's, a list item's — not a bar's value
        if any(b[1] <= (v[1] + v[3]) / 2 <= b[1] + lh and max(b[0] - v[2], v[0] - b[2]) <= lh for b, lh, *_r in units):
            continue
        below = sorted((r for r in axes if min(units[i][0][1] for i in r) >= v[3] - 0.25 * vh),
                       key=lambda r: min(units[i][0][1] for i in r))
        # a value under a row of titles, each with one value of its own right under it (a grid of
        # tiles: "Specific Energy Consumption*" over "30%"), is its title's figure: the row of
        # names under it titles the next tiles, it is no axis of this value — not proven
        above = [r for r in axes if max(units[i][0][3] for i in r) <= v[1] + 0.25 * vh]
        if above and below and titles_band(max(above, key=lambda r: max(units[i][0][3] for i in r)), below[0]):
            continue
        for r in below:
            if not min(units[i][0][0] for i in r) - vh <= xc(v) <= max(units[i][0][2] for i in r) + vh:
                continue                     # a row beside the value, not under it
            hits = [i for i in r if abs(xc(v) - xc(units[i][0])) <= 0.5 * max(units[i][0][2] - units[i][0][0], v[2] - v[0])
                    + 0.5 * units[i][1]]
            top = min(units[i][0][1] for i in r)
            # nothing set between the value and its name: no other name across the value's column
            between = any(j not in r and units[j][0][1] >= v[3] - 0.25 * vh and units[j][0][3] <= top + 0.25 * units[j][1]
                          and units[j][0][0] <= xc(v) <= units[j][0][2] for j in range(len(units)))
            if len(hits) == 1 and not between:
                pairs[vi] = hits[0]
            break                            # the row right under the value names it, or nothing does
    # a row names its values only when two or more of its names, and half of them, have one
    proven: dict[int, int] = {}
    for r in axes:
        named = {pairs[vi] for vi in pairs if pairs[vi] in r}
        if len(named) >= 2 and 2 * len(named) >= len(r):
            proven.update({vi: ui for vi, ui in pairs.items() if ui in r})
    return proven


def box_round(bb: tuple, boxes) -> tuple | None:
    """The smallest drawn box (a frame, a filled panel or bar: pdf.PageData.boxes) that holds `bb`
    whole, or None."""
    own = [tuple(r) for r in boxes if r[0] - 1 <= bb[0] and r[1] - 1 <= bb[1] and bb[2] <= r[2] + 1 and bb[3] <= r[3] + 1]
    return min(own, key=lambda r: (r[2] - r[0]) * (r[3] - r[1])) if own else None


def _apart_boxes(a: tuple, b: tuple, boxes) -> bool:
    """`a` and `b` sit in two different drawn boxes, neither inside the other (two framed cards
    one over the other): the smallest box holding each (box_round) differ and don't nest. A label
    on a tile's bar over the value in the tile's frame is in one box inside the other: not apart."""
    ra, rb = box_round(a, boxes), box_round(b, boxes)
    if ra is None or rb is None or ra == rb:
        return False
    return not (_inside_box(ra, rb) or _inside_box(rb, ra))


def picture_marks(pictures, words: list[Word]) -> list[Word]:
    """Small pictures used as a list's bullets, as mark words ("•") at their place, so the lines
    they open read as list items at the indent the PDF sets them. A bullet picture is no taller
    than the line it opens and about as wide as it is tall, sits on that line (its middle within
    the line's height) right before the line's first word (closer than the line is tall), with no
    word on it or before it on the line; and a list has more than one point, so at least two
    pictures of one size mark lines on the page. (A logo beside a name is taller than its text.)"""
    found = []
    for r in pictures:
        h, wd = r[3] - r[1], r[2] - r[0]
        ym = (r[1] + r[3]) / 2
        on_line = [w for w in words if w.bbox[1] <= ym <= w.bbox[3]]
        after = [w for w in on_line if w.bbox[0] >= r[2] - 1]
        if not after or any(w.bbox[2] > r[0] - 1 and w.bbox[0] < r[2] - 1 for w in on_line) \
                or any(w.bbox[2] <= r[0] and r[0] - w.bbox[2] < h for w in on_line):
            continue
        first = min(after, key=lambda w: w.bbox[0])
        if h <= first.h + 1 and 0.5 * h <= wd <= 1.5 * first.h and first.bbox[0] - r[2] < first.h:
            found.append((r, first))
    out = []
    for r, first in found:
        if sum(1 for q, _ in found if abs((q[2] - q[0]) - (r[2] - r[0])) <= 1 and abs((q[3] - q[1]) - (r[3] - r[1])) <= 1) >= 2:
            out.append(Word("\u2022", (r[0], first.bbox[1], r[2], first.bbox[3]), size=first.size, seq=first.seq))
    return out


def letter_marks(words: list[Word]) -> list[Word]:
    """A letter a symbol font draws as a bullet ("z" set in a dingbat face): a lone character
    opening a line, set no larger than the words after it but in another font and another
    colour, at one left edge on two or more lines of the page, is that list's mark ("•" at its
    place), not a letter of the text — so its lines read as points, never "z Create … z Enhance …"."""
    by_line: dict[int, Word] = {}
    cands = []
    for ln in group_lines(words):
        ln = sorted(ln, key=lambda w: w.bbox[0])
        for k, w in enumerate(ln[:-1]):
            nxt = ln[k + 1]
            t = w.text.strip()
            if len(t) == 1 and t.isalpha() and w.font and nxt.font and w.font != nxt.font \
                    and w.style[2] != nxt.style[2] and (w.size or w.h) <= (nxt.size or nxt.h) + 0.5 \
                    and 0 <= nxt.bbox[0] - w.bbox[2] <= 2 * (nxt.size or nxt.h) \
                    and not any(o.bbox[2] <= w.bbox[0] and w.bbox[0] - o.bbox[2] < 2 * (w.size or w.h) for o in ln[:k]):
                cands.append(w)
    marks = {id(w) for w in cands
             if sum(1 for o in cands if o.text == w.text and o.font == w.font and abs(o.bbox[0] - w.bbox[0]) <= 1) >= 2}
    if not marks:
        return words
    return [_replace(w, text="\u2022") if id(w) in marks else w for w in words]


def _heading_continues(b: TextEl, seg: Segment, size: float, boxes=()) -> bool:
    """`seg` is the next line of heading `b`: set the same way, directly under it, in line with it,
    and `b` is unfinished — it stops on a connector or a comma, `seg` carries on in lower case, or
    `b` is a one- or two-word line of a title stacked over several identical lines. (Two finished
    lines, a title over its subtitle, stay two.)"""
    last = b.lines[-1]
    so_far = " ".join(w.text for w in last)
    lh = max(size, b.size, 1.0)
    gap = seg.y0 - max(w.bbox[3] for w in last)
    # a title set large over several lines ("Regulatory" / "Developments", "Quarterly" /
    # "Financial" / "Snapshots"): a one- or two-word line with a line set exactly like it, at
    # the same left edge, tight under it
    # (or centred on the line above inside one drawn frame or bar, the same colour: the lines of
    # one framed statement, "BUSINESS" / "CANNOT" / "SUCCEED", or of a label set on a bar. Not a
    # title over a subtitle in another colour, nor centred lines with no box round them, such as a
    # statement's heading over its period)
    lb = (last[0].bbox[0], min(w.bbox[1] for w in last), last[-1].bbox[2], max(w.bbox[3] for w in last))
    box = box_round(lb, boxes)
    # (centred to within a quarter of a line: a layout program centres a line with its trailing space)
    centred = box is not None and abs((lb[0] + lb[2]) / 2 - (seg.x0 + seg.x1) / 2) <= 0.25 * lh \
        and box == box_round((seg.x0, seg.y0, seg.x1, seg.y1), boxes) \
        and Counter(w.style[2] for w in last).most_common(1)[0][0] == Counter(w.style[2] for w in seg.words).most_common(1)[0][0]
    stacked = len(last) <= 2 and _letters(so_far) and _letters(seg.text) and abs(size - b.size) <= 0.5 \
        and (abs(last[0].bbox[0] - seg.x0) <= 3 or centred) and -0.3 * lh <= gap <= 0.3 * lh     # words, never a number ("100.00%")
    if not (stacked or DANGLING.search(so_far) or _UNFINISHED.search(so_far) or seg.text[:1].islower()
            or seg.text[:1] in _JOINERS):
        return False
    if len(b.lines) >= 5 or abs(size - b.size) > 1.5 or all(w.bold for w in last) != all(w.bold for w in seg.words):
        return False
    if not (-0.3 * lh <= gap <= 0.6 * lh):
        return False
    x0, x1 = last[0].bbox[0], last[-1].bbox[2]
    overlap = min(x1, seg.x1) - max(x0, seg.x0)
    return overlap > 0.3 * min(x1 - x0, seg.x1 - seg.x0) or abs(x0 - seg.x0) < 18 \
        or abs((x0 + x1) / 2 - (seg.x0 + seg.x1) / 2) < 18


def _directly_below(h: TextEl, e) -> bool:
    x0, _, x1, y1 = h.bbox
    lh = max(h.size, 1.0)
    ex0, ey0, ex1, _ = e.bbox
    return y1 - 0.25 * lh <= ey0 <= y1 + 2.5 * lh and min(x1, ex1) - max(x0, ex0) > 0


def _introduces(h: TextEl, others: list) -> bool:
    """Something of its own sits directly under heading `h`: text, a table, a tile or a chart."""
    x0, y0, x1, y1 = h.bbox
    lh = max(h.size, 1.0)                    # one line's height (font size, or glyph height on OCR)
    for e in others:
        if e is h or (isinstance(e, TextEl) and e.kind == "heading"):
            continue
        ex0, ey0, ex1, _ = e.bbox
        if y1 - 0.25 * lh <= ey0 <= y1 + 2.5 * lh and min(x1, ex1) - max(x0, ex0) > 0:
            return True
    return False


def _demote_labels(blocks: list[TextEl], others: list, boxes=()) -> None:
    """Headings that aren't section titles become text: one that stops mid-phrase, a short one
    printed twice on the page (column or graphic labels), a group of three or more short ones
    with nothing of their own under them (the labels of a diagram), and a statement set alone in
    a frame or panel."""
    heads = [b for b in blocks if b.kind == "heading" and not _QMARK.match(b.lines[0][0].text)]
    for h in heads:
        t = _text(h)
        # unfinished, half a line, a list item, no words, or (joined from several lines) running text set large
        if not_a_title(t, h.words) or len(h.words) > HEADING_MAX_WORDS or len(t) > HEADING_MAX_CHARS:
            h.kind = "paragraph"
    # The page's title: its top-most heading, with no text above it. Never taken for a label.
    texts = [b for b in blocks if b.words]
    first = min(texts, key=lambda b: b.bbox[1], default=None)
    title = first if first is not None and first.kind == "heading" else None
    # A statement of several lines set centred in the drawn box round it, the only text in it,
    # with nothing of its own under it (a framed statement beside a photo, "BUSINESS" / "CANNOT" /
    # "SUCCEED" / "IN SOCIETIES THAT FAIL"), heads nothing: it is that box's text. (A card's title
    # set at the top left of its tile, and a one-line label, are left to the rules above.)
    for h in heads:
        box = box_round(h.bbox, boxes) if h.kind == "heading" and h is not title and len(h.lines) >= 2 else None
        if box and all(abs((ln[0].bbox[0] + ln[-1].bbox[2]) / 2 - (box[0] + box[2]) / 2) <= 0.5 * h.size for ln in h.lines) \
                and not _introduces(h, others + blocks) and not any(
                e is not h and e.bbox[0] >= box[0] - 1 and e.bbox[1] >= box[1] - 1 and e.bbox[2] <= box[2] + 1
                and e.bbox[3] <= box[3] + 1 for e in texts + list(others)):
            h.kind = "paragraph"
    short = [h for h in heads if h.kind == "heading" and len(h.words) <= LABEL_MAX_WORDS]
    copies: dict[str, list[TextEl]] = {}
    for h in short:
        copies.setdefault(re.sub(r"\W+", " ", _text(h).lower()).strip(), []).append(h)
    for group in copies.values():
        if len(group) < 2:
            continue
        # a title printed again as a label ("Net interest income" over its chart's own
        # "Net interest income") keeps the larger copy; same-size copies are labels
        big = max(h.size for h in group)
        for h in group:
            if not (h.size >= big and big >= 1.15 * min(x.size for x in group)) and h is not title:
                h.kind = "paragraph"
    # ...and a short one set on one baseline with such a label, in its size and weight, is one of
    # that row's labels ("PAT" beside "EBITDA" over a grid's tiles): never a section title that
    # cuts the grid in two
    labels = [h for h in short if h.kind == "paragraph"]
    for h in short:
        if h.kind == "heading" and h is not title and any(
                abs(lb.bbox[3] - h.bbox[3]) <= 0.25 * h.size and abs(lb.size - h.size) <= 0.5
                and all(w.bold for w in lb.words) == all(w.bold for w in h.words) for lb in labels):
            h.kind = "paragraph"
    bare = [h for h in short if h.kind == "heading" and h is not title and not _introduces(h, others + blocks)]
    if len(bare) >= 3:
        # the labels share a size; a heading set larger than them stays a heading
        typical = statistics.median(h.size for h in bare)
        demoted = [h for h in bare if h.size < 1.15 * typical]
        for h in demoted:
            h.kind = "paragraph"
        # a column heading over its own list ("Value to ITC" over plain items) looked bare only
        # while those items counted as headings: set apart from the text under it (bold over
        # plain, or larger), it is a heading after all
        for h in demoted:
            below = [e for e in blocks if e is not h and _directly_below(h, e)]
            if below:
                e = min(below, key=lambda e: e.bbox[1])
                if (all(w.bold for w in h.words) and not all(w.bold for w in e.words)) or h.size >= 1.15 * e.size:
                    h.kind = "heading"


TABLE_MAX_EMPTY = 0.5      # a table with more empty cells than this is not laid out as a table
TABLE_MAX_UNPLACED = 0.25  # nor one with this many numbers left over for every number placed in a cell
TABLE_MAX_MIXED = 0.1      # nor one with more than this share of rows whose names and values are mixed up


def _phrase(cell: list[Word]) -> bool:
    """A value cell holding words (two or more), not a number: a row's name, a note or a
    heading read into the value columns. A short mark such as "NA" or "N/M" is one word."""
    return sum(1 for w in cell if sum(ch.isalpha() for ch in w.text) >= 2) >= 2


def _spanned_columns(header_row: list[TableCell]) -> set[int]:
    """The columns this header row names in groups: each under a name that spans it and another."""
    out, at = set(), 0
    for c in header_row:
        if c.words and c.colspan > 1:
            out |= set(range(at, at + c.colspan))
        at += c.colspan
    return out


def table_problems(t: TableEl) -> list[str]:
    """Why a table can't be published as a table — its numbers don't line up in rows and
    columns — or [] when it can. Checked before every table goes out."""
    if t.text_cells:
        # (a list of names and descriptions is read as one by its marks lined up between them
        # (_mark_tables): its cells are words by what it is, no figures to line up)
        return [] if t.rows else ["no rows or columns"]
    ncols, nrows = len(t.anchors), len(t.rows)
    if not ncols or not nrows:
        return ["no rows or columns"]
    filled = [sum(1 for c in cells if c) for _, cells in t.rows]
    empty = 1 - sum(filled) / (ncols * nrows)
    out = []
    if t.unplaced > TABLE_MAX_UNPLACED * sum(filled):     # one stray footnote number is not a broken table
        out.append(f"{t.unplaced} values with no cell of their own")
    if ncols >= 2 and nrows >= 2 and empty > TABLE_MAX_EMPTY:
        out.append(f"{round(100 * empty)}% of cells empty")
    rows = [f for f in filled if f]
    # A statement's every row of values has its name on the left: with subtotals and totals set in
    # columns of their own (a sub-item's value, its group's total, the grand total, for each year)
    # most of its cells are empty and most rows hold one value a year. Its values still line up in
    # columns under their names, so neither emptiness nor few values a row says it isn't a table.
    named = [i for i, (lab, cells) in enumerate(t.rows) if any(cells)]
    statement = len(named) >= 3 and sum(1 for i in named if t.rows[i][0] and i not in t.stray_rows) \
        >= (1 - TABLE_MAX_MIXED) * len(named)
    if statement:
        out = [o for o in out if not o.endswith("of cells empty")]
    elif ncols >= 3 and len(rows) >= 3 and sum(1 for f in rows if f <= max(1, ncols // 3)) >= 0.6 * len(rows):
        out.append("values scattered across rows instead of lined up")
    # (Too few column headers on their own don't make a table unreadable: its numbers still line
    # up, as in a results table whose period row wasn't read in full. It stays a table.)
    # None at all is another matter: with two or more value columns and not one column name over
    # them (a header set as white text on a band, or lost), nobody can tell the columns apart.
    if ncols >= 2 and not any(c.words for hr in t.header_rows for c in hr):
        out.append("no column names")
    # Names and values mixed up: a row's name that took a value (a number standing on its own,
    # or text from among the value columns — two tables side by side, a value glued to a label),
    # a value cell holding words, or a row with no name whose values are years or periods (column
    # names set over two lines, read as values). One such row in a long table is a slip; more is
    # not a table.
    figures = [Segment(c) for _, cells in t.rows for c in cells if c and Segment(c).is_numeric]

    def word_value(k: int, c: list[Word]) -> bool:
        # (words standing for a value in a column of figures, "No par value" in a face-value
        # column: no digit, set over that column's figures only; or the words that go with the
        # figure under them, "Nepalese Rupee (NRs) 50")
        seg = Segment(c)
        if not _word_value(seg) and not (len(c) > 1 and _word_value(Segment(c[:-1])) and Segment(c[-1:]).is_numeric):
            return False
        mine = [Segment(cs[k]) for _, cs in t.rows if cs[k] and Segment(cs[k]).is_numeric]
        return len(mine) >= 2 and bool(_column_of_words(seg, figures)) and \
            all(any(v.words == m.words for m in mine) for v in _column_of_words(seg, figures))

    def mixed_up(i: int, lab: list[Word], cells: list[list[Word] | None]) -> bool:
        # (in a table drawn as boxes each value has a box of its own: a number followed by its
        # unit's words, "0.4 Mn sqft", is one value, not a phrase)
        return i in t.stray_rows or any(c and _phrase(c) and not (t.boxed and _box_value(c)) and not word_value(k, c)
                                        for k, c in enumerate(cells)) or \
            (not lab and sum(1 for c in cells if c and _looks_like_header(Row([Segment(c)]))) >= 2)
    mixed = sum(1 for i, (lab, cells) in enumerate(t.rows) if mixed_up(i, lab, cells))
    if mixed > TABLE_MAX_MIXED * nrows:
        out.append(f"{mixed} rows with names and values mixed up")
    # Values in offset rows: two neighbouring columns that both hold values but never in the same
    # row (a value and its year in alternating rows, two tables' rows interleaved, a value set a
    # little off its column). In a table every pair of neighbouring columns shares a row.
    holds = [{i for i, (_, cells) in enumerate(t.rows) if cells[k]} for k in range(ncols)]
    # (In a statement two columns side by side can hold values only in different rows, as one
    # year's totals and the next year's sub-items do: that is not a column split in two, whose
    # halves' values overlap across the page.)
    span = [(min((w.bbox[0] for _, cells in t.rows if cells[k] for w in cells[k]), default=0.0),
             max((w.bbox[2] for _, cells in t.rows if cells[k] for w in cells[k]), default=0.0)) for k in range(ncols)]
    # (Each of a statement's columns still shares rows with a neighbour, the other columns of its
    # year: values that alternate between every pair of columns are offset rows all the same.)
    linked = all(any(holds[k] & holds[o] for o in (k - 1, k + 1) if 0 <= o < ncols) for k in range(ncols) if holds[k])
    # (Nor are the columns of a statement whose columns come in named groups — each year's sub-item
    # and total columns under one name, "For the year ended 31st March, 2026" over both — when its
    # values sit in rows of their own (a cash flow's items, then their total on the row under them)
    # and each column shares rows with another, the same column of the other year. Quarters each
    # under a name of their own, values alternating between them, are offset rows.)
    grouped = {c for hr in t.header_rows for c in _spanned_columns(hr)}
    paired = all(any(holds[k] & holds[o] for o in range(ncols) if o != k) for k in range(ncols) if holds[k])
    in_groups = statement and paired and all(k in grouped for k in range(ncols) if holds[k])
    if any(a and b and not a & b and (not (statement and (linked or in_groups)) or _overlap(span[k], span[k + 1]) > 0)
           for k, (a, b) in enumerate(zip(holds, holds[1:]))):
        out.append("values in offset rows")
    # A chart's or a donut's leftover numbers: most rows that hold values hold a single one and
    # no name, so nothing says what each number is.
    data = [(lab, cells) for lab, cells in t.rows if any(cells)]
    if sum(1 for lab, cells in data if not lab and sum(1 for c in cells if c) == 1) >= 0.5 * len(data) > 0:
        out.append("lone values with no row names")
    return out


BADGE_CHARS = 3   # a mark this short (a step's number) is read with the line it is set level with (_order)
BADGE_GAP = 3.0   # line heights: ... when it stands no further than this left of the line


# A line drawn across a line drawn down the page crosses it (the "+" where a grid's lines meet)
# when it reaches at least this many points past it on each side and meets it at least this far
# from either end: a line that only meets it (the "T" or "L" at a panel's edge or corner) doesn't.
GRID_CROSS = 3.0


def grid_dividers(p: PageData) -> list:
    """The lines drawn down the page (pdf.PageData.dividers) for reading order, each cut where a
    line drawn across the page crosses it (pdf.PageData.rules). Lines crossing make a grid of
    cells ("Gross Revenue | Net Revenue" over "EBITDA | PAT", one line down between the columns,
    one across between the rows): its cells are read row by row, each row's cells left to right,
    as the line across parts the rows; a line down that ran on through it would read each column
    down both rows first. (Not where they cross on a picture or a chart: lines drawn over it are
    its own.)"""
    out = []
    pics = list(p.image_regions or []) + list(p.chart_regions or [])
    for d in p.dividers or []:
        x0, y0, x1, y1 = d[:4]
        cuts = sorted(r[1] for r in p.rules or []
                      if r[0] <= x0 - GRID_CROSS and r[2] >= x1 + GRID_CROSS and y0 + GRID_CROSS <= r[1] <= y1 - GRID_CROSS
                      and not any(g[0] <= x0 and x1 <= g[2] and g[1] <= r[1] <= g[3] for g in pics))
        tops = [y0] + cuts
        bottoms = cuts + [y1]
        out.extend((x0, a, x1, b) for a, b in zip(tops, bottoms) if b > a)
    return out


def seen_boxes(p: PageData) -> list:
    """The page's drawn boxes a reader sees: not those filled in the paper's white on bare paper
    (pdf.PageData.blank_boxes — a spreadsheet's white cell fills), which frame nothing, so no
    panel is read from them."""
    blank = {tuple(round(v, 1) for v in b) for b in getattr(p, "blank_boxes", None) or []}
    return [b for b in p.boxes or [] if tuple(round(v, 1) for v in b) not in blank]


def _badge_text(e: "TextEl", texts: list, headings: bool = True) -> "TextEl | None":
    """When `e` is a step's number (one to three digits or a letter, alone on its line, in its
    badge), the text it numbers: the nearest block right of it whose first line it is set level
    with, no further than BADGE_GAP of that line's height ("1" | "Hotels Business has matured …");
    with `headings` False, of the blocks that aren't headings. None otherwise."""
    mark = _text(e).strip().rstrip(".)")
    if len(e.lines) != 1 or not mark or len(mark) > BADGE_CHARS or not (mark.isdigit() or (len(mark) == 1 and mark.isalpha())):
        return None
    mid = (e.bbox[1] + e.bbox[3]) / 2
    beside = [f for f in texts if f is not e and f.lines and (headings or f.kind != "heading") and f.bbox[0] >= e.bbox[2]
              and len(_text(f).strip()) > BADGE_CHARS
              and min(w.bbox[1] for w in f.lines[0]) <= mid <= max(w.bbox[3] for w in f.lines[0])]
    f = min(beside, key=lambda f: f.bbox[0], default=None)
    if f is None or f.bbox[0] - e.bbox[2] > BADGE_GAP * (max(w.bbox[3] for w in f.lines[0]) - min(w.bbox[1] for w in f.lines[0])):
        return None
    return f


def _type_of(ln: list[Word]) -> tuple:
    """How a line is set: its type size (to a half point), weight and colour."""
    return (round(2 * statistics.median(w.size or w.h for w in ln)), all(w.bold for w in ln),
            Counter(w.style[2] for w in ln).most_common(1)[0][0])


def _steps_alike(blocks: list["TextEl"]) -> None:
    """Numbered steps are peers: when two or more steps' numbers (_badge_text) each number a
    paragraph, a step whose text was taken for a heading — a short line set in the same type
    (_type_of) as those paragraphs' first lines ("4" | "Unlock Value for ITC shareholders" after
    three steps each opening with a sentence in that type) — is a paragraph like them: no
    heading opening a section of its own, its number cut off at the end of the section above."""
    opened = [(e, f) for e in blocks for f in [_badge_text(e, blocks)] if f is not None]
    kinds = Counter(_type_of(f.lines[0]) for _e, f in opened if f.kind != "heading")
    for _e, f in opened:
        if f.kind == "heading" and kinds[_type_of(f.lines[0])] >= 2:
            f.kind = "paragraph"


def _figures_under_headings(blocks: list["TextEl"]) -> None:
    """A figure standing alone on its line right over a heading — a tile's value over its label
    ("70+" over "Internal stakeholders"), at the heading's left edge (within 3 points), its foot
    no more than half the heading's line height above it — is read right after that heading
    (TextEl.follows; _order): the section the heading opens holds its figure, never leaving it to
    end the section above, and the heading stays words only (a number is never part of a title).
    A figure is one to three words with a digit and hardly any letters (a unit at most, "60 lakh")."""
    heads = [b for b in blocks if b.kind == "heading"]
    taken: set[int] = set()
    for f in blocks:
        t = _text(f)
        if f.kind != "paragraph" or len(f.lines) != 1 or len(f.words) > 3 or not any(ch.isdigit() for ch in t) \
                or sum(ch.isalpha() for ch in t) > FIGURE_LETTERS:
            continue
        for h in heads:
            lh = h.lines[0][0].bbox[3] - h.lines[0][0].bbox[1]
            if id(h) not in taken and abs(h.bbox[0] - f.bbox[0]) < 3 and -lh <= h.bbox[1] - f.bbox[3] <= 0.5 * lh:
                f.follows = h
                taken.add(id(h))
                break
    # A topic's number in its badge, set level with a heading's first line right before it ("9" |
    # "R&D and Innovation", _badge_text), is read right after that heading as well: the number goes
    # with the topic it numbers, never ending the section above.
    for f in blocks:
        if f.follows is None and f.kind == "paragraph":
            h = _badge_text(f, blocks)
            if h is not None and h.kind == "heading" and id(h) not in taken:
                f.follows = h
                taken.add(id(h))


FIGURE_LETTERS = 5   # a figure's unit ("cr", "lakh", "mn") has at most this many letters


def _order(elements: list[Element], dividers: list | None = None, boxes: list | None = None) -> list[Element]:
    """Reading order: top to bottom; blocks starting at the same height read left to right.
    Text set in columns (column_gutters) is read column by column: each column top to bottom
    before the next, so neighbouring columns' paragraphs never interleave; what sits above or
    below the columns (a full-width title, a picture across them) stays where it is.
    A panel the PDF draws round its contents (a framed or filled box: pdf.PageData.boxes) is
    read whole, outer box first, then what is inside it (_panels_first): a slide's two grey
    panels side by side are read panel by panel, never line by line across both.
    A chart's axis that runs on under its drawn area (a line of periods, "FY20 FY21 …", right
    under it and within its width) is read with the chart, right after it — not after text that
    starts beside the chart in another column."""
    def key(e):
        return (round(e.bbox[1] / 6), e.bbox[0])
    keys = {id(e): (*key(e), 0) for e in elements}
    # A step's number (one to three digits or a letter, alone on its line, in its badge) set level
    # with the first line of the text right beside it ("1" | "Hotels Business has matured …") is
    # read on that line's row, so before it: the row grid of a few points must not put it after.
    texts = [e for e in elements if isinstance(e, TextEl)]
    for e in texts:
        # (not before a heading: a heading opens a section of its own, and the number read
        # before it would end the section above, cut off from its heading)
        f = _badge_text(e, texts, headings=False)
        if f is not None and keys[id(e)][0] > keys[id(f)][0]:
            keys[id(e)] = (keys[id(f)][0], e.bbox[0], 0)
    # (a figure over a heading is read right after it: _figures_under_headings)
    for e in texts:
        if e.follows is not None and id(e.follows) in keys:
            keys[id(e)] = (*keys[id(e.follows)][:2], 1)
    charts = [e for e in elements if isinstance(e, ChartEl)]
    captions: dict[int, ChartEl] = {}
    titles: dict[int, ChartEl] = {}
    for e in elements:
        if isinstance(e, TextEl) and _axis_under(e, charts):
            c = _axis_under(e, charts)
            keys[id(e)] = (*key(c), 1)
        elif isinstance(e, TextEl) and _caption_under(e, charts):
            captions[id(e)] = _caption_under(e, charts)
        elif isinstance(e, TextEl) and _title_over(e, charts):
            titles[id(e)] = _title_over(e, charts)
    # A picture has one title: the line set nearest over it. The lines of a list above a chart
    # (each within its width and its reach) are the list's points, read where they stand, not
    # titles pulled down to it one by one past the points between them.
    # Nor is a line in a drawn panel with other text (a slide's title bar) that doesn't hold the
    # picture: it is that panel's.
    by_el = {id(e): e for e in elements}
    nearest: dict[int, int] = {}
    shared = [b for b in boxes or [] if sum(1 for x in elements if _in_panel(x, b)) >= 2]
    for i, c in titles.items():
        e = by_el[i]
        if isinstance(e, TextEl) and (e.list_level is not None or _bullet(_text(e))):
            continue
        if any(_in_panel(e, b) and not _in_panel(c, b) for b in shared):
            continue
        # nor a line with other text set between it and the picture (a question over its
        # answer, the answer over the picture): the title is the line right over the picture
        if any(x is not e and isinstance(x, TextEl) and x.bbox[1] >= e.bbox[3] - 1 and x.bbox[3] <= c.bbox[1] + 1
               and min(x.bbox[2], c.bbox[2]) > max(x.bbox[0], c.bbox[0]) for x in elements):
            continue
        j = nearest.get(id(c))
        if j is None or abs(e.bbox[3] - c.bbox[1]) < abs(by_el[j].bbox[3] - c.bbox[1]):
            nearest[id(c)] = i
    titles = {i: c for i, c in titles.items() if nearest.get(id(c)) == i}
    # (a heading over a drawn panel is that panel's head, read with it: no caption of a picture
    # above it, nor a title of one beside it)
    heads = {id(h) for b in shared for h in [_head_over(b, elements, set(), shared)] if h is not None}
    captions = {i: c for i, c in captions.items() if i not in heads}
    titles = {i: c for i, c in titles.items() if i not in heads}
    captions.update(_beside_captions(elements, captions, set(titles) | heads | {i for i in keys if keys[i][2] == 1}, boxes))
    order = _panels_first(elements, _tabbed_cards(boxes or [], elements), lambda es, extra=(): _read_order(es, dividers, keys, key, extra),
                          keys, key)
    return _lists_whole(_tiles_in_turn(_titles_before(_captions_after(order, captions), titles)))


BESIDE_SLACK = 0.1   # a picture beside a list: no item's text runs over more than this share of its width


def _lists_whole(order: list) -> list:
    """A list is read whole: a picture set in its own column beside a list (photos down the right of
    the points, level with two items or more, no item's text running over it but for a hair) is
    read after the list's last item, not between two of its points because its top happens to sit
    a little below the first one. (An icon level with one item stays with that item.)"""
    def item(e) -> bool:
        return isinstance(e, TextEl) and e.list_level is not None

    def beside(c, run: list) -> bool:
        w = c.bbox[2] - c.bbox[0]
        level = [t for t in run if min(t.bbox[3], c.bbox[3]) - max(t.bbox[1], c.bbox[1]) > 0]
        return w > 0 and len(level) >= 2 and all(
            min(t.bbox[2], c.bbox[2]) - max(t.bbox[0], c.bbox[0]) <= BESIDE_SLACK * w for t in level)
    out = list(order)
    i = 0
    while i < len(out):
        c = out[i]
        if isinstance(c, ChartEl) and 0 < i < len(out) - 1 and item(out[i - 1]) and item(out[i + 1]):
            a = i - 1
            while a > 0 and item(out[a - 1]):
                a -= 1
            b = i + 1
            while b < len(out) - 1 and item(out[b + 1]):
                b += 1
            run = out[a:i] + out[i + 1:b + 1]
            if beside(c, run):
                out = out[:i] + out[i + 1:b + 1] + [c] + out[b + 1:]
                continue
        i += 1
    return out


class _Panel:
    """A drawn box with the elements inside it, read as one block (_panels_first)."""

    def __init__(self, box: tuple, members: list):
        self.box = box
        self.members = members
        self.bbox = (min([box[0]] + [m.bbox[0] for m in members]), min([box[1]] + [m.bbox[1] for m in members]),
                     max([box[2]] + [m.bbox[2] for m in members]), max([box[3]] + [m.bbox[3] for m in members]))


# Two boxes' side edges this close are one edge (a layout program's rounding)
CARD_EDGE = 2.0


def _tabbed_cards(boxes: list, elements: list) -> list:
    """A card drawn as a title tab over its body: two boxes of one width (left and right edges
    within CARD_EDGE), the shorter on top, its foot running a little way over the body's top (less
    than half the tab's height: the seam), the tab holding a title and nothing but text (two tiles
    stacked, the upper's shadow over the lower — a figure, an icon in it — are no tab and body).
    Crossing, neither is a panel (_panels_first), so a row
    of such cards reads all their titles across before any body. The card is one box (the two
    together, added: a panel read whole, its title first) and the tab is cut at the body's top, so
    inside the card the two no longer cross: tab, then body. A box that would pair with two others
    (a stack of boxes run into each other) makes no card."""
    pairs = []
    uniq = list(dict.fromkeys(tuple(x[:4]) for x in boxes))     # (a box listed twice is one box)
    for t in uniq:
        for b in uniq:
            if t == b or abs(t[0] - b[0]) > CARD_EDGE or abs(t[2] - b[2]) > CARD_EDGE:
                continue
            seam = t[3] - b[1]
            if t[1] < b[1] and 0 < seam < 0.5 * (t[3] - t[1]) and t[3] - t[1] < b[3] - b[1]:
                on_tab = [e for e in elements if _in_panel(e, (t[0], t[1], t[2], b[1]))]
                if any(isinstance(e, TextEl) and e.kind == "heading" for e in on_tab) \
                        and all(isinstance(e, TextEl) for e in on_tab):
                    pairs.append((t, b))
    if not pairs:
        return boxes
    used = [x for t, b in pairs for x in (t, b)]
    pairs = [(t, b) for t, b in pairs if sum(1 for x in used if x == t) == 1 and sum(1 for x in used if x == b) == 1]
    if not pairs:
        return boxes
    tabs = {t: (t[0], t[1], t[2], b[1]) for t, b in pairs}
    return [tabs.get(tuple(x[:4]), x) for x in boxes] + [(min(t[0], b[0]), t[1], max(t[2], b[2]), b[3]) for t, b in pairs]


def _in_panel(e, box: tuple) -> bool:
    """`e` is set inside drawn box `box`: within its width, its foot inside it and its middle
    below the box's top (a title tab set across the top edge of its frame is the frame's)."""
    x0, y0, x1, y1 = e.bbox
    return x0 >= box[0] - 2 and x1 <= box[2] + 2 and y1 <= box[3] + 2 and (y0 + y1) / 2 >= box[1] \
        and y0 >= box[1] - (y1 - y0)


def _panels_first(elements: list, boxes: list, read, keys: dict, key) -> list:
    """Elements in reading order, each drawn panel read whole: the outermost boxes holding two
    or more of the elements (and not all of them) become one block each, ordered among the
    other elements by `read`, then opened up and their own contents read the same way (a panel
    inside a panel likewise). Each panel's edges divide the page like a drawn column line, so
    panels side by side are read one after the other, left to right (_Drawn gutters)."""
    if len(elements) < 3 or not boxes:
        return read(elements)
    held = []
    for b in boxes:
        ms = [e for e in elements if _in_panel(e, b)]
        # (a box that text runs out of — a line centred in it reaching past its edge — doesn't
        # hold its contents: no panel)
        if 2 <= len(ms) < len(elements) and not any(
                not _in_panel(e, b) and isinstance(e, TextEl) and b[0] <= (e.bbox[0] + e.bbox[2]) / 2 <= b[2]
                and b[1] <= (e.bbox[1] + e.bbox[3]) / 2 <= b[3] for e in elements):
            held.append((b, ms))
    # outermost first; a box crossing one already taken is no panel at this level
    held.sort(key=lambda t: -(t[0][2] - t[0][0]) * (t[0][3] - t[0][1]))
    panels: list[_Panel] = []
    taken: set[int] = set()
    for b, ms in held:
        if any(id(m) in taken for m in ms):
            continue
        if any(min(b[2], q.box[2]) > max(b[0], q.box[0]) and min(b[3], q.box[3]) > max(b[1], q.box[1]) for q in panels):
            continue
        panels.append(_Panel(b, ms))
        taken |= {id(m) for m in ms}
    if not panels:
        return read(elements)
    _heads_over(panels, elements, taken)
    for q in panels:
        keys[id(q)] = (*key(q), 0)
    edges = [_Drawn(g) for q in panels for g in ((q.bbox[0] - 2, q.bbox[1], q.bbox[0], q.bbox[3]),
                                                  (q.bbox[2], q.bbox[1], q.bbox[2] + 2, q.bbox[3]))]
    # ...and down the whole page, where nothing crosses it: a column of text beside a column of
    # panels set one under the other is read text column, then panels (not row by row across
    # both) — only where one side holds no panel, so a grid of framed tiles still reads by rows
    edges += [_Channel(g) for q in panels for g in ((q.bbox[0] - 2, -1e6, q.bbox[0], 1e6),
                                                     (q.bbox[2], -1e6, q.bbox[2] + 2, 1e6))]
    out = []
    for e in read([e for e in elements if id(e) not in taken] + panels, edges):
        if isinstance(e, _Panel):
            inner = [b for b in boxes if b != e.box and b[0] >= e.box[0] - 1 and b[1] >= e.box[1] - 1
                     and b[2] <= e.box[2] + 1 and b[3] <= e.box[3] + 1]
            # (two stacks of text side by side in the panel are its columns: _stack_gutter)
            stack = _stack_gutter(e.members)
            out += _panels_first(e.members, inner, read if not stack else
                                 (lambda es, extra=(), _s=stack: read(es, list(extra) + _s)), keys, key)
        else:
            out.append(e)
    return out


STACK_EDGE = 3.0   # points: blocks starting this close stand at one left edge (one stack)


def _stack_gutter(members: list) -> list:
    """Two stacks of text side by side inside one drawn panel (a stakeholder card: "Consultation
    Mechanism", its points, "Key Issues", its points | "Select Stakeholder Engagements …", its
    passage): its columns, though no gutter of running text qualifies between them (one column
    a list of short points ending far from the gap, the other a few lines). The right stack: two
    blocks or more starting at one left edge; the left: two blocks or more beside it, wholly left
    of that edge, at one left edge of their own (but for the row its first line opens: a card's
    header row, "Frequency of Engagement | Ongoing"); each stack holds a block of two lines or more,
    and not every block of the right stack is level with one of the left (a name beside each
    description reads row by row). [the gutter between them, as a drawn line] or []."""
    texts = [e for e in members if isinstance(e, TextEl)]
    if len(texts) < 4:
        return []
    for edge in sorted({round(e.bbox[0]) for e in texts}):
        right = [e for e in texts if abs(e.bbox[0] - edge) <= STACK_EDGE]
        if len(right) < 2 or not any(len(e.lines) >= 2 for e in right):
            continue
        top, bottom = min(e.bbox[1] for e in right), max(e.bbox[3] for e in right)
        beside = [e for e in texts if e not in right and e.bbox[3] > top]
        left = [e for e in beside if e.bbox[2] <= edge - STACK_EDGE]
        # (the left stack's own edge, under the row its top line may share with another block —
        # the card's header row, "Frequency of Engagement | Ongoing", set across it)
        head = min(left, key=lambda e: e.bbox[1]) if left else None
        rest = [e for e in left if head is None or abs(e.bbox[1] - head.bbox[1]) >= 0.5 * (head.bbox[3] - head.bbox[1])]
        if len(left) < 2 or len(left) < len(beside) or not any(len(e.lines) >= 2 for e in left) or len(rest) < 2 \
                or max(e.bbox[0] for e in rest) - min(e.bbox[0] for e in rest) > STACK_EDGE:
            continue
        if all(any(abs(r.bbox[1] - l.bbox[1]) < 0.5 * (r.bbox[3] - r.bbox[1]) / len(r.lines) for l in left) for r in right):
            continue
        x0 = max(e.bbox[2] for e in left)
        return [_Drawn((x0, top, edge, max([bottom] + [e.bbox[3] for e in left])))]
    return []


# A panel's head sits right over its frame: no further above it than this many of its own line
# heights (a heading set over a box, its padding between them; a slide title is set further up)
HEAD_GAP = 1.5
HEAD_MAX_LINES = 2


def _head_over(box: tuple, elements: list, skip: set, frames: list) -> "TextEl | None":
    """The short heading set right over drawn panel `box`, within its width, with nothing between
    them (None if there is none, or if it stands over another frame of `frames` as well)."""
    x0, y0, x1, _ = box
    best = None
    cands: list = []
    for e in elements:
        if id(e) in skip or not isinstance(e, TextEl) or not e.words or len(e.lines) > HEAD_MAX_LINES:
            continue
        if e.list_level is not None or _bullet(_text(e)):
            continue
        h = max(w.h for w in e.words)
        if not (e.bbox[0] >= x0 - 2 and e.bbox[2] <= x1 + 2 and e.bbox[3] <= y0 + 2 and y0 - e.bbox[3] <= HEAD_GAP * h):
            continue
        # (nothing set between the heading and the frame)
        if any(o is not e and o.bbox[1] >= e.bbox[3] - 1 and o.bbox[3] <= y0 + 1
               and min(o.bbox[2], e.bbox[2]) > max(o.bbox[0], e.bbox[0]) for o in elements):
            continue
        cands.append(e)
        if best is None or e.bbox[3] > best.bbox[3]:
            best = e
    # (one line of its own: two texts side by side over the frame — a row of captions over a bar,
    # a title and a unit note over a table — are no one's heading)
    if best is not None and any(c is not best and min(c.bbox[3], best.bbox[3]) - max(c.bbox[1], best.bbox[1]) > 0
                                for c in cands):
        return None
    # (one panel's head only: a heading over two frames side by side, their tops both right under
    # it, heads neither)
    if best is not None:
        h = max(w.h for w in best.words)
        if any(f != box and best.bbox[0] < f[2] - 2 and best.bbox[2] > f[0] + 2 and best.bbox[3] - 2 <= f[1] <= y0 + h
               and not (f[0] >= x0 - 1 and f[2] <= x1 + 1) for f in frames):
            return None
    return best


def _heads_over(panels: list, elements: list, taken: set) -> None:
    """A short heading set right over a drawn panel, within the panel's width, with nothing between
    them, is that panel's head: it joins the panel and is read with it, first (a row of framed
    columns each headed by its name above the frame reads name, its column, next name, next
    column — not all the names and then the columns)."""
    frames = [q.box for q in panels]
    for q in panels:
        best = _head_over(q.box, elements, taken, frames)
        if best is not None:
            q.members.insert(0, best)
            taken.add(id(best))
            q.bbox = (min(q.bbox[0], best.bbox[0]), best.bbox[1], max(q.bbox[2], best.bbox[2]), q.bbox[3])


def _titles_before(order: list, titles: dict) -> list:
    """Each picture's title tab (one line set right over it, within its width) read right before
    it, not with the other tabs of the row the pictures stand in."""
    if not titles:
        return order
    out = [e for e in order if id(e) not in titles]
    for e in order:
        c = titles.get(id(e))
        if c is None:
            continue
        i = next((k for k, x in enumerate(out) if x is c), None)
        out.insert(len(out) if i is None else i, e)
    return out


def _title_over(e: "TextEl", charts: list) -> "ChartEl | None":
    """The picture or chart whose title `e` is: one line over the picture's top, its middle within
    the picture's width, nearer to it than half the picture's height (a title tab set on the
    panel the picture stands in, its padding between them)."""
    if len(e.lines) != 1 or not e.words:
        return None
    x0, _, x1, y1 = e.bbox
    h = max(w.h for w in e.words)
    over = [c for c in charts if c.bbox[0] <= (x0 + x1) / 2 <= c.bbox[2]
            and c.bbox[1] - max(h, 0.5 * (c.bbox[3] - c.bbox[1])) <= y1 <= c.bbox[1] + h]
    return min(over, key=lambda c: abs(y1 - c.bbox[1]), default=None)


def _captions_after(order: list, captions: dict) -> list:
    """Each caption read right after its picture (and the picture's axis line), wherever the
    reading order put it (a row of pictures with their captions in a row under them: picture,
    caption, picture, caption — never three pictures and then three captions)."""
    if not captions:
        return order
    out = [e for e in order if id(e) not in captions]
    for e in order:
        c = captions.get(id(e))
        if c is None:
            continue
        i = next((k for k, x in enumerate(out) if x is c), None)
        if i is None:
            out.append(e)
            continue
        i += 1
        while i < len(out) and isinstance(out[i], TextEl) and (_axis_under(out[i], [c]) or captions.get(id(out[i])) is c):
            i += 1
        out.insert(i, e)
    return out


def _read_order(elements: list, dividers, keys: dict, key, extra=()) -> list:
    words = [w for e in elements if isinstance(e, TextEl) for w in e.words]
    gutters = column_gutters(words, _obstacles(elements, words)) + list(extra)
    # a line drawn down the page between columns, with no text across it, divides them too
    for x0, y0, x1, y1 in dividers or []:
        if not any(w.bbox[0] < x1 and w.bbox[2] > x0 and w.bbox[1] < y1 and w.bbox[3] > y0 for w in words):
            gutters.append(_Drawn((x0 - 1, y0, x1 + 1, y1)))
    if not gutters:
        return sorted(elements, key=lambda e: keys[id(e)])
    return _column_order(elements, gutters, lambda e: keys[id(e)], _reads_right_to_left(words))


# ------------------------------------------------------------------ columns
class _Drawn(tuple):
    """A column gutter the PDF draws: a line down the page between the columns."""


# A picture at least this share of a set's height, beside the rest of it, is a column of its own
# (_column_order): a spread's photo page, a tall photo beside a slide's text.
PICTURE_COLUMN = 0.8


# Lines of two blocks side by side whose middles are this share of a line apart are not one row
# (a row of a table or list sets both sides on one baseline, to a fraction of a point)
OFF_ROW = 0.15
BAND_TOUCH = 1.0   # points: boxes overlapping by no more than this only touch
GUTTER_APART_LINES = 3


class _Apart(_Drawn):
    """A gutter between two blocks whose lines don't share rows (column_gutters): columns, never
    a table's rows read across."""


def _tiles_level(left: list, right: list) -> bool:
    """Some panel on one side starts level with one on the other — tops apart by no more than
    TILE_LEVEL of the shorter one's height: tiles of a grid set in rows."""
    return any(abs(a.bbox[1] - b.bbox[1]) <= TILE_LEVEL * min(a.bbox[3] - a.bbox[1], b.bbox[3] - b.bbox[1])
               for a in left for b in right)


# Tiles of one row of a grid start level: their tops within this share of the shorter tile's height
TILE_LEVEL = 0.25


class _Channel(_Drawn):
    """A drawn panel's edge carried down the page (_panels_first): a gutter only between a column
    of panels and a column with none."""



# A column gutter is at least this many text heights wide: wider than any space between words
# (a word space is a quarter to half of the type size, even in justified lines), as narrow as
# the gutters reports set between columns.
GUTTER_MIN = 0.8
# A gutter has text on both sides in at least this many lines: a column pair, not a chance gap
# between words lined up in a few lines, nor a few names set beside their roles.
GUTTER_LINES = 5
# A column of running text fills its lines up to about the gutter (ragged by a word or two):
# the median line on the left ends within this many text heights of it. A list of short labels
# with their values set well to the right ends its labels far short of them. Lines that hold
# GUTTER_LONG words or more are running text however they are aligned (centred in a box, a
# spread's facing page): no label list holds such lines.
GUTTER_RAGGED = 3.0
GUTTER_LONG = 6
# Columns of running text hold words a line on both sides (median count of words with letters):
# at least two on each side (a narrow column of long words) and more on one of them. Label/value
# lists and tables (a name, then a figure; a name, then a role) are read row by row as before.
GUTTER_WORDS = 2
# A list's columns: this many lines with a point opening on each side of the band, and none
# without, make a gutter (two rows of points side by side are already two columns of a list).
GUTTER_LIST_LINES = 2
# A gutter ends where the text stops for longer than this many text heights: a column's
# paragraphs are set closer than that, separate panels of a slide further apart.
GUTTER_BREAK = 3.0


def _obstacles(elements: list, words: list[Word]) -> list[tuple[float, float, float, float]]:
    """Boxes of the page's pictures, charts and tables that a gutter can't run through: every
    element that isn't text, except one with text set over it (a backdrop, a photo behind a
    caption), which is behind the text, not between it."""
    out = []
    for e in elements:
        if isinstance(e, TextEl):
            continue
        b = e.bbox
        if any(b[0] <= w.xc <= b[2] and b[1] <= w.yc <= b[3] for w in words):
            continue
        out.append(_PanelBox(b) if isinstance(e, _Panel) else tuple(b))
    return out


class _PanelBox(tuple):
    """A drawn panel's box among a page's obstacles (_obstacles): a column's own block of text in
    a frame, so a gutter beside it runs on up (or down) past it (_extend)."""


def _pieces(xs: list[tuple], min_w: float) -> list[tuple[float, float, int, int]]:
    """One row's words (x-intervals, left to right, 1 for a word with a letter in it and 1 for a
    list mark opening a point) as runs set less than min_w apart: (left, right, number of words
    with letters, 1 when the run opens with a list mark)."""
    out: list[list] = []
    for a, b, n, *m in sorted(xs):
        yc = m[1] if len(m) > 1 else None
        if out and a - out[-1][1] < min_w:
            out[-1][1] = max(out[-1][1], b)
            out[-1][2] += n
            if yc is not None:
                out[-1][5].append(yc)
        else:
            out.append([a, b, n, m[0] if m else 0, None, [] if yc is None else [yc]])
    # (the fifth field: the run's middle height, the mean of its words' — None for a picture)
    return [(p[0], p[1], p[2], p[3], statistics.mean(p[5]) if p[5] else None) for p in out]


def _row_spans(ln: list[Word]) -> list[tuple[float, float, int, int]]:
    """A line's words as x-intervals for the gutter sweep (_pieces). A list mark reaches on to the
    word it opens ("•" | "Classic Longs"): the space a bullet's indent leaves after it is no gutter."""
    ln = sorted(ln, key=lambda w: w.bbox[0])
    out = []
    for k, w in enumerate(ln):
        nxt = ln[k + 1] if k + 1 < len(ln) else None
        mark = int(nxt is not None and w.text.strip() and all(list_mark(ch) for ch in w.text.strip())
                   and bool(lead_list_mark(w.text.strip() + " " + nxt.text)))
        out.append((w.bbox[0], max(w.bbox[2], nxt.bbox[0]) if mark else w.bbox[2],
                    int(any(ch.isalpha() for ch in w.text)), mark, w.yc))
    return out


def _off_row(a: tuple, b: tuple, med_h: float) -> int:
    """1 when two runs of words on one swept line sit at different heights (their middles more
    than OFF_ROW of a line apart): lines of two blocks set at their own pitch, not one row."""
    return int(a[4] is not None and b[4] is not None and abs(a[4] - b[4]) > OFF_ROW * med_h)


def column_gutters(words: list[Word], obstacles: list | None = None) -> list[tuple[float, float, float, float]]:
    """The page's column gutters as (x0, y0, x1, y1): vertical bands of white space between
    columns of running text. Lines are swept top to bottom; a band starts at a gap between two
    runs of words in one line at least GUTTER_MIN text heights wide and lives on while every
    line below leaves it empty (a line set in one column only leaves it empty too). A line or a
    picture/table that crosses the band ends it (a full-width title under or over the columns, a
    picture across them): so the columns above and below it are separate column sets. Only a band
    with GUTTER_LINES lines of text on both sides, each side holding running text (GUTTER_WORDS
    words with letters a line, counted over all that side's words in the line; filled up to the
    gutter, or GUTTER_LONG words), is a gutter. All lengths are measured in the text's own height."""
    words = [w for w in words if w.text.strip()]
    if len(words) < 2 * GUTTER_LINES:
        return []
    med_h = statistics.median(w.h for w in words)
    min_w = GUTTER_MIN * med_h
    rows = [(min(w.bbox[1] for w in ln), max(w.bbox[3] for w in ln), _row_spans(ln), True)
            for ln in group_lines(words)]
    # (a panel's row is marked None: no text of the sweep, but a column's own text, see _extend)
    rows += [(b[1], b[3], [(b[0], b[2], 0, 0)], None if isinstance(b, _PanelBox) else False) for b in (obstacles or [])]
    rows.sort(key=lambda r: (r[0], r[1]))
    active: list[dict] = []
    done: list[dict] = []
    for y0, y1, xs, is_text in rows:
        pieces = _pieces(xs, min_w)
        alive = []
        for g in active:
            if is_text and y0 - g["last"] > GUTTER_BREAK * med_h:
                done.append(g)
                continue
            # the free stretch of this row the band falls in
            free = [(-1e9, pieces[0][0])] + [(a[1], b[0]) for a, b in zip(pieces, pieces[1:])] + [(pieces[-1][1], 1e9)]
            best = max(free, key=lambda f: min(f[1], g["x1"]) - max(f[0], g["x0"]))
            x0, x1 = max(best[0], g["x0"]), min(best[1], g["x1"])
            if x1 - x0 < min_w:
                done.append(g)
                continue
            g["x0"], g["x1"] = x0, x1
            if is_text:
                g["last"] = y1
                g["y1"] = max(g["y1"], y1)
                left = [p for p in pieces if p[1] <= x0 + 0.5]
                right = [p for p in pieces if p[0] >= x1 - 0.5]
                if left and right:
                    g["both"].append((sum(p[2] for p in left), sum(p[2] for p in right), left[-1][1],
                                      int(bool(left[-1][3] and right[0][3] and left[-1][2] and right[0][2])),
                                      _off_row(left[-1], right[0], med_h), left[-1][0], right[0][0], right[0][1]))
            alive.append(g)
        active = alive
        if is_text:
            for a, b in zip(pieces, pieces[1:]):
                if not any(g["x0"] < b[0] and a[1] < g["x1"] for g in active):
                    active.append({"x0": a[1], "x1": b[0], "y0": y0, "y1": y1, "last": y1,
                                   "both": [(a[2], b[2], a[1], int(bool(a[3] and b[3] and a[2] and b[2])),
                                             _off_row(a, b, med_h), a[0], b[0], b[1])]})
    out = []
    for g in done + active:
        both = g["both"]
        # Points of a list set in columns: lines across the band with a point opening on each
        # side of it (its mark, then words), at least half of them (the others a point's wrapped
        # line). A list's columns, however few its lines and however short its points: read
        # column by column, as such a list flows.
        marked = sum(b[3] for b in both)
        if marked >= GUTTER_LIST_LINES and 2 * marked >= len(both):
            out.append(_extend(g, rows, min_w, med_h))
            continue
        # Two blocks of lines side by side whose lines don't share rows (an auditor's block
        # beside the Board's signatures, each set at its own line pitch): most lines across the
        # band (half or more) have the words on its two sides at different heights. Separate columns, however
        # short their lines: a list of labels and values, or names and roles, keeps each row's
        # two sides on one line.
        apart = sum(b[4] for b in both)
        if len(both) >= GUTTER_APART_LINES and 2 * apart >= len(both) and all(b[0] and b[1] for b in both):
            out.append(_Apart(_extend(g, rows, min_w, med_h)))
            continue
        # Two stacks of lines side by side, each set flush to one edge with lines of different
        # lengths (two signatories' "Sd/-", title and DIN, each stack flush right), words on both
        # sides of every line: two blocks, each read whole — however few their lines, and though
        # they share baselines (a table's text columns are set flush left, its figures carry no words).
        if len(both) >= GUTTER_APART_LINES and all(b[0] and b[1] for b in both) and _flush_stacks(both, med_h):
            out.append(_Apart(_extend(g, rows, min_w, med_h)))
            continue
        if len(both) < GUTTER_LINES:
            continue
        sides = (statistics.median(b[0] for b in both), statistics.median(b[1] for b in both))
        ragged = statistics.median(g["x0"] - b[2] for b in both)
        if min(sides) >= GUTTER_WORDS and max(sides) > GUTTER_WORDS and \
                (ragged <= GUTTER_RAGGED * med_h or sides[0] >= GUTTER_LONG):
            out.append(_extend(g, rows, min_w, med_h))
    return out


FLUSH = 1.0   # points: line ends this close are set flush to one edge
GRAZE = 0.25  # text heights: a picture ending this little past a gutter's far edge only grazes it (_extend)


def _flush_stacks(both: list, med_h: float) -> bool:
    """The lines on each side of a band end flush right (their right edges within FLUSH of each
    other) while starting at different places (a ragged left edge, by more than a line's height),
    on both sides: stacks set flush right, as signatures are. (both: column_gutters' records —
    left end, left start, right start, right end at fields 2, 5, 6, 7.)"""
    def flush_right(ends, starts):
        return max(ends) - min(ends) <= FLUSH and max(starts) - min(starts) > med_h
    return flush_right([b[2] for b in both], [b[5] for b in both]) and \
        flush_right([b[7] for b in both], [b[6] for b in both])


def _extend(g: dict, rows: list, min_w: float, med_h: float) -> tuple[float, float, float, float]:
    """A gutter's full height: from where its band first has text on both sides, up and down
    through the lines that leave the band empty (a column that starts higher or runs on lower
    than its neighbour), to a line or picture across it or a break in the text."""
    def free(r):
        # (a picture or panel set in one column whose edge reaches across the band to no more
        # than a point or two past it — a card's frame or shadow at the column's head, ending at
        # the next column's text — is nothing across the columns: the gutter runs on past it; the
        # picture is placed among its column's lines by the reading order, _column_order's loose)
        return not any(a < g["x1"] - 0.5 and b > g["x0"] + 0.5 and not (
            r[3] is not True and (b <= g["x1"] + GRAZE * med_h or a >= g["x0"] - GRAZE * med_h))
            for a, b, *_ in _pieces(r[2], min_w))
    # A drawn panel set in one column (a framed heading at the column's head) is that column's
    # text: the gutter runs on past it as past a line of the column (r[3] is None for a panel).
    y0, y1 = g["y0"], g["y1"]
    for r in sorted((r for r in rows if r[1] <= y0), key=lambda r: -r[1]):
        if not free(r):
            break
        if r[3] or r[3] is None:
            if y0 - r[1] > GUTTER_BREAK * med_h:
                break
            y0 = r[0]
    for r in sorted((r for r in rows if r[0] >= y1), key=lambda r: r[0]):
        if not free(r):
            break
        if r[3] or r[3] is None:
            if r[0] - y1 > GUTTER_BREAK * med_h:
                break
            y1 = r[1]
    return (g["x0"], y0, g["x1"], y1)


def _reads_right_to_left(words: list[Word]) -> bool:
    """The page's script reads right to left: most of its letters are right-to-left ones
    (Unicode bidirectional class R or AL: Hebrew, Arabic, …)."""
    rtl = ltr = 0
    for w in words:
        for ch in w.text:
            d = unicodedata.bidirectional(ch)
            if d in ("R", "AL"):
                rtl += 1
            elif d == "L":
                ltr += 1
    return rtl > ltr


def _column_order(elements: list, gutters: list, key, rtl: bool = False) -> list:
    """Elements in reading order by a recursive X-Y cut. A set is cut down a gutter when every
    element lies wholly on one side of it (and the gutter runs beside elements on both sides):
    the left column is read first, then the right (right first in a right-to-left script). A set
    no gutter cuts cleanly (a full-width title or a picture runs across its columns) is cut across
    into bands at the white space between its elements, top to bottom; bands that one gutter
    cuts the same way are kept together (the columns' paragraphs breaking at the same height are
    still one set of columns). Cuts are made only at gutters between running text: a table or a
    list of labels and figures keeps its row-by-row order."""
    def cut(es, g):
        gx0, gy0, gx1, gy1 = g
        left, right = [], []
        for e in es:
            ex0, ey0, ex1, ey1 = e.bbox
            # an element wholly above or below the gutter isn't in its columns (a picture at the
            # head of a column, starting a little higher than the column's text, is)
            if ey1 <= gy0 or ey0 >= gy1:
                return None
            # (a box drawn round a column's text may run on into the gutter: it is that column's
            # as long as it doesn't reach the text on the other side)
            if ex1 <= gx1 - 1:
                left.append(e)
            elif ex0 >= gx0 + 1:
                right.append(e)
            else:
                return None
        if not (left and right):
            return None
        # (a panel's edge carried down the page parts a column of panels from a column with none,
        # and nothing else: not two columns of panels set in rows (a grid of tiles reads by rows),
        # nor lines with no panel on either side. A side of nothing but panels beside a column of
        # text with a box of its own, no panel of one side level with one of the other
        # (_tiles_level), is no grid either: the text column, then the column of panels.)
        if isinstance(g, _Channel):
            lp, rp = [e for e in left if isinstance(e, _Panel)], [e for e in right if isinstance(e, _Panel)]
            if not lp and not rp or lp and rp and (_tiles_level(lp, rp) or len(lp) < len(left) and len(rp) < len(right)):
                return None
        # Rows of a list or a table (an item and its value, a name and its role) set as one line
        # each, side by side at the same height, are read across, row by row: not columns.
        # (Two points of a list side by side, each opened by its mark, are no such row: they are
        # the list's columns.)
        def pairs(e):
            return isinstance(e, TextEl) and len(e.lines) == 1 and any(
                isinstance(o, TextEl) and len(o.lines) == 1 and abs(o.bbox[1] - e.bbox[1]) < 0.5 * (e.bbox[3] - e.bbox[1])
                and not (_bullet(_text(e)) and _bullet(_text(o)))
                for o in right)
        # (not across a line drawn between the columns: the PDF itself says they are columns, and
        # two columns' headings side by side are no row of a table)
        if not isinstance(g, _Drawn) and sum(1 for e in left if pairs(e)) * 2 > len(left):
            return None
        return left, right

    def carried(es, g):
        """The set's top band (its elements above the first white space across both columns)
        when the band's left column ends mid-sentence and its right column opens in lower case:
        a text set in two columns within the band (its sentence carried from the left column to
        the right), read band by band, not each column down the whole page. Bands at the top
        with text in one column only (the text's heading, set over its left column) are read
        first, with it: the band looked at is the first with text in both columns. The band ends
        at a break across both columns at least a line high (a heading or a rule across the page
        under it): two columns whose paragraphs happen to part at one height are no such band."""
        order = sorted(es, key=lambda e: (e.bbox[1], e.bbox[3]))
        bottom = order[0].bbox[3]
        for k, e in enumerate(order[1:], start=1):
            if e.bbox[1] >= bottom - BAND_TOUCH:
                band = order[:k]
                left = [x for x in band if isinstance(x, TextEl) and x.bbox[2] <= g[2] - 1]
                right = [x for x in band if isinstance(x, TextEl) and x.bbox[0] >= g[0] + 1]
                if not left and not right:
                    return None
                if not left or not right:
                    bottom = max(bottom, e.bbox[3])
                    continue
                if e.bbox[1] - bottom < statistics.median(x.size for x in left + right):
                    return None
                last = _text(max(left, key=lambda x: x.bbox[3])).rstrip()
                nxt = _text(min(right, key=lambda x: x.bbox[1]))
                if last and last[-1] not in ".!?:;)\"”’" and _starts_lower(nxt):
                    return band, order[k:]
                return None
            bottom = max(bottom, e.bbox[3])
        return None

    def xy(es):
        if len(es) <= 1:
            return list(es)
        for g in sorted(gutters, key=lambda g: g[1] - g[3]):
            sides = cut(es, g)
            if sides:
                flow = None if rtl else carried(es, g)
                if flow:
                    return xy(flow[0]) + xy(flow[1])
                first, second = (sides[1], sides[0]) if rtl else sides
                return xy(first) + xy(second)
        # bands across the set, at the white space between its elements
        bands: list[list] = []
        bottom = None
        for e in sorted(es, key=lambda e: (e.bbox[1], e.bbox[3])):
            # (lines whose boxes touch by a point — a descender over the next line's ascender —
            # don't overlap: BAND_TOUCH)
            if bands and e.bbox[1] < bottom - BAND_TOUCH:
                bands[-1].append(e)
                bottom = max(bottom, e.bbox[3])
            else:
                bands.append([e])
                bottom = e.bbox[3]
        if len(bands) == 1:
            # A picture standing the set's whole height beside the rest (a spread's photo page
            # beside its text page), nothing crossing the space between them: the picture's side
            # and the other side are read one after the other, so the other side's own columns
            # and bands are found (otherwise the picture makes the set one band, read row by row).
            top, bot = min(e.bbox[1] for e in es), max(e.bbox[3] for e in es)
            for pic in es:
                if isinstance(pic, (TextEl, _Panel)) or pic.bbox[3] - pic.bbox[1] < PICTURE_COLUMN * (bot - top):
                    continue
                for side in (0, 1):
                    x = pic.bbox[2] if side == 0 else pic.bbox[0]
                    near = [e for e in es if (e.bbox[2] <= x + 1 if side == 0 else e.bbox[0] >= x - 1)]
                    far = [e for e in es if e not in near]
                    if far and all((e.bbox[0] >= x - 1 if side == 0 else e.bbox[2] <= x + 1) for e in far):
                        first, second = (near, far) if side == 0 else (far, near)
                        if rtl:
                            first, second = second, first
                        return xy(first) + xy(second)
            return loose(es)
        merged: list[list] = [bands[0]]
        for k, band in enumerate(bands[1:], start=1):
            # (a panel's edge carried down the page joins two bands into one set of columns only
            # when it parts each of them on its own: a text column running on beside a second
            # panel, not a lone address box over the lines under it)
            # (nor does a picture set across the gutter between them — in this band or in the
            # lines above — part a column's lines from the lines above: their text is cut the same
            # way, the picture is placed by loose())
            def words_only(es):
                return [e for e in es if not isinstance(e, ChartEl)]
            # (nor a band of headings only, under the columns' ends, over what runs across the
            # gutter below it — "Board Committees" at the foot of the left column, over the
            # committees' tables set across the page: it heads them, read after both columns)
            heads_next = k + 1 < len(bands) and all(isinstance(e, TextEl) and e.kind == "heading" for e in band) \
                and not any(cut(merged[-1] + band + bands[k + 1], g) for g in gutters)
            if not heads_next and (any(cut(merged[-1] + band, g) and (not isinstance(g, _Channel) or (cut(merged[-1], g) and cut(band, g)))
                   for g in gutters) or (len(words_only(merged[-1] + band)) < len(merged[-1] + band) and words_only(band)
                                         and words_only(merged[-1]) and any(
                    not isinstance(g, _Channel) and cut(words_only(merged[-1] + band), g) for g in gutters))):
                merged[-1] = merged[-1] + band
            else:
                merged.append(band)
        if len(merged) == 1:
            return loose(es)
        return [e for band in merged for e in xy(band)]

    def loose(es):
        # A picture set across two columns (an icon cluster between them) chains their lines into
        # one band, read row by row across both. The text is read on its own (its bands and
        # columns), and each such picture is put back before the first text under it that it
        # stands over (or by its place on the page): one column, then the next.
        # (pictures and charts only: a table or a key figure is read where the text puts it)
        pics = [e for e in es if isinstance(e, ChartEl)]
        text = [e for e in es if not isinstance(e, ChartEl)]
        if not pics or len(text) < 2:
            return sorted(es, key=key)
        order = xy(text)
        if order == sorted(text, key=key):
            return sorted(es, key=key)
        out = list(order)
        for pic in sorted(pics, key=key):
            under = [k for k, x in enumerate(out) if x.bbox[1] >= pic.bbox[1] - 1
                     and min(x.bbox[2], pic.bbox[2]) > max(x.bbox[0], pic.bbox[0])]
            i = under[0] if under else next((k for k, x in enumerate(out) if key(x) > key(pic)), len(out))
            out.insert(i, pic)
        return out

    return xy(elements)


def _split_at_gutters(seg: Segment, gutters: list) -> list[Segment]:
    """A segment that runs across a column gutter (two columns' lines set closer than the gap
    that splits a line's pieces) is two pieces, one per column."""
    out = [[seg.words[0]]]
    for w in seg.words[1:]:
        prev = out[-1][-1]
        if any(prev.bbox[2] <= g[0] + 0.5 and w.bbox[0] >= g[2] - 0.5 and g[1] - 1 <= w.yc <= g[3] + 1 for g in gutters):
            out.append([w])
        else:
            out[-1].append(w)
    return [Segment(ws) for ws in out]


def _split_at_dividers(seg: Segment, dividers: list) -> list[Segment]:
    """A segment cut where a drawn divider runs between two of its words set more than a word
    space apart (over 0.6 of their type size): the two sides are two cells."""
    out = [[seg.words[0]]]
    for w in seg.words[1:]:
        prev = out[-1][-1]
        size = max(prev.size or prev.h, w.size or w.h)
        if w.bbox[0] - prev.bbox[2] > 0.6 * size and any(
                prev.bbox[2] <= d[0] + 0.5 and w.bbox[0] >= d[2] - 0.5 and d[1] - 1 <= w.yc <= d[3] + 1 for d in dividers):
            out.append([w])
        else:
            out[-1].append(w)
    return [Segment(ws) for ws in out]


def _caption_under(e: "TextEl", charts: list) -> "ChartEl | None":
    """The picture or chart whose caption `e` is: one line, its top within a line's height under
    the picture's area, its middle within the picture's width. It reads right after the picture,
    not after the other pictures of the row the picture stands in."""
    if len(e.lines) != 1 or not e.words:
        return None
    x0, y0, x1, _ = e.bbox
    h = max(w.h for w in e.words)
    under = [c for c in charts if c.bbox[0] <= (x0 + x1) / 2 <= c.bbox[2] and c.bbox[3] - h <= y0 <= c.bbox[3] + h]
    return min(under, key=lambda c: abs(y0 - c.bbox[3]), default=None)


def _beside_captions(elements: list, captions: dict, taken: set, boxes: list | None) -> dict:
    """{id(text): picture} for the text set beside a picture's caption (_caption_under) on the bar
    drawn under that picture: a drawn box whose top lies within a line of the picture's foot, as
    wide as the picture at most, holding the caption and that text and no other text, the two side
    by side (neither over the other's width), their tops within a line of each other. A tile's name
    and its number on the bar under its photo ("Social" / "Stewardship" | "136-237") are one
    caption, however many lines the name runs to: read with the picture, never left for the page's
    rows to put after the text beside the tiles. Captions not set on such a bar (two pictures'
    captions in a row, a caption over two lines under one photo) keep their order.
    `taken`: ids already read elsewhere (a title, an axis)."""
    by_id = {id(e): e for e in elements}
    texts = [e for e in elements if isinstance(e, TextEl) and e.words]
    out: dict = {}
    for i, c in captions.items():
        cap = by_id.get(i)
        if cap is None or not cap.words:
            continue
        h = max(w.h for w in cap.words)
        for b in boxes or []:
            if not (c.bbox[3] - h <= b[1] <= c.bbox[3] + h and b[0] >= c.bbox[0] - 2 and b[2] <= c.bbox[2] + 2) \
                    or not _inside_box(cap.bbox, b, 2.0):
                continue
            on = [e for e in texts if e is not cap and _inside_box(e.bbox, b, 2.0)]
            if not on or any(id(e) in captions or id(e) in taken for e in on):
                continue
            if all(abs(e.bbox[1] - cap.bbox[1]) <= h and (e.bbox[2] <= cap.bbox[0] or e.bbox[0] >= cap.bbox[2]) for e in on):
                out.update({id(e): c for e in on})
                break
    return out


def _axis_under(e: "TextEl", charts: list) -> "ChartEl | None":
    """The chart whose axis line `e` is: one line of two or more periods, its top within a line's
    height under the chart's area, every word within the chart's width."""
    if len(e.lines) != 1 or len(e.words) < 2 or not all(_period_word(w.text) for w in e.words):
        return None
    x0, y0, x1, _ = e.bbox
    h = max(w.h for w in e.words)
    for c in charts:
        cx0, _, cx1, cy1 = c.bbox
        if cx0 - 2 <= x0 and x1 <= cx1 + 2 and cy1 - h <= y0 <= cy1 + h:
            return c
    return None


# ------------------------------------------------------------------ tables


def _find_tables(rows: list[Row], med_h: float, rules: list | None = None,
                 frames: tuple | None = None) -> list[tuple[TableEl, list[int]]]:
    """Tables found among the rows. A note set beside a table's rows (side text right of their
    last values) doesn't end the table: those rows are cut to their values (rows[k] is replaced)
    and the note's pieces are handed back as rows of their own on the table (side_rows), to be
    read as text."""
    out = []
    i = 0
    n = len(rows)
    # Text set beside a drawn table, past the line that closes it on the right, is not the
    # table's: its pieces are cut off every line that runs through the frame (header lines too)
    # while tables are looked for, handed to the table they sit beside as side rows, and put
    # back on any line no table takes.
    edges = _frame_edges(rows, frames, rules)
    beyond = {k: cut for k, r in enumerate(rows) if (cut := _beyond_frame(r, edges))}
    whole = {k: rows[k] for k in beyond}
    for k, (inner, _side) in beyond.items():
        rows[k] = inner
    core = [_side_note(r) for r in rows]
    while i < n:
        if len(rows[i].numeric) == 0 or not _row_is_tabular(core[i][0]):
            i += 1
            continue
        j = i
        members = [i]
        while j + 1 < n:
            nxt = core[j + 1][0]
            vgap = nxt.y0 - rows[j].y1
            if vgap > 2.8 * med_h:
                break
            if _row_is_tabular(nxt) and nxt.numeric or _nil_row(nxt, rows, members):
                # (a line of values standing wholly clear of the table's rows across the page, left
                # or right of all of them, and set in another drawn box than theirs — a photo tile's
                # label on its bar, far off level with a column's page range — shares no column with
                # them: no row of theirs. A chart's labels stepping across the page, on no box of
                # their own, stay together.)
                had = [sg for k in members for sg in core[k][0].segments]
                if had and (min(sg.x0 for sg in nxt.segments) > max(sg.x1 for sg in had)
                            or max(sg.x1 for sg in nxt.segments) < min(sg.x0 for sg in had)) \
                        and not {box_round(sg.bbox, (frames[1] or []) if frames else []) for sg in nxt.segments} \
                        & {box_round(sg.bbox, (frames[1] or []) if frames else []) for sg in had}:
                    break
                members.append(j + 1)
                j += 1
                continue
            # Rows with a name and no values between rows of values: a group's name ("Expenses",
            # "Non-current liabilities", "(a) Financial Liabilities") and a row name wrapped over
            # several lines ("Changes in inventories of finished goods," / "work-in-progress and
            # intermediates  24  (2482.79)"). Every such line is set in the row-name column, left
            # of where the table's values start, and rows of values follow them.
            run = _name_only_run(rows, core, j + 1, members, med_h)
            if run:
                members.extend(run)
                j = run[-1]
                continue
            # A note set beside the table, wholly right of its values, on a line of its own between
            # two of its rows ("Strong performance by Group entities" level between "PAT" and
            # "Exceptional Items"): it doesn't end the table when rows of values carry on right
            # under it in the table's columns. It is the page's text, left out of the table.
            # (Only a note standing alone: a line of a passage set in a column beside the table
            # has the passage's other lines level with the rows above and below it.)
            right = max(sg.x1 for k in members for sg in rows[k].numeric)
            after = core[j + 2][0] if j + 2 < n else None
            lo, hi = (min(sg.x0 for sg in nxt.segments), max(sg.x1 for sg in nxt.segments)) if nxt.segments else (0, 0)
            if nxt.segments and not nxt.numeric and lo > right + med_h \
                    and _letters(nxt.text) and after is not None and _row_is_tabular(after) and after.numeric \
                    and after.y0 - nxt.y1 <= 2.8 * med_h and max(sg.x1 for sg in after.numeric) <= right + 4 \
                    and not any(sg.x1 > lo and sg.x0 < hi for r in (rows[j], rows[j + 2]) for sg in r.segments):
                j += 1
                continue
            # A row name wrapped round its values' line ("Gross Revenue from sale of products and"
            # / values / "services"): its last line, all in the row-name column, starts within
            # the height of the values' line. It is that row's, even as the table's last line.
            if nxt.segments and not nxt.numeric and not any(sg.is_nil for sg in nxt.segments) \
                    and nxt.y0 < rows[j].y1 and rows[j].numeric \
                    and all(sg.x1 < _values_left(rows, members) for sg in nxt.segments):
                members.append(j + 1)
                j += 1
                continue
            break
        # Rows of bare years/periods at the top ("2025  2024", "Year ending March  2009  2010 …")
        # are header rows, not data.
        while members and (_period_row(rows[members[0]]) or _names_with_years(rows[members[0]])):
            members.pop(0)
        numeric_rows = [k for k in members if rows[k].numeric]
        # (a table holds figures: named rows whose only "values" are dashes, "FMCG : Cigarettes  -
        # Cigarettes, Cigars etc.", are a list of names and descriptions set with a dash between)
        listed = sum(1 for k in numeric_rows if any(not sg.is_nil for sg in rows[k].numeric)) < 2 and \
            all(_letters(rows[k].segments[0].text) for k in numeric_rows)
        if len(numeric_rows) >= 2 and not listed:
            anchors = _anchors([s for k in numeric_rows for s in rows[k].numeric])
            if anchors and members:
                groups = _group_over_first_row(rows, members[0], anchors, med_h)
                members[:0] = list(range(members[0] - groups, members[0]))
            if len(anchors) >= 1:
                side = []
                for k in members:
                    if core[k][1]:
                        rows[k] = core[k][0]
                        side.append(Row(core[k][1]))
                tbl, extra = _build_table(rows, members, anchors, med_h, rules, frames)
                # One column read as two: its values set a little apart (bold totals, a value with
                # a footnote mark), so two neighbouring columns overlap across the page and never
                # hold values in the same row. They are one column, at the right edge of both.
                merged = False
                while len(anchors) > 1:
                    split = _split_column(tbl)
                    if split is None:
                        break
                    anchors = anchors[:split] + [max(anchors[split], anchors[split + 1])] + anchors[split + 2:]
                    tbl, extra = _build_table(rows, members, anchors, med_h, rules, frames)
                    merged = True
                # The group names over the first values are looked for again with the columns as
                # they now stand: the two halves of a split column sit a few points apart, and so
                # narrow a column made the column names' line (whose first name starts just left
                # of that column) look like a line of the row-name column.
                if merged and members:
                    more = _group_over_first_row(rows, members[0], anchors, med_h)
                    if more:
                        members[:0] = list(range(members[0] - more, members[0]))
                        tbl, extra = _build_table(rows, members, anchors, med_h, rules, frames)
                taken = [k for k in members + extra if k in beyond]
                side += [Row(beyond.pop(k)[1]) for k in sorted(taken)]
                tbl.side_rows = side
                out.append((tbl, members + extra))
        i = j + 1
    for k in beyond:
        rows[k] = whole[k]
    return out


def _frame_edges(rows: list[Row], frames: tuple | None, rules: list | None) -> list[tuple[float, float, float]]:
    """The right edges of drawn tables on the page, (x, top, bottom): a line drawn down that the
    table's horizontal rules end at (a frame closed on the right), with no value right of it
    along its length — a line between two years' columns, with values past it, is inside its
    table, not its edge."""
    if not frames or not rules:
        return []
    out = []
    for d in frames[0] or []:
        x = (d[0] + d[2]) / 2
        if not any(abs(r[2] - x) <= 3 and d[1] - 3 <= r[1] <= d[3] + 3 for r in rules):
            continue
        if any(sg.x0 >= x - 1 and (sg.is_numeric or sg.is_nil) for r in rows if d[1] - 1 <= (r.y0 + r.y1) / 2 <= d[3] + 1
               for sg in r.segments):
            continue
        out.append((x, d[1], d[3]))
    return out


def _beyond_frame(row: Row, edges: list[tuple[float, float, float]]) -> tuple[Row, list[Segment]] | None:
    """A line running through a drawn table with text set past the table's right edge
    (_frame_edges): (the line inside the frame, the pieces past it), else None. A piece wholly
    right of the edge, on a line that also holds words inside the frame, is a note beside the
    table (a slide's bullets set level with its rows)."""
    if not edges or len(row.segments) < 2:
        return None
    yc = (row.y0 + row.y1) / 2
    for x in sorted((x for x, top, bottom in edges if top - 1 <= yc <= bottom + 1), reverse=True):
        inner = [sg for sg in row.segments if sg.x1 <= x + 1]
        side = [sg for sg in row.segments if sg.x0 >= x - 1]
        if inner and side and len(inner) + len(side) == len(row.segments):
            return Row(inner), side
    return None


def _under_one_header(found: list[tuple[TableEl, list[int]]], rows: list[Row]) -> list[tuple[TableEl, list[int]]]:
    """Two tables on a page under one row of column names: the second has no names of its own,
    and its values stand in the first one's columns exactly (each column's right edge within a
    few points), with nothing between them but name-only lines (the next note's title, "6. Other
    Financial Assets", under "5. Loans"). The PDF prints the names once for both: one table, the
    lines between them its group rows."""
    out: list[tuple[TableEl, list[int]]] = []
    for tbl, idxs in found:
        if out and not any(c.words for hr in tbl.header_rows for c in hr) and not tbl.text_cells:
            prev, pidx = out[-1]
            between = list(range(max(pidx) + 1, min(idxs)))
            if any(c.words for hr in prev.header_rows for c in hr) and len(prev.anchors) == len(tbl.anchors) \
                    and all(abs(a - b) <= 4 for a, b in zip(prev.anchors, tbl.anchors)) \
                    and len(between) <= 3 and all(rows[k].segments and not rows[k].numeric for k in between):
                gap_rows = [([w for sg in rows[k].segments for w in sg.words], [None] * len(prev.anchors)) for k in between]
                n0 = len(prev.rows) + len(gap_rows)
                ws = [w for k in between for sg in rows[k].segments for w in sg.words]
                bbox = (min([prev.bbox[0], tbl.bbox[0]] + [w.bbox[0] for w in ws]), prev.bbox[1],
                        max([prev.bbox[2], tbl.bbox[2]] + [w.bbox[2] for w in ws]), tbl.bbox[3])
                merged = _replace(prev, bbox=bbox, rows=prev.rows + gap_rows + tbl.rows,
                                 unplaced=prev.unplaced + tbl.unplaced,
                                 stray_rows=prev.stray_rows + [n0 + k for k in tbl.stray_rows],
                                 side_rows=prev.side_rows + tbl.side_rows,
                                 group_starts=sorted(set(prev.group_starts) | {len(prev.rows)} | {n0 + k for k in tbl.group_starts}))
                out[-1] = (merged, pidx + between + idxs)
                continue
        out.append((tbl, idxs))
    return out


MARK_TABLE_MIN_ROWS = 3     # names with a mark and a description lined up on this many lines are a table


def _mark(seg: Segment) -> bool:
    """A piece that is only a separating mark: one or two dashes, colons or dots (Unicode
    punctuation), no letter or digit."""
    t = seg.text.strip()
    return 0 < len(t) <= 2 and all(unicodedata.category(ch)[0] == "P" for ch in t)


def _mark_tables(rows: list[Row], used: list[bool], med_h: float) -> list[tuple[TableEl, list[int]]]:
    """Lists of names and descriptions set as a table without figures: each item a name, a mark
    set in a column of its own ("-"), and the item's description starting at one left edge, its
    lines wrapped at that edge ("FMCG : Cigarettes  -  Cigarettes, Cigars etc." / "Agri Business  -
    Agri commodities such as wheat, rice …"). On three items or more, the marks lined up one under
    another (within a few points) and the descriptions starting at one edge, it is a two-column
    table: the names, and the descriptions in reading order. The mark itself is the PDF's way of
    drawing the column rule, not a word. Rows other tables took are left alone."""
    def parts(r: Row):
        k = next((i for i, sg in enumerate(r.segments) if i and _mark(sg)), None)
        if k is None:
            return None
        return r.segments[:k], r.segments[k], r.segments[k + 1:]

    out: list[tuple[TableEl, list[int]]] = []
    i = 0
    while i < len(rows):
        got = None if used[i] else parts(rows[i])
        if not got:
            i += 1
            continue
        mx = got[1].x0
        items: list[tuple[list[Word], list[Word], list[int]]] = []
        dx = None
        k = i
        while k < len(rows) and not used[k]:
            pk = parts(rows[k])
            if pk and abs(pk[1].x0 - mx) <= 4 and (not pk[2] or dx is None or abs(pk[2][0].x0 - dx) <= 4):
                if pk[2] and dx is None:
                    dx = pk[2][0].x0
                items.append(([w for sg in pk[0] for w in sg.words], [w for sg in pk[2] for w in sg.words], [k]))
                k += 1
                continue
            # a description's next line: one piece at the descriptions' edge, set right under it
            r = rows[k]
            if items and dx is not None and len(r.segments) == 1 and abs(r.segments[0].x0 - dx) <= 4 \
                    and r.y0 - rows[items[-1][2][-1]].y1 <= 1.2 * med_h:
                items[-1][1].extend(r.segments[0].words)
                items[-1][2].append(k)
                k += 1
                continue
            break
        if len(items) >= MARK_TABLE_MIN_ROWS and dx is not None and all(lab for lab, _d, _ix in items):
            idxs = [x for _l, _d, ix in items for x in ix]
            ws = [w for x in idxs for sg in rows[x].segments for w in sg.words]
            bbox = (min(w.bbox[0] for w in ws), min(w.bbox[1] for w in ws), max(w.bbox[2] for w in ws), max(w.bbox[3] for w in ws))
            body = [(lab, [desc or None]) for lab, desc, _ix in items]
            out.append((TableEl(bbox, [bbox[2]], [], [[]], body, text_cells=True), idxs))
            i = k
        else:
            i += 1
    return out


PAIRED_EDGE = 2.0     # points: entries whose names start this close and whose numbers end this close
                      # are set to the same two edges, one list (type set flush to an edge lines up
                      # to a fraction of a point; two lists side by side stand a column apart)
PAIRED_MIN = 3        # entries, at least, of each list (as MARK_TABLE_MIN_ROWS: two could be chance)
PAIRED_SHARED = 2     # lines, at least, holding an entry of both lists: they are set side by side


def _paired_lists(rows: list[Row], med_h: float) -> list[tuple[TableEl, list[tuple[int, Segment]]]]:
    """Lists of names each with its number (a contents page's entries and their page numbers,
    "Chairman's Message … 2"), set in two or more columns side by side on the same lines. Read
    across the page, each line holds a name, its number, the next column's name, its number —
    one table across both columns whose names stand among the values (it fails the table checks
    and is kept as a picture, every entry lost as text). Each list is told by its two edges: its
    names start at one left edge and its numbers end at one right edge (set flush), on
    PAIRED_MIN lines or more; two such lists side by side, one's number followed by the other's
    name on PAIRED_SHARED lines or more, are parted. A name wrapped over two lines (no number on
    its other line, set in the same type at the names' edge) is one name: the line goes with the
    entry it is set closer to. A run of entries under one heading is one table (name | number);
    whatever else stands in the column (the heading, a page range over it) ends the run and stays
    the page's text. Returns each table with the (row, piece) pairs it takes."""
    pairs = []          # (row, k): rows[row].segments[k] is a name, segments[k + 1] its number
    for i, r in enumerate(rows):
        for k in range(len(r.segments) - 1):
            a, b = r.segments[k], r.segments[k + 1]
            if _letters(a.text) and not a.is_numeric and b.is_numeric:
                pairs.append((i, k))
    cols: list[list[tuple[int, int]]] = []
    for i, k in pairs:
        a, b = rows[i].segments[k], rows[i].segments[k + 1]
        for c in cols:
            a0, b0 = rows[c[0][0]].segments[c[0][1]], rows[c[0][0]].segments[c[0][1] + 1]
            if abs(a.x0 - a0.x0) <= PAIRED_EDGE and abs(b.x1 - b0.x1) <= PAIRED_EDGE:
                c.append((i, k))
                break
        else:
            cols.append([(i, k)])
    cols = [c for c in cols if len(c) >= PAIRED_MIN]

    def side_by_side(c: list, d: list) -> bool:
        # (d's names start right after c's numbers on PAIRED_SHARED lines: nothing set between)
        dk = {i: k for i, k in d}
        return sum(1 for i, k in c if dk.get(i) == k + 2) >= PAIRED_SHARED
    parted = [c for c in cols if any(side_by_side(c, d) or side_by_side(d, c) for d in cols if d is not c)]
    out: list[tuple[TableEl, list[tuple[int, Segment]]]] = []
    for c in parted:
        name0, num0 = rows[c[0][0]].segments[c[0][1]], rows[c[0][0]].segments[c[0][1] + 1]
        left, right = name0.x0, num0.x1
        entry_rows = {i: k for i, k in c}
        type_of = statistics.median(w.size or w.h for i, k in c for w in rows[i].segments[k].words)
        numbers_at = min(rows[i].segments[k + 1].x0 for i, k in c)

        def in_column(sg: Segment) -> bool:
            return sg.x1 > left - PAIRED_EDGE and sg.x0 < right + PAIRED_EDGE

        def name_line(sg: Segment) -> bool:
            # a wrapped name's other line: words at the names' edge, in the names' type, ending
            # short of the numbers' column (a figure in it, "FY 2024-25", is part of the name)
            return abs(sg.x0 - left) <= PAIRED_EDGE and sg.x1 < numbers_at and _letters(sg.text) \
                and abs(statistics.median(w.size or w.h for w in sg.words) - type_of) <= 0.5
        # each line of the column, top to bottom: an entry, a name's other line, or something else
        lines = []
        for i, r in enumerate(rows):
            here = [sg for sg in r.segments if in_column(sg)]
            if not here:
                continue
            pair = r.segments[entry_rows[i]:entry_rows[i] + 2] if i in entry_rows else []
            if pair and len(here) == 2 and all(any(s is x for x in pair) for s in here):
                lines.append(("entry", i, pair))
            elif len(here) == 1 and name_line(here[0]):
                lines.append(("name", i, here))
            else:
                lines.append(("other", i, here))
        runs: list[list[list]] = []        # runs of entries: [row, [name lines' pieces], number piece]
        cur: list[list] = []
        loose: list = []                   # name lines waiting for the entry they go with

        def close(cur: list, loose: list) -> None:
            # (lines after a run's last entry are its own only when set right under it, as close as
            # its own lines are set: the next block's first line stands further off)
            if cur and loose:
                last = max(sg.y1 for sg in cur[-1][1] + [cur[-1][2]])
                cur[-1][1].extend(sg for sg in loose if sg.y0 - last <= 0.5 * med_h)
            if cur:
                runs.append(cur)
        for what, i, here in lines:
            if what == "other":
                close(cur, loose)
                cur, loose = [], []
                continue
            if what == "name":
                loose.append(here[0])
                continue
            name, num = here
            # (lines waiting since the entry above: each goes with the entry it is set closer to;
            # with no entry above, only one set right over this one, as close as a name's own
            # lines are set, is its first line)
            if cur and loose:
                above = max(sg.y1 for sg in cur[-1][1] + [cur[-1][2]])
                give = [sg for sg in loose if sg.y0 - above <= name.y0 - sg.y1]
                cur[-1][1].extend(give)
                loose = [sg for sg in loose if not any(sg is g for g in give)]
            elif loose:
                loose = [sg for sg in loose if name.y0 - sg.y1 <= 0.5 * med_h]
            top = min([name.y0] + [sg.y0 for sg in loose])
            if cur and top - max(sg.y1 for sg in cur[-1][1] + [cur[-1][2]]) > 2.8 * med_h:
                runs.append(cur)
                cur = []
            cur.append([i, loose + [name], num])
            loose = []
        close(cur, loose)
        for run in runs:
            if len(run) < 2:
                continue
            body = [([w for sg in sorted(names, key=lambda s: s.y0) for w in sg.words], [list(num.words)])
                    for _i, names, num in run]
            ws = [w for lab, cells in body for w in lab + cells[0]]
            bbox = (min(w.bbox[0] for w in ws), min(w.bbox[1] for w in ws),
                    max(w.bbox[2] for w in ws), max(w.bbox[3] for w in ws))
            tbl = TableEl(bbox, [right], [], [[]], body)
            if table_problems(tbl):
                continue
            taken = [(i, sg) for i, names, num in run for sg in names + [num]]
            # (a name's other lines sit on rows of their own: find them by the piece)
            where = []
            for _i, sg in taken:
                k = next(j for j, r in enumerate(rows) if any(s is sg for s in r.segments))
                where.append((k, sg))
            out.append((tbl, where))
    return out


def _split_column(t: TableEl) -> int | None:
    """The first of two neighbouring columns that are one column read as two (see _find_tables),
    else None."""
    ncols = len(t.anchors)
    holds = [{i for i, (_, cells) in enumerate(t.rows) if cells[k]} for k in range(ncols)]
    span = [(min((w.bbox[0] for _, cells in t.rows if cells[k] for w in cells[k]), default=0.0),
             max((w.bbox[2] for _, cells in t.rows if cells[k] for w in cells[k]), default=0.0)) for k in range(ncols)]
    for k in range(ncols - 1):
        if holds[k] and holds[k + 1] and not holds[k] & holds[k + 1] and _overlap(span[k], span[k + 1]) > 0:
            return k
    return None


def _values_left(rows: list[Row], members: list[int]) -> float:
    """Where the table's values start: the left edge of its leftmost value so far."""
    return min((sg.x0 for k in members for sg in rows[k].numeric), default=1e9)


def _nil_row(row: Row, rows: list[Row], members: list[int]) -> bool:
    """A row whose values are all nil ("Borrowings  –  –"): its name in the row-name column and
    nothing but dashes or dots where the table's values are."""
    segs = row.segments
    left = _values_left(rows, members)
    return len(segs) >= 2 and segs[0].x1 < left and all(sg.is_nil and sg.x0 >= left - 4 for sg in segs[1:])


def _word_value(seg: Segment) -> bool:
    """Words standing for a value ("No par value", "Nepalese" / "Rupee (NRs)" over a face value of
    50): no digit, at most four words."""
    return not seg.is_numeric and not seg.is_nil and len(seg.words) <= 4 and _letters(seg.text) \
        and not any(ch.isdigit() for ch in seg.text)


def _column_of_words(seg: Segment, values: list[Segment]) -> list[Segment] | None:
    """The values of the one value column `seg` is set over: values it overlaps across the page,
    all of one column (each overlapping the others), with no other column's values reached (it
    ends before the next column's values start and starts after the last column's end). None
    when it is set over no column, or over two."""
    over = [v for v in values if v.x0 < seg.x1 and seg.x0 < v.x1]
    if not over or max(v.x0 for v in over) >= min(v.x1 for v in over):
        return None
    lo, hi = min(v.x0 for v in over), max(v.x1 for v in over)
    if any(v.x0 > hi + 2 and v.x0 < seg.x1 + 2 or v.x1 < lo - 2 and v.x1 > seg.x0 - 2 for v in values):
        return None
    return over


def _name_only_run(rows: list[Row], core: list, start: int, members: list[int], med_h: float) -> list[int]:
    """The rows from `start` that hold only names, set left of the table's values, with a row of
    values right after them and no wider gap between any two of them than a table row's: their
    indices, else []."""
    left = _values_left(rows, members)
    # right edges of the table's values so far: a short reference set in a value column
    # ("Earnings per equity share | 29(ii)", a note number with no value) lines up with one
    edges = [sg.x1 for k in members for sg in rows[k].numeric]
    run: list[int] = []
    k = start
    while k < len(rows):
        row = core[k][0]
        if k > start and row.y0 - rows[k - 1].y1 > 2.8 * med_h:
            return []
        if row.numeric or any(sg.is_nil for sg in row.segments[1:]):
            # (values all nil, "Mandi Samitis) (cost ₹ 6000.00)  …  …", end the name as well)
            return run if run and (_row_is_tabular(row) or _nil_row(row, rows, members)) else []
        # a piece reaches the value columns when it ends past where the values start; a long name
        # that ends just short of them ("(B) total outstanding dues of creditors other" against the
        # Note column) is still the row's name, set in the row-name column
        refs = [sg for sg in row.segments if sg.x1 > left]
        # (words standing for a value in one of the table's value columns, "No par value", or a
        # value's words wrapped over the name's lines, "Nepalese" / "Rupee (NRs)" over the face
        # value "50" on the name's last line, are that column's cell, not text across the table)
        values = [sg for m in members for sg in rows[m].numeric]
        cell = [sg for sg in refs if _word_value(sg) and _column_of_words(sg, values)]
        if not row.segments or len(refs) == len(row.segments) and not (run and len(cell) == len(refs)) or \
                any(sg not in cell and (len(sg.words) > 3 or not any(abs(sg.x1 - e) <= 7 for e in edges)) for sg in refs):
            return []
        run.append(k)
        k += 1
    return []


def _group_over_first_row(rows: list[Row], top: int, anchors: list[float], med_h: float) -> int:
    """How many group names are set between the column names and the first values ("Net Revenue"
    under "Standalone | Consolidated", over "Overall ▲3% ▲5%"; "ASSETS" / "Non-current assets"
    over "(a) Property, Plant and Equipment  3A  16501.73"): lines in the row-name column with no
    number, and directly above them a line set over the value columns (the column names). They are
    the table's first rows, label-only rows like the group rows further down, so the column names
    above them are still found. (A title over a table has no column names between it and the
    values, or sits above them: it is not taken in.)"""
    widths = [anchors[k] - anchors[k - 1] for k in range(1, len(anchors))]
    colw = min(widths) if widths else 60.0
    left_edge = anchors[0] - colw
    k = top - 1
    while k >= 1:
        grp = rows[k]
        if not grp.segments or grp.numeric or any(sg.x1 >= anchors[0] - colw * 0.6 for sg in grp.segments):
            break
        if rows[k + 1].y0 - grp.y1 > 2.8 * med_h:
            break
        k -= 1
    groups = top - 1 - k
    if not groups or k < 0:
        return 0
    head = rows[k]
    if rows[k + 1].y0 - head.y1 > 2.2 * med_h:
        return 0
    # The column names' line may carry the corner name over the row names ("As at 31st March  FY17
    # FY18 …"): one piece in the row-name column, the rest over the value columns.
    over = [sg for sg in head.segments if sg.x0 >= left_edge - 12]
    corner = [sg for sg in head.segments if sg not in over]
    ok = bool(over) and (not corner or (len(corner) == 1 and len(over) >= 2 and not corner[0].is_numeric
                                        and corner[0].x1 < anchors[0] - colw * 0.6)) \
        and all(_looks_like_header(Row([sg])) for sg in Row(over).numeric)     # (any figure in it a year or period)
    return groups if ok else 0


def _row_is_tabular(row: Row) -> bool:
    """A tabular row: numeric cells are single tokens and any text is on the left: the row's
    name, and at most one short piece between it and the values (a reference column, as a
    statement's "Note" column: "Revenue From Operations | 22A, 22B | 81640.11"). A dash or dots
    standing for nil count as values once a row has a number."""
    segs = row.segments
    if not row.numeric:
        return False
    # (a number set before the row's name, "2  Current assets", is the name's: _item_number)
    lead = 1 if _item_number(segs, 0) else 0
    first_num = next(k for k, s in enumerate(segs) if k >= lead and (s.is_numeric or (k > lead and s.is_nil)))
    tail = segs[first_num:]
    return all(s.is_numeric or len(s.words) <= 3 for s in tail) and \
        (first_num - lead <= 1 or (first_num - lead == 2 and len(segs[lead + 1].words) <= 3))


def _anchors(cells: list[Segment]) -> list[float]:
    xs = sorted(s.x1 for s in cells)
    clusters: list[list[float]] = []
    for x in xs:
        if clusters and x - clusters[-1][-1] <= 7:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    keep = [c for c in clusters if len(c) >= 2 or len(cells) < 6]
    return [statistics.median(c) for c in keep]


def _anchor_reach(cells: list[Segment], anchors: list[float], width: float) -> list[float]:
    """How far past each column's right edge its own values end: the edge is the median of their
    right edges, and values centred in their column ("10" / "1,000" / "1,00,000" in a face-value
    column) end further right, each within a few points of the next (as the edge's values are), up
    to a third of a column past it. A column whose values are right-aligned reaches its edge."""
    xs = sorted(sg.x1 for sg in cells)
    out = []
    for a in anchors:
        r = a
        for x in xs:
            if r < x <= r + 7 and x <= a + 0.3 * width:
                r = x
        out.append(r)
    return out


def _col_of(seg: Segment, anchors: list[float], width: float, reach: list[float] | None = None) -> int | None:
    """The column whose right edge `seg` ends nearest, within its reach: from a column's width left
    of the edge to a little past it, or as far as its own centred values run (_anchor_reach)."""
    best, dist = None, 1e9
    for k, a in enumerate(anchors):
        if a - width - 4 <= seg.x1 <= max(a + 8, reach[k] + 1 if reach else 0.0):
            d = abs(seg.x1 - a)
            if d < dist:
                best, dist = k, d
    return best


def _build_table(rows: list[Row], members: list[int], anchors: list[float], med_h: float, rules: list | None = None,
                 frames: tuple | None = None):
    widths = [anchors[k] - anchors[k - 1] for k in range(1, len(anchors))]
    colw = min(widths) if widths else 60.0
    body: list[tuple[list[Word], list[list[Word] | None]]] = []
    unplaced = 0
    stray_rows: list[int] = []
    values = [sg for k in members for sg in rows[k].numeric]
    reach = _anchor_reach(values, anchors, colw)
    for k in members:
        row = rows[k]
        cells: list[list[Word] | None] = [None] * len(anchors)
        label: list[Word] = []
        stray = False
        for si, seg in enumerate(row.segments):
            if _item_number(row.segments, si):
                label.extend(seg.words)          # the number of the row's name ("2  Current assets")
                continue
            col = _col_of(seg, anchors, colw, reach) if seg.is_numeric else None
            if col is not None and cells[col] is None:
                cells[col] = seg.words
            elif seg.x1 < anchors[0] - colw * 0.6 or (not seg.is_numeric and seg.x0 < anchors[0] - colw):
                # (a long name that starts in the row-name column and runs on under the first
                # column's name, "XIII Profit for the year from discontinued operations (X+XI-XII)",
                # is still the row's name)
                # a number standing on its own in the name column is a value, not part of a name
                stray = stray or (seg.is_numeric and not _looks_like_header(Row([seg])))
                label.extend(seg.words)
            else:
                col = _col_of(seg, anchors, colw, reach)
                over = _column_of_words(seg, values) if col is None and _word_value(seg) else None
                if over:
                    # words standing for a value, set over one value column ("No par value")
                    col = _col_of(Segment([max((w for v in over for w in v.words), key=lambda w: w.bbox[2])]),
                                  anchors, colw, reach)
                if col is not None and cells[col] is None:
                    cells[col] = seg.words
                else:
                    unplaced += seg.is_numeric
                    stray = True             # text from among the value columns, joined to the row's name
                    label.extend(seg.words)
        if stray:
            stray_rows.append(len(body))
        body.append((label, cells))
    body, stray_rows = _join_wrapped_names(body, stray_rows, med_h)

    # where each value column's values start (its left edge), for the column names over them
    col_left = [min((w.bbox[0] for _, cells in body if cells[c] for w in cells[c]), default=anchors[c] - colw)
                for c in range(len(anchors))]
    # Header rows: the lines directly above whose segments sit over the numeric columns (a
    # results statement names a column over five: "Preceding" / "3 Months" / "ended" /
    # "31.03.2026" / "(Audited)").
    extra: list[int] = []
    header_rows: list[list[TableCell]] = []
    corner: list[Word] = []                  # header text over the row labels ("Particulars")
    col_words: list[list[Word]] = [[] for _ in anchors]
    header_spans: list[list[list[int]]] = []   # per header row, per cell: the columns it is set over
    top = members[0]
    k = top - 1
    left_edge = anchors[0] - colw
    # Header lines are found by their spacing, not counted: the column names' lines are set as
    # close together as the lines of one block; a wider gap above a line than the header's own
    # line gap so far (by half a line) ends the header (a title or a note set above it).
    head_gap = None
    # where the value columns are across the page, for a name set over all of them
    span_lo, span_hi = min(col_left), anchors[-1]
    while k >= 0:
        row = rows[k]
        gap = rows[k + 1].y0 - row.y1
        if gap > 2.2 * med_h:
            break
        apart = head_gap is not None and gap > head_gap + 0.5 * med_h
        # (a line of the periods the columns fall under, "As at 31st March, 2025 | 2025 | As at
        # 31st March, 2026 | 2026", set apart in its own band over the column names, is the
        # header's top row all the same)
        # (so is a name repeated over each group of columns, the same words but for its year,
        # "As at 31st March, 2025 | As at 31st March, 2026", "Amount in CWIP for a period of" twice)
        periods = len(row.segments) >= 2 and all(s.x0 >= left_edge - 12 for s in row.segments) \
            and (_period_row(row) or _names_with_years(row)
                 or len({re.sub(r"\d", "#", s.text) for s in row.segments}) == 1 and _letters(row.segments[0].text))
        # (and so is a line of group names over the value columns, ruled off from the column names
        # under it, "Reserves and Surplus" | "Items of Other Comprehensive Income": the names the
        # columns under them fall into)
        groups = _group_names(row, rows[k + 1].y0, rules or [], left_edge) if apart and not periods else None
        if apart and not periods and not groups and not _over_all_columns(row, span_lo, span_hi, colw):
            break
        # Header text sits over the numeric columns; a title/caption starting at the
        # label column's left edge is not a header.
        segs = [s for s in row.segments if s.x0 >= left_edge - 12]
        if not segs or len(segs) < len(row.segments) and any(s.x0 < left_edge - 12 and s.x1 > left_edge for s in row.segments):
            break
        # (a line of column names may hold the years that end them, "As at 31st March, | 2024 |
        # Additions | adjustments": only a figure that is no year or period makes it a row of values)
        if row.numeric and not _period_row(Row(segs)) and \
                any(not _looks_like_header(Row([sg])) for sg in Row(segs).numeric):
            break
        hr: list[TableCell] = []
        spans: list[list[int]] = []
        corner = [w for s in row.segments if s not in segs for w in s.words] + corner
        segs = [piece for s in segs for piece in _split_at_columns(s, anchors, col_left)]

        def overlap_cols(s: Segment) -> list[int]:
            seg_w = s.x1 - s.x0 + 1
            return [c for c, a in enumerate(anchors)
                    if _overlap((s.x0, s.x1), (a - colw, a + 4)) > (0.2 * seg_w if seg_w < colw else 0.35 * colw)]
        line_cols = [overlap_cols(s) for s in segs]
        # One name repeated over each group of columns ("As at 31st March, 2025 | … 2026", the
        # same words but for the year), the columns falling into as many equal groups and each
        # name centred on its own group: each is over its whole group (the year's Total too).
        if len(segs) >= 2 and len(anchors) % len(segs) == 0 and _letters(segs[0].text) \
                and len({re.sub(r"\d", "#", sg.text) for sg in segs}) == 1:
            size = len(anchors) // len(segs)
            edges = [anchors[0] - colw] + list(anchors)
            blocks = [list(range(b * size, (b + 1) * size)) for b in range(len(segs))]
            if all(abs((sg.x0 + sg.x1) / 2 - (edges[b[0]] + edges[b[-1] + 1]) / 2) <= 0.25 * colw
                   for sg, b in zip(segs, blocks)):
                line_cols = blocks
        # (group names over the columns their rule reaches, each centred on its own group, the
        # groups side by side: each group ends where the name's centre puts it — as far right of
        # the centre as the group starts left of it — at the nearest column's middle)
        parts = _group_parts(segs, groups, anchors, col_left) if groups and len(segs) == len(row.segments) else None
        for si, s in enumerate(segs):
            span_cols = line_cols[si]
            if parts:
                span_cols = parts[si]
            # (a drawn frame round the name says which columns it holds: no centring then)
            elif len(span_cols) >= 2 and not _framed_columns(s, segs, frames, anchors, col_left):
                span_cols = _centred_span(s, span_cols, [c for o, cs in enumerate(line_cols) if o != si for c in cs],
                                          anchors, col_left, colw)
            if not span_cols:
                c = _col_of(s, anchors, colw)
                span_cols = [c] if c is not None else []
            if len(segs) == 1 and len(anchors) > 1 and _over_all_columns(Row([s]), span_lo, span_hi, colw):
                span_cols = list(range(len(anchors)))     # "CONSOLIDATED" centred over every column
            framed = _framed_columns(s, segs, frames, anchors, col_left)
            if framed and set(span_cols) < set(framed):
                span_cols = framed
            hr.append(TableCell(s.words, colspan=max(1, len(span_cols))))
            spans.append(span_cols)
            for c in span_cols:
                col_words[c] = list(s.words) + col_words[c]
        header_rows.insert(0, hr)
        header_spans.insert(0, spans)
        extra.append(k)
        # (the gap over the first values is the header band's, not a line gap; nor is the space
        # that sets a name over all the columns apart from the names under it)
        if k + 1 != top and not apart:
            head_gap = gap if head_gap is None else max(head_gap, gap)
        k -= 1
    header_rows, header_spans = _stack_header(header_rows, header_spans, anchors, col_left)
    header_rows = _place_header_cells(header_rows, header_spans, col_words, len(anchors))
    # Caption (unit line) just above the header, left-aligned.
    caption: list[Word] = []
    if k >= 0 and (rows[k + 1].y0 - rows[k].y1) < 3 * med_h:
        cap_row = rows[k]
        if len(cap_row.segments) <= 2 and not cap_row.numeric:
            from app.extraction.tokens import detect_unit
            if detect_unit(cap_row.text)[0]:
                caption = [w for s in cap_row.segments for w in s.words]
                extra.append(k)
    all_rows = [rows[m] for m in members + extra]
    bbox = (min(r.segments[0].x0 for r in all_rows), min(r.y0 for r in all_rows),
            max(r.segments[-1].x1 for r in all_rows), max(r.y1 for r in all_rows))
    return TableEl(bbox, anchors, header_rows, col_words, body, caption, corner_words=corner, unplaced=unplaced,
                   stray_rows=stray_rows, group_starts=_group_starts(body, med_h, rules or [], bbox)), extra


def _group_names(row: "Row", below: float, rules: list, left_edge: float) -> tuple[float, float] | None:
    """A line of two or more names set over a table's value columns (none over its row names), in
    words, no figure, with a rule drawn under them — whole or cell by cell — reaching across all of
    them before the column names below (`below`, their top): the names of the groups the columns
    under them fall into ("Reserves and Surplus" | "Items of Other Comprehensive Income"). The
    rule's reach across the page, or None."""
    segs = row.segments
    if len(segs) < 2 or row.numeric or any(s.x0 < left_edge - 12 or not _letters(s.text) for s in segs):
        return None
    spans = sorted((r[0], r[2]) for r in rules if row.y1 - 1 <= r[1] <= below + 1)
    reach: list[list[float]] = []
    for a, b in spans:
        if reach and a <= reach[-1][1] + 2:
            reach[-1][1] = max(reach[-1][1], b)
        else:
            reach.append([a, b])
    return next(((lo, hi) for lo, hi in reach if lo - 2 <= segs[0].x0 and segs[-1].x1 <= hi + 2), None)


def _group_parts(segs: list[Segment], reach: tuple[float, float], anchors: list[float],
                 col_left: list[float]) -> list[list[int]] | None:
    """The value columns under each group name of a line (_group_names), the groups side by side
    across the rule's reach: the first starts where the rule does, and each ends as far right of
    its name's centre as it starts left of it; a column falls in the group its middle is in. None
    when a name would get no column."""
    mids = [(col_left[c] + anchors[c]) / 2 for c in range(len(anchors))]
    start, out = reach[0], []
    for k, sg in enumerate(segs):
        end = reach[1] if k == len(segs) - 1 else 2 * (sg.x0 + sg.x1) / 2 - start
        cols = [c for c, m in enumerate(mids) if start <= m < end]
        if not cols:
            return None
        out.append(cols)
        start = end
    return out


def _centred_span(seg: Segment, cols: list[int], taken: list[int], anchors: list[float], col_left: list[float],
                  colw: float) -> list[int]:
    """The columns a name over several columns is centred on: a group's name is set centred over
    its group ("As at 31st March, 2025" over that year's five columns, Total among them), so of
    the runs of columns that hold the columns it overlaps, and none another name of its line is
    over, the one it sits most evenly within (its margins to the run's edges most alike). Taken
    only when clearly more even than the columns it overlaps (by a quarter of a column)."""
    def unevenness(i: int, j: int) -> float:
        return abs((seg.x0 - col_left[i]) - (anchors[j] - seg.x1))
    best, best_u = (cols[0], cols[-1]), unevenness(cols[0], cols[-1])
    for i in range(cols[0], -1, -1):
        if i in taken:
            break
        for j in range(cols[-1], len(anchors)):
            if j in taken:
                break
            u = unevenness(i, j)
            if u < best_u - 1e-6:
                best, best_u = (i, j), u
    if best_u <= unevenness(cols[0], cols[-1]) - 0.25 * colw:
        return list(range(best[0], best[1] + 1))
    return cols


def _framed_columns(seg: Segment, line: list[Segment], frames: tuple | None, anchors: list[float],
                    col_left: list[float]) -> list[int]:
    """The value columns a column name's drawn frame holds: the smallest drawn box round the name,
    else the lines drawn down the table nearest it on either side ("Previous GAAP" in a box over the
    eight years 2009-2016; "For the half year ended 30th September, 2026" between the rules that
    frame that year's sub-item and total columns). Only a frame holding no other name of the same
    line counts (a box round the whole row of years names none of them). [] when there is none."""
    if not frames:
        return []
    dividers, boxes = frames
    cx, cy = (seg.x0 + seg.x1) / 2, (seg.y0 + seg.y1) / 2
    h = seg.y1 - seg.y0
    around = [b for b in boxes if b[0] <= seg.x0 + 1 and seg.x1 - 1 <= b[2] and b[1] - 1 <= cy <= b[3] + 1
              and b[3] - b[1] <= 4 * h]
    if around:
        lo, _, hi, _ = min(around, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
        # (a band drawn behind the whole header, with the table's column lines drawn down through
        # it, is cut into cells by them: the name's frame is its own cell of the band)
        down = [(d[0] + d[2]) / 2 for d in dividers if d[1] - 1 <= cy <= d[3] + 1]
        lo = max([lo] + [x for x in down if lo + 2 < x <= seg.x0 + 1])
        hi = min([hi] + [x for x in down if seg.x1 - 1 <= x < hi - 2])
    else:
        down = [(d[0] + d[2]) / 2 for d in dividers if d[1] - h <= cy <= d[3]]
        left, right = [x for x in down if x <= seg.x0 + 1], [x for x in down if x >= seg.x1 - 1]
        if not left or not right:
            return []
        lo, hi = max(left), min(right)
    if any(o is not seg and lo <= (o.x0 + o.x1) / 2 <= hi for o in line):
        return []
    return [c for c in range(len(anchors)) if col_left[c] >= lo - 2 and anchors[c] <= hi + 2]


def _over_all_columns(row: "Row", lo: float, hi: float, colw: float) -> bool:
    """A short name set alone over a table's value columns and centred on them ("CONSOLIDATED",
    "STANDALONE" over every period column): one piece of at most four words, within the columns'
    reach across the page, its centre within half a column of theirs. It names them all, even when
    a rule or a little more space sets it apart from the column names under it."""
    if len(row.segments) != 1 or row.numeric:
        return False
    sg = row.segments[0]
    return len(sg.words) <= 4 and sg.x0 >= lo - colw / 2 and sg.x1 <= hi + 4 \
        and abs((sg.x0 + sg.x1) / 2 - (lo + hi) / 2) <= colw / 2


def _stack_header(header_rows: list[list["TableCell"]], spans: list[list[list[int]]], anchors: list[float],
                  col_left: list[float]):
    """A column's name set over several lines ("Corresponding" / "3 Months" / "ended" /
    "30.09.2025" / "(Unaudited)"; "Face Value ₹" / "(Fully Paid" / "unless stated" / "otherwise)")
    is one name: the lines over the same columns are stacked into one header cell, in reading
    order, instead of a header row per printed line (where a line holding one column's name alone
    would be spread over its neighbours). A name over several columns ("As at 31st March, 2026"
    over Number and ₹ in Crores) is a row above the names under it. A line that states the unit
    ("(₹ in Crores)") stays a row of its own where it is printed. The names' columns must nest (two
    names either over the same columns, over separate ones, or one within the other); otherwise,
    or when a name sits over no column, the lines stay as printed."""
    from app.extraction.tokens import detect_unit
    if len(header_rows) < 2 or any(not cols for row in spans for cols in row):
        return header_rows, spans

    def unit(cell: "TableCell") -> bool:        # "(₹ in Crores)" whole: not "Crores)", the end of one
        t = " ".join(w.text for w in cell.words)
        return bool(detect_unit(t)[0]) and len(cell.words) <= 4 and t.count("(") == t.count(")")

    def lined_up(cell: "TableCell", c: int) -> bool:
        """A one-column name set where its column is: ending at the column's right edge, as its
        values do, or centred on them. A name set between columns ("Previous GAAP" centred over
        a block of eight years) is a group's name, not this column's."""
        x0, x1 = cell.words[0].bbox[0], cell.words[-1].bbox[2]
        # (or set wholly within its column's slot, between the last column's values and the end of
        # its own: a year centred in the drawn cell over its column, "2025" over "Depreciation
        # Charge for the year", a little left of its values)
        slot = c > 0 and anchors[c - 1] < x0 and x1 <= anchors[c] + 3
        return abs(x1 - anchors[c]) <= 3 or col_left[c] - 3 <= (x0 + x1) / 2 <= anchors[c] + 3 or slot

    bands: list[list[int]] = [[]]          # runs of lines between unit lines; a unit line alone
    for i, row in enumerate(header_rows):
        if all(unit(c) for c in row):
            bands += [[i], []]
        else:
            bands[-1].append(i)
    out_rows, out_spans = [], []
    for band in bands:
        if not band:
            continue
        if len(band) == 1:
            out_rows.append(header_rows[band[0]])
            out_spans.append(spans[band[0]])
            continue
        names: dict[tuple, list] = {}          # columns -> [(line, words)]
        for i in band:
            for cell, cols in zip(header_rows[i], spans[i]):
                if len(cols) == 1 and not lined_up(cell, cols[0]):
                    return header_rows, spans
                names.setdefault(tuple(sorted(cols)), []).append((i, cell.words))
        # a name over more columns is a group's name over the narrower ones only when it is printed
        # above all of them; one printed level with or under them is the same name's other line
        # ("As at" right over the year's last column, "31st March, 2026" under it over all three)
        merged = True
        while merged:
            merged = False
            for a in list(names):
                for b in list(names):
                    if a != b and set(a) < set(b) and max(i for i, _ in names[b]) >= min(i for i, _ in names[a]):
                        names[b] = sorted(names[b] + names.pop(a), key=lambda t: t[0])
                        merged = True
                        break
                if merged:
                    break
        names = {key: [w for _, ws in parts for w in ws] for key, parts in names.items()}
        keys = list(names)
        if any(set(a) & set(b) and not (set(a) <= set(b) or set(b) <= set(a)) for a in keys for b in keys if a != b):
            return header_rows, spans

        def height(key) -> int:
            inner = [o for o in keys if o != key and set(o) < set(key)]
            return 1 + max(height(o) for o in inner) if inner else 0
        top = max(height(key) for key in keys)
        for level in range(top, -1, -1):
            row_keys = sorted((key for key in keys if height(key) == level), key=lambda key: key[0])
            out_rows.append([TableCell(names[key], colspan=len(key)) for key in row_keys])
            out_spans.append([list(key) for key in row_keys])
    return out_rows, out_spans


def _group_starts(body: list, med_h: float, rules: list, bbox) -> list[int]:
    """Rows the PDF sets apart from the row above, starting a new group of rows ("PAT (bei)" /
    "Exceptional Item" / "PBT"): a rule drawn across the table between them — when not every
    row is ruled off, so rules mark groups, not rows — or a gap above them wider than the
    table's usual gap between rows by half a line or more."""
    boxes = []
    for lab, cells in body:
        ws = list(lab) + [w for c in cells if c for w in c]
        boxes.append((min(w.bbox[1] for w in ws), max(w.bbox[3] for w in ws)) if ws else None)
    gaps = [(k, a, b) for k, (a, b) in enumerate(zip(boxes, boxes[1:]), start=1) if a and b]
    if len(gaps) < 3:                         # too few row gaps to tell a usual gap from a wider one
        return []
    usual = statistics.median(b[0] - a[1] for _k, a, b in gaps)
    out = {k for k, a, b in gaps if b[0] - a[1] > usual + 0.5 * med_h}
    width = bbox[2] - bbox[0]
    ruled = {k for k, a, b in gaps
             if any(a[1] - 1 <= y <= b[0] + 1 and min(x1, bbox[2]) - max(x0, bbox[0]) >= 0.5 * width for x0, y, x1 in rules)}
    if ruled and len(ruled) < len(gaps):
        out |= ruled
    return sorted(out)


def _place_header_cells(header_rows: list[list[TableCell]], spans: list[list[list[int]]],
                        col_words: list[list[Word]], ncols: int) -> list[list[TableCell]]:
    """Each column name over the columns it is printed over, and every header row as wide as the
    table, so a name set over the last column ("(₹ in Crores)" over FY26) is not shown over the
    first. Columns one name is set over are one group (a year's sub-item, subtotal and total
    columns); a column no header row names belongs to the group on its right, since column names
    are set right-aligned over their values like the values themselves. A name that is the only
    one of its row over a group is set over all of it ("As at" over a year's three columns).
    Gaps are empty header cells. A row whose names overlap is left as it was."""
    if not header_rows:
        return header_rows
    group = list(range(ncols))

    def find(c: int) -> int:
        while group[c] != c:
            c = group[c]
        return c

    for row in spans:
        for cols in row:
            for c in cols[1:]:
                group[find(c)] = find(cols[0])
    named = {c for row in spans for cols in row for c in cols}
    for c in range(ncols - 2, -1, -1):          # an unnamed column after a named one joins the group on its right
        if c not in named and any(o in named for o in range(c)):
            group[find(c)] = find(c + 1)
    members: dict[int, list[int]] = {}
    for c in range(ncols):
        members.setdefault(find(c), []).append(c)
    out = []
    for row, row_spans in zip(header_rows, spans):
        used = [c for cols in row_spans for c in cols]
        if len(used) != len(set(used)) or any(not cols for cols in row_spans):
            out.append(row)
            continue
        placed = []
        for cell, cols in zip(row, row_spans):
            g = members[find(cols[0])]
            alone = all(find(o[0]) != find(cols[0]) for o in row_spans if o is not cols)
            if alone and all(find(c) == find(cols[0]) for c in cols):
                for c in g:
                    if c not in cols:
                        col_words[c] = list(cell.words) + col_words[c]
                cols = g
            placed.append((min(cols), max(cols), cell))
        placed.sort(key=lambda t: t[0])
        if any(a[1] >= b[0] for a, b in zip(placed, placed[1:])):
            out.append(row)
            continue
        full: list[TableCell] = []
        at = 0
        for lo, hi, cell in placed:
            if lo > at:
                full.append(TableCell([], colspan=lo - at))
            full.append(TableCell(cell.words, colspan=hi - lo + 1))
            at = hi + 1
        if at < ncols:
            full.append(TableCell([], colspan=ncols - at))
        out.append(full)
    return out


def _continues(text: str) -> bool:
    """A line that carries on the line above it: it starts with a lower-case letter. Not when its
    first word is a mark numbering it with letters ("a) FMCG - Cigarettes", "(b) Provisions",
    "iv) Bank balances", "c. Others"): that starts an item of its own."""
    t = text.lstrip()
    if not t or _letter_mark(t.split()[0]):
        return False
    # (a bracketed qualifier that goes on in lower case, "(original maturity more than 3 months)"
    # under "Redemption / maturity of bank deposits", carries the name on just the same)
    if unicodedata.category(t[0]) == "Ps" and len(t) > 1:
        t = t[1:]
    return unicodedata.category(t[0]) == "Ll"


_ROMAN = frozenset("ivxlcdm")    # the letters roman numerals are written with (a numbering system, not words)


def _letter_mark(token: str) -> bool:
    """A list or row number written in letters: one letter or a roman numeral closed by a
    bracket ("a)", "(b)", "iv)", "(viii)"), or one letter and a full stop ("c."). A word closed
    by a bracket ("each)", the end of "(… of ₹ 1/- each)") is no number."""
    t = token[1:] if token.startswith("(") else token
    body = t[:-1]
    if not body.isalpha():
        return False
    if t.endswith(")"):
        return len(body) == 1 or set(body.lower()) <= _ROMAN
    return t.endswith(".") and len(body) == 1


def _open_ended(text: str) -> bool:
    """A name's line that stops where the name can't end: on a comma, a dash or a slash, or with
    a bracket still open ("Purchase of property, plant and equipment, Intangibles," over "ROU
    asset etc."). Punctuation only: the next line carries it on, whatever its first letter."""
    t = text.strip()
    return bool(_UNFINISHED.search(t)) or t.count("(") > t.count(")")


def _join_wrapped_names(body: list, stray_rows: list[int], med_h: float) -> tuple[list, list[int]]:
    """A row name wrapped over two or more lines is one row. A line with a name and no values is
    the start of the next row's name when the next line carries on from it (starts in lower case)
    or is set closer to it than the table's rows are to each other (a quarter of a line closer
    than the usual gap between rows: the lines of one name), at its indent or deeper ("Changes in
    inventories of finished goods, Stock-in-Trade," / "work-in-progress and intermediates  24
    (2482.79)": values on the name's last line). Else it is the end of the row above's name, by
    the same two tests (values on the name's first line). A name-only line that is neither — set
    at the table's usual row gap and starting in capitals — is a group's name ("Expenses") and
    stays a row of its own. Values with no name of their own take the name-only line right above
    them (a name set round its values' line)."""
    def x0(lab: list[Word]) -> float:
        return lab[0].bbox[0]

    def txt(lab: list[Word]) -> str:
        return " ".join(w.text for w in lab)

    def box(lab, cells):
        ws = list(lab) + [w for c in cells if c for w in c]
        return (min(w.bbox[1] for w in ws), max(w.bbox[3] for w in ws)) if ws else None

    rows = [(list(lab), cells, i in stray_rows, box(lab, cells)) for i, (lab, cells) in enumerate(body)]
    gaps = [b[3][0] - a[3][1] for a, b in zip(rows, rows[1:]) if a[3] and b[3]]
    close = (statistics.median(gaps) - 0.25 * med_h) if gaps else -1e9

    def alike(a, b) -> bool:                  # two names' lines set in the same type, weight and colour
        def look(lab):
            return (statistics.median(w.size or w.h for w in lab),
                    (2 * sum(w.bold for w in lab) > len(lab), Counter(w.style for w in lab).most_common(1)[0][0]))
        (sa, ta), (sb, tb) = look(a[0]), look(b[0])
        return abs(sa - sb) <= 0.5 and ta == tb

    def tight(a, b) -> bool:                  # `b` is set right under `a`, closer than rows are, alike
        return bool(a[3] and b[3] and a[0] and b[0]) and b[3][0] - a[3][1] < close and alike(a, b)

    def joined(a, b, lab, cells, stray):
        bx = [x for x in (a[3], b[3]) if x]
        return (lab, cells, stray, (min(x[0] for x in bx), max(x[1] for x in bx)) if bx else None)

    k = 0
    while k < len(rows):
        lab, cells, stray, _bx = rows[k]
        if lab and not any(cells) and not stray and not any(ch.isalnum() for w in lab for ch in w.text) \
                and len(rows) > 1:
            # a footnote mark set a little above or below the line it marks ("Gross Sales Value $"):
            # it is that row's, the row whose name is nearest to it
            def dist(other) -> float:
                return abs((other[0][0].bbox[1] + other[0][0].bbox[3]) / 2 - (lab[0].bbox[1] + lab[0].bbox[3]) / 2) \
                    if other[0] else 1e9
            near = [o for o in (k - 1, k + 1) if 0 <= o < len(rows)]
            o = min(near, key=lambda o: dist(rows[o]))
            if rows[o][0]:
                rows[o] = joined(rows[o], rows[k], rows[o][0] + lab, rows[o][1], rows[o][2])
                del rows[k]
                continue
        if lab and not any(cells) and not stray:
            nxt = rows[k + 1] if k + 1 < len(rows) else None
            # the row's number set beside its name's lines, left of where the name starts
            # ("Income tax relating to items that will not be reclassified" / "(ii)  to profit or
            # loss  23.44 …", or the number and values set between the name's two lines): the next
            # line opens with that number, and the rest of it, if any, carries on this line at its
            # indent; a bare number must overlap this line's height band. One row, its number first.
            mark = nxt and nxt[0] and not nxt[2] and \
                (_letter_mark(nxt[0][0].text) or nxt[0][0].text.strip("()").isdigit()) and nxt[0][0].bbox[2] <= x0(lab) + 2
            if mark and (len(nxt[0]) > 1 and abs(nxt[0][1].bbox[0] - x0(lab)) <= 2 and _continues(txt(nxt[0][1:]))
                         or len(nxt[0]) == 1 and any(nxt[1]) and _bx and nxt[3] and nxt[3][0] < _bx[1]):
                rows[k + 1] = joined(rows[k], nxt, nxt[0][:1] + lab + nxt[0][1:], nxt[1], nxt[2])
                del rows[k]
                continue
            if nxt and not nxt[0] and any(nxt[1]) and not nxt[2]:
                rows[k + 1] = joined(rows[k], nxt, lab, nxt[1], nxt[2])
                del rows[k]
                continue
            if nxt and nxt[0] and x0(nxt[0]) >= x0(lab) - 2 and (_continues(txt(nxt[0])) or tight(rows[k], nxt)
                                                                  or _open_ended(txt(lab))):
                rows[k + 1] = joined(rows[k], nxt, lab + nxt[0], nxt[1], nxt[2])
                del rows[k]
                continue
            prev = rows[k - 1] if k else None
            if prev and prev[0] and x0(lab) >= x0(prev[0]) - 2 and (_continues(txt(lab)) or tight(prev, rows[k])):
                rows[k - 1] = joined(prev, rows[k], prev[0] + lab, prev[1], prev[2])
                del rows[k]
                continue
        # a name's last line holding only what the line above left empty ("PAID UP EQUITY SHARE
        # CAPITAL (Ordinary Shares of ₹ 1/-  1253.05 …" / "each)  13", its note number set on the
        # name's second line): it carries on the name above (starts in lower case, at its indent or
        # deeper, no further below it than rows usually are) and no cell of it meets a filled cell
        # of the line above, so the two lines are one row.
        if lab and any(cells) and not stray and k:
            prev = rows[k - 1]
            if prev[0] and not prev[2] and prev[3] and rows[k][3] and x0(lab) >= x0(prev[0]) - 2 \
                    and _continues(txt(lab)) and rows[k][3][0] - prev[3][1] <= close + 0.25 * med_h \
                    and not any(c and pc for c, pc in zip(cells, prev[1])):
                rows[k - 1] = joined(prev, rows[k], prev[0] + lab, [pc or c for pc, c in zip(prev[1], cells)], prev[2])
                del rows[k]
                continue
        # A value's words wrapped over the lines of its row's name ("Surya Nepal Private Limited
        # (Ordinary Shares) | Nepalese" / "Rupee (NRs)" / "50  2,45,95,200 …"): a line with no name,
        # set right under a named row whose cells hold only words (no figure) — closer than rows
        # are to each other — carries that row's cells on, its words or values after the words
        # above them. One row: "Nepalese Rupee (NRs) 50" its face value.
        if not lab and any(cells) and not stray and k:
            prev = rows[k - 1]
            if prev[0] and not prev[2] and any(prev[1]) and prev[3] and rows[k][3] \
                    and rows[k][3][0] - prev[3][1] < close \
                    and not any(ch.isdigit() for c in prev[1] if c for w in c for ch in w.text):
                rows[k - 1] = joined(prev, rows[k], prev[0], [((pc or []) + (c or [])) or None for pc, c in zip(prev[1], cells)],
                                     prev[2])
                del rows[k]
                continue
        k += 1
    return [(lab, cells) for lab, cells, _s, _b in rows], [i for i, r in enumerate(rows) if r[2]]


def _split_at_columns(seg: Segment, anchors: list[float], col_left: list[float]) -> list[Segment]:
    """Column names set close together on one line ("Q2 FY27  Q2 FY26  Goly(%)") read as one
    piece of text: each is its own name. The line is cut at a gap clearly wider than a word
    space (over half a type size) whose middle falls between one column's values and the next
    column's. A name spanning columns ("Quarter ended") has only word spaces: it stays whole."""
    out = [[seg.words[0]]]
    for a, b in zip(seg.words, seg.words[1:]):
        gap = b.bbox[0] - a.bbox[2]
        mid = (a.bbox[2] + b.bbox[0]) / 2
        size = max(a.size or a.h, b.size or b.h, 1.0)
        if gap > 0.6 * size and any(anchors[k] - 2 <= mid <= col_left[k + 1] + 2 for k in range(len(anchors) - 1)):
            out.append([b])
        else:
            out[-1].append(b)
    return [Segment(ws) for ws in out] if len(out) > 1 else [seg]


def _side_note(row: Row) -> tuple[Row, list[Segment]]:
    """A row of values with a note set beside the table, to the right of its last value
    ("PBT (bei) 5720 6891 -17.0%   Strong performance by Group entities"): (the row without the
    note, the note's pieces). A note is words, three or more and no digits, after the row's last
    value (a value glued to words, "1,36,530 ESG score", is another table's, not a note)."""
    segs = row.segments
    nums = [k for k, sg in enumerate(segs) if sg.is_numeric and not _item_number(segs, k)]
    if not nums or nums[-1] == len(segs) - 1:
        return row, []
    side = segs[nums[-1] + 1:]
    if all(len(sg.words) >= 3 and not any(ch.isdigit() for ch in sg.text) for sg in side):
        return Row(segs[:nums[-1] + 1]), side
    return row, []


def _names_with_years(row: Row) -> bool:
    """A line of column names that holds years among them ("Particulars | 2024 | Additions |
    2025"): every figure in it a year or period, and a name among them after the first piece."""
    nums = row.numeric
    return bool(nums) and all(_looks_like_header(Row([sg])) for sg in nums) and \
        any(not sg.is_numeric and not sg.is_nil and _letters(sg.text) for sg in row.segments[1:])


def _period_row(row: Row) -> bool:
    """A line of column names that are periods: every piece a year or period, or one name over
    the row names first ("Year ending March") and two or more periods after it."""
    def bare(sg: Segment) -> Segment:        # without a footnote mark after it ("2016^^", "FY25 $")
        ws = list(sg.words)
        while len(ws) > 1 and not any(ch.isalnum() for ch in ws[-1].text):
            ws.pop()
        t = ws[-1].text
        k = len(t)
        while k > 1 and not t[k - 1].isalnum() and t[k - 1] != ")":
            k -= 1
        return Segment(ws[:-1] + [Word(t[:k], ws[-1].bbox, size=ws[-1].size)]) if k < len(t) or len(ws) < len(sg.words) else sg

    segs = [bare(sg) for sg in row.segments]
    if _looks_like_header(Row(segs)):
        return True
    return len(segs) >= 3 and not segs[0].is_numeric and _looks_like_header(Row(segs[1:]))


def _looks_like_header(row: Row) -> bool:
    return all(parse_period(s.text) or parse_date(s.text) or re.fullmatch(r"(19|20)\d\d", s.text.strip())
               for s in row.segments)


def _overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


# ------------------------------------------------------------------ a table drawn as a band over its body

BAND_EDGE = 2.0         # points: a band and the body under it share their side edges, and the band's
                        # foot is the body's top, this close (drawn as one table's two parts); a cell's
                        # words start this close to its column name's left edge, or right of it


def banded_tables(words: list[Word], boxes: list) -> list[tuple[TableEl, set[int]]]:
    """A table drawn as a band holding its column names over a box holding its rows, the two the
    same width, the band's foot the body's top (a directors' table: "Director | Category | No. of
    other Directorship(s) | Tenure … " on a coloured band, the rows on the panel under it). Its
    columns are the band's names (each a stack of lines over its column, all set bold); a word of
    the body is in the column whose name it runs under, else in the one whose name starts at or
    left of it (cells start at their name's left edge or are centred under it). A row starts at
    each line with words in the first column (a name), and the lines under it with none there
    carry its cells on (a designation, a note wrapped under a value). Read this way only when its
    lines with figures do not already read as one sound table (_find_tables): a column of words
    among its figures (a category, a note under a value) is what such a table has, and the table
    finder reads it in fragments. [(table, its words' ids)]."""
    out: list[tuple[TableEl, set[int]]] = []
    taken: set[int] = set()
    pairs = []
    for a in boxes or []:
        for b in boxes or []:
            if a is not b and abs(a[0] - b[0]) <= BAND_EDGE and abs(a[2] - b[2]) <= BAND_EDGE \
                    and abs(a[3] - b[1]) <= BAND_EDGE and a[3] - a[1] < b[3] - b[1]:
                pairs.append((tuple(a[:4]), tuple(b[:4])))
    # (the widest first: a tinted part of the same table, a band over some of its columns, is
    # inside it and read with it)
    for band, body in sorted(set(pairs), key=lambda p: -(p[0][2] - p[0][0])):
        head = [w for w in words if id(w) not in taken and band[0] <= w.xc <= band[2] and band[1] <= w.yc <= band[3]]
        rows_w = [w for w in words if id(w) not in taken and body[0] <= w.xc <= body[2] and body[1] <= w.yc <= body[3]]
        if not head or not rows_w or not all(w.bold for w in head):
            continue
        # the columns: the band's names, each a stack of lines over its column — the band's lines cut
        # where a gap is clearly wider than a word space (_line_pieces), pieces overlapping across
        # the page one name
        cols: list[list] = []                      # [left, right, words]
        for pc in sorted((pc for ln in group_lines(head) for pc in _line_pieces(ln)), key=lambda pc: pc[0].bbox[0]):
            x0, x1 = min(w.bbox[0] for w in pc), max(w.bbox[2] for w in pc)
            hit = [c for c in cols if x0 < c[1] and c[0] < x1]
            for c in hit:
                cols.remove(c)
            cols.append([min([x0] + [c[0] for c in hit]), max([x1] + [c[1] for c in hit]),
                         [w for c in hit for w in c[2]] + list(pc)])
        cols.sort(key=lambda c: c[0])
        if len(cols) < 2:
            continue

        def col_of(w: Word) -> int:
            # under the name it runs under; else in the column whose name starts at or left of it
            # (a column's words start at its name's left edge, or are centred under it)
            ov = [_overlap((w.bbox[0], w.bbox[2]), (c[0], c[1])) for c in cols]
            if max(ov) > 0:
                return ov.index(max(ov))
            return max((k for k, c in enumerate(cols) if c[0] <= w.bbox[0] + BAND_EDGE), default=0)
        names = [c[2] for c in cols]
        if any(w.bbox[0] < cols[0][0] - BAND_EDGE for w in rows_w):
            continue                                # (the rows' names stand under no name of the band)
        held = Counter(col_of(w) for w in rows_w)
        if len(held) < len(cols):
            continue                                # (every column holds some of the body's words)
        lines = group_lines(rows_w)
        # (rows of a table: a name and at least one more cell on most of them)
        firsts = [ln for ln in lines if any(col_of(w) == 0 for w in ln)]
        if len(firsts) < 2:
            continue
        # (its lines with figures already read as one sound table: the table finder's to read)
        h = statistics.median(w.h for w in rows_w)
        segs = [Row(split_segments(ln, max(14.0, 2.2 * h))) for ln in lines]
        valued = {k for k, r in enumerate(segs) if r.numeric}
        if any(valued <= set(ix) for t, ix in _find_tables(segs, h) if not table_problems(t)):
            continue
        rows: list[list[list[Word]]] = []
        for ln in lines:
            first = [w for w in ln if col_of(w) == 0]
            above = rows[-1][0] if rows else []
            starts = bool(first) and not (above and (_starts_lower(" ".join(w.text for w in first))
                                                     or unfinished(" ".join(w.text for w in above))
                                                     or DANGLING.search(" ".join(w.text for w in above))))
            if starts or not rows:
                rows.append([[] for _ in cols])
            for w in ln:
                rows[-1][col_of(w)].append(w)
        if sum(1 for r in rows if sum(1 for c in r if c) >= 2) < max(2, len(rows) / 2):
            continue

        def read(ws: list[Word]) -> list[Word]:
            return [w for ln in group_lines(ws) for w in ln]
        ws = head + rows_w
        bbox = (min(w.bbox[0] for w in ws), min(w.bbox[1] for w in ws), max(w.bbox[2] for w in ws), max(w.bbox[3] for w in ws))
        anchors = [c[1] for c in cols[1:]]
        tbl = TableEl(bbox, anchors, [[TableCell(read(n)) for n in names[1:]]], [read(n) for n in names[1:]],
                      [(read(r[0]), [read(c) or None for c in r[1:]]) for r in rows], corner_words=read(names[0]),
                      text_cells=True)
        out.append((tbl, {id(w) for w in ws}))
        taken |= {id(w) for w in ws}
    return out


# ------------------------------------------------------------------ tables drawn as boxes

BOX_TEXT_MAX_WORDS = 8      # one short text in a box: a name or a value, not a passage
BOX_TEXT_MAX_LINES = 3
BOX_SPAN = 1.5              # a box this many times taller than the grid's boxes spans several rows
BOX_MIN_ROWS = 3            # boxes whose centres line up in this many rows ...
BOX_MIN_COLS = 3            # ... and this many columns make a table (a row group's column comes on top)


def _box_value(ws: list[Word]) -> bool:
    """A value: its first word carries a digit ("0.75 Mn", "<100", "1,800+", "~2 Mn MT")."""
    return bool(ws) and any(ch.isdigit() for ch in ws[0].text)


def _box_period(ws: list[Word]) -> bool:
    t = " ".join(w.text for w in ws)
    # (a year, or a fiscal year written as a range of years: "2018-19", "2001–2002")
    return bool(parse_period(t) or parse_date(t) or re.fullmatch(r"(19|20)\d\d([-–/]((19|20)?\d\d))?", t.strip()))


def _chain(items: list, centre, lo, hi) -> list[list]:
    """Items in runs along one axis: next to each other when each one's centre falls within the
    other's extent (two boxes in one row, or in one column)."""
    runs: list[list] = []
    for it in sorted(items, key=centre):
        last = runs[-1][-1] if runs else None
        if last is not None and lo(last) <= centre(it) <= hi(last) and lo(it) <= centre(last) <= hi(it):
            runs[-1].append(it)
        else:
            runs.append([it])
    return runs


def box_tables(words: list[Word], boxes: list) -> list[tuple[TableEl, set[int]]]:
    """Tables drawn as boxes: drawn shapes (boxes, rounded boxes, arrows) or images of boxes,
    each holding one short text, whose centres line up in rows and columns. A box beside the
    grid as tall as several of its rows names those rows (a row group); a row of boxes over the
    first row, holding names or periods, is the header. The column of boxes that hold words
    while the others hold values names the rows. Decided from the boxes' geometry alone.

    A photo grid (no values), a row of KPI tiles (one row; a label and its value in one box) and
    a flow of boxes that don't line up in rows and columns are none."""
    if not boxes or not words:
        return []

    def area(b):
        return (b[2] - b[0]) * (b[3] - b[1])
    # each word belongs to the smallest box round it; a box's words must lie wholly inside it
    held: dict[tuple, list[Word]] = {}
    for w in words:
        round_it = [b for b in boxes if b[0] <= w.xc <= b[2] and b[1] <= w.yc <= b[3]]
        if round_it:
            held.setdefault(tuple(min(round_it, key=area)), []).append(w)
    cells = []
    for b, ws in held.items():
        lines = group_lines(ws)
        if len(ws) > BOX_TEXT_MAX_WORDS or len(lines) > BOX_TEXT_MAX_LINES:
            continue
        pad = 2.0
        if not all(b[0] - pad <= w.bbox[0] and w.bbox[2] <= b[2] + pad and b[1] - pad <= w.bbox[1] and w.bbox[3] <= b[3] + pad
                   for w in ws):
            continue
        cells.append((b, [w for ln in lines for w in ln]))
    if len(cells) < BOX_MIN_ROWS * 2:
        return []
    med_h = statistics.median(b[3] - b[1] for b, _ in cells)
    line_cells = [c for c in cells if c[0][3] - c[0][1] <= BOX_SPAN * med_h]
    tall = [c for c in cells if c[0][3] - c[0][1] > BOX_SPAN * med_h]
    cols = [col for col in _chain(line_cells, lambda c: (c[0][0] + c[0][2]) / 2, lambda c: c[0][0], lambda c: c[0][2])
            if len(col) >= BOX_MIN_ROWS]
    col_of = {id(c): k for k, col in enumerate(cols) for c in col}
    rows = [[c for c in row if id(c) in col_of]
            for row in _chain(line_cells, lambda c: (c[0][1] + c[0][3]) / 2, lambda c: c[0][1], lambda c: c[0][3])]
    # a row: boxes in two of the grid's columns or more, one box a column
    rows = [r for r in rows if len(r) >= 2 and len({col_of[id(c)] for c in r}) == len(r)]
    if len(rows) < BOX_MIN_ROWS or len(cols) < 2:
        return []
    used_cols = sorted({col_of[id(c)] for r in rows for c in r}, key=lambda k: min(c[0][0] for c in cols[k]))
    # the header: the top row, holding names or periods only, over rows that hold values
    header = None
    if not any(_box_value(ws) and not _box_period(ws) for _b, ws in rows[0]) and \
            any(_box_value(ws) and not _box_period(ws) for r in rows[1:] for _b, ws in r):
        header, rows = rows[0], rows[1:]
    if len(rows) < BOX_MIN_ROWS - (header is not None):
        return []
    # row groups: tall boxes left of the grid, each beside two of its rows or more
    left = min(c[0][0] for r in rows for c in r)
    centres = [statistics.median((c[0][1] + c[0][3]) / 2 for c in r) for r in rows]
    groups = []
    for b, ws in sorted(tall, key=lambda c: c[0][1]):
        inside = [i for i, y in enumerate(centres) if b[1] <= y <= b[3]]
        if b[2] <= left + 2 and len(inside) >= 2 and inside == list(range(inside[0], inside[-1] + 1)) \
                and not any(set(inside) & set(range(g[0], g[0] + g[1])) for g in groups):
            groups.append((inside[0], len(inside), ws, b))
    # (the boxes themselves line up in the columns: a numbered list of boxed items, a marker and
    # its item side by side under a picture, is two columns, not a table)
    if len(used_cols) < BOX_MIN_COLS:
        return []
    # the column that names the rows: the first whose boxes all hold words, not values
    def wordy(k):
        return all(not _box_value(c[1]) for r in rows for c in r if col_of[id(c)] == k)
    label_col = next((k for k in used_cols if wordy(k)), used_cols[0])
    value_cols = [k for k in used_cols if k != label_col]
    # the table's values must be values: most of its value boxes hold a number
    vals = [c for r in rows for c in r if col_of[id(c)] in value_cols]
    if not vals or 2 * sum(1 for c in vals if _box_value(c[1])) <= len(vals):
        return []
    body = []
    for r in rows:
        by = {col_of[id(c)]: c[1] for c in r}
        body.append((by.get(label_col, []), [by.get(k) for k in value_cols]))
    hdr = {col_of[id(c)]: c[1] for c in header} if header else {}
    header_rows = [[TableCell(hdr.get(k, [])) for k in value_cols]] if header else []
    all_boxes = [c[0] for r in rows for c in r] + [c[0] for c in header or []] + [g[3] for g in groups]
    bbox = (min(b[0] for b in all_boxes), min(b[1] for b in all_boxes),
            max(b[2] for b in all_boxes), max(b[3] for b in all_boxes))
    # a column of boxes with no words in any of them (empty frames lined up with the values) is
    # no column of values: the boxes are no table, and the page is read as it was
    anchors = [max((w.bbox[2] for r in rows for c in r if col_of[id(c)] == k for w in c[1]), default=None)
               for k in value_cols]
    if any(a is None for a in anchors):
        return []
    t = TableEl(bbox, anchors, header_rows, [hdr.get(k, []) for k in value_cols], body,
                corner_words=hdr.get(label_col, []), boxed=True,
                row_groups=[(g[0], g[1], g[2]) for g in groups])
    if table_problems(t):
        return []
    ids = {id(w) for r in rows for c in r for w in c[1]} | {id(w) for c in header or [] for w in c[1]} | \
        {id(w) for g in groups for w in g[2]}
    return [(t, ids)]


FRAMED_TEXT_MIN_ROWS = 3    # a drawn frame holding names and their values in two columns on this many rows is a table


def framed_text_tables(words: list[Word], boxes: list) -> list[tuple[TableEl, set[int]]]:
    """Two-column tables of words set in a drawn frame (its rows banded in colour): each row a name
    and its value in words ("Buildings | 30-60 Years", "Leasehold Improvements | Shorter of lease
    period or / estimated useful lives"). The frame holds only these lines, every word of them
    inside it, and its words fall into two columns: each line's first word at one left edge, and
    a second edge that three or more lines have a word starting at, after a gap wider than a word
    space, with no word across it. A line holding only the value column, or whose value goes on
    in lower case, carries the row above on (a name or value wrapped over lines). Rows of figures
    are left to the table finder. [(table, the ids of its words)]."""
    out: list[tuple[TableEl, set[int]]] = []
    for f in merge_overlapping([b for b in boxes or []]):
        # (a table's frame is drawn in bands, two or more shapes across its whole width — its
        # rows' fills; one box round two cards side by side is a panel, not a table)
        bands = [b for b in boxes if _inside_box(b, f) and b[2] - b[0] >= 0.9 * (f[2] - f[0])]
        if len(bands) < 2:
            continue
        inside = [w for w in words if _inside(w, f)]
        if len(inside) < 2 * FRAMED_TEXT_MIN_ROWS:
            continue
        # (the frame holds its lines whole: no line runs on out of it, as a passage's would)
        ids = {id(w) for w in inside}
        lines = group_lines(inside)
        if any(id(w) not in ids and w.yc and ln[0].bbox[1] - 1 <= w.yc <= ln[0].bbox[3] + 1
               and (f[0] - 3 * (w.size or w.h) < w.bbox[2] <= f[0] or f[2] <= w.bbox[0] < f[2] + 3 * (w.size or w.h))
               for ln in lines for w in words):
            continue
        size = statistics.median(w.size or w.h for w in inside)
        c0 = min(ln[0].bbox[0] for ln in lines)
        if any(ln[0].bbox[0] > c0 + 2 and ln[0].bbox[0] - c0 < 3 * size for ln in lines):
            continue                   # an indented line: a list or a passage, not two columns
        starts = [w.bbox[0] for ln in lines for a, w in zip([None] + ln[:-1], ln)
                  if w.bbox[0] > c0 + 2 and (a is None or w.bbox[0] - a.bbox[2] > 0.8 * size)]
        edges = []
        for x in sorted(starts):
            if edges and x - edges[-1][-1] <= 2:
                edges[-1].append(x)
            else:
                edges.append([x])
        edges = [e for e in edges if len(e) >= FRAMED_TEXT_MIN_ROWS]
        if len(edges) != 1:
            continue
        c1 = min(edges[0])
        rows: list[tuple[list[Word], list[Word]]] = []
        ok = True
        for ln in lines:
            name = [w for w in ln if w.bbox[0] < c1 - 2]
            value = [w for w in ln if w.bbox[0] >= c1 - 2]
            if name and name[-1].bbox[2] > c1 - 0.5 * size:
                ok = False             # a word set across the second column's edge
                break
            if not name and not rows:
                ok = False
                break
            if rows and (not name and value or value and _continues(" ".join(w.text for w in value))):
                rows[-1] = (rows[-1][0] + name, rows[-1][1] + value)
            else:
                rows.append((name, value))
        if not ok or len(rows) < FRAMED_TEXT_MIN_ROWS or not all(n and v for n, v in rows):
            continue
        if all(is_numeric_cell(" ".join(w.text for w in v)) for _n, v in rows):
            continue                   # figures: the table finder's
        bbox = (min(w.bbox[0] for w in inside), min(w.bbox[1] for w in inside),
                max(w.bbox[2] for w in inside), max(w.bbox[3] for w in inside))
        out.append((TableEl(bbox, [bbox[2]], [], [[]], [(n, [v]) for n, v in rows], text_cells=True), ids))
    return out


TEXT_TABLE_MAX_WORDS = 8     # a cell of a table of words is a name or a short phrase; a longer piece is a passage's line


def _line_pieces(line: list[Word]) -> list[list[Word]]:
    """A line cut where the space between two words is clearly wider than a word space (over
    0.8 of the type size): the pieces set in separate columns."""
    out = [[line[0]]]
    for a, b in zip(line, line[1:]):
        size = max(a.size or a.h, b.size or b.h, 1.0)
        if b.bbox[0] - a.bbox[2] > 0.8 * size:
            out.append([b])
        else:
            out[-1].append(b)
    return out


def text_tables(words: list[Word], dividers: list | None, rules: list | None = None,
                boxes: list | None = None) -> list[tuple[TableEl, set[int]]]:
    """Tables of words under a row of column names ("Name of the entity | Committee | Position",
    then "Russell Credit Limited | Audit Committee | Chairperson" …): the names set bold, two or
    more, each a few words, starting where their columns start; under them, lines whose pieces
    each start at one of those column starts (within a few points) and end before the next,
    none of them bold, each a name or short phrase and no figure in the value columns (a
    table of figures is the table finder's). A page's columns parted by a line drawn down
    between them (dividers) are read one by one, so a table in one never takes the other's
    words. A cell's text wrapped over lines stays one cell: lines set closer than the rows are
    to each other (by a fifth of the type size) carry the row above on. [(table, its words' ids)]."""
    out: list[tuple[TableEl, set[int]]] = []
    xs = sorted((d[0] + d[2]) / 2 for d in dividers or [])
    bounds = [-1e9] + xs + [1e9]
    for lo, hi in zip(bounds, bounds[1:]):
        band = [w for w in words if lo < w.xc < hi]
        if not band:
            continue
        lines = group_lines(band)
        i = 0
        while i < len(lines):
            # (the column names: a run of two or more bold pieces of a line, each a few words — a
            # spread's other half may share the line; the table is read between the run's left
            # edge and the next piece after it)
            pcs = _line_pieces(lines[i])
            size = statistics.median(w.size or w.h for w in lines[i])
            runs, cur = [], []
            for pc in pcs:
                if all(w.bold for w in pc) and len(pc) <= 5 and _letters(" ".join(w.text for w in pc)) \
                        and not pc[-1].text.endswith((".", ":")):
                    cur.append(pc)
                else:
                    runs.append(cur)
                    cur = []
            runs.append(cur)
            head = max(runs, key=len)
            if len(head) < 2:
                i += 1
                continue
            # (column names: each different, none a figure nor a line carried on from a heading
            # above, "and R&D")
            names = [" ".join(w.text for w in p) for p in head]
            if len(set(names)) < len(names) or any(any(ch.isdigit() for ch in n) for n in names) \
                    or any(unicodedata.category(n[0]) == "Ll" for n in names):
                i += 1
                continue
            starts = [p[0].bbox[0] for p in head]
            left = starts[0] - 3
            right = min((pc[0].bbox[0] for pc in pcs if pc[0].bbox[0] > head[-1][-1].bbox[2]), default=1e9) - 1
            # (nor past the frame drawn round the table — the smallest box holding its column
            # names and more under them: a facing page's lines beside the frame are not its rows)
            cols = (head[0][0].bbox[0], min(w.bbox[1] for p in head for w in p), head[-1][-1].bbox[2],
                    max(w.bbox[3] for p in head for w in p))
            frame = min((b for b in boxes or [] if b[0] <= cols[0] and b[2] >= cols[2] and b[1] <= cols[1]
                         and b[3] > cols[3] + size), key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), default=None)
            if frame is not None:
                right = min(right, frame[2])
            body: list[list[tuple[int, list[Word]]]] = []
            bottom = max(w.bbox[3] for w in lines[i])
            k = i + 1
            while k < len(lines):
                ln = [w for w in lines[k] if w.bbox[2] > left and w.bbox[0] < right]
                if not ln:
                    k += 1
                    continue
                if min(w.bbox[1] for w in ln) - bottom > 2.5 * size or all(w.bold for w in ln):
                    break
                placed = []
                for p in _at_column_starts(_line_pieces(ln), starts):
                    col = next((c for c, s in enumerate(starts) if abs(p[0].bbox[0] - s) <= 3), None)
                    if col is None or (col + 1 < len(starts) and p[-1].bbox[2] > starts[col + 1] - 2) \
                            or any(c == col for c, _p in placed):
                        placed = None
                        break
                    placed.append((col, p))
                if not placed:
                    break
                body.append(placed)
                bottom = max(w.bbox[3] for w in ln)
                k += 1
            pieces = [p for ln in body for _c, p in ln]
            # (and it is drawn as a table: a band behind its column names, or a rule — drawn whole
            # or cell by cell — across most of its width under them, among its rows)
            hb = (head[0][0].bbox[0], min(w.bbox[1] for p in head for w in p), head[-1][-1].bbox[2],
                  max(w.bbox[3] for p in head for w in p))
            low = max((w.bbox[3] for p in pieces for w in p), default=hb[3])
            across: dict[int, list] = {}
            for r in rules or []:
                if hb[3] - 1 <= r[1] <= low + 1.5 * size:
                    across.setdefault(round(r[1]), []).append((r[0], r[2]))
            def reach(spans) -> float:
                spans = sorted(spans)
                lo, hi, best = spans[0][0], spans[0][1], 0.0
                for a, b2 in spans[1:]:
                    if a <= hi + 2:
                        hi = max(hi, b2)
                    else:
                        best, lo, hi = max(best, min(hi, hb[2]) - max(lo, hb[0])), a, b2
                return max(best, min(hi, hb[2]) - max(lo, hb[0]))
            drawn = any(b[0] <= hb[0] + 2 and b[2] >= hb[2] - 2 and b[1] <= hb[1] + 2 and b[3] >= hb[3] - 2
                        and b[3] - b[1] <= 4 * (hb[3] - hb[1]) for b in boxes or []) or \
                any(reach(sp) >= 0.6 * (hb[2] - hb[0]) for sp in across.values())
            if not drawn:
                i += 1
                continue
            # (cells are names and short phrases: no list items, and not lines of running text
            # going on in lower case from line to line)
            lower = sum(1 for ln in body[1:] for _c, p in ln if unicodedata.category(p[0].text[0]) == "Ll")
            if len(body) < 2 or not pieces or max(len(p) for p in pieces) > TEXT_TABLE_MAX_WORDS \
                    or statistics.median(len(p) for p in pieces) > 4 \
                    or any(lead_list_mark(" ".join(w.text for w in p)) for p in pieces) or (lower >= 2 and 5 * lower > len(pieces)) \
                    or any(c and is_numeric_cell(" ".join(w.text for w in p)) for ln in body for c, p in ln):
                i += 1
                continue
            # Rows: a piece set closer under the piece above it in its column than the rows are
            # apart carries that cell on (a name or a designation wrapped over lines); the other
            # pieces of a line open a new row. (A row name wrapped under the one above, "ITC
            # Infotech India" / "Limited", stays with its row though the line's other pieces,
            # "Nomination and | Member", open the next.)
            gaps = []
            last_top: dict[int, float] = {}
            for ln in body:
                for c, p in ln:
                    t = min(w.bbox[1] for w in p)
                    if c in last_top:
                        gaps.append(t - last_top[c])
                    last_top[c] = t
            tight = min(gaps) + 0.2 * size if gaps and max(gaps) - min(gaps) > 0.2 * size else -1e9
            rows: list[list[list[Word]]] = []
            last_top, row_of = {}, {}
            end = len(starts) - 1
            for ln in body:
                opened = None
                # (a row whose last entry is left open, "Member," or "… &", goes on on this line)
                open_end = end in row_of and rows[row_of[end]][end] and rows[row_of[end]][end][-1].text.endswith((",", "&")) \
                    and any(c == end for c, _p in ln)
                for c, p in ln:
                    t = min(w.bbox[1] for w in p)
                    if c in last_top and (t - last_top[c] <= tight or open_end):
                        rows[row_of[c]][c] += p
                    else:
                        if opened is None:
                            rows.append([[] for _ in starts])
                            opened = len(rows) - 1
                        rows[opened][c] = list(p)
                        row_of[c] = opened
                    last_top[c] = t
            if sum(1 for r in rows if sum(1 for c in r if c) >= 2) < max(1, len(rows) / 2):
                i += 1
                continue
            ws = [w for p in head for w in p] + [w for p in pieces for w in p]
            bbox = (min(w.bbox[0] for w in ws), min(w.bbox[1] for w in ws), max(w.bbox[2] for w in ws), max(w.bbox[3] for w in ws))
            groups = _spanned_names(rows, starts, rules, bbox) if len(starts) >= 3 else None
            if groups:
                # the first column's names each span their rows: a group column, the second
                # column the rows' names
                rows = [r for k, r in enumerate(rows) if k not in groups[1]]
                anchors = [(starts[c + 1] - 2) if c + 1 < len(starts) else bbox[2] for c in range(2, len(starts))]
                tbl = TableEl(bbox, anchors, [[TableCell(list(p)) for p in head[2:]]], [list(p) for p in head[2:]],
                              [(r[1], [c or None for c in r[2:]]) for r in rows], corner_words=list(head[1]),
                              text_cells=True, row_groups=groups[0], group_corner_words=list(head[0]))
                out.append((tbl, {id(w) for w in ws}))
                band, lines, i = _past_table(band, ws, hb)
                continue
            anchors = [(starts[c + 1] - 2) if c + 1 < len(starts) else bbox[2] for c in range(1, len(starts))]
            header = [[TableCell(list(p)) for p in head[1:]]]
            tbl = TableEl(bbox, anchors, header, [list(p) for p in head[1:]],
                          [(r[0], [c or None for c in r[1:]]) for r in rows], corner_words=list(head[0]), text_cells=True)
            out.append((tbl, {id(w) for w in ws}))
            band, lines, i = _past_table(band, ws, hb)
    return out


def _at_column_starts(pieces: list[list[Word]], starts: list[float]) -> list[list[Word]]:
    """Pieces of a table's line (_line_pieces), each cut before a word starting where a column
    starts (within 3 points, as text_tables places cells) when the space before that word is the
    widest in the piece: a long name ("Ms. Pushpa Subrahmanyam") set up close to the next cell
    ("Independent Director") is still two cells."""
    out = []
    for pc in pieces:
        cur = [pc[0]]
        gaps = [b.bbox[0] - a.bbox[2] for a, b in zip(pc, pc[1:])]
        for k, (a, b) in enumerate(zip(pc, pc[1:])):
            if any(abs(b.bbox[0] - s) <= 3 for s in starts) and all(gaps[k] > g for j, g in enumerate(gaps) if j != k):
                out.append(cur)
                cur = [b]
            else:
                cur.append(b)
        out.append(cur)
    return out


def _past_table(band: list[Word], taken: list[Word], head_box: tuple) -> tuple[list[Word], list[list[Word]], int]:
    """text_tables goes on past a table it found: the band's words without the table's, their
    lines, and the first line under the table's column names. Lines beside the table (a spread's
    other page, a second table set beside it: "Name | Designation" under "Strategic Supervision"
    left of a facing page's table) are still read for column names of their own; skipping every
    line down to the table's last row would lose them."""
    ids = {id(w) for w in taken}
    rest = [w for w in band if id(w) not in ids]
    lines = group_lines(rest)
    i = next((k for k, ln in enumerate(lines) if min(w.bbox[1] for w in ln) > head_box[1]), len(lines))
    return rest, lines, i


def _spanned_names(rows: list[list[list[Word]]], starts: list[float], rules: list | None, bbox) -> tuple | None:
    """A table of words whose first column's names each span several rows ("Foods Division" over
    five managers' rows, set once between their lines): the table's rules drawn across the first
    column mark where each name's rows begin and end, while the rules between the rows under one
    name stop short of it. Rows between two such rules are one name's: its one first-column
    piece names them all. ([(first row, rows, name)] over every row, the indices of rows that
    held only the name), or None when no name spans rows that way."""
    if not rules:
        return None
    # (rules are often drawn cell by cell: one across the first column starts at or before it
    # and runs well into it; one between rows under a name starts at the second column)
    inside = [r for r in rules if bbox[1] - 2 <= r[1] <= bbox[3] + 4 and r[0] <= bbox[2] and r[2] >= starts[0] + 20]
    across = sorted({round(r[1]) for r in inside if r[0] <= starts[0] + 2})
    short = [r for r in inside if r[0] >= starts[1] - 8 and not any(abs(a - r[1]) <= 1.5 for a in across)]
    if not across or not short:
        return None
    tops = [min(w.bbox[1] for c in r for w in c) for r in rows]
    band = [sum(1 for y in across if y <= t) for t in tops]
    out, lone, spanned = [], set(), False
    k = 0
    while k < len(rows):
        j = k
        while j + 1 < len(rows) and band[j + 1] == band[k]:
            j += 1
        names = [m for m in range(k, j + 1) if rows[m][0]]
        if len(names) != 1:
            if j > k:
                return None                # rows under one rule with no name, or two names: no span
            out.append((k, 1, rows[k][0]))
        else:
            m = names[0]
            if j > k:
                spanned = True
            if not any(rows[m][1:]):
                lone.add(m)
            out.append((k, j - k + 1, rows[m][0]))
        k = j + 1
    if not spanned:
        return None
    # renumber past the rows that held only a name
    keep = [m for m in range(len(rows)) if m not in lone]
    pos = {m: n for n, m in enumerate(keep)}
    groups = []
    for start, span, name in out:
        members = [pos[m] for m in range(start, start + span) if m in pos]
        if members:
            groups.append((members[0], len(members), name))
    return groups, lone


def _title_heads(words: list[Word]) -> list[tuple[float, float, float, float]]:
    """Titles set over a list with no bar drawn behind them ("Corporate Management" /
    "Committee" in 16 pt over "S Puri  Chairman" in 9 pt), as boxes titled_lists reads like a
    title bar's: one to three pieces of lines (_line_pieces) set one under another at one left
    edge (within 3 points), in one type size at least TITLE_STEP times the size of the piece right
    under them, at that same edge."""
    pieces = sorted((p for ln in group_lines(words) for p in _line_pieces(ln)), key=lambda p: min(w.bbox[1] for w in p))
    size = lambda p: statistics.median(w.size or w.h for w in p)            # noqa: E731
    out = []
    used: set[int] = set()
    for k, p in enumerate(pieces):
        if k in used:
            continue
        run, x0 = [p], p[0].bbox[0]
        for j in range(k + 1, len(pieces)):
            q = pieces[j]
            if abs(q[0].bbox[0] - x0) > 3:
                continue
            if abs(size(q) - size(p)) <= 0.5 and len(run) < 3 and min(w.bbox[1] for w in q) - max(w.bbox[3] for w in run[-1]) <= 0.5 * size(p):
                run.append(q)
                used.add(j)
                continue
            if size(p) >= TITLE_STEP * size(q):
                ws = [w for r in run for w in r]
                out.append((min(w.bbox[0] for w in ws), min(w.bbox[1] for w in ws), max(w.bbox[2] for w in ws), max(w.bbox[3] for w in ws)))
            break
    return [b for b in out if b[2] - b[0] >= 60]


GRID_EDGE = 2.0          # points: rules drawn cell by cell whose ends meet within this share one column edge
GRID_MIN_ROWS = 3        # a ruled grid has at least this many rows under its row of column names
GRID_CELL_WORDS = 25     # a grid's cell holds a name or a short phrase or two, not a passage
GRID_PICTURE = 0.5       # a picture lies in a cell when at least this share of it does


def ruled_grid_tables(words: list[Word], rules: list, pictures: list) -> list[tuple[TableEl, set[int]]]:
    """Tables drawn as a grid of rules, each rule drawn cell by cell ("Brand | Offerings | Market
    Standing" over rows of a logo, its products and its market standing): rules at four or more
    heights whose pieces meet at the same column edges are the grid's row lines, the pieces its
    columns. The top row, every cell holding words set in bold, names the columns; under it,
    GRID_MIN_ROWS rows or more, each with words in a column after the first, no cell holding a
    passage. A cell's words are read in its own lines, so a name wrapped in its cell stays whole,
    never read across the row with the next cell's words; a column's names may be centred (the
    rows of text_tables start at their columns' left edges). A first column holding no words but a
    picture on every row (a brand's logo) is the rows' names as pictures (TableEl.row_pictures).
    [(table, its words' ids)]."""
    lines: dict[float, list[tuple[float, float]]] = {}
    for x0, y, x1 in rules or []:
        key = next((k for k in lines if abs(k - y) <= 1.5), y)
        lines.setdefault(key, []).append((x0, x1))

    def edges(segs: list) -> list[float] | None:
        segs = sorted(segs)
        if len(segs) < 2 or any(b[0] - a[1] > GRID_EDGE for a, b in zip(segs, segs[1:])):
            return None                                   # (one rule, or pieces with a gap: no grid line)
        return [segs[0][0]] + [(a[1] + b[0]) / 2 for a, b in zip(segs, segs[1:])] + [segs[-1][1]]

    rows_y = sorted((y, e) for y, segs in lines.items() if (e := edges(segs)))
    out: list[tuple[TableEl, set[int]]] = []
    i = 0
    while i < len(rows_y):
        j = i + 1
        while j < len(rows_y) and len(rows_y[j][1]) == len(rows_y[i][1]) \
                and all(abs(a - b) <= GRID_EDGE for a, b in zip(rows_y[j][1], rows_y[i][1])):
            j += 1
        ys = [y for y, _ in rows_y[i:j]]
        xs = rows_y[i][1]
        if len(ys) < GRID_MIN_ROWS + 2:
            i = j
            continue
        ncol = len(xs) - 1
        cells = [[[w for w in words if xs[c] <= w.xc <= xs[c + 1] and ys[r] <= w.yc <= ys[r + 1]] for c in range(ncol)]
                 for r in range(len(ys) - 1)]
        head, body = cells[0], cells[1:]
        pics = [[g for g in pictures if _overlap((g[0], g[2]), (xs[0], xs[1])) * _overlap((g[1], g[3]), (ys[r], ys[r + 1]))
                 >= GRID_PICTURE * (g[2] - g[0]) * (g[3] - g[1])] for r in range(1, len(ys) - 1)]
        picture_names = not any(row[0] for row in body) and all(pics)
        # (column names are words — no value among them — and its cells mostly words too: a grid of
        # figures, or a ruled stretch of one, is the table finder's, read by its value columns)
        texts = [" ".join(w.text for w in c) for row in body for c in row[1:] if c]
        ok = all(head) and all(w.bold for c in head for w in c) \
            and all(_letters(" ".join(w.text for w in c)) and not is_numeric_cell(" ".join(w.text for w in c)) for c in head) \
            and 2 * sum(1 for t in texts if is_numeric_cell(t)) < len(texts) \
            and all(any(row[1:]) for row in body) and (picture_names or all(row[0] for row in body)) \
            and max(len(c) for row in body for c in row) <= GRID_CELL_WORDS
        if not ok:
            i = j
            continue

        def read(ws: list[Word]) -> list[Word]:
            return [w for ln in group_lines(ws) for w in ln]
        anchors = [xs[c + 1] - 2 for c in range(1, ncol)]
        header = [[TableCell(read(c)) for c in head[1:]]]
        tbl = TableEl((xs[0], ys[0], xs[-1], ys[-1]), anchors, header, [read(c) for c in head[1:]],
                      [(read(row[0]), [read(c) or None for c in row[1:]]) for row in body],
                      corner_words=read(head[0]), text_cells=True,
                      row_pictures=[(xs[0], ys[r], xs[1], ys[r + 1]) for r in range(1, len(ys) - 1)] if picture_names else [])
        out.append((tbl, {id(w) for row in cells for c in row for w in c}))
        i = j
    return out


TITLE_STEP = 1.5   # a title over a list is set at least this many times the list's type size


TITLED_LIST_MIN_ROWS = 3    # a titled list of names with their roles on this many rows or more is a table


def titled_lists(words: list[Word], boxes: list) -> list[tuple[TableEl, set[int]]]:
    """Lists of names with their roles set under a title bar ("Audit Committee" in a filled bar,
    under it "H Bhargava  Chairman", "A M Bharucha  Member" …), several such lists side by side
    on the same lines: each list is a table of its own, its title the table's caption, read
    within the bar's width — never row by row across the lists. A list is: lines under the bar,
    inside its width, down to the next bar or a gap wider than two and a half lines; three or
    more of them in two pieces, the second pieces starting at one edge; a line with only a first
    piece set close under a row carries its name on ("N K Jasper" / "(Head of Internal Audit)").
    The second column repeats its entries (a role held by several: "Member" on two rows or more,
    on a third of the rows) — two columns of names, each different, are a list read down each
    column, not a table. [(table, ids of its words and its title's)]."""
    out: list[tuple[TableEl, set[int]]] = []
    taken: set[int] = set()
    bars = [b for b in boxes or [] if b[2] - b[0] >= 60]
    bars += [h for h in _title_heads(words) if not any(_inside_box(h, b) for b in bars)]
    for b in sorted(bars, key=lambda b: (b[1], b[0])):
        title = [w for w in words if _inside(w, b) and id(w) not in taken]
        if not title or len(group_lines(title)) > 3:
            continue
        size = statistics.median(w.size or w.h for w in title)
        below = [o for o in bars if o is not b and o[1] >= b[3] - 1 and min(o[2], b[2]) - max(o[0], b[0]) > 0]
        floor = min((o[1] for o in below), default=1e9)
        under = [w for w in words if id(w) not in taken and b[0] - 2 <= w.xc <= b[2] + 2 and b[3] - 1 <= w.yc < floor
                 and not any(_inside(w, o) for o in bars)]
        lines, bottom = [], b[3]
        for ln in group_lines(under):
            top = min(w.bbox[1] for w in ln)
            if top - bottom > 2.5 * (statistics.median(w.size or w.h for w in ln)):
                break
            lines.append(ln)
            bottom = max(w.bbox[3] for w in ln)
        split = [_line_pieces(ln) for ln in lines]
        # (the list ends at its first line that is neither a name and a role nor a name's second
        # line set close under it: what follows is another block's)
        for j, ps in enumerate(split):
            cont = len(ps) == 1 and j and min(w.bbox[1] for w in lines[j]) - max(w.bbox[3] for w in lines[j - 1]) <= 0.6 * size
            if not (len(ps) == 2 or cont):
                lines, split = lines[:j], split[:j]
                break
        two = [ps for ps in split if len(ps) == 2]
        if len(two) < TITLED_LIST_MIN_ROWS:
            continue
        c1 = statistics.median(ps[1][0].bbox[0] for ps in two)
        c0 = min(ps[0][0].bbox[0] for ps in split)
        if any(abs(ps[1][0].bbox[0] - c1) > 3 for ps in two) or any(ps[0][0].bbox[0] < c0 - 1 or ps[0][-1].bbox[2] > c1 - 2
                                                                     for ps in split):
            continue
        rows: list[tuple[list[Word], list[Word]]] = []
        prev_bottom = None
        for ln, ps in zip(lines, split):
            top = min(w.bbox[1] for w in ln)
            if len(ps) == 1 and rows and prev_bottom is not None and top - prev_bottom <= 0.6 * size:
                rows[-1] = (rows[-1][0] + ps[0], rows[-1][1])
            elif len(ps) == 1:
                rows = None
                break
            else:
                rows.append((list(ps[0]), list(ps[1])))
            prev_bottom = max(w.bbox[3] for w in ln)
        if not rows or len(rows) < TITLED_LIST_MIN_ROWS:
            continue
        roles = Counter(" ".join(w.text for w in r) for _n, r in rows)
        if roles.most_common(1)[0][1] < max(2, len(rows) / 3) or any(is_numeric_cell(k) for k in roles):
            continue
        ws = [w for ln in lines for w in ln]
        title_words = [w for ln in group_lines(title) for w in ln]
        # (the table stands where its title does: read from there, before what is set beside it)
        bbox = (min(w.bbox[0] for w in ws), min(w.bbox[1] for w in ws + title_words), max(w.bbox[2] for w in ws),
                max(w.bbox[3] for w in ws))
        out.append((TableEl(bbox, [bbox[2]], [], [[]], [(n, [r]) for n, r in rows], caption_words=title_words,
                            text_cells=True), {id(w) for w in ws + title_words}))
        taken |= {id(w) for w in ws + title_words}
    return out

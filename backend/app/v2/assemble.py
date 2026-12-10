"""Labelled pages -> the v2 report document (v2/SPEC.md, "v2 report document").

    assemble(pieces, labelled_pages, metadata) -> document

Inputs
  pieces          each page's own pieces (app/v2/pieces.py): {page: {"width", "height", "method",
                  "pieces": [...]}} (or a list of such pages, each with "page"). A text piece is
                  {"id": "p4-t2", "text", "bbox", "size", "bold", "italic", "color", "font"} with
                  optional "words": [{"text", "bbox", ...}] (exact word boxes); an image
                  {"id": "p4-i1", "bbox", "xref", "file"}; a drawing {"id": "p4-d1", "bbox", ...}.
  labelled_pages  one per page (SPEC.md, "Labelled page"): typed blocks that reference piece ids.
  metadata        the report's metadata (company, period, currency, reporting unit, source_pdf, ...).

What it guarantees
  - Text comes from the pieces, never from the model's words. Runs keep the pieces' bold, italic
    and colour (schema_builder.Builder.emphasised_runs).
  - Every digit is a figure (tokens.tokenize): page, bbox and `method: text_layer` (or the page's
    method). A chart value the model read off the picture (`value_id: null`) is a figure with
    `method: picture`, listed by verify for a second read.
  - Sections: a new section starts where a page has its own new title. A page with no title, or
    the same title again, joins the current section; so does the content a page prints before
    its new title (it carries the previous topic on). Only consecutive pages join, in PDF order.
  - Continuations, found from structure alone: a paragraph cut mid-sentence joins the next
    page's first paragraph (with a page break marker in it); a table that goes on (same header,
    or the same column count when the page repeats no header) becomes one table with a page
    group per page; a numbered list keeps counting; notes at the top of the next page join the
    chart they follow.
  - Overlaps: numbers set on a chart belong to the chart; a label or caption set on a photo
    becomes its caption; drawn shapes in a text block are its decoration; a picture of text whose
    words are also text pieces is dropped and the text kept.
  - Every piece id is used exactly once: in a block's `ids`, a section's `heading_ids`, or the
    page's `header_footer_ids` / `decoration_ids` / `dropped` lists. verify.py checks it.

Every element that shows text carries {"runs": [...], "ids": [...]}: its runs are exactly the text
of those pieces, in order, so verify.py can trace every word back to its page.
"""

from __future__ import annotations

import copy
import re
import statistics
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.extraction.numbers import decimal_comma, decimal_mark, has_digit, try_parse_number
from app.extraction.pdf import PageData, Word
from app.extraction.schema_builder import (
    Builder,
    _bbox,
    _numbered_title_words,
    _change_kind,
    _dedupe_slugs,
    _period_from_label,
    _row_unit,
    _slug,
    canonical_unit,
    header_unit,
)
from app.extraction.tokens import all_units_mentioned, detect_unit, tokenize

SCHEMA_VERSION = "2.0"
PIPELINE_VERSION = "v2-assemble-1"

HIDDEN = ("header_footer", "decoration")
PARA_ROLES = ("paragraph", "note", "footnote", "caption", "quote", "disclaimer", "label")
NOTE_ROLES = ("note", "footnote")
PHOTO_KINDS = ("photo", "product_photo")
PICTURE_KINDS = PHOTO_KINDS + ("map_image", "qr_code")   # never a mere picture of text

_ID = re.compile(r"^p(\d+)-(t|img|i|d)(\d+)$")
_ID_KEY = re.compile(r"^(ids|.+_ids|value_id|value_id_mismatch|rows|header_rows|nodes|cells|items|tiles)$")
# a list item's own number or bullet, as its first word: "5." "(b)" "iv)" "•"
_MARK = re.compile(r"^(?:\(?(\d{1,3})[.)]|\(?([A-Za-z])[.)]|\(?([ivxlcdm]{2,6}|[IVXLCDM]{2,6})[.)]|[•●▪■◦○‣∙·►▶➢➤✓✔\-–—*])$")
_TERMINAL = ".!?…:;"
_CLOSERS = "\"”’)»]'"
PICTURE_CONFIDENCE = 0.5      # a value read off a picture: never trusted without a second read
TEXT_COVER = 0.8              # text pieces spanning this share of a picture's width and height: a picture of text
TITLE_SIZE = 0.1              # a line within this share of the titles' type size is set like them
MIN_TITLED = 3                # pages with titles needed to tell where the document sets its titles
TOP_TITLE_MIN = 0.8           # a top line taken for the title is at least this share of the labelled title's size
REPEAT_AT = 0.03              # share of the page's width and height: "a like place" for a running line
EDGE = 0.12                   # the page's margins: its outer 12% on any side (a page number at the top or foot)
PAGE_NO_LEN = 6               # a page's number, in any numbering, is a lone token at most this long
HEADER_GAP = 2.0              # two columns' headers on one line: their gap is at least this times the line's other word gaps
GROUND_SHARE = 0.5            # a picture or shape covering this share of the page is its ground, not its content
HEADING_SIZE = 1.2            # a shown line this many times the page's usual type size is a heading
OTHER_SHARE = 0.1             # a cut whose area other blocks' words and pictures fill more than this share of is not cut
GROUP_OVER = 0.25             # a group's title spans at least this share of each of two charts side by side under it
GROUP_REACH = 4               # ... its foot within this many of its type sizes over their tops
GROUP_ALIKE = 0.6             # sibling charts: each one's width and height at least this share of the group's usual
GROUP_NEAR = 3                # a chart's own area: its printed values and its pieces within this many of their lines


# a title's joining mark at a line's end: the phrase goes on ("Paperboards, Paper &", "Growth -")
_JOINING_END = re.compile(r"(?:^|\s)[&+/,(\-–—]$|[,(/]$")
_LETTER_WORD = re.compile(r"[^\W\d_][\w'’.\-]*")


def mid_phrase(text: str) -> bool:
    """A title's text stops where its phrase can't end: on a joining mark ("Paper &", "Growth –",
    "Paper,"), or, in a title written in title case (its other words capitalised, most of them),
    on a word in lower case: title case capitalises a title's last word, so a lower-case word
    there ("Announcing Strategic Acquisition of") is inside the title, never its end. A title in
    sentence case or in capitals can't be told this way and is taken as it is."""
    t = " ".join((text or "").split())
    if not t:
        return False
    if _JOINING_END.search(t):
        return True
    words = _LETTER_WORD.findall(t)
    if len(words) < 2 or not words[-1][0].islower() or t[-1] in _TERMINAL + _CLOSERS:
        return False
    before = words[:-1]
    capital = sum(1 for w in before if w[0].isupper())
    return capital > len(before) - capital and words[0][0].isupper()


# ------------------------------------------------------------------ pieces


@dataclass
class Piece:
    id: str
    page: int
    kind: str                                  # text | image | drawing
    bbox: tuple[float, float, float, float]
    text: str = ""
    words: list[Word] = field(default_factory=list)
    size: float = 0.0
    bold: bool = False
    data: dict = field(default_factory=dict)

    @property
    def is_text(self) -> bool:
        return self.kind == "text"

    @property
    def center(self) -> tuple[float, float]:
        return ((self.bbox[0] + self.bbox[2]) / 2, (self.bbox[1] + self.bbox[3]) / 2)


def colour_int(c: Any) -> int:
    """0xRRGGBB from an int, "#rrggbb", or an (r, g, b) of 0..1 or 0..255."""
    if c is None:
        return 0
    if isinstance(c, bool):
        return 0
    if isinstance(c, int):
        return c
    if isinstance(c, str) and re.fullmatch(r"#?[0-9a-fA-F]{6}", c):
        return int(c.lstrip("#"), 16)
    if isinstance(c, (list, tuple)) and len(c) >= 3:
        vals = [float(v) for v in c[:3]]
        if all(v <= 1.0 for v in vals):
            vals = [v * 255 for v in vals]
        r, g, b = (max(0, min(255, round(v))) for v in vals)
        return (r << 16) | (g << 8) | b
    return 0


def _piece_kind(pid: str, d: dict) -> str:
    k = str(d.get("kind") or d.get("type") or "").lower()
    if k in ("text", "line", "text_line"):
        return "text"
    if k in ("image", "img", "picture"):
        return "image"
    if k in ("drawing", "shape", "vector", "path"):
        return "drawing"
    m = _ID.match(pid)
    return {"t": "text", "i": "image", "img": "image", "d": "drawing"}.get(m.group(2) if m else "", "drawing")


def _words(d: dict, bbox: tuple, size: float, bold: bool, italic: bool, color: int, font: str) -> list[Word]:
    """The piece's words with their boxes: its own word list when it carries one that spells its
    text, else its text cut at the spaces, each word a share of the line's box by its letters."""
    text = d.get("text") or ""
    given = d.get("words") or []
    if given and all(isinstance(w, Word) or (isinstance(w, dict) and _box4(w.get("bbox")) and w.get("text")) for w in given):
        out: list[Word] = []
        for w in given:
            if isinstance(w, Word):
                out.append(w)
                continue
            b = bool(w.get("bold", bold))
            i = bool(w.get("italic", italic))
            c = colour_int(w.get("color", w.get("colour", color)))
            sup = w.get("sup") or ()
            out.append(Word(str(w["text"]), _box4(w["bbox"]), conf=float(w.get("conf", 1.0)),
                            size=float(w.get("size") or size), bold=b, font=str(w.get("font") or font),
                            style=(b, i, c), sup=tuple(sup) if sup else (), sub=bool(w.get("sub"))))
        if not text or squash("".join(w.text for w in out)) == squash(text):
            return out
    x0, y0, x1, y1 = bbox
    cw = (x1 - x0) / max(len(text), 1)
    return [Word(m.group(), (x0 + m.start() * cw, y0, x0 + m.end() * cw, y1), size=size, bold=bold, font=font,
                 style=(bold, italic, color)) for m in re.finditer(r"\S+", text)]


def _box4(b: Any) -> tuple[float, float, float, float] | None:
    """A box as four floats, or None."""
    try:
        x0, y0, x1, y1 = (float(v) for v in b)
        return (x0, y0, x1, y1)
    except (TypeError, ValueError):
        return None


def normalise_pieces(pieces: Any) -> dict[int, dict]:
    """{page: {"width", "height", "method", "order": [ids], "pieces": {id: Piece}}}."""
    if isinstance(pieces, dict) and "pages" in pieces:
        pieces = pieces["pages"]
    items = list(pieces.items()) if isinstance(pieces, dict) else [(None, p) for p in pieces]
    out: dict[int, dict] = {}
    for key, pg in items:
        if isinstance(pg, list):
            pg = {"pieces": pg}
        plist = list(pg.get("pieces") or [])
        if not plist:
            for k in ("texts", "text", "lines", "images", "drawings"):
                plist += list(pg.get(k) or [])
        n = pg.get("page") or key
        if n is None and plist:
            m = _ID.match(str(plist[0].get("id") or ""))
            n = m.group(1) if m else None
        if n is None or not str(n).strip().isdigit():
            continue                                       # (no page to put it on)
        n = int(n)
        page = {"width": float(pg.get("width") or 0), "height": float(pg.get("height") or 0),
                "method": pg.get("method") if pg.get("method") in ("text_layer", "ocr") else "text_layer",
                "order": [], "pieces": {}}
        for d in plist:
            if not isinstance(d, dict) or not d.get("id"):
                continue
            pid = str(d["id"])
            kind = _piece_kind(pid, d)
            bbox = _box4(d.get("bbox")) or (0.0, 0.0, 0.0, 0.0)
            size = float(d.get("size") or 0)
            bold = bool(d.get("bold"))
            p = Piece(pid, n, kind, bbox, data=d, size=size, bold=bold)  # type: ignore[arg-type]
            if kind == "text":
                p.text = str(d.get("text") or "")
                p.words = _words(d, bbox, size, bold, bool(d.get("italic")),
                                 colour_int(d.get("color", d.get("colour"))), str(d.get("font") or ""))
            page["pieces"][pid] = p
            page["order"].append(pid)
        out[n] = page
    return out


# ------------------------------------------------------------------ small helpers


def squash(s: str) -> str:
    """Text without its spaces: how verify compares the web text with the pieces'."""
    return re.sub(r"\s+", "", s or "")


def collapse(s: str) -> str:
    return " ".join((s or "").split())


def norm_title(s: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", s or "").lower()))


def same_title(a: str, b: str) -> bool:
    """The same title again: equal letters and digits, or one of them with a trailing note of its
    own ("… (contd.)", "… [continued]", "… Contd."): one word ending in a full stop, or a bracket."""
    if not norm_title(a) or not norm_title(b):
        return False
    if norm_title(a) == norm_title(b):
        return True
    wa, wb = collapse(a).split(), collapse(b).split()
    short, long = sorted((wa, wb), key=len)
    if [norm_title(w) for w in long[:len(short)]] != [norm_title(w) for w in short]:
        return False
    extra = " ".join(long[len(short):])
    return bool(re.fullmatch(r"[-–—:,]?\s*(\([^()]*\)|\[[^\[\]]*\]|[^\s()\[\]]+\.)", extra))


def union(boxes: list) -> tuple[float, float, float, float] | None:
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def inside(pt: tuple[float, float], box, pad: float = 2.0) -> bool:
    return bool(box) and box[0] - pad <= pt[0] <= box[2] + pad and box[1] - pad <= pt[1] <= box[3] + pad


def block_ids(b: Any) -> list[str]:
    """Every piece id a labelled block references, in order, once each (its `ids`, `title_ids`,
    `caption_ids`, table cells, list items, diagram nodes, tile ids, chart points' `value_id`)."""
    out: list[str] = []

    def walk(x: Any, take: bool) -> None:
        if isinstance(x, str):
            if take:
                out.append(x)
        elif isinstance(x, (list, tuple)):
            for y in x:
                walk(y, take)
        elif isinstance(x, dict):
            for k, v in x.items():
                key = bool(_ID_KEY.match(str(k)))
                if take and not key and not isinstance(v, (list, dict)):
                    continue
                walk(v, take or key)
    walk(b, False)
    return [i for i in dict.fromkeys(out) if re.match(r"^p\d+-", i)]


def _ids_of(x: Any) -> list[str]:
    """A cell's / node's / item's ids: a list of ids, one id, or a dict with "ids"."""
    if x is None:
        return []
    if isinstance(x, str):
        return [x]
    if isinstance(x, dict):
        return block_ids(x)
    if isinstance(x, (list, tuple)):
        return [i for y in x for i in _ids_of(y)]
    return []


def _numeric(text: str) -> bool:
    """A line that is mostly a number ("₹1,234 Cr", "+16%"): digits, and few letters."""
    chars = [c for c in text if not c.isspace()]
    letters = sum(1 for c in chars if c.isalpha())
    return has_digit(text) and letters <= 0.4 * len(chars)


def _mark_value(word: str) -> int | None:
    m = _MARK.match(word or "")
    if not m:
        return None
    if m.group(1):
        return int(m.group(1))
    if m.group(2):
        return ord(m.group(2).lower()) - 96
    if m.group(3):
        vals = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
        s = m.group(3).lower()
        total = 0
        for k, ch in enumerate(s):
            v = vals[ch]
            total += -v if k + 1 < len(s) and vals[s[k + 1]] > v else v
        return total
    return None


def same_value(value: str, raw: str) -> bool:
    """A chart value as the model gives it is the figure printed: the same characters, or the
    same number ("3.5" for a label printed "3.5%", "-5" for "(5)")."""
    value, raw = (value or "").strip(), (raw or "").strip()
    if not value or not raw:
        return False
    if squash(value) == squash(raw):
        return True
    a, b = try_parse_number(value), try_parse_number(raw)
    return a is not None and b is not None and a.value_str == b.value_str and a.negative == b.negative


def prints_value(words: list[Word], text: str, value: str) -> bool:
    """The piece prints this value: its whole text, or one of its figures."""
    if same_value(value, text):
        return True
    return any(r.token is not None and same_value(value, r.token.raw) for r in tokenize(words).runs)


def as_int(v: Any, default: int) -> int:
    """A label's number (a heading level, a list's start, a colspan) as an int, whatever the label
    wrote: 2, "2", "h2", 2.0; else the default."""
    if isinstance(v, bool):
        return default
    if isinstance(v, (int, float)):
        return int(v)
    m = re.search(r"-?\d+", str(v or ""))
    return int(m.group()) if m else default


def core_words(text: str) -> list[str]:
    """A line's words, its bracketed notes left aside ("9. Investments (at fair value) (Contd.)" ->
    9, investments)."""
    prev = None
    while prev != text:
        prev, text = text, re.sub(r"\([^()]*\)|\[[^\[\]]*\]", " ", text or "")
    return norm_title(text).split()


def _head_words(texts) -> Counter:
    """A table header's words (letters and digits, lower case), counted."""
    return Counter(w for t in texts for w in norm_title(t).split())


def _running_key(text: str) -> str:
    return re.sub(r"\d+", "#", " ".join((text or "").lower().split()))


class RunningLines:
    """Which text pieces are running lines — the only text that may be shown nowhere. A running
    line lies outside its page's content area (above, below or beside all the page's other shown
    text) and repeats: the same words (digits aside) at a like place on another page (or its mirror
    on a facing page), or in the margins of this page and of another (a footer turned with a
    landscape page), the line there outside that page's content area too; or it is a page's number:
    a bare number at the page's top or bottom edge, or a lone short token in the margin where other
    pages print a lone short token of their own at a like place or its mirror ("xiv", "xv"); or, in a
    document of one page (nothing can repeat there), a line of words the labels hid set in its top
    or foot margin outside its content area. A
    repeated line inside the content area (a chart's note printed again next to a like chart) is
    shown. `hidden`: per page, the pieces labelled to be shown nowhere (they make no content area);
    without it the content area isn't known and isn't asked."""

    def __init__(self, pages: dict[int, dict], hidden: dict[int, set[str]] | None = None):
        self.size = {n: (pg.get("width") or 0, pg.get("height") or 0) for n, pg in pages.items()}
        self.hidden = hidden
        self.where: dict[str, list[tuple[int, float, float, "Piece"]]] = {}
        self.tokens: list[tuple[int, float, float, "Piece"]] = []      # lone short tokens in a page's margin
        self.shown: dict[int, list["Piece"]] | None = None if hidden is None else {}
        for n, pg in pages.items():
            w, h = self.size[n]
            if not w or not h:
                continue
            for pid in pg["order"]:
                q = pg["pieces"][pid]
                if q.is_text and q.text.strip():
                    self.where.setdefault(_running_key(q.text), []).append((n, q.center[0] / w, q.center[1] / h, q))
                    if self._token(q, w, h):
                        self.tokens.append((n, q.center[0] / w, q.center[1] / h, q))
                # (the content area: the shown blocks' words and their graphics — a chart's panel, a
                # photo — but not a picture or shape that is the page's whole ground)
                if self.shown is not None and pid not in hidden.get(n, ()) and (q.text.strip() if q.is_text else True) \
                        and (q.is_text or (q.bbox[2] - q.bbox[0]) * (q.bbox[3] - q.bbox[1]) < GROUND_SHARE * w * h):
                    self.shown.setdefault(n, []).append(q)

    @staticmethod
    def _token(q: "Piece", w: float, h: float) -> bool:
        t = q.text.strip()
        cx, cy = q.center[0] / w, q.center[1] / h
        return len(t) <= PAGE_NO_LEN and not any(ch.isspace() for ch in t) and min(cx, 1 - cx, cy, 1 - cy) <= EDGE

    def outside(self, q: "Piece") -> bool:
        """The line lies above, below or beside all its page's other shown content (words and the
        shown blocks' graphics)."""
        if self.shown is None:
            return True
        # (a shape or picture right behind the line and holding no other shown words — the band or
        # pill a running label is printed on — goes with the line, not with the page's content; a
        # chart's panel, holding the chart's words too, stays content)
        page = self.shown.get(q.page, ())
        words = [o for o in page if o.is_text and o.id != q.id]

        def backdrop(o) -> bool:
            return not o.is_text and inside(q.center, o.bbox, 0.0) and not any(inside(w.center, o.bbox, 0.0) for w in words)
        others = [o.bbox for o in page if o.id != q.id and not backdrop(o)]
        if not others:
            return True
        b, t = q.bbox, 0.5
        return b[3] <= min(o[1] for o in others) + t or b[1] >= max(o[3] for o in others) - t \
            or b[2] <= min(o[0] for o in others) + t or b[0] >= max(o[2] for o in others) - t

    def running(self, q: "Piece") -> bool:
        w, h = self.size.get(q.page, (0, 0))
        if not w or not h or not q.text.strip():
            return not q.text.strip()
        cx, cy = q.center[0] / w, q.center[1] / h
        if re.fullmatch(r"\d{1,4}", re.sub(r"[\W_]+", "", q.text)) and (cy <= EDGE or cy >= 1 - EDGE):
            return True
        # (a document of one page: no other page can repeat a line, so a line of words the labels
        # call page furniture, set in the page's top or foot margin outside its content area, is
        # one; a lone short token still needs a like one on another page)
        if len(self.size) == 1 and self.hidden is not None and q.id in self.hidden.get(q.page, ()) \
                and (cy <= EDGE or cy >= 1 - EDGE) and not self._token(q, w, h) and self.outside(q):
            return True

        def margin(x: float, y: float) -> bool:
            return min(x, 1 - x, y, 1 - y) <= EDGE

        def like(x: float, y: float) -> bool:
            return abs(cy - y) <= REPEAT_AT and (abs(cx - x) <= REPEAT_AT or abs(1 - cx - x) <= REPEAT_AT)
        # (the same words at a like place on several other pages — a running header or a section's
        # label on every page — are a running line wherever the page's content reaches; a line
        # printed again on just one other page must lie outside the content on both)
        if len({m for m, x, y, _ in self.where.get(_running_key(q.text), []) if m != q.page and like(x, y)}) >= 2:
            return True
        if not self.outside(q):
            return False
        if any(m != q.page and (like(x, y) or (margin(cx, cy) and margin(x, y))) and self.outside(o)
               for m, x, y, o in self.where.get(_running_key(q.text), [])):
            return True
        return self._token(q, w, h) and any(m != q.page and like(x, y) and self.outside(o) for m, x, y, o in self.tokens)


def frames_in(ids: list[str], page_pieces: dict) -> set[str]:
    """Among a block's ids, its drawn shapes and pictures that frame other blocks' words (a panel's
    border round a list and a chart): never part of its own area."""
    mine = set(ids)
    others = [p for p in page_pieces.values() if p.is_text and p.id not in mine]
    return {i for i in ids if i in page_pieces and not page_pieces[i].is_text
            and any(inside(o.center, page_pieces[i].bbox, 0.0) for o in others)}


def chart_graphic(ids: list[str], page_pieces: dict, titles: list = ()) -> tuple | None:
    """A chart's graphic on its page: its pictures (else its drawn shapes), leaving out frames round
    other blocks' words and anything set behind a chart's title (a band or panel under the title)."""
    fr = frames_in(ids, page_pieces)
    marks = [((t[0] + t[2]) / 2, (t[1] + t[3]) / 2) for t in titles]
    own = [page_pieces[i] for i in ids if i in page_pieces and not page_pieces[i].is_text and i not in fr
           and not any(inside(m, page_pieces[i].bbox, 0.0) for m in marks)]
    pics = [p.bbox for p in own if p.kind == "image"]
    return union(pics or [p.bbox for p in own])


def title_over(t: tuple, size: float, g: tuple, others: list) -> float | None:
    """How far a title sits above a graphic, when it is the graphic's title: its foot close over the
    graphic's top (half a type size into it at most, four type sizes above at most), across at least
    half the narrower of the two, and no other graphic between them. None otherwise."""
    size = size or (t[3] - t[1]) or 1.0
    gap = g[1] - t[3]
    if gap < -0.5 * size or gap > 4 * size:
        return None
    if min(t[2], g[2]) - max(t[0], g[0]) < 0.5 * min(t[2] - t[0], g[2] - g[0]):
        return None
    for o in others:
        if o == g:
            continue
        if o[1] >= t[3] - 0.5 * size and o[3] <= g[1] + 0.5 * size \
                and min(o[2], g[2]) - max(o[0], g[0]) > 0 and min(o[2], t[2]) - max(o[0], t[0]) > 0:
            return None
    return max(gap, 0.0)


def chart_body(b: dict, pp: dict, leave=frozenset()) -> tuple | None:
    """A chart's own area on its page, to tell it from its siblings: where its printed values stand
    and its pieces lying within GROUP_NEAR of their lines of them (its bars, its own title, its
    labels), never a far word or a shape a label gave it from elsewhere on the page. A chart with
    fewer than two values printed: its graphic (chart_graphic). `leave`: pieces not counted."""
    ids = [i for i in block_ids(b) if i in pp and i not in leave]
    vals = []
    for pt in b.get("points") or []:
        v = pp.get(str(pt.get("value_id") or "")) if isinstance(pt, dict) else None
        if v is not None and v.is_text and v.id not in leave and v not in vals:
            vals.append(v)
    if len(vals) < 2:
        return chart_graphic(ids, pp)
    core = union([v.bbox for v in vals])
    m = GROUP_NEAR * statistics.median(v.bbox[3] - v.bbox[1] for v in vals)
    reach = (core[0] - m, core[1] - m, core[2] + m, core[3] + m)
    near = [pp[i].bbox for i in ids if reach[0] <= pp[i].bbox[0] and pp[i].bbox[2] <= reach[2]
            and reach[1] <= pp[i].bbox[1] and pp[i].bbox[3] <= reach[3]]
    return union([core] + near)


def _across(a: tuple, b: tuple) -> float:
    """How far two boxes overlap left to right (negative: the gap between them)."""
    return min(a[2], b[2]) - max(a[0], b[0])


def _down(a: tuple, b: tuple) -> float:
    """How far two boxes overlap top to bottom (negative: the gap between them)."""
    return min(a[3], b[3]) - max(a[1], b[1])


def _alike(a: tuple, b: tuple) -> bool:
    """Two charts' areas of a size: each one's width and height at least GROUP_ALIKE of the other's."""
    wa, ha, wb, hb = a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1]
    return min(wa, wb) >= GROUP_ALIKE * max(wa, wb) and min(ha, hb) >= GROUP_ALIKE * max(ha, hb)


def _in_lines(ps: list) -> list:
    """Pieces in reading order: line by line (sharing half the smaller height), left to right."""
    lines: list[list] = []
    for p in sorted(ps, key=lambda p: (p.bbox[1], p.bbox[0])):
        ln = next((ln for ln in lines if _down(ln[0].bbox, p.bbox) >= 0.5 * min(ln[0].bbox[3] - ln[0].bbox[1],
                                                                                 p.bbox[3] - p.bbox[1])), None)
        if ln is None:
            lines.append([p])
        else:
            ln.append(p)
    return [p for ln in lines for p in sorted(ln, key=lambda p: p.bbox[0])]


def title_within(t: tuple, g: tuple, slack: float = 1.0) -> bool:
    """A title printed inside its chart's own graphic (a picture whose top band carries the chart's
    name): it is on its graphic, as a title set over it is."""
    return g[0] - slack <= t[0] and t[2] <= g[2] + slack and g[1] - slack <= t[1] and t[3] <= g[3] + slack


def _cut_mid_sentence(text: str) -> bool:
    t = text.rstrip()
    if not t:
        return False
    if t[-1] in _TERMINAL:
        return False
    if t[-1] in _CLOSERS and len(t) > 1 and t[-2] in _TERMINAL:
        return False
    return True


# ------------------------------------------------------------------ the assembler


@dataclass
class _Plan:
    n: int
    model_title: str
    title_ids: list[str]
    title_text: str
    role: str
    content: list[dict]
    hidden: list[dict]
    title_at: int | None
    problems: dict
    moves: list[str]
    title_source: str = "model"
    model_title_ids: list[str] = field(default_factory=list)
    picture: str = ""                              # why the page was read from its picture, if it was
    joined_ids: list[str] = field(default_factory=list)   # title lines set otherwise, joined so it isn't cut mid-phrase


@dataclass
class _Sec:
    id: str
    title_plan: _Plan | None
    titles: list[str]
    parts: list[tuple[_Plan, list[dict], str]] = field(default_factory=list)


class Assembler:
    def __init__(self, pieces: Any, labelled_pages: list[dict], metadata: dict | None):
        self.pages = normalise_pieces(pieces)
        self.labels = {as_int(lp.get("page"), 0): lp for lp in labelled_pages or []
                       if isinstance(lp, dict) and as_int(lp.get("page"), 0) > 0}
        for n in self.labels:
            self.pages.setdefault(n, {"width": 0.0, "height": 0.0, "method": "text_layer", "order": [], "pieces": {}})
        self.pieces: dict[str, Piece] = {pid: p for pg in self.pages.values() for pid, p in pg["pieces"].items()}
        meta = copy.deepcopy(dict(metadata or {}))
        meta.setdefault("reporting_unit", "")
        meta.setdefault("currency", None)
        meta["reporting_unit_canonical"] = meta.get("reporting_unit_canonical") or canonical_unit(meta["reporting_unit"] or "")
        self.meta = meta
        pdata = [PageData(n, pg["width"], pg["height"], pg["method"],
                          [w for pid in pg["order"] for w in pg["pieces"][pid].words], "v2 pieces")
                 for n, pg in sorted(self.pages.items())]
        self.b = Builder(meta, pdata)
        self.used: dict[str, str] = {}             # piece id -> where it went
        self.reserved: set[str] = set()            # title pieces, taken for a heading
        self.piece_figs: dict[str, list[str]] = {}
        self.page_info: dict[int, dict] = {}
        self._bn = 0
        self._pending_lead: dict[int, list[dict]] = {}   # a page's top that was to carry on, but didn't join
        self._hidden_ids: dict[int, set[str]] = {}       # pieces shown nowhere (header_footer, decoration), per page
        self._lead_placed: set[int] = set()
        self.title_band = self._title_band()
        self.running = RunningLines(self.pages, {n: {i for b in lp.get("blocks") or [] if isinstance(b, dict)
                                                     and b.get("type") in HIDDEN for i in block_ids(b)}
                                                 for n, lp in self.labels.items()})

    def _title_band(self) -> dict | None:
        """Where and how the document sets its pages' titles: the band (from the top, in points)
        most of the labelled titles sit in, their type size and weight. None when too few pages
        have titles, or they sit nowhere in particular."""
        rows = []
        for n, lp in self.labels.items():
            first = next((self.pieces[i] for i in _ids_of(lp.get("title_ids"))
                          if i in self.pieces and self.pieces[i].page == n and self.pieces[i].is_text), None)
            if first is not None:
                rows.append((first.bbox[1], first.size or (first.bbox[3] - first.bbox[1]), first.bold))
        if len(rows) < MIN_TITLED:
            return None
        top = statistics.median(r[0] for r in rows)
        size = statistics.median(r[1] for r in rows)
        band = [r for r in rows if abs(r[0] - top) <= size]
        if 2 * len(band) < len(rows):
            return None
        size = statistics.median(r[1] for r in band)
        bold = 2 * sum(1 for r in band if r[2]) > len(band)
        return {"lo": top - size, "hi": top + size, "size": size, "bold": bold}

    def _alike(self, title_ids: list[str]) -> list[str]:
        """A title is the pieces set like its first one (type size within TITLE_SIZE, the same
        weight): a line set apart from it — a tagline beside a slide's title — is a heading of its
        own, kept in its block. A title is never cut mid-phrase, though: while the lines kept stop
        where the phrase can't end (mid_phrase: "Announcing Strategic Acquisition of"), the next
        line of the title as read is the title's too, however it is set ("Mother Sparsh Baby Care
        Pvt. Ltd." in another type under it)."""
        self._joined = []
        if len(title_ids) < 2:
            return title_ids
        first = self.pieces[title_ids[0]]
        size = first.size or (first.bbox[3] - first.bbox[1])
        kept = [i for i in title_ids
                if abs((self.pieces[i].size or (self.pieces[i].bbox[3] - self.pieces[i].bbox[1])) - size) <= TITLE_SIZE * size
                and self.pieces[i].bold == first.bold]
        alike = set(kept)
        for k, i in enumerate(title_ids):
            if i in kept or title_ids[k - 1] not in kept:
                continue
            upto = [j for j in title_ids[:k] if j in kept]
            if mid_phrase(" ".join(self.pieces[j].text for j in upto)):
                kept = [j for j in title_ids if j in kept or j == i]
        self._joined = [i for i in kept if i not in alike]
        return kept

    def _top_title(self, n: int, title_ids: list[str]) -> list[str]:
        """The page's title as the document sets its titles: when the labelled title sits outside
        the titles' band and a line above it, in the band, is set like the titles (their size and
        weight) and is about as prominent as the labelled one (TOP_TITLE_MIN of its size: a small
        running label or a diagram's column names above a large headline are not its title), that
        line is the title; the labelled one is a subheading under it."""
        band = self.title_band
        if band is None or not title_ids:
            return title_ids
        first = self.pieces[title_ids[0]]
        if band["lo"] <= first.bbox[1] <= band["hi"]:
            return title_ids
        like = [p for pid in self.pages[n]["order"] if (p := self.pieces[pid]).is_text and pid not in title_ids
                and band["lo"] <= p.bbox[1] <= band["hi"] and p.bbox[3] <= first.bbox[1]
                and abs((p.size or 0) - band["size"]) <= TITLE_SIZE * band["size"] and p.bold == band["bold"]
                and (p.size or 0) >= TOP_TITLE_MIN * (first.size or 0)]
        if not like:
            return title_ids
        like.sort(key=lambda p: (p.bbox[1], p.bbox[0]))
        line = [p for p in like if p.bbox[1] < like[0].bbox[3]]          # the first such line
        return [p.id for p in line]

    # -------------------------------------------------------------- taking pieces

    def take(self, pid: str, page: int, where: str) -> Piece | None:
        p = self.pieces.get(pid)
        if p is None or p.page != page or pid in self.used:
            return None
        self.used[pid] = where
        return p

    def take_all(self, ids: list[str], page: int, where: str) -> tuple[list[Piece], list[Piece]]:
        texts, others = [], []
        for pid in ids:
            p = self.take(pid, page, where)
            if p is None:
                continue
            (texts if p.is_text else others).append(p)
        return texts, others

    def element(self, ids: list[str], page: int, sec_id: str, where: str, *, role: str = "text",
                emphasis: bool = True, tok: dict | None = None, **kw) -> tuple[dict | None, list[Piece]]:
        """{"runs", "ids"} from the text pieces among `ids` still free, plus the other pieces taken."""
        texts, others = self.take_all(ids, page, where)
        if not texts:
            return None, others
        return self.runs_of(texts, page, sec_id, role=role, emphasis=emphasis, tok=tok, **kw), others

    def runs_of(self, texts: list[Piece], page: int, sec_id: str, *, role: str = "text", emphasis: bool = True,
                tok: dict | None = None, **kw) -> dict:
        words = [w for p in texts for w in p.words]
        before = set(self.b.figures)
        runs = self.b.emphasised_runs(words, page, tok=tok, emphasis=emphasis, section_id=sec_id, role=role, **kw) \
            if words else []
        for fid in self.b.figures.keys() - before:
            box = self.b.figures[fid]["source"]["bbox"]
            c = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
            owner = next((p for p in texts if inside(c, p.bbox, 1.0)), texts[0])
            self.piece_figs.setdefault(owner.id, []).append(fid)
        return {"runs": runs, "ids": [p.id for p in texts]}

    def model_runs(self, text: str, page: int, sec_id: str, bbox, *, role: str, header: bool = False, cell: bool = False,
                   **kw) -> list[dict]:
        """Runs of a string the model read off the picture (a chart's value or label printed only
        in the picture): its figures are marked `method: picture` for a second read."""
        box = tuple(bbox or (0, 0, 0, 0))
        words = [Word(m.group(), box) for m in re.finditer(r"\S+", str(text or ""))]  # type: ignore[arg-type]
        if not words:
            return []
        runs = self.b.runs(tokenize(words, header=header, table_cell=cell), page, section_id=sec_id, role=role, **kw)
        for r in runs:
            if "f" in r:
                f = self.b.figures[r["f"]]
                f["method"] = "picture"
                f["confidence"] = PICTURE_CONFIDENCE
                f["review"] = {"reason": "read_from_picture"}
        return runs

    def _bid(self, sec_id: str) -> str:
        self._bn += 1
        return f"{sec_id}b{self._bn}"

    @staticmethod
    def _image_ref(p: Piece) -> dict:
        d = p.data
        return {"id": p.id, "file": d.get("file") or d.get("path") or d.get("key") or d.get("name"), "xref": d.get("xref"),
                "bbox": _bbox(p.bbox)}

    def _texts_of(self, ids: list[str], page: int) -> list[Piece]:
        return [self.pieces[i] for i in ids if i in self.pieces and self.pieces[i].page == page and self.pieces[i].is_text]

    def _text(self, ids: list[str], page: int) -> str:
        return " ".join(p.text for p in self._texts_of(ids, page))

    # -------------------------------------------------------------- planning pages

    def _plan(self, n: int) -> _Plan:
        pg = self.pages[n]
        lp = self.labels.get(n) or {"page": n, "blocks": []}
        blocks = [copy.deepcopy(b) for b in lp.get("blocks") or [] if isinstance(b, dict)]
        page_ids = set(pg["order"])
        counts: Counter[str] = Counter()
        for b in blocks:
            counts.update(block_ids(b))
        problems = {"doubled": sorted(i for i, k in counts.items() if k > 1),
                    "unknown": sorted(i for i in counts if i not in page_ids),
                    "missing": [i for i in pg["order"] if i not in counts],
                    "unlabelled_page": n not in self.labels}
        moves: list[str] = []
        if not lp.get("read_from_picture"):
            blocks = self._unhide(n, blocks, moves)
        problems["chart_pairing"] = self._pair_charts(n, blocks, moves)
        if self._group_charts(n, blocks, moves, set(_ids_of(lp.get("title_ids")))):
            problems["chart_pairing"] = self._pair_charts(n, blocks, moves)     # (each chart's own title, again)
        self._chart_numbers(n, blocks, moves)
        self._photo_text(n, blocks, moves)
        title_ids = [i for i in dict.fromkeys(_ids_of(lp.get("title_ids")))
                     if i in page_ids and self.pieces[i].is_text]
        model_title = collapse(str(lp.get("page_title") or ""))
        if not title_ids and model_title:
            for b in blocks:
                if b.get("type") == "heading" and collapse(self._text(block_ids(b), n)) == model_title:
                    title_ids = [p.id for p in self._texts_of(block_ids(b), n)]
                    break
        model_ids = list(title_ids)
        title_ids = self._alike(title_ids)
        joined = list(self._joined)
        title_ids = self._top_title(n, title_ids)
        # a page read from its picture (no usable text layer): its title and blocks are the model's
        # reading, shown and flagged as such
        picture = bool(lp.get("read_from_picture")) or any(b.get("source") == "picture" for b in blocks)
        if picture and not title_ids and model_title:
            head = next((b for b in blocks if b.get("source") == "picture" and b.get("type") == "heading"
                         and collapse(str(b.get("text") or "")) == model_title), None)
            if head is not None:
                blocks.remove(head)                      # (it is the section's heading)
        missing_text = [i for i in problems["missing"] if self.pieces[i].is_text]
        missing_other = [i for i in problems["missing"] if not self.pieces[i].is_text]
        if missing_text:
            blocks.append({"type": "paragraph", "role": "unlabelled", "ids": missing_text})
        if missing_other:
            blocks.append({"type": "decoration", "ids": missing_other, "unlabelled": True})
        content = [b for b in blocks if b.get("type") not in HIDDEN]
        hidden = [b for b in blocks if b.get("type") in HIDDEN]
        self._hidden_ids[n] = {i for b in hidden for i in block_ids(b)}
        tset = set(title_ids)
        title_at = next((k for k, b in enumerate(content) if tset & set(block_ids(b))), None) if tset else None
        if picture and not title_ids and model_title:
            return _Plan(n, model_title, [], model_title, str(lp.get("page_role") or "content"), content, hidden, None,
                         problems, moves, "picture", [], str(lp.get("read_from_picture") or "read from its picture"))
        return _Plan(n, model_title, title_ids, " ".join(self.pieces[i].text for i in title_ids),
                     str(lp.get("page_role") or "content"), content, hidden, title_at, problems, moves,
                     "model" if title_ids == model_ids else
                     "trimmed" if set(title_ids) < set(model_ids) else "top_line", model_ids,
                     str(lp.get("read_from_picture") or "") if picture else "",
                     joined_ids=[i for i in joined if i in title_ids])

    def _unhide(self, n: int, blocks: list[dict], moves: list[str]) -> list[dict]:
        """Text labelled header_footer or decoration is shown nowhere only when it is a running line
        (RunningLines). Any other text there is shown at its own place among the page's blocks: as a
        footnote when it sits under the page's content in its foot (the bottom quarter), else as a
        heading or a paragraph by its size."""
        hidden_ids = {i for b in blocks if b.get("type") in HIDDEN for i in block_ids(b)}
        content = [self.pieces[i] for b in blocks if b.get("type") not in HIDDEN for i in block_ids(b)
                   if i in self.pieces and self.pieces[i].page == n and self.pieces[i].is_text and i not in hidden_ids]
        bottom = max((p.bbox[3] for p in content), default=0.0)
        sizes = sorted(p.size for p in self.pages[n]["pieces"].values() if p.is_text and p.size)
        usual = sizes[len(sizes) // 2] if sizes else 0.0
        out = []
        for b in blocks:
            if b.get("type") not in HIDDEN or b.get("source") == "picture":
                out.append(b)
                continue
            ids = block_ids(b)
            shown = [i for i in ids if i in self.pieces and self.pieces[i].page == n and self.pieces[i].is_text
                     and not self.running.running(self.pieces[i])]
            if not shown:
                out.append(b)
                continue
            ps = [self.pieces[i] for i in shown]
            height = self.pages[n]["height"] or 0.0
            if content and min(p.bbox[1] for p in ps) >= bottom - 1 and height \
                    and min(p.center[1] for p in ps) >= (1 - 2 * EDGE) * height:
                kind: dict = {"type": "footnote"}           # (under the content, in the page's foot)
            elif usual and max(p.size for p in ps) >= HEADING_SIZE * usual:
                kind = {"type": "heading", "level": 3}
            else:
                kind = {"type": "paragraph"}
            out.append({**kind, "ids": shown, "unhidden": b.get("type")})
            rest = [i for i in ids if i not in shown]
            if rest:
                out.append({**b, "ids": rest})
            moves.append(f"{', '.join(shown)}: labelled {b.get('type')} but no running line: shown as {kind['type']}")
        return out

    def _safe_plan(self, n: int) -> _Plan:
        """The page's plan; a page whose labels can't be read at all is planned as unlabelled (all its
        words kept, in the PDF's order), and flagged."""
        try:
            return self._plan(n)
        except Exception as e:  # noqa: BLE001
            lp = self.labels.pop(n, None)
            plan = self._plan(n)
            plan.problems["label_error"] = f"{type(e).__name__}: {str(e)[:160]}"
            if lp is not None:
                self.labels[n] = lp
            return plan

    def _frames(self, ids: list[str], n: int) -> set[str]:
        return frames_in(ids, self.pages[n]["pieces"])

    def _pair_charts(self, n: int, blocks: list[dict], moves: list[str]) -> list[str]:
        """Each chart's title over its own graphic, by the page's geometry (labels can pair them
        wrong): a drawn shape lying in another chart's picture goes to that chart; every chart title
        (and a "chart" holding only words) goes to the graphic directly under it (title_over), when
        that is one graphic and no other title claims it; the chart's data stays with its graphic.
        Returns what can't be paired for sure (verify fails it)."""
        pp = self.pages[n]["pieces"]
        charts = [b for b in blocks if b.get("type") == "chart" and b.get("source") != "picture"]
        if not charts:
            return []
        for b in charts:
            b["ids"] = list(b.get("ids") or [])
            b["title_ids"] = _ids_of(b.get("title_ids"))
        heads = [union([pp[i].bbox for i in b["title_ids"] if i in pp and pp[i].is_text]) for b in charts]
        heads = [h for h in heads if h]
        # a shape drawn inside another chart's picture (a highlight box) is that chart's
        area = {id(b): chart_graphic([i for i in block_ids(b) if i in pp and pp[i].kind == "image"], pp, heads) for b in charts}
        for b in charts:
            for i in [i for i in b["ids"] if i in pp and pp[i].kind == "drawing"]:
                if area[id(b)] and inside(pp[i].center, area[id(b)], 0.0):
                    continue
                host = next((c for c in charts if c is not b and area[id(c)] and inside(pp[i].center, area[id(c)], 0.0)), None)
                if host is not None:
                    b["ids"].remove(i)
                    host["ids"].append(i)
                    moves.append(f"{i}: a shape inside another chart's picture, moved into that chart")
        graphic = {id(b): chart_graphic(block_ids(b), pp, heads) for b in charts}
        boxes = [g for g in graphic.values() if g]
        titles = []
        for b in charts:
            tids = [i for i in b["title_ids"] if i in pp and pp[i].is_text]
            if not tids and not graphic[id(b)]:
                tids = [i for i in block_ids(b) if i in pp and pp[i].is_text]      # (a chart of words only: a title)
            if tids:
                ps = [pp[i] for i in tids]
                titles.append((b, tids, union([p.bbox for p in ps]), max(p.size or (p.bbox[3] - p.bbox[1]) for p in ps)))
        problems: list[str] = []
        match: list[tuple] = []
        for b, tids, box, size in titles:
            cands = sorted((gap, k) for k, c in enumerate(charts) if graphic[id(c)]
                           and (gap := title_over(box, size, graphic[id(c)], boxes)) is not None)
            text = collapse(" ".join(pp[i].text for i in tids))[:50]
            if not cands:
                if graphic[id(b)] and not title_within(box, graphic[id(b)]):
                    problems.append(f"chart title {tids[0]} “{text}” has no chart graphic directly under it")
                continue
            if len(cands) > 1 and cands[1][0] == cands[0][0]:
                problems.append(f"chart title {tids[0]} “{text}” sits over two graphics alike")
                continue
            match.append((b, tids, charts[cands[0][1]]))
        claimed = Counter(id(g) for _, _, g in match)
        for b, tids, g in match:
            if claimed[id(g)] > 1:
                problems.append(f"chart titles over one graphic: {tids[0]} and others")
        for b, tids, g in match:
            if claimed[id(g)] > 1 or g is b:
                continue
            # the title goes over its graphic; the graphic's own title, if it had one, stays as its words
            b["title_ids"] = [i for i in b["title_ids"] if i not in tids]
            b["ids"] = [i for i in b["ids"] if i not in tids]
            for key in ("value_ids", "note_ids"):
                if b.get(key):
                    b[key] = [i for i in _ids_of(b[key]) if i not in tids]
            old = [i for i in g["title_ids"] if i not in tids]
            g["title_ids"] = tids
            g["ids"] = [i for i in g["ids"] if i not in tids] + old
            moves.append(f"{', '.join(tids)}: chart title moved to the chart whose graphic is under it")
        return problems

    def _group_charts(self, n: int, blocks: list[dict], moves: list[str], page_title: set[str]) -> bool:
        """Sibling charts printed under one title are one group. A chart title set over two charts or
        more side by side (across GROUP_OVER of each, its foot within GROUP_REACH of its type sizes
        over their tops, no other chart between, no sibling's own title on its line), the charts alike
        in size (GROUP_ALIKE), is no chart's own title: it is the group's heading, with the words a
        group chart has on its line over the group (its unit, "(₹ cr.)"); the band or banner it is
        printed on is decoration. The group is those charts and the charts alike under the title with
        no other block's words between: in the PDF's order (row by row) right after their heading,
        each keeping its own title and words. Heading and charts carry the group's key
        (`chart_group`, the heading's `chart_group_head`) for the page to set them as one. Returns
        whether a group was made."""
        pp = self.pages[n]["pieces"]
        charts = [b for b in blocks if b.get("type") == "chart" and b.get("source") != "picture"]
        if len(charts) < 2:
            return False
        tids = {id(b): [i for i in _ids_of(b.get("title_ids")) if i in pp and pp[i].is_text] for b in charts}
        found = 0
        grouped: set[int] = set()
        cands = sorted({i for b in charts for i in tids[id(b)] if i not in page_title and not self.running.running(pp[i])},
                       key=lambda i: (pp[i].bbox[1], pp[i].bbox[0]))
        for tid in cands:
            t = pp[tid]
            if not any(tid in tids[id(b)] for b in charts):
                continue                            # (already its group's heading)
            size = t.size or (t.bbox[3] - t.bbox[1]) or 1.0
            free = [b for b in charts if id(b) not in grouped]
            body = {id(b): chart_body(b, pp, {tid}) for b in free}
            body = {k: v for k, v in body.items() if v}
            under = []
            for c in free:
                g = body.get(id(c))
                if not g or not (-0.5 * size <= g[1] - t.bbox[3] <= GROUP_REACH * size):
                    continue
                if _across(t.bbox, g) < GROUP_OVER * min(t.bbox[2] - t.bbox[0], g[2] - g[0]):
                    continue
                if any(o is not c and body.get(id(o)) and body[id(o)][1] >= t.bbox[3] - 0.5 * size
                       and body[id(o)][3] <= g[1] + 0.5 * size and _across(body[id(o)], g) > 0
                       and _across(body[id(o)], t.bbox) > 0 for o in free):
                    continue                        # (another chart between the title and it)
                under.append(c)
            if len(under) < 2 or not all(_alike(body[id(a)], body[id(c)]) for a in under for c in under):
                continue
            # (a row of charts each with its own title on this line: the line is their titles, not one)
            if any(i != tid and _down(pp[i].bbox, t.bbox) >= 0.5 * min(pp[i].bbox[3] - pp[i].bbox[1], t.bbox[3] - t.bbox[1])
                   for c in under for i in tids[id(c)]):
                continue
            # the group: those charts and the charts alike under the title, no other block's words between
            members = list(under)
            mine = {i for c in charts for i in block_ids(c)}
            foreign = [p for b in blocks if b.get("type") not in HIDDEN and not any(b is c for c in charts)
                       for i in block_ids(b) if (p := pp.get(i)) is not None and p.is_text and i not in page_title
                       and i not in mine]
            for c in free:
                g = body.get(id(c))
                if any(c is m for m in members) or not g or g[1] < t.bbox[3] - 0.5 * size \
                        or not all(_alike(g, body[id(m)]) for m in under):
                    continue
                band = (g[0], t.bbox[3], g[2], g[1])
                if any(inside(p.center, band, 0.0) for p in foreign):
                    continue
                members.append(c)
            top = min(body[id(m)][1] for m in members)
            # (its other lines: title lines of a chart's set right over or under it, over the group)
            heads = [t]
            grown = True
            while grown:
                grown = False
                for i in [i for c in charts for i in tids[id(c)]]:
                    q = pp[i]
                    if q in heads or q.bbox[3] > top:
                        continue
                    if any(max(q.bbox[1] - h.bbox[3], h.bbox[1] - q.bbox[3]) <= 0.6 * size
                           and _across(q.bbox, h.bbox) >= 0.5 * min(q.bbox[2] - q.bbox[0], h.bbox[2] - h.bbox[0]) for h in heads):
                        heads.append(q)
                        grown = True
            lines = list(heads)
            # (the words a group chart prints on the title's line, over the group: the group's unit)
            for m in members:
                for i in block_ids(m):
                    q = pp.get(i)
                    if q is None or not q.is_text or q in heads or i in tids[id(m)] or q.bbox[3] > top:
                        continue
                    if any(h.bbox[1] - 0.5 * size <= q.center[1] <= h.bbox[3] + 0.5 * size for h in lines):
                        heads.append(q)
            head_ids = [p.id for p in _in_lines(heads)]
            # (the band or banner the title is printed on: decoration, now the heading shows the title)
            bands = [i for c in charts for i in block_ids(c) if i in pp and not pp[i].is_text
                     and any(inside(h.center, pp[i].bbox, 0.0) for h in lines)
                     and pp[i].bbox[3] - pp[i].bbox[1] <= 3 * (max(h.bbox[3] for h in lines) - min(h.bbox[1] for h in lines))
                     and not any(inside(((body[id(m)][0] + body[id(m)][2]) / 2, (body[id(m)][1] + body[id(m)][3]) / 2),
                                        pp[i].bbox, 0.0) for m in members)]
            gone = set(head_ids) | set(bands)
            for c in charts:
                for k in list(c):
                    if (k == "ids" or k.endswith("_ids")) and isinstance(c[k], list):
                        c[k] = [i for i in c[k] if not (isinstance(i, str) and i in gone)]
                for pt in c.get("points") or []:
                    if isinstance(pt, dict) and str(pt.get("value_id") or "") in gone:
                        pt["value_id"] = None
            found += 1
            key = f"p{n}g{found}"
            rows: list[list[dict]] = []
            for m in sorted(members, key=lambda m: (body[id(m)][1], body[id(m)][0])):
                g = body[id(m)]
                row = next((r for r in rows if _down(body[id(r[0])], g) >= 0.5 * min(g[3] - g[1], body[id(r[0])][3] - body[id(r[0])][1])), None)
                if row is None:
                    rows.append([m])
                else:
                    row.append(m)
            ordered = [m for r in rows for m in sorted(r, key=lambda m: body[id(m)][0])]
            at = min(k for k, b in enumerate(blocks) if any(b is m for m in ordered))
            rest = [b for b in blocks if not any(b is m for m in ordered)]
            at = sum(1 for b in blocks[:at] if not any(b is m for m in ordered))
            for m in ordered:
                m["chart_group"] = key
                grouped.add(id(m))
            head = {"type": "heading", "level": 2, "ids": head_ids, "chart_group_head": key}
            blocks[:] = rest[:at] + [head] + ordered + rest[at:]
            if bands:
                blocks.append({"type": "decoration", "ids": bands})
            for c in charts:
                tids[id(c)] = [i for i in tids[id(c)] if i not in gone]
            moves.append(f"{', '.join(head_ids)}: the title over {len(ordered)} sibling charts, set as their group's heading")
        return bool(found)

    def _region(self, b: dict, n: int, kinds: tuple[str, ...]) -> tuple | None:
        ids = block_ids(b)
        frames = self._frames(ids, n)
        ps = [self.pieces[i] for i in ids if i in self.pieces and self.pieces[i].page == n]
        own = [p.bbox for p in ps if p.kind in kinds and p.id not in frames] or [p.bbox for p in ps if p.kind in kinds]
        return union(own) if own else None

    def _chart_numbers(self, n: int, blocks: list[dict], moves: list[str]) -> None:
        """Numbers set on a chart belong to the chart: a label or one-line paragraph block whose
        text pieces all sit on a chart's drawing and read mostly as numbers joins that chart."""
        charts = [(b, self._region(b, n, ("drawing", "image"))) for b in blocks if b.get("type") == "chart"]
        charts = [(b, r) for b, r in charts if r]
        if not charts:
            return
        keep = []
        for b in blocks:
            moved = False
            if b.get("type") in ("label", "paragraph"):
                ids = block_ids(b)
                ps = [self.pieces[i] for i in ids if i in self.pieces and self.pieces[i].page == n]
                if ps and len(ps) == len(ids) and all(p.is_text for p in ps) and _numeric(" ".join(p.text for p in ps)):
                    for ch, region in charts:
                        if all(inside(p.center, region) for p in ps):
                            ch["ids"] = list(ch.get("ids") or []) + ids
                            moves.append(f"{', '.join(ids)}: numbers on a chart, moved into the chart")
                            moved = True
                            break
            if not moved:
                keep.append(b)
        blocks[:] = keep

    def _photo_text(self, n: int, blocks: list[dict], moves: list[str]) -> None:
        """A label or caption set on a photo becomes that photo's caption."""
        photos = [(b, self._region(b, n, ("image",))) for b in blocks
                  if b.get("type") == "image" and b.get("image_kind") in PHOTO_KINDS]
        photos = [(b, r) for b, r in photos if r]
        if not photos:
            return
        keep = []
        for b in blocks:
            moved = False
            if b.get("type") in ("label", "caption"):
                ids = block_ids(b)
                ps = [self.pieces[i] for i in ids if i in self.pieces and self.pieces[i].page == n]
                if ps and all(p.is_text for p in ps):
                    for im, region in photos:
                        if all(inside(p.center, region) for p in ps):
                            im["caption_ids"] = list(im.get("caption_ids") or []) + ids
                            moves.append(f"{', '.join(ids)}: text on a photo, made its caption")
                            moved = True
                            break
            if not moved:
                keep.append(b)
        blocks[:] = keep

    def _sections(self, plans: list[_Plan]) -> list[_Sec]:
        secs: list[_Sec] = []

        def new(plan: _Plan, blocks: list[dict], join: str) -> None:
            s = _Sec(f"s{len(secs) + 1}", plan if plan.title_ids or plan.title_source == "picture" else None,
                     [plan.title_text] if plan.title_text else [])
            s.parts.append((plan, blocks, join))
            secs.append(s)
        for plan in plans:
            cur = secs[-1] if secs else None
            t = norm_title(plan.title_text)
            if cur is None:
                new(plan, plan.content, "first")
            elif (self.labels.get(plan.n) or {}).get("continues_previous") is True:
                cur.parts.append((plan, plan.content, "continues"))      # (the label says the page carries on)
                if plan.title_text:
                    cur.titles.append(plan.title_text)
            elif not t and (self.labels.get(plan.n) or {}).get("new_topic") is True:
                new(plan, plan.content, "new_topic")     # (no title printed, a topic of its own: its own section)
            elif not t:
                cur.parts.append((plan, plan.content, "no_title"))
            elif any(same_title(plan.title_text, x) for x in cur.titles):
                cur.parts.append((plan, plan.content, "same_title"))
                cur.titles.append(plan.title_text)
            else:
                # a page with its own new title is its own section; only what truly carries on
                # from the page before (a sentence, a numbered list, a table, a chart's notes)
                # goes back, joined to the block it continues
                lead = plan.content[:plan.title_at] if plan.title_at else []
                prev = cur.parts[-1]
                back = self._carried_over(prev[1], prev[0].n, lead, plan.n) if prev[0].n == plan.n - 1 else []
                above = self._above_title(plan, lead, prev[1]) if prev[0].n == plan.n - 1 else []
                if above:
                    # (what the page prints above its own title, read before it, is the end of the
                    # section before: it goes there, the page's own section starts at its title)
                    cur.parts.append((plan, above, "above_title"))
                    new(plan, [b for b in plan.content if not any(b is x for x in above)], "new_title_after_lead")
                elif back:
                    cur.parts.append((plan, back, "lead"))
                    new(plan, [b for b in plan.content if not any(b is x for x in back)], "new_title_after_lead")
                else:
                    new(plan, plan.content, "new_title")
        return secs

    def _above_title(self, plan: _Plan, lead: list[dict], previous: list[dict]) -> list[dict]:
        """The blocks read before the page's title and printed wholly above it (every piece of
        them), when they hold more than one line of text (a kicker or a running line over the title
        is one), hold no picture (a photo or an icon over a title may be the title's own), don't
        open with a heading of their own (a passage headed at the page's top may be the new part's
        preamble: a note's company information before its first policy) unless that heading is the
        next numbered item of the page before (its "3." after the "2." there) and set nothing larger than
        the title (a line larger than it opens a part of its own: a company's name over its tiles,
        a principle's heading over the subtitle the page is labelled by): the end of the section
        before, printed on this page above its new title. [] otherwise."""
        pp = self.pages[plan.n]["pieces"]
        tb = [pp[i].bbox for i in plan.title_ids if i in pp]
        if not tb or not lead:
            return []
        if lead[0].get("type") == "heading":
            k = self._item_number(lead[0], plan.n)
            last = next((m for b in reversed(previous) if (m := self._item_number(b, plan.n - 1)) is not None), None)
            if k is None or last is None or k != last + 1:
                return []
        top = min(b[1] for b in tb)
        size = max(pp[i].size for i in plan.title_ids if i in pp)
        out, lines = [], 0
        for b in lead:
            if b.get("source") == "picture" or b.get("type") == "image":
                return []
            ps = [pp[i] for i in block_ids(b) if i in pp]
            texts = [p for p in ps if p.is_text]
            if not texts or max(p.bbox[3] for p in ps) > top + 1.0 or max(p.size for p in texts) > size + 0.5:
                return []
            out.append(b)
            lines += len(texts)
        return out if lines > 1 else []

    def _item_number(self, b: dict, n: int) -> int | None:
        """The number a paragraph or a heading on page n opens with ("6.", "(3)"), None without one."""
        if b.get("type") not in ("paragraph", "heading"):
            return None
        lines = self._texts_of(block_ids(b), n)
        first = lines[0].text.split() if lines else []
        m = _MARK.fullmatch(first[0]) if first else None
        return int(m.group(1)) if m and m.group(1) else None

    def _carried_over(self, prev: list[dict], pn: int, lead: list[dict], n: int) -> list[dict]:
        """The blocks at the top of page n (before its title) that carry on the last block of page
        pn: a paragraph cut mid-sentence, a numbered list counting on, a table going on, a chart's
        notes. Pictures before them are passed over (they stay on their own page's section)."""
        k = 0
        while k < len(lead) and not self._texts_of(block_ids(lead[k]), n):
            k += 1
        if k == len(lead) or not prev or lead[k].get("source") == "picture":
            return []
        nxt, t = lead[k], lead[k].get("type")
        j = len(prev) - 1
        while j >= 0 and prev[j].get("type") in NOTE_ROLES:
            j -= 1
        if t == "table" and j >= 0 and prev[j].get("type") == "table":
            ncols, head, head0 = self._table_shape(nxt, n)
            pcols, phead, phead0 = self._table_shape(prev[j], pn)
            if nxt.get("continues_previous") is True:
                return [nxt]
            if not self._captions_agree(self._caption_text(prev[j], pn), self._caption_text(nxt, n)):
                return []
            if (head and self._heads_agree(head, phead, head0, phead0)) or (not head and ncols and ncols == pcols):
                return [nxt]
            return []
        last = prev[-1]
        lt = last.get("type")
        if self._page_number_like(nxt, n) or self._page_number_like(last, pn):
            return []                                    # (a page's number carries nothing on)
        if t in PARA_ROLES and lt == t and self._carries_on(last, pn, nxt, n):
            return [nxt]
        if t == "list" and lt == "list" and bool(nxt.get("ordered")) == bool(last.get("ordered")):
            if nxt.get("ordered"):
                start = self._list_start(nxt, n)
                end = (self._list_start(last, pn) or 1) + len(last.get("items") or []) - 1
                return [nxt] if start == end + 1 else []
            items, nitems = last.get("items") or [], nxt.get("items") or []
            if items and nitems and _cut_mid_sentence(self._text(_ids_of(items[-1]), pn)) \
                    and self._text(_ids_of(nitems[0]), n)[:1].islower():
                return [nxt]
            return []
        if lt == "chart" and t in NOTE_ROLES:
            out = []
            for b in lead[k:]:
                if b.get("type") not in NOTE_ROLES:
                    break
                out.append(b)
            return out
        return []

    # -------------------------------------------------------------- building

    def build(self) -> dict:
        plans = [self._safe_plan(n) for n in sorted(self.pages)]
        secs = self._sections(plans)
        for plan in plans:
            pg = self.pages[plan.n]
            self.page_info[plan.n] = {
                "page": plan.n, "width": round(pg["width"], 2), "height": round(pg["height"], 2), "method": pg["method"],
                "title": plan.title_text or None, "title_ids": plan.title_ids, "model_title": plan.model_title or None,
                "title_source": plan.title_source,
                **({"read_from_picture": plan.picture or "read from its picture"} if plan.picture or plan.title_source == "picture" else {}),
                **({"model_title_ids": plan.model_title_ids} if plan.title_source != "model" else {}),
                "page_role": plan.role, "section_ids": [], "join": None,
                "header_footer_ids": [], "decoration_ids": [], "dropped": [], "excluded_header_footer": [],
                "label_problems": plan.problems, "moves": plan.moves}
        sections = []
        for s in secs:
            sections.append(self._section(s))
        for plan in plans:
            self._hidden(plan)
        _dedupe_slugs(sections)
        for s in sections:
            for blk in s["blocks"]:
                _strip_private(blk)
        units: set[str] = set()
        for s in sections:
            units |= all_units_mentioned(s.get("heading_text") or "")
        units |= all_units_mentioned(" ".join(self.b.section_units))
        meta = self._metadata()
        return {"schema_version": SCHEMA_VERSION, "metadata": meta,
                "pages": [self.page_info[n] for n in sorted(self.page_info)],
                "sections": sections, "figures": self.b.figures, "units_mentioned": sorted(units)}

    def _metadata(self) -> dict:
        meta = {k: v for k, v in self.meta.items()}
        meta.setdefault("source_pdf", {})
        meta["source_pdf"].setdefault("page_count", len(self.pages))
        meta["extraction"] = {"timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "pipeline_version": PIPELINE_VERSION,
                              "methods": {str(n): pg["method"] for n, pg in sorted(self.pages.items())},
                              "llm_assist": True}
        return meta

    def _hidden(self, plan: _Plan) -> None:
        info = self.page_info[plan.n]
        for b in plan.hidden:
            kind = "header_footer" if b.get("type") == "header_footer" else "decoration"
            if b.get("source") == "picture" and b.get("text"):
                info.setdefault("picture_hidden_text", []).append(collapse(str(b["text"])))
            for pid in block_ids(b):
                p = self.take(pid, plan.n, kind)
                if p is None:
                    continue
                info[f"{kind}_ids"].append(pid)
                if p.is_text:
                    info["excluded_header_footer"].append({"text": p.text, "bbox": _bbox(p.bbox), "ids": [pid],
                                                           "reason": kind})
        if not info["section_ids"]:
            info["join"] = info["join"] or "no_section"

    def _section(self, s: _Sec) -> dict:
        heading: dict = {"runs": [], "ids": []}
        src_bbox = [0.0, 0.0, 0.0, 0.0]
        head_ids: list[str] = []
        tp = s.title_plan
        if tp is not None:
            head_ids = tp.title_ids
        else:
            # a section opening on a page with no title of its own (the document's first page):
            # its first heading names it
            first, blocks, _ = s.parts[0]
            hb = next((b for b in blocks if b.get("type") == "heading" and self._texts_of(block_ids(b), first.n)), None)
            if hb is not None:
                tp = first
                head_ids = [p.id for p in self._texts_of(block_ids(hb), first.n)]
        heading_source = None
        if tp is not None and tp.title_source == "picture":
            pg = self.pages[tp.n]
            heading = {"runs": self.model_runs(tp.title_text, tp.n, s.id, (0, 0, pg["width"], pg["height"]), role="heading"),
                       "ids": []}
            heading_source = "picture"
        elif tp is not None and head_ids:
            texts = [p for i in head_ids if (p := self.take(i, tp.n, f"{s.id}:heading"))]
            self.reserved.update(p.id for p in texts)
            if texts:
                heading = self.runs_of(texts, tp.n, s.id, role="heading", emphasis=False)
                src_bbox = _bbox(union([p.bbox for p in texts]))
        first_page = s.parts[0][0].n
        out = {"id": s.id, "type": "other", "heading": heading["runs"], "heading_ids": heading["ids"],
               "heading_text": collapse(tp.title_text) if heading_source else
               collapse(" ".join(self.pieces[i].text for i in heading["ids"])),
               **({"heading_source": "picture"} if heading_source else {}),
               # (its lines set otherwise than its first, joined so the title isn't cut mid-phrase)
               **({"heading_joined_ids": joined} if tp is not None and (joined := [i for i in heading["ids"] if i in tp.joined_ids]) else {}),
               "order": int(s.id[1:]), "slug": "", "pages": [],
               "source": {"page": tp.n if tp is not None else first_page, "bbox": src_bbox}, "blocks": []}
        out["slug"] = _slug(out["heading_text"]) or f"page-{first_page}"
        for plan, blocks, join in s.parts:
            if join == "new_title_after_lead" and plan.n not in self._lead_placed:
                # what was to carry on didn't join after all: the whole page is this section's
                blocks = self._pending_lead.pop(plan.n, []) + blocks
                join = "new_title"
            if not self._part(out, plan, blocks, join):
                continue                                 # (nothing of this page went here)
            if plan.n not in out["pages"]:
                out["pages"].append(plan.n)
            info = self.page_info[plan.n]
            info["section_ids"].append(s.id)
            info["join"] = info["join"] or join
            if join.startswith("new_title_after"):
                info["join"] = "split"
        return out

    def _part(self, sec: dict, plan: _Plan, blocks: list[dict], join: str) -> bool:
        """The page's blocks into the section; False when nothing of it went here (a page's top
        that was to carry on the section before, but doesn't join: it stays with its own title)."""
        n = plan.n
        marker: dict = {"page": n}
        if join in ("same_title", "continues") and plan.title_ids:
            el, _ = self.element(plan.title_ids, n, sec["id"], f"{sec['id']}:repeat_title", role="heading", emphasis=False)
            if el:
                self.reserved.update(el["ids"])
                marker["title"] = el
        if join == "new_title_after_lead":
            marker["again"] = True                   # the page began in the section before
        queue = [b for b in blocks if b.get("source") == "picture" or any(i not in self.used for i in block_ids(b))]
        out = sec["blocks"]
        placed = False
        if join == "above_title":
            self._lead_placed.add(n)
        if join in ("no_title", "same_title", "lead", "continues", "above_title") and queue:
            try:
                placed = self._continue(sec, out, queue, n, marker)
            except Exception as e:  # noqa: BLE001 - not joined; the page's blocks follow as they are
                self.page_info[n].setdefault("block_errors", []).append({"type": "continuation", "error": str(e)[:160]})
                placed = False
        if join == "lead":
            if not placed:
                self._pending_lead[n] = queue            # (it goes to the page's own section)
                return False
            self._lead_placed.add(n)
        if not placed:
            out.append(self._marker_block(sec["id"], n, marker))
        for b in queue:
            blk = self.block(b, n, sec["id"])
            if blk:
                out.append(blk)
        return True

    def _marker_block(self, sec_id: str, n: int, marker: dict) -> dict:
        pg = self.pages[n]
        blk = {"id": self._bid(sec_id), "type": "page_marker", **marker, "ids": [],
               "source": {"page": n, "bbox": [0.0, 0.0, round(pg["width"], 2), round(pg["height"], 2)]},
               "_last_page": n}
        return blk

    # -------------------------------------------------------------- continuations

    def _continue(self, sec: dict, out: list[dict], queue: list[dict], n: int, marker: dict) -> bool:
        """Join the page's first block to the block it carries on. Lines at the top of the page that
        add nothing new — a running line (RunningLines), however labelled, or words, bracketed notes
        aside, all in the section's title, the continued table's caption or the headings of the
        page before (a running title printed as text, "9. Investments (Contd.)") — are passed over
        and ride on the page marker."""
        if not out or queue[0].get("source") == "picture" or out[-1].get("read_from_picture"):
            return False                                 # (a page read from its picture is never joined)
        known = self._known_words(sec, out, n)
        self._known = known
        k = 0
        while k + 1 < len(queue) and self._adds_nothing(queue[k], n, known):
            k += 1
        if not k:
            return self._continue_one(sec, out, queue, n, marker)
        figs, used = set(self.b.figures), set(self.used)
        repeats = []
        for b in queue[:k]:
            el, _ = self.element(block_ids(b), n, sec["id"], f"{sec['id']}:repeat", role="heading", emphasis=False)
            if el:
                if self._chrome(b, n, known):
                    el["chrome"] = True                  # (page furniture: never shown)
                repeats.append(el)
        rest = queue[k:]
        mark = {**marker, "repeats": repeats} if repeats else marker
        if self._continue_one(sec, out, rest, n, mark):
            queue[:] = rest
            return True
        for fid in set(self.b.figures) - figs:           # (not joined after all: they stay as blocks)
            del self.b.figures[fid]
        for pid in set(self.used) - used:
            del self.used[pid]
        return False

    def _known_words(self, sec: dict, out: list[dict], n: int) -> set[str]:
        words = set(norm_title(sec.get("heading_text") or "").split())
        for b in out:
            if b.get("_last_page") != n - 1:
                continue
            if b["type"] == "heading":
                words |= set(norm_title(self._text(b.get("ids") or [], b["source"]["page"])).split())
            for g in b.get("page_groups") or []:
                if g.get("caption"):
                    words |= set(norm_title(self._text(g["caption"]["ids"], g["page"])).split())
            if b["type"] == "page_marker" and b.get("title"):
                words |= set(norm_title(self._text(b["title"]["ids"], b["page"])).split())
        words |= self._heads_above_last_table(out)
        return words

    def _trail_words(self, sec: dict, out: list[dict]) -> set[str]:
        """What the section's last table has printed to name itself before its last page: the
        section's title, its captions and the headings set right above it."""
        words = set(norm_title(sec.get("heading_text") or "").split())
        k = next((j for j in range(len(out) - 1, -1, -1) if out[j]["type"] == "table"), None)
        if k is not None:
            for g in out[k].get("page_groups") or []:
                if g.get("caption"):
                    words |= set(norm_title(self._text(g["caption"]["ids"], g["page"])).split())
        return words | self._heads_above_last_table(out)

    def _heads_above_last_table(self, out: list[dict]) -> set[str]:
        """The words of the headings printed directly above the section's last table (its note's
        name set as a heading rather than as the table's caption)."""
        k = next((j for j in range(len(out) - 1, -1, -1) if out[j]["type"] == "table"), None)
        words: set[str] = set()
        if k is None:
            return words
        j = k - 1
        while j >= 0 and out[j]["type"] in ("heading", "paragraph") and out[j].get("role", "heading") in ("heading", "label", "caption", "paragraph"):
            words |= set(norm_title(self._text(out[j].get("ids") or [], out[j]["source"]["page"])).split())
            if out[j]["type"] != "heading":
                break
            j -= 1
        return words

    def _row_numbers(self, texts: list[str]) -> list[str]:
        return [w for t in texts for w in str(t).split() if has_digit(w)]

    def _rows_carry_on(self, tbl: dict, nxt: dict, n: int) -> bool:
        """The next page's table opens with the row the table closed on (a total carried over, then
        brought forward): the same numbers, in the same order, in its first row as in the table's
        last row, past the name column."""
        last = next((r for g in reversed(tbl["page_groups"]) for r in reversed(g["rows"]) if r["cells"]), None)
        body = self._cells(nxt.get("rows"))
        if last is None or not body:
            return False
        figs = self.b.figures
        a = self._row_numbers(["".join(x.get("t") or figs.get(x.get("f"), {}).get("raw", "") for x in c["runs"])
                               for c in last["cells"][1:]])
        b = self._row_numbers([self._text(ids, n) for ids, _ in body[0][1:]])
        return bool(a) and a == b

    def _adds_nothing(self, b: dict, n: int, known: set[str]) -> bool:
        # (a picture block holding no picture or shape of its own is only its caption lines)
        bare = b.get("type") == "image" and not [i for i in b.get("ids") or () if isinstance(i, str)]
        if (b.get("type") not in ("heading", "paragraph", "label", "caption") and not bare) or b.get("source") == "picture":
            return False
        ids = block_ids(b)
        if not ids or any(i in self.pieces and not self.pieces[i].is_text for i in ids):
            return False
        if self._running_only(b, n):
            return True                                  # (a running line, however labelled)
        core = core_words(self._text(ids, n))
        return bool(core) and set(core) <= known

    def _running_only(self, b: dict, n: int) -> bool:
        texts = self._texts_of(block_ids(b), n)
        return bool(texts) and all(self.running.running(p) for p in texts)

    def _chrome(self, b: dict, n: int, known: set[str]) -> bool:
        """A line passed over at a page's join that is page furniture (the report's name over each
        page, its page number: running lines that name nothing the section or table names), not a
        title the page prints again ("4. Non-current Investments (Contd.)", shown on its page)."""
        core = core_words(self._text(block_ids(b), n))
        return self._running_only(b, n) and not (core and set(core) <= known)

    def _continue_one(self, sec: dict, out: list[dict], queue: list[dict], n: int, marker: dict) -> bool:
        nxt = queue[0]
        t = nxt.get("type")
        prev = out[-1]
        # a table going on: the notes printed under its part on the page before go with that part;
        # lines read after it there that add nothing new (its note's running title, printed again
        # inside the table's area) ride on that page's own marker, as such lines at a page's top do
        k = len(out) - 1
        known = self._trail_words(sec, out)
        trail: list[dict] = []
        while k >= 0 and out[k].get("_last_page") == n - 1 and out[k]["type"] in ("heading", "paragraph"):
            if out[k]["type"] == "paragraph" and out[k].get("role") in NOTE_ROLES:
                k -= 1
            elif "_tail" in out[k] and self._adds_nothing(out[k]["_tail"], n - 1, known):
                trail.insert(0, out[k])
                k -= 1
            else:
                break
        tbl = out[k] if k >= 0 and out[k]["type"] == "table" and out[k]["_last_page"] == n - 1 else None
        if t == "table" and tbl is not None and self._table_continues(tbl, nxt, n):
            last = tbl["page_groups"][-1]
            if trail:
                # (on their own page: the marker its part starts at, else the page's marker block)
                reps = [{"runs": x.get("runs") or [], "ids": x.get("ids") or [],
                         **({"chrome": True} if self._chrome(x["_tail"], n - 1, known) else {})} for x in trail]
                start = last.get("page_start")
                own = None if isinstance(start, dict) else \
                    next((b for b in reversed(out[:k]) if b["type"] == "page_marker" and b.get("page") == n - 1), None)
                if isinstance(start, dict):
                    last["page_start"] = {**start, "repeats": list(start.get("repeats") or []) + reps}
                elif own is not None:
                    own["repeats"] = list(own.get("repeats") or []) + reps
                else:
                    trail = []                           # (no marker on their page: under the part, as notes)
            notes = [x for x in out[k + 1:] if not any(x is y for y in trail)]
            del out[k + 1:]
            if notes:
                last["notes"] = notes
                for nb in notes:
                    tbl["ids"] += nb["ids"]
                last["crop_bbox"] = _bbox(union([last["crop_bbox"]] + [nb["source"]["bbox"] for nb in notes]))
                if len(tbl["page_groups"]) == 1:
                    tbl["crop_bbox"] = last["crop_bbox"]
            queue.pop(0)
            group = self._table_group(nxt, n, sec["id"], tbl["id"], tbl, marker)
            tbl["page_groups"].append(group)
            tbl["ids"] += group.pop("_ids")
            if group.get("_head"):
                tbl["_head"], tbl["_head0"] = group["_head"], group.get("_head0") or Counter()   # (the last printed)
            tbl["_last_page"] = n
            tbl["_tail"] = nxt
            return True
        if prev.get("_last_page") != n - 1 or prev["type"] == "page_marker":
            return False
        forced = nxt.get("continues_previous") is True     # (the label says it carries on)
        if self._page_number_like(nxt, n) or self._page_number_like(prev, prev.get("_tail_page") or n - 1):
            return False                                 # (a page's number carries nothing on)
        if prev["type"] == "paragraph" and t in PARA_ROLES and (prev.get("role") == t or forced) \
                and (forced or self._carries_on(prev["_tail"], prev["_tail_page"], nxt, n)):
            queue.pop(0)
            nb = self.block(nxt, n, sec["id"])
            if nb is None:
                return False
            k0 = len(prev["runs"])
            tail = self._text(block_ids(prev["_tail"]), prev["_tail_page"]).rstrip()
            head = self._text(block_ids(nxt), n).lstrip()
            glue = [] if tail.endswith(("-", "‐")) and head[:1].islower() else [{"t": " "}]
            prev["runs"] += glue + nb["runs"]
            prev.setdefault("breaks", []).append({"at": k0 + len(glue), **marker})
            prev["ids"] += nb["ids"]                 # (a repeated title's ids stay with its marker)
            prev.setdefault("parts", [dict(prev["source"])]).append(dict(nb["source"]))
            prev["_last_page"], prev["_tail"], prev["_tail_page"] = n, nxt, n
            return True
        if prev["type"] == "list" and t == "list" and bool(prev.get("ordered")) == bool(nxt.get("ordered")):
            start = self._list_start(nxt, n)
            end = (prev.get("start") or 1) + len(prev["items"]) - 1
            if not prev.get("ordered") or start == end + 1 or forced:
                queue.pop(0)
                nb = self.block(nxt, n, sec["id"])
                if nb is None or not nb["items"]:
                    return False
                nb["items"][0] = {"page_start": marker, **nb["items"][0]}
                prev["items"] += nb["items"]
                prev["ids"] += nb["ids"]
                prev["_last_page"], prev["_tail"], prev["_tail_page"] = n, nxt, n
                return True
        if prev["type"] == "chart" and t in NOTE_ROLES:
            notes = []
            while queue and queue[0].get("type") in NOTE_ROLES:
                nb = self.block(queue.pop(0), n, sec["id"])
                if nb:
                    notes.append(nb)
            if not notes:
                return False
            notes[0] = {"page_start": marker, **notes[0]}
            prev.setdefault("notes", []).extend(notes)
            for nb in notes:
                prev["ids"] += nb["ids"]
            prev["_last_page"] = n
            return True
        return False

    def _page_number_like(self, b: dict, n: int) -> bool:
        """A block the labels called page furniture, shown only because it couldn't be proved a
        running line, that is a lone short token (a page's number in its own numbering): it joins
        nothing."""
        if not b.get("unhidden"):
            return False
        t = self._text([i for i in b.get("ids") or [] if isinstance(i, str)], n).strip()
        return bool(t) and len(t) <= PAGE_NO_LEN and not any(ch.isspace() for ch in t)

    def _carries_on(self, prev_lb: dict, prev_page: int, nxt: dict, n: int) -> bool:
        """A paragraph cut mid-sentence at the page's end, carried on by the next page's first one:
        it ends with no full stop, and the next begins in lower case, or it breaks after a comma or
        a hyphen. (A capital after an unfinished line may as well start a new heading or tagline:
        that is left unjoined.)"""
        pt = self._texts_of(block_ids(prev_lb), prev_page)
        nt = self._texts_of(block_ids(nxt), n)
        if not pt or not nt:
            return False
        tail = " ".join(p.text for p in pt).rstrip()
        head = " ".join(p.text for p in nt).lstrip()
        if not _cut_mid_sentence(tail) or not head:
            return False
        if head[0].islower() or head[0] in ",;)":
            return True
        return tail[-1] in ",-‐–—(/&"

    def _table_shape(self, lb: dict, n: int) -> tuple[int, Counter, Counter]:
        """(columns of its rows, the words its header prints, those over its name column)."""
        rows = self._cells(lb.get("rows"))
        hdr = self._cells(lb.get("header_rows"))
        ncols = max([len(r) for r in rows] or [0])
        return ncols, _head_words(self._text(ids, n) for r in hdr for ids, _ in r), \
            _head_words(self._text(r[0][0], n) for r in hdr if r)

    @staticmethod
    def _heads_agree(a: Counter, b: Counter, a0: Counter | None = None, b0: Counter | None = None) -> bool:
        """Two printed headers of one table: the same words, however the label groups their lines
        into rows and cells; or one's words all in the other's with the rest printed over the
        other's name column (a page that leaves out the name column's header, or prints the note's
        name there), two words at least. (A table under another caption is kept apart by
        _captions_agree.)"""
        if not a or not b:
            return False
        if a == b:
            return True
        (small, _), (big, big0) = sorted(((a, a0 or Counter()), (b, b0 or Counter())), key=lambda c: sum(c[0].values()))
        if sum(small.values()) < 2 or any(big[w] < k for w, k in small.items()):
            return False
        return all(big0[w] >= k for w, k in (big - small).items())

    @staticmethod
    def _captions_agree(prev: str, nxt: str) -> bool:
        """A table's part on the next page that prints a caption of its own goes on with the table
        only when its caption says nothing new: its words, bracketed notes left aside, are all the
        table's caption's (a repeated "9. Investments (…)" does; "9. Investments" after "8.
        Inventories" doesn't)."""
        core = set(core_words(nxt))
        return not core or (bool(prev.strip()) and core <= set(norm_title(prev).split()))

    def _caption_text(self, lb: dict, n: int) -> str:
        return self._text(_ids_of(lb.get("caption_ids")) + _ids_of(lb.get("title_ids")), n)

    def _table_continues(self, tbl: dict, nxt: dict, n: int) -> bool:
        """The next page's first table goes on with this one: its caption, if it prints one, says
        nothing new (_captions_agree), and its printed header agrees with the table's
        (_heads_agree), or it prints none and has the same number of columns. The labels' word that
        the page carries on is taken, unless the table prints a header of its own that is not this
        one's, over another number of columns: that is another table (the AR's p16 depreciation
        table under p15's operating-lease table)."""
        ncols, head, head0 = self._table_shape(nxt, n)
        # what the table has printed to name itself: its captions and its header's words (a note's
        # name set in the header's first cell)
        prev_cap = " ".join(self._text(g["caption"]["ids"], g["page"]) for g in tbl["page_groups"] if g.get("caption"))
        prev_cap += " " + " ".join(self._text(c.get("ids") or [], g["page"]) for g in tbl["page_groups"]
                                   for r in g.get("header_rows") or [] for c in r)
        if nxt.get("continues_previous") is True and (not head or ncols == tbl.get("columns") or self._heads_agree(
                head, tbl.get("_head") or Counter(), head0, tbl.get("_head0") or Counter())):
            return True                                  # (the label says so)
        carry = self._rows_carry_on(tbl, nxt, n)
        if carry and (not head or self._heads_agree(head, tbl.get("_head") or Counter(), head0, tbl.get("_head0") or Counter())):
            return True                                  # (the row it closed on, carried over under the same header)
        if not self._captions_agree(f"{prev_cap} {' '.join(sorted(getattr(self, '_known', set())))}",
                                    self._caption_text(nxt, n)):
            return False                                 # (a caption of its own that names something new)
        if carry:
            return True                                  # (its first row is the row the table closed on)
        if head:
            return self._heads_agree(head, tbl.get("_head") or Counter(), head0, tbl.get("_head0") or Counter())
        return ncols > 0 and ncols == tbl.get("columns")

    # -------------------------------------------------------------- blocks

    def block(self, b: dict, n: int, sec_id: str) -> dict | None:
        """The block as the document shows it. A label whose shape can't be read (a bad field, an
        odd nesting) never stops the build: the block's free pieces are kept as an unlabelled
        paragraph, in its place, and the page is flagged for review."""
        figs = set(self.b.figures)
        used = set(self.used)
        try:
            out = self._block(b, n, sec_id)
            if out is not None and b.get("unhidden"):
                out["unhidden"] = b["unhidden"]
            return out
        except Exception as e:  # noqa: BLE001 - one odd block must not stop the document
            for fid in set(self.b.figures) - figs:      # (figures half made for it are dropped)
                del self.b.figures[fid]
            for pid in set(self.used) - used:
                del self.used[pid]
            self.page_info.setdefault(n, {}).setdefault("block_errors", []).append(
                {"type": str(b.get("type")), "error": f"{type(e).__name__}: {str(e)[:160]}"})
            ids = block_ids(b) if isinstance(b, dict) else []
            try:
                return self._block({"type": "paragraph", "role": "unlabelled", "ids": ids}, n, sec_id)
            except Exception:  # noqa: BLE001 - its pieces stay free: verify reports them missing
                return None

    def _block(self, b: dict, n: int, sec_id: str) -> dict | None:
        t = b.get("type")
        bid = self._bid(sec_id)
        if b.get("source") == "picture":
            out = self._picture_block(b, n, sec_id, bid)
            if out is not None:
                out.update({"read_from_picture": True, "_last_page": n, "_tail": b, "_tail_page": n})
            return out
        if t == "heading":
            out = self._text_block(b, n, sec_id, bid, "heading", role="heading", emphasis=False)
            if out:
                out["level"] = as_int(b.get("level"), 2)
        elif t in PARA_ROLES or t == "paragraph":
            out = self._text_block(b, n, sec_id, bid, "paragraph", role="caption" if t == "caption" else "text")
            if out:
                out["role"] = t
        elif t == "list":
            out = self._list(b, n, sec_id, bid)
        elif t == "kpi_tiles":
            out = self._kpis(b, n, sec_id, bid)
        elif t == "table":
            out = self._table(b, n, sec_id, bid)
        elif t == "chart":
            out = self._chart(b, n, sec_id, bid)
        elif t == "diagram":
            out = self._diagram(b, n, sec_id, bid)
        elif t == "image":
            out = self._image(b, n, sec_id, bid)
        else:
            out = self._text_block(b, n, sec_id, bid, "other", role="text")
            if out:
                out["label_type"] = str(t)
                if b.get("description"):
                    out["description"] = str(b["description"])
        if out is None:
            return None
        if b.get("role") == "unlabelled":
            out["role"] = "unlabelled"
        for k in ("chart_group", "chart_group_head"):
            if b.get(k):
                out[k] = b[k]
        out.setdefault("_last_page", n)
        out.setdefault("_tail", b)
        out.setdefault("_tail_page", n)
        return out

    def _picture_block(self, b: dict, n: int, sec_id: str, bid: str) -> dict | None:
        """A block the model read off the page's picture (no text layer): its words are the model's
        reading, every digit a figure marked `method: picture`, every element marked from_picture —
        all of it for review. Shapes as the spec's, text in place of ids."""
        pg = self.pages[n]
        box = (0.0, 0.0, pg["width"], pg["height"])
        src = {"page": n, "bbox": _bbox(box)}

        def el(text: Any, role: str, **kw) -> dict | None:
            runs = self.model_runs(str(text or ""), n, sec_id, box, role=role, **kw)
            return {"runs": runs, "ids": [], "from_picture": True} if runs else None
        t = str(b.get("type") or "paragraph")
        base: dict = {"id": bid, "ids": [], "source": src}
        if t == "heading":
            e = el(b.get("text"), "heading")
            return {**base, "type": "heading", "level": as_int(b.get("level"), 2), **e} if e else None
        if t == "list":
            items = [{"level": as_int(it.get("level"), 1), "page": n, **e} for it in b.get("items") or []
                     if isinstance(it, dict) and (e := el(it.get("text"), "text"))]
            return {**base, "type": "list", "ordered": bool(b.get("ordered")),
                    "start": as_int(b.get("start"), 1) if b.get("ordered") else None, "items": items} if items else None
        if t == "kpi_tiles":
            tiles = []
            for tl in b.get("tiles") or []:
                if not isinstance(tl, dict):
                    continue
                v, lab = el(tl.get("value"), "text"), el(tl.get("label"), "text")
                if v or lab:
                    tiles.append({**({"value": v} if v else {}), **({"label": lab} if lab else {})})
            return {**base, "type": "kpi_tiles", "tiles": tiles} if tiles else None
        if t == "chart":
            out = {**base, "type": "chart", "chart_kind": str(b.get("chart_kind") or "other_chart"), "crop_bbox": None}
            for key in ("description",):
                if b.get(key):
                    out[key] = str(b[key])
            if (e := el(b.get("title"), "caption", table_id=bid)):
                out["title"] = e
            if b.get("unit"):
                out["unit"] = str(b["unit"]) if not has_digit(str(b["unit"])) else \
                    {"model_runs": self.model_runs(str(b["unit"]), n, sec_id, box, role="chart_axis", table_id=bid)}
            pts = [p for p in b.get("points") or [] if isinstance(p, dict)]
            sers = [str(x) for x in b.get("series") or [] if x not in (None, "")]
            cats: list[str] = []
            for p in pts:
                if str(p.get("series") or "") and str(p["series"]) not in sers:
                    sers.append(str(p["series"]))
                if str(p.get("label") or "") not in cats:
                    cats.append(str(p.get("label") or ""))
            out["categories"] = [{"name": c, "model_runs": self.model_runs(c, n, sec_id, box, role="chart_axis", header=True,
                                                                          table_id=bid), "from_picture": True} for c in cats]
            out["series"] = [{"name": c, "model_runs": self.model_runs(c, n, sec_id, box, role="chart_axis", header=True,
                                                                      table_id=bid), "from_picture": True} for c in sers]
            points = []
            for p in pts:
                lab, ser, val = str(p.get("label") or ""), str(p.get("series") or "") or None, str(p.get("value") or "")
                runs = self.model_runs(val, n, sec_id, box, role="chart_label", table_id=bid, row_label=lab or None, col_label=ser)
                points.append({"category": cats.index(lab), "series": sers.index(ser) if ser in sers else None, "value": val,
                               "figure": next((x["f"] for x in runs if "f" in x), None), "source": "picture",
                               "value_id": None, "model_runs": runs})
            out["points"] = points
            if (e := el(b.get("notes"), "text")):
                out["notes"] = [{"id": f"{bid}n{n}", "type": "paragraph", "role": "note", **e, "source": src}]
            return out
        if t == "table":
            hdr = [[str(c or "") for c in (r.get("cells") if isinstance(r, dict) else r) or []]
                   for r in b.get("header_rows") or [] if isinstance(r, (list, dict))]
            body = [[str(c or "") for c in (r.get("cells") if isinstance(r, dict) else r) or []]
                    for r in b.get("rows") or [] if isinstance(r, (list, dict))]
            ncols = max([len(r) for r in hdr + body] + [0])
            labels = [""] * ncols
            for r in hdr:
                for c, txt in enumerate(r):
                    labels[c] = collapse(f"{labels[c]} {txt}")
            unit, currency = detect_unit(str(b.get("title") or ""))
            unit_source = "caption" if unit else None
            if not unit:
                unit, currency, _ = header_unit(labels)
                unit_source = "caption" if unit else "report_metadata"
            unit = unit or self.meta["reporting_unit_canonical"]
            currency = currency or self.meta.get("currency")
            periods = [_period_from_label(x) for x in labels]
            group: dict = {"page": n}
            if (e := el(b.get("title"), "caption", table_id=bid)):
                group["caption"] = e
            group["header_rows"] = [[{"colspan": 1, **(el(c, "header", header=True, table_id=bid)
                                                      or {"runs": [], "ids": [], "from_picture": True})} for c in r] for r in hdr]
            rows = []
            for r in body:
                label = collapse(r[0]) if r else ""
                cells = []
                for c, txt in enumerate(r):
                    kw = {"table_id": bid} if c == 0 else {"table_id": bid, "row_label": label or None,
                                                          "col_label": labels[c] or None, "period": periods[c],
                                                          "unit": unit, "currency": currency}
                    cells.append(el(txt, "row_label" if c == 0 else "cell", cell=c > 0, **kw)
                                 or {"runs": [], "ids": [], "from_picture": True})
                rows.append({"cells": cells, "label_text": label})
            group.update({"rows": rows, "source": src, "crop_bbox": None})
            if (e := el(b.get("notes"), "text")):
                group["notes"] = [{"id": f"{bid}n{n}", "type": "paragraph", "role": "note", **e, "source": src}]
            return {**base, "type": "table", "columns": ncols, "col_labels": labels, "unit": unit, "unit_source": unit_source,
                    "currency": currency, "periods": [p.as_json() if p else None for p in periods],
                    "changes": [_change_kind(x) for x in labels], "page_groups": [group], "crop_bbox": None}
        if t == "diagram":
            out = {**base, "type": "diagram", "diagram_kind": str(b.get("diagram_kind") or "other_diagram"), "crop_bbox": None}
            if b.get("description"):
                out["description"] = str(b["description"])
            if (e := el(b.get("title"), "heading")):
                out["title"] = e
            out["nodes"] = [{"index": k, **e} for k, nd in enumerate(b.get("nodes") or [])
                            if (e := el(nd.get("text") if isinstance(nd, dict) else nd, "text"))]
            if b.get("edges"):
                out["edges"] = b["edges"]
            if (e := el(b.get("notes"), "text")):
                out["texts"] = [e]
            return out
        if t == "image":
            cap = el(b.get("caption"), "caption")
            desc = collapse(str(b.get("description") or ""))
            return {**base, "type": "image", "image_kind": str(b.get("image_kind") or "other_image"), "images": [],
                    **({"caption": cap} if cap else {}), **({"description": desc} if desc else {}),
                    "alt": collapse(str(b.get("caption") or "")) or desc}
        e = el(b.get("text"), "caption" if t == "caption" else "text")
        if e is None:
            return None
        return {**base, "type": "paragraph", "role": t if t in PARA_ROLES else "paragraph", **e,
                **({} if t in PARA_ROLES else {"label_type": t})}

    def _decor(self, out: dict, others: list[Piece]) -> None:
        """A block's own pictures (a logo in a card) stay with it; its drawn shapes are its decoration."""
        imgs = [self._image_ref(p) for p in others if p.kind == "image"]
        decor = [p.id for p in others if p.kind != "image"]
        if imgs:
            out.setdefault("images", []).extend(imgs)
        if decor:
            out.setdefault("decor_ids", []).extend(decor)
        out["ids"] += [p.id for p in others]

    def _source(self, n: int, pieces: list[Piece]) -> dict:
        box = union([p.bbox for p in pieces])
        return {"page": n, "bbox": _bbox(box) if box else [0.0, 0.0, 0.0, 0.0]}

    def _text_block(self, b: dict, n: int, sec_id: str, bid: str, typ: str, *, role: str,
                    emphasis: bool = True) -> dict | None:
        ids = block_ids(b)
        texts, others = self.take_all(ids, n, bid)
        if not texts and not others:
            return None
        if not texts:
            out = {"id": bid, "type": "decoration_only", "ids": [], "source": self._source(n, others)}
            self._decor(out, others)
            if out.get("images"):
                out["type"] = "image"
                out["image_kind"] = "other_image"
                return out
            self.page_info.setdefault(n, {}).get("decoration_ids", []).extend(out["decor_ids"])
            return None
        el = self.runs_of(texts, n, sec_id, role=role, emphasis=emphasis)
        out = {"id": bid, "type": typ, "runs": el["runs"], "ids": el["ids"], "source": self._source(n, texts + others)}
        self._decor(out, others)
        return out

    def _list_start(self, b: dict, n: int) -> int | None:
        if b.get("start") not in (None, "") and re.search(r"\d", str(b["start"])):
            return as_int(b["start"], 1)
        items = b.get("items") or []
        if not items:
            return None
        texts = self._texts_of(_ids_of(items[0]), n)
        if texts and texts[0].words:
            return _mark_value(texts[0].words[0].text)
        return None

    def _list(self, b: dict, n: int, sec_id: str, bid: str) -> dict | None:
        ordered = bool(b.get("ordered"))
        items_in = b.get("items") or []
        if not items_in and b.get("ids"):
            items_in = [{"ids": [i]} for i in b["ids"]]
        items, all_ids, pieces = [], [], []
        title = None
        if _ids_of(b.get("title_ids")):
            title, oth = self.element(_ids_of(b.get("title_ids")), n, sec_id, bid, role="heading", emphasis=False)
            if title:
                all_ids += title["ids"]
                pieces += self._texts_of(title["ids"], n)
            all_ids += [p.id for p in oth]
        for it in items_in:
            ids = _ids_of(it)
            texts, others = self.take_all(ids, n, bid)
            if not texts and not others:
                continue
            level = as_int(it.get("level"), 1) if isinstance(it, dict) else 1
            item: dict = {"level": level, "page": n}
            if texts:
                words = [w for p in texts for w in p.words]
                if len(words) > 1 and _MARK.match(words[0].text):
                    head = Piece(texts[0].id, n, "text", texts[0].bbox, words[0].text, [words[0]])
                    rest = [Piece(texts[0].id, n, "text", texts[0].bbox, "", texts[0].words[1:])] + texts[1:]
                    item["marker"] = self.runs_of([head], n, sec_id, role="text", emphasis=False)["runs"]
                    item.update(self.runs_of(rest, n, sec_id, role="text"))
                    item["ids"] = [p.id for p in texts]
                else:
                    item.update(self.runs_of(texts, n, sec_id, role="text"))
            else:
                item.update({"runs": [], "ids": []})
            if others:
                imgs = [self._image_ref(p) for p in others if p.kind == "image"]
                if imgs:
                    item["images"] = imgs
            items.append(item)
            all_ids += [p.id for p in texts + others]
            pieces += texts + others
        rest_ids = [i for i in block_ids(b) if i not in all_ids]
        texts, others = self.take_all(rest_ids, n, bid)
        if texts:                                   # words of the block in no item: an item of their own
            items.append({"level": 1, "page": n, **self.runs_of(texts, n, sec_id, role="text")})
            all_ids += [p.id for p in texts]
            pieces += texts
        if not items:
            return None
        out = {"id": bid, "type": "list", **({"title": title} if title else {}), "ordered": ordered,
               "start": self._list_start(b, n) if ordered else None,
               "items": items, "ids": all_ids, "source": self._source(n, pieces + others)}
        if ordered and out["start"] is None:
            out["start"] = 1
        self._decor(out, others)
        return out

    def _kpis(self, b: dict, n: int, sec_id: str, bid: str) -> dict | None:
        tiles_in = b.get("tiles") or []
        plan: list[tuple[list[str], list[str]]] = []
        for t in tiles_in:
            if not isinstance(t, dict):
                ids = _ids_of(t)
                plan.append(([i for i in ids if _numeric(self._text([i], n))], [i for i in ids if not _numeric(self._text([i], n))]))
                continue
            vals = _ids_of(t.get("value_ids")) + _ids_of(t.get("value_id"))
            labs = _ids_of(t.get("label_ids")) + _ids_of(t.get("label_id"))
            extra = [i for i in _ids_of(t.get("ids")) if i not in vals and i not in labs]
            vals += [i for i in extra if _numeric(self._text([i], n))]
            labs += [i for i in extra if not _numeric(self._text([i], n))]
            plan.append((vals, labs))
        listed = {i for v, l in plan for i in v + l}
        rest = [i for i in block_ids(b) if i not in listed]
        rest_text = self._texts_of(rest, n)
        if rest_text:
            # no tile structure for these: each number is a tile, each other line goes with the nearest number
            nums = [p for p in rest_text if _numeric(p.text)]
            if not nums:
                plan.append(([], [p.id for p in rest_text]))
            else:
                groups = {p.id: ([p.id], []) for p in nums}
                for p in rest_text:
                    if p in nums:
                        continue
                    near = min(nums, key=lambda q: (q.center[0] - p.center[0]) ** 2 + (q.center[1] - p.center[1]) ** 2)
                    groups[near.id][1].append(p.id)
                plan += [groups[p.id] for p in nums]
        tiles, all_ids, pieces = [], [], []
        loose: list[Piece] = []
        for vals, labs in plan:
            vt, vo = self.take_all(vals, n, bid)
            lt, lo = self.take_all(labs, n, bid)
            if not vt and not lt:
                loose += vo + lo                         # (a tile of a picture or shape alone: kept below)
                continue
            tile: dict = {}
            label_text = collapse(" ".join(p.text for p in lt))
            if vt:
                tile["value"] = self.runs_of(vt, n, sec_id, role="text", emphasis=False, row_label=label_text or None,
                                             unit=self.meta["reporting_unit_canonical"], currency=self.meta.get("currency"))
            if lt:
                tile["label"] = self.runs_of(lt, n, sec_id, role="text", emphasis=False)
            imgs = [self._image_ref(p) for p in vo + lo if p.kind == "image"]
            if imgs:
                tile["images"] = imgs
            tiles.append(tile)
            all_ids += [p.id for p in vt + lt + vo + lo]
            pieces += vt + lt + vo + lo
        texts, others = self.take_all([i for i in block_ids(b) if i not in all_ids and i not in {p.id for p in loose}], n, bid)
        if texts:
            tiles.append({"label": self.runs_of(texts, n, sec_id, role="text", emphasis=False)})
            all_ids += [p.id for p in texts]
        # pictures the labels set as a tile of their own (an icon, an arrow) stay with the tiles, shown;
        # a bare shape is the tiles' decoration
        pics = [p for p in loose if p.kind == "image"]
        if pics:
            tiles.append({"images": [self._image_ref(p) for p in pics]})
            all_ids += [p.id for p in pics]
            pieces += pics
        others += [p for p in loose if p.kind != "image"]
        if not tiles:
            return None
        out = {"id": bid, "type": "kpi_tiles", "tiles": tiles, "ids": all_ids,
               "source": self._source(n, pieces + texts + others)}
        self._decor(out, others)
        return out

    # -------------------------------------------------------------- tables

    def _table(self, b: dict, n: int, sec_id: str, bid: str) -> dict | None:
        group = self._table_group(b, n, sec_id, bid, None, None)
        if not group["rows"] and not group["header_rows"]:
            # no cells: its words (if any) are a note; its shapes are decoration
            notes = group.get("notes") or []
            if notes:
                return {**notes[0], "id": bid, "role": "label", "ids": group["_ids"]}
            if group.get("decor_ids"):
                self.page_info[n]["decoration_ids"].extend(group["decor_ids"])
            return None
        ids = group.pop("_ids")
        out = {"id": bid, "type": "table", "columns": group.pop("_ncols"), "col_labels": group.pop("_labels"),
               "unit": group.pop("_unit"), "unit_source": group.pop("_unit_source"), "currency": group.pop("_currency"),
               "periods": group.pop("_periods"), "changes": group.pop("_changes")}
        notes = [c for c in b.get("note_columns") or () if isinstance(c, int) and 0 < c < out["columns"]]
        if notes:
            out["note_columns"] = notes                  # (a reference to the notes: no values)
        if group.get("_part_columns"):
            out["part_columns"] = group.pop("_part_columns")   # (cut from the column on their left)
        out["_xr"] = group.pop("_xr", None)
        out["_head0"] = group.pop("_head0", Counter())
        out.update({"page_groups": [group], "ids": ids, "source": dict(group["source"]), "crop_bbox": group["crop_bbox"],
                    "cut": group.get("cut", True),
                    "_head": group.pop("_head")})
        return out

    def _cells(self, rows_in: Any) -> list[list[tuple[list[str], int | None]]]:
        out = []
        for r in rows_in or []:
            if isinstance(r, dict):
                r = r.get("cells") or []
            row = []
            for c in r:
                span = max(1, as_int(c.get("colspan"), 1)) if isinstance(c, dict) and c.get("colspan") else None
                row.append((_ids_of(c), span))
            out.append(row)
        return out

    def _table_group(self, b: dict, n: int, sec_id: str, bid: str, inherit: dict | None, marker: dict | None) -> dict:
        hdr = self._cells(b.get("header_rows"))
        body = self._cells(b.get("rows"))
        given = {(as_int(x[0], -1), as_int(x[1], -1)): max(1, as_int(x[2], 1))
                 for x in b.get("header_spans") or [] if isinstance(x, (list, tuple)) and len(x) >= 3}
        # (a column whose cells hold things set apart, one with a figure: the columns printed there,
        # a text line printed over two of them cut at the word gap: word_parts)
        word_parts: dict[tuple[int, int], tuple[str, int, int]] = {}
        cut: list[int] = []
        split = None if inherit else self._word_columns(hdr, body, n, given, set(b.get("note_columns") or ()))
        if split is not None:
            hdr, body, word_parts, given, cut = split
        ncols = max([len(r) for r in body] + [sum(s or 1 for _, s in r) for r in hdr] + [0])
        regridded = False
        placed = None
        if inherit and any(len(r) != inherit["columns"] for r in body) and len(inherit.get("_xr") or ()) == inherit["columns"]:
            placed = self._place_in_columns(hdr, body, n, inherit["_xr"])
            if placed is not None:
                hdr, body, word_parts, given = placed
                ncols = inherit["columns"]
        if placed is None and inherit and any(len(r) != inherit["columns"] for r in body):
            regrid = self._regrid(body, hdr, n, inherit["columns"])
            if regrid is not None:
                body, ncols, regridded = regrid, inherit["columns"], True
                hdr = [[(ids, None) for ids, _ in r if self._texts_of(ids, n)] for r in hdr]
        if inherit:
            ncols = max(ncols, inherit["columns"])
        # each column's extent across the body rows
        xr: list[tuple | None] = [None] * ncols
        for ri, r in enumerate(body):
            for c, (ids, _) in enumerate(r):
                box = union([p.bbox for p in self._texts_of(ids, n)])
                if (ri, c) in word_parts:
                    pid, a, z = word_parts[(ri, c)]
                    box = union([w.bbox for w in self.pieces[pid].words[a:z]])
                if box:
                    xr[c] = union([xr[c], box])
        if regridded:
            given = {}
        spans = [self._given_spans(r, k, given, ncols) if any(key[0] == k for key in given) else self._spans(r, xr, ncols, n)
                 for k, r in enumerate(hdr)]
        own_labels = [""] * ncols
        for r in spans:
            for ids, start, span in r:
                txt = self._text(ids, n)
                texts = self._texts_of(ids, n)
                parts = self._header_parts(texts, [i for i in ids if not (i in self.pieces and self.pieces[i].is_text)],
                                           start, span, xr)
                for c in range(start, min(start + span, ncols)):
                    if parts:
                        a, z = parts[c - start]
                        txt = " ".join(w.text for w in texts[0].words[a:z])
                    own_labels[c] = collapse(f"{own_labels[c]} {txt}")
        labels = own_labels if hdr or not inherit else list(inherit["col_labels"]) + [""] * (ncols - len(inherit["col_labels"]))
        cap_ids = _ids_of(b.get("caption_ids")) + _ids_of(b.get("title_ids"))
        cap_ids += self._lines_above_cells(b, hdr, body, cap_ids, n)
        cap_text = self._text(cap_ids, n)
        unit, currency = detect_unit(cap_text)
        unit_source = "caption" if unit else None
        if not unit:
            unit, currency, note = header_unit(labels)
            unit_source = "caption" if unit else None
            if note:
                self.b.section_units.append(note)
        if cap_text:
            self.b.section_units.append(cap_text)
        if not unit and inherit:
            unit, currency, unit_source = inherit["unit"], inherit["currency"], inherit["unit_source"]
        if not unit:
            unit, unit_source = self.meta["reporting_unit_canonical"], "report_metadata"
        currency = currency or self.meta.get("currency")
        periods = [_period_from_label(lbl) for lbl in labels]
        changes = [_change_kind(lbl) for lbl in labels]
        ids_all: list[str] = []
        pieces: list[Piece] = []
        group: dict = {"page": n}
        if cut:
            group["_part_columns"] = cut
        if not inherit:
            group["_xr"] = list(xr)                      # (where its columns print: a continued page's lines go by them)
        if marker is not None:
            group["page_start"] = marker
        if cap_ids:
            caption, co = self.element(cap_ids, n, sec_id, bid, role="caption", emphasis=False, table_id=bid)
            if caption:
                group["caption"] = caption
                ids_all += caption["ids"]
                pieces += self._texts_of(caption["ids"], n)
            ids_all += [p.id for p in co]
        header_rows = []
        for r in spans:
            row = []
            for ids, start, span in r:
                texts, others = self.take_all(ids, n, bid)
                parts = self._header_parts(texts, others, start, span, xr)
                if parts:
                    # (one header line printed over several columns, a word group over each:
                    # each column's own header, the line's words cut where its columns are)
                    p = texts[0]
                    for a, z in parts:
                        cell = {"colspan": 1, **self.runs_of_words(p, p.words[a:z], n, sec_id, role="header",
                                                                   emphasis=False, colour=True, tok={"header": True},
                                                                   table_id=bid),
                                "part": [a, z]}
                        row.append(cell)
                    ids_all.append(p.id)
                    pieces += texts
                    continue
                cell = {"colspan": span, **(self.runs_of(texts, n, sec_id, role="header", emphasis=False, colour=True,
                                                         tok={"header": True}, table_id=bid)
                                            if texts else {"runs": [], "ids": []})}
                cell["ids"] = cell["ids"] + [p.id for p in others]
                ids_all += cell["ids"]
                pieces += texts + others
                row.append(cell)
            header_rows.append(row)
        rows = []
        part_taken: dict[str, bool] = {}
        for ri, r in enumerate(body):
            label_text = collapse(self._text(r[0][0], n)) if r else ""
            row_unit, row_cur = _row_unit(label_text, unit, currency or "")
            cells = []
            for c, (ids, _) in enumerate(r):
                if (ri, c) in word_parts:
                    # (a part of a text line printed over two columns: its words in this column)
                    pid, a, z = word_parts[(ri, c)]
                    p = self.pieces[pid]
                    if pid not in part_taken:
                        part_taken[pid] = self.take(pid, n, bid) is not None
                        if part_taken[pid]:
                            ids_all.append(pid)
                            pieces.append(p)
                    if not part_taken[pid]:
                        cells.append({"runs": [], "ids": []})        # (the line went elsewhere already)
                        continue
                    period = periods[c] if c < len(periods) else None
                    col_label = (labels[c] if c < len(labels) else "") or None
                    cell = {**self.runs_of_words(p, p.words[a:z], n, sec_id, role="cell", emphasis=False, colour=True,
                                                 tok={"table_cell": True}, table_id=bid, row_label=label_text or None,
                                                 col_label=col_label, period=period, unit=row_unit,
                                                 currency=row_cur or None), "part": [a, z]}
                    if c < len(changes) and changes[c]:
                        for x in cell["runs"]:
                            if "f" in x:
                                self.b.figures[x["f"]]["change"] = changes[c]
                    cells.append(cell)
                    continue
                texts, others = self.take_all(ids, n, bid)
                if not texts:
                    cell = {"runs": [], "ids": []}
                elif c == 0:
                    cell = self.runs_of(texts, n, sec_id, role="row_label", emphasis=False, colour=True, table_id=bid)
                else:
                    period = periods[c] if c < len(periods) else None
                    col_label = (labels[c] if c < len(labels) else "") or None
                    cell = self.runs_of(texts, n, sec_id, role="cell", emphasis=False, colour=True, tok={"table_cell": True},
                                        table_id=bid, row_label=label_text or None, col_label=col_label,
                                        period=period, unit=row_unit, currency=row_cur or None)
                    if c < len(changes) and changes[c]:
                        for x in cell["runs"]:
                            if "f" in x:
                                self.b.figures[x["f"]]["change"] = changes[c]
                imgs = [self._image_ref(p) for p in others if p.kind == "image"]
                if imgs:
                    cell["images"] = imgs
                cell["ids"] = cell["ids"] + [p.id for p in others]
                ids_all += cell["ids"]
                pieces += texts + others
                cells.append(cell)
            name_words = [w for p in self._texts_of(r[0][0], n) for w in p.words] if r else []
            rows.append({"cells": cells, "label_text": label_text,
                         **({"title": True} if name_words and _numbered_title_words(name_words) else {})})
        # (rows mostly named by numbered titles are a numbered list of items, not notes titled in one table)
        if 2 * sum(1 for row in rows if row.get("title")) > len(rows):
            for row in rows:
                row.pop("title", None)
        # pieces of the block in no cell (its rules, fills, a stray word): decoration, or a note under the table
        rest = [i for i in block_ids(b) if i not in ids_all and i not in self.used]
        texts, others = self.take_all(rest, n, bid)
        if texts:
            group["notes"] = [{"id": f"{bid}n{n}", "type": "paragraph", "role": "note",
                               **self.runs_of(texts, n, sec_id, role="text"), "source": self._source(n, texts)}]
            ids_all += [p.id for p in texts]
        if others:
            group["decor_ids"] = [p.id for p in others]
            ids_all += [p.id for p in others]
        group.update({"header_rows": header_rows, "rows": rows,
                      "source": self._source(n, pieces + texts + others), **dict(zip(("crop_bbox", "cut"), self._cut(ids_all, n, graphic=False))),
                      # (this page's own columns: a header's spans can be read otherwise page to page)
                      "col_labels": labels, "periods": [p.as_json() if p else None for p in periods], "changes": changes})
        if not header_rows and inherit:
            group["repeat_header"] = True            # the PDF printed no header here: the first group's is shown
        group.update({"_ids": ids_all, "_ncols": ncols, "_labels": labels, "_unit": unit, "_unit_source": unit_source,
                      "_currency": currency, "_periods": [p.as_json() if p else None for p in periods],
                      "_changes": changes, "_xr": xr,
                      "_head": _head_words(self._text(ids, n) for r in spans for ids, _, _ in r),
                      "_head0": _head_words(self._text(ids, n) for r in spans for ids, start, _ in r if start == 0)})
        return group

    def _lines_above_cells(self, b: dict, hdr: list, body: list, taken: list[str], n: int) -> list[str]:
        """A table block's own text lines in no cell, printed above all its cells (its unit, "(₹ in
        Crores)", set over the header's corner): they read before the table, with its caption,
        not as a note under it."""
        in_cells = {i for r in hdr + body for ids, _ in r for i in ids}
        cells = [p.bbox for i in in_cells if (p := self.pieces.get(i)) is not None and p.page == n]
        if not cells:
            return []
        top = min(bb[1] for bb in cells)
        out = []
        for i in block_ids(b):
            p = self.pieces.get(i)
            if i in in_cells or i in taken or p is None or p.page != n or not p.is_text or i in self.used:
                continue
            if p.bbox[3] <= top + 0.5:
                out.append(i)
        return out

    def _word_columns(self, hdr: list, body: list, n: int, given: dict, notes: set = frozenset()) -> tuple | None:
        """The columns a table prints where the labels' column holds things set apart: in a body
        column after the first, the words of its rows (in rows of two filled cells or more, as
        tables.py reads columns) stand in bands parted by a gap wider than half the table's median
        type size (wider than any space between two words of a line), and a cell holds words of two
        of those bands or more, one of them a figure (an item and its subtotal printed as one text
        line, "324.21 19736.95"; a value and the next breakdown's label, "+1,550 台数・構成"; two
        lines of two columns in one cell). Each such column becomes its bands' columns: a line
        wholly in one band goes to it, a line over several is cut at its word gaps, each part in its
        band (`parts`: (row, column) -> (piece, first word, end word)); the header lines over the
        column go each to the band they stand over when they stand side by side over them, else
        span its new columns. Real word boxes only (words cut from a line's box are evenly
        spaced); a Note column (`notes`) is never cut. (header rows, body rows, parts, header spans,
        the columns cut from the one on their left) or None when nothing is cut."""
        ncols = max((len(r) for r in body), default=0)
        sizes = [p.size for r in body for ids, _ in r for p in self._texts_of(ids, n) if p.size]
        if ncols < 2 or not sizes:
            return None
        gap = 0.5 * statistics.median(sizes)

        def real(p: Piece) -> bool:
            given_words = p.data.get("words") if isinstance(p.data, dict) else None
            return bool(given_words) and squash("".join(w.text for w in p.words)) == squash(p.text)

        def band_of(w, bands) -> int:
            hit = [j for j, (a, z) in enumerate(bands) if w.bbox[0] < z and w.bbox[2] > a]
            if hit:
                return hit[0]
            cx = (w.bbox[0] + w.bbox[2]) / 2
            return min(range(len(bands)), key=lambda j: min(abs(cx - bands[j][0]), abs(cx - bands[j][1])))
        plan: dict[int, list[tuple[float, float]]] = {}
        for c in range(1, ncols):
            if c in notes:
                continue
            cells = [self._texts_of(r[c][0], n) if c < len(r) else [] for r in body]
            if any(not real(p) for texts in cells for p in texts):
                continue
            spans = sorted((w.bbox[0], w.bbox[2]) for r, texts in zip(body, cells)
                           if sum(1 for ids, _ in r if self._texts_of(ids, n)) >= 2 for p in texts for w in p.words)
            if not spans:
                continue
            bands = [list(spans[0])]
            for x0, x1 in spans[1:]:
                if x0 - bands[-1][1] > gap:
                    bands.append([x0, x1])
                else:
                    bands[-1][1] = max(bands[-1][1], x1)
            if len(bands) < 2:
                continue
            bands = [(a, z) for a, z in bands]
            for texts in cells:
                per: dict[int, list[str]] = {}
                for p in texts:
                    for w in p.words:
                        per.setdefault(band_of(w, bands), []).append(w.text)
                if len(per) >= 2 and any(has_digit(" ".join(v)) for v in per.values()):
                    plan[c] = bands
                    break
        if not plan:
            return None
        start, at = [], 0
        for c in range(ncols):
            start.append(at)
            at += len(plan.get(c, [None]))
        width = [len(plan.get(c, [None])) for c in range(ncols)]
        new_body, parts = [], {}
        for ri, r in enumerate(body):
            row: list = [([], None) for _ in range(at)]
            for c, (ids, span) in enumerate(r):
                if c not in plan:
                    row[start[c]] = (ids, span)
                    continue
                bands = plan[c]
                cell_ids: list[list[str]] = [[] for _ in bands]
                for i in ids:
                    p = self.pieces.get(i)
                    if p is None or p.page != n or not p.is_text:
                        cell_ids[0].append(i)                 # (not a text line: in the first part)
                        continue
                    where = [band_of(w, bands) for w in p.words]
                    if len(set(where)) == 1:
                        cell_ids[where[0]].append(i)
                        continue
                    if where != sorted(where):
                        return None                           # (a line read out of its columns' order)
                    for j in sorted(set(where)):
                        a, z = where.index(j), len(where) - where[::-1].index(j)
                        if cell_ids[j] or (ri, start[c] + j) in parts:
                            return None                       # (a part shares its column with another line)
                        parts[(ri, start[c] + j)] = (i, a, z)
                for j, got in enumerate(cell_ids):
                    if got and (ri, start[c] + j) in parts:
                        return None
                    row[start[c] + j] = (got, None)
            new_body.append(row)
        def placed(k: int, r: list):
            """A header row's cells as (cell, first column, columns it covers), or None for a row
            placed by its lines' x (the new columns place it)."""
            if not any(s for _, s in r) and len(r) < ncols and not any(key[0] == k for key in given):
                return None
            out, c = [], 0
            for ids, span in r:
                if c >= ncols:
                    break
                out.append((ids, c, given.get((k, c), span or 1)))
                c += max(1, span or 1) if (k, c) not in given else 1
            return out

        def band_each(ids: list[str], bands) -> list[int] | None:
            """The band each header line stands over; None when one stands over two of them."""
            out = []
            for i in ids:
                p = self.pieces.get(i)
                if p is None or p.page != n or not p.is_text:
                    return None
                hit = [j for j, (a, z) in enumerate(bands) if p.bbox[0] < z and p.bbox[2] > a]
                if len(hit) > 1:
                    return None
                out.append(hit[0] if hit else band_of(p, bands))
            return out
        # a cut column's own header lines (cells over it alone) set side by side over its bands, each
        # over one ("General Reserve" "Subsidy Reserve" "Retained Earnings"): each line goes to its
        # band; else (a line over two bands: one header over them all) the header spans them all
        rows = [placed(k, r) for k, r in enumerate(hdr)]
        apart: dict[tuple[int, int], list[int]] = {}
        for c, bands in plan.items():
            own = {(k, c): band_each(ids, bands) for k, cells in enumerate(rows) if cells
                   for ids, c0, cover in cells if c0 == c and cover == 1 and ids}
            if own and all(v is not None for v in own.values()) and len({j for v in own.values() for j in v}) >= 2:
                apart.update(own)
        # each new column's extent and whether it holds words (not figures)
        ext: list = [None] * at
        said: list[list[str]] = [[] for _ in range(at)]
        for ri, r in enumerate(new_body):
            for j, (ids, _s) in enumerate(r):
                if (ri, j) in parts:
                    pid, a, z = parts[(ri, j)]
                    ws = self.pieces[pid].words[a:z]
                    bx, words = union([w.bbox for w in ws]), " ".join(w.text for w in ws)
                else:
                    ps = self._texts_of(ids, n)
                    bx, words = union([p.bbox for p in ps]), " ".join(p.text for p in ps)
                if bx:
                    ext[j] = union([ext[j], bx])
                    said[j].append(words)
        # (a column of words: most of its filled cells hold letters and no figure; a dash is no word)
        worded = [bool(t) and 2 * sum(1 for x in t if not has_digit(x) and any(ch.isalpha() for ch in x)) > len(t)
                  for t in said]

        def groups(cells: list) -> list[tuple[list[str], int, int]] | None:
            """A header row whose every header stands over a column of words (a breakdown's name
            over its items, "*2 内訳"): each header heads that column and the columns of figures
            after it, up to the next header (its items' values), as printed; else None."""
            heads = []
            for ids, _c, _cover in cells:
                texts = self._texts_of(ids, n) if ids else []
                if not texts:
                    continue
                hb = union([p.bbox for p in texts])
                cx = (hb[0] + hb[2]) / 2
                inside = [j for j in range(at) if ext[j] and ext[j][0] <= cx <= ext[j][2]]
                j = inside[0] if inside else min((j for j in range(at) if ext[j]), default=None,
                                                 key=lambda j: min(abs(cx - ext[j][0]), abs(cx - ext[j][2])))
                if j is None or not worded[j]:
                    return None
                heads.append((ids, j))
            if len(heads) < 2 or len({j for _ids, j in heads}) < len(heads):
                return None
            heads.sort(key=lambda h: h[1])
            out = []
            for m, (ids, j) in enumerate(heads):
                end = heads[m + 1][1] if m + 1 < len(heads) else at
                span = 1
                while j + span < end and ext[j + span] and not worded[j + span]:
                    span += 1
                out.append((ids, j, span))
            return out

        new_hdr, new_given = [], {}
        for k, (r, cells) in enumerate(zip(hdr, rows)):
            if cells is None:
                new_hdr.append(r)
                continue
            row = [([], None) for _ in range(at)]
            heads = None if any((k, c) in apart for _ids, c, _cv in cells) else groups(cells)
            if heads is not None:
                # (a breakdown's names over its items: each over its items and their values)
                for ids, j, span in heads:
                    row[j] = (ids, None)
                    if span > 1:
                        new_given[(k, j)] = span
                new_hdr.append(row)
                continue
            for ids, c, cover in cells:
                if (k, c) in apart:
                    for i, j in zip(ids, apart[(k, c)]):
                        row[start[c] + j] = (row[start[c] + j][0] + [i], None)
                    continue
                row[start[c]] = (ids, None)
                total = sum(width[c:c + cover])
                if total > 1 and ids:
                    new_given[(k, start[c])] = total
            new_hdr.append(row)
        # (the columns cut from the one on their left: parts of one column the labels read)
        cut = sorted(start[c] + j for c, bands in plan.items() for j in range(1, len(bands)))
        return new_hdr, new_body, parts, new_given, cut

    @staticmethod
    def _header_parts(texts: list[Piece], others: list, start: int, span: int, xr: list) -> list[tuple[int, int]] | None:
        """A header cell over several columns that is ONE text line whose words stand each over
        one of those columns ("Standalone Consolidated" set as one line, "Standalone" over the
        first column's figures, "Consolidated" over the second's): the word ranges, one per column.
        Every word's middle must lie within its own column's figures' extent (a heading centred
        over its columns, with a word over the gap between them, stays one spanning cell), and
        every column gets a word; a line with a word over that gap may still be the columns' own
        headers joined into one line (_headers_on_one_line). None otherwise."""
        if span < 2 or len(texts) != 1 or others or start + span > len(xr):
            return None
        cols = xr[start:start + span]
        words = texts[0].words
        if any(c is None for c in cols) or len(words) < span:
            return None
        where = []
        for w in words:
            cx = (w.bbox[0] + w.bbox[2]) / 2
            hit = [k for k, c in enumerate(cols) if c[0] <= cx <= c[2]]
            if len(hit) != 1:
                return Assembler._headers_on_one_line(words, cols)
            where.append(hit[0])
        if where != sorted(where) or set(where) != set(range(span)):
            return None
        return [(where.index(k), len(where) - where[::-1].index(k)) for k in range(span)]

    @staticmethod
    def _headers_on_one_line(words: list, cols: list) -> list[tuple[int, int]] | None:
        """Columns' own headers the text layer joined into one line ("6 Months Twelve Months", each
        column's words wider than its figures, a word over the gap between them): the line is cut at
        the word gap over each gap between the columns' figures (the widest there), when each such
        gap is at least HEADER_GAP times every other word gap of the line (two headers stand
        farther apart than the words of one) and each part is centred over its own column's
        figures. The word ranges, one per column; None otherwise."""
        gaps = [words[i + 1].bbox[0] - words[i].bbox[2] for i in range(len(words) - 1)]
        cuts = []
        for k in range(len(cols) - 1):
            a, z = cols[k][2], cols[k + 1][0]
            over = [i for i, g in enumerate(gaps) if min(words[i + 1].bbox[0], z) - max(words[i].bbox[2], a) > 0]
            if not over:
                return None
            cuts.append(max(over, key=lambda i: gaps[i]))
        rest = [g for i, g in enumerate(gaps) if i not in cuts]
        if cuts != sorted(set(cuts)) or not rest or any(gaps[i] < HEADER_GAP * max(rest) for i in cuts):
            return None
        parts = list(zip([0] + [i + 1 for i in cuts], [i + 1 for i in cuts] + [len(words)]))
        for (a, z), c in zip(parts, cols):
            mid = (words[a].bbox[0] + words[z - 1].bbox[2]) / 2
            if not c[0] <= mid <= c[2]:
                return None
        return parts

    def runs_of_words(self, piece: Piece, words: list, page: int, sec_id: str, *, role: str = "text",
                      emphasis: bool = True, tok: dict | None = None, **kw) -> dict:
        """runs_of for some of one piece's words (a part of a line: _header_parts)."""
        before = set(self.b.figures)
        runs = self.b.emphasised_runs(words, page, tok=tok, emphasis=emphasis, section_id=sec_id, role=role, **kw) \
            if words else []
        for fid in self.b.figures.keys() - before:
            self.piece_figs.setdefault(piece.id, []).append(fid)
        return {"runs": runs, "ids": [piece.id]}

    def _given_spans(self, row: list, k: int, given: dict, ncols: int) -> list[tuple[list[str], int, int]]:
        """A header row as the label's header_spans set it ([row, column, bands]: a line printed
        over several column bands, tables.py): each spanning cell takes the empty cells it covers."""
        out, c = [], 0
        while c < len(row):
            ids, _ = row[c]
            span = min(given.get((k, c), 1), max(1, ncols - c))
            if span > 1 and any(row[j][0] for j in range(c + 1, min(c + span, len(row)))):
                span = 1                                 # (it would cover a filled cell)
            out.append((ids, c, span))
            c += span
        return out

    def _place_in_columns(self, hdr: list, body: list, n: int, xr: list) -> tuple | None:
        """A continued page's lines set in the table's own columns by where they print, when the
        labels cut its cells otherwise (two of the table's columns read as one): the table's columns
        as its first page sets them out (`xr`, each column's extent), each line in the column under
        its middle, a line printed over two of them cut at its word gaps (real word boxes, as
        _word_columns cuts them), its header lines each over the columns under it (a line over
        several spans them). A row's name stays in the names' column. (header rows, body rows, word
        parts, header spans), or None when the page's lines don't print where the table's columns
        do (another layout: _regrid's own bands then)."""
        ncols = len(xr)
        sizes = [p.size or (p.bbox[3] - p.bbox[1]) for r in body for ids, _ in r for p in self._texts_of(ids, n)]
        if ncols < 2 or not xr[0] or not sizes:
            return None
        slack = statistics.median(sizes)
        # (a page set further left or right than the table's first page, as facing pages' margins
        # are: the names' left edge and the last column's right edge move by the same amount, and
        # the columns move with them; edges that move apart are another layout)
        names = [p for r in body for ids, _ in r[:1] for p in self._texts_of(ids, n)]
        rest = [p for r in body for ids, _ in r[1:] for p in self._texts_of(ids, n)]
        last = max((c[2] for c in xr[1:] if c), default=None)
        if not names or not rest or last is None:
            return None
        dl, dr = min(p.bbox[0] for p in names) - xr[0][0], max(p.bbox[2] for p in rest) - last
        if abs(dl - dr) > slack:
            return None
        dx = (dl + dr) / 2
        xr = [(c[0] + dx, c[1], c[2] + dx, c[3]) if c else c for c in xr]

        def column(x0: float, x1: float) -> int | None:
            mid = (x0 + x1) / 2
            near = [(0.0 if c[0] <= mid <= c[2] else min(abs(mid - c[0]), abs(mid - c[2])), k)
                    for k, c in enumerate(xr) if k and c]
            k = min(near)[1] if near else None
            return k if k is not None and min(near)[0] <= slack else None

        def real(p: Piece) -> bool:
            given_words = p.data.get("words") if isinstance(p.data, dict) else None
            return bool(given_words) and squash("".join(w.text for w in p.words)) == squash(p.text)
        new_body, parts = [], {}
        for ri, r in enumerate(body):
            cells: list[list[str]] = [[] for _ in range(ncols)]
            for c, (ids, _s) in enumerate(r):
                for i in ids:
                    p = self.pieces.get(i)
                    if c == 0 or p is None or p.page != n or not p.is_text:
                        cells[0 if c == 0 else (column(p.bbox[0], p.bbox[2]) or 0) if p is not None else 0].append(i)
                        continue
                    where = [column(w.bbox[0], w.bbox[2]) for w in p.words] or [column(p.bbox[0], p.bbox[2])]
                    if any(k is None for k in where):
                        return None                       # (printed where the table has no column)
                    if len(set(where)) == 1 or not real(p):
                        k = where[0] if len(set(where)) == 1 else column(p.bbox[0], p.bbox[2])
                        if k is None or (ri, k) in parts:
                            return None
                        cells[k].append(i)
                        continue
                    if where != sorted(where):
                        return None
                    for k in sorted(set(where)):
                        a, z = where.index(k), len(where) - where[::-1].index(k)
                        if cells[k] or (ri, k) in parts:
                            return None                   # (a part shares its column with another line)
                        parts[(ri, k)] = (i, a, z)
            new_body.append([(ids, None) for ids in cells])
        new_hdr, new_given = [], {}
        for k, r in enumerate(hdr):
            row = [([], None) for _ in range(ncols)]
            cells: list[list] = []          # [first column, last column, ids]: lines over shared columns are one cell
            for ids, _s in r:
                for i in ids:
                    p = self.pieces.get(i)
                    if p is None or p.page != n or not p.is_text:
                        continue
                    under = [c for c in range(1, ncols) if xr[c] and p.bbox[0] - 2 <= (xr[c][0] + xr[c][2]) / 2 <= p.bbox[2] + 2]
                    if not under:
                        j = column(p.bbox[0], p.bbox[2])
                        under = [j] if j is not None else [0]
                    cells.append([min(under), max(under), [i]])
            joined = True
            while joined:                   # (a unit line stacked under its year over both its columns)
                joined = False
                for a in range(len(cells)):
                    for b in range(a + 1, len(cells)):
                        if cells[a][0] <= cells[b][1] and cells[b][0] <= cells[a][1]:
                            cells[a] = [min(cells[a][0], cells[b][0]), max(cells[a][1], cells[b][1]), cells[a][2] + cells[b][2]]
                            del cells[b]
                            joined = True
                            break
                    if joined:
                        break
            for first, last, ids in cells:
                row[first] = (row[first][0] + ids, None)
                if last > first:
                    new_given[(k, first)] = max(new_given.get((k, first), 1), last - first + 1)
            new_hdr.append(row)
        return new_hdr, new_body, parts, new_given

    def _regrid(self, body: list, hdr: list, n: int, ncols: int) -> list | None:
        """A continued page's rows set out in the table's columns when the label cut this page's
        cells otherwise (a column left out, two run together): the page's own column bands and
        each line's band come from tables.py (the one column rule: where the rows print, cut where
        a gap stays empty all the way down). The page's bands are the table's last columns, its
        first band the names'."""
        from app.v2 import tables
        box = {p.id: list(p.bbox) for p in self.pages[n]["pieces"].values() if p.is_text}
        size = {pid: (self.pieces[pid].size or (b[3] - b[1]) or 1.0) for pid, b in box.items()}
        bands = tables._bands([[ids for ids, _ in r] for r in body], box, size)
        if len(bands) < 2 or len(bands) > ncols:
            return None
        first = ncols - len(bands)
        out = []
        for r in body:
            cells: list[list[str]] = [[] for _ in range(ncols)]
            for ids, _ in r:
                for pid in ids:
                    if pid not in box:
                        cells[0].append(pid)
                        continue
                    k = tables._band_of(box[pid], bands)[0]
                    cells[0 if k == 0 else first + k].append(pid)
            out.append([(ids, None) for ids in cells])
        return out

    def _spans(self, row: list[tuple[list[str], int | None]], xr: list, ncols: int, n: int) -> list[tuple[list[str], int, int]]:
        """A header row's cells as (ids, first column, columns spanned): given spans, else each
        cell spans the body columns whose centres lie under it; a gap before or after it is an
        empty cell of its own."""
        if any(s for _, s in row) or len(row) >= ncols:
            out, pos = [], 0
            for ids, s in row:
                out.append((ids, pos, s or 1))
                pos += s or 1
            return out
        cols = []
        for ids, _ in row:
            box = union([p.bbox for p in self._texts_of(ids, n)])
            cs = [c for c in range(ncols) if xr[c] and box and box[0] - 2 <= (xr[c][0] + xr[c][2]) / 2 <= box[2] + 2]
            cols.append(cs)
        if any(not cs for (ids, _), cs in zip(row, cols) if self._texts_of(ids, n)) or not any(cols):
            gap = ncols - len(row)
            return [([], 0, gap)] + [(ids, gap + k, 1) for k, (ids, _) in enumerate(row)] if gap > 0 else \
                [(ids, k, 1) for k, (ids, _) in enumerate(row)]
        out, pos = [], 0
        for (ids, _), cs in zip(row, cols):
            if not cs:
                cs = [pos]
            start, end = max(min(cs), pos), max(max(cs), pos)
            if start > pos:
                out.append(([], pos, start - pos))
            out.append((ids, start, end - start + 1))
            pos = end + 1
        if pos < ncols:
            out.append(([], pos, ncols - pos))
        return out

    # -------------------------------------------------------------- charts, diagrams, images

    def _match_label(self, label: str, pool: list[Piece]) -> Piece | None:
        want = norm_title(label)
        if not want:
            return None
        for p in pool:
            if norm_title(p.text) == want:
                return p
        return None

    def _combo_bar_labels(self, chart: dict, texts: list[dict]) -> list[dict]:
        """Promote a complete row of printed bar values aligned to the categories of a combo chart.

        Some readings place the line's percentages in points and leave the amounts inside the bars
        as loose words. Require a distinct category under every amount and a percentage above it in
        the same column. Leave incomplete or ambiguous rows as printed text.
        """
        cats, points = chart["categories"], chart["points"]
        if chart["chart_kind"] != "combo_bar_line" or chart["series"] or len(cats) < 2 or len(points) != len(cats):
            return texts
        lines = {p["category"]: p for p in points if p.get("source") == "text_layer"
                 and self.b.figures.get(p.get("figure"), {}).get("kind") == "percent"}
        if len(lines) != len(cats) or any(len(c.get("ids", [])) != 1 for c in cats):
            return texts
        axes = [self.pieces[c["ids"][0]].bbox for c in cats]
        bars = {}
        for text in texts:
            runs = text["runs"]
            if len(runs) != 1 or len(text["ids"]) != 1:
                continue
            fid = runs[0].get("f")
            figure = self.b.figures.get(fid, {})
            if figure.get("kind") != "number":
                continue
            pid = text["ids"][0]
            box = self.pieces[pid].bbox
            x = (box[0] + box[2]) / 2
            matches = [i for i, axis in enumerate(axes) if axis[0] <= x <= axis[2] and box[3] <= axis[1]]
            if len(matches) != 1 or matches[0] in bars:
                return texts
            i = matches[0]
            line_box = self.b.figures[lines[i]["figure"]]["source"]["bbox"]
            line_x = (line_box[0] + line_box[2]) / 2
            if not (axes[i][0] <= line_x <= axes[i][2] and line_box[3] <= box[1]):
                return texts
            bars[i] = (box, {"category": i, "series": 0, "value": figure["raw"], "figure": fid,
                             "source": "text_layer", "value_id": pid, **text})
        if len(bars) != len(cats):
            return texts
        boxes = [box for box, _ in bars.values()]
        if max(box[1] for box in boxes) >= min(box[3] for box in boxes):
            return texts
        chart["series"] = [{"name": "", "runs": [], "kind": kind} for kind in ("bar", "line")]
        chart["points"] = []
        for i, category in enumerate(cats):
            amount = bars[i][1]
            self.b.figures[amount["figure"]].update(role="chart_label", row_label=category["name"])
            chart["points"].extend([amount, {**lines[i], "series": 1}])
        promoted = {p["value_id"] for _, p in bars.values()}
        return [text for text in texts if text["ids"][0] not in promoted]

    def _chart(self, b: dict, n: int, sec_id: str, bid: str) -> dict | None:
        ids = block_ids(b)
        region = self._region(b, n, ("drawing", "image")) or union(
            [self.pieces[i].bbox for i in ids if i in self.pieces and self.pieces[i].page == n])
        out: dict = {"id": bid, "type": "chart", "chart_kind": str(b.get("chart_kind") or "other_chart")}
        if b.get("description"):
            out["description"] = str(b["description"])
        all_ids: list[str] = []
        pieces: list[Piece] = []
        title_ids = _ids_of(b.get("title_ids"))
        if title_ids:
            el, oth = self.element(title_ids, n, sec_id, bid, role="caption", emphasis=False, table_id=bid)
            if el:
                out["title"] = el
                all_ids += el["ids"]
                pieces += self._texts_of(el["ids"], n)
            all_ids += [p.id for p in oth]
        unit = str(b.get("unit") or "")
        if unit:
            out["unit"] = unit if not has_digit(unit) else {"model_runs": self.model_runs(unit, n, sec_id, region, role="chart_axis", table_id=bid)}
        points_in = [p for p in b.get("points") or [] if isinstance(p, dict)]
        # a point's value_id holds only when that piece prints the value
        good: dict[int, str] = {}
        for k, p in enumerate(points_in):
            vid = str(p.get("value_id")) if p.get("value_id") else None
            piece = self.pieces.get(vid or "")
            if piece and piece.page == n and piece.is_text and prints_value(piece.words, piece.text, str(p.get("value") or "")):
                good[k] = vid  # type: ignore[assignment]
        value_ids = set(good.values())
        free = [p for p in self._texts_of(ids, n) if p.id not in self.used and p.id not in value_ids]
        # series and categories: the chart's own words where it prints them, else the model's reading
        series_names = [str(s) for s in b.get("series") or []]
        for p in points_in:
            if p.get("series") not in (None, "") and str(p["series"]) not in series_names:
                series_names.append(str(p["series"]))
        cat_names: list[str] = []
        for p in points_in:
            lab = str(p.get("label") if p.get("label") is not None else "")
            if lab not in cat_names:
                cat_names.append(lab)

        def entry(name: str, role: str) -> dict:
            hit = self._match_label(name, free)
            if hit is not None:
                free.remove(hit)
                el, _ = self.element([hit.id], n, sec_id, bid, role=role, emphasis=False, tok={"header": True}, table_id=bid)
                if el:
                    all_ids.extend(el["ids"])
                    pieces.append(hit)
                    return {"name": name, **el}
            return {"name": name, "model_runs": self.model_runs(name, n, sec_id, region, role=role, header=True, table_id=bid),
                    "from_picture": True}
        out["categories"] = [entry(c, "chart_axis") for c in cat_names]
        out["series"] = [entry(s, "chart_axis") for s in series_names]
        points = []
        for k, p in enumerate(points_in):
            lab = str(p.get("label") if p.get("label") is not None else "")
            ser = str(p["series"]) if p.get("series") not in (None, "") else None
            val = str(p.get("value") if p.get("value") is not None else "")
            pt: dict = {"category": cat_names.index(lab), "series": series_names.index(ser) if ser is not None else None,
                        "value": val}
            vid = good.get(k)
            claimed = str(p.get("value_id")) if p.get("value_id") else None
            if claimed and vid is None:
                # the label named a piece that doesn't print the value: the chart piece that does, if any
                pt["labelled_value_id"] = claimed
                hit = next((q for q in free if q.id not in self.used and prints_value(q.words, q.text, val)), None)
                if hit is not None:
                    free.remove(hit)
                    vid = hit.id
            el = None
            if vid:
                el, _ = self.element([vid], n, sec_id, bid, role="chart_label", emphasis=False, table_id=bid,
                                     row_label=lab or None, col_label=ser)
            if el:
                figs = [x["f"] for x in el["runs"] if "f" in x]
                fid = next((f for f in figs if same_value(val, self.b.figures[f]["raw"])), figs[0] if figs else None)
                pt.update({"figure": fid, "source": "text_layer", "value_id": vid, **el})
                all_ids += el["ids"]
                pieces += self._texts_of(el["ids"], n)
            elif vid and self.piece_figs.get(vid):
                figs = self.piece_figs[vid]
                fid = next((f for f in figs if same_value(val, self.b.figures[f]["raw"])), figs[0])
                pt.update({"figure": fid, "source": "text_layer", "value_id": vid, "shared": True})
            else:
                runs = self.model_runs(val, n, sec_id, region, role="chart_label", table_id=bid,
                                       row_label=lab or None, col_label=ser)
                fid = next((x["f"] for x in runs if "f" in x), None)
                pt.update({"figure": fid, "source": "picture", "value_id": None, "model_runs": runs})
            points.append(pt)
        out["points"] = points
        # its notes and source lines, as the model marks them
        note_ids = _ids_of(b.get("note_ids"))
        if note_ids:
            el, oth = self.element(note_ids, n, sec_id, bid, role="text")
            if el:
                out["notes"] = [{"id": f"{bid}n{n}", "type": "paragraph", "role": "note", **el,
                                 "source": self._source(n, self._texts_of(el["ids"], n))}]
                all_ids += el["ids"]
                pieces += self._texts_of(el["ids"], n)
            all_ids += [p.id for p in oth]
        # every other word on the chart (axis ticks, a legend, a callout, data labels no point names)
        texts = []
        for p in self._texts_of(ids, n):
            if p.id in self.used:
                continue
            el, _ = self.element([p.id], n, sec_id, bid, role="chart_axis", emphasis=False, table_id=bid)
            if el:
                texts.append(el)
                all_ids += el["ids"]
                pieces.append(p)
        texts = self._combo_bar_labels(out, texts)
        if texts:
            out["texts"] = texts
        _, others = self.take_all(ids, n, bid)
        imgs = [self._image_ref(p) for p in others if p.kind == "image"]
        if imgs:
            out["images"] = imgs
        decor = [p.id for p in others if p.kind != "image"]
        if decor:
            out["decor_ids"] = decor
        all_ids += [p.id for p in others]
        if not all_ids and not points:
            return None
        out["ids"] = all_ids
        out["source"] = {"page": n, "bbox": _bbox(region) if region else self._source(n, pieces)["bbox"]}
        out["crop_bbox"], out["cut"] = self._cut(all_ids, n)
        return out

    def _diagram(self, b: dict, n: int, sec_id: str, bid: str) -> dict | None:
        out: dict = {"id": bid, "type": "diagram", "diagram_kind": str(b.get("diagram_kind") or "other_diagram")}
        if b.get("description"):
            out["description"] = str(b["description"])
        all_ids: list[str] = []
        pieces: list[Piece] = []
        title_ids = _ids_of(b.get("title_ids"))
        if title_ids:
            el, oth = self.element(title_ids, n, sec_id, bid, role="heading", emphasis=False)
            if el:
                out["title"] = el
                all_ids += el["ids"]
                pieces += self._texts_of(el["ids"], n)
            all_ids += [p.id for p in oth]
        nodes = []
        for k, node in enumerate(b.get("nodes") or []):
            texts, others = self.take_all(_ids_of(node), n, bid)
            if not texts and not others:
                continue
            nd: dict = {"index": k, **(self.runs_of(texts, n, sec_id, role="text") if texts else {"runs": [], "ids": []})}
            imgs = [self._image_ref(p) for p in others if p.kind == "image"]
            if imgs:
                nd["images"] = imgs
            nd["ids"] = nd["ids"] + [p.id for p in others]
            nodes.append(nd)
            all_ids += nd["ids"]
            pieces += texts + others
        out["nodes"] = nodes
        if b.get("edges"):
            out["edges"] = b["edges"]
        texts = []
        for p in self._texts_of(block_ids(b), n):
            if p.id in self.used:
                continue
            el, _ = self.element([p.id], n, sec_id, bid, role="text")
            if el:
                texts.append(el)
                all_ids += el["ids"]
                pieces.append(p)
        if texts:
            out["texts"] = texts
        _, others = self.take_all(block_ids(b), n, bid)
        if not all_ids and not others:
            return None
        out["ids"] = all_ids
        self._decor(out, others)
        out["source"] = self._source(n, pieces + others)
        out["crop_bbox"], out["cut"] = self._cut(out["ids"], n)
        parts = self._parts(b, out, n, sec_id)
        if parts:
            out["parts"] = parts
        return out

    def _parts(self, b: dict, out: dict, n: int, sec_id: str) -> list[dict]:
        """A diagram's words as its parts, in reading order, for the page to carry as text: each
        part's name (`label`) and what it says (`text`, one entry per item), as runs of its own lines.
        The reading's parts (label.apply_parts) where it gave them for at least half of the diagram's
        lines; else its nodes as read: a node whose first lines are bold and the rest plain is named by
        those lines, any other node is its words. Its numbers are the figures its nodes and words
        already show (never new ones); [] when one can't be matched."""
        own = [i for nd in out.get("nodes") or [] for i in nd.get("ids") or []
               if i in self.pieces and self.pieces[i].is_text and self.pieces[i].page == n]
        loose = [i for t in out.get("texts") or [] for i in t.get("ids") or []]
        mine = set(own) | set(loose)
        given: list[tuple[list[str], list[list[str]]]] = []
        seen: set[str] = set()
        for pt in b.get("parts") or []:
            if not isinstance(pt, dict):
                continue
            label = [i for i in _ids_of(pt.get("label_ids")) if i in mine and i not in seen]
            seen.update(label)
            items = []
            for it in pt.get("items") or []:
                ids = [i for i in _ids_of(it) if i in mine and i not in seen]
                seen.update(ids)
                if ids:
                    items.append(ids)
            if label or items:
                given.append((label, items))
        if not given or 2 * len(seen) < len(mine):
            given = []
            for nd in out.get("nodes") or []:
                ids = [i for i in nd.get("ids") or [] if i in mine]
                if not ids:
                    continue
                # (a line is bold when every word of it is; a plain line has no bold word)
                style = [{bool(w.style[0]) for w in self.pieces[i].words} for i in ids]
                k = next((j for j, x in enumerate(style) if x != {True}), len(ids))
                if 0 < k < len(ids) and all(x == {False} for x in style[k:]):
                    given.append((ids[:k], [ids[k:]]))
                else:
                    given.append(([], [ids]))
            given += [([], [[i]]) for i in loose]
        parts = []
        for label, items in given:
            lr = self._runs_again(label, n, sec_id) if label else []
            tr = [self._runs_again(ids, n, sec_id) for ids in items]
            if lr is None or any(r is None for r in tr):
                return []
            if lr or any(tr):
                parts.append({"label": lr, "text": [r for r in tr if r]})
        return parts if len(parts) >= 2 else []

    def _runs_again(self, ids: list[str], n: int, sec_id: str) -> list[dict] | None:
        """Runs of lines a block already shows, for its text once more: each number in them the
        figure already made for it (the same raw, the same place), no new figure and no figure's
        number used up (None when a number has no figure yet)."""
        words = [w for i in ids for w in self.pieces[i].words]
        if not words:
            return []
        count = self.b._counter.get(n)
        before = set(self.b.figures)
        runs = self.b.emphasised_runs(words, n, emphasis=False, section_id=sec_id, role="text")
        made = {f: self.b.figures.pop(f) for f in [f for f in self.b.figures if f not in before]}
        if count is None:
            self.b._counter.pop(n, None)
        else:
            self.b._counter[n] = count
        swap: dict[str, str] = {}
        for fid, f in made.items():
            box = f["source"]["bbox"]
            old = next((g for g, e in self.b.figures.items() if e["source"].get("page") == n and e.get("raw") == f.get("raw")
                        and all(abs(a - c) <= 1.0 for a, c in zip(e["source"].get("bbox") or (), box))), None)
            if old is None:
                return None
            swap[fid] = old
        return [{**r, "f": swap[r["f"]]} if "f" in r and r["f"] in swap else r for r in runs]

    def _crop(self, ids: list[str], n: int) -> list[float]:
        """The area of the page a table's part is cut from: every piece of its own on this page, but
        no frame around other blocks' words."""
        frames = self._frames(ids, n)
        box = union([self.pieces[i].bbox for i in ids if i in self.pieces and self.pieces[i].page == n and i not in frames]) \
            or union([self.pieces[i].bbox for i in ids if i in self.pieces and self.pieces[i].page == n])
        return _bbox(box) if box else [0.0, 0.0, 0.0, 0.0]

    def _own_graphic(self, own: list[Piece], frames: set[str], n: int) -> list[Piece]:
        """A figure's own shapes and pictures (no frame round other blocks' words), less the strays a
        label gave it from elsewhere on the page: a drawn shape lying apart from its biggest one whose
        nearest words are another block's, not its own (a KPI tile's arrow above a chart). Pictures
        are never strays."""
        shapes = [p for p in own if not p.is_text and p.id not in frames]
        if len(shapes) < 2:
            return shapes
        mine = {p.id for p in own}
        hidden = self._hidden_ids.get(n, set())
        theirs = [p for p in self.pages[n]["pieces"].values()
                  if p.is_text and p.text.strip() and p.id not in mine and p.id not in hidden]
        words = [p for p in own if p.is_text and p.text.strip()]
        seed = max(shapes, key=lambda p: (p.bbox[2] - p.bbox[0]) * (p.bbox[3] - p.bbox[1]))

        def gap(a, b) -> float:
            dx = max(a[0] - b[2], b[0] - a[2], 0.0)
            dy = max(a[1] - b[3], b[1] - a[3], 0.0)
            return (dx * dx + dy * dy) ** 0.5
        kept = []
        for p in shapes:
            if p is not seed and p.kind == "drawing" and gap(p.bbox, seed.bbox) > 0:
                to_theirs = min((gap(p.bbox, o.bbox) for o in theirs), default=float("inf"))
                to_mine = min([gap(p.bbox, o.bbox) for o in words] + [gap(p.bbox, seed.bbox)])
                if to_theirs < to_mine:
                    continue
            kept.append(p)
        return kept

    def _cut(self, ids: list[str], n: int, graphic: bool = True) -> tuple[list[float] | None, bool]:
        """(The area a chart or diagram is cut from, whether to cut it.) The area is its own graphic
        (pictures and drawn shapes, no frame round other blocks' words) and those of its own words that
        sit on it or touch it; its words away from it (a far caption or callout) don't stretch it, they
        are shown as text beside the cut. It is not cut when other blocks' words and pictures fill more
        than OTHER_SHARE of that area: its pieces are shown as they are. Pieces shown nowhere
        (decoration, running lines) are no other block's. (graphic=False: a table's part, all its own
        pieces.)"""
        pp = self.pages[n]["pieces"]
        own = [pp[i] for i in ids if i in pp]
        frames = frames_in(ids, pp)
        if graphic:
            g = union([p.bbox for p in self._own_graphic(own, frames, n)])
            if not g:
                return None, False
            parts = [g]
            for p in own:
                if p.is_text:
                    pad = 0.5 * (p.size or (p.bbox[3] - p.bbox[1]))
                    if p.bbox[0] <= g[2] + pad and p.bbox[2] >= g[0] - pad and p.bbox[1] <= g[3] + pad and p.bbox[3] >= g[1] - pad:
                        parts.append(p.bbox)
            box = union(parts)
        else:
            box = union([p.bbox for p in own if p.id not in frames]) or union([p.bbox for p in own])
            if not box:
                return None, False
        area = max((box[2] - box[0]) * (box[3] - box[1]), 1e-6)
        mine = set(ids) | self._hidden_ids.get(n, set())
        other = 0.0
        for p in pp.values():
            if p.id in mine or p.kind == "drawing" or not inside(p.center, box, 0.0):
                continue
            w = min(p.bbox[2], box[2]) - max(p.bbox[0], box[0])
            h = min(p.bbox[3], box[3]) - max(p.bbox[1], box[1])
            if w > 0 and h > 0 and (p.bbox[2] - p.bbox[0]) * (p.bbox[3] - p.bbox[1]) < area:   # (a backdrop isn't another block)
                other += w * h
        return _bbox(box), other <= OTHER_SHARE * area

    def _picture_of_text(self, img: Piece, n: int) -> bool:
        """A picture only of words that are also the page's text pieces: the text pieces lying on
        it span most of its width and height."""
        on = [p for p in self.pages[n]["pieces"].values() if p.is_text and inside(p.center, img.bbox, 0.0)]
        box = union([p.bbox for p in on])
        if not box:
            return False
        w, h = img.bbox[2] - img.bbox[0], img.bbox[3] - img.bbox[1]
        if w <= 0 or h <= 0:
            return False
        bw = min(box[2], img.bbox[2]) - max(box[0], img.bbox[0])
        bh = min(box[3], img.bbox[3]) - max(box[1], img.bbox[1])
        return bw >= TEXT_COVER * w and bh >= TEXT_COVER * h

    def _image(self, b: dict, n: int, sec_id: str, bid: str) -> dict | None:
        kind = str(b.get("image_kind") or "other_image")
        ids = block_ids(b)
        cap_ids = _ids_of(b.get("caption_ids"))
        imgs = [self.pieces[i] for i in ids if i in self.pieces and self.pieces[i].page == n and self.pieces[i].kind == "image"
                and i not in self.used]
        keep, dropped = [], []
        for p in imgs:
            if kind not in PICTURE_KINDS and self._picture_of_text(p, n):
                dropped.append(p)
            else:
                keep.append(p)
        for p in dropped:
            self.take(p.id, n, "dropped")
            self.page_info[n]["dropped"].append({"ids": [p.id], "reason": "picture_of_text", "bbox": _bbox(p.bbox)})
        if not keep:
            # nothing left to show but its words: they stay as text
            out = self._text_block({"ids": cap_ids + [i for i in ids if i not in cap_ids]}, n, sec_id, bid, "paragraph",
                                   role="caption")
            if out:
                out["role"] = "caption"
            return out
        for p in keep:
            self.take(p.id, n, bid)
        out: dict = {"id": bid, "type": "image", "image_kind": kind, "images": [self._image_ref(p) for p in keep]}
        all_ids = [p.id for p in keep]
        pieces: list[Piece] = list(keep)
        if b.get("description"):
            out["description"] = str(b["description"])
        cap = None
        if cap_ids:
            cap, co = self.element(cap_ids, n, sec_id, bid, role="caption")
            if cap:
                out["caption"] = cap
                all_ids += cap["ids"]
                pieces += self._texts_of(cap["ids"], n)
            all_ids += [p.id for p in co]
        overlay = []
        for p in self._texts_of(ids, n):
            if p.id in self.used:
                continue
            el, _ = self.element([p.id], n, sec_id, bid, role="caption")
            if el:
                overlay.append(el)
                all_ids += el["ids"]
                pieces.append(p)
        if overlay:
            if "caption" not in out:
                out["caption"] = {"runs": [r for el in overlay for r in ([{"t": " "}] if el is not overlay[0] else []) + el["runs"]],
                                  "ids": [i for el in overlay for i in el["ids"]]}
            else:
                out["overlay"] = overlay
        alt_ids = out.get("caption", {}).get("ids") or [i for el in overlay for i in el["ids"]] or self.page_info[n]["title_ids"]
        out["alt"] = collapse(" ".join(self.pieces[i].text for i in alt_ids if i in self.pieces))
        _, others = self.take_all(ids, n, bid)
        out["ids"] = all_ids
        self._decor(out, others)
        out["source"] = self._source(n, pieces + others)
        return out


def _strip_private(x: Any) -> None:
    if isinstance(x, dict):
        for k in [k for k in x if k.startswith("_")]:
            del x[k]
        for v in x.values():
            _strip_private(v)
    elif isinstance(x, list):
        for v in x:
            _strip_private(v)


def assemble(pieces: Any, labelled_pages: list[dict], metadata: dict | None = None) -> dict:
    """The v2 report document from the pages' pieces and their labels (see the module's docstring).
    Its numbers are read in the document's own style: a comma or a point as the decimal mark."""
    texts = (p.text for pg in normalise_pieces(pieces).values() for p in pg["pieces"].values() if p.is_text)
    with decimal_comma(decimal_mark(texts) == ","):
        asm = Assembler(pieces, labelled_pages, metadata)
        doc = asm.build()
    from app.v2 import marks, records  # each figure's row, period, basis and unit as its page prints them
    doc = records.attach(doc, {pid: p.bbox for pid, p in asm.pieces.items()})
    # (a number printed by a down arrow or triangle is a fall: negative, whatever its digits say)
    pages = pieces.get("pages") if isinstance(pieces, dict) else pieces
    if isinstance(pages, list):
        pages = [pg for pg in pages if isinstance(pg, dict) and pg.get("marks")]
        words = {pg.get("page"): [tuple(w.bbox) for t in pg.get("text") or [] for w in t.get("words") or []
                                  if hasattr(w, "bbox")] for pg in pages}
        marks.signs(doc, pages, words)
        # (each page's drawn marks, for the page to show them as printed with the words they stand by)
        by_page = {pg.get("page"): [{"id": m["id"], "bbox": m["bbox"], "points": m["points"]}
                                    for m in pg.get("marks") or [] if not m.get("glyph")] for pg in pages}
        for dp in doc.get("pages") or []:
            if by_page.get(dp.get("page")):
                dp["marks"] = by_page[dp["page"]]
    return doc

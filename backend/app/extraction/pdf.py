"""Read a PDF into per-page words with bounding boxes, from the text layer when it is
usable and from OCR otherwise. Also finds image regions and vector-chart regions."""

from __future__ import annotations

import re
import struct
import unicodedata
from dataclasses import dataclass, field
from typing import Literal

import pymupdf

from app.extraction import glyphs, ocr

Method = Literal["text_layer", "ocr"]


@dataclass
class Word:
    text: str
    bbox: tuple[float, float, float, float]
    conf: float = 1.0
    size: float = 0.0          # font size (text layer) or glyph height (OCR)
    bold: bool = False
    src: tuple[float, float, float, float] | None = None   # original-page bbox if bbox was deskewed
    font: str = ""             # font name (text layer only); icon fonts are never figures
    invisible: bool = False    # text layer drawn neither filled nor stroked: nobody sees it (an OCR layer over a scan)
    # how most of its letters and digits are set (text layer only): bold, italic, fill colour as
    # 0xRRGGBB. ("kitchens;" is bold though its ";" is not.) Used to keep emphasis on the web page.
    style: tuple[bool, bool, int] = (False, False, 0)
    turned: bool = False       # a whole line of text set running up or down the page (see text_layer_words)
    # for a turned word, the direction its line runs as the page is shown ((0, -1): read upward)
    turn_dir: tuple = ()
    # where it is painted in the page's drawing order (text layer: the order the page's content
    # draws its text in; 0 when unknown): of two words printed over each other, the later is on top
    seq: int = 0
    # characters set raised as a note's reference number (raised_digits): (start, end, their box)
    # of the text ("ARR2": (3, 4, box of the "2")); () when none
    sup: tuple = ()
    # those characters are set lowered into the word instead (lowered_digits: the "2" of "tCO2e")
    sub: bool = False

    @property
    def source_bbox(self) -> tuple[float, float, float, float]:
        return self.src or self.bbox

    @property
    def xc(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2

    @property
    def yc(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2

    @property
    def h(self) -> float:
        return self.bbox[3] - self.bbox[1]


@dataclass
class PageData:
    number: int                      # 1-based
    width: float
    height: float
    method: Method
    words: list[Word]
    text_layer_reason: str
    image_regions: list[tuple[float, float, float, float]] = field(default_factory=list)
    chart_regions: list[tuple[float, float, float, float]] = field(default_factory=list)
    hidden_numbers: int = 0          # digit-bearing words too small to see (excluded)
    # small pictures (logos, icons): OCR read off them is never trusted as a figure
    logo_regions: list[tuple[float, float, float, float]] = field(default_factory=list)
    # horizontal rules drawn on the page, (x0, y, x1): thin, long strokes (table rules)
    rules: list[tuple[float, float, float]] = field(default_factory=list)
    # vertical dividers drawn between columns, (x0, y0, x1, y1): thin, tall strokes
    dividers: list[tuple[float, float, float, float]] = field(default_factory=list)
    # every drawn box (a filled or outlined shape, a placed image) smaller than a quarter of the
    # page: what a table drawn as boxes is made of (layout.box_tables)
    boxes: list[tuple[float, float, float, float]] = field(default_factory=list)
    # boxes nobody sees: filled in the white of the paper, unstroked, on bare paper (a spreadsheet's
    # white cell fills) — none frames anything (_blank_boxes)
    blank_boxes: list[tuple[float, float, float, float]] = field(default_factory=list)
    # shapes filled in a colour (not the paper's white), wider than tall: the bars a label can be
    # set on (_colour_bars; layout reads a line set alone on one as its section's label)
    colour_bars: list[tuple[float, float, float, float]] = field(default_factory=list)
    # the fonts the document draws symbols in, not text (symbol_fonts): a digit set in one is an icon
    symbol_fonts: frozenset[str] = frozenset()


class PdfError(Exception):
    """Plain-language problem with the uploaded file."""


def open_pdf(data: bytes) -> pymupdf.Document:
    if not data.startswith(b"%PDF-"):
        raise PdfError("This file isn't a PDF. Upload the report as a PDF file.")
    damaged = "This PDF is damaged and can't be opened. Try exporting it again."
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as e:  # noqa: BLE001
        raise PdfError(damaged) from e
    try:
        locked = doc.needs_pass or doc.is_encrypted
        # A cut-off file can open (MuPDF repairs what it can) and still fail here ("Invalid
        # number of pages" when its page tree is missing), or come out with no pages at all.
        pages = 0 if locked else doc.page_count
        cut_off = not locked and pages == 0 and doc.is_repaired
    except Exception as e:  # noqa: BLE001
        doc.close()
        raise PdfError(damaged) from e
    if locked:
        doc.close()
        raise PdfError("This PDF is password-protected. Upload an unlocked copy.")
    if pages == 0:
        doc.close()
        raise PdfError(damaged if cut_off else "This PDF has no pages.")
    return doc


def _bad_char(ch: str) -> bool:
    """A character the text layer can't name: the replacement character, a private-use code, or
    a control code. Not a tab or other white space: those are spacing a layout program wrote
    (a tab between "(a)" and "Property, Plant and Equipment"), not an unreadable letter."""
    cp = ord(ch)
    return ch == "�" or cp == 0 or 0xE000 <= cp <= 0xF8FF or (unicodedata.category(ch) == "Cc" and not ch.isspace())


def lead_mark(ch: str) -> bool:
    """A symbol that marks what follows rather than spelling it: a bullet ("▪"), a direction
    triangle or arrow before a value ("▲16%", "↑10%"). Unicode symbols (category So) and the
    arrow blocks. Set against the start of a word, it is a word of its own."""
    cp = ord(ch)
    return unicodedata.category(ch) == "So" or 0x2190 <= cp <= 0x21FF or 0x27F0 <= cp <= 0x27FF or 0x2900 <= cp <= 0x297F


def list_mark(ch: str) -> bool:
    """A character that can mark a list item, by its Unicode category, not from a list of glyphs:
    a symbol (lead_mark: ▪ ● ► ✓ ➢, arrows), a dash (Pd: – ― ‒ -) or a point, i.e. punctuation
    (Po) that stays itself under compatibility normalisation and is not ASCII (• ‣ ·, but not
    "…", which is "...", nor "*" or "#", a footnote's marks)."""
    cat = unicodedata.category(ch)
    return lead_mark(ch) or (cat == "Pd" and not _em_dash(ch)) or (cat == "Po" and not unicodedata.normalize("NFKC", ch).isascii()) \
        or _lone_combining(ch) or _minus(ch)


def _minus(ch: str) -> bool:
    """A minus sign (a math symbol named MINUS: "−", the raised "⁻"), which some reports set as
    their list dash. It marks an item before words — after a space or set right against them —
    never before a number ("⁻ Sustained investments", "−Horizon 1", never "− 12" or "−12")."""
    return unicodedata.category(ch) == "Sm" and "MINUS" in unicodedata.name(ch, "")


def _lone_combining(ch: str) -> bool:
    """A combining mark (Unicode category Mn/Me). Opening a line it stands alone, with no letter
    under it: a font that draws its list dash under a combining stroke's code (U+0336) prints it
    that way, and the text layer reads it only as such (glyph_marks)."""
    return unicodedata.category(ch) in ("Mn", "Me")


def _em_dash(ch: str) -> bool:
    """The em dash (and its double/triple-width forms) opens a title or an attribution, not a list
    item: reports set it before their titles ("— Auf einen Blick"). Told by the Unicode name of the
    dash, as main's list rule did, not by a list of words."""
    return "EM DASH" in unicodedata.name(ch, "")


def lead_list_mark(text: str, *, space: bool = False) -> int:
    """How many characters of `text` its list mark takes, with the whitespace round it (0: none).
    A dash marks an item only with a space after it (else it is a hyphen or a minus: "-12%");
    `space` asks that of every mark. A direction mark before a number says how it moved ("▲ 3%",
    "► 12%"): no list item."""
    i = len(text) - len(text.lstrip())
    if i >= len(text) or not list_mark(text[i]):
        return 0
    j = i + 1
    # (a minus sign set right against a word, "−Horizon 1", marks it too: a minus goes before numbers)
    if (space or unicodedata.category(text[i]) == "Pd" or _lone_combining(text[i]) or _minus(text[i])) \
            and not (j < len(text) and text[j].isspace()) and not (_minus(text[i]) and not space and j < len(text) and text[j].isalpha()):
        return 0
    while j < len(text) and text[j].isspace():
        j += 1
    if (direction_mark(text[i]) or _minus(text[i])) and j < len(text) and text[j].isdigit():
        return 0
    return j


def direction_mark(ch: str) -> bool:
    """A mark that says which way something moved: an arrow (→ ↑ ↓) or a triangle (▲ ▼ ► ◄)."""
    cp = ord(ch)
    return 0x2190 <= cp <= 0x21FF or 0x27F0 <= cp <= 0x27FF or 0x2900 <= cp <= 0x297F or 0x25B2 <= cp <= 0x25C5


def private_use(ch: str) -> bool:
    """A private-use code point (Unicode category Co): an icon font's glyph (an envelope, a
    phone, a tick) that stands for no letter or digit and that no other font can show."""
    return unicodedata.category(ch) == "Co"


_DRAWN = 16 | 32      # MuPDF's character flags: filled, stroked


def unseen_span(span: dict) -> bool:
    """Text drawn neither filled nor stroked (PDF text render mode 3): it is on the page for
    search or copying (an OCR layer over a scan, text behind artwork), but nobody sees it."""
    return "char_flags" in span and not span["char_flags"] & _DRAWN


MIN_VISIBLE_PT = 2.5   # text smaller than this can't be read by a person (hidden layers behind images)

_BT = re.compile(rb"(?<![A-Za-z0-9_])BT(?![A-Za-z0-9_])")
# a render mode the stream sets itself ("0 Tr" inside a text object, as many producers write for
# every object) would undo the "3 Tr" set at its BT and print the text after all
_TR = re.compile(rb"(?<![\w.+-])([0-7])(\s+Tr)(?![A-Za-z0-9_])")
_INLINE_IMAGE = re.compile(rb"(?<![A-Za-z])BI(?![A-Za-z]).*?(?<![A-Za-z])EI(?![A-Za-z])", re.S)


def _no_paint(m: re.Match) -> bytes:
    """A render mode that paints nothing: 3 for one that only paints, 7 for one that also clips
    (4–6), so what the page draws through its text stays clipped as before."""
    return (b"7" if m.group(1) >= b"4" else b"3") + m.group(2)


def hide_text(stream: bytes, *, own_modes: bool = False) -> bytes:
    """A content stream with every text object made invisible (render mode 3) — outside inline
    image data. With `own_modes`, every render mode the stream sets itself is made one that paints
    nothing too, so no text at all is printed (what unseen_origins needs to compare against)."""
    def hidden(part: bytes) -> bytes:
        part = _BT.sub(b"BT 3 Tr", part)
        return _TR.sub(_no_paint, part) if own_modes else part
    out, last = [], 0
    for m in _INLINE_IMAGE.finditer(stream):
        out.append(hidden(stream[last:m.start()]))
        out.append(m.group(0))
        last = m.end()
    out.append(hidden(stream[last:]))
    return b"".join(out)


# A pixel the text changes by less than this (of 255 on its most changed channel, ~1/8 of full
# contrast) shows a reader nothing: the page looks the same with that text and without it.
UNSEEN_INK = 32
_PAINT = {"fill-path", "stroke-path", "fill-image", "fill-shade", "fill-imgmask"}


def unseen_origins(page: pymupdf.Page) -> frozenset[tuple[int, int]]:
    """Where (origin, in quarter points) the characters of each text-layer run that leaves no mark
    on the page as shown are set: words set in the colour of the shape they are printed on (white
    words on a white disc), or painted over by a later shape or picture. They are in the file (a
    template's leftover, a value hidden under an icon) but nobody sees them, so they are not the
    page's text and never one of its figures. A run is looked at only when the page's own paint
    order puts it at risk (something is painted over it later, or the fill it is printed on has its
    colour); it is unseen when the page rendered with its text and without it differ nowhere on it
    (UNSEEN_INK) outside the other runs' boxes — and, where something is painted over it, that
    shows none of its colour there (a picture of the words set over them shows them). When unseen
    runs hold more than half the page's characters, the text layer is the page's search layer under
    its artwork (a scan): left as it is."""
    doc = getattr(page, "parent", None)
    if doc is None:
        return _unseen_origins(page)             # (no document to keep it on: a page stand-in)
    cache = getattr(doc, "_unseen_origins", None)
    if cache is None:
        cache = {}
        try:
            doc._unseen_origins = cache
        except Exception:  # noqa: BLE001 - no place to keep it: computed each time
            pass
    if page.number in cache:
        return cache[page.number]
    cache[page.number] = out = _unseen_origins(page)
    return out


def _unseen_origins(page: pymupdf.Page) -> frozenset[tuple[int, int]]:
    if getattr(page, "rotation", 0) % 360:
        return frozenset()                       # (a turned page's clip and trace disagree: not looked at)
    try:
        trace = page.get_texttrace()
        log = page.get_bboxlog()
    except Exception:  # noqa: BLE001 - nothing to look at is a safe answer
        return frozenset()
    def inked(sp: dict) -> tuple | None:
        """The box of a run's printed characters (its white space left out: a run padded with
        spaces reaches over its neighbours)."""
        bs = [c[3] for c in sp["chars"] if c[0] >= 0 and not chr(c[0]).isspace()]
        if not bs:
            return None
        return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
    for sp in trace:
        sp["bbox"] = inked(sp) or sp["bbox"]
    spans = [sp for sp in trace if sp.get("type", 0) != 3 and (sp.get("opacity") or 0) > 0
             and float(sp.get("size") or 0) >= MIN_VISIBLE_PT and any(not chr(c[0]).isspace() for c in sp["chars"] if c[0] >= 0)]
    if not spans:
        return frozenset()
    fills: dict[int, tuple] = {}

    def take(d: dict) -> None:
        if d.get("fill") is not None and (d.get("fill_opacity") or 1.0) >= 0.99 and d.get("seqno") is not None:
            fills[d["seqno"]] = tuple(d["fill"])
    page.get_cdrawings(callback=take)
    import numpy as np
    # every painted area in paint order, as arrays (a page of vector art paints thousands)
    # (a shading the log gives no extent, only the clip it is drawn through, says nothing of where
    # it paints: left out)
    W, H = page.rect.width, page.rect.height
    kinds = [(i, kind, b) for i, (kind, b) in enumerate(log) if kind in _PAINT
             and -W <= b[0] and -H <= b[1] and b[2] <= 2 * W and b[3] <= 2 * H]
    if not kinds:
        idx = np.zeros(0, dtype=int)
        box = np.zeros((0, 4))
    else:
        idx = np.array([i for i, _k, _b in kinds])
        box = np.array([tuple(b) for _i, _k, b in kinds], dtype=float)
    image = np.array([k == "fill-image" for _i, k, _b in kinds], dtype=bool)
    # (what a run is printed on is the last area filled under it: an outline drawn round a panel
    # paints nothing inside it)
    fill = np.array([k != "stroke-path" for _i, k, _b in kinds], dtype=bool)

    def over(sp: dict, pictures: bool = False) -> bool:
        """Something (a picture, with `pictures`) is painted over it later."""
        x0, y0, x1, y1 = sp["bbox"]
        hit = (idx > sp["seqno"]) & (box[:, 0] < x1) & (box[:, 2] > x0) & (box[:, 1] < y1) & (box[:, 3] > y0)
        return bool((hit & image).any() if pictures else hit.any())

    def same_as_under(sp: dict) -> bool:
        """Set in the colour of the area filled under it (white words on a white disc)."""
        x0, y0, x1, y1 = sp["bbox"]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        hit = fill & (idx < sp["seqno"]) & (box[:, 0] <= cx) & (box[:, 2] >= cx) & (box[:, 1] <= cy) & (box[:, 3] >= cy)
        under = int(idx[hit].max()) if hit.any() else None
        col = fills.get(under) if under is not None else (1.0,) * len(sp["color"])   # (nothing: the white paper)
        return col is not None and len(col) == len(sp["color"]) and all(abs(a - b) <= 0.06 for a, b in zip(col, sp["color"]))
    risky = [sp for sp in spans if over(sp) or same_as_under(sp)]
    if not risky:
        return frozenset()
    from PIL import Image, ImageChops, ImageDraw
    clip = pymupdf.Rect(risky[0]["bbox"])
    for sp in risky[1:]:
        clip |= pymupdf.Rect(sp["bbox"])
    clip = (clip + (-1, -1, 1, 1)) & page.rect
    if clip.is_empty:
        return frozenset()
    s = 2.0                                      # (small type still has whole pixels of ink)
    tmp = pymupdf.open()
    try:
        tmp.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        mat = pymupdf.Matrix(s, s)
        # both renders from the same fresh copy: the page's own document may hold its pictures
        # already decoded at another resolution (read earlier for their sizes or hashes), and a
        # picture drawn from that would differ from the copy's by more than any text does
        bp = tmp[0]
        pa = bp.get_pixmap(matrix=mat, clip=clip, alpha=False)
        refs = list(bp.get_contents()) + [x[0] for x in bp.get_xobjects() if tmp.xref_get_key(x[0], "Subtype")[1] == "/Form"]
        for xref in set(refs):
            data = tmp.xref_stream(xref)
            if data and b"BT" in data:
                tmp.update_stream(xref, hide_text(data, own_modes=True))
        bp = tmp.reload_page(bp)
        pb = bp.get_pixmap(matrix=mat, clip=clip, alpha=False)
        if (pa.width, pa.height) != (pb.width, pb.height):
            return frozenset()
        # where text is still printed on the copy (set in a way hide_text doesn't reach): the two
        # renders are alike there whether or not anyone sees it, so nothing can be told of it
        still = {(round(c[2][0] * 4), round(c[2][1] * 4)) for o in bp.get_texttrace()
                 if o.get("type", 0) not in (3, 7) for c in o["chars"]}
        ia = Image.frombytes("RGB", (pa.width, pa.height), pa.samples)
        ib = Image.frombytes("RGB", (pb.width, pb.height), pb.samples)
    except Exception:  # noqa: BLE001 - a page we can't render twice: nothing is taken for unseen
        return frozenset()
    finally:
        tmp.close()
    r_, g_, b_ = ImageChops.difference(ia, ib).split()
    ink = ImageChops.lighter(ImageChops.lighter(r_, g_), b_).point(lambda v: 255 if v > UNSEEN_INK else 0)

    def px(r: pymupdf.Rect) -> tuple[int, int, int, int]:
        return (int((r.x0 - clip.x0) * s), int((r.y0 - clip.y0) * s), int((r.x1 - clip.x0) * s) + 1, int((r.y1 - clip.y0) * s) + 1)
    gone, chars = [], sum(1 for sp in trace for c in sp["chars"] if c[0] >= 0 and not chr(c[0]).isspace())
    boxes = [pymupdf.Rect(o["bbox"]) for o in trace]
    for sp in risky:
        b = pymupdf.Rect(sp["bbox"]) & clip
        x0, y0, x1, y1 = px(b)
        x1, y1 = min(x1, ink.width), min(y1, ink.height)
        if x1 <= x0 or y1 <= y0:
            continue
        if still and any(origin_unseen(c[2], still) for c in sp["chars"]):
            continue                             # still printed without the text layer: can't tell, kept
        # (only its own box is looked at: the ink of the runs round it, where they overlap it, is theirs)
        mask = Image.new("L", (x1 - x0, y1 - y0), 255)
        draw = ImageDraw.Draw(mask)
        for o, ob in zip(trace, boxes):
            if o is not sp and ob.intersects(b):
                ox0, oy0, ox1, oy1 = px(ob + (-0.5, -0.5, 0.5, 0.5))
                draw.rectangle((ox0 - x0, oy0 - y0, ox1 - x0, oy1 - y0), fill=0)
        if mask.getbbox() is None:
            continue                             # covered by other runs' boxes: can't tell, kept
        if ImageChops.multiply(ink.crop((x0, y0, x1, y1)), mask).getbbox() is not None:
            continue                             # the page shows it
        # Something painted over it later may be the words drawn again (a picture of the caption
        # set over its text, the words' outlines in their own colour): then the page shows them in
        # their own colour there, and they are the page's text. Painted over by something that
        # shows none of their colour there (a bar, a panel, an icon), they are hidden. Words in
        # the colour they are printed on show nothing by themselves, so whatever is painted over
        # them (a logo on a white background over a white label) shows its own pixels, not them:
        # hidden — any of their colour there is the picture's, not their letters.
        if over(sp) and not same_as_under(sp):
            here = ia.crop((x0, y0, x1, y1))
            r_, g_, b_ = ImageChops.difference(here, Image.new("RGB", here.size, _rgb(sp["color"]))).split()
            near = ImageChops.lighter(ImageChops.lighter(r_, g_), b_).point(lambda v: 255 if v <= UNSEEN_INK else 0)
            if ImageChops.multiply(near, mask).getbbox() is not None:
                continue
        gone.append(sp)
    n = sum(1 for sp in gone for c in sp["chars"] if c[0] >= 0 and not chr(c[0]).isspace())
    if not gone or 2 * n > chars:
        return frozenset()
    return frozenset((round(c[2][0] * 4), round(c[2][1] * 4)) for sp in gone for c in sp["chars"])


def _rgb(c) -> tuple[int, int, int]:
    """A colour as MuPDF reports it (gray, RGB or CMYK, 0..1) in 0..255 RGB."""
    c = tuple(float(v) for v in c or (0.0,))
    if len(c) == 1:
        c = c * 3
    elif len(c) == 4:
        k = c[3]
        c = tuple((1 - v) * (1 - k) for v in c[:3])
    return tuple(max(0, min(255, round(v * 255))) for v in c[:3])


def origin_unseen(origin, gone: frozenset) -> bool:
    """A character set at `origin` (x, y) is one of unseen_origins' (within a quarter point)."""
    if not gone or origin is None:
        return False
    x, y = round(origin[0] * 4), round(origin[1] * 4)
    return any((x + dx, y + dy) in gone for dx in (-1, 0, 1) for dy in (-1, 0, 1))


_FD_ITALIC, _FD_FORCE_BOLD = 1 << 6, 1 << 18     # PDF font descriptor flags (PDF 32000 table 121)


def declared_styles(page: pymupdf.Page) -> dict[str, tuple[bool, bool]]:
    """(bold, italic) of each font on the page as its own font descriptor declares it: a
    FontWeight of 600 or more or the ForceBold flag; a slanted ItalicAngle or the Italic flag.
    Keyed by the font's name as spans carry it (with and without a subset tag "ABCDEF+"). Spans'
    own flags come from the font program; this answers for a font whose program doesn't say."""
    out: dict[str, tuple[bool, bool]] = {}
    try:
        doc, fonts = page.parent, page.get_fonts(full=True)
    except Exception:  # noqa: BLE001 - no font table to read (not a real page, or a broken one): nothing declared
        return out
    for f in fonts:
        xref, base = f[0], f[3]
        try:
            kind, val = doc.xref_get_key(xref, "FontDescriptor")
            if kind != "xref":                                   # a composite font: its descendant's
                kind, val = doc.xref_get_key(xref, "DescendantFonts")
                head = val.strip("[] ").split()
                if kind != "array" or len(head) < 3 or head[2] != "R":
                    continue
                kind, val = doc.xref_get_key(int(head[0]), "FontDescriptor")
            if kind != "xref":
                continue
            fd = int(val.split()[0])
            num = {}
            for key in ("Flags", "FontWeight", "ItalicAngle"):
                t, v = doc.xref_get_key(fd, key)
                num[key] = float(v) if t in ("int", "real") else 0.0
        except Exception:  # noqa: BLE001 - a font we can't read declares nothing
            continue
        flags = int(num["Flags"])
        style = (num["FontWeight"] >= 600 or bool(flags & _FD_FORCE_BOLD), num["ItalicAngle"] != 0 or bool(flags & _FD_ITALIC))
        tag = len(base) > 7 and base[6] == "+" and base[:6].isalpha() and base[:6].isupper()
        for name in {base, base[7:] if tag else base}:
            out[name] = tuple(a or b for a, b in zip(out.get(name, (False, False)), style))
    return out


SUP_SMALLER = 0.85   # a raised mark is set at most this share of the type it is attached to...
SUP_RISE = (0.2, 0.75)  # ...its baseline raised by this share of that type's size (more is another line)
SUP_TOUCH = 0.35     # ...and set against it: no wider apart than about a word space, in its type sizes
SUP_DIGITS = 3       # a note's number is short ("1", "12", "1,2"); a value set small is no reference


def raised_digits(spans: list[dict]) -> dict[int, float]:
    """The spans of a line that are a note's reference number set raised: the "2" of "ARR2", of
    "PERFORMANCE HIGHLIGHTS1", "LTL1 17.3%", and the "1" opening the footnote itself. A span of
    digits only (a comma may part two: "1,2"; SUP_DIGITS at most), set smaller than the type it is
    set against (SUP_SMALLER) with its baseline raised above that type's (SUP_RISE), touching it
    (SUP_TOUCH: the word before it ends where it starts, or it opens the line and the word after it
    starts where it ends). Flattened to the line it would read as another word or another number
    ("ARR2" a name, "17.3%1" a wrong value), so the word records it (Word.sup) and the web page sets
    it raised (<sup>), its digit kept as printed. Ordinals ("30th") and marks ("*", "#") are left
    as they are: they read the same on the line. {span index: the type size of the word it is set
    against}: a word of the raised number alone (a footnote's own "1" before "Standalone
    financials") is read in that type, as part of its line."""
    def ink(s: dict) -> list[dict]:
        return [c for c in s["chars"] if not c["c"].isspace()]

    out: dict[int, float] = {}
    shown = [k for k, s in enumerate(spans) if ink(s)]
    for i, k in enumerate(shown):
        s = spans[k]
        t = "".join(c["c"] for c in ink(s))
        digits = t.replace(",", "")
        if not (digits.isascii() and digits.isdigit()) or len(digits) > SUP_DIGITS or t[0] == "," or t[-1] == ",":
            continue
        # set against the word before it, or (opening the line: a footnote's own number) the word after
        if i:
            ref = spans[shown[i - 1]]
            gap = ink(s)[0]["bbox"][0] - ink(ref)[-1]["bbox"][2]
        elif i + 1 < len(shown):
            ref = spans[shown[i + 1]]
            gap = ink(ref)[0]["bbox"][0] - ink(s)[-1]["bbox"][2]
        else:
            continue
        size = ref["size"]
        # (baselines of the inked characters: a span may open with a space set on the line before)
        rise = ink(ref)[0]["origin"][1] - ink(s)[0]["origin"][1]
        if size and s["size"] <= SUP_SMALLER * size and SUP_RISE[0] * size <= rise <= SUP_RISE[1] * size \
                and -0.1 * size <= gap <= SUP_TOUCH * size:
            out[k] = size
    return out


SUB_DROP = (0.08, 0.5)   # a lowered mark's baseline sits this share of its word's type size below that word's


def lowered_digits(spans: list[dict]) -> dict[int, float]:
    """The spans of a line that are digits set lowered into the word before them: the "2" of
    "tCO2e", of "CO2" — a count inside a unit or a formula, not a number of its own. A span of
    digits only (SUP_DIGITS at most), set smaller than the word it follows (SUP_SMALLER), its
    baseline dropped below that word's (SUB_DROP) and set against it (SUP_TOUCH), the word ending
    in a letter. Flattened to the line it would read as part of a number or a word ("tCO2e"), so
    the word records it (Word.sup with Word.sub) and the web page sets it lowered (<sub>), its
    digit kept as printed. {span index: the type size of the word it is set against}."""
    def ink(s: dict) -> list[dict]:
        return [c for c in s["chars"] if not c["c"].isspace()]

    out: dict[int, float] = {}
    shown = [k for k, s in enumerate(spans) if ink(s)]
    for i, k in enumerate(shown):
        if not i:
            continue
        s, ref = spans[k], spans[shown[i - 1]]
        t = "".join(c["c"] for c in ink(s))
        if not (t.isascii() and t.isdigit()) or len(t) > SUP_DIGITS or not ink(ref)[-1]["c"].isalpha():
            continue
        size = ref["size"]
        gap = ink(s)[0]["bbox"][0] - ink(ref)[-1]["bbox"][2]
        drop = ink(s)[0]["origin"][1] - ink(ref)[-1]["origin"][1]
        if size and s["size"] <= SUP_SMALLER * size and SUB_DROP[0] * size <= drop <= SUB_DROP[1] * size \
                and -0.1 * size <= gap <= SUP_TOUCH * size:
            out[k] = size
    return out


def text_layer_words(page: pymupdf.Page, *, hidden: list | None = None,
                     turned_numbers: bool = False) -> tuple[list[Word], int, int]:
    """Words from the text layer, built from characters so every word has an exact bbox.
    Microscopic text (under MIN_VISIBLE_PT, e.g. chart labels hidden behind a chart
    image) is left out — nobody can see it on the page — and appended to `hidden`.
    `turned_numbers`: a line set straight up or down the page that holds digits (a bar's value
    printed along its bar) is read too, as one turned word-run, instead of being left to the
    chart's picture; a figure read from it carries its direction, so the checks can read it
    the same way. Returns (words, total_chars, bad_chars)."""
    raw = page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP)
    styles = declared_styles(page)
    words: list[Word] = []
    total = bad = 0
    m = upright(page)

    def shown_dir(line: dict) -> tuple[float, float]:
        dx, dy = line["dir"]                     # its direction as the page is shown (a /Rotate page)
        return (dx, dy) if m is None else (dx * m.a + dy * m.c, dx * m.b + dy * m.d)

    # a sign a font draws on another character's key ("`" drawn as "₹"): the words say what is drawn
    used: dict[str, set[str]] = {}
    across = up = 0                              # characters read across the page as shown, and up or down it
    for block in raw["blocks"]:
        for line in block.get("lines", ()):
            n = 0
            for span in line["spans"]:
                used.setdefault(span["font"], set()).update(ch["c"] for ch in span["chars"])
                n += len(span["chars"])
            dx, dy = shown_dir(line)
            if abs(dy) <= 0.1:
                across += n
            elif abs(dx) < 0.1:
                up += n
    rereads = glyphs.page_rereads(page, used)
    # characters nobody sees (set in the colour they are printed on, painted over): unseen_origins
    gone = unseen_origins(page) if m is None else frozenset()
    painted = [0]                                # words made so far, in the order the page draws them
    for block in raw["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            dx, dy = shown_dir(line)
            # Text set at a slant (a watermark) is left out. A line set running up or down a page
            # that otherwise reads across (a label along the side of its box, "Short-term impact
            # horizon") is one word-run of its own, read along the line: the reader sees those
            # words, so they are the page's text. Not its numbers yet: the checks re-read figures
            # across the page (a turned bar value stays in its chart's picture); and not a page
            # set mostly turned (a landscape table on a portrait page), which needs reading turned.
            turned = abs(dy) > 0.1
            if turned:
                text = "".join(c["c"] for sp in line["spans"] for c in sp["chars"])
                digits = any(c.isdigit() for c in text)
                if abs(dx) >= 0.1 or up >= across or (digits and not turned_numbers) \
                        or not (any(c.isalpha() for c in text) or digits):
                    continue
            turn_dir = (round(dx, 3), round(dy, 3)) if turned else ()
            cur: list[tuple[str, tuple]] = []
            cur_size, cur_bold, cur_font = 0.0, False, ""
            cur_styles: list[tuple[bool, bool, bool, int]] = []
            cur_unseen = True
            cur_gone = True
            raised_at: list[int] = []            # where in `cur` a raised note number's characters are
            lowered_at: set[int] = set()         # ...of those, the ones set lowered (lowered_digits)

            def flush() -> None:
                nonlocal cur, cur_unseen, cur_gone
                if cur:
                    text = "".join(c for c, _ in cur).strip()
                    xs0 = min(b[0] for _, b in cur)
                    ys0 = min(b[1] for _, b in cur)
                    xs1 = max(b[2] for _, b in cur)
                    ys1 = max(b[3] for _, b in cur)
                    # how its letters and digits are set; a word of marks only ("▲") as its marks are
                    styles = [st[1:] for st in cur_styles if st[0]] or [st[1:] for st in cur_styles] or [(cur_bold, False, 0)]
                    style = (2 * sum(st[0] for st in styles) > len(styles), 2 * sum(st[1] for st in styles) > len(styles),
                             max(set(st[2] for st in styles), key=lambda c: sum(1 for st in styles if st[2] == c)))
                    painted[0] += 1
                    sup: tuple = ()
                    if raised_at:
                        # (one run of raised characters: the first, if a word holds two)
                        k0 = raised_at[0]
                        k1 = next((k for k in range(k0, len(cur)) if k not in raised_at), len(cur))
                        lead = len("".join(c for c, _ in cur)) - len("".join(c for c, _ in cur).lstrip())
                        sb = [b for _c, b in cur[k0:k1]]
                        sup = (k0 - lead, k1 - lead, (min(b[0] for b in sb), min(b[1] for b in sb),
                                                     max(b[2] for b in sb), max(b[3] for b in sb)))
                    w = Word(text, (xs0, ys0, xs1, ys1), 1.0, cur_size, cur_bold, font=cur_font, invisible=cur_unseen,
                             style=style, turned=turned, turn_dir=turn_dir, seq=painted[0], sup=sup,
                             sub=bool(sup) and raised_at[0] in lowered_at)
                    if cur_size < MIN_VISIBLE_PT:
                        if hidden is not None:
                            hidden.append(w)
                    elif not cur_gone:           # (a word nobody sees is no word of the page)
                        words.append(w)
                cur = []
                cur_unseen = True
                cur_gone = True
                cur_styles.clear()
                raised_at.clear()
                lowered_at.clear()

            # a note's number set raised against a word ("ARR" + raised "2") is recorded on its word (raised_digits)
            up_marks = raised_digits(line["spans"]) if not turned and abs(line["dir"][1]) <= 0.1 else {}
            # (and digits set lowered into the word before them, "tCO" + lowered "2" + "e", likewise)
            down_marks = lowered_digits(line["spans"]) if not turned and abs(line["dir"][1]) <= 0.1 else {}
            up_only = set(up_marks)
            up_marks = {**down_marks, **up_marks}
            for si, span in enumerate(line["spans"]):
                raised = si in up_marks
                # weight and slant from the font itself (span flags, then its descriptor), never its name
                declared = styles.get(span["font"], (False, False))
                bold = bool(span["flags"] & 16) or declared[0]
                italic = bool(span["flags"] & 2) or declared[1]
                unseen = unseen_span(span)
                drawn = rereads.get(span["font"], {})
                for ch in span["chars"]:
                    c = drawn.get(ch["c"], ch["c"])
                    total += 1
                    if _bad_char(c):
                        bad += 1
                    box = tuple(ch["bbox"]) if m is None else tuple(pymupdf.Rect(ch["bbox"]) * m)
                    # white space (a tab too) parts words; a turned line is one run, so there its
                    # spaces stay, single
                    if c.isspace():
                        if not turned:
                            flush()
                        elif cur and cur[-1][0] != " ":
                            cur.append((" ", box))
                        continue
                    # an icon glyph set against a number ("✉19700") is not part of the word:
                    # it ends the word as a space would (it still counts as unreadable above)
                    # (a control character, "\x07", is never printed: it parts words as a space does)
                    if private_use(c) or unicodedata.category(c) == "Cc":
                        flush()
                        continue
                    if not (raised and cur):         # (a raised mark keeps its word's type: "HIGHLIGHTS1")
                        cur_size, cur_bold, cur_font = up_marks.get(si, span["size"]), bold, span["font"]
                        cur_styles.append((c.isalnum(), bold, italic,
                                           int(span.get("color") or 0)))
                    if raised:
                        raised_at.append(len(cur))
                        if si in down_marks and si not in up_only:
                            lowered_at.add(len(cur))
                    cur_unseen = cur_unseen and unseen
                    cur_gone = cur_gone and bool(gone) and origin_unseen(ch.get("origin"), gone)
                    # a mark set against the word after it ("▪Sharp", "▲16%") is a word of its own,
                    # so the value is a number and the bullet a bullet (a mark after a word, "®",
                    # stays with it)
                    lone = not cur and lead_mark(c)
                    cur.append((c, box))
                    if lone:
                        flush()
            flush()
    # text the page paints out and prints anew in its place is not on the page (painted_over)
    out = painted_over(page)
    if out:
        words = unpainted(words, out, lambda w: (w.bbox, w.size, w.style[2], w.text))
    return words, total, bad


def painted_over(page: pymupdf.Page, shown: bool = True) -> list[tuple]:
    """Text the page paints out: a run of text with an opaque filled shape drawn over it later,
    covering it whole, and other text printed in its place after that shape (a slide's caption set
    again over a box that hides the old one: "DIY & Influencer led" under "DIY and Influencer
    led"). Nobody sees it, so it is no word of the page, nor is it shown on the web page.
    (box, type size, colour 0xRRGGBB, its text, [(box, text) of the text printed over it]) of each such run, as the page's text trace gives them, in
    the page as shown (`shown`; else as the page's text is set, as its rawdict reads it). Only a shape filled without transparency counts (a see-through scrim over
    a photo hides nothing), and only with text printed over it afterwards: a shape over text with
    nothing in its place hides it for some other reason, and its words stay. Paths are streamed
    one at a time (see vector_paths)."""
    try:
        trace = page.get_texttrace()
    except Exception:  # noqa: BLE001 - nothing painted out is a safe answer
        return []
    fills: list[tuple[int, pymupdf.Rect]] = []

    def take(d: dict) -> None:
        if d.get("fill") is not None and d.get("type") in ("f", "fs") and (d.get("fill_opacity") or 1.0) >= 1.0:
            fills.append((int(d.get("seqno") or 0), pymupdf.Rect(d["rect"])))
    try:
        page.get_cdrawings(callback=take)
    except Exception:  # noqa: BLE001
        return []
    if not fills:
        return []
    spans = [(int(sp.get("seqno") or 0), pymupdf.Rect(sp["bbox"]), float(sp.get("size") or 0.0),
              sp.get("color") or (0, 0, 0), "".join(chr(c[0]) for c in sp["chars"] if c[0] > 0))
             for sp in trace if sp.get("bbox") and sp.get("chars")]
    m = upright(page) if shown else None
    out = []
    for seq, r, size, colour, text in spans:
        if r.is_empty:
            continue
        grown = r + (-1, -1, 1, 1)
        over = [f for f, fr in fills if f > seq and fr.contains(grown)]
        if not over:
            continue
        first = min(over)
        # text printed after that shape where this text was: overlapping it across, and up and
        # down by more than half the lower of the two
        h = r.height
        top = [(o if m is None else o * m, t) for oseq, o, _s, _c, t in spans
               if oseq > first and (min(r.x1, o.x1) - max(r.x0, o.x0)) > 0 and
               (min(r.y1, o.y1) - max(r.y0, o.y0)) > 0.5 * min(h, o.height)]
        if top:
            out.append((r if m is None else r * m, size, _packed_rgb(colour), text, top))
    return out


def _packed_rgb(colour) -> int:
    """A text trace colour (gray, RGB or CMYK components, 0..1) as 0xRRGGBB."""
    c = [float(v) for v in colour] if isinstance(colour, (tuple, list)) else [float(colour or 0)]
    if len(c) == 1:
        c = c * 3
    elif len(c) == 4:
        c = [(1 - c[i]) * (1 - c[3]) for i in range(3)]
    c = (c + [0.0, 0.0, 0.0])[:3]
    return (round(c[0] * 255) << 16) | (round(c[1] * 255) << 8) | round(c[2] * 255)


def under_paint(box, size: float, colour: int, painted: tuple) -> bool:
    """A word (its box, type size and colour) lies in a run of painted-out text (`painted_over`)."""
    r, psize, pcolour = painted[:3]
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    # (the colour to a couple of steps a channel: the trace and the text layer round it apart)
    near = all(abs(((colour >> k) & 255) - ((pcolour >> k) & 255)) <= 2 for k in (0, 8, 16))
    return r.x0 - 0.5 <= cx <= r.x1 + 0.5 and r.y0 - 0.5 <= cy <= r.y1 + 0.5 and abs(size - psize) <= 0.1 and near


def unpainted(items: list, painted: list, key) -> list:
    """`items` (words or spans; `key(item)` gives box, type size, colour 0xRRGGBB and text) without
    the ones that are painted-out text (`painted_over`). The text printed again on top often lies
    in the same place, in the same type and colour ("Gross Sales Value" over a hidden "Segment
    EBIT", a year "2019" over the same "2019" moved a little), and the page's text layer may hold
    only the copy on top, so lying in a painted-out run is not enough: an item goes only when its
    words are that run's own words and no text printed over the run with those words lies nearer
    to it than the run does; each of the run's words takes one item away (two copies set in the
    very same place: one stays)."""
    def far(a, b) -> float:
        return sum(abs(float(a[i]) - float(b[i])) for i in range(4))

    def take(pool: list, toks: list) -> list | None:
        pool = list(pool)
        for t in toks:
            hit = next((i for i, p in enumerate(pool) if p == t), None)
            if hit is None:                     # a word the text layer cut apart ("▲" + "16%")
                hit = next((i for i, p in enumerate(pool) if t in p), None)
                if hit is None:
                    return None
                pool[hit] = pool[hit].replace(t, "", 1)
                if pool[hit]:
                    continue
            pool.pop(hit)
        return pool
    left = [o[3].split() for o in painted]
    out = []
    for it in items:
        box, size, colour, text = key(it)
        toks = text.split()
        gone = False
        for k, o in enumerate(painted):
            if not toks or not under_paint(box, size, colour, o):
                continue
            pool = take(left[k], toks)
            d = far(box, o[0])
            if pool is None or any(take(t.split(), toks) is not None and far(box, b) < d for b, t in o[4]):
                continue
            left[k], gone = pool, True
            break
        if not gone:
            out.append(it)
    return out


def glyph_marks(page: pymupdf.Page, words: list[Word]) -> list[Word]:
    """List marks a font draws under a combining mark's code (a dash glyph mapped to U+0336
    COMBINING LONG STROKE OVERLAY), which the text layer leaves out (a combining mark with no
    letter under it has no place in rawdict) but the page's text trace still places. Each one set
    alone at the head of a line — no word on it or right before it, the line's first word
    right after it (within two type sizes) — is a word of its own at its place, its own character,
    so the line reads as the point it is ("Dairy, Snacks …" under "▪ FMCG – Others …").

    So is an icon font's glyph (a private-use code, which the words leave out) set alone at the
    head of a line the same way: a word of its own, its own code, for font_marks to judge by how
    the document uses that font — a list's mark, or else left out of the words as before."""
    try:
        trace = page.get_texttrace()
    except Exception:  # noqa: BLE001 - no marks is a safe answer
        return []
    m = upright(page)
    out: list[Word] = []
    seen: set[tuple] = set()
    for sp in trace:
        size = float(sp.get("size") or 0.0)
        for ch in sp.get("chars") or ():
            c = chr(ch[0]) if ch[0] >= 0 else ""
            if not c or not (_lone_combining(c) or private_use(c)) or size < MIN_VISIBLE_PT:
                continue
            r = pymupdf.Rect(ch[3]) if m is None else pymupdf.Rect(ch[3]) * m
            ym = (r.y0 + r.y1) / 2
            on_line = [w for w in words if w.bbox[1] <= ym <= w.bbox[3] and not w.turned]
            if any(w.bbox[0] <= r.x0 + 0.5 and r.x0 - w.bbox[2] < size for w in on_line):
                continue                  # a letter under it or right before it: an accent, a strike, not a mark
            after = [w for w in on_line if w.bbox[0] > r.x0]
            first = min(after, key=lambda w: w.bbox[0], default=None)
            if first is None or first.bbox[0] - r.x0 > 2 * max(size, first.size or 0.0):
                continue
            k = (round(r.x0), round(ym))
            if k in seen:
                continue
            seen.add(k)
            # the mark's own advance is nil: it takes the space up to its line's first word, at
            # most half its type size (a dash's width)
            x1 = min(r.x0 + 0.5 * size, first.bbox[0] - 0.5)
            out.append(Word(c, (r.x0, first.bbox[1], max(x1, r.x0 + 0.5), first.bbox[3]), 1.0, size,
                            False, font=sp.get("font") or "", style=(False, False, 0)))
    return out


PAGE_SIZED = 0.9      # an image covering this much of the page is the page's background (or a scan)


def upright(page: pymupdf.Page) -> pymupdf.Matrix | None:
    """For a page the PDF tells viewers to turn (/Rotate 90, a landscape table set on a portrait
    sheet): the matrix from where PyMuPDF reports text, pictures and paths (the unturned sheet) to
    the page as it is shown, which is where page.rect and every rendering of the page are. None
    for a page shown as it is set. Everything read off a page goes through it, so a turned page
    reads like any other (its lines left to right) and its boxes match its pictures."""
    return page.rotation_matrix if getattr(page, "rotation", 0) % 360 else None


def _shown(page: pymupdf.Page, r) -> pymupdf.Rect:
    m = upright(page)
    return pymupdf.Rect(r) if m is None else pymupdf.Rect(r) * m


def _image_regions(page: pymupdf.Page) -> list[tuple[float, float, float, float]]:
    area = page.rect.width * page.rect.height
    out = []
    for img in page.get_images(full=True):
        for r in (_shown(page, r) for r in page.get_image_rects(img[0])):
            if r.width * r.height > 0.03 * area:
                out.append((r.x0, r.y0, r.x1, r.y1))
    # images drawn inside a form (a placed artwork) aren't found by their reference: the page's
    # list of drawn images has them all
    # An image of the list that holds a picture found by reference wholly inside it is the panel
    # behind that picture (a slide's coloured or soft-edged backdrop with the title set on it):
    # the picture is already found, and the panel's words are the page's text, not a picture's.
    refs = list(out)
    try:
        for info in page.get_image_info():
            r = pymupdf.Rect(info["bbox"])
            if any(r.x0 <= o[0] + 1 and r.y0 <= o[1] + 1 and r.x1 >= o[2] - 1 and r.y1 >= o[3] - 1
                   and (r.width * r.height) > 1.2 * (o[2] - o[0]) * (o[3] - o[1]) for o in refs):
                continue
            if r.width * r.height > 0.03 * area and not any(
                    abs(r.x0 - o[0]) < 1 and abs(r.y0 - o[1]) < 1 and abs(r.x1 - o[2]) < 1 and abs(r.y1 - o[3]) < 1 for o in out):
                out.append((r.x0, r.y0, r.x1, r.y1))
    except Exception:  # noqa: BLE001 - the references found above are a safe answer
        pass
    return out


def _logo_regions(page: pymupdf.Page) -> list[tuple[float, float, float, float]]:
    """Small placed images (logos, icons, badges, packs): under 3% of the page and narrow across
    it. A small picture may stand taller than a fifth of the page (a bottle or a portrait shot on
    a slide): under 3% of the page it is still no picture region (_image_regions), so a height
    cap left it in neither list and the page lost it. An image as tall as the page is an edge
    strip, not a picture. A page cut into many image tiles (some scanners do this) has none: its
    small images together cover much of the page (TILED_COVER). Many small pictures that cover
    little of it are a page's logos and packs (a brand table, a strip of brand logos), kept."""
    area = page.rect.width * page.rect.height
    out = []
    try:
        imgs = page.get_images(full=True)
    except Exception:  # noqa: BLE001
        return []
    for img in imgs:
        try:
            rects = page.get_image_rects(img[0])
        except Exception:  # noqa: BLE001
            continue
        for r in (_shown(page, r) for r in rects):
            if 0.0002 * area < r.width * r.height <= 0.03 * area and r.width < 0.3 * page.rect.width \
                    and r.height < 0.9 * page.rect.height:
                out.append((r.x0, r.y0, r.x1, r.y1))
    tiled = len(out) > 20 and sum((r[2] - r[0]) * (r[3] - r[1]) for r in out) >= TILED_COVER * area
    return [] if tiled else out


TILED_COVER = 0.5     # small images covering half the page or more between them are a scan's tiles


def vector_paths(page: pymupdf.Page) -> list[tuple[pymupdf.Rect, tuple | None]]:
    """(rect, fill colour or None) of every vector path on the page.

    Never use page.get_drawings, or get_cdrawings without a callback: they build every
    path, with all its segments, at once. A page of vector artwork can hold tens of
    thousands of paths (ITC page with a 16k-path illustration: ~400 MB), which got the
    worker killed for running out of memory. The callback streams paths one at a time."""
    out: list[tuple[pymupdf.Rect, tuple | None]] = []
    m = upright(page)
    page.get_cdrawings(callback=lambda d: out.append((pymupdf.Rect(d["rect"]) if m is None else pymupdf.Rect(d["rect"]) * m,
                                                      d.get("fill"))))
    return out


def _triangle(d: dict) -> tuple[str, tuple] | None:
    """(mark, bbox) for a filled triangle — a path of three straight sides — pointing up, down,
    right or left; None for any other shape."""
    r = pymupdf.Rect(d["rect"])
    # (how small it is, against the value beside it, is drawn_marks' test)
    if not d.get("fill") or r.width <= 0 or r.height <= 0:
        return None
    items = d.get("items") or []
    if not items or any(it[0] != "l" for it in items) or len(items) > 4:
        return None
    pts: list[tuple[float, float]] = []
    for it in items:
        for q in it[1:3]:
            q = (float(q[0]), float(q[1]))
            if not any(abs(q[0] - o[0]) < 0.5 and abs(q[1] - o[1]) < 0.5 for o in pts):
                pts.append(q)
    if len(pts) != 3:
        return None
    w, h = r.width, r.height
    by_y = sorted(pts, key=lambda q: q[1])
    by_x = sorted(pts, key=lambda q: q[0])
    if abs(by_y[1][1] - by_y[2][1]) < 0.2 * h and by_y[0][1] < by_y[1][1] - 0.5 * h:
        mark = "▲"
    elif abs(by_y[0][1] - by_y[1][1]) < 0.2 * h and by_y[2][1] > by_y[1][1] + 0.5 * h:
        mark = "▼"
    elif abs(by_x[0][0] - by_x[1][0]) < 0.2 * w and by_x[2][0] > by_x[1][0] + 0.5 * w:
        mark = "►"
    elif abs(by_x[1][0] - by_x[2][0]) < 0.2 * w and by_x[0][0] < by_x[1][0] - 0.5 * w:
        mark = "◄"
    else:
        return None
    return mark, (r.x0, r.y0, r.x1, r.y1)


def drawn_marks(page: pymupdf.Page, values: list[tuple[float, float, float, float]]) -> list[tuple[str, tuple, int]]:
    """Direction marks drawn as shapes, not typed: a small filled triangle set right before or
    after a value (`values`: the boxes of digit-bearing words) on the same line ("▲12.0%" in a KPI
    tile). Each as (▲ ▼ ► ◄ by the way it points, its box, its fill as 0xRRGGBB), so the page can
    say it in text, in its colour. A triangle with no value beside it (a decoration, a play
    button) is none. Paths are streamed one at a time (see vector_paths)."""
    tris: list[tuple[str, tuple, int]] = []

    def take(d: dict) -> None:
        t = _triangle(d)
        if t:
            f = d["fill"]
            tris.append((t[0], t[1], (round(f[0] * 255) << 16) | (round(f[1] * 255) << 8) | round(f[2] * 255)))
    try:
        page.get_cdrawings(callback=take)
    except Exception:  # noqa: BLE001 - no marks is a safe answer
        return []
    out = []
    for mark, b, colour in tris:
        th = b[3] - b[1]
        for v in values:
            vh = v[3] - v[1]
            same_line = v[1] - 0.3 * vh <= (b[1] + b[3]) / 2 <= v[3] + 0.3 * vh and th <= 1.6 * vh
            gap = v[0] - b[2] if b[2] <= v[0] + 1 else b[0] - v[2]
            if same_line and -1 <= gap <= 0.8 * vh:
                out.append((mark, b, colour))
                break
    return out


def _rules(page: pymupdf.Page) -> list[tuple[float, float, float]]:
    """Horizontal rules: paths no thicker than a heavy rule (1.5 pt) and at least 20 pt long."""
    return [(r.x0, (r.y0 + r.y1) / 2, r.x1) for r, _fill in vector_paths(page) if r.height <= 1.5 and r.width >= 20]


# A divider is a stroke at most this thick, running at least this share of the page's height: a
# line drawn down between two columns, not a table's or a box's short edge.
DIVIDER_MAX_PT = 2.5
DIVIDER_MIN_SHARE = 0.25


def _dividers(page: pymupdf.Page) -> list[tuple[float, float, float, float]]:
    """Vertical lines drawn down the page between columns (layout reads each side as a column
    when no text crosses the line)."""
    H = page.rect.height
    return [(r.x0, r.y0, r.x1, r.y1) for r, _fill in vector_paths(page)
            if r.width <= DIVIDER_MAX_PT and r.height >= DIVIDER_MIN_SHARE * H]


BOX_MAX_SHARE = 0.25   # a shape or image larger than this share of the page is a backdrop or panel, not one box
PANEL_MAX_SHARE = 0.6  # ...but a frame up to this share is a column's panel, read whole (a third of a slide's width, its full height)
BOX_MIN_PT = 8.0       # ... and one narrower or lower than this is a rule, a tick or a speck
BOX_MAX_PATHS = 3000   # a page of vector artwork (thousands of paths) is a drawing, not boxes: none read


def _boxes(page: pymupdf.Page, max_share: float = None) -> list[tuple[float, float, float, float]]:
    """Drawn boxes on the page: filled or outlined shapes (rectangles, rounded boxes, arrows) and
    placed images, each between a rule and a quarter of the page in size (`max_share` of it when
    given: the frames a page's columns stand in, read whole, PANEL_MAX_SHARE)."""
    max_share = BOX_MAX_SHARE if max_share is None else max_share
    area = page.rect.width * page.rect.height
    out: list[tuple[float, float, float, float]] = []
    paths = vector_paths(page)
    if len(paths) > BOX_MAX_PATHS:
        return []
    rects = [r for r, _fill in paths]
    try:
        rects += [_shown(page, info["bbox"]) for info in page.get_image_info()]
    except Exception:  # noqa: BLE001 - the shapes alone are a safe answer
        pass
    for r in rects:
        if r.width >= BOX_MIN_PT and r.height >= BOX_MIN_PT and r.width * r.height <= max_share * area:
            out.append((r.x0, r.y0, r.x1, r.y1))
    return out


PAPER_WHITE = 0.98   # each colour channel at least this: the white of the paper


def _colour_bars(page: pymupdf.Page) -> list[tuple[float, float, float, float]]:
    """Shapes filled in a colour, not the paper's white (PAPER_WHITE), wider than they are tall,
    between a rule (BOX_MIN_PT) and a quarter of the page (BOX_MAX_SHARE): the bars a label can be
    set on. Streamed (see vector_paths); none on a page of vector artwork (BOX_MAX_PATHS)."""
    area = page.rect.width * page.rect.height
    paths = vector_paths(page)
    if len(paths) > BOX_MAX_PATHS:
        return []
    return [(r.x0, r.y0, r.x1, r.y1) for r, fill in paths
            if fill and not all(c >= PAPER_WHITE for c in fill[:3]) and r.width > r.height >= BOX_MIN_PT
            and r.width * r.height <= BOX_MAX_SHARE * area]


def _blank_boxes(page: pymupdf.Page) -> list[tuple[float, float, float, float]]:
    """Filled shapes that can't be seen: filled in white, with no outline, on bare paper (no
    shape painted under their middle before them, no picture there) — a spreadsheet's white cell
    fills behind a signature block. They frame nothing: no panel is read from them. (A white
    card on a coloured slide, or one with an outline, is seen.) Streamed (see vector_paths)."""
    m = upright(page)
    painted: list[tuple[pymupdf.Rect, bool]] = []      # (rect, white fill) in paint order
    out: list[tuple[float, float, float, float]] = []
    outlined: list[pymupdf.Rect] = []                   # shapes drawn with an outline

    def white(fill) -> bool:
        return bool(fill) and all(c >= PAPER_WHITE for c in fill)

    def take(d: dict) -> None:
        r = pymupdf.Rect(d["rect"]) if m is None else pymupdf.Rect(d["rect"]) * m
        fill = d.get("fill")
        if white(fill) and not d.get("color") and (d.get("fill_opacity") is None or d.get("fill_opacity") >= 0.99):
            c = pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
            if not any(not w and q.contains(c) for q, w in painted):
                out.append((r.x0, r.y0, r.x1, r.y1))
        if fill or d.get("color"):
            painted.append((r, white(fill) and not d.get("color")))
        if d.get("color"):
            outlined.append(r)
    page.get_cdrawings(callback=take)
    # (a white box whose outline is drawn as a path of its own is seen: its frame)
    out = [b for b in out if not any(abs(q.x0 - b[0]) <= 1 and abs(q.y0 - b[1]) <= 1 and abs(q.x1 - b[2]) <= 1
                                     and abs(q.y1 - b[3]) <= 1 for q in outlined)]
    if not out:
        return []
    try:
        pics = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
    except Exception:  # noqa: BLE001 - without the pictures, no box is called blank
        return []
    return [b for b in out if not any(q.contains(pymupdf.Point((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)) for q in pics)]


def _subpath_boxes(items: list) -> list[pymupdf.Rect]:
    """The boxes of a path's separate shapes: a rectangle each, and each run of lines and curves
    that carries on from the point the last one ended at."""
    boxes: list[pymupdf.Rect] = []
    end = None
    for it in items:
        if it[0] == "re":
            boxes.append(pymupdf.Rect(it[1]))
            end = None
            continue
        if it[0] == "qu":
            boxes.append(pymupdf.Quad(it[1]).rect)
            end = None
            continue
        pts = [pymupdf.Point(q) for q in it[1:] if isinstance(q, (tuple, list, pymupdf.Point)) and len(q) == 2]
        if not pts:
            continue
        if end is not None and boxes and abs(pts[0].x - end.x) < 0.01 and abs(pts[0].y - end.y) < 0.01:
            for q in pts:
                boxes[-1] |= q
        else:
            r = pymupdf.Rect(pts[0], pts[0])
            for q in pts[1:]:
                r |= q
            boxes.append(r)
        end = pts[-1]
    return boxes


def _filled_marks(page: pymupdf.Page) -> list[tuple[pymupdf.Rect, tuple]]:
    """(rect, fill) of every filled shape, a path drawn as several separate shapes (the bars of
    one series, filled in one go, as rectangles or as outlines of lines) counted shape by shape —
    when the shapes stand apart (no two overlap). Streamed (see vector_paths)."""
    out: list[tuple[pymupdf.Rect, tuple]] = []
    m = upright(page)

    def take(d: dict) -> None:
        fill = d.get("fill")
        if not fill:
            return
        boxes = _subpath_boxes(d.get("items") or [])

        def overlap(a: pymupdf.Rect, b: pymupdf.Rect) -> float:
            return max(0.0, min(a.x1, b.x1) - max(a.x0, b.x0)) * max(0.0, min(a.y1, b.y1) - max(a.y0, b.y0))
        if len(boxes) < 2 or any(overlap(a, b) > 0 for i, a in enumerate(boxes) for b in boxes[i + 1:]):
            boxes = [pymupdf.Rect(d["rect"])]
        out.extend((b if m is None else b * m, fill) for b in boxes)
    page.get_cdrawings(callback=take)
    return out


def _word_lines(page: pymupdf.Page) -> list[tuple[pymupdf.Rect, bool]]:
    """Each text line's box, and whether it holds a word (two letters or more)."""
    lines: dict[tuple, list] = {}
    for w in page.get_text("words"):
        lines.setdefault((w[5], w[6]), []).append(w)
    out = []
    for ws in lines.values():
        box = pymupdf.Rect(min(w[0] for w in ws), min(w[1] for w in ws), max(w[2] for w in ws), max(w[3] for w in ws))
        out.append((box, any(sum(c.isalpha() for c in w[4]) >= 2 for w in ws)))
    return out


CARD_LINES = 2     # a shape holding this many lines of words is a card of text (its heading and a point at least)
ICON_SHARE = 0.1   # a mark under this share of the card it lies in is the card's icon
CHART_MARKS = 3    # a vector chart has this many filled marks at least (_chart_regions' groups)
SERIES_LEVEL = 1.5  # pt: marks whose feet (or left ends) lie this close stand on one line


PASSAGE_INSIDE = 0.5   # a passage with less than this share of its box inside a chart's margin lies outside it


def _passages(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """The boxes of the text layer's blocks of two lines or more holding words (two letters or
    more): passages of the page's text."""
    out = []
    try:
        for b in page.get_text("dict")["blocks"]:
            lines = [ln for ln in b.get("lines", ()) if any(sum(ch.isalpha() for ch in sp["text"]) >= 2 for sp in ln["spans"])]
            if len(lines) >= 2:
                out.append(pymupdf.Rect(b["bbox"]))       # (the text layer's own space, as _word_lines)
    except Exception:  # noqa: BLE001 - no passages known: the margin stays as it was
        return []
    return out


def _chart_regions(page: pymupdf.Page) -> list[tuple[float, float, float, float]]:
    """Groups of >=3 filled, coloured shapes (bars, pie slices) = likely vector chart.

    A filled band that holds a line of words of its own, set at most of its height (a slide's
    title bar, a section's heading bar), is the ground of that text, not a mark of a chart: a
    chart's bars hold at most their values, or a label small against the bar."""
    lines = _word_lines(page)
    shapes = []
    bands: list[pymupdf.Rect] = []
    for r, fill in _filled_marks(page):
        if r.width * r.height < 40:
            continue
        if all(abs(c - fill[0]) < 0.05 for c in fill) and fill[0] > 0.85:   # white/near-white
            continue
        if r.height < 2 or r.width < 2:                                     # rules / lines
            continue
        if any(worded and box.x0 >= r.x0 - 1 and box.x1 <= r.x1 + 1 and box.y0 >= r.y0 - 1 and box.y1 <= r.y1 + 1
               and box.height >= 0.4 * r.height for box, worded in lines):
            bands.append(r)
            continue
        shapes.append(r)
    # A small mark drawn inside a shape that holds lines of words (a card: a heading and its
    # points) is that card's icon, drawn in a piece or two (a crown and its base): no mark of a
    # chart, so a card with a two-piece icon is never read as a chart of three marks. Small: under
    # a tenth of the card. A card is a box, no bigger than BOX_MAX_SHARE of the page: a fill
    # behind the whole slide holds every line on it and is the page's ground, not a card. But
    # marks that stand as a series are a chart's, never an icon's pieces: bars standing side by
    # side on one baseline (their feet level) or set one under another against one axis (their
    # left ends level), as many as a chart has marks (CHART_MARKS) — a bar chart drawn on a light
    # panel that holds its labels. An icon is one drawn shape or two, its pieces stacked into one
    # figure (a crown on its base), not stood in a row.
    page_area = page.rect.width * page.rect.height

    def card(r: pymupdf.Rect) -> bool:
        return r.width * r.height <= BOX_MAX_SHARE * page_area and \
            sum(1 for box, worded in lines if worded and r.contains(box)) >= CARD_LINES

    def in_series(r: pymupdf.Rect, marks: list) -> bool:
        feet = [m for m in marks if abs(m.y1 - r.y1) <= SERIES_LEVEL and (m is r or m.x0 >= r.x1 or m.x1 <= r.x0)]
        ends = [m for m in marks if abs(m.x0 - r.x0) <= SERIES_LEVEL and (m is r or m.y0 >= r.y1 or m.y1 <= r.y0)]
        return len(feet) >= CHART_MARKS or len(ends) >= CHART_MARKS

    icons: set[int] = set()
    for c in shapes:
        if card(c):
            marks = [r for r in shapes if r is not c and c.contains(r) and r.width * r.height < ICON_SHARE * c.width * c.height]
            icons |= {id(r) for r in marks if not in_series(r, marks)}
    shapes = [r for r in shapes if id(r) not in icons]
    # Transitive clustering: shapes within GAP of each other belong to one chart.
    GAP = 60.0
    groups: list[pymupdf.Rect] = []
    counts: list[int] = []
    for r in shapes:
        groups.append(pymupdf.Rect(r))
        counts.append(1)
    merged = True
    while merged:
        merged = False
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                if (groups[i] + (-GAP, -GAP, GAP, GAP)).intersects(groups[j]):
                    groups[i] |= groups[j]
                    counts[i] += counts[j]
                    del groups[j], counts[j]
                    merged = True
                    break
            if merged:
                break
    out = []
    passages = _passages(page) if any(n >= CHART_MARKS for n in counts) else []
    for g, n in zip(groups, counts):
        if n >= CHART_MARKS:
            e = (g + (-10, -30, 10, 30)) & page.rect
            # The margin taken round the marks (for their values, axis and name) stops at a band
            # of words beside them (a caption bar, a heading bar): the band is the page's, and a
            # cut-out never shows a slice of it emptied of its words. So it does at a passage of the
            # page's text that the margin only reaches into — a block of two lines or more lying
            # mostly outside it, its lines running across the whole margin and past it on both
            # sides (the lines of an intro over a brand's logo, of the paragraph under it): those
            # are the page's lines, never a cut-out's.
            for b in bands + [r for r in passages if r.x0 < e.x0 and r.x1 > e.x1
                              and (r & e).get_area() < PASSAGE_INSIDE * r.get_area()]:
                if not b.intersects(e) or b.intersects(g):
                    continue
                if b.y1 <= g.y0:
                    e.y0 = max(e.y0, b.y1)
                elif b.y0 >= g.y1:
                    e.y1 = min(e.y1, b.y0)
                elif b.x1 <= g.x0:
                    e.x0 = max(e.x0, b.x1)
                elif b.x0 >= g.x1:
                    e.x1 = min(e.x1, b.x0)
            out.append((e.x0, e.y0, e.x1, e.y1))
    # A line chart: its series drawn as one stroked line (no bars), with its values set by it.
    for g in _line_series(page):
        e = (g + (-10, -30, 10, 30)) & page.rect
        for k, o in enumerate(out):
            if e.intersects(pymupdf.Rect(o)):        # a line drawn over bars: one chart
                out[k] = tuple(pymupdf.Rect(o) | e)
                break
        else:
            out.append((e.x0, e.y0, e.x1, e.y1))
    return out


LINE_MIN_POINTS = 4    # a line chart's series joins at least this many points (three periods' line is a chevron)


def _line_series(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Line charts drawn with strokes: a solid stroked line through LINE_MIN_POINTS or more points,
    each further right than the one before and not all level (a series over periods, not a rule,
    an arrow or a connector going back on itself), with three or more numbers set within its
    width and a line's height or two above or below it (its values). The area is the line with
    the axis drawn under it (a rule across most of its width, below it and above its period
    labels). Streamed (see vector_paths)."""
    m = upright(page)
    series: list[pymupdf.Rect] = []
    rules: list[pymupdf.Rect] = []

    def take(d: dict) -> None:
        if d.get("fill") is not None or not d.get("color"):
            return
        r = pymupdf.Rect(d["rect"]) if m is None else pymupdf.Rect(d["rect"]) * m
        if r.height <= 1.5 and r.width >= 20:
            rules.append(r)
            return
        items = d.get("items") or []
        dashes = str(d.get("dashes") or "")
        # (straight or smoothed segments, "l" or "c", each item (kind, start, …, end); a dashed
        # stroke is a reference line, an average's, not a series)
        if len(items) + 1 < LINE_MIN_POINTS or any(it[0] not in ("l", "c") for it in items) or \
                dashes.replace(" ", "") not in ("", "[]0"):
            return
        pts = [items[0][1]] + [it[-1] for it in items]
        if any(abs(it[1][0] - prev[-1][0]) > 0.5 or abs(it[1][1] - prev[-1][1]) > 0.5 for prev, it in zip(items, items[1:])):
            return                                     # not one line joined end to end
        if any(b[0] <= a[0] for a, b in zip(pts, pts[1:])) or max(q[1] for q in pts) - min(q[1] for q in pts) < 2:
            return
        series.append(r)
    page.get_cdrawings(callback=take)
    if not series:
        return []
    words = [(pymupdf.Rect(w[:4]), w[4]) for w in page.get_text("words")]
    if m is not None:
        words = [(r * m, t) for r, t in words]
    out = []
    for r in series:
        h = max((wr.height for wr, _t in words), default=10.0)
        near = [t for wr, t in words if r.x0 - h <= (wr.x0 + wr.x1) / 2 <= r.x1 + h
                and r.y0 - 2.5 * h <= (wr.y0 + wr.y1) / 2 <= r.y1 + 2.5 * h and any(ch.isdigit() for ch in t)]
        if len(near) < 3:
            continue
        g = pymupdf.Rect(r)
        for a in rules:
            if a.y0 >= r.y1 and a.y0 - r.y1 <= 4 * h and min(a.x1, r.x1) - max(a.x0, r.x0) >= 0.8 * r.width:
                # (by its corners: a hairline's rectangle has no height, and a union skips it)
                g = pymupdf.Rect(min(g.x0, a.x0), min(g.y0, a.y0), max(g.x1, a.x1), max(g.y1, a.y1))
                break
        out.append(g)
    return out


def _classify(page: pymupdf.Page):
    hidden: list = []
    words, total, bad = text_layer_words(page, hidden=hidden)
    image_regions = _image_regions(page)
    area = page.rect.width * page.rect.height
    image_cover = sum((r[2] - r[0]) * (r[3] - r[1]) for r in image_regions) / area
    if total < 20 and image_cover > 0.5:
        method, reason = "ocr", "no text layer (scanned page)"
    elif total >= 20 and bad / total > 0.02:
        method, reason = "ocr", f"text layer unusable ({bad} of {total} characters unreadable)"
    elif total < 20 and not image_regions:
        method, reason = "text_layer", "page has little or no text"
    elif total < 20:
        method, reason = "ocr", "text layer nearly empty"
    else:
        method, reason = "text_layer", "usable text layer"
    # A page-sized image under a usable text layer is a scan with an (invisible) OCR layer or a
    # slide template's full-page background: either way it isn't a picture on the page. Keep
    # the text layer; re-extraction will check it visually. The smaller pictures set on top of
    # a page-sized one (a diagram, charts drawn as images) are still pictures, so their labels
    # stay with them. (A scan cut into strips has no page-sized image: it keeps none, as before.)
    if method == "text_layer" and image_cover > 0.6:
        page_sized = [r for r in image_regions if (r[2] - r[0]) * (r[3] - r[1]) >= PAGE_SIZED * area]
        on_top = [r for r in image_regions if r not in page_sized]
        # A scan cut into strips is bands across the page; pictures that each take only part of
        # its width and height (a collage of creatives) are pictures, kept as they are.
        strips = all(r[2] - r[0] >= 0.9 * page.rect.width or r[3] - r[1] >= 0.9 * page.rect.height
                     for r in image_regions if r not in page_sized)
        if page_sized and on_top:
            # ...except the part of a page-sized photo the panels laid over it leave uncovered,
            # with no words on it: that is the photo as the reader sees it (the same rule the web
            # page reads pictures by, render.elements._shown_through)
            from app.render.elements import _shown_through
            image_regions = on_top + [tuple(b) for b in _shown_through(page, page_sized, on_top, [w.bbox for w in words])]
        elif page_sized or strips:
            reason = "text layer over a full-page image (previously OCR'd scan)"
            image_regions = []
    hidden_numbers = sum(1 for w in hidden if any(ch.isdigit() for ch in w.text))
    return words, method, reason, image_regions, hidden_numbers


def page_kinds(doc: pymupdf.Document) -> tuple[bool, bool]:
    """(any page is read from its text layer, any page is read with OCR), quickly, for the
    upload screen.

    The same tests as _classify — fewer than 20 characters plus a picture is a scanned page,
    more than 2% unreadable characters is an unusable text layer — on PyMuPDF's plain text
    instead of per-character data: around 10 ms a page rather than 100+. It stops as soon as
    it has seen one page of each kind."""
    text = scanned = False
    for page in doc:
        chars = page.get_text("text").replace("\n", "")
        if len(chars) >= 20:
            if sum(1 for c in chars if _bad_char(c)) / len(chars) > 0.02:
                scanned = True       # unusable text layer: the page is read with OCR
            else:
                text = True
        else:
            area = page.rect.width * page.rect.height
            if any((b[2] - b[0]) * (b[3] - b[1]) > 0.03 * area for b in (i["bbox"] for i in page.get_image_info())):
                scanned = True
            else:
                text = True          # a near-empty page with no picture is read from its text layer
        if text and scanned:
            break
    return text, scanned


def read_page(page: pymupdf.Page) -> PageData:
    return read_pages(page.parent, [page.number])[0]


def read_pages(doc: pymupdf.Document, numbers: list[int] | None = None, *, workers: int = 4,
               progress=None) -> list[PageData]:
    """Read pages; scanned pages are OCR'd in parallel (rendering stays single-threaded,
    since PyMuPDF documents aren't thread-safe)."""
    from concurrent.futures import ThreadPoolExecutor

    numbers = list(range(doc.page_count)) if numbers is None else numbers
    results: dict[int, PageData] = {}
    pending = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i, n in enumerate(numbers):
            page = doc[n]
            words, method, reason, image_regions, hidden_numbers = _classify(page)
            if method == "ocr":
                pending[n] = (pool.submit(ocr.run_prepared, ocr.prepare_page(page)), reason)
            else:
                # a direction mark drawn as a triangle beside a value is a word of the page: "▲" in its colour
                values = [w.bbox for w in words if any(ch.isdigit() for ch in w.text)]
                words = words + [Word(m, b, 1.0, b[3] - b[1], False, style=(False, False, c))
                                 for m, b, c in drawn_marks(page, values)]
                # a list dash the font draws under a combining stroke's code is the line's mark
                words = words + glyph_marks(page, words)
                results[n] = PageData(n + 1, page.rect.width, page.rect.height, method, words, reason,
                                      image_regions, _chart_regions(page), hidden_numbers,
                                      logo_regions=_logo_regions(page), rules=_rules(page),
                                      dividers=_dividers(page), boxes=_boxes(page), blank_boxes=_blank_boxes(page),
                                      colour_bars=_colour_bars(page))
            if progress:
                progress(i + 1, len(numbers))
        for n, (fut, reason) in pending.items():
            page = doc[n]
            words = [Word(w.text, w.bbox, w.conf, w.bbox[3] - w.bbox[1], src=w.src) for w in fut.result()]
            results[n] = PageData(n + 1, page.rect.width, page.rect.height, "ocr", words, reason, [], [],
                                  logo_regions=_logo_regions(page))
    font_marks([results[n] for n in numbers if results[n].method != "ocr"])
    # (the fonts the document draws symbols in: a digit set in one is an icon — noise.icon_font_words)
    symbols = symbol_fonts(doc)
    for n in numbers:
        if results[n].method != "ocr":
            results[n].symbol_fonts = symbols
    return [results[n] for n in numbers]


FONT_MARK_LINES = 2      # lines a font opens with its lone letter, at least, to be a font of list marks
FONT_MARK_SIZE = 1.3     # ... a letter at most this much bigger than the word after it (a drop cap is far bigger)
LIST_BULLET = "\u2022"


def font_marks(pages: list["PageData"]) -> None:
    """List marks a symbol font draws under a letter's code: the text layer reads "z" where the
    page shows a bullet. A font that the document uses for nothing but one and the same letter,
    each opening its line, a gap before the line's first word (set in another font, about its
    size; no word right before it), on FONT_MARK_LINES lines or more, draws marks: each is read as the list mark it is, so
    the line reads as the point it is. Decided by how the document uses the font — never by the
    font's name; a font that sets any other text anywhere, a lettered list (A, B, C) or a drop cap
    is left as it is. So too a font set in nothing but an icon font's glyphs (private-use codes,
    which glyph_marks hands in alone at their lines' heads), whatever glyphs they are: never
    letters, so no lettered list is mistaken for marks; one that marks no list is dropped again.
    In place, on the pages' words."""
    uses: dict[str, list[tuple[int, int]]] = {}
    for pi, pd in enumerate(pages):
        for k, w in enumerate(pd.words):
            if w.font and not w.invisible:
                uses.setdefault(w.font, []).append((pi, k))
    for font, at in uses.items():
        texts = {pages[pi].words[k].text for pi, k in at}
        # (an icon font's glyphs — private-use codes, read by glyph_marks — are never letters, so
        # no lettered list is mistaken for marks: a font set only in them may draw several kinds,
        # a square bullet on one slide and an arrow on another)
        icon_font = all(len(t) == 1 and private_use(t) for t in texts)
        if len(at) < FONT_MARK_LINES or not icon_font and (
                len(texts) != 1 or len(next(iter(texts))) != 1 or not next(iter(texts)).isalpha()):
            continue

        def opens(pi: int, k: int) -> bool:
            w = pages[pi].words[k]
            line = [o for o in pages[pi].words if o is not w and not o.turned
                    and abs(o.yc - w.yc) <= 0.5 * max(w.h, o.h, 1.0)]
            # (a word right before it — within a type size, a word space or so — and it opens no
            # line; words further left are another column's, past its gutter)
            if w.turned or any(w.bbox[0] - max(w.size, o.size) <= o.bbox[2] <= w.bbox[0] + 0.5 for o in line):
                return False
            nxt = min((o for o in line if o.bbox[0] >= w.bbox[2] - 0.5), key=lambda o: o.bbox[0], default=None)
            return nxt is not None and nxt.font != font and w.size <= FONT_MARK_SIZE * max(nxt.size, 1.0) \
                and 0.1 * w.size <= nxt.bbox[0] - w.bbox[2] <= 2 * max(w.size, nxt.size)
        if all(opens(pi, k) for pi, k in at):
            for pi, k in at:
                w = pages[pi].words[k]
                pages[pi].words[k] = Word(LIST_BULLET, w.bbox, w.conf, w.size, w.bold, src=w.src, font=w.font,
                                          invisible=w.invisible, style=w.style, turned=w.turned, turn_dir=w.turn_dir, seq=w.seq)
    # (an icon font's glyph that marks no list — one alone before an address, or a font that sets
    # other text too — stays out of the words, as the words always leave private-use codes out)
    for pd in pages:
        if any(len(w.text) == 1 and private_use(w.text) for w in pd.words):
            pd.words = [w for w in pd.words if not (len(w.text) == 1 and private_use(w.text))]


_FD_SYMBOLIC, _FD_NONSYMBOLIC = 1 << 2, 1 << 5     # PDF font descriptor flags (PDF 32000 table 121)


def symbol_fonts(doc: pymupdf.Document) -> frozenset[str]:
    """The fonts the document draws symbols in, not text (a tick, a phone, an arrow, a square
    bullet), by their names as spans carry them. Decided by how the document uses each font and by
    the font's own program, never by its name. A font is one when, over the whole document,
      * it sets no word of two letters or digits or more: only lone glyphs; and
      * it draws none of the characters the text layer names for them: each is a private-use code
        (an icon font's own) or one the font's program keeps no glyph for under that character's
        Unicode code (a symbol font files its glyphs under codes of its own: its character map is
        a symbol map, or it has none). A font the file does not carry is one when its descriptor
        flags it Symbolic.
    A font that sets words, or one that draws the very characters it is named for (a text face
    used only for a "•", a chart's axis face used only for digits), is a text face. A digit set in
    a symbol font is an icon, never a number (noise.icon_font_words); its glyphs stay in the page's
    artwork, never re-set in a text face (render.pages). Remembered on the document."""
    cached = getattr(doc, "_symbol_fonts", None)
    if cached is None:
        cached = _symbol_fonts(doc)
        try:
            doc._symbol_fonts = cached
        except Exception:  # noqa: BLE001 - no place to keep it: worked out each time
            pass
    return cached


def lone_glyph_fonts(doc: pymupdf.Document) -> frozenset[str]:
    """The fonts the document sets only as lone glyphs — never a word of two letters or digits or
    more — by their names as spans carry them: symbol fonts, and fonts set for one sign apart (a
    bullet, a rupee font typed on the grave-accent key). A sign set in one whose glyph nobody could
    read (glyphs.page_reads: nothing on its page to calibrate the comparison) is kept in the page's
    artwork, never re-set as the key the text layer names (render.pages)."""
    chars, worded, _ = _font_use(doc)
    return frozenset(name for name, cs in chars.items() if cs and name not in worded)


def _font_use(doc: pymupdf.Document) -> tuple[dict[str, set[str]], set[str], dict[str, set[int]]]:
    """(characters each font sets, fonts that set a word of two letters or digits or more, each
    font's embedded programs by font_key) over the whole document. Remembered on the document."""
    cached = getattr(doc, "_font_use", None)
    if cached is None:
        cached = _read_font_use(doc)
        try:
            doc._font_use = cached
        except Exception:  # noqa: BLE001 - no place to keep it: worked out each time
            pass
    return cached


def _read_font_use(doc: pymupdf.Document) -> tuple[dict[str, set[str]], set[str], dict[str, set[int]]]:
    chars: dict[str, set[str]] = {}
    worded: set[str] = set()
    xrefs: dict[str, set[int]] = {}
    for page in doc:
        try:
            blocks = page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP)["blocks"]
            fonts = page.get_fonts(full=True)
        except Exception:  # noqa: BLE001 - a page we can't read tells nothing of its fonts
            continue
        for f in fonts:
            xrefs.setdefault(glyphs.font_key(str(f[3])), set()).add(f[0])
        for sp in (sp for b in blocks for ln in b.get("lines", ()) for sp in ln["spans"]):
            # (a control character is never printed: it is no glyph of the font's)
            shown = [w for w in ("".join(c for c in t if unicodedata.category(c) != "Cc") for t in sp["text"].split()) if w]
            if any(sum(c.isalnum() for c in w) >= 2 for w in shown):
                worded.add(sp["font"])
            chars.setdefault(sp["font"], set()).update(c for w in shown for c in w)
    return chars, worded, xrefs


def _symbol_fonts(doc: pymupdf.Document) -> frozenset[str]:
    chars, _, xrefs = _font_use(doc)
    out = set()
    for name in lone_glyph_fonts(doc):
        cs = chars[name]
        programs = [p for x in sorted(xrefs.get(glyphs.font_key(name), ())) if (p := _program(doc, x)) is not None]
        if programs:
            if all(private_use(c) or not any(has(ord(c)) for has in programs) for c in cs):
                out.add(name)
        elif any(_descriptor_flags(doc, x) & (_FD_SYMBOLIC | _FD_NONSYMBOLIC) == _FD_SYMBOLIC
                 for x in xrefs.get(glyphs.font_key(name), ())):
            out.add(name)
    return frozenset(out)


def _program(doc: pymupdf.Document, xref: int):
    """The embedded font program's glyph lookup by Unicode code (has_glyph), or None when the file
    carries no program for the font (or one MuPDF can't open). A TrueType program whose character
    map holds no Unicode subtable — only a symbol map, (3, 0) — looks up nothing by Unicode."""
    try:
        program = doc.extract_font(xref)[3] or b""
        if not program:
            return None
        font = pymupdf.Font(fontbuffer=program)
    except Exception:  # noqa: BLE001
        return None
    if program[:4] in (b"\x00\x01\x00\x00", b"true") and not _unicode_cmap(program):
        return lambda cp: 0
    return font.has_glyph


def _unicode_cmap(program: bytes) -> bool:
    """Whether a TrueType program's character map holds a Unicode subtable (platform 0, or
    Windows Unicode BMP / full: (3, 1), (3, 10))."""
    try:
        for i in range(struct.unpack(">H", program[4:6])[0]):
            tag, _, off, _ = struct.unpack(">4sIII", program[12 + 16 * i: 28 + 16 * i])
            if tag == b"cmap":
                n = struct.unpack(">H", program[off + 2: off + 4])[0]
                subs = [struct.unpack(">HH", program[off + 4 + 8 * j: off + 8 + 8 * j]) for j in range(n)]
                return any(p == 0 or (p, e) in ((3, 1), (3, 10)) for p, e in subs)
    except struct.error:
        pass
    return False


def _descriptor_flags(doc: pymupdf.Document, xref: int) -> int:
    """The /Flags of a font's descriptor (a composite font's: its descendant's); 0 when none."""
    try:
        kind, val = doc.xref_get_key(xref, "FontDescriptor")
        if kind != "xref":
            kind, val = doc.xref_get_key(xref, "DescendantFonts")
            if kind == "xref":
                val = doc.xref_object(int(val.split()[0]), compressed=True)
            head = val.strip("[] ").split()
            if len(head) < 3 or head[2] != "R":
                return 0
            kind, val = doc.xref_get_key(int(head[0]), "FontDescriptor")
        if kind != "xref":
            return 0
        t, v = doc.xref_get_key(int(val.split()[0]), "Flags")
        return int(v) if t == "int" else 0
    except Exception:  # noqa: BLE001 - a descriptor we can't read declares nothing
        return 0

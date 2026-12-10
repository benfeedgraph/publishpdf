"""Page-faithful web edition: every PDF page becomes a web page that looks the same as
the PDF, with its words as real HTML text laid over the page artwork.

For each page:
  * background — the page rendered to an image with the text we lay over it removed
    (photos, colours, rules and charts stay exactly as designed);
  * text — the page's own words, positioned where the PDF prints them, sized as a
    share of the page width so the page scales on any screen, and stretched to the
    PDF's exact line width (measured server-side with the very font file the browser
    loads) so lines land where they do in the PDF;
  * links — the PDF's own link areas, as working links.

Numbers follow the zero-discrepancy rule: a digit reaches the HTML only as a figure
(its exact PDF string, via data-fig). Any other digit — page numbers, footnote marks,
a figure that wraps across lines, rotated text — stays in the background image,
visible exactly as printed but never re-typed.
"""

from __future__ import annotations

import html
import io
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import pymupdf
from PIL import Image, ImageFont

from app.extraction.pdf import (declared_styles, direction_mark, hide_text, lone_glyph_fonts, origin_unseen, symbol_fonts,
                                unseen_origins, vector_paths)

FONT_DIR = Path(__file__).parent / "assets" / "fonts"
BG_SCALE = 2.0            # background pixels per PDF point (sharp on high-density screens)
BG_QUALITY = 80           # WebP quality of the page artwork
MIN_PT = 2.5              # text smaller than this is hidden text (behind images), never shown

# family -> {(weight, italic): font file stem}. Arimo is metric-compatible with Helvetica
# and Arial, the commonest report faces; Poppins where the report uses Poppins; Libre
# Bodoni for serif display faces. All are SIL OFL fonts shipped with the site.
FACES = {
    "sans": {(400, False): "Arimo-Regular", (700, False): "Arimo-Bold",
             (400, True): "Arimo-Italic", (700, True): "Arimo-BoldItalic"},
    "poppins": {(400, False): "Poppins-Regular", (600, False): "Poppins-SemiBold",
                (700, False): "Poppins-Bold", (400, True): "Poppins-Italic"},
    "serif": {(400, False): "LibreBodoni", (700, False): "LibreBodoni",
              (400, True): "LibreBodoni-Italic", (700, True): "LibreBodoni-Italic"},
}
_SERIF = re.compile(r"bodoni|times|serif|garamond|georgia|baskerville|caslon|minion|palatino|didot|cambria", re.I)
_URL = re.compile(r"^(https?://|mailto:)", re.I)


def face_for(font_name: str, flags: int) -> tuple[str, int, bool, str]:
    """(family, css weight, italic, font file stem) for a PDF font."""
    n = font_name.split("+", 1)[-1]
    italic = bool(flags & 2) or bool(re.search(r"italic|oblique", n, re.I))
    if re.search(r"black|heavy|extrabold|bold", n, re.I) or flags & 16:
        weight = 600 if re.search(r"semi|demi", n, re.I) else 700
    elif re.search(r"semi|demi|medium", n, re.I):
        weight = 600
    else:
        weight = 400
    # By name only: PDF "serif" flags are unreliable (Calibri, a sans, is often flagged serif).
    fam = "poppins" if "poppins" in n.lower() else "serif" if _SERIF.search(n) else "sans"
    faces = FACES[fam]
    for w in ([weight, 700, 400] if weight >= 600 else [400]):
        for it in (italic, False):
            if (w, it) in faces:
                return fam, w, it, faces[(w, it)]
    return fam, 400, False, faces[(400, False)]


@lru_cache(maxsize=64)
def _font(stem: str, weight: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONT_DIR / f"{stem}.ttf"), size=1000)
    if stem.startswith("LibreBodoni"):
        try:
            f.set_variation_by_axes([weight])
        except Exception:  # noqa: BLE001 - static fallback keeps default weight
            pass
    return f


@lru_cache(maxsize=64)
def _metrics(stem: str, weight: int) -> tuple[float, float]:
    """(ascent, descent) in em, as the browser uses them for line-height:1 layout."""
    a, d = _font(stem, weight).getmetrics()
    return a / 1000, d / 1000


def measure(text: str, stem: str, weight: int, size: float) -> float:
    return _font(stem, weight).getlength(text) / 1000 * size


@dataclass
class Piece:
    x0: float
    x1: float
    baseline: float
    size: float
    color: int
    stem: str
    weight: int
    italic: bool
    family: str
    text: str = ""
    fid: str | None = None
    chars: list = field(default_factory=list)      # char bboxes to lift out of the artwork


def _figure_index(schema: dict, page_no: int) -> list[dict]:
    """Figures this page may show as text: active, on this page, in one piece."""
    out = []
    for f in schema["figures"].values():
        src = f.get("source") or {}
        if f.get("status", "active") != "active" or src.get("page") != page_no:
            continue
        if len(src.get("parts") or []) > 1:
            continue          # wraps across lines: left in the artwork, shown as printed
        out.append(f)
    return out


def _of_fig(text: str, f: dict) -> bool:
    """A word set where figure `f` is printed is part of it unless it is a word of letters, no
    digit, that is no part of the figure's printed text: "March," of "31st March, 2026", the "₹"
    of "₹808.67" and the punctuation printed against it are; a small label tucked inside a big
    number's line box ("districts" beside "275", "covered" beside a figure) is its own word."""
    if not any(ch.isalpha() for ch in text) or any(ch.isdigit() for ch in text):
        return True
    t = text.strip().strip(",.;:()")
    return t in f["raw"]


def _fig_at(figs: list[dict], cx: float, cy: float) -> dict | None:
    for f in figs:
        x0, y0, x1, y1 = f["source"]["bbox"]
        if x0 - 0.6 <= cx <= x1 + 0.6 and y0 - 0.6 <= cy <= y1 + 0.6:
            return f
    return None


def read_as_drawn(page: pymupdf.Page, raw: dict) -> dict:
    """The page's rawdict with each character read as its font draws it, as the extractor reads
    it (extraction.glyphs): a sign a font draws on another character's key ("`" drawn as "₹") is
    that sign here too, so a figure the extractor read as "₹808.67" is found where the page sets
    it — and shown as text — instead of being taken for a number nobody checked. A run nobody
    sees on the page (painted over, or set in the colour it is printed on: without_unseen) is
    left out, so a line whose characters are all unseen is no line of the page."""
    from app.extraction import glyphs
    used: dict[str, set[str]] = {}
    for block in raw.get("blocks", ()):
        for line in block.get("lines", ()):
            for span in line["spans"]:
                used.setdefault(span["font"], set()).update(ch["c"] for ch in span.get("chars", ()))
    reads = glyphs.page_reads(page, used)
    for block in raw.get("blocks", ()):
        for line in block.get("lines", ()):
            for span in line["spans"]:
                read = reads.get(span["font"], {})
                # (a sign whose glyph could be read neither as itself nor as a sign drawn on its key)
                span["unread"] = any(_sign_like(ch["c"]) and ch["c"] not in read for ch in span.get("chars", ()))
    # (the signs drawn on other keys: glyphs.page_rereads)
    rereads = {f: rr for f, r in reads.items() if (rr := {c: d for c, d in r.items() if d != c})}
    if rereads:
        for block in raw.get("blocks", ()):
            for line in block.get("lines", ()):
                for span in line["spans"]:
                    rr = rereads.get(span["font"])
                    if rr:
                        for ch in span.get("chars", ()):
                            ch["c"] = rr.get(ch["c"], ch["c"])
                        # every character of the span is a sign its font draws on another key — or
                        # punctuation round it, "(₹": a bracket drawn as itself
                        span["signs"] = any(ch["c"] in rr.values() for ch in span.get("chars", ())) and all(
                            ch["c"].isspace() or ch["c"] in rr.values() or unicodedata.category(ch["c"]).startswith("P")
                            for ch in span.get("chars", ()))
    return without_unseen(page, raw)


def _sign_like(ch: str) -> bool:
    """A character a font may draw something else on: ASCII punctuation, or a symbol (Unicode S*)."""
    cat = unicodedata.category(ch)
    return cat.startswith("S") or (ch.isascii() and cat.startswith("P"))


def without_unseen(page: pymupdf.Page, raw: dict) -> dict:
    """The page's rawdict without the runs nobody sees on the page (set in the colour they are
    printed on, painted over: extraction.pdf.unseen_origins) — they are no text of the page, so
    they are never laid over its artwork, set as a block or shown as a crop of empty paper."""
    gone = unseen_origins(page)
    if not gone:
        return raw
    for block in raw.get("blocks", ()):
        for line in block.get("lines", ()):
            line["spans"] = [sp for sp in line["spans"] if not sp.get("chars") or not all(
                ch["c"].isspace() or origin_unseen(ch.get("origin"), gone) for ch in sp["chars"])]
        if "lines" in block:
            kept = [ln for ln in block["lines"] if ln["spans"]]
            if kept and len(kept) < len(block["lines"]):
                # (the block is only as big as the lines it keeps: a dropped line moves no edge)
                bbs = [ln["bbox"] for ln in kept]
                block["bbox"] = (min(b[0] for b in bbs), min(b[1] for b in bbs), max(b[2] for b in bbs), max(b[3] for b in bbs))
            block["lines"] = kept
    raw["blocks"] = [b for b in raw.get("blocks", ()) if b.get("type") != 0 or b.get("lines")]
    return raw


def page_pieces(page: pymupdf.Page, schema: dict, page_no: int) -> list[Piece]:
    """The page's text as positioned pieces, in the PDF's reading order."""
    figs = _figure_index(schema, page_no)
    raw = read_as_drawn(page, page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP))
    # a font whose program doesn't flag it bold can still declare it (its descriptor's weight):
    # the piece is set in the weight the PDF declares, so the web page shows it bold too
    styles = declared_styles(page)
    # Symbol and icon fonts draw their glyphs (ticks, arrows, bullets) under other characters'
    # codes; re-setting them in a text face would print the wrong character, so they stay in the
    # artwork. Which fonts those are is read from the document itself (extraction.pdf.symbol_fonts).
    symbols = symbol_fonts(page.parent)
    # A font the document sets only as lone glyphs may draw a sign on another key (a rupee font's
    # "`" drawn as "₹"): such a glyph nobody could read on this page (read_as_drawn: "unread") stays
    # in the artwork too, never re-set as the key the text layer names.
    lone = lone_glyph_fonts(page.parent)
    pieces: list[Piece] = []
    placed: set[str] = set()
    # text the page paints out and prints anew in its place is not shown: the reader sees only
    # the text on top (extraction.pdf.painted_over)
    from app.extraction.pdf import painted_over, unpainted
    painted = painted_over(page, shown=False)
    hidden_spans: set[int] = set()
    if painted:
        # (each painted-out run takes away only its own words: the same words printed again on
        # top in their place stay — extraction.pdf.unpainted)
        allsp = [sp for b in raw["blocks"] if b.get("type") == 0 for ln in b["lines"] for sp in ln["spans"]]
        kept = {id(sp) for sp in unpainted(allsp, painted, lambda sp: (sp["bbox"], sp["size"], int(sp.get("color") or 0),
                                                                       "".join(ch["c"] for ch in sp["chars"])))}
        hidden_spans = {id(sp) for sp in allsp if id(sp) not in kept}
    # a figure set in more than one span ("₹" in a font of its own, then "808.67"): the opening
    # part, held until the rest of the figure completes it on the same baseline
    partial: dict[str, tuple[str, list, float]] = {}
    for block in raw["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            if abs(line["dir"][1]) > 0.02 or line["dir"][0] < 0:
                continue                      # rotated text stays in the artwork
            for span in line["spans"]:
                # (a symbol font's direction marks — an arrow, a triangle — that read as themselves in
                # Unicode are set as text: the same character, whatever the face)
                marks_only = all(direction_mark(ch["c"]) or ch["c"].isspace() for ch in span["chars"]) \
                    and any(direction_mark(ch["c"]) for ch in span["chars"])
                # (and so is a span read wholly as the signs its font draws on other keys: "₹")
                if span["size"] < MIN_PT or span.get("alpha", 255) == 0 or (span["font"] in symbols and not marks_only
                                                                            and not span.get("signs")) \
                        or (span["font"] in lone and span.get("unread") and not marks_only):
                    continue
                if id(span) in hidden_spans:
                    continue
                fam, weight, italic, stem = face_for(span["font"], span["flags"] | (16 if styles.get(span["font"], (False, False))[0] else 0))
                base = span["origin"][1]
                # words of this span
                words, cur = [], []
                for ch in span["chars"]:
                    if ch["c"].isspace():
                        if cur:
                            words.append(cur)
                        cur = []
                        words.append([ch])     # keep spaces as their own "word"
                    else:
                        cur.append(ch)
                if cur:
                    words.append(cur)
                run: Piece | None = None

                def close():
                    nonlocal run
                    if run and run.text.strip():
                        run.text = run.text.rstrip()
                        pieces.append(run)
                    run = None

                i = 0
                while i < len(words):
                    w = words[i]
                    text = "".join(c["c"] for c in w)
                    if text.isspace():
                        if run:
                            run.text += " "
                        i += 1
                        continue
                    bad = any(c["c"] == "�" or 0xE000 <= ord(c["c"]) <= 0xF8FF for c in w)
                    cx = [(c["bbox"][0] + c["bbox"][2]) / 2 for c in w]
                    cy = [(c["bbox"][1] + c["bbox"][3]) / 2 for c in w]
                    f = None if bad else next((g for g in (_fig_at(figs, x, y) for x, y in zip(cx, cy)) if g), None)
                    if f is not None and not _of_fig(text, f):
                        f = None
                    if f is not None:
                        close()
                        # every following word of the same figure joins it (e.g. "31st March, 2026")
                        group = list(w)
                        j = i + 1
                        while j < len(words):
                            nxt = words[j]
                            t = "".join(c["c"] for c in nxt)
                            if t.isspace():
                                if j + 1 < len(words) and _fig_at(figs, (words[j + 1][0]["bbox"][0] + words[j + 1][0]["bbox"][2]) / 2,
                                                                  (words[j + 1][0]["bbox"][1] + words[j + 1][0]["bbox"][3]) / 2) is f \
                                        and _of_fig("".join(c["c"] for c in words[j + 1]), f):
                                    group += nxt
                                    j += 1
                                    continue
                                break
                            if _fig_at(figs, (nxt[0]["bbox"][0] + nxt[0]["bbox"][2]) / 2, (nxt[0]["bbox"][1] + nxt[0]["bbox"][3]) / 2) is f \
                                    and _of_fig(t, f):
                                group += nxt
                                j += 1
                                continue
                            break
                        shown = "".join(c["c"] for c in group).strip()
                        raw_ = f["raw"].strip()
                        # Show a figure as text only where it agrees with what the page
                        # prints — or a reviewer corrected or confirmed it. An unreviewed
                        # value that disagrees (e.g. a misread) never replaces the print.
                        vouched = f.get("edited") or (f.get("review") or {}).get("action") == "confirm"
                        if raw_ not in shown and not vouched:
                            so_far, held, at = partial.get(f["id"], ("", [], base))
                            if abs(at - base) > 0.5 * span["size"]:
                                so_far, held = "", []
                            whole, joined = raw_.replace(" ", ""), (so_far + shown).replace(" ", "")
                            if joined and whole.startswith(joined) and joined != whole:
                                partial[f["id"]] = (joined, held + group, base)    # the figure goes on
                                i = j
                                continue
                            if not (held and joined == whole):
                                i = j
                                continue
                            group, shown = held + group, raw_                 # completed across spans
                            partial.pop(f["id"], None)
                        if f["id"] not in placed:
                            placed.add(f["id"])
                            # punctuation printed next to the figure ("2025," or "(12.30).")
                            head = tail = ""
                            if shown != raw_ and raw_ in shown:
                                k = shown.index(raw_)
                                head, tail = shown[:k], shown[k + len(raw_):]
                                if re.search(r"\d", head + tail):
                                    head = tail = ""          # not just punctuation: show the figure alone
                            gx0, gx1 = group[0]["bbox"][0], group[-1]["bbox"][2]
                            if head:
                                hc = [c for c in group if c["bbox"][2] <= gx0 + measure(head, stem, weight, span["size"]) + 0.5]
                                pieces.append(Piece(gx0, hc[-1]["bbox"][2] if hc else gx0, base, span["size"], span["color"],
                                                    stem, weight, italic, fam, head, None, hc))
                                gx0 = hc[-1]["bbox"][2] if hc else gx0
                            tail_x = gx1
                            if tail:
                                tw = measure(tail, stem, weight, span["size"])
                                tail_x = gx1 - tw
                            pieces.append(Piece(gx0, tail_x, base, span["size"], span["color"], stem, weight, italic, fam,
                                                raw_, f["id"], group))
                            if tail:
                                pieces.append(Piece(tail_x, gx1, base, span["size"], span["color"], stem, weight, italic,
                                                    fam, tail, None, []))
                        # a figure already placed elsewhere on this page keeps its artwork here
                        i = j
                        continue
                    if bad or any(ch.isdigit() for ch in text):
                        close()                # an uncaptured number: stays in the artwork
                        i += 1
                        continue
                    if run is None:
                        run = Piece(w[0]["bbox"][0], w[-1]["bbox"][2], base, span["size"], span["color"],
                                    stem, weight, italic, fam)
                    run.text += text
                    run.x1 = w[-1]["bbox"][2]
                    run.chars += w
                    i += 1
                close()
    return pieces


def _merge_adjacent(pieces: list[Piece]) -> list[Piece]:
    """Consecutive plain-text pieces of one line and style become one element."""
    out: list[Piece] = []
    for p in pieces:
        q = out[-1] if out else None
        if q and not q.fid and not p.fid and q.stem == p.stem and q.color == p.color and abs(q.size - p.size) < 0.05 \
                and abs(q.baseline - p.baseline) < 0.3 and 0 <= p.x0 - q.x1 < p.size * 0.6:
            gap = " " if p.x0 - q.x1 > p.size * 0.12 else ""
            q.text += gap + p.text
            q.x1 = p.x1
            q.chars += p.chars
            continue
        out.append(p)
    return out


_hide_text = hide_text          # (extraction.pdf: the extractor renders a page without its text too)


class Artist:
    """Page artwork with the re-set text lifted out, made from two renders: the page as
    printed, and the page with its text made invisible. Text we don't re-set as HTML
    (numbers that aren't captured figures, symbol glyphs, rotated text) is copied back
    from the as-printed render, so it stays exactly as printed. Only page and form
    content streams are touched — never images, fonts or colour profiles."""

    def __init__(self, pdf_bytes: bytes):
        self.printed = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        self.blank = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        done: set[int] = set()
        for page in self.blank:
            refs = list(page.get_contents()) + [x[0] for x in page.get_xobjects()
                                                 if self.blank.xref_get_key(x[0], "Subtype")[1] == "/Form"]
            for xref in refs:
                if xref in done:
                    continue
                done.add(xref)
                data = self.blank.xref_stream(xref)
                if data and b"BT" in data:
                    self.blank.update_stream(xref, _hide_text(data))

    def close(self) -> None:
        self.printed.close()
        self.blank.close()

    def artwork(self, n: int, pieces: list[Piece]) -> Image.Image:
        m = pymupdf.Matrix(BG_SCALE, BG_SCALE)
        pb = self.blank[n - 1].get_pixmap(matrix=m, alpha=False)
        img = Image.frombytes("RGB", (pb.width, pb.height), pb.samples)
        emitted = {tuple(round(v, 1) for v in c["bbox"]) for p in pieces for c in p.chars}
        keep = []
        raw = self.printed[n - 1].get_text("rawdict", flags=pymupdf.TEXT_MEDIABOX_CLIP)
        # (text nobody sees leaves nothing to copy back: its box holds other things' pixels)
        gone = unseen_origins(self.printed[n - 1])
        for block in raw["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    if span["size"] < MIN_PT or span.get("alpha", 255) == 0:
                        continue
                    for c in span["chars"]:
                        if c["c"].isspace() or tuple(round(v, 1) for v in c["bbox"]) in emitted \
                                or origin_unseen(c.get("origin"), gone):
                            continue
                        keep.append(c["bbox"])
        pa = self.printed[n - 1].get_pixmap(matrix=m, alpha=False)
        printed = Image.frombytes("RGB", (pa.width, pa.height), pa.samples)
        self.last_printed = printed           # the page as printed: kept for the review screen's PDF pane
        if keep:
            for x0, y0, x1, y1 in keep:
                box = (max(0, int((x0 - 0.6) * BG_SCALE)), max(0, int((y0 - 0.6) * BG_SCALE)),
                       min(img.width, int((x1 + 0.6) * BG_SCALE) + 1), min(img.height, int((y1 + 0.6) * BG_SCALE) + 1))
                if box[2] > box[0] and box[3] > box[1]:
                    img.paste(printed.crop(box), box[:2])
        return img


def webp(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "WEBP", quality=BG_QUALITY, method=2)
    return buf.getvalue()


def _hex(c: int) -> str:
    return f"#{c:06x}"


def _n(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".")


FAMILY_CODE = {"sans": "a", "poppins": "p", "serif": "r"}


def face_class(fam: str, weight: int, italic: bool) -> str:
    return f"f{FAMILY_CODE[fam]}{weight // 100}{'i' if italic else ''}"


_NO_SPACE_BEFORE = tuple(",.;:!?%)]}\u2019\u201d")


AXIS_MIN = 3        # a chart's category row names at least this many columns


_FIGURE = re.compile(r"[~≈<>+\-−–]?[₹$€£]?\d[\d,.]*\+?\s?%?")    # a figure as printed: "04", "150+", "23.53%"


def _figure_tiles(band: list[Piece]) -> list[Piece] | None:
    """A row of tiles, each a figure over its label, set side by side in one band of the cut-out
    ("04" over "Executive Directors / including Chairman & / Managing Director", "09" over
    "Non-Executive / Independent / Directors", …): the band split at every clear gutter
    (GUTTER_EM type sizes or more of empty space running top to bottom through it) into two
    columns or more, each of two rows or more, its top row a value (a figure: a number as printed,
    never a period's name such as "Q1" or "FY20"), words under it (a word of three letters or more:
    a period's name under a bar, "FY20", is no label), the columns' top rows level. Read tile by tile, each down: the
    words in that order, or None."""
    if len(band) < 4:
        return None
    em = sorted(q.size for q in band)[len(band) // 2]
    cols: list[list[Piece]] = []
    end = None
    for q in sorted(band, key=lambda q: q.x0):
        if end is None or q.x0 - end >= GUTTER_EM * em:
            cols.append([])
            end = q.x1
        cols[-1].append(q)
        end = max(end, q.x1)
    if len(cols) < 2:
        return None
    tops = []
    for c in cols:
        rows = _baseline_rows(c)
        tol = 0.5 * min(q.size for q in c)
        first = [q for q in c if abs(q.baseline - rows[0]) < tol]
        if len(rows) < 2 or not all(q.fid or _FIGURE.fullmatch(q.text.strip()) for q in first) \
                or not any(sum(ch.isalpha() for ch in q.text) >= 3 for q in c if q not in first):
            return None
        tops.append((rows[0], tol))
    if any(abs(a[0] - b[0]) >= min(a[1], b[1]) for a, b in zip(tops, tops[1:])):
        return None
    return [q for c in cols for q in _row_order(c)]


def overlay_order(ps: list[Piece]) -> list[Piece]:
    """The words laid over a cut-out picture in the order they are read, as _overlay_order reads
    them, except that a row of tiles each a figure over its label (_figure_tiles) is read tile by
    tile, in the places its words take: never a line of one tile, then the line of the next. The
    tiles' block: a row of figures and the rows set close under it (each within a line and a half
    of the one above)."""
    order = _overlay_order(ps)
    rows: list[list[Piece]] = []
    for q in sorted(ps, key=lambda q: (q.baseline, q.x0)):
        if rows and abs(rows[-1][0].baseline - q.baseline) < 0.5 * min(q.size, rows[-1][0].size):
            rows[-1].append(q)
        else:
            rows.append([q])
    k = 0
    while k < len(rows):
        block, j = list(rows[k]), k + 1
        while j < len(rows) and rows[j][0].baseline - rows[j - 1][0].baseline <= 1.5 * max(q.size for q in rows[j - 1] + rows[j]):
            block += rows[j]
            j += 1
        tiles = _figure_tiles(block)
        if tiles:
            ids = {id(q) for q in block}
            at = [i for i, q in enumerate(order) if id(q) in ids]
            for i, q in zip(at, tiles):
                order[i] = q
            k = j
        else:
            k += 1
    return order


def _overlay_order(ps: list[Piece]) -> list[Piece]:
    """The words laid over a cut-out picture in the order they are read: row by row, except a
    plain bar chart — one value over each name of a row of category names, set at heights of
    their own ("14728" high over "FY21", "3642" low over "FY10"), and no other word: each column
    read down, its value then its name, columns left to right ("3642 FY10 4482 FY11 …"), never the
    values from the tallest bar down and the names after them. The category row: the lowest row of
    AXIS_MIN names or more set side by side; a value belongs to the name whose column (halfway to
    each neighbour) holds its middle. Any other word over the picture (a title, a callout, a
    second value in a column), or values all on one row: panel by panel where a clear gutter
    runs down between panels (panel_order), else row by row, as before."""
    rows: list[list[Piece]] = []
    for q in sorted(ps, key=lambda q: (q.baseline, q.x0)):
        if rows and abs(rows[-1][0].baseline - q.baseline) < 0.5 * min(q.size, rows[-1][0].size):
            rows[-1].append(q)
        else:
            rows.append([q])
    plain = sorted(ps, key=lambda q: (round(q.baseline / 4), q.x0))
    axis = next((r for r in reversed(rows) if len(r) >= AXIS_MIN), None)
    if axis is None:
        return panel_order(ps) or plain
    axis = sorted(axis, key=lambda q: q.x0)
    if any(b.x0 < a.x1 for a, b in zip(axis, axis[1:])):
        return panel_order(ps) or plain
    mids = [(q.x0 + q.x1) / 2 for q in axis]
    edges = [-1e9] + [(a + b) / 2 for a, b in zip(mids, mids[1:])] + [1e9]
    top = min(q.baseline - q.size for q in axis)
    # (a value is no wider than a column: a line across several, a title, is not one)
    colw = min(b - a for a, b in zip(mids, mids[1:]))
    above = [q for q in ps if q.baseline < top + 0.5 * q.size and q not in axis and q.x1 - q.x0 <= colw
             and (q.fid or any(ch.isdigit() for ch in q.text)) and axis[0].x0 - 0.5 * q.size <= (q.x0 + q.x1) / 2 <= axis[-1].x1 + 0.5 * q.size]
    cols: list[list[Piece]] = [[] for _ in axis]
    for q in above:
        c = next(k for k in range(len(axis)) if edges[k] <= (q.x0 + q.x1) / 2 < edges[k + 1])
        cols[c].append(q)
    if any(len(c) != 1 for c in cols) or len(above) + len(axis) != len(ps) \
            or len({round(q.baseline) for q in above}) < 2:
        return panel_order(ps) or plain
    return [q for k in range(len(axis)) for q in (cols[k][0], axis[k])]


GUTTER_EM = 1.5     # a gutter between panels: empty space at least this many type sizes wide


def _row_order(ps: list[Piece]) -> list[Piece]:
    return sorted(ps, key=lambda q: (round(q.baseline / 4), q.x0))


def _baseline_rows(ps: list[Piece]) -> list[float]:
    """The baselines of the rows the pieces are set on (pieces within half a type size of a row's
    first baseline are on it)."""
    rows: list[Piece] = []
    for q in sorted(ps, key=lambda q: q.baseline):
        if not rows or abs(rows[-1].baseline - q.baseline) >= 0.5 * min(q.size, rows[-1].size):
            rows.append(q)
    return [q.baseline for q in rows]


def _columns(ps: list[Piece]) -> tuple[list[list[Piece]], float] | None:
    """The pieces split at every clear gutter — empty space GUTTER_EM type sizes wide or more that
    runs top to bottom through all of them — when that splits them into side-by-side panels: each
    of two rows or more, and no two neighbours that are the columns of a table (read row by row, as
    before): every row of the shorter one level with a row of the other, starting or ending level
    with it, one of them a column of cells (_cells: a contents list's page numbers beside its
    entries). Two boxes of centred lines, three lines beside two, are not: theirs are level in the
    middle only; nor two blocks of text lines set level. And one of them at least holds a line of
    text. With the widest gutter."""
    em = sorted(q.size for q in ps)[len(ps) // 2]
    cols: list[list[Piece]] = []
    end, widest = None, 0.0
    for q in sorted(ps, key=lambda q: q.x0):
        if end is None or q.x0 - end >= GUTTER_EM * em:
            if end is not None:
                widest = max(widest, q.x0 - end)
            cols.append([])
            end = q.x1
        cols[-1].append(q)
        end = max(end, q.x1)
    if len(cols) < 2:
        return None
    rows = [_baseline_rows(c) for c in cols]
    if any(len(r) < 2 for r in rows):
        return None
    # (panels of text: one of them at least holds a line of words, not only cells — the bars of a
    # chart set in groups, values and years, stay one chart read row by row)
    if all(_cells(c, r) for c, r in zip(cols, rows)):
        return None
    for (a, ra), (b, rb) in zip(zip(cols, rows), zip(cols[1:], rows[1:])):
        few, many = (ra, rb) if len(ra) <= len(rb) else (rb, ra)
        size = min(q.size for q in a + b)
        tol = 0.5 * size

        if all(any(abs(y - z) < tol for z in many) for y in few) and \
                (abs(few[0] - many[0]) < tol or abs(few[-1] - many[-1]) < tol) and (_cells(a, ra) or _cells(b, rb)):
            return None
        # A column of page numbers beside the entries they number (a contents list: numerals, each
        # one level with an entry — or, beside an entry set on two lines,
        # centred between those two lines, "12" beside "Report on Corporate Governance" /
        # "(including Shareholder Information)" — the first or last of them level with an entry's
        # line) is a table's column however the entries start and end: the list opens under its
        # title and ends with entries that have no number.
        nums = a if _numerals(a) else b if _numerals(b) else None
        if nums is not None:
            cells = ra if nums is a else rb
            lines = rb if nums is a else ra

            def level(y: float) -> bool:
                return any(abs(y - z) < tol for z in lines)

            def centred(y: float) -> bool:
                return any(abs(y - (z1 + z2) / 2) < tol and z2 - z1 <= ENTRY_LINES * size for z1, z2 in zip(lines, lines[1:]))
            if all(level(y) or centred(y) for y in cells) and (level(cells[0]) or level(cells[-1])):
                return None
    return cols, widest


CELL_WORDS = 3      # a table's cell: a figure, a page number, a name or a role — a few words at most
ENTRY_LINES = 1.5   # type sizes: an entry's two lines are set at most this far apart (one line's spacing)


def _numerals(ps: list[Piece]) -> bool:
    """Every piece of the column is a numeral — digits, or a roman numeral's letters (i, v, x, l, c,
    d, m), a range of them with a dash ("i-xxiv"): a column of page numbers or figures."""
    def numeral(t: str) -> bool:
        core = t.strip().replace("-", "").replace("–", "")
        return bool(core) and (core.isdigit() or set(core.lower()) <= set("ivxlcdm"))
    return bool(ps) and all(numeral(q.text) for q in ps)


def _cells(ps: list[Piece], rows: list[float]) -> bool:
    """Every row of the column is a few words at most (CELL_WORDS): a table's column of figures,
    page numbers or names — not a block of text lines ("Execution Speed & Agility" over "Over 30
    interventions implemented" beside a block of the same build, its lines level with these)."""
    tol = 0.5 * min(q.size for q in ps)
    return all(sum(len(q.text.split()) for q in ps if abs(q.baseline - y) < tol) <= CELL_WORDS for y in rows)


def _bands(ps: list[Piece]) -> list[list[Piece]]:
    """The pieces in horizontal bands, split at every empty strip that runs right across them."""
    bands: list[list[Piece]] = []
    end = None
    for q in sorted(ps, key=lambda q: q.baseline - q.size):
        if end is None or q.baseline - q.size >= end:
            bands.append([])
            end = q.baseline
        bands[-1].append(q)
        end = max(end, q.baseline)
    return bands


def _panels_read(ps: list[Piece], strip: bool = False) -> tuple[list[Piece], bool]:
    """The pieces in reading order by cutting them up (an XY-cut), and whether any cut was one
    between side-by-side panels. Each step cuts along the widest empty space through them all: a
    clear gutter between panels (_columns: the panels then read one after another, left to right)
    or an empty strip right across them (the part above read before the part below) — so two rows
    of boxes read box by box along the first row, then the second, and a title box spanning two
    panels is read before both. Each part is cut again the same way; one that can't be is read
    row by row. With strip (the whole cut-out), a note at its foot (_strip_off) is cut off first."""
    cut = _columns(ps)
    bands = _bands(ps)
    gaps = [min(q.baseline - q.size for q in b) - max(q.baseline for q in a) for a, b in zip(bands, bands[1:])]
    k = _strip_off(cut[0], bands, gaps) if strip and cut and gaps else None
    if cut and k is None and (not gaps or cut[1] >= max(gaps)):
        return [q for c in cut[0] for q in _panels_read(c)[0]], True
    if not gaps:
        return _row_order(ps), False
    k = k or gaps.index(max(gaps)) + 1
    top, a = _panels_read([q for b in bands[:k] for q in b])
    bottom, b = _panels_read([q for b in bands[k:] for q in b])
    return top + bottom, a or b


STRIP_EM = 3        # a note at the foot of panels: set three lines or more clear of its own panel


def _strip_off(cols: list[list[Piece]], bands: list[list[Piece]], gaps: list[float]) -> int | None:
    """Where to cut first across panels side by side: over their last band, when that band is a
    note of its own at the foot of the cut-out ("* Excl. LRBD, ESPB, Sunrise" under a diagram that
    ends far above it, beside a box that ends just above it): clear of every panel it lies in — at
    least twice as far from the rest of that panel as the empty strip parting it from the others,
    and STRIP_EM lines or more. A panel's own last lines are not. Such a note keeps its place after
    the panels, never read inside one. Only at the foot of the whole cut-out (_panels_read): inside
    it, the labels under a row of photos are as far under the words above them. (A band at the head
    is never stripped: a row of the panels' own titles is theirs.) None: no such note."""
    band, rest, gap = bands[-1], [q for b in bands[:-1] for q in b], gaps[-1]
    clear = []
    for c in cols:
        mine = [q for q in band if q in c]
        own = [q for q in rest if q in c]
        if not mine or not own:
            continue
        g = min(q.baseline - q.size for q in mine) - max(q.baseline for q in own)
        size = min(q.size for q in mine)
        clear.append(g >= 2 * gap and g >= STRIP_EM * size)
    return len(bands) - 1 if clear and all(clear) else None


def panel_order(ps: list[Piece]) -> list[Piece] | None:
    """Words laid over a cut-out that holds panels side by side ("Over 2 times …" beside "As part
    of its 2030 Goals … 4 times …", six boxes in two rows of three) in the order they are read:
    each panel whole, never a line of one then the line of its neighbour set at the same height.
    Only where a clear gutter (_columns) runs right down between groups of words of two rows or
    more; None for any other cut-out (it keeps the row order)."""
    if len(ps) < 4 or _chart_axis(ps):
        return None
    got, split = _panels_read(ps, strip=True)
    return got if split else None


def _chart_axis(ps: list[Piece]) -> bool:
    """The words hold a chart's category row: AXIS_MIN names or more of a word or two set side by side,
    a gutter (GUTTER_EM) apart, with AXIS_MIN numbers or more set over them ("FY17 FY18 FY19 FY20
    FY21" under their bars' values). A chart is read as before, never cut at the space between two
    of its bars."""
    rows: list[list[Piece]] = []
    for q in sorted(ps, key=lambda q: (q.baseline, q.x0)):
        if rows and abs(rows[-1][0].baseline - q.baseline) < 0.5 * min(q.size, rows[-1][0].size):
            rows[-1].append(q)
        else:
            rows.append([q])
    for r in rows:
        r = sorted(r, key=lambda q: q.x0)
        if len(r) < AXIS_MIN or any(len(q.text.split()) > 2 for q in r) or \
                any(b.x0 - a.x1 < GUTTER_EM * min(a.size, b.size) for a, b in zip(r, r[1:])):
            continue
        top = min(q.baseline - q.size for q in r)
        if sum(1 for q in ps if q.baseline < top and r[0].x0 <= (q.x0 + q.x1) / 2 <= r[-1].x1
               and any(ch.isdigit() for ch in q.text)) >= AXIS_MIN:
            return True
    return False


def pieces_html(ps: list[Piece], one) -> str:
    """The pieces' HTML with real word breaks between them. Each piece is positioned on its
    own, so on screen nothing changes (whitespace between absolute boxes takes no room),
    but copied text, search engines and screen readers get "Enterprise for" and "credo
    Nation First", not "Enterprisefor" and "credoNation First"."""
    out, prev = [], None
    for p in ps:
        if prev is not None:
            text, before = p.text or "0", prev.text or "0"
            same_line = abs(p.baseline - prev.baseline) < 0.3 * max(p.size, prev.size)
            touching = same_line and p.x0 - prev.x1 < 0.12 * p.size        # a font change mid-word
            if not (touching or text.startswith(_NO_SPACE_BEFORE) or (not same_line and before.endswith("-"))):
                out.append(" ")
        out.append(one(p))
        prev = p
    return "".join(out)


def piece_html(p: Piece, W: float, H: float, figures: dict, y0: float = 0.0, x0: float = 0.0) -> str:
    asc, desc = _metrics(p.stem, p.weight)
    top = p.baseline - p.size * (1 + asc - desc) / 2          # line-height:1 box top
    target = max(0.1, p.x1 - p.x0)
    text = p.text if not p.fid else figures[p.fid]["raw"]
    natural = measure(text, p.stem, p.weight, p.size)
    # Letter width: the PDF's own glyphs vs ours, measured on the letters alone (spaces
    # excluded). This ratio is the same for every line of the same font, so all lines
    # share one letter width — a justified line and the ragged line under it no longer
    # look like different sizes. Word gaps then absorb the rest, as justification does.
    ink = [c for c in p.chars if not c["c"].isspace()]
    pdf_letters = sum(c["bbox"][2] - c["bbox"][0] for c in ink)
    our_letters = measure("".join(c["c"] for c in ink), p.stem, p.weight, p.size) if ink else 0
    if pdf_letters > 0 and our_letters > 0:
        k = min(1.12, max(0.7, pdf_letters / our_letters))
    else:
        k = min(1.12, max(0.6, target / natural)) if natural > 0 else 1.0
    gaps = text.count(" ")
    ws = 0.0
    if gaps and natural > 0:
        ws = (target / k - natural) / gaps          # extra (or less) per word gap, before scaling
        # (a word gap never closes up: at least an eighth of the type size stays between words,
        # the gap that makes two words two, as _merge_adjacent reads it — a line set tighter than
        # our face allows is fitted by its letters instead, below; "Well-established player in"
        # never reads "Well-establishedplayerin")
        floor = max(-0.25 * p.size, 0.12 * p.size - measure(" ", p.stem, p.weight, p.size))
        ws = max(floor, min(ws, 1.5 * p.size))
        rendered = k * (natural + ws * gaps)
        if rendered > target * 1.01:                # still too long: tighten letters a little more
            k = max(0.6, k * target / rendered)
    elif natural > 0:
        k = min(1.12, max(0.6, target / natural))
    cls = face_class(p.family, p.weight, p.italic)
    style = f"--x:{_n((p.x0 - x0) / W * 100)};--y:{_n((top - y0) / H * 100)};--s:{_n(p.size / W * 100)}"
    if abs(ws) > 0.01:
        style += f";--ws:{_n(ws / p.size)}"
    if abs(k - 1) > 0.004:
        style += f";--k:{_n(k)}"
    if p.color:
        style += f";color:{_hex(p.color)}"
    if p.fid:
        f = figures[p.fid]
        raw = html.escape(f["raw"])
        if f["kind"] in ("number", "percent", "bps", "multiple") and f.get("value") not in (None, ""):  # a nil dash is text
            return (f'<data class="w {cls}" style="{style}" value="{html.escape(str(f.get("value") or ""))}" '
                    f'data-fig="{f["id"]}">{raw}</data>')
        if f["kind"] == "date":
            iso = f' datetime="{html.escape(f["iso"])}"' if f.get("iso") else ""
            return f'<time class="w {cls}" style="{style}"{iso} data-fig="{f["id"]}">{raw}</time>'
        return f'<span class="w {cls}" style="{style}" data-fig="{f["id"]}">{raw}</span>'
    return f'<span class="w {cls}" style="{style}">{html.escape(p.text)}</span>'


def links_html(page: pymupdf.Page, W: float, H: float, page_count: int, y0: float = 0.0, y1: float | None = None,
               kept: set[int] | None = None, box: tuple | None = None) -> str:
    """The page's own links (to its other pages, to websites) laid over it where they are printed.
    With a box (x0, y0, x1, y1): the links of a part of the page cut out on its own (a contents
    list cut out with its words laid over it), each whose middle is in it, placed on the cut-out."""
    out = []
    y1 = page.rect.height if y1 is None else y1
    x0 = box[0] if box else 0.0
    for ln in page.get_links():
        r = ln.get("from")
        if not r or r.y1 <= y0 or r.y0 >= y1:
            continue
        if box and not (box[0] <= (r.x0 + r.x1) / 2 <= box[2] and box[1] <= (r.y0 + r.y1) / 2 <= box[3]):
            continue
        if ln.get("kind") == pymupdf.LINK_GOTO and kept is not None and ln.get("page", -1) + 1 not in kept:
            continue                       # points at a page the web edition leaves out
        style = (f"--x:{_n((r.x0 - x0) / W * 100)};--y:{_n((r.y0 - y0) / H * 100)};"
                 f"--lw:{_n((r.x1 - r.x0) / W * 100)};--lh:{_n((r.y1 - r.y0) / H * 100)}")
        if ln.get("kind") == pymupdf.LINK_GOTO and 0 <= ln.get("page", -1) < page_count:
            out.append(f'<a class="pl" style="{style}" href="#p{ln["page"] + 1}" aria-label="Go to the linked page"></a>')
        elif ln.get("kind") == pymupdf.LINK_URI and _URL.match(ln.get("uri") or ""):
            out.append(f'<a class="pl" style="{style}" href="{html.escape(ln["uri"])}" rel="noopener" '
                       f'aria-label="Open the linked website"></a>')
    return "".join(out)


# ------------------------------------------------------------------ one continuous page
# The web edition is not a stack of PDF pages. Each page's content runs straight into the
# next: running headers, footers and page numbers, and blank margins, are trimmed away;
# contents pages become the site's own contents menu; blank pages are left out.

BAND = 0.13               # share of page height where running headers/footers live
PAD_PT = 10               # breathing room kept around trimmed content


def _norm(t: str) -> str:
    # Exact text (spacing aside): "Q1." and "Q4." are content, not a running header.
    return re.sub(r"\s+", " ", t).strip().lower()


def _band_lines(page: pymupdf.Page) -> list[tuple[str, float, float, str, float]]:
    """(band, y0, y1, normalised text, size) for text lines near the top or bottom edge."""
    H, W = page.rect.height, page.rect.width
    out = []
    edge = [b for clip in (pymupdf.Rect(0, 0, W, H * BAND), pymupdf.Rect(0, H * (1 - BAND), W, H))
            for b in page.get_text("dict", clip=clip)["blocks"]]
    for b in edge:
        for ln in b.get("lines", []):
            t = "".join(sp["text"] for sp in ln["spans"]).strip()
            if not t:
                continue
            y0, y1 = ln["bbox"][1], ln["bbox"][3]
            size = max(sp["size"] for sp in ln["spans"])
            if y1 <= H * BAND:
                out.append(("top", y0, y1, _norm(t), size))
            elif y0 >= H * (1 - BAND):
                out.append(("bottom", y0, y1, _norm(t), size))
    return out


def _band_art(page: pymupdf.Page) -> list[tuple[str, tuple, float, float]]:
    """(band, rounded rect, y0, y1) for vector art near the top or bottom edge — running
    headers and footers are often drawn as outlines rather than text."""
    H = page.rect.height
    out = []
    for r, _fill in vector_paths(page):
        if r.y1 <= H * BAND:
            band = "top"
        elif r.y0 >= H * (1 - BAND):
            band = "bottom"
        else:
            continue
        out.append((band, (round(r.x0), round(r.y0), round(r.x1), round(r.y1)), r.y0, r.y1))
    return out


def page_mark(text: str) -> bool:
    """A line that is nothing but a page-number mark: digits and separators ("13", "| 8 |",
    "12 - 13") or a roman numeral ("iv")."""
    return re.fullmatch(r"[\d\s.\-–|]+|[ivxlc]+", _norm(text)) is not None


SECTION_TITLE_PT = 11     # a repeated line at least this big is a running section title
ART_REPEAT = 5            # identical edge artwork on this many pages is page furniture


def running_bands(doc: pymupdf.Document, pages: range) -> dict[int, tuple[float, float]]:
    """Per page, the (top, bottom) y between the running header and footer.

    Running = page furniture repeated across the report: the same header/footer artwork
    or text in the same edge band on many pages, page numbers, and — after its first
    appearance — a section's running title repeated at the top of its following pages
    (the first stays, so the section is still introduced once)."""
    lines = {n: _band_lines(doc[n - 1]) for n in pages}
    art = {n: _band_art(doc[n - 1]) for n in pages}
    seen_t: dict[tuple[str, str], int] = {}
    seen_a: dict[tuple[str, tuple], int] = {}
    for n in pages:
        for key in {(band, t) for band, _a, _b, t, _s in lines[n]}:
            seen_t[key] = seen_t.get(key, 0) + 1
        for key in {(band, r) for band, r, _a, _b in art[n]}:
            seen_a[key] = seen_a.get(key, 0) + 1
    need = max(3, int(len(lines) * 0.15))
    out = {}
    for n in pages:
        H = doc[n - 1].rect.height
        top, bottom = 0.0, H
        prev = {(b, t) for b, _a, _c, t, _s in lines.get(n - 1, [])}
        own = []                                    # the page's own lines in its edge bands
        furniture = []                              # its running lines
        for band, y0, y1, t, size in lines[n]:
            running = seen_t.get((band, t), 0) >= need or page_mark(t) \
                or (band == "top" and size >= SECTION_TITLE_PT and seen_t.get((band, t), 0) >= 3 and (band, t) in prev)
            (furniture if running else own).append((band, y0, y1))
        # A running line sets the band's edge past itself — but never past a line of the page's
        # own set level with it (a footnote at the foot of the page beside its page number,
        # "*Alliance for Water Stewardship" | "6"): the edge then goes past that line too, and
        # the running line within it is left to the layouts' own furniture rule (elements.stray).
        for band, y0, y1 in furniture:
            level = [(a, b) for bb, a, b in own if bb == band and a < y1 and b > y0]
            if band == "top":
                top = max(top, (min(a for a, _b in level) - 1) if level else y1 + 3)
            else:
                bottom = min(bottom, (max(b for _a, b in level) + 1) if level else y0 - 3)
        # Repeated edge artwork counts only where it sits clear of the page's own text in
        # that band (above the first content line / below the last), so a repeated table
        # rule can never take a table's header row with it — nor a footer bar set beside the
        # page's last line (a footnote or a banner's last line level with the bar) that line.
        # A line counts as the page's while it starts inside the band's limits so far (how a
        # layout keeps an element: web_layout.auto_layout), even where it ends past them.
        content_top = min([y0 for b, y0, y1 in own if b == "top" and y1 > top] + [H * BAND])
        content_bottom = max([y1 for b, y0, y1 in own if b == "bottom" and y0 < bottom] + [H * (1 - BAND)])
        for band, r, y0, y1 in art[n]:
            if seen_a.get((band, r), 0) < ART_REPEAT:
                continue
            if band == "top" and y1 <= content_top:
                top = max(top, y1 + 3)
            elif band == "bottom" and y0 >= content_bottom:
                bottom = min(bottom, y0 - 3)
        out[n] = (top, bottom) if bottom > top + 40 else (0.0, H)
    return out


def _content_rows(img: Image.Image, y0: float, y1: float, pieces: list["Piece"]) -> tuple[float, float] | None:
    """The vertical extent (PDF points) of what's actually on the page between y0 and y1:
    any non-white artwork, plus the text we lay over it. None = nothing there."""
    import numpy as np
    a = np.asarray(img.convert("L"))
    r0, r1 = int(y0 * BG_SCALE), int(y1 * BG_SCALE)
    ink = (a[r0:r1] < 244).any(axis=1)
    text_rows = np.zeros_like(ink)
    for p in pieces:
        t, b = int((p.baseline - p.size) * BG_SCALE) - r0, int((p.baseline + p.size * 0.25) * BG_SCALE) - r0
        if b > 0 and t < len(ink):
            text_rows[max(0, t):min(len(ink), b)] = True
    ink = ink | text_rows
    # Runs of inked rows; a thin decorative rule alone at the top or bottom edge (the
    # line many reports print across every page) is page furniture, not content.
    runs, k = [], 0
    while k < len(ink):
        if ink[k]:
            j = k
            while j < len(ink) and ink[j]:
                j += 1
            runs.append((k, j))
            k = j
        else:
            k += 1
    thin, gap = 6 * BG_SCALE, 6 * BG_SCALE
    while len(runs) > 1 and runs[0][1] - runs[0][0] <= thin and runs[1][0] - runs[0][1] >= gap \
            and not text_rows[runs[0][0]:runs[0][1]].any():
        runs.pop(0)
    while len(runs) > 1 and runs[-1][1] - runs[-1][0] <= thin and runs[-1][0] - runs[-2][1] >= gap \
            and not text_rows[runs[-1][0]:runs[-1][1]].any():
        runs.pop()
    ext = [(r0 + runs[0][0]) / BG_SCALE, (r0 + runs[-1][1]) / BG_SCALE] if runs else []
    if not ext:
        return None
    return max(y0, min(ext) - PAD_PT), min(y1, max(ext) + PAD_PT)


def contents_page(page: pymupdf.Page) -> bool:
    """A contents page: a list of links to many different pages of the same document."""
    targets = {ln.get("page") for ln in page.get_links() if ln.get("kind") == pymupdf.LINK_GOTO}
    return len(targets) >= 5


def _inline(p: "Piece", figures: dict) -> str:
    if p.fid:
        f = figures[p.fid]
        # (digits set lowered into a word, "tCO" + "2": lowered, as printed; the <sub> is the figure
        # itself, so the word reads whole, "tCO2e", never a word and a number)
        if f.get("sub"):
            return f'<sub data-fig="{f["id"]}">{html.escape(f["raw"])}</sub>'
        if f["kind"] in ("number", "percent", "bps", "multiple") and f.get("value") not in (None, ""):  # a nil dash is text
            return f'<data value="{html.escape(str(f.get("value") or ""))}" data-fig="{f["id"]}">{html.escape(f["raw"])}</data>'
        out = f'<span data-fig="{f["id"]}">{html.escape(f["raw"])}</span>'
        # (a note's reference number the PDF sets raised, "ARR" + "2": a superscript, as printed)
        return f'<sup class="fn-ref">{out}</sup>' if f.get("sup") else out
    return html.escape(p.text)


def contents_from_links(page: pymupdf.Page, pieces: list["Piece"], figures: dict) -> list[dict]:
    """The contents page's entries as menu items: the words under each link, and where it goes."""
    items, seen = [], set()
    for ln in sorted(page.get_links(), key=lambda ln: (round(ln["from"].y0), ln["from"].x0)):
        if ln.get("kind") != pymupdf.LINK_GOTO:
            continue
        r = ln["from"]
        inside = sorted((p for p in pieces if r.x0 - 1 <= (p.x0 + p.x1) / 2 <= r.x1 + 1
                         and r.y0 - 2 <= p.baseline - p.size / 2 <= r.y1 + 2), key=lambda p: p.x0)
        label = " ".join(_inline(p, figures) for p in inside).strip(" ◆•▪–-")
        key = (ln["page"], label)
        if label and key not in seen:
            seen.add(key)
            items.append({"page": ln["page"] + 1, "label": label})
    return items


# ------------------------------------------------------------------ building pages in parallel
# Pages are independent once the running header/footer bands are known, so they're built
# across CPU cores. Each worker opens its own copy of the PDF.

_W: dict = {}


def _worker_init(pdf_bytes: bytes, schema: dict, bands: dict, methods: dict, visuals: dict, whole: bool = False) -> None:
    _W.update(doc=pymupdf.open(stream=pdf_bytes, filetype="pdf"), artist=Artist(pdf_bytes), schema=schema,
              bands=bands, methods=methods, visuals=visuals, whole=whole)


def _build_page(n: int) -> dict:
    # MuPDF keeps decoded images in a cache of up to 256 MB, filled across the three
    # copies of the PDF this process holds. Emptied before each page: the previous page's
    # images are rarely reused, and that cache got the worker killed for running out of memory.
    pymupdf.TOOLS.store_shrink(100)
    doc, schema, figures = _W["doc"], _W["schema"], _W["schema"]["figures"]
    page = doc[n - 1]
    W = page.rect.width
    ocr = _W["methods"].get(n) == "ocr"
    pieces = [] if ocr else _merge_adjacent(page_pieces(page, schema, n))
    whole = _W.get("whole")
    # (the whole page: a contents page is drawn as printed too, its entries kept for the chapters)
    menu = contents_from_links(page, pieces, figures) if not ocr and contents_page(page) else None
    if menu is not None and not whole:
        return {"n": n, "kind": "contents", "menu": menu, "pdf_page": _pdf_page(page)}
    top, bottom = _W["bands"].get(n, (0.0, page.rect.height))
    img = _W["artist"].artwork(n, pieces)
    printed = webp(_W["artist"].last_printed)
    if whole:
        # every page whole, as printed: its running header and footer, its margins, a blank page
        ext = (0.0, page.rect.height)
    else:
        ext = _content_rows(img, top, bottom, pieces)
    if ext is None:
        return {"n": n, "kind": "blank", "pdf_page": printed}
    c0, c1 = ext
    H = c1 - c0
    crop = img.crop((0, int(c0 * BG_SCALE), img.width, int(c1 * BG_SCALE)))
    inside = [p for p in pieces if p.baseline - p.size * 0.8 >= c0 - 1 and p.baseline <= c1 + 1]
    # Phone view: each chart/graphic of this page as a crop of the same artwork, with
    # its own labels laid over it (positions relative to the crop).
    vis = {}
    drawings = {b["id"] for sec in schema["sections"] for b in sec["blocks"]
                if b.get("drawing") and (b.get("source") or {}).get("page") == n}
    for bid, (x0, y0, x1, y1) in _W["visuals"].get(n, []):
        y0, y1 = max(y0, c0), min(y1, c1)
        if x1 - x0 < 20 or y1 - y0 < 20:
            continue
        # Its labels are the words whose middle is on it (a heading that merely touches it is
        # not), each laid over it whole: the crop reaches the top of a label's letters (a row of
        # labels set at its top edge: "Luxury | Upper Upscale | ..." over a strip of logos),
        # as the artwork lost every word whose middle is on it.
        own = words_on((x0, y0, x1, y1), inside)
        x0, y0, x1, y1 = words_reach((x0, y0, x1, y1), inside, c0, c1)
        x0, x1 = max(0.0, x0), min(W, x1)
        rw, rh = x1 - x0, y1 - y0
        # (in reading order, row by row: a cut-out of a diagram reads as it is laid out, not in
        # the order its words were written into the file; a drawing whose words are the page's
        # text reads them as the page does, text_order)
        ov = pieces_html(in_text_order(own, text_order(schema, n, (x0, y0, x1, y1))) if bid in drawings
                         else overlay_order(own),
                         lambda p: piece_html(p, rw, rh, figures, y0, x0))
        vis[bid] = {"w": rw, "h": rh, "img_w": _n(W / rw * 100), "left": _n((x0) / rw * 100),
                    "top": _n((y0 - c0) / rh * 100), "html": ov, "box": (x0, y0, x1, y1)}
    return {"n": n, "kind": "part", "W": W, "c0": c0, "c1": c1, "webp": webp(crop), "pdf_page": printed, "bg_w": crop.width,
            "bg_h": crop.height, "body": pieces_html(inside, lambda p: piece_html(p, W, H, figures, c0)), "ocr": ocr,
            "vis": vis, **({"menu": menu} if menu else {})}


def text_order(schema: dict, n: int, box: tuple) -> list[tuple]:
    """The boxes of page n's text set on `box` (their middle on it), in the order the page reads
    them: section by section, its heading, then its blocks — the extractor's reading order (a
    diagram of numbered steps step by step, layout._steps_in_turn)."""
    def on(bb) -> bool:
        return bool(bb) and box[0] - 1 <= (bb[0] + bb[2]) / 2 <= box[2] + 1 and box[1] - 1 <= (bb[1] + bb[3]) / 2 <= box[3] + 1
    out = []
    for sec in schema.get("sections") or []:
        src = sec.get("source") or {}
        if src.get("page") == n and sec.get("heading") and on(src.get("bbox")):
            out.append(tuple(src["bbox"]))
        for b in sec.get("blocks") or []:
            s = b.get("source") or {}
            if s.get("page") == n and b.get("type") != "chart" and on(s.get("bbox")):
                out.append(tuple(s["bbox"]))
    return out


def in_text_order(ps: list[Piece], boxes: list[tuple]) -> list[Piece]:
    """The words laid over a cut-out read box by box, in the order of `boxes` (text_order): each
    word in the smallest box holding its middle, the words of one box as overlay_order reads them
    — but a box's lone number or mark set before all its lines, left of every other word of it (a
    step's badge centred on its two-line title: "3" | "Develop Materiality Matrix" / "& Identify
    …"), opens it, as the page reads it; a word in no box after them all, as overlay_order reads."""
    base = overlay_order(ps)
    at = {id(q): k for k, q in enumerate(base)}

    def box_of(q: Piece) -> int:
        x, y = (q.x0 + q.x1) / 2, q.baseline - 0.3 * q.size
        hit = [k for k, b in enumerate(boxes) if b[0] - 1 <= x <= b[2] + 1 and b[1] - 1 <= y <= b[3] + 1]
        return min(hit, key=lambda k: (boxes[k][2] - boxes[k][0]) * (boxes[k][3] - boxes[k][1])) if hit else len(boxes)
    where = {id(q): box_of(q) for q in base}
    lead: set[int] = set()
    for k in set(where.values()) - {len(boxes)}:
        mine = [q for q in base if where[id(q)] == k]
        first = min(mine, key=lambda q: q.x0)
        if len(mine) > 1 and not any(ch.isalpha() for ch in first.text) and len(first.text.strip()) <= 3 \
                and all(first.x1 < q.x0 for q in mine if q is not first):
            lead.add(id(first))
    return sorted(base, key=lambda q: (where[id(q)], id(q) not in lead, at[id(q)]))


def words_on(box: tuple, pieces: list) -> list:
    """The positioned words (pages.Piece) whose middle lies on a box: those the artwork lost
    there (pages.Artist lifts every word set as text out of it)."""
    x0, y0, x1, y1 = box
    return [q for q in pieces if x0 - 1 <= (q.x0 + q.x1) / 2 <= x1 + 1 and y0 - 1 <= q.baseline - q.size * 0.3 <= y1 + 1]


def words_reach(box: tuple, pieces: list, top: float, bottom: float) -> tuple:
    """A picture's cut-out grown to the whole of every word set on it (words_on), within the
    drawn part of the page (top..bottom): each of those words is lifted out of the artwork, so
    each is laid back over it as text, whole — a label's box read from the text layer can start
    a point or two below its letters ("ICML Network" set at a diagram's top edge), and a word
    left out of the cut-out would be lost from the page altogether."""
    x0, y0, x1, y1 = box
    on = words_on(box, pieces)
    if not on:
        return box
    return (min([x0] + [q.x0 for q in on]), max(top, min([y0] + [q.baseline - q.size for q in on])),
            max([x1] + [q.x1 for q in on]), max(y1, min(bottom, max(q.baseline + q.size * 0.25 for q in on))))


def _pdf_page(page: pymupdf.Page) -> bytes:
    pix = page.get_pixmap(matrix=pymupdf.Matrix(BG_SCALE, BG_SCALE), alpha=False)
    return webp(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))


def _workers() -> int:
    from app.runtime import process_workers
    return process_workers(cap=8)


def render_pages(schema: dict, pdf_bytes: bytes, *, page_methods: dict[int, str], progress=None,
                 max_pages: int | None = None, skip_pages: set[int] | None = None, visuals: dict | None = None,
                 pdf_page_sink=None, keep_printed: set[int] | None = None,
                 whole: bool = False) -> tuple[list[dict], dict[str, bytes], list[dict]]:
    """Returns (parts, artwork files, contents menu). A part is one PDF page's content,
    trimmed so parts run together as one continuous page. `visuals` = {page: [(block id,
    bbox)]} for the phone view's chart/graphic crops. `whole`: every page whole, exactly as
    printed (the exact edition, render/site_exact.py): nothing trimmed, a contents page and a
    blank page drawn like any other."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        total = min(doc.page_count, max_pages or doc.page_count)
        bands = {} if whole else running_bands(doc, range(1, doc.page_count + 1))
        skip = set(skip_pages or ())
        todo = [n for n in range(1, total + 1) if n not in skip]
        args = (pdf_bytes, schema, bands, page_methods, visuals or {}, whole)
        results: list[dict] = []
        workers = _workers() if len(todo) > 8 else 1
        if workers > 1:
            import multiprocessing as mp
            from concurrent.futures import ProcessPoolExecutor
            try:
                with ProcessPoolExecutor(max_workers=workers, mp_context=mp.get_context("spawn"),
                                         initializer=_worker_init, initargs=args) as pool:
                    for k, r in enumerate(pool.map(_build_page, todo, chunksize=4), start=1):
                        results.append(r)
                        if progress:
                            progress(k, len(todo))
            except Exception:  # noqa: BLE001 - no process pool here (sandbox, serverless): build serially
                results, workers = [], 1
        if workers == 1:
            _worker_init(*args)
            try:
                for k, n in enumerate(todo, start=1):
                    results.append(_build_page(n))
                    if progress:
                        progress(k, len(todo))
            finally:
                _W["doc"].close()
                _W["artist"].close()
                _W.clear()
        if pdf_page_sink:
            for r in results:
                if r.get("pdf_page"):
                    pdf_page_sink(r["n"], r["pdf_page"])
        menu = [it for r in results if r["kind"] == "contents" or r.get("menu") for it in r["menu"]]
        built = [r for r in results if r["kind"] == "part"]
        kept = {r["n"] for r in built}
        parts, files = [], {}
        for r in results:
            # the page as printed, for pages laid out as web sections (crops of its pictures)
            if keep_printed and r["n"] in keep_printed and r.get("pdf_page"):
                files[f"pages/p{r['n']:04d}-print.webp"] = r["pdf_page"]
        for r in built:
            n, W, c0, c1 = r["n"], r["W"], r["c0"], r["c1"]
            name = f"pages/p{n:04d}.webp"
            files[name] = r["webp"]
            links = links_html(doc[n - 1], W, c1 - c0, doc.page_count, c0, c1, kept)
            # (a part of the page cut out with its words laid over it keeps the page's links on it:
            # a contents list cut out from its page still goes to the pages it lists)
            for v in r["vis"].values():
                bx = v.pop("box")
                v["html"] += links_html(doc[n - 1], v["w"], v["h"], doc.page_count, bx[1], bx[3], kept, bx)
            parts.append({"n": n, "w": W, "h": c1 - c0, "c0": c0, "bg": name, "bg_w": r["bg_w"], "bg_h": r["bg_h"],
                          "html": r["body"] + links, "ocr": r["ocr"], "vis": r["vis"]})
        # Menu entries point at the part that holds their page (or the next one kept).
        ks = sorted(kept)
        for it in menu:
            it["page"] = next((k for k in ks if k >= it["page"]), None)
        menu = [it for it in menu if it["page"]]
    finally:
        doc.close()
    return parts, files, menu


FACE_CSS_FILES = {
    ("sans", 400, False): "Arimo-Regular", ("sans", 700, False): "Arimo-Bold",
    ("sans", 400, True): "Arimo-Italic", ("sans", 700, True): "Arimo-BoldItalic",
    ("poppins", 400, False): "Poppins-Regular", ("poppins", 600, False): "Poppins-SemiBold",
    ("poppins", 700, False): "Poppins-Bold", ("poppins", 400, True): "Poppins-Italic",
    ("serif", 400, False): "LibreBodoni", ("serif", 700, False): "LibreBodoni",
    ("serif", 400, True): "LibreBodoni-Italic", ("serif", 700, True): "LibreBodoni-Italic",
}
FAMILY_NAME = {"sans": "PP Sans", "poppins": "PP Poppins", "serif": "PP Serif"}


def fonts_css(href) -> str:
    """@font-face for the bundled faces + one class per face used on the pages."""
    out = []
    seen = set()
    for (fam, w, it), stem in FACE_CSS_FILES.items():
        key = (fam, w, it)
        if key in seen:
            continue
        seen.add(key)
        wr = "400 700" if stem.startswith("LibreBodoni") else str(w)
        out.append(f"@font-face{{font-family:'{FAMILY_NAME[fam]}';src:url({href(f'fonts/{stem}.woff2')}) format('woff2');"
                   f"font-weight:{wr};font-style:{'italic' if it else 'normal'};font-display:block}}")
    for (fam, w, it) in sorted(seen):
        out.append(f".{face_class(fam, w, it)}{{font-family:'{FAMILY_NAME[fam]}',Arial,sans-serif;font-weight:{w};"
                   f"font-style:{'italic' if it else 'normal'}}}")
    return "".join(out)


def font_files() -> dict[str, bytes]:
    return {f"fonts/{p.name}": p.read_bytes() for p in FONT_DIR.glob("*.woff2")} | \
        {f"fonts/{p.name}": p.read_bytes() for p in FONT_DIR.glob("*-OFL.txt")}

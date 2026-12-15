"""Step 1 of v2: read the PDF ourselves, page by page, into pieces with page-scoped ids.

Every page gives:
  - its size;
  - text lines `p{n}-t{k}`, in the order the PDF sets them: text, box, type size, bold, italic,
    colour, font. Text nobody sees is left out exactly as the current extractor leaves it out
    (pdf.text_layer_words: type too small to read, words in the colour they are printed on or
    painted over, text the page paints out and prints anew);
  - images `p{n}-i{k}`, one per placement on the page: box, xref and the picture's own file from
    the PDF (`data` bytes with their `format`), so a web page can serve the PDF's own images;
  - drawn shapes `p{n}-d{k}`: the page's vector paths, grouped so a chart's bars or a table's rules
    are a few pieces, not hundreds: box, main fill, main stroke and how many paths each holds.
    Paths are read with the streaming callback only (pdf.vector_paths explains why).

Boxes are in points, in the page as it is shown (a page the PDF turns reads upright). The result
is deterministic: the same PDF always gives the same ids, in the same order, with the same values.
"""

from __future__ import annotations

import hashlib
from collections import Counter

import pymupdf

from app.extraction import pdf as px

# A gap between two words of one PDF line wider than this many times their type size parts the
# line into two pieces: the words are set apart as columns or table cells, not read as one phrase.
LINE_GAP = 1.5
# An image smaller than this (points, either side) on the page is no picture anyone sees.
MIN_IMAGE_PT = 1.0
# A picture is looked at on a grid of this many points a side to tell whether the opaque pictures
# drawn after it cover it whole (stacked copies of a logo): then nobody sees it.
COVER_GRID = 5
# The same picture drawn again over this share of its area (or of the copy's) is a stacked copy.
SAME_COPY = 0.5
# A copy of a picture shown elsewhere on the page, with this share of it covered by what is painted
# after it, is hidden (an older layer of a logo strip under the shown one).
MOSTLY_COVERED = 0.5
# A picture whose pixels change at a steady rate (the change from one pixel to the next differs from
# the next change by less than this on average, of 255, on a small copy of it, across and down) shows
# one flat colour or a smooth gradient: a backdrop, a fade or a glow, not a picture of anything.
PLAIN_STEP = 1.5
PLAIN_SIDE = 32
# ... unless what it shows is cut out of a see-through ground: a one-colour logo or wordmark is
# one flat colour too, but its see-through mask changes this much faster (the same measure, on the
# mask) than a band's or a glow's soft edge does. It is a picture of something.
PLAIN_OUTLINE = 15.0
# A drawn shape covering this share of the page or more (a background, a large panel) is a piece of
# its own: grouping it with its neighbours would swallow the page.
BIG_SHAPE = 0.2
# Shapes of one style join a group when the gap between them is at most this share of the page's
# shorter side, or half the larger extent of the smaller of the two (a chart's bars, a table's rules).
NEAR = 0.01
# The most drawing pieces a page is cut into; over this, neighbouring groups of any style are joined,
# nearest first, until it fits.
MAX_DRAWINGS = 40
# A page drawing more paths than this is first gathered per style into cells of a coarse grid
# (an illustration of thousands of paths), so the grouping stays fast.
MANY_PATHS = 3000
GRID = 32


def _hex(colour) -> str | None:
    if colour is None:
        return None
    r, g, b = px._rgb(colour)
    return f"#{r:02x}{g:02x}{b:02x}"


def _packed_hex(c: int) -> str:
    return f"#{(c >> 16) & 255:02x}{(c >> 8) & 255:02x}{c & 255:02x}"


def _r(v: float) -> float:
    return round(float(v), 2)


def _box(r) -> list[float]:
    return [_r(r[0]), _r(r[1]), _r(r[2]), _r(r[3])]


# ---------------------------------------------------------------------------------------------
# text lines

def _line_boxes(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """The box (as shown) of each line of the page's text layer, in the order text_layer_words
    reads them, from the same rawdict."""
    raw = page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP)
    m = px.upright(page)
    out = []
    for block in raw["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            bs = [ch["bbox"] for sp in line["spans"] for ch in sp["chars"] if not ch["c"].isspace()]
            if not bs:
                continue
            r = pymupdf.Rect(min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
            out.append(r if m is None else r * m)
    return out


def _inside(r: pymupdf.Rect, x: float, y: float, tol: float = 0.05) -> bool:
    return r.x0 - tol <= x <= r.x1 + tol and r.y0 - tol <= y <= r.y1 + tol


def _word_lines(page: pymupdf.Page, words: list | None = None) -> list[list]:
    """The page's visible words (pdf.text_layer_words) gathered into the PDF's own lines. The words
    come in the order the lines are read, so each is matched to the next line, from the last one
    matched on, whose box holds its centre."""
    if words is None:
        words, _total, _bad = px.text_layer_words(page, turned_numbers=True)
    boxes = _line_boxes(page)
    groups: list[list] = []
    k, cur = 0, None
    for w in words:
        j = k
        while j < len(boxes) and not _inside(boxes[j], w.xc, w.yc):
            j += 1
        if j < len(boxes):
            k = j
        else:
            j = cur if cur is not None else -1      # (none ahead holds it: it stays with the line it follows)
        if j != cur or not groups:
            groups.append([])
            cur = j
        groups[-1].append(w)
    return groups


def _lone_mark(w) -> bool:
    return len(w.text) == 1 and px.list_mark(w.text)


def _mark(a, b) -> bool:
    """`a` is a list item's mark alone ("▪", "•", "–") with the item's words after it. Not when
    what follows is another lone mark or a number: then the marks are a table's nil values ("–" in
    one column, "–" or "1,234" in the next) or a direction mark before a value ("▲ 16%")."""
    return _lone_mark(a) and not _lone_mark(b) and not b.text[:1].isdigit()


def _split(words: list) -> list[list]:
    """A line's words, cut where two are set further apart than LINE_GAP type sizes (never after a
    list item's mark: the item is one piece, its mark set out at its indent)."""
    out = [[words[0]]]
    for a, b in zip(words, words[1:]):
        size = max(a.size, b.size, 1.0)
        if not (a.turned or b.turned) and b.bbox[0] - a.bbox[2] > LINE_GAP * size and not _mark(a, b):
            out.append([])
        out[-1].append(b)
    return out


MARK_REACH = 6.0    # a list mark set alone opens the line after it when that starts within this many type sizes


def _join_marks(lines: list[list]) -> list[list]:
    """A list item's mark the PDF sets as a line of its own ("▪" at the indent, its words as the
    next line, on the same baseline) is joined to its item: the item is one piece."""
    out: list[list] = []
    for line in lines:
        if out and len(out[-1]) == 1 and line:
            a, b = out[-1][0], line[0]
            size = max(a.size, b.size, 1.0)
            if _mark(a, b) and abs(a.yc - b.yc) <= size / 2 and 0 <= b.bbox[0] - a.bbox[2] <= MARK_REACH * size:
                out[-1] = out[-1] + line
                continue
        out.append(line)
    return out


def _most(values: list, weights: list[int]):
    c: Counter = Counter()
    for v, wt in zip(values, weights):
        c[v] += wt
    best = max(c.values())
    return next(v for v in values if c[v] == best)       # (first set of the most used: deterministic)


def mark_glyphs(doc: pymupdf.Document) -> dict[int, list[tuple]]:
    """Where (per page, the character boxes) a symbol font draws a list mark set right against its
    item's first word ("zBuild" where the page shows "• Build"): a font the whole document uses for
    nothing but one and the same letter, always opening its line, on two lines or more, draws
    marks (the rule pdf.font_marks reads a mark set apart by; here for one glued to its word)."""
    uses: dict[str, list[tuple]] = {}
    m_cache: dict[int, object] = {}
    for pno in range(doc.page_count):
        page = doc[pno]
        m = px.upright(page)
        raw = page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP)
        for block in raw["blocks"]:
            for line in block.get("lines", ()):
                first = True
                for span in line["spans"]:
                    for ch in span["chars"]:
                        if ch["c"].isspace():
                            continue
                        b = pymupdf.Rect(ch["bbox"])
                        uses.setdefault(span["font"], []).append((pno, first, ch["c"], b if m is None else b * m))
                        first = False
        m_cache[pno] = m
    out: dict[int, list[tuple]] = {}
    for us in uses.values():
        chars = {u[2] for u in us}
        if len(us) >= 2 and len(chars) == 1 and next(iter(chars)).isalpha() and all(u[1] for u in us):
            for pno, _first, _c, b in us:
                out.setdefault(pno, []).append((b.x0, b.y0, b.x1, b.y1))
    return out


def _unglue(text: str, box, marks: list[tuple]) -> str:
    """A line opened by a mark glyph glued to its first word reads as the mark and its words."""
    if not marks or not text[:1].isalpha() or text.startswith(px.LIST_BULLET):
        return text
    x0, y0, x1, y1 = box
    for b in marks:
        if abs(b[0] - x0) <= 0.5 and b[1] >= y0 - 0.5 and b[3] <= y1 + 0.5:
            return px.LIST_BULLET + " " + text[1:].lstrip()
    return text


def _text_pieces(page: pymupdf.Page, n: int, words: list | None = None, marks: list | None = None) -> list[dict]:
    out = []
    for line in _join_marks(_word_lines(page, words)):
        for ws in _split(line):
            text = " ".join(w.text for w in ws if w.text)
            text = _unglue(text, (min(w.bbox[0] for w in ws), min(w.bbox[1] for w in ws),
                                  max(w.bbox[2] for w in ws), max(w.bbox[3] for w in ws)), marks or [])
            if not text.strip():
                continue
            wt = [max(1, len(w.text)) for w in ws]
            box = (min(w.bbox[0] for w in ws), min(w.bbox[1] for w in ws),
                   max(w.bbox[2] for w in ws), max(w.bbox[3] for w in ws))
            piece = {
                "id": f"p{n}-t{len(out) + 1}",
                "text": text,
                "bbox": _box(box),
                "size": _r(_most([w.size for w in ws], wt)),
                "bold": 2 * sum(t for w, t in zip(ws, wt) if w.style[0]) > sum(wt),
                "italic": 2 * sum(t for w, t in zip(ws, wt) if w.style[1]) > sum(wt),
                "colour": _packed_hex(_most([w.style[2] for w in ws], wt)),
                "font": _most([w.font for w in ws], wt),
            }
            if all(w.invisible for w in ws):
                piece["hidden_layer"] = True              # set unpainted (an OCR layer over a scan)
            if any(w.turned for w in ws):
                piece["turned"] = True
                way = next((w.turn_dir for w in ws if w.turn_dir), ())
                if way:
                    piece["dir"] = [way[0], way[1]]       # the way its line runs as the page is shown
            out.append(piece)
    return out


# ---------------------------------------------------------------------------------------------
# images

_PLAIN = ("DeviceRGB", "DeviceGray")


def _image_file(doc: pymupdf.Document, xref: int) -> tuple[bytes, str] | None:
    """The picture stored at `xref`, as a file a browser shows: the PDF's own JPEG or PNG when it is
    one already (plain gray or RGB, with no soft mask); otherwise decoded, turned into RGB when its
    colours are in any other space (CMYK, a spot colour, an ICC profile), given its soft mask, and
    saved as PNG (or as JPEG again for a JPEG without a mask)."""
    try:
        d = doc.extract_image(xref)
    except Exception:  # noqa: BLE001 - not an image we can read as stored
        d = None
    smask = int((d or {}).get("smask") or 0)
    if d and d.get("image") and d.get("ext") in ("jpeg", "png") and not smask and d.get("cs-name") in _PLAIN:
        return d["image"], d["ext"]
    try:
        pix = pymupdf.Pixmap(doc, xref)
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        if pix.colorspace is not None and pix.colorspace.name not in _PLAIN:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        if smask:
            try:
                pix = pymupdf.Pixmap(pix, pymupdf.Pixmap(doc, smask))
            except Exception:  # noqa: BLE001 - a mask of another size: the picture without it
                pass
        if d and d.get("ext") == "jpeg" and not pix.alpha:
            return pix.tobytes("jpeg", jpg_quality=92), "jpeg"
        return pix.tobytes("png"), "png"
    except Exception:  # noqa: BLE001 - nothing we can decode (a stencil mask, a broken stream)
        return None


def _inline_file(block: dict) -> tuple[bytes, str] | None:
    """An image written into the page's content itself (no xref), from the text layer's image block."""
    data, ext = block.get("image"), block.get("ext")
    if not data:
        return None
    if ext in ("jpeg", "png") and block.get("colorspace") in (1, 3):
        return data, ext
    try:
        pix = pymupdf.Pixmap(data)
        if pix.colorspace is not None and pix.colorspace.name not in _PLAIN:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        return pix.tobytes("png"), "png"
    except Exception:  # noqa: BLE001
        return None


def _plain(data: bytes, files: dict, key: str) -> bool:
    """A picture of one flat colour or a smooth gradient (PLAIN_STEP), judged once per file."""
    memo = files.setdefault("_plain", {})
    if key not in memo:
        try:
            from PIL import Image
            import io
            with Image.open(io.BytesIO(data)) as im:
                memo[key] = _steady(im.convert("L")) < PLAIN_STEP and not cut_out(im)
        except Exception:  # noqa: BLE001 - can't tell: a picture like any other
            memo[key] = False
    return memo[key]


def _steady(g) -> float:
    """How unevenly a one-channel picture's values change, on a PLAIN_SIDE copy of it: the mean
    second difference across and down (0 for one flat colour or a steady gradient)."""
    px_ = list(g.resize((PLAIN_SIDE, PLAIN_SIDE)).getdata())
    S = PLAIN_SIDE

    def at(r: int, c: int) -> int:
        return px_[r * S + c]
    across = [abs(at(r, c) - 2 * at(r, c + 1) + at(r, c + 2)) for r in range(S) for c in range(S - 2)]
    down = [abs(at(r, c) - 2 * at(r + 1, c) + at(r + 2, c)) for r in range(S - 2) for c in range(S)]
    return max(sum(across) / len(across), sum(down) / len(down))


def cut_out(im) -> bool:
    """A picture (PIL) whose see-through mask draws something (letters, a mark: PLAIN_OUTLINE), so a
    one-colour logo on a see-through ground is never taken for a plain shape."""
    if "A" not in im.getbands() and not (im.mode == "P" and "transparency" in im.info):
        return False
    return _steady(im.convert("RGBA").getchannel("A")) >= PLAIN_OUTLINE


def _covered(r: pymupdf.Rect, over: list[pymupdf.Rect]) -> bool:
    """Every point of a grid over `r` (its edges a hair inside) lies in one of `over`."""
    e = 0.01
    for a in range(COVER_GRID):
        for b in range(COVER_GRID):
            x = r.x0 + e + (r.width - 2 * e) * a / (COVER_GRID - 1)
            y = r.y0 + e + (r.height - 2 * e) * b / (COVER_GRID - 1)
            if not any(o.x0 <= x <= o.x1 and o.y0 <= y <= o.y1 for o in over):
                return False
    return True


def _cover_share(r: pymupdf.Rect, over: list[pymupdf.Rect]) -> float:
    """The share of a grid over `r` (as _covered) that lies in one of `over`."""
    e = 0.01
    hit = 0
    for a in range(COVER_GRID):
        for b in range(COVER_GRID):
            x = r.x0 + e + (r.width - 2 * e) * a / (COVER_GRID - 1)
            y = r.y0 + e + (r.height - 2 * e) * b / (COVER_GRID - 1)
            hit += any(o.x0 <= x <= o.x1 and o.y0 <= y <= o.y1 for o in over)
    return hit / (COVER_GRID * COVER_GRID)


def _see_through(doc: pymupdf.Document, info: dict) -> bool:
    """A placed picture that lets what is under it show: it has a soft mask or a mask (a logo cut
    out of its background), or is a stencil."""
    if info.get("has-mask"):
        return True
    xref = int(info.get("xref") or 0)
    if not xref:
        return False
    try:
        return any(doc.xref_get_key(xref, k)[0] != "null" for k in ("SMask", "Mask")) or \
            doc.xref_get_key(xref, "ImageMask")[1] == "true"
    except Exception:  # noqa: BLE001 - can't tell: it hides nothing
        return True


def _image_pieces(page: pymupdf.Page, n: int, files: dict) -> list[dict]:
    """Every picture placed on the page, in the order the page draws them. `files` keeps each xref's
    file once for the whole document (a logo placed on every page is one file)."""
    doc = page.parent
    m = px.upright(page)
    try:
        infos = page.get_image_info(xrefs=True)
    except Exception:  # noqa: BLE001
        return []
    inline: dict[int, dict] | None = None
    out = []
    shares: dict[int, float] = {}
    shown_all = []
    for info in infos:
        r = pymupdf.Rect(info["bbox"])
        shown_all.append((r if m is None else r * m) & page.rect)
    see_through = [_see_through(doc, info) for info in infos]
    # where each picture is painted in the page's paint order, and the opaque filled shapes painted
    # after it (a panel set over a picture hides it)
    try:
        log = page.get_bboxlog()
        order = [i for i, (kind, _b) in enumerate(log) if kind == "fill-image"]
    except Exception:  # noqa: BLE001
        order = []
    if len(order) != len(infos):
        order = []
    fills: list[tuple[int, pymupdf.Rect]] = []
    if order:
        def take(d: dict) -> None:
            if d.get("fill") is not None and "f" in (d.get("type") or "") and (d.get("fill_opacity") or 1.0) >= 1.0:
                r = pymupdf.Rect(d["rect"])
                fills.append((int(d.get("seqno") or 0), r if m is None else r * m))
        page.get_cdrawings(callback=take)
    for at, info in enumerate(infos):
        shown = shown_all[at]
        if shown.is_empty or shown.width < MIN_IMAGE_PT or shown.height < MIN_IMAGE_PT:
            continue
        # covered whole by what is painted after it: opaque pictures, the same picture again (a stacked
        # copy, see-through or not: the copy shows the same), opaque filled shapes
        over = [shown_all[j] for j in range(at + 1, len(infos)) if not shown_all[j].is_empty
                and shown_all[j].intersects(shown)
                and (not see_through[j] or (info.get("digest") and infos[j].get("digest") == info.get("digest")))]
        if order:
            over += [r for seq, r in fills if seq > order[at] and r.intersects(shown)]
        hidden = bool(over) and _covered(shown, over)
        # the same picture drawn again over itself, shifted a little (a stacked copy): only the copy
        # drawn last shows; this one is hidden
        same = int(info.get("xref") or 0)
        if not hidden and same:
            a = shown.width * shown.height
            for j in range(at + 1, len(infos)):
                o = shown_all[j]
                if int(infos[j].get("xref") or 0) == same and not o.is_empty and a > 0:
                    inter = shown & o
                    if not inter.is_empty and inter.width * inter.height >= SAME_COPY * min(a, o.width * o.height):
                        hidden = True
                        break
        xref = int(info.get("xref") or 0)
        k = len(out) + 1
        if xref:
            key = f"x{xref}"
            if key not in files:
                files[key] = _image_file(doc, xref)
            got = files[key]
        else:
            if inline is None:
                inline = {b.get("number"): b for b in page.get_text("dict")["blocks"] if b.get("type") == 1}
            key = f"p{n}-i{k}"
            got = files[key] = _inline_file(inline.get(info.get("number"), {}))
        piece = {
            "id": f"p{n}-i{k}",
            "bbox": _box(shown),
            "xref": xref,
            "pixels": [int(info.get("width") or 0), int(info.get("height") or 0)],
            "format": got[1] if got else None,
            "name": f"{key}.{got[1]}" if got else None,
            "data": got[0] if got else None,
        }
        if got:
            piece["sha1"] = hashlib.sha1(got[0]).hexdigest()
        if hidden:
            piece["hidden"] = True                 # (opaque pictures drawn after it cover it whole: nobody sees it)
        # (how much of it the pictures and opaque shapes painted after it cover: for its copies, below)
        later = [shown_all[j] for j in range(at + 1, len(infos)) if not shown_all[j].is_empty and shown_all[j].intersects(shown)]
        if order:
            later += [r for seq, r in fills if seq > order[at] and r.intersects(shown)]
        shares[len(out)] = _cover_share(shown, later) if later else 0.0
        if got and _plain(got[0], files, key):
            piece["plain"] = True                  # (one flat colour or a smooth gradient: shows nothing)
        out.append(piece)
    # the same picture placed more than once: a copy mostly covered by what is painted after it
    # (an older layer of a logo strip under the shown one) is marked covered_copy, when a less
    # covered copy shows
    copies: dict[int, list[int]] = {}
    for k, piece in enumerate(out):
        if piece["xref"] and not piece.get("hidden") and not piece.get("plain"):
            copies.setdefault(piece["xref"], []).append(k)
    for ks in copies.values():
        if len(ks) < 2:
            continue
        keep = min(ks, key=lambda k: (shares[k], -k))
        for k in ks:
            if k != keep and shares[k] >= MOSTLY_COVERED:
                # (marked, not hidden: the model is shown the page's pieces as before; labelling's last
                # step puts such a copy in decoration, label.finish)
                out[k]["covered_copy"] = True
    return out


# ---------------------------------------------------------------------------------------------
# drawings

def _paths(page: pymupdf.Page) -> list[tuple]:
    """(x0, y0, x1, y1, fill, stroke, seqno) of every painted path, as the page is shown, clipped to
    the page; streamed one path at a time (never page.get_drawings)."""
    m = px.upright(page)
    pr = page.rect
    out: list[tuple] = []

    def take(d: dict) -> None:
        kind = d.get("type") or ""
        fill = d.get("fill") if "f" in kind else None
        stroke = d.get("color") if "s" in kind else None
        if fill is not None and d.get("fill_opacity") is not None and d["fill_opacity"] <= 0:
            fill = None
        if stroke is not None and d.get("stroke_opacity") is not None and d["stroke_opacity"] <= 0:
            stroke = None
        if fill is None and stroke is None:
            return
        r = pymupdf.Rect(d["rect"])
        if m is not None:
            r = r * m
        r.normalize()
        if stroke is not None:                     # (a stroke's ink reaches half its width round its path)
            h = max(float(d.get("width") or 0.0), 0.0) / 2
            r = pymupdf.Rect(r.x0 - h, r.y0 - h, r.x1 + h, r.y1 + h)
        x0, y0, x1, y1 = max(r.x0, pr.x0), max(r.y0, pr.y0), min(r.x1, pr.x1), min(r.y1, pr.y1)
        if x1 < x0 or y1 < y0 or (x1 - x0) + (y1 - y0) <= 0:
            return                                 # off the page, or no extent at all
        out.append((x0, y0, x1, y1, _hex(fill), _hex(stroke), int(d.get("seqno") or 0)))

    page.get_cdrawings(callback=take)
    return out


class _Union:
    def __init__(self, n: int) -> None:
        self.p = list(range(n))

    def find(self, a: int) -> int:
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def join(self, a: int, b: int) -> None:
        a, b = self.find(a), self.find(b)
        if a != b:
            self.p[max(a, b)] = min(a, b)          # (the lower index leads: deterministic)


def _gaps(box, i: int, rest):
    """Gap from box i to each of the boxes `rest` (indices), the larger of the across and down gaps."""
    import numpy as np
    dx = np.maximum(0.0, np.maximum(box[i, 0], box[rest, 0]) - np.minimum(box[i, 2], box[rest, 2]))
    dy = np.maximum(0.0, np.maximum(box[i, 1], box[rest, 1]) - np.minimum(box[i, 3], box[rest, 3]))
    return np.maximum(dx, dy)


def _drawing_pieces(page: pymupdf.Page, n: int) -> list[dict]:
    import numpy as np

    paths = _paths(page)
    if not paths:
        return []
    pr = page.rect
    area = pr.width * pr.height
    near = NEAR * min(pr.width, pr.height)

    # members: lists of path indices; first a group per path, or per (style, grid cell) on a page of
    # very many paths
    if len(paths) > MANY_PATHS:
        cells: dict[tuple, list[int]] = {}
        for i, p in enumerate(paths):
            big = (p[2] - p[0]) * (p[3] - p[1]) >= BIG_SHAPE * area
            cx = int(GRID * ((p[0] + p[2]) / 2 - pr.x0) / max(pr.width, 1e-6))
            cy = int(GRID * ((p[1] + p[3]) / 2 - pr.y0) / max(pr.height, 1e-6))
            cells.setdefault(("big", i) if big else (p[4], p[5], cx, cy), []).append(i)
        members = sorted(cells.values(), key=lambda g: g[0])
    else:
        members = [[i] for i in range(len(paths))]

    def boxes(groups: list[list[int]]):
        return np.array([(min(paths[i][0] for i in g), min(paths[i][1] for i in g),
                          max(paths[i][2] for i in g), max(paths[i][3] for i in g)) for g in groups], dtype=float)

    def merged(groups: list[list[int]], uf: _Union) -> list[list[int]]:
        out: dict[int, list[int]] = {}
        for k, g in enumerate(groups):
            out.setdefault(uf.find(k), []).extend(g)
        return sorted((sorted(g) for g in out.values()), key=lambda g: g[0])

    box = boxes(members)
    big = (box[:, 2] - box[:, 0]) * (box[:, 3] - box[:, 1]) >= BIG_SHAPE * area
    style = [(paths[g[0]][4], paths[g[0]][5]) for g in members]

    # 1. shapes of one style near each other: a chart's bars, a table's rules, an icon's parts
    uf = _Union(len(members))
    ext = np.maximum(box[:, 2] - box[:, 0], box[:, 3] - box[:, 1])
    by_style: dict[tuple, list[int]] = {}
    for k, s in enumerate(style):
        if not big[k]:
            by_style.setdefault(s, []).append(k)
    for ks in by_style.values():
        ks_a = np.array(ks)
        for a in range(len(ks) - 1):
            rest = ks_a[a + 1:]
            reach = np.maximum(near, np.minimum(ext[ks[a]], ext[rest]) / 2)
            for b in rest[_gaps(box, ks[a], rest) <= reach]:
                uf.join(ks[a], int(b))
    members = merged(members, uf)

    # 2. still too many: join neighbouring groups of any style, nearest first (touching, then
    # ever wider gaps), big shapes left alone
    reach = 0.0
    while True:
        box = boxes(members)
        big = (box[:, 2] - box[:, 0]) * (box[:, 3] - box[:, 1]) >= BIG_SHAPE * area
        small = [k for k in range(len(members)) if not big[k]]
        if len(members) <= MAX_DRAWINGS or len(small) < 2:
            break
        uf = _Union(len(members))
        sm = np.array(small)
        for a in range(len(small) - 1):
            rest = sm[a + 1:]
            for b in rest[_gaps(box, small[a], rest) <= reach]:
                uf.join(small[a], int(b))
        members = merged(members, uf)
        reach = near if reach == 0 else 2 * reach

    # pieces in the order the page paints them (each group by its first path)
    members.sort(key=lambda g: (min(paths[i][6] for i in g), g[0]))
    out = []
    for g in members:
        x0 = min(paths[i][0] for i in g)
        y0 = min(paths[i][1] for i in g)
        x1 = max(paths[i][2] for i in g)
        y1 = max(paths[i][3] for i in g)

        def main(col: int) -> str | None:
            c: Counter = Counter()
            for i in g:
                if paths[i][col] is not None:
                    c[paths[i][col]] += max((paths[i][2] - paths[i][0]) * (paths[i][3] - paths[i][1]), 1e-3)
            return min(c, key=lambda v: (-c[v], v)) if c else None
        out.append({"id": f"p{n}-d{len(out) + 1}", "bbox": _box((x0, y0, x1, y1)),
                    "fill": main(4), "stroke": main(5), "paths": len(g)})
    return out


# ---------------------------------------------------------------------------------------------

def page_pieces(page: pymupdf.Page, files: dict | None = None, words: list | None = None,
                marks: list | None = None) -> dict:
    """One page's pieces (see the module's description). `words`: the page's words, when read
    already (pieces reads them for the whole document first)."""
    n = page.number + 1
    files = {} if files is None else files
    return {
        "page": n,
        "width": _r(page.rect.width),
        "height": _r(page.rect.height),
        "text": _text_pieces(page, n, words, marks),
        "images": _image_pieces(page, n, files),
        "drawings": _drawing_pieces(page, n),
    }


def has_text(pdf_bytes: bytes) -> bool:
    """Whether any page has words to read (pdf.text_layer_words, as pieces reads them). A PDF with
    none is a scan, which v2 can't build (build.V2Scanned): the upload says so at once, before the
    person fills in its details. Stops at the first page with words, so a PDF with text answers
    from its first page."""
    doc = px.open_pdf(pdf_bytes)
    try:
        return any(px.text_layer_words(page, turned_numbers=True)[0] for page in doc)
    finally:
        doc.close()


def pieces(pdf_bytes: bytes) -> list[dict]:
    """Every page of the PDF read into pieces, in page order (see the module's description)."""
    doc = px.open_pdf(pdf_bytes)
    try:
        files: dict = {}
        # the words of every page first: a symbol font's list marks (a bullet the text layer reads as
        # "z") are told by how the whole document uses the font, as the current extractor tells them
        read = []
        for i in range(doc.page_count):
            p = doc[i]
            read.append(px.PageData(i + 1, p.rect.width, p.rect.height, "text_layer",
                                     px.text_layer_words(p, turned_numbers=True)[0], ""))
        px.font_marks(read)
        glued = mark_glyphs(doc)
        return [page_pieces(doc[i], files, read[i].words, glued.get(i)) for i in range(doc.page_count)]
    finally:
        doc.close()


def all_ids(page: dict) -> list[str]:
    """Every piece id of a page: its text lines, then images, then drawings."""
    return [p["id"] for kind in ("text", "images", "drawings") for p in page[kind]]


def without_data(page: dict) -> dict:
    """A page's pieces with the image files left out (for JSON)."""
    return {**page, "images": [{k: v for k, v in im.items() if k != "data"} for im in page["images"]]}

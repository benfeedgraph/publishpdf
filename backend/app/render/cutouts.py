"""Charts and diagrams placed on the web page as they are in the PDF: cut from their own page.

A chart or diagram block names its own pieces (`ids`: text lines, images, drawn shapes of its page,
app/v2/pieces.py). Its cut-out is the area those pieces cover, taken from a temporary copy of its
page from which every piece of ANOTHER block lying in that area has been removed first (by
redaction), so nothing on the web page shows twice and the cut holds only the block's own pieces:

  - a vector chart (drawn as shapes and text) becomes an inline SVG (Page.get_svg_image) whose
    lettering is the PDF's own glyph outlines (text_as_path=True, the default: the look is the
    PDF's exactly) under a transparent text layer holding its words at their places, so crawlers,
    screen readers and selection read them (text_layer); or, as an option, its words kept as real
    <text> in a fallback font (text_as_path=False);
  - a picture chart (one embedded raster image and nothing else of its own) is that image file,
    as it is, at its natural sharpness.

The block's title and notes are not cut (they are the <figcaption>, as text). Pictures embedded in a
cut are written as files of their own (no base64 in the page). The page's light background, where
the cut shows nothing but it, is left out, so the cut never sits on a white panel of its own.
"""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass, field

import pymupdf

MARGIN = 2.0            # points around the block's own pieces, so no stroke is cut at the edge
SHRINK = 0.6            # points a removed text line's box is drawn in, so a neighbour's glyphs stay
INSIDE = 2.0            # points of slack when testing that a shape lies inside the cut
PICTURE_SHARE = 0.8     # one picture covering this much of the cut, nothing else: a picture chart
BACKGROUND_SHARE = 0.95 # a light fill covering this much of the cut is the page's ground, not the chart's
LIGHT = 0.96            # luminance (0-1) of a fill that counts as the page's white ground
TINT = 0.04             # a fill whose channels differ more than this is a colour (a band's tint), kept
MAX_SCALE = 1.6         # a cut is never shown larger than this many CSS px per PDF point


@dataclass
class Piece:
    id: str
    kind: str                     # "text" | "image" | "drawing"
    bbox: tuple
    data: dict = field(default_factory=dict)


@dataclass
class Cut:
    kind: str                     # "svg" | "picture"
    svg: str = ""                 # the inline SVG (kind "svg")
    file: str | None = None       # the PDF's own picture file (kind "picture")
    width: float = 0.0            # points
    height: float = 0.0
    files: dict = field(default_factory=dict)   # bundle path -> bytes, pictures the SVG points at
    missed: int = 0               # numbers kept as text that found no figure of the document
    clip: tuple = ()              # the area cut, in PDF points of its page (x0, y0, x1, y1)


def page_pieces(pieces) -> dict[int, list[Piece]]:
    """{page: [Piece]} from pieces.py's pages ({page: {"text", "images", "drawings"}}) or from
    labelled pages (each with "page" and "pieces")."""
    out: dict[int, list[Piece]] = {}
    if isinstance(pieces, dict):
        items = [(int(k), v) for k, v in pieces.items()]
    else:
        items = [(int(p["page"]), p.get("pieces") or p) for p in pieces or []]
    for n, pp in items:
        lst = out.setdefault(n, [])
        for kind, key in (("text", "text"), ("image", "images"), ("drawing", "drawings")):
            for p in pp.get(key) or []:
                if p.get("bbox"):
                    lst.append(Piece(p["id"], kind, tuple(p["bbox"]), p))
    return out


def _area(b) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _inter(a, b) -> tuple:
    return (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))


def _inside(a, b, slack: float = INSIDE) -> bool:
    return a[0] >= b[0] - slack and a[1] >= b[1] - slack and a[2] <= b[2] + slack and a[3] <= b[3] + slack


def _union(boxes) -> tuple | None:
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


GROUND_SHARE = 0.5       # an own shape covering this much of the page is a ground, not what bounds the cut


def area_of(own: list[Piece], page_rect) -> tuple | None:
    """The cut: the block's own pieces' area, with a little margin, inside the page (a shape of
    its own as big as half the page, a ground behind it, doesn't stretch the cut over the page)."""
    page_area = _area(page_rect)
    core = [p for p in own if not (p.kind == "drawing" and _area(p.bbox) >= GROUND_SHARE * page_area)]
    u = _union([p.bbox for p in (core or own)])
    if not u:
        return None
    return (max(page_rect[0], u[0] - MARGIN), max(page_rect[1], u[1] - MARGIN),
            min(page_rect[2], u[2] + MARGIN), min(page_rect[3], u[3] + MARGIN))


def _centre_in(p: Piece, box) -> bool:
    cx, cy = (p.bbox[0] + p.bbox[2]) / 2, (p.bbox[1] + p.bbox[3]) / 2
    return box[0] <= cx <= box[2] and box[1] <= cy <= box[3]


def unit_of(own: list[Piece], blocks: dict[str, list[Piece]], page_rect, loose: list[Piece] = (),
            content: dict[str, str] | None = None, boxes: dict[str, Piece] | None = None
            ) -> tuple[tuple | None, list[str], list[Piece]]:
    """(the cut, the other blocks taken into it, the frames taken into it).

    Another block whose every piece on the page lies inside the cut (the words set in a diagram's
    boxes, a chart's callout) is part of the graphic, shown in it as the PDF prints it. A frame,
    a filled shape or a plain picture that is no block's content (`loose`: the page's decoration
    and unclaimed shapes, never its whole ground) and encloses some of the unit's pieces and no
    other block's (`content`: piece id -> its block) is the unit's own look — its panel, its band,
    its border — and is cut with it, the cut growing to hold it. Any other block's pieces left in
    the area are removed from the cut."""
    own = list(own)
    frames: list[Piece] = []
    taken: list[str] = []
    content = content or {}
    boxes = boxes or {}
    page_area = _area(page_rect)
    for _ in range(4):
        clip = area_of(own, page_rect)
        if not clip:
            return None, [], []
        taken = [bid for bid, ps in blocks.items() if ps and all(_inside(p.bbox, clip) for p in ps)]
        mine = {p.id for p in own} | {p.id for t in taken for p in blocks[t]}
        added = False
        for f in loose:
            if f.id in mine or any(f is g for g in frames) or _area(f.bbox) >= GROUND_SHARE * page_area:
                continue
            if _area(_inter(f.bbox, clip)) <= 0:
                continue
            held = [pid for pid, bid in content.items() if pid not in mine and pid != f.id and bid is not None
                    and pid in boxes and _centre_in(boxes[pid], f.bbox)]
            if held:
                continue
            if any(_centre_in(p, f.bbox) for p in own if p.kind in ("text", "image")):
                frames.append(f)
                own.append(f)
                added = True
        if not added:
            break
    return area_of(own, page_rect), taken, frames



def picture_of(own: list[Piece], clip) -> Piece | None:
    """The block is one picture and nothing else drawn of its own: that picture."""
    imgs = [p for p in own if p.kind == "image"]
    if len(imgs) != 1 or any(p.kind in ("text", "drawing") for p in own):
        return None
    return imgs[0] if _area(_inter(imgs[0].bbox, clip)) >= PICTURE_SHARE * _area(clip) else None


def _redact(page, rects, *, text=False, images=False, graphics=False) -> None:
    if not rects:
        return
    for r in rects:
        page.add_redact_annot(pymupdf.Rect(r), fill=False, cross_out=False)
    page.apply_redactions(
        images=pymupdf.PDF_REDACT_IMAGE_REMOVE if images else pymupdf.PDF_REDACT_IMAGE_NONE,
        graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED if graphics else pymupdf.PDF_REDACT_LINE_ART_NONE,
        text=pymupdf.PDF_REDACT_TEXT_REMOVE if text else pymupdf.PDF_REDACT_TEXT_NONE)


def cleaned_page(src: pymupdf.Document, pno: int, clip, own: list[Piece], others: list[Piece]) -> pymupdf.Document:
    """A one-page copy of page `pno` (1-based) without the other blocks' pieces that lie in `clip`:
    their text lines; their pictures (where none of the block's own pictures overlaps them); their
    drawn shapes lying inside the cut (where none of the block's own pieces lies inside them)."""
    tmp = pymupdf.open()
    tmp.insert_pdf(src, from_page=pno - 1, to_page=pno - 1)
    page = tmp[0]
    # everything outside the cut goes (a cut shows only its area, but its SVG would still carry the
    # whole page's words and pictures): text and pictures there, and every shape reaching out there
    # (the page's own ground, a band across the page, another block's frame)
    pr = tuple(page.rect)
    bands = [b for b in ((pr[0], pr[1], pr[2], clip[1]), (pr[0], clip[3], pr[2], pr[3]),
                         (pr[0], clip[1], clip[0], clip[3]), (clip[2], clip[1], pr[2], clip[3])) if _area(b) > 0]
    for r in bands:
        page.add_redact_annot(pymupdf.Rect(r), fill=False, cross_out=False)
    if bands:
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)
    near = [p for p in others if _area(_inter(p.bbox, clip)) > 0]
    own_imgs = [p for p in own if p.kind == "image"]
    texts = [(p.bbox[0] + SHRINK, p.bbox[1] + SHRINK, p.bbox[2] - SHRINK, p.bbox[3] - SHRINK)
             for p in near if p.kind == "text" and p.bbox[2] - p.bbox[0] > 2 * SHRINK and p.bbox[3] - p.bbox[1] > 2 * SHRINK]
    imgs = [p.bbox for p in near if p.kind == "image" and not any(_area(_inter(p.bbox, o.bbox)) > 0 for o in own_imgs)]
    draws = [p.bbox for p in near if p.kind == "drawing" and _inside(p.bbox, clip)
             and not any(_inside(o.bbox, p.bbox, 0.0) for o in own)]
    _redact(page, texts, text=True)
    _redact(page, imgs, images=True)
    _redact(page, draws, graphics=True)
    return tmp


# ------------------------------------------------------------------ the SVG, made fit for a web page

_ID = re.compile(r'\bid="([^"]+)"')
_DATA = re.compile(r'(xlink:href|href)="data:image/(png|jpeg|jpg|gif|webp);base64,([^"]+)"')
_PATH = re.compile(r'<path\b[^>]*/>')
_ATTR = lambda name: re.compile(rf'\b{name}="([^"]*)"')  # noqa: E731
_NUMS = re.compile(r"-?\d*\.?\d+(?:e-?\d+)?")


def _lum(hex_: str) -> float:
    h = hex_.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return 0.0
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _tinted(hex_: str) -> bool:
    h = hex_.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        ch = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    except ValueError:
        return True
    return max(ch) - min(ch) > TINT


def _path_box(tag: str) -> tuple | None:
    """The box of a <path> made only of straight segments (a rectangle), in the SVG's units."""
    d = (_ATTR("d").search(tag) or [None, ""])[1]
    if not d or re.search(r"[CcQqSsTtAa]", d):
        return None
    pts, x, y = [], 0.0, 0.0
    for cmd, args in re.findall(r"([MLHVZmlhvz])([^MLHVZmlhvz]*)", d):
        v = [float(n) for n in _NUMS.findall(args)]
        if cmd in "ML":
            for i in range(0, len(v) - 1, 2):
                x, y = v[i], v[i + 1]
                pts.append((x, y))
        elif cmd == "H" and v:
            x = v[-1]
            pts.append((x, y))
        elif cmd == "V" and v:
            y = v[-1]
            pts.append((x, y))
        elif cmd in "mlhv":
            return None
    if not pts:
        return None
    m = _ATTR("transform").search(tag)
    if m:
        mm = re.match(r"matrix\(([^)]*)\)", m.group(1))
        if not mm:
            return None
        a, b, c, dd, e, f = (float(n) for n in _NUMS.findall(mm.group(1))[:6])
        pts = [(a * px + c * py + e, b * px + dd * py + f) for px, py in pts]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def drop_ground(svg: str, w: float, h: float) -> str:
    """Leave out the page's light ground (a light rectangle filling the whole cut)."""
    def keep(m) -> str:
        tag = m.group(0)
        fill = (_ATTR("fill").search(tag) or [None, ""])[1]
        if not fill.startswith("#") or _lum(fill) < LIGHT or _tinted(fill):
            return tag
        box = _path_box(tag)
        if box and _area(_inter(box, (0, 0, w, h))) >= BACKGROUND_SHARE * w * h:
            return ""
        return tag
    return _PATH.sub(keep, svg)


_TSPAN = re.compile(r'<tspan\b([^>]*?)\sx="([^"]+)"([^>]*)>([^<]*)</tspan>')
_FAMILY = re.compile(r'font-family="([^"]*)"')
_SERIF = re.compile(r"serif(?!.*sans)|times|garamond|georgia|bodoni|book|minion|caslon|cambria|palatino", re.I)


def _unesc(s: str) -> str:
    return s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'").replace("&amp;", "&")


def fit_text(svg: str) -> str:
    """Words kept as text read like the PDF in whatever font the reader has: each run of glyphs is
    set from its first glyph's place and fitted to the run's printed width (textLength), not glyph
    by glyph at the PDF font's own advances; and a font the reader lacks falls back to a sans (or
    serif) face, not the browser's default."""
    def run(m) -> str:
        xs = [float(v) for v in m.group(2).split()]
        text = _unesc(m.group(4))
        n = len(text)
        if n < 2 or len(xs) != n:
            return m.group(0)
        step = (xs[-1] - xs[0]) / (n - 1)
        width = xs[-1] - xs[0] + step
        if width <= 0:
            return m.group(0)
        return (f'<tspan{m.group(1)} x="{xs[0]:g}" textLength="{width:.2f}" lengthAdjust="spacingAndGlyphs"'
                f'{m.group(3)}>{m.group(4)}</tspan>')
    svg = _TSPAN.sub(run, svg)

    def family(m) -> str:
        f = m.group(1)
        fall = "Georgia, 'Times New Roman', serif" if _SERIF.search(f) else "'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
        return f'font-family="{f}, {fall}"' if "," not in f else m.group(0)
    return _FAMILY.sub(family, svg)


_TEXT_EL = re.compile(r"<text\b([^>]*)>(.*?)</text>", re.S)
_TSPAN_ANY = re.compile(r"<tspan\b([^>]*)>([^<]*)</tspan>")
_NUMBER = re.compile(r"\S*\d\S*")


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def mark_figures(svg: str, clip, figures: list[tuple[str, str, tuple]]) -> tuple[str, int]:
    """Every number kept as text in the cut is the document's figure: the run of glyphs printing it
    becomes a <tspan data-fig="…"> holding exactly the figure's printed string (found by its place on
    the page and its text). `figures`: (id, raw, page box) of the page's figures. Returns the SVG and
    how many numbers found no figure (left as they are)."""
    missed = 0

    def text_el(m) -> str:
        nonlocal missed
        attrs = m.group(1)
        mt = re.search(r'transform="matrix\(([^)]*)\)"', attrs)
        a, b, c, d, e, f = ([float(v) for v in _NUMS.findall(mt.group(1))[:6]] if mt else [1, 0, 0, 1, 0, 0])
        size = float((re.search(r'font-size="([\d.]+)"', attrs) or [None, "10"])[1])

        def tspan(m2) -> str:
            nonlocal missed
            tattrs, body = m2.group(1), m2.group(2)
            text = _unesc(body)
            if not re.search(r"\d", text):
                return m2.group(0)
            mx = re.search(r'\sx="([^"]+)"', tattrs)
            my = re.search(r'\sy="([^"]+)"', tattrs)
            xs = [float(v) for v in mx.group(1).split()] if mx else []
            y = float(my.group(1)) if my else 0.0
            if len(xs) != len(text):
                missed += len(_NUMBER.findall(text))
                return m2.group(0)
            segs = []
            for tok in _NUMBER.finditer(text):
                best = None
                for fid, raw, box in figures:
                    k = tok.group().find(raw)
                    if k < 0 or not raw:
                        continue
                    gx = xs[tok.start() + k]
                    px, py = a * gx + c * y + e + clip[0], b * gx + d * y + f + clip[1]
                    pt = (px + 0.5, py - 0.3 * size)
                    if box[0] - 2 <= pt[0] <= box[2] + 2 and box[1] - 2 <= pt[1] <= box[3] + 2:
                        if best is None or len(raw) > len(best[1]):
                            best = (fid, raw, tok.start() + k)
                if best is None:
                    missed += 1
                    continue
                segs.append((best[2], best[2] + len(best[1]), best[0]))
            if not segs:
                return m2.group(0)
            rest = re.sub(r'\sx="[^"]*"', "", tattrs)
            out, at = [], 0
            for i0, i1, fid in sorted(segs):
                if i0 < at:
                    continue
                if i0 > at:
                    out.append(f'<tspan{rest} x="{" ".join(f"{v:g}" for v in xs[at:i0])}">{_esc(text[at:i0])}</tspan>')
                out.append(f'<tspan{rest} x="{" ".join(f"{v:g}" for v in xs[i0:i1])}" data-fig="{fid}">{_esc(text[i0:i1])}</tspan>')
                at = i1
            if at < len(text):
                out.append(f'<tspan{rest} x="{" ".join(f"{v:g}" for v in xs[at:])}">{_esc(text[at:])}</tspan>')
            return "".join(out)
        return f"<text{attrs}>" + _TSPAN_ANY.sub(tspan, m.group(2)) + "</text>"
    return _TEXT_EL.sub(text_el, svg), missed


def web_svg(svg: str, uid: str, w: float, h: float, title: str, desc: str, pictures_at: str,
            clip=None, figures=None) -> tuple[str, dict]:
    """The cut's SVG for an inline place in a page: its ids made unique to it, as wide as its
    column (never more than MAX_SCALE times its printed size), role="img" with a title and
    description, its pictures as files of their own. Returns (svg, {bundle path: bytes})."""
    files: dict[str, bytes] = {}
    svg = re.sub(r"<\?xml[^>]*\?>\s*", "", svg)
    ids = set(_ID.findall(svg))
    for i in sorted(ids, key=len, reverse=True):
        svg = svg.replace(f'id="{i}"', f'id="{uid}-{i}"').replace(f"url(#{i})", f"url(#{uid}-{i})") \
                 .replace(f'href="#{i}"', f'href="#{uid}-{i}"')

    def picture(m) -> str:
        data = base64.b64decode(m.group(3))
        ext = "jpg" if m.group(2) in ("jpeg", "jpg") else m.group(2)
        path = f"{pictures_at}{hashlib.sha1(data).hexdigest()[:16]}.{ext}"
        files[path] = data
        return f'{m.group(1)}="{{base}}{path}"'
    svg = _DATA.sub(picture, svg)
    svg = drop_ground(svg, w, h)
    if clip is not None and figures is not None:
        svg, missed = mark_figures(svg, clip, figures)
        files["__missed__"] = missed
    svg = fit_text(svg)
    head = re.match(r"<svg\b[^>]*>", svg)
    if not head:
        return svg, files
    tag = head.group(0)
    tag2 = re.sub(r'\s(width|height)="[^"]*"', "", tag)
    tag2 = tag2[:-1] + (f' class="v2-cut" width="100%" style="max-width:{round(w * MAX_SCALE)}px" role="img" '
                        f'aria-labelledby="{uid}-t {uid}-d" focusable="false">')
    def esc(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    svg = tag2 + f'<title id="{uid}-t">{esc(title)}</title><desc id="{uid}-d">{esc(desc)}</desc>' + svg[len(tag):]
    return svg, files


LAYER_FILL = 0.8          # a layer word's type size, at most this share of its piece's box height
LAYER_GAP = 0.6           # points kept between two layer words side by side


def _apart(texts: list[Piece]) -> list[Piece]:
    """The pieces' boxes with any two on one line trimmed apart (a piece's box may run over its
    neighbour's by a space), so no two words of the text layer lie over each other."""
    out = [Piece(p.id, p.kind, tuple(p.bbox), p.data) for p in texts]
    for a in out:
        for b in out:
            if a is b or b.bbox[0] <= a.bbox[0]:
                continue
            ya, yb = a.bbox, b.bbox
            shared = min(ya[3], yb[3]) - max(ya[1], yb[1])
            if shared <= 0.3 * min(ya[3] - ya[1], yb[3] - yb[1]):
                continue
            if a.bbox[2] > b.bbox[0] - LAYER_GAP:
                a.bbox = (a.bbox[0], a.bbox[1], max(a.bbox[0] + 0.5, b.bbox[0] - LAYER_GAP), a.bbox[3])
    return out


def text_layer(texts: list[Piece], clip, figures: list[tuple[str, str, tuple]]) -> tuple[str, int]:
    """The cut's words as an invisible text layer over its outlines (the PDF-to-HTML text layer):
    each of its text pieces once, as <text> at the piece's own place and size, fitted to its printed
    width (turned along a piece printed upright), fill-opacity 0, so it can be selected, read
    aloud and indexed while the outlines show the PDF's own lettering. Every number in it is a
    <tspan data-fig> holding exactly its figure's printed string: the page's figures lying in the
    piece, in reading order. Returns (the layer's markup, numbers that found no figure)."""
    out, missed = [], 0
    boxes = _apart([p for p in texts if " ".join(str(p.data.get("text") or "").split())])
    for p in sorted(boxes, key=lambda q: (q.bbox[1], q.bbox[0])):
        text = " ".join(str(p.data.get("text") or "").split())
        x0, y0, x1, y1 = p.bbox
        w, h = x1 - x0, y1 - y0
        if w <= 0 or h <= 0:
            continue
        upright = h > 1.2 * w and len(text) > 1
        # (the layer's words stay inside their piece's box: their type no taller than it allows,
        # so a layer word never reaches into the line above or below)
        size = min(float(p.data.get("size") or 10), (w if upright else h) * LAYER_FILL)
        inside = sorted([f for f in figures if _inside(f[2], p.bbox, 1.5)], key=lambda f: (f[2][1], f[2][0]) if upright else (f[2][0], f[2][1]))
        # the piece's figures in reading order, each found in its text from where the last ended (a
        # figure may be several words: "Q2 FY25")
        parts, at, spans = [], 0, []
        for fid, raw, box in inside:
            k = text.find(raw, at) if raw else -1
            if k < 0:
                continue
            spans.append((k, k + len(raw), fid))
            at = k + len(raw)
        # (a number in the layer that is no figure of the document is left out of the layer — the
        # outlines still show it — since every number the page carries must be a figure)
        bare = lambda seg: _esc(_NUMBER.sub(lambda m: "" if any(ch.isdigit() for ch in m.group()) else m.group(), seg))  # noqa: E731
        at = 0
        for k0, k1, fid in spans:
            if k0 > at:
                parts.append(bare(text[at:k0]))
            parts.append(f'<tspan data-fig="{fid}">{_esc(text[k0:k1])}</tspan>')
            at = k1
        covered = [(k0, k1) for k0, k1, _ in spans]
        missed += sum(1 for tok in _NUMBER.finditer(text)
                      if any(ch.isdigit() for i, ch in enumerate(tok.group(), tok.start())
                             if not any(a <= i < b for a, b in covered)))
        parts.append(bare(text[at:]))
        cx, cy = x0 - clip[0], y1 - clip[1]
        if upright:
            out.append(f'<text x="{cx + w * 0.78:.2f}" y="{cy:.2f}" font-size="{size:.2f}" textLength="{h:.2f}" '
                       f'lengthAdjust="spacingAndGlyphs" transform="rotate(-90 {cx + w * 0.78:.2f} {cy:.2f})">{"".join(parts)}</text>')
        else:
            out.append(f'<text x="{cx:.2f}" y="{cy - h * 0.22:.2f}" font-size="{size:.2f}" textLength="{w:.2f}" '
                       f'lengthAdjust="spacingAndGlyphs">{"".join(parts)}</text>')
    if not out:
        return "", missed
    return ('<g class="v2-text-layer" fill="#000" fill-opacity="0" font-family="Helvetica, Arial, sans-serif">'
            + "".join(out) + "</g>"), missed


def cut(src: pymupdf.Document, pno: int, own: list[Piece], others: list[Piece], *, uid: str, title: str, desc: str,
        text_as_path: bool = True, pictures_at: str = "cuts/", figures: list | None = None) -> Cut | None:
    """The block cut from its own page (see the module's docstring), or None when it has no pieces."""
    page_rect = tuple(src[pno - 1].rect)
    clip = area_of(own, page_rect)
    if not clip or _area(clip) <= 0:
        return None
    pic = picture_of(own, clip)
    w, h = clip[2] - clip[0], clip[3] - clip[1]
    if pic is not None and pic.data.get("file"):
        return Cut("picture", file=pic.data["file"], width=pic.bbox[2] - pic.bbox[0], height=pic.bbox[3] - pic.bbox[1],
                   clip=tuple(pic.bbox))
    tmp = cleaned_page(src, pno, clip, own, others)
    out = pymupdf.open()
    op = out.new_page(width=w, height=h)
    op.show_pdf_page(op.rect, tmp, 0, clip=pymupdf.Rect(clip))
    svg = op.get_svg_image(text_as_path=1 if text_as_path else 0)
    out.close()
    tmp.close()
    svg, files = web_svg(svg, uid, w, h, title, desc, pictures_at, clip=clip, figures=None if text_as_path else figures)
    missed = files.pop("__missed__", 0)
    if text_as_path:
        # the lettering is the PDF's own outlines; its words, a transparent text layer over them
        layer, missed = text_layer([p for p in own if p.kind == "text" and _area(_inter(p.bbox, clip)) > 0], clip, figures or [])
        svg = svg[: svg.rindex("</svg>")] + layer + "</svg>"
    c = Cut("svg", svg=svg, width=w, height=h, files=files, clip=tuple(clip))
    c.missed = missed
    return c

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

What a cut shows and what it leaves out (removed, cut):
  - no word is ever sliced at the cut's edge: the area grows to the whole box of every word it
    shows, and a word of another block crossing the edge is taken out whole first;
  - the unit's look stays: a frame, band or picture its own pieces sit on is kept even where it
    reaches past the edge; a frame holding only other blocks' pieces goes with them (no empty
    frame is left behind);
  - a cut whose own content covers less of it than what had to be taken out of it is a shell, not
    cut (worth_cutting): its pieces show as they are; and a light word whose backdrop isn't in the
    cut is never shown on the page's light ground (legible);
  - the SVG carries only what lies in the cut, its numbers rounded to what the eye can see
    (prune_svg); vector art too heavy for a web page is drawn as a picture of the same area, under
    the same text layer.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
from dataclasses import dataclass, field

import pymupdf

log = logging.getLogger(__name__)

MARGIN = 2.0            # points around the block's own pieces, so no stroke is cut at the edge
SHRINK = 0.6            # points a removed text line's box is drawn in, so a neighbour's glyphs stay
INSIDE = 2.0            # points of slack when testing that a shape lies inside the cut
SAME_SHAPE = 0.5        # points: a path whose box is within this of a shape's box is that shape's
PICTURE_SHARE = 0.8     # one picture covering this much of the cut, nothing else: a picture chart
BACKGROUND_SHARE = 0.95 # a light fill covering this much of the cut is the page's ground, not the chart's
LIGHT = 0.96            # luminance (0-1) of a fill that counts as the page's white ground
TINT = 0.04             # a fill whose channels differ more than this is a colour (a band's tint), kept
MAX_SCALE = 1.6         # a cut is never shown larger than this many CSS px per PDF point
VECTOR_BUDGET = 400_000 # bytes of inline SVG a cut may weigh; heavier vector art is drawn as a picture
PICTURE_ZOOM = 2.0      # pixels per point of a cut drawn as a picture (sharp at its largest size)
JPEG_QUALITY = 90       # a CMYK photo re-encoded as RGB for the cut's SVG (_rgb_pictures)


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
    shown: set = field(default_factory=set)   # ids of the page's pieces the cut shows (each shown nowhere else)
    drawn: str = "vector"         # "vector" | "picture": how the cut's area is drawn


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


def trim(own: list[Piece], crop) -> tuple[list[Piece], list[Piece]]:
    """(kept, strays): a unit's own shapes and pictures lying mostly outside its graphic's area
    (`crop`: assemble's crop_bbox, the graphic and the words touching it) are strays — a frame or
    a picture the label gave it from elsewhere on the page — and don't stretch its cut over the
    page. Its words always stay its own. Without a crop, every piece is kept."""
    if not crop or _area(crop) <= 0:
        return list(own), []
    crop = tuple(crop)
    kept, strays = [], []
    for p in own:
        if p.kind != "text" and _area(_inter(p.bbox, crop)) < 0.5 * max(_area(p.bbox), 1e-9):
            strays.append(p)
        else:
            kept.append(p)
    return (kept, strays) if kept else (list(own), [])


def _gap(a, b) -> float:
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return (dx * dx + dy * dy) ** 0.5


def marks_elsewhere(own: list[Piece], page: list[Piece], content) -> list[Piece]:
    """The unit's own shapes and pictures that sit with another block's words, not with the unit:
    outside the span of the unit's own words and nearer a word of another block (`content`: their
    ids) than any other piece of the unit — a KPI tile's ▲ arrow the label gave to the chart below
    it. They don't stretch the unit's cut over that block."""
    texts = [p for p in own if p.kind == "text"]
    others = [q for q in page if q.id in content and q.kind == "text"]
    if not texts or not others:
        return []
    span = _union([p.bbox for p in texts])
    out: list[Piece] = []
    for p in own:
        if p.kind == "text" or _area(_inter(p.bbox, span)) > 0:
            continue
        near_other = min(_gap(p.bbox, q.bbox) for q in others)
        near_own = min((_gap(p.bbox, q.bbox) for q in own if q is not p and not any(q is o for o in out)), default=float("inf"))
        if near_other < near_own:
            out.append(p)
    return out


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
    content = content or {}
    boxes = boxes or {}
    away = {p.id for p in marks_elsewhere(list(own), list(boxes.values()), content)}
    own = [p for p in own if p.id not in away]
    frames: list[Piece] = []
    taken: list[str] = []
    loose_ids = {f.id for f in loose}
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
            # (nor the page's header or footer: a band holding the page number is the page's, not the unit's)
            held += [pid for pid, q in boxes.items() if pid not in mine and pid != f.id and pid not in content
                     and pid not in loose_ids and q.kind == "text" and _centre_in(q, f.bbox)]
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


# ------------------------------------------------------------------ what a cut shows, what it leaves out

def _content(p: Piece) -> bool:
    """A word (letters or digits, not a lone bullet) or a picture that is no plain fill or hidden layer."""
    if p.kind == "text":
        return any(ch.isalnum() for ch in str(p.data.get("text") or ""))
    return p.kind == "image" and not p.data.get("plain") and not p.data.get("hidden")


def _on(p: Piece, f: Piece) -> bool:
    """`p` lies on `f` (its centre inside it, and it is the smaller of the two): a word on its panel."""
    return p is not f and _centre_in(p, f.bbox) and _area(p.bbox) < _area(f.bbox)


def _over(p: Piece, g: Piece) -> bool:
    """`p` is laid over `g`: its centre on it and most of it within it (a shade over a photo)."""
    return p is not g and _centre_in(p, g.bbox) and _area(_inter(p.bbox, g.bbox)) >= 0.5 * _area(p.bbox)


def _union_area(boxes, within) -> float:
    """The area the boxes cover together inside `within` (overlaps counted once)."""
    bs = [b for b in (_inter(b, within) for b in boxes) if b[2] > b[0] and b[3] > b[1]]
    if not bs:
        return 0.0
    xs = sorted({v for b in bs for v in (b[0], b[2])})
    total = 0.0
    for x0, x1 in zip(xs, xs[1:]):
        spans = sorted((b[1], b[3]) for b in bs if b[0] <= x0 and b[2] >= x1)
        cov, lo, hi = 0.0, None, None
        for y0, y1 in spans:
            if hi is None or y0 > hi:
                if hi is not None:
                    cov += hi - lo
                lo, hi = y0, y1
            else:
                hi = max(hi, y1)
        if hi is not None:
            cov += hi - lo
        total += cov * (x1 - x0)
    return total


def split(page: list[Piece], own: list[Piece], clip, content, hidden=(), used=()) -> tuple[list[Piece], list[Piece], tuple]:
    """(shown, removed, clip) for a unit's cut: the page's pieces it shows, those taken out of it, and
    its area grown so that it slices nothing it shows.

    Taken out: every piece of another content block (`content`: their ids) and the page's header,
    footer and heading (`hidden`), shown elsewhere or nowhere; a loose frame or picture holding only
    pieces taken out (another block's panel goes with its words, no empty frame stays); a loose
    picture or frame an earlier cut already shows (`used`), unless the unit's own pieces sit on it. A loose piece (the page's decoration, unclaimed)
    crossing the edge is the backdrop of the unit's own words and pictures or a shape (kept, the cut
    clips it), or a word or picture lying mostly inside (the cut grows to hold it whole), or else is
    taken out whole: a word is never sliced at the edge. A loose shade or frame laid over a piece
    taken out (and over nothing of the unit's) goes with it."""
    mine = {p.id for p in own}
    content, hidden, used = set(content or ()), set(hidden or ()), set(used or ())
    clip = tuple(clip)
    # (a shape of another block that the unit's own words sit on — one group of same-styled boxes
    # behind two halves of a composition — stays as their backdrop; in the SVG only its boxes that
    # hold the unit's own words are kept: shared_dropper)
    words = [q for q in own if q.kind == "text" and _content(q)]
    shared = {p.id: p for p in page if p.id not in mine and p.id in content and p.id not in hidden
              and p.kind == "drawing" and any(_on(q, p) for q in words)}
    gone: dict[str, Piece] = {p.id: p for p in page if p.id not in mine and p.id not in shared
                              and (p.id in content or p.id in hidden)}
    loose = [p for p in page if p.id not in mine and p.id not in gone and p.id not in shared]
    seen = [p for p in page if p.kind in ("text", "image")]
    for _ in range(3):
        grown = clip
        for p in loose:
            if p.id in gone or _area(_inter(p.bbox, clip)) <= 0:
                continue
            backdrop = any(_on(q, p) for q in own if _content(q))
            # (a frame: a shape or a plain picture — a fill, a shade; a photo is never one: it stays
            # the composition's, even when the words laid on it are another block's)
            if (p.kind == "drawing" or (p.kind == "image" and p.data.get("plain"))) and not backdrop:
                held = [q for q in seen if _on(q, p)]
                if held and all(q.id in gone for q in held):
                    gone[p.id] = p          # another block's panel: it goes with its words
                    continue
                # a shade or a frame laid over another block's picture or shape (a gradient over a
                # photo shown elsewhere), over nothing of the unit's: it goes with it
                if any(_over(p, g) for g in gone.values()) and not any(_over(p, q) or _on(q, p) for q in own):
                    gone[p.id] = p
                    continue
            if p.kind in ("image", "drawing") and p.id in used and not backdrop:
                gone[p.id] = p              # (each loose picture or frame shows in one cut only)
                continue
            if _inside(p.bbox, clip, 0.0) or backdrop:
                continue
            if _area(_inter(p.bbox, clip)) >= 0.5 * _area(p.bbox):
                if p.kind != "drawing":
                    grown = _union([grown, p.bbox])     # a word or picture mostly in: held whole
                # (a line or shape mostly in, reaching past the edge, is clipped there)
            else:
                gone[p.id] = p      # mostly out (a neighbour's panel, a word): taken out whole, never sliced
        if grown == clip:
            break
        clip = grown
    shown = list(own) + [p for p in loose if p.id not in gone and _area(_inter(p.bbox, clip)) > 0] \
        + [p for p in shared.values() if _area(_inter(p.bbox, clip)) > 0]
    return shown, list(gone.values()), clip


def removed(page: list[Piece], own: list[Piece], clip, content, hidden=(), used: set | None = None) -> list[Piece]:
    """The pieces taken out of a unit's cut (split); `used` gains the pictures the cut shows."""
    shown, gone, _ = split(page, own, clip, content, hidden, used or ())
    if used is not None:
        used.update(_claimed(shown, own))
    return gone


def _claimed(shown: list[Piece], own: list[Piece]) -> set:
    """What a cut claims, so no later cut shows it again: its pictures, and the loose frames and
    shapes it shows (a unit's own pieces are its own anyway)."""
    mine = {p.id for p in own}
    return {p.id for p in shown if p.kind == "image" or (p.kind == "drawing" and p.id not in mine)}


def _marks(own: list[Piece]) -> list[Piece]:
    """What a unit draws of its own: its words and pictures, and its shapes that hold none of them
    (bars, lines, icons: the graphic itself, not the frame around it)."""
    things = [p for p in own if _content(p)]
    return things + [p for p in own if p.kind == "drawing" and not any(_on(q, p) for q in things)]


def worth_cutting(own: list[Piece], clip, gone: list[Piece], grounds=()) -> bool:
    """A cut is worth showing when it has words or pictures of its own and they (with its own marks)
    cover at least as much of its area as the words and pictures that had to be taken out of it;
    otherwise it is a shell (frames around holes) and the unit's pieces show as they are. (The page's
    ground picture left out of the cut, `grounds`: its ids, is the page's furniture, nothing of the
    cut's area taken out.)"""
    if not clip or not any(_content(p) for p in own):
        return False
    out = [p.bbox for p in gone if _content(p) and _area(_inter(p.bbox, clip)) > 0 and p.id not in grounds]
    return _union_area([p.bbox for p in _marks(own)], clip) >= _union_area(out, clip)


def unreadable(shown: list[Piece], own: set[str] | None = None) -> list[str]:
    """Light words of the unit's own (`own`: its piece ids; all shown words without it) the cut
    shows with nothing drawn behind them: on the web page's light ground they would vanish (white
    text whose coloured box is not in the cut). The page's decoration left in the cut (a running
    header's white label whose band isn't the unit's) is no word of the unit's and stops nothing."""
    backs = [p for p in shown if (p.kind == "image" and not p.data.get("hidden"))
             or (p.kind == "drawing" and str(p.data.get("fill") or "").startswith("#") and _lum(p.data["fill"]) < LIGHT)]
    out = []
    for t in shown:
        col = str(t.data.get("colour") or "")
        if t.kind != "text" or not _content(t) or not col.startswith("#") or _lum(col) < LIGHT:
            continue
        if own is not None and t.id not in own:
            continue
        if not any(_centre_in(t, b.bbox) for b in backs):
            out.append(t.id)
    return out


def _same(a, b, tol: float = 1.0) -> bool:
    return all(abs(u - v) <= tol for u, v in zip(a, b))


def _middle(p: Piece) -> tuple:
    """A removed line's redaction box: a thin band through the middle of its letters, which every
    glyph of the line crosses and no neighbour's glyph reaches (a neighbour's box may overlap the
    line's by a few points; its letters never reach the line's middle)."""
    x0, y0, x1, y1 = p.bbox
    w, h = x1 - x0, y1 - y0
    if h > 1.2 * w and len(str(p.data.get("text") or "")) > 1:
        return (x0 + 0.35 * w, y0 + SHRINK, x0 + 0.65 * w, y1 - SHRINK)
    return (x0 + SHRINK, y0 + 0.35 * h, x1 - SHRINK, y0 + 0.65 * h)


def glyph_dropper(shown: list[Piece], gone: list[Piece], clip):
    """drop_glyph(x, y) for prune_svg: a glyph (by its place on its baseline, in the cut's units)
    belongs to the text line whose box holds it and whose baseline lies nearest; it is left out
    when that line was taken out of the cut. A glyph of no line stays."""
    texts = [(p, p.id in {g.id for g in gone}) for p in list(shown) + list(gone)
             if p.kind == "text" and _area(_inter(p.bbox, clip)) > 0]
    texts = list({p.id: (p, g) for p, g in texts}.values())
    if not any(g for _, g in texts):
        return None

    def drop(x: float, y: float) -> bool:
        x, y = x + clip[0], y + clip[1]
        best, gone_, bd = None, False, None
        for p, g in texts:
            x0, y0, x1, y1 = p.bbox
            if not (x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1):
                continue
            w, h = x1 - x0, y1 - y0
            if h > 1.2 * w and len(str(p.data.get("text") or "")) > 1:
                d = min(abs(x - (x1 - 0.2 * w)), abs(x - (x0 + 0.2 * w)))
            else:
                d = abs(y - (y1 - 0.2 * h))
            if bd is None or d < bd:
                best, gone_, bd = p, g, d
        return best is not None and gone_
    return drop


def _blank_image(doc: pymupdf.Document, xref: int) -> None:
    """The picture `xref` drawn as nothing: its object made an empty form (cheaper than
    Page.delete_image, which rewrites the page's contents for each picture)."""
    for k in ("Filter", "DecodeParms", "SMask", "Mask", "ColorSpace", "Decode", "ImageMask", "Intent"):
        doc.xref_set_key(xref, k, "null")
    doc.xref_set_key(xref, "Subtype", "/Form")
    doc.xref_set_key(xref, "BBox", "[0 0 1 1]")
    doc.update_stream(xref, b" ", compress=False)


def _rgb_pictures(doc: pymupdf.Document) -> None:
    """The one-page copy's CMYK JPEG pictures rewritten in place as RGB JPEGs, decoded as the PDF
    prints them. Their file is copied into the cut's SVG as it is, and a browser reads a CMYK JPEG's
    Adobe marker otherwise than a PDF reader: the photo shows near-black or as a negative (a
    cover's photos clipped into a shape). Same size and mask, so the page draws them as before."""
    for info in doc[0].get_images(full=True):
        x = int(info[0])
        try:
            if "DCTDecode" not in str(info[8]) or doc.xref_get_key(x, "Subtype")[1] != "/Image":
                continue
            pix = pymupdf.Pixmap(doc, x)
            if not pix.colorspace or pix.colorspace.n != 4:
                continue
            if pix.alpha:
                pix = pymupdf.Pixmap(pix, 0)
            rgb = pymupdf.Pixmap(pymupdf.csRGB, pix)
            doc.update_stream(x, rgb.tobytes("jpeg", jpg_quality=JPEG_QUALITY), compress=False)
            for k in ("DecodeParms", "Decode"):
                doc.xref_set_key(x, k, "null")
            doc.xref_set_key(x, "ColorSpace", "/DeviceRGB")
            doc.xref_set_key(x, "Filter", "/DCTDecode")
        except Exception:  # noqa: BLE001 - a picture left as it is: the cut is still made
            log.debug("picture %s not made RGB", x, exc_info=True)


def _shape_rects(shown: list[Piece], gone: list[Piece], clip, pictures: bool = False) -> list[tuple]:
    """[(box, guards)]: the boxes of the removed shapes in the cut (each a little wider than its
    piece), each with the boxes of the shown shapes lying partly among it (a path within one of
    those could be theirs: it stays). With `pictures`, also the boxes of the removed pictures nothing
    shown lies on: what lies within one (a shade or a gradient laid over a photo shown elsewhere)
    goes with it."""
    shown_draws = [p.bbox for p in shown if p.kind == "drawing"]
    things = [p for p in shown if _content(p)]
    out = []
    for p in gone:
        if _area(_inter(p.bbox, clip)) <= 0:
            continue
        r = (p.bbox[0] - 0.5, p.bbox[1] - 0.5, p.bbox[2] + 0.5, p.bbox[3] + 0.5)
        if p.kind == "drawing":
            # (a removed shape drawn with several paths — a legend mark, an arrow in its circle — owns
            # the paths inside its box: a shown shape holding its own box is its ground, not a shape
            # lying among it, though the half point the box is widened by reaches past the ground's edge
            # (a mark set flush with the tiles' ground). A one-path shape owns no other path: what lies
            # inside it on a ground it is flush with may be the ground's, and stays.)
            many = (p.data.get("paths") or 1) > 1
            guards = [g for g in shown_draws if _area(_inter(g, r)) > 0 and not _inside(r, g, 0.0)
                      and not (many and _inside(p.bbox, g, 0.5))]
            out.append((r, [(g[0] - 0.5, g[1] - 0.5, g[2] + 0.5, g[3] + 0.5) for g in guards]))
        elif p.kind == "image" and pictures and _content(p) and not any(_centre_in(q, r) for q in things):
            out.append((r, []))
    return out


def shape_dropper(shown: list[Piece], gone: list[Piece], clip, shared: list[Piece] = (), own_ids=()):
    """drop_shape(box) for prune_svg: a shape lying within a removed shape's box, and within no
    shown shape's box partly among it, is left out (as MuPDF's covered-path redaction would, but
    exactly: that redaction skips paths when several of its boxes overlap)."""
    ox, oy = clip[0], clip[1]
    move = lambda r: (r[0] - ox, r[1] - oy, r[2] - ox, r[3] - oy)  # noqa: E731
    rects = [(move(r), [move(g) for g in guards]) for r, guards in _shape_rects(shown, gone, clip, pictures=True)]
    # (a single box of a shown group of shapes that holds only removed words — another block's tile
    # in a group of same-styled tiles — is that block's panel: it goes with its words, no empty shell)
    removed_words = [((p.bbox[0] + p.bbox[2]) / 2 - ox, (p.bbox[1] + p.bbox[3]) / 2 - oy, _area(p.bbox))
                     for p in gone if p.kind == "text" and _content(p) and _area(_inter(p.bbox, clip)) > 0]
    shown_things = [((p.bbox[0] + p.bbox[2]) / 2 - ox, (p.bbox[1] + p.bbox[3]) / 2 - oy, _area(p.bbox))
                    for p in shown if p.kind in ("text", "image") or p.kind == "drawing"]
    # (another block's shape kept as the backdrop of the unit's words: only its boxes holding one of
    # the unit's own words stay; its other boxes are that block's, shown with it)
    own_words = [((p.bbox[0] + p.bbox[2]) / 2 - ox, (p.bbox[1] + p.bbox[3]) / 2 - oy, _area(p.bbox))
                 for p in shown if p.kind == "text" and p.id in set(own_ids)]
    own_shapes = [move(p.bbox) for p in shown if p.kind == "drawing" and p.id in set(own_ids)]
    keep_only = [move((p.bbox[0] - 0.5, p.bbox[1] - 0.5, p.bbox[2] + 0.5, p.bbox[3] + 0.5)) for p in shared]
    # (a path whose box is a removed shape's own box, and no shown shape's, is that shape: it goes,
    # whatever shown shape lies around it — a footer band on the slide's ground)
    gone_shapes = [move(p.bbox) for p in gone if p.kind == "drawing" and _area(_inter(p.bbox, clip)) > 0]
    shown_shapes = [move(p.bbox) for p in shown if p.kind == "drawing"]
    if not rects and not removed_words and not keep_only:
        return None

    def holds(b, pts) -> bool:
        a = _area(b)
        return any(b[0] <= x <= b[2] and b[1] <= y <= b[3] and ar < a for x, y, ar in pts)

    def drop(b, tag: str = "path") -> bool:
        if tag == "path" and any(_same(b, g, SAME_SHAPE) for g in gone_shapes) and not any(_same(b, s, SAME_SHAPE) for s in shown_shapes):
            return True
        if any(_inside(b, r, 0.0) and not any(_inside(b, g, 0.0) for g in guards) for r, guards in rects):
            return True
        if tag != "image" and any(_inside(b, r, 0.0) for r in keep_only) and not holds(b, own_words) \
                and not any(_inside(b, g, 0.5) for g in own_shapes):
            return True
        # (a picture is never such a panel: a photo stays, whoever's words lie on it)
        return tag != "image" and bool(removed_words) and holds(b, removed_words) and not holds(b, shown_things)
    return drop


def cleaned_page(src: pymupdf.Document, pno: int, clip, shown: list[Piece], gone: list[Piece], *,
                 text_as_path: bool = True, words: bool = True, page_pieces: list[Piece] | None = None) -> pymupdf.Document:
    """A one-page copy of page `pno` (1-based) holding what the cut shows: the removed pieces lying
    in `clip` taken out — their pictures by their own file (never a picture under or over them);
    their shapes where nothing shown lies among them; their words (`words`) by a band through their
    middle, or, as outlines, left for prune_svg to take out letter by letter. What lies outside the
    cut is left out of its SVG (prune_svg); words kept as text there go here."""
    tmp = pymupdf.open()
    tmp.insert_pdf(src, from_page=pno - 1, to_page=pno - 1)
    page = tmp[0]
    pr = tuple(page.rect)
    near = [p for p in gone if _area(_inter(p.bbox, clip)) > 0]
    # the removed pictures in the cut, each by its own file (so a picture over or under a shown one
    # stays whole); pictures wholly outside the cut are left out of its SVG (prune_svg)
    shown_x = {int(p.data.get("xref") or 0) for p in shown if p.kind == "image"}
    gone_imgs = [p for p in near if p.kind == "image"]
    if page_pieces:
        # (pictures wholly outside the cut, by their own file where no picture in the cut is that file:
        # they'd only be encoded into the SVG to be left out of it)
        inside_x = {int(p.data.get("xref") or 0) for p in page_pieces if p.kind == "image" and _area(_inter(p.bbox, clip)) > 0}
        far = [p for p in page_pieces if p.kind == "image" and _area(_inter(p.bbox, clip)) <= 0
               and int(p.data.get("xref") or 0) not in inside_x | shown_x]
        gone_imgs = gone_imgs + far
    if gone_imgs:
        # (the copy's pictures are the page's, under the same resource names)
        names = {int(i[0]): (i[7], i[2], i[3]) for i in src[pno - 1].get_images(full=True)}
        mine: dict[tuple, list[int]] = {}
        for i in page.get_images(full=True):
            mine.setdefault((i[7], i[2], i[3]), []).append(int(i[0]))
        inline = []
        blanked = set()
        for p in gone_imgs:
            x = int(p.data.get("xref") or 0)
            there = mine.get(names.get(x, ()), [])
            if x and x not in shown_x and len(there) == 1 and there[0] not in blanked:
                _blank_image(tmp, there[0])
                blanked.add(there[0])
            elif not x and _area(_inter(p.bbox, clip)) > 0:
                inline.append(p.bbox)
        shown_boxes = [p.bbox for p in shown if p.kind == "image"]
        _redact(page, [b for b in inline if not any(_area(_inter(b, s)) > 0 for s in shown_boxes)], images=True)
    if not text_as_path:
        # (words kept as text: those outside the cut go, and shapes a band outside covers whole)
        bands = [b for b in ((pr[0], pr[1], pr[2], clip[1]), (pr[0], clip[3], pr[2], pr[3]),
                             (pr[0], clip[1], clip[0], clip[3]), (clip[2], clip[1], pr[2], clip[3])) if _area(b) > 0]
        for r in bands:
            page.add_redact_annot(pymupdf.Rect(r), fill=False, cross_out=False)
        if bands:
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                                  text=pymupdf.PDF_REDACT_TEXT_REMOVE)
    _rgb_pictures(tmp)
    # the removed words (or, `words=False`, left for prune_svg to take out letter by letter)
    if words:
        _redact(page, [_middle(p) for p in near if p.kind == "text" and p.bbox[2] - p.bbox[0] > 2 * SHRINK
                       and p.bbox[3] - p.bbox[1] > 2 * SHRINK], text=True)
    # the removed shapes (as outlines: left out of the SVG by prune_svg instead, exactly), where no
    # shown shape lies partly among them; one box at a time where boxes overlap (MuPDF skips a
    # covered path when several overlapping boxes are applied together)
    if words:
        rects = [r for r, guards in _shape_rects(shown, near, clip) if not guards]
        free = [r for r in rects if not any(q is not r and _area(_inter(q, r)) > 0 for q in rects)]
        _redact(page, free, graphics=True)
        for r in rects:
            if not any(r is f for f in free):
                _redact(page, [r], graphics=True)
    return tmp


# ------------------------------------------------------------------ the SVG, made fit for a web page

_ID = re.compile(r'\bid="([^"]+)"')
_REFS = re.compile(r'(\bid="|url\(#|href="#)([^")]+)([")])')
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


_CLIP_DEF = re.compile(r"<(clipPath|mask|defs|pattern)\b.*?</\1>", re.S)


def drop_ground(svg: str, w: float, h: float) -> str:
    """Leave out the page's light ground (a light rectangle filling the whole cut), and with it what
    the PDF paints under it there (a dark band the ground covers: hidden on the page, it would show
    once the ground is gone)."""
    cut = (0, 0, w, h)

    def ground(tag: str) -> tuple | None:
        fill = (_ATTR("fill").search(tag) or [None, ""])[1]
        if not fill.startswith("#") or _lum(fill) < LIGHT or _tinted(fill):
            return None
        box = _path_box(tag)
        return box if box and _area(_inter(box, cut)) >= BACKGROUND_SHARE * w * h else None

    defs = [(m.start(), m.end()) for m in _CLIP_DEF.finditer(svg)]
    grounds = []
    for m in _PATH.finditer(svg):
        box = ground(m.group(0))
        if box:
            op = _ATTR("fill-opacity").search(m.group(0)) or _ATTR("opacity").search(m.group(0))
            grounds.append((m.start(), _inter(box, cut), not op or float((_NUMS.findall(op.group(1)) or ["1"])[0]) >= 1))

    def keep(m) -> str:
        tag = m.group(0)
        if ground(tag):
            return ""
        # (a shape painted before an opaque ground and lying within it, in the cut: unseen in the PDF)
        if any(a <= m.start() < b for a, b in defs) or not re.search(r'\b(fill|stroke)="#', tag):
            return tag
        box = _path_box(tag)
        if box and _area(_inter(box, cut)) > 0 and any(
                opaque and m.start() < at and _inside(_inter(box, cut), g, 0.5) for at, g, opaque in grounds):
            return ""
        return tag
    return _PATH.sub(keep, svg)


# ------------------------------------------------------------------ the SVG carries only what the cut shows

_SVG = "http://www.w3.org/2000/svg"
_XLINK = "http://www.w3.org/1999/xlink"
_HREF = f"{{{_XLINK}}}href"
_NUM_TOK = re.compile(r"[A-Za-z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_REF = re.compile(r"url\(#([^)]+)\)")


_DECIMALS = {k: re.compile(rf"(\.\d{{{k}}})\d+") for k in (2, 3, 4)}


def _round_d(d: str, places: int) -> str:
    """A path's data, or a transform, with every number cut to `places` decimals (a cut, not a
    rounding: at most a hundredth of a point off, never seen, and fast on thousands of paths)."""
    return _DECIMALS[places].sub(r"\1", d)


def _matrix(t: str | None) -> tuple:
    """An SVG transform (matrix/translate/scale, as MuPDF writes them) as (a, b, c, d, e, f)."""
    m = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for name, args in re.findall(r"(\w+)\(([^)]*)\)", t or ""):
        v = [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", args)]
        if name == "matrix" and len(v) == 6:
            n = tuple(v)
        elif name == "translate" and v:
            n = (1.0, 0.0, 0.0, 1.0, v[0], v[1] if len(v) > 1 else 0.0)
        elif name == "scale" and v:
            n = (v[0], 0.0, 0.0, v[1] if len(v) > 1 else v[0], 0.0, 0.0)
        else:
            continue
        m = _mul(m, n)
    return m


def _mul(m: tuple, n: tuple) -> tuple:
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + c * b2, b * a2 + d * b2, a * c2 + c * d2, b * c2 + d * d2, a * e2 + c * f2 + e, b * e2 + d * f2 + f)


_ABS_PAIRS = re.compile(r"^[\sMLCZ0-9.eE,+-]*$")
_FLOAT = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def _d_box(d: str) -> tuple | None:
    """The box of a path's points (its curves' control points included: never smaller than it)."""
    if _ABS_PAIRS.match(d):
        # (MuPDF's usual path: absolute moves, lines and curves, every number in an x, y pair)
        v = [float(n) for n in _FLOAT.findall(d)]
        if len(v) >= 2 and len(v) % 2 == 0:
            xs, ys = v[0::2], v[1::2]
            return (min(xs), min(ys), max(xs), max(ys))
    xs: list[float] = []
    ys: list[float] = []
    cur = [0.0, 0.0]
    start = [0.0, 0.0]
    seg_len = {"M": 2, "L": 2, "T": 2, "C": 6, "S": 4, "Q": 4}

    def run(cmd: str, vals: list[float]) -> None:
        rel, c = cmd.islower(), cmd.upper()
        if c == "Z":
            cur[0], cur[1] = start
        elif c == "H":
            for v in vals:
                cur[0] = cur[0] + v if rel else v
                xs.append(cur[0]); ys.append(cur[1])
        elif c == "V":
            for v in vals:
                cur[1] = cur[1] + v if rel else v
                xs.append(cur[0]); ys.append(cur[1])
        elif c == "A":
            for i in range(0, len(vals) - 6, 7):
                x, y = vals[i + 5], vals[i + 6]
                cur[0], cur[1] = (cur[0] + x, cur[1] + y) if rel else (x, y)
                r = max(abs(vals[i]), abs(vals[i + 1]))
                xs.extend((cur[0] - r, cur[0] + r)); ys.extend((cur[1] - r, cur[1] + r))
        elif c in seg_len:
            n = seg_len[c]
            for i in range(0, len(vals) - n + 1, n):
                sx, sy = cur
                x = y = 0.0
                for j in range(i, i + n, 2):
                    x, y = vals[j], vals[j + 1]
                    if rel:
                        x, y = sx + x, sy + y
                    xs.append(x); ys.append(y)
                cur[0], cur[1] = x, y
                if c == "M" and i == 0:
                    start[0], start[1] = x, y
    cmd, vals = None, []
    for tok in _NUM_TOK.findall(d):
        if tok.isalpha():
            if cmd:
                run(cmd, vals)
            cmd, vals = tok, []
        else:
            vals.append(float(tok))
    if cmd:
        run(cmd, vals)
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _apply(m: tuple, box: tuple) -> tuple:
    a, b, c, d, e, f = m
    pts = [(a * x + c * y + e, b * x + d * y + f) for x in (box[0], box[2]) for y in (box[1], box[3])]
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


def prune_svg(svg: str, w: float, h: float, drop_glyph=None, drop_shape=None, label_image=None) -> str:
    """The cut's SVG (as MuPDF writes it) holding only what the cut shows: every shape, glyph and
    picture lying wholly outside its area left out, then every definition nothing uses any more
    (the glyphs, clips and masks of what was left out); its coordinates rounded to a hundredth of a
    point (a glyph's to a thousandth of its em), far below what the eye can see. A glyph's
    `data-text` copy of its letter goes too: the cut's words are its text layer. `drop_glyph(x, y)`:
    whether the glyph set at (x, y) on its baseline (in the SVG's units) is left out — a letter of
    a line taken out of the cut, found letter by letter, so no neighbour loses one. `drop_shape(box)`:
    whether a shape with that box (in the SVG's units) is left out — a shape of a block taken out.
    `label_image(box)`: the words naming a picture with that box (its alt text), set on it as its
    <title> and aria-label, so a photo shown in a cut is named like any picture of the page."""
    import xml.etree.ElementTree as ET

    ET.register_namespace("", _SVG)
    ET.register_namespace("xlink", _XLINK)
    ET.register_namespace("inkscape", "http://www.inkscape.org/namespaces/inkscape")
    try:
        root = ET.fromstring(svg)
    except ET.ParseError:
        return svg
    view = (-1.0, -1.0, w + 1.0, h + 1.0)
    defs = [el for el in root if el.tag == f"{{{_SVG}}}defs"]
    glyph_box: dict[str, tuple | None] = {}
    by_id: dict[str, ET.Element] = {}
    for dd in defs:
        for el in dd.iter():
            i = el.get("id")
            if i:
                by_id[i] = el

    def box_of_ref(ref: str):
        """The box of a defined glyph (path); () for one that draws nothing (a space); None: unknown."""
        if ref not in glyph_box:
            el = by_id.get(ref)
            b = None
            if el is not None and el.tag == f"{{{_SVG}}}path":
                b = _d_box(el.get("d") or "") or ()
                if b and el.get("transform"):
                    b = _apply(_matrix(el.get("transform")), b)
            glyph_box[ref] = b
        return glyph_box[ref]

    def visit(el, ctm) -> bool:
        tag = el.tag.split("}")[-1]
        m = _mul(ctm, _matrix(el.get("transform"))) if el.get("transform") else ctm
        if tag in ("g", "a", "switch"):
            kids = list(el)
            for k in kids:
                if not visit(k, m):
                    el.remove(k)
            return len(el) > 0
        b = None
        if tag == "path":
            b = _d_box(el.get("d") or "")
            if b is None:
                return False
        elif tag == "use":
            ref = (el.get(_HREF) or el.get("href") or "").lstrip("#")
            b = box_of_ref(ref)
            if b is None:
                return True
            if not b:
                return False            # (a glyph that draws nothing: a space)
            x, y = float(el.get("x") or 0), float(el.get("y") or 0)
            if drop_glyph is not None:
                a_, b_, c_, d_, e_, f_ = m
                if drop_glyph(a_ * x + c_ * y + e_, b_ * x + d_ * y + f_):
                    return False
            b = (b[0] + x, b[1] + y, b[2] + x, b[3] + y)
        elif tag == "image":
            x, y = float(el.get("x") or 0), float(el.get("y") or 0)
            b = (x, y, x + float(el.get("width") or 0), y + float(el.get("height") or 0))
        elif tag in ("rect",):
            x, y = float(el.get("x") or 0), float(el.get("y") or 0)
            b = (x, y, x + float(el.get("width") or 0), y + float(el.get("height") or 0))
        else:
            return True
        bb = _apply(m, b)
        if drop_shape is not None and tag in ("path", "rect", "image") and drop_shape(bb, tag):
            return False
        inside = bb[2] >= view[0] and bb[0] <= view[2] and bb[3] >= view[1] and bb[1] <= view[3]
        if inside and tag == "image" and label_image is not None:
            name = label_image(bb)
            if name:
                el.set("role", "img")
                el.set("aria-label", name)
                t = ET.SubElement(el, f"{{{_SVG}}}title")
                t.text = name
        return inside

    for el in list(root):
        if el.tag == f"{{{_SVG}}}defs":
            continue
        if not visit(el, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)):
            root.remove(el)

    # the definitions still in use (a mask may use a picture, a clip another clip)
    def refs(el) -> set:
        out = set()
        for e in el.iter():
            for k, v in e.attrib.items():
                if k in (_HREF, "href") and v.startswith("#"):
                    out.add(v[1:])
                elif "url(#" in v:
                    out.update(_REF.findall(v))
        return out
    need = set()
    todo = set()
    for el in root:
        if el.tag != f"{{{_SVG}}}defs":
            todo |= refs(el)
    while todo:
        i = todo.pop()
        if i in need:
            continue
        need.add(i)
        if i in by_id:
            todo |= refs(by_id[i]) - need
    for dd in defs:
        for el in list(dd):
            i = el.get("id")
            if i and i not in need and not any(e.get("id") in need for e in el.iter() if e is not el):
                dd.remove(el)

    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if "data-text" in el.attrib:
            del el.attrib["data-text"]
        d = el.get("d")
        if d:
            el.set("d", _round_d(d, 3 if str(el.get("id") or "").startswith("font_") else 2))
        t = el.get("transform")
        if t:
            el.set("transform", _round_d(t, 4))
        if tag == "image":
            for k in (_HREF, "href"):
                v = el.get(k)
                if v and v.startswith("data:"):
                    el.set(k, re.sub(r"\s+", "", v))
    return ET.tostring(root, encoding="unicode")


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
            clip=None, figures=None, axis_ref: str | None = None) -> tuple[str, dict]:
    """The cut's SVG for an inline place in a page: its ids made unique to it, as wide as its
    column (never more than MAX_SCALE times its printed size), role="img" with a title and
    description, its pictures as files of their own. Returns (svg, {bundle path: bytes})."""
    files: dict[str, bytes] = {}
    svg = re.sub(r"<\?xml[^>]*\?>\s*", "", svg)
    ids = set(_ID.findall(svg))
    svg = _REFS.sub(lambda m: m.group(1) + (f"{uid}-{m.group(2)}" if m.group(2) in ids else m.group(2)) + m.group(3), svg)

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
    axis_id = f" {axis_ref}" if axis_ref else ""
    tag2 = tag2[:-1] + (f' class="v2-cut" width="100%" style="max-width:{round(w * MAX_SCALE)}px" role="img" '
                        f'aria-labelledby="{uid}-t{axis_id} {uid}-d" focusable="false">')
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
    printed = {p.id: tuple(p.bbox) for p in texts}       # (figures are found in a piece's own box)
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
        own_box = printed.get(p.id, p.bbox)
        inside = sorted([f for f in figures if _inside(f[2], own_box, 1.5)], key=lambda f: (f[2][1], f[2][0]) if upright else (f[2][0], f[2][1]))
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


SLICE_INK = 0.9          # a side strip of a cut this share of whose pixels are a panel's own colour shows only that panel
SLICE_NEAR = 60          # (a pixel within this summed RGB distance, of 765, of the panel's colour is its colour)


def _off_the_ground(clip, page_pieces: list[Piece], own_ids: set) -> tuple:
    """The cut kept to the page's light ground it sits on: where a light filled shape that is none of
    the unit's covers most of the cut (BACKGROUND_SHARE) and its edge runs inside the cut, the strip
    past that edge — the bottom of a header band, the corner of a side panel's diagonal — holds no
    centre of any word, picture or shape of the unit's, so it is left out (with the ground dropped,
    what the page paints under it there would otherwise show)."""
    x0, y0, x1, y1 = clip
    a = _area(clip)
    if a <= 0:
        return clip
    mine = [p for p in page_pieces if p.id in own_ids and _area(p.bbox) < GROUND_SHARE * a * 4]
    out = [x0, y0, x1, y1]
    for g in page_pieces:
        fill = str(g.data.get("fill") or "")
        if g.kind != "drawing" or g.id in own_ids or not fill.startswith("#") or _lum(fill) < LIGHT \
                or _area(_inter(g.bbox, clip)) < BACKGROUND_SHARE * a:
            continue
        b = g.bbox
        for side, edge, strip in ((1, b[1], (x0, y0, x1, b[1])), (3, b[3], (x0, b[3], x1, y1)),
                                  (0, b[0], (x0, y0, b[0], y1)), (2, b[2], (b[2], y0, x1, y1))):
            inside = (y0 < edge < y1) if side in (1, 3) else (x0 < edge < x1)
            if inside and not any(_centre_in(p, strip) for p in mine):
                out[side] = max(out[side], edge) if side in (0, 1) else min(out[side], edge)
    return tuple(out)


def trim_slices(src: pymupdf.Document, pno: int, clip, shown: list[Piece], gone: list[Piece], own_ids: set,
                page_pieces: list[Piece]) -> tuple:
    """The cut with a slice of a neighbouring panel along its edge left out: a dark filled shape that
    is none of the unit's, running the cut's whole side and reaching less than half way into it, whose
    strip inside the cut — once the other blocks' pieces are taken out — shows that panel's colour
    alone (SLICE_INK of its pixels: what of the unit's lies there is painted under it, unseen). A
    strip holding the unit's words or pictures shows them and stays."""
    if src[pno - 1].rotation:
        return clip
    x0, y0, x1, y1 = clip
    strips = []
    for f in page_pieces:
        fill = str(f.data.get("fill") or "")
        if f.kind != "drawing" or f.id in own_ids or not fill.startswith("#") or _lum(fill) >= LIGHT:
            continue
        a = f.bbox
        across = a[1] <= y0 + INSIDE and a[3] >= y1 - INSIDE
        down = a[0] <= x0 + INSIDE and a[2] >= x1 - INSIDE
        if across and a[0] <= x0 + INSIDE and x0 + 1 < a[2] < (x0 + x1) / 2:
            strips.append(((x0, y0, a[2], y1), fill, 0, a[2]))
        if across and a[2] >= x1 - INSIDE and (x0 + x1) / 2 < a[0] < x1 - 1:
            strips.append(((a[0], y0, x1, y1), fill, 2, a[0]))
        if down and a[1] <= y0 + INSIDE and y0 + 1 < a[3] < (y0 + y1) / 2:
            strips.append(((x0, y0, x1, a[3]), fill, 1, a[3]))
        if down and a[3] >= y1 - INSIDE and (y0 + y1) / 2 < a[1] < y1 - 1:
            strips.append(((x0, a[1], x1, y1), fill, 3, a[1]))
    # (a strip holding a word of the unit's own shows it: it stays)
    words = [p for p in page_pieces if p.id in own_ids and p.kind == "text" and _content(p)]
    strips = [s for s in strips if not any(_centre_in(w, s[0]) for w in words)]
    clip = _off_the_ground(clip, page_pieces, own_ids)
    x0, y0, x1, y1 = clip
    strips = [s for s in strips if _area(_inter(s[0], clip)) > 0]
    if not strips:
        return clip
    tmp = cleaned_page(src, pno, clip, shown, gone, text_as_path=True, words=True, page_pieces=page_pieces)
    try:
        out = list(clip)
        for box, fill, side, edge in strips:
            pix = tmp[0].get_pixmap(clip=pymupdf.Rect(box), alpha=False, colorspace=pymupdf.csRGB)
            h_ = fill.lstrip("#")
            rgb = [int(h_[i:i + 2], 16) for i in (0, 2, 4)]
            n, sm, total, hit = pix.n, pix.samples, pix.width * pix.height, 0
            for k in range(0, len(sm) - n + 1, n):
                if abs(sm[k] - rgb[0]) + abs(sm[k + 1] - rgb[1]) + abs(sm[k + 2] - rgb[2]) <= SLICE_NEAR:
                    hit += 1
            if total and hit >= SLICE_INK * total:
                out[side] = edge
    finally:
        tmp.close()
    return tuple(out)


def _vector(tmp: pymupdf.Document, clip, w: float, h: float, text_as_path: bool, drop_glyph=None, drop_shape=None,
            label_image=None) -> str:
    page = tmp[0]
    svg = None
    if not page.rotation and tuple(page.mediabox)[:2] == (0.0, 0.0) and _same(tuple(page.cropbox), tuple(page.mediabox), 0.01):
        # (the page copy's own area set to the cut: its SVG, in the cut's units, straight from it)
        try:
            page.set_cropbox(pymupdf.Rect(clip))
            svg = page.get_svg_image(text_as_path=1 if text_as_path else 0)
        except Exception:  # noqa: BLE001
            svg = None
    if svg is None:
        out = pymupdf.open()
        op = out.new_page(width=w, height=h)
        op.show_pdf_page(op.rect, tmp, 0, clip=pymupdf.Rect(clip))
        svg = op.get_svg_image(text_as_path=1 if text_as_path else 0)
        out.close()
    return prune_svg(svg, w, h, drop_glyph, drop_shape, label_image)


def _picture(tmp: pymupdf.Document, clip, w: float, h: float) -> str:
    """The cut's area drawn as a picture (vector art too heavy to inline), as an SVG holding it."""
    pix = tmp[0].get_pixmap(clip=pymupdf.Rect(clip), matrix=pymupdf.Matrix(PICTURE_ZOOM, PICTURE_ZOOM), alpha=False)
    data, kind = pix.tobytes("png"), "png"
    try:
        jpg = pix.tobytes("jpg", jpg_quality=90)
        if 3 * len(jpg) < len(data):          # (a photograph-like area: the same look at a third of the weight)
            data, kind = jpg, "jpeg"
    except Exception:  # noqa: BLE001
        pass
    b64 = base64.b64encode(data).decode()
    return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" '
            f'width="{w:.2f}" height="{h:.2f}" viewBox="0 0 {w:.2f} {h:.2f}"><image x="0" y="0" width="{w:.2f}" '
            f'height="{h:.2f}" preserveAspectRatio="none" xlink:href="data:image/{kind};base64,{b64}"/></svg>')


def mark_ink(svg: str | None) -> tuple | None:
    """Visible RGBA pixels of the vector paths alone, at up to eight samples per PDF point."""
    if not svg:
        return None
    with pymupdf.open(stream=svg.encode(), filetype="svg") as drawing:
        page = drawing[0]
        zoom = min(8, 96 / max(page.rect.width, page.rect.height, 1))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=True)
        return (pix.width, pix.height, pix.samples) if any(pix.samples_mv[3::4]) else None


def mark_svg(src: pymupdf.Document, pno: int, mark: Piece, uid: str, height_em: float) -> str | None:
    """A small mark printed among words (a legend's arrow in its circle, a target's rings) cut as
    printed, for a place in their line: page `pno` (1-based) clipped to the mark's box, only the
    paths lying within that box (the mark's own, SAME_SHAPE of slack) kept — no word, picture or
    other shape, not the ground it is printed on — as an inline SVG `height_em` of the line's type
    size tall. Decorative beside its words (aria-hidden): the words say what it stands for. None:
    nothing of the mark's own drawn there."""
    b = mark.bbox
    clip = (b[0] - SAME_SHAPE, b[1] - SAME_SHAPE, b[2] + SAME_SHAPE, b[3] + SAME_SHAPE)
    w, h = clip[2] - clip[0], clip[3] - clip[1]
    if w <= 0 or h <= 0:
        return None
    own = (0.0, 0.0, w, h)
    tmp = pymupdf.open()
    tmp.insert_pdf(src, from_page=pno - 1, to_page=pno - 1)
    try:
        svg = _vector(tmp, clip, w, h, True, drop_glyph=lambda x, y: True,
                      drop_shape=lambda box, tag="path": tag != "path" or not _inside(box, own, 0.0))
    finally:
        tmp.close()
    svg = re.sub(r"<\?xml[^>]*\?>\s*", "", svg)
    if not _PATH.search(svg):
        return None
    ids = set(_ID.findall(svg))
    svg = _REFS.sub(lambda m: m.group(1) + (f"{uid}-{m.group(2)}" if m.group(2) in ids else m.group(2)) + m.group(3), svg)
    head = re.match(r"<svg\b[^>]*>", svg)
    if not head:
        return None
    tag = re.sub(r'\s(width|height)="[^"]*"', "", head.group(0))
    tag = tag[:-1] + (f' class="v2-mark" style="height:{height_em:.2f}em;width:{height_em * w / h:.2f}em" '
                      f'aria-hidden="true" focusable="false">')
    return tag + svg[head.end():]


def cut(src: pymupdf.Document, pno: int, own: list[Piece], others: list[Piece], *, uid: str, title: str, desc: str,
        text_as_path: bool = True, pictures_at: str = "cuts/", figures: list | None = None,
        page: list[Piece] | None = None, content=None, hidden=None, used: set | None = None,
        alts: dict[str, str] | None = None, grounds=(), axis_ref: str | None = None, whole: bool = False) -> Cut | None:
    """The block cut from its own page (see the module's docstring), or None: nothing to cut, or the
    cut would be a shell or show a light word on nothing — then the unit's pieces show as they are.

    `others`: the pieces to take out of it. Better, with the page's pieces (`page`) and the ids of
    the other blocks' pieces (`content`) and of the page's header, footer and heading (`hidden`),
    the cut works out what it shows itself (split; `others` is then not needed): it grows so it
    slices nothing it shows, takes out the frames left empty, and `Cut.shown` lists every piece it
    shows; `used` (the pictures and loose frames earlier cuts show) gains those this one shows.
    `alts`: {picture piece id: its alt text} for the pictures shown in the cut (a photo of a collage
    taken into it), each named in the SVG by its own words. `whole`: the page prints the block's one
    picture unlike its file (a composition, site_v2.composed_pictures): the area is cut as printed,
    never handed back as the bare file."""
    page_rect = tuple(src[pno - 1].rect)
    if page is not None:
        away = {p.id for p in marks_elsewhere(own, page, set(content) if content is not None else {p.id for p in others})}
        own = [p for p in own if p.id not in away]
    clip = area_of(own, page_rect)
    if not clip or _area(clip) <= 0:
        return None
    pic = None if whole else picture_of(own, clip)
    if pic is not None and pic.data.get("file"):
        return Cut("picture", file=pic.data["file"], width=pic.bbox[2] - pic.bbox[0], height=pic.bbox[3] - pic.bbox[1],
                   clip=tuple(pic.bbox), shown={pic.id})
    if page is not None:
        ids = set(content) if content is not None else {p.id for p in others}
        shown, gone, clip = split(page, own, clip, ids, hidden or (), used or ())
        ids_all = ids
    else:
        shown, gone = list(own), list(others)
        ids_all = set()
    clip = (max(page_rect[0], clip[0]), max(page_rect[1], clip[1]), min(page_rect[2], clip[2]), min(page_rect[3], clip[3]))
    if page is not None:
        clip = trim_slices(src, pno, clip, shown, gone, {p.id for p in own}, page)
    if not worth_cutting(own, clip, gone, grounds) or unreadable(shown, {p.id for p in own}):
        return None
    w, h = clip[2] - clip[0], clip[3] - clip[1]
    # (as outlines, the removed lines' letters are left out of the SVG one by one; as text, or drawn
    # as a picture, they are taken off the page copy first)
    tmp = cleaned_page(src, pno, clip, shown, gone, text_as_path=text_as_path, words=not text_as_path, page_pieces=page)
    try:
        drop = glyph_dropper(shown, gone, clip) if text_as_path else None
        named = [((p.bbox[0] - clip[0], p.bbox[1] - clip[1], p.bbox[2] - clip[0], p.bbox[3] - clip[1]), alts[p.id])
                 for p in shown if p.kind == "image" and alts and alts.get(p.id)]
        label = (lambda b: next((a for r, a in named if _same(b, r, 1.5)), None)) if named else None
        svg, files = web_svg(_vector(tmp, clip, w, h, text_as_path, drop, shape_dropper(shown, gone, clip, [p for p in shown if p.kind == "drawing" and p.id in ids_all], {p.id for p in own}), label),
                             uid, w, h, title, desc, pictures_at, clip=clip, figures=None if text_as_path else figures, axis_ref=axis_ref)
        drawn = "vector"
    finally:
        tmp.close()
    if len(svg) > VECTOR_BUDGET:
        # (vector art too heavy for a web page: the same area as a picture, under the same text layer)
        tmp = cleaned_page(src, pno, clip, shown, gone, text_as_path=text_as_path, words=True, page_pieces=page)
        try:
            svg, files = web_svg(_picture(tmp, clip, w, h), uid, w, h, title, desc, pictures_at, axis_ref=axis_ref)
        finally:
            tmp.close()
        files.pop("__missed__", None)
        drawn, text_as_path = "picture", True
    missed = files.pop("__missed__", 0)
    if text_as_path:
        # the lettering is the PDF's own outlines; its words, a transparent text layer over them
        layer, missed = text_layer([p for p in shown if p.kind == "text" and _area(_inter(p.bbox, clip)) > 0], clip, figures or [])
        svg = svg[: svg.rindex("</svg>")] + layer + "</svg>"
    if used is not None:
        used.update(_claimed(shown, own))
    return Cut("svg", svg=svg, width=w, height=h, files=files, clip=tuple(clip), missed=missed,
               shown={p.id for p in shown}, drawn=drawn)

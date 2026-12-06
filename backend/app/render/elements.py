"""A design-led PDF page as web elements: its text blocks (with size, weight and colour)
and its pictures, each with an ID. An AI model may arrange these IDs into web sections
(app/render/ai_layout.py) — it never sees anything it could type back into the page.

Text reaches HTML through the same rule as everywhere else: a number only as a verified
figure (pages.page_pieces). A text block holding a number that isn't a verified figure is
shown as a crop of the printed page instead, so nothing unverified becomes text.
"""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field

import numpy as np
import pymupdf

from app.extraction import layout
from app.extraction import pdf as pdf_mod
from app.extraction.pdf import (MIN_VISIBLE_PT, PAGE_SIZED, declared_styles, direction_mark, lead_list_mark,
                               list_mark, unseen_span)
from app.render import pages as pages_mod

# Pictures smaller than this share of the page are decoration (bullets, dots, rules). A brand
# logo or one product pack is ~0.3–0.6% of an A4 page, so the floor sits well below that;
# specks are dropped before merging, so a row of packs merges into one picture.
MIN_PICTURE_SHARE = 0.002
SPECK_SHARE = 0.0005
# An image or drawing repeated in the same margin band on several pages is page furniture (a
# running "Report and Accounts" banner, a logo strip), not content: it isn't shown on the web page.
FURNITURE_BAND = 0.14          # top/bottom share of the page height
FURNITURE_MIN_PAGES = 3
# A panel laid over a page-sized photo covers it when it runs its whole height or width to within
# this share of the page (a panel set a few points in from an edge, or bled past it).
EDGE_SPAN = 0.02
# A slide framed by thin strips drawn along its edges (a border as four images): each strip lies
# on an edge, runs along at least FRAME_SPAN of it and is at most FRAME_THIN of the page across
# (a border is a few points wide). It is the frame, not a picture: kept, it would join every
# picture inside it into one page-sized picture (_merge).
FRAME_SPAN = 0.8
FRAME_THIN = 0.05
COLUMN_GAP_EM = 3.0            # a gap this wide (in font sizes) between spans = separate columns
_DIGIT = re.compile(r"\d")


@dataclass
class Element:
    id: str
    kind: str                       # "text" | "picture"
    bbox: tuple[float, float, float, float]
    text: str = ""                  # plain text (for the AI's eyes and for fallbacks)
    html: str = ""                  # safe inline HTML (figures as <data data-fig>)
    size: float = 0.0               # dominant font size, points
    bold: bool = False
    color: str = "#000000"
    safe: bool = True               # False: show as a crop of the printed page
    lines: int = 1
    meta: dict = field(default_factory=dict)


def is_bullet(e: "Element") -> bool:
    """A bullet point: typed ("• ...") or drawn as a small shape before the text."""
    return e.kind == "text" and (bool(e.meta.get("bullet")) or bool(lead_list_mark(e.text)))


SHORT_TEXT = 3                  # characters: a value or mark this short is no line of words


def blk_text(blk: dict) -> str:
    """A text block's words, its lines joined (rawdict spans given their text: _with_text)."""
    return " ".join(" ".join(s.get("text") or "".join(c["c"] for c in s.get("chars", ())) for s in ln["spans"]).strip()
                    for ln in blk.get("lines", ()))


def stray(e: "Element") -> bool:
    """A text element that is no content of the page: the page's furniture (its page number or a
    running header/footer line, as the extractor set them aside) or a mark with no letter or digit
    in it ("|", "•"). Everything else — however short ("30", "12", "3X", "80%") — is the page's text."""
    return e.kind == "text" and (bool(e.meta.get("furniture")) or not any(ch.isalnum() for ch in e.text))


def _mark_furniture(texts: list["Element"], schema: dict, n: int, H: float | None = None) -> None:
    """Tag the text elements that are the page's furniture, so no layout shows them: those holding
    nothing but words the extractor set aside (a running header/footer word, the page number), and
    a bare page-number mark ("13", "| 8 |", "iv") in the page's top or bottom edge band — the rule
    the running header/footer band is read by (pages.running_bands)."""
    page = next((p for p in schema.get("pages") or [] if p.get("page") == n), None) or {}
    furn = [x for x in page.get("excluded_header_footer") or [] if x.get("reason") in (None, "page_number")]
    H = H or page.get("height")
    for e in texts:
        aside = {t for x in furn if _inside(x["bbox"], e.bbox, pad=2.0) for t in re.findall(r"\w+", x["text"])}
        mine = re.findall(r"\w+", e.text)
        edge = bool(H) and (e.bbox[3] <= H * pages_mod.BAND or e.bbox[1] >= H * (1 - pages_mod.BAND))
        # (one mark: a single run of up to three digits or a roman numeral — a row of years or a
        # year set low on a slide is no page number)
        one = len(mine) == 1 and (len(mine[0]) <= 3 or not mine[0].isdigit())
        if (mine and all(t in aside for t in mine)) or (edge and one and pages_mod.page_mark(e.text)):
            e.meta["furniture"] = True






def body_colour(doc: pymupdf.Document) -> int:
    """The colour of the document's running text: the colour most of its letters are set in
    (computed once per open document)."""
    seen = _answers(doc)
    if "body_colour" not in seen:
        tally: dict[int, int] = {}
        for page in doc:
            for b in page.get_text("dict", flags=pymupdf.TEXT_MEDIABOX_CLIP)["blocks"]:
                for ln in b.get("lines", ()):
                    for sp in ln["spans"]:
                        n = sum(1 for ch in sp["text"] if ch.isalnum())
                        tally[sp["color"]] = tally.get(sp["color"], 0) + n
        seen["body_colour"] = max(tally.items(), key=lambda kv: kv[1])[0] if tally else 0
    return seen["body_colour"]


def own_colour(color: int, body: int) -> bool:
    """A colour of its own against the running text ("19%" in blue in black text, a title line in
    yellow): clearly another colour (summed RGB distance over 90 of 765, past anti-aliasing and
    near-black vs black) and not a neutral black, grey or white (channels within 32 of each
    other): the site draws its own neutral text shades, and white text is set on a fill the web
    page doesn't carry. (The same rule as schema_builder's runs.)"""
    rgb = [(color >> k) & 0xFF for k in (16, 8, 0)]
    ref = [(body >> k) & 0xFF for k in (16, 8, 0)]
    return max(rgb) - min(rgb) > 32 and sum(abs(a - b) for a, b in zip(rgb, ref)) > 90


def _furniture(doc: pymupdf.Document) -> tuple[set[str], dict[int, list[tuple]]]:
    """Page furniture, computed once per open document: digests of images, and (per page) the
    boxes of vector drawings, that sit in the top or bottom margin band — or, for an image,
    along the page's edge (a slide frame), or at exactly the same place (a divider slide's
    logo panel) — on at least FURNITURE_MIN_PAGES pages."""
    seen = _answers(doc)
    if "furniture" in seen:
        return seen["furniture"]
    images: dict[str, set[int]] = {}
    placed: dict[tuple, set[int]] = {}
    drawings: dict[tuple, set[int]] = {}
    rects: dict[tuple, tuple] = {}
    for page in doc:
        H = page.rect.height

        def in_band(y0: float, y1: float) -> bool:
            return y1 <= H * FURNITURE_BAND or y0 >= H * (1 - FURNITURE_BAND)

        W = page.rect.width
        for info in page.get_image_info(hashes=True):
            # (an image sits in the band when its middle does: a corner logo may reach a little
            # below the band) — or it runs along the page's edge: a slide's frame, a side bar
            b = info["bbox"]
            edge = b[0] <= 2 or b[1] <= 2 or b[2] >= W - 2 or b[3] >= H - 2
            if info.get("digest") and (in_band(*([(b[1] + b[3]) / 2] * 2)) or edge):
                images.setdefault(info["digest"].hex(), set()).add(page.number)
            elif info.get("digest"):
                # anywhere else, the same image at the same place (a divider slide's logo panel)
                placed.setdefault((info["digest"].hex(),) + tuple(round(v / 4) for v in b), set()).add(page.number)
        for r, fill, *_ in page_paths(page):
            if in_band(r.y0, r.y1):
                # same shape at the same x, top or bottom band; the y may shift a few points
                sig = (round(r.x0), round(r.x1), round(r.height), r.y0 < H / 2, str(fill))
                drawings.setdefault(sig, set()).add(page.number)
                rects[(sig, page.number)] = (r.x0, r.y0, r.x1, r.y1)
    per_page: dict[int, list[tuple]] = {}
    for sig, pgs in drawings.items():
        if len(pgs) >= FURNITURE_MIN_PAGES:
            for n in pgs:
                per_page.setdefault(n, []).append(rects[(sig, n)])
    seen["furniture"] = ({d for d, pgs in images.items() if len(pgs) >= FURNITURE_MIN_PAGES}
                         | {k[0] for k, pgs in placed.items() if len(pgs) >= FURNITURE_MIN_PAGES}, per_page)
    return seen["furniture"]


def _without_furniture(bb: tuple, furniture: list[tuple], text_blocks: list[dict]) -> tuple | None:
    """A detected graphic region minus the running header/footer drawn inside it: None when
    the region is (mostly) furniture, or when what's left is just a strip of text and bars."""
    hits = [f for f in furniture if _overlap(f, bb) > 0]
    if not hits:
        return bb
    x0, y0, x1, y1 = bb
    top = [f for f in hits if f[3] <= (y0 + y1) / 2]
    bottom = [f for f in hits if f[1] >= (y0 + y1) / 2]
    if top:
        y0 = max(y0, max(f[3] for f in top))
    if bottom:
        y1 = min(y1, min(f[1] for f in bottom))
    if y1 - y0 < 0.5 * (bb[3] - bb[1]) or y1 - y0 < 40:
        return None
    rest = (x0, y0, x1, y1)
    # what's left under a running header that still holds words is the page's title band
    # (a label bar, a heading), which is set as text: not a picture
    if any(_overlap(t["bbox"], rest) > 0 for t in text_blocks):
        return None
    return rest


# A small picture in a corner of the page's top or bottom margin band is the template's brand
# mark, even on a one-page document where it can't be seen repeating: CORNER_MARK_SHARE of the
# page at most (a logo is ~0.3–0.6%), its middle in the band and in the outer quarter of the width.
CORNER_MARK_SHARE = 0.015


def frame_strip(b, W: float, H: float) -> bool:
    """A strip of the slide's frame (see FRAME_SPAN): on a page edge, along most of it, thin."""
    w, h = b[2] - b[0], b[3] - b[1]
    across = (b[1] <= 2 or b[3] >= H - 2) and w >= FRAME_SPAN * W and h <= FRAME_THIN * H
    down = (b[0] <= 2 or b[2] >= W - 2) and h >= FRAME_SPAN * H and w <= FRAME_THIN * W
    return across or down


def corner_mark(b: tuple, W: float, H: float, others: list | tuple = (), frames: list | tuple = ()) -> bool:
    """A page-corner brand mark (see CORNER_MARK_SHARE). Shared with the extractor
    (schema_builder._logo_pictures) so text pages leave it out too. The template's mark stands
    alone in its corner: a small picture set in a row or column with another picture of its kind
    (`others`, the page's other pictures) set out of the corner is one of a set — a grid of brand
    logos that reaches from the page's content into the margin band — and is content. (Pictures
    that all sit in the corner, a few packs drawn there, are judged as before.) So is one set inside
    a panel the page draws round its content (`frames`, drawn_frames) with other pictures of the
    page in it: the last brand of a panel of brands, set low in its corner of the slide — the
    template's mark stands outside the content's panels."""
    out = [o for o in others if not _in_corner(o, W, H)]
    framed = any(_inside(b, f, pad=1.0) and any(tuple(o) != tuple(b) and f[0] <= (o[0] + o[2]) / 2 <= f[2]
                                                and f[1] <= (o[1] + o[3]) / 2 <= f[3] for o in others)
                 for f in frames)
    return (b[2] - b[0]) * (b[3] - b[1]) <= CORNER_MARK_SHARE * W * H and _in_corner(b, W, H) \
        and not in_a_set(b, out) and not in_a_run(b, out) and not _key_under_picture(b, out) and not framed


# A key is drawn across the picture it explains (a colour scale laid along a map's foot): at least
# this share of that picture's width. A template's corner mark is a small badge, a fraction of the
# width of any photo it happens to sit under (a logo 42 pt wide under a 260 pt photo: 0.16).
KEY_SPAN_SHARE = 0.5


def _key_under_picture(b: tuple, others: list | tuple) -> bool:
    """The box is set right under (or over) a larger picture that stands out of the corner, no
    further from it than its own height, its span within that picture's and across at least
    KEY_SPAN_SHARE of its width: it is that picture's key (the colour key under a map of
    rainfall), not the template's corner mark, which stands alone (a badge under a photo is no
    key: it spans a sliver of it)."""
    h = b[3] - b[1]
    return any(_area(o) > _area(b) and o[0] - 1 <= b[0] and b[2] <= o[2] + 1
               and b[2] - b[0] >= KEY_SPAN_SHARE * (o[2] - o[0])
               and -1 <= max(b[1] - o[3], o[1] - b[3]) <= h for o in others)


RUN_STEP_MATCH = 0.25   # the next item of a run is set at the run's own step, within a quarter of it


def in_a_run(b, others) -> bool:
    """The next item of a run of like-sized pictures (within SET_SIZE_RATIO of its area) in one
    column or one row: lined up on one line with the nearest one and that one with the one after
    it (their left edges, middles or right edges — top, middle or bottom in a row — within
    RUN_STEP_MATCH of the run's step), and as far from the nearest one as those two are from each
    other (within RUN_STEP_MATCH of their gap) — a column of brand logos, one before each row of
    packs, carried on into the page's margin band. A template's mark stands alone, off the line of
    any pictures under it."""
    a = _area(b)
    if not a:
        return False
    alike = [tuple(o) for o in others if tuple(o) != tuple(b) and _area(o)
             and max(a, _area(o)) <= SET_SIZE_RATIO * min(a, _area(o))]
    for lo, hi in ((0, 2), (1, 3)):              # a column (gaps down it), then a row (gaps across)
        clo, chi = (1, 3) if lo == 0 else (0, 2)   # the edges along the run

        def gap(p, q) -> float:
            return max(q[clo] - p[chi], p[clo] - q[chi])

        def lined(p, q, tol: float) -> bool:
            return min(abs(p[lo] - q[lo]), abs((p[lo] + p[hi]) - (q[lo] + q[hi])) / 2, abs(p[hi] - q[hi])) <= tol
        line = sorted((o for o in alike if min(b[hi], o[hi]) - max(b[lo], o[lo]) > 0),
                      key=lambda o: abs((o[clo] + o[chi]) - (b[clo] + b[chi])))
        if len(line) < 2:
            continue
        o1 = line[0]
        side = 1 if (o1[clo] + o1[chi]) > (b[clo] + b[chi]) else -1
        beyond = [o for o in line[1:] if side * ((o[clo] + o[chi]) - (o1[clo] + o1[chi])) > 0]
        if not beyond:
            continue
        o2 = min(beyond, key=lambda o: abs((o[clo] + o[chi]) - (o1[clo] + o1[chi])))
        step, g = gap(o1, o2), gap(b, o1)
        tol = RUN_STEP_MATCH * step
        if step > 0 and g > 0 and abs(g - step) <= tol and lined(b, o1, tol) and lined(o1, o2, tol):
            return True
    return False


def corner_marks(boxes: list, W: float, H: float) -> set[tuple]:
    """The page-corner brand marks among these small pictures (corner_mark), a set (or a run,
    in_a_run) reaching out of the corner judged link by link: a picture in a corner set beside one kept as content (a row of
    seals running into the corner from the page's content) is content too. Used by the extractor,
    which judges the page's small pictures (logos, seals) one region at a time."""
    cand = [tuple(b) for b in boxes if (b[2] - b[0]) * (b[3] - b[1]) <= CORNER_MARK_SHARE * W * H and _in_corner(b, W, H)]
    content = [tuple(b) for b in boxes if tuple(b) not in cand]
    grew = True
    while grew:
        grew = False
        for c in list(cand):
            if in_a_set(c, content) or in_a_run(c, content):
                cand.remove(c)
                content.append(c)
                grew = True
    return set(cand)


def _in_corner(b, W: float, H: float) -> bool:
    """The box's middle lies in a corner of the page: in its top or bottom margin band
    (FURNITURE_BAND) and in the outer quarter of its width."""
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return (cy <= FURNITURE_BAND * H or cy >= (1 - FURNITURE_BAND) * H) and (cx <= 0.25 * W or cx >= 0.75 * W)


SET_SIZE_RATIO = 3.0   # pictures of one set (a grid of logos) are this alike in area at most


def in_a_set(b, others) -> bool:
    """A picture set right beside another of like size (within SET_SIZE_RATIO of its area), in a
    row or a column (aligned: their heights, or widths, overlapping by half the smaller one's), no
    farther apart than the smaller one's shorter side: one item of a set of pictures (a grid of
    brand logos)."""
    a = _area(b)
    for o in others:
        if tuple(o) == tuple(b) or not a or not _area(o) or max(a, _area(o)) > SET_SIZE_RATIO * min(a, _area(o)):
            continue
        pad = min(b[2] - b[0], b[3] - b[1], o[2] - o[0], o[3] - o[1])
        # (on one row: their heights overlap by half the smaller one; in one column, their widths)
        row = min(b[3], o[3]) - max(b[1], o[1]) >= 0.5 * min(b[3] - b[1], o[3] - o[1]) \
            and max(o[0] - b[2], b[0] - o[2]) <= pad
        col = min(b[2], o[2]) - max(b[0], o[0]) >= 0.5 * min(b[2] - b[0], o[2] - o[0]) \
            and max(o[1] - b[3], b[1] - o[3]) <= pad
        if row or col:
            return True
    return False


# A photo shows detail: neighbouring pixels differ (mean step on a 64×64 grey copy). A box drawn
# as an image to hold text — a plain or graded fill — hardly steps at all. Where the line falls is
# read from the document itself (_photo_split): its pictures' detail values, split at their
# widest gap.
# Each document's answers (its pictures' detail, its photo split) are kept with the document
# itself, so a later document that happens to get the same id() never reads another's answers;
# a few documents at most (a closed one goes as soon as another is read, then the oldest).
_DOCS: dict[int, tuple[pymupdf.Document, dict]] = {}


def _answers(doc: pymupdf.Document) -> dict:
    hit = _DOCS.get(id(doc))
    if hit is not None and hit[0] is doc:
        return hit[1]
    for k in [k for k, (d, _) in _DOCS.items() if getattr(d, "is_closed", False)]:
        del _DOCS[k]
    while len(_DOCS) >= 4:
        del _DOCS[next(iter(_DOCS))]
    _DOCS[id(doc)] = (doc, {})
    return _DOCS[id(doc)][1]


def picture_detail(doc: pymupdf.Document, xref: int) -> float | None:
    seen = _answers(doc)
    if xref not in seen:
        try:
            import io

            from PIL import Image
            im = Image.open(io.BytesIO(doc.extract_image(xref)["image"])).convert("L").resize((64, 64))
            px = im.tobytes()
            dx = sum(abs(px[i] - px[i + 1]) for i in range(len(px) - 1) if (i + 1) % 64) / (63 * 64)
            dy = sum(abs(px[i] - px[i + 64]) for i in range(len(px) - 64)) / (63 * 64)
            seen[xref] = dx + dy
        except Exception:  # noqa: BLE001 - an image we can't read is not taken for a photo
            seen[xref] = None
    return seen[xref]


def _photo_split(doc: pymupdf.Document) -> float | None:
    """The detail above which a picture of this document is a photo: the middle of the widest
    gap between its pictures' detail values (on a log scale), when one value there is at least
    twice the other — two kinds of picture, plain boxes and photos. None when the document's
    pictures don't fall into two such groups: then none is taken for a photo."""
    seen, key = _answers(doc), ("split", doc.page_count)
    if key not in seen:
        import math
        vals = set()
        for page in doc:
            try:
                for info in page.get_image_info(xrefs=True):
                    d = picture_detail(doc, info["xref"]) if info.get("xref") else None
                    if d is not None:
                        vals.add(round(d, 2))
            except Exception:  # noqa: BLE001
                continue
        logs = sorted(math.log(v + 1) for v in vals)
        best = max(((b - a, (a + b) / 2) for a, b in zip(logs, logs[1:])), default=(0.0, 0.0))
        seen[key] = math.exp(best[1]) - 1 if best[0] >= math.log(2) else None
    return seen[key]


def photo_boxes(page: pymupdf.Page) -> list[tuple]:
    """Boxes of the photos (pictures with detail, _photo_split) drawn on the page."""
    split = _photo_split(page.parent)
    out = []
    try:
        for info in page.get_image_info(xrefs=True):
            d = picture_detail(page.parent, info.get("xref") or 0) if info.get("xref") else None
            if d is not None and split is not None and d >= split:
                out.append(tuple(info["bbox"]))
    except Exception:  # noqa: BLE001
        return []
    return out


def _hex(c: int) -> str:
    return f"#{c:06x}"


def _inside(a, b, pad: float = 1.5) -> bool:
    return a[0] >= b[0] - pad and a[1] >= b[1] - pad and a[2] <= b[2] + pad and a[3] <= b[3] + pad


def _overlap(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def _shown_through(page: pymupdf.Page, page_sized: list, on_top: list, words: list | None = None) -> list[list[float]]:
    """The part of a page-sized photo left uncovered by the panels laid over it, when that part
    is a picture of the page: a slide whose photo fills the page under a side panel that holds
    the title ("ITC's Sustainability Vision" on a panel down the right, the photo on the left).

    A panel covers the photo when it runs (nearly) its whole height or width from one side; what
    it leaves free is the photo as the reader sees it. That part is a picture only when no word of
    the text layer sits on it — words set over a page-sized image make it the slide's background
    (the template rule above). A page-sized image with no detail (a plain or graded fill) is a
    background whatever lies on it. `words`: the boxes of the page's words, in the frame the
    boxes are in (the extractor's upright page); else read from the page.

    A photo with nothing opaque over it — only see-through scrims that darken it for its caption —
    shows whole: it is the page's picture, its caption the words laid over it (unless the same
    image fills page after page: then it is the template's background, _furniture)."""
    photos = photo_boxes(page)
    W, H = page.rect.width, page.rect.height
    tol_x, tol_y = EDGE_SPAN * W, EDGE_SPAN * H
    # A panel hides the photo only when it is opaque: an image with no transparency mask, or a
    # see-through image over a shape filled at its place (a navy panel). A see-through image with
    # nothing filled under it is a scrim that darkens the photo for its caption: the photo still
    # shows through it whole. (A fill covering the page is the page's background, under the photo.)
    try:
        masked = {img[0]: bool(img[1]) for img in page.get_images(full=True)}
        infos = page.get_image_info(xrefs=True, hashes=True)
        fills = [r for r, f, *_ in page_paths(page) if f is not None and r.width * r.height < PAGE_SIZED * W * H]
    except Exception:  # noqa: BLE001 - unreadable: nothing is taken for a panel
        return []

    def opaque(t) -> bool:
        clip = (max(0, t[0]), max(0, t[1]), min(W, t[2]), min(H, t[3]))
        mine = [i for i in infos if all(abs(a - b) <= 2 for a, b in zip(
            (max(0, i["bbox"][0]), max(0, i["bbox"][1]), min(W, i["bbox"][2]), min(H, i["bbox"][3])), clip))]
        if any(i.get("xref") and not masked.get(i["xref"], False) for i in mine):
            return True
        return any(_overlap(clip, (f.x0, f.y0, f.x1, f.y1)) >= 0.9 * _area(clip) for f in fills)
    out = []
    for b in page_sized:
        if not any(_overlap(b, ph) >= 0.9 * _area(b) for ph in photos):
            continue
        x0, y0, x1, y1 = max(0, b[0]), max(0, b[1]), min(W, b[2]), min(H, b[3])
        if not any(opaque(t) for t in on_top):
            furniture, _ = _furniture(page.parent)
            if not any(i.get("digest") and i["digest"].hex() in furniture and _overlap(b, i["bbox"]) >= 0.9 * _area(b)
                       for i in infos):
                out.append([x0, y0, x1, y1])
            continue
        for t in on_top:
            if not opaque(t):
                continue
            if t[1] <= y0 + tol_y and t[3] >= y1 - tol_y:          # down the whole height
                if (t[0] + t[2]) / 2 > (x0 + x1) / 2:
                    x1 = min(x1, t[0])
                else:
                    x0 = max(x0, t[2])
            elif t[0] <= x0 + tol_x and t[2] >= x1 - tol_x:        # across the whole width
                if (t[1] + t[3]) / 2 > (y0 + y1) / 2:
                    y1 = min(y1, t[1])
                else:
                    y0 = max(y0, t[3])
        left = (x0, y0, x1, y1)
        if x1 <= x0 or y1 <= y0 or _area(left) >= PAGE_SIZED * W * H:
            continue                                   # nothing covers it, or nothing is left
        if words is None:
            words = [w[:4] for w in page.get_text("words") if w[4].strip()]
        if any(left[0] <= (w[0] + w[2]) / 2 <= left[2] and left[1] <= (w[1] + w[3]) / 2 <= left[3] for w in words):
            continue
        out.append(list(left))
    return out


def _photo_under_panels(page: pymupdf.Page, page_sized: list, on_top: list) -> list[list[float]]:
    """A photo filling the page, with smaller pictures laid on it (panels holding the page's words,
    an inset photo) that leave most of it in view, and no word set straight on the photo — every
    word on a panel, a picture or a band drawn over it (a divider's name on its band): the page's
    picture, shown whole with what lies on it, the words on its panels laid over it in place. A
    slide with words set on the photo itself keeps it as its background (the template rule), as
    does a plain fill."""
    photos = photo_boxes(page)
    W, H = page.rect.width, page.rect.height
    grounds = list(on_top) + [(r.x0, r.y0, r.x1, r.y1) for r, f, *_ in page_paths(page)
                              if f is not None and r.width * r.height < PAGE_SIZED * W * H]
    words = [w for w in page.get_text("words") if w[4].strip()]
    if any(not any(t[0] <= (w[0] + w[2]) / 2 <= t[2] and t[1] <= (w[1] + w[3]) / 2 <= t[3] for t in grounds)
           for w in words):
        return []
    return [[max(0, b[0]), max(0, b[1]), min(W, b[2]), min(H, b[3])] for b in page_sized
            if any(_overlap(b, ph) >= 0.9 * _area(b) for ph in photos)
            and sum(_area(t) for t in on_top) < 0.5 * _area(b)]


HIDDEN_UNDER = 0.05   # a clipped image's hidden part covering this share of a neighbour's shown part runs under it
MERGE_SHARE = 0.3     # two picture boxes overlapping by this share of the smaller are one picture (_merge)


def visible_boxes(page: pymupdf.Page, infos: list[dict]) -> list[tuple]:
    """Each image's box as the page shows it, where that matters: an image placed in a frame that
    clips it (a photo cropped to its slot in a grid of photos) whose hidden part runs under words
    the page shows (a neighbour's caption, its own) is only the part inside the frame — the whole
    placement would swallow those words and run under its neighbours, and the photos would be
    read as one. The text layer's image blocks are the clipped boxes, in the order the images are
    drawn; each image takes the next block inside its placement. An image whose clip hides no
    word keeps its placement (a pack cut to its outline, a bleed).

    An image its clip hides entirely (its block is empty: a copy of a strip of logos placed under
    the slide's side panel and clipped away there) is not on the page at all: None. That is read
    only when the blocks pair one to one with the images (as many, each shown part inside its
    image's placement), so no block is ever matched to the wrong image."""
    try:
        every = [tuple(b[:4]) for b in page.get_text("blocks", flags=pymupdf.TEXT_PRESERVE_IMAGES
                                                      | pymupdf.TEXT_MEDIABOX_CLIP) if b[6] == 1]
        words = [((w[0] + w[2]) / 2, (w[1] + w[3]) / 2) for w in page.get_text("words")]
    except Exception:  # noqa: BLE001 - an unreadable page keeps its images' placements
        every, words = [], []

    def empty(c) -> bool:
        return c[2] <= c[0] or c[3] <= c[1]
    paired = len(every) == len(infos) and all(empty(c) or _inside(c, tuple(i["bbox"]), pad=1.0)
                                              for c, i in zip(every, infos))
    gone = {at for at in range(len(infos)) if paired and empty(every[at])}
    blocks = every
    clips, j = [], 0
    for at, info in enumerate(infos):
        b = tuple(info["bbox"])
        if at in gone:
            clips.append((b, None))
            continue
        k = next((k for k in range(j, len(blocks)) if _inside(blocks[k], b, pad=1.0)
                  and blocks[k][2] > blocks[k][0] and blocks[k][3] > blocks[k][1]), None)
        if k is not None:
            j = k + 1
        clips.append((b, None if k is None else blocks[k]))
    out = []
    for i, (b, c) in enumerate(clips):
        if i in gone:
            out.append(None)
            continue
        if c is None:
            out.append(b)
            continue
        hides = any(b[0] <= x <= b[2] and b[1] <= y <= b[3] and not (c[0] <= x <= c[2] and c[1] <= y <= c[3])
                    for x, y in words)
        # ...or a neighbour's picture: the hidden part runs under another image's shown part by
        # HIDDEN_UNDER of that image or more, the two shown parts standing apart across an empty
        # gutter (more than SEAM, no other image's shown part in it: photos in the slots of a grid).
        # Pieces whose shown parts meet (packs cut to their outlines, set edge to edge in a strip)
        # keep their placements, as before.
        def gutter(a, o) -> float:
            return max(o[0] - a[2], a[0] - o[2], o[1] - a[3], a[1] - o[3])
        # (and only when it runs under too little of the neighbour to be one picture with it —
        # under MERGE_SHARE of the smaller, as _merge joins them — yet enough to cut one of them:
        # photos packed into one collage still overlap and join as before)
        shown = [c3 for _b3, c3 in clips if c3 is not None]
        hides = hides or any(i2 != i and c2 is not None and gutter(c, c2) > SEAM
                             and _overlap(c2, b) - _overlap(c2, c) >= HIDDEN_UNDER * _area(c2)
                             and _overlap(c2, b) < MERGE_SHARE * min(_area(c2), _area(b))
                             and _clear_between(c, c2, [c3 for c3 in shown if c3 is not c and c3 is not c2])
                             for i2, (_b2, c2) in enumerate(clips))
        out.append(c if hides else b)
    return out


def page_elements(page: pymupdf.Page, schema: dict, n: int, chart_boxes: list | None = None) -> list[Element]:
    """Elements of PDF page `n` in reading order (top to bottom, then left to right)."""
    figures = schema["figures"]
    W, H = page.rect.width, page.rect.height
    # pictures: raster images, plus vector graphics the extractor recognised as charts
    boxes = []
    furniture, drawn_furniture = _furniture(page.parent)
    infos = page.get_image_info(hashes=True)
    shown_all = visible_boxes(page, infos)
    for info, shown in zip(infos, shown_all):
        if shown is None or (info.get("digest") and info["digest"].hex() in furniture):
            continue
        x0, y0, x1, y1 = shown
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
        if (x1 - x0) * (y1 - y0) >= SPECK_SHARE * W * H and not frame_strip((x0, y0, x1, y1), W, H):
            boxes.append([x0, y0, x1, y1])
    # (a corner mark stands alone: one set among other pictures is one of a set, in_a_set)
    page_frames = drawn_frames(page)
    boxes = [b for b in boxes if not corner_mark(tuple(b), W, H, boxes, page_frames)]
    # A page-sized image with smaller pictures set on top of it is the slide template's
    # background, not a picture: as a picture it would swallow every word on the page. (The
    # extractor reads it the same way, extraction/pdf._classify.) A full-page photo with nothing
    # on top of it stays a picture.
    page_sized = [b for b in boxes if (b[2] - b[0]) * (b[3] - b[1]) >= PAGE_SIZED * W * H]
    if page_sized and len(page_sized) < len(boxes):
        on_top = [b for b in boxes if b not in page_sized]
        shown = _shown_through(page, page_sized, on_top)
        boxes = on_top + (shown or _photo_under_panels(page, page_sized, on_top))
    # (never a run nobody sees on the page: pages.read_as_drawn leaves those out)
    raw = pages_mod.read_as_drawn(
        page, page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP))
    # weight from the font itself (span flags, then its descriptor), never from its name
    styles = declared_styles(page)

    def is_bold(sp: dict) -> bool:
        return bool(sp["flags"] & 16) or styles.get(sp["font"], (False, False))[0]
    marks, fills = _drawn(page)
    outlines = _fill_outlines(page)
    text_blocks = _drawn_mark_cuts(_mark_columns(_split_type_runs(_split_kpi_lines(_split_columns(
        [b for b in raw["blocks"] if b.get("type") == 0], fills=fills, pictures=boxes)), is_bold)), marks)
    # the boxes of a drawing, each with one short label; shapes drawn into each other (a cycle's
    # arcs) are one drawing, its labels laid on it
    nodes = _node_boxes(fills, [(tuple(b["bbox"]), "\n".join(" ".join(sp["text"] for sp in ln["spans"]).strip()
                                                              for ln in b.get("lines", ())))
                                for b in text_blocks], W, boxes, H=H)
    segments: list[tuple] = []          # a wheel's segments, each holding one label (_rings)
    cycles = _interlocked(nodes, _like_nodes(fills, nodes, [(tuple(b["bbox"]), "") for b in text_blocks]), segments)
    nodes = [f for f in nodes if not any(_inside(f, c, pad=1.0) for c in cycles)]
    # a grid of icons (one-ink line art, each beside its own text): each icon heads its own item,
    # kept apart from every merge (a column of icons is no collage) and shown in its item's card
    # (_mark_icon_items)
    # a column of rows, each a label drawn as a picture (its icon before it) beside the box of text
    # that explains it: each row's picture is its own, kept apart from every merge (_label_rows)
    label_rows = _label_rows(boxes, text_blocks, fills)
    in_rows = {g for _k, _u, _f, grp in label_rows for g in grp}
    boxes = [b for b in boxes if tuple(b) not in in_rows]
    row_boxes: dict[tuple, tuple] = {}            # row picture -> (set, row, its box of text)
    for k in sorted({r[0] for r in label_rows}):
        for i, (_k, u, f, _g) in enumerate(sorted((r for r in label_rows if r[0] == k), key=lambda r: r[2][1])):
            row_boxes[u] = (k, i, f)
    icons = _icon_grid(page, boxes, text_blocks)
    icons |= _grid_cell_marks(page, icons, boxes, text_blocks, drawn_furniture.get(page.number, []))
    boxes = [b for b in boxes if tuple(b) not in icons]
    # a picture and the short label set right beside it (a brand's logo and its ranking pill) are
    # one item, kept apart from every other merge so neither is ever shown without the other
    pairs = _label_pairs(boxes, text_blocks)
    paired = {tuple(x) for lg, lb, _u in pairs for x in (lg, lb)}
    boxes = [b for b in boxes if tuple(b) not in paired]
    # labelled boxes and pictures drawn into each other (a chain of hexagons, a framework's boxes
    # set as pictures): one drawing, its labels laid on it
    # (its pictures are its pieces: never merged with pictures beside it, the drawing is shown whole)
    chains = _drawn_into(nodes, [tuple(b) for b in boxes], [(tuple(b["bbox"]), blk_text(b)) for b in text_blocks], fills)
    # a model drawn round a disc (its hub's box at the middle, pictures set on its rim): one drawing
    if nodes and len(boxes) >= INTERLOCK_MIN:
        chains += _round_models(_discs(page), nodes, [tuple(b) for b in boxes if not any(_inside(b, c, pad=2.0) for c in chains)])
    nodes = [f for f in nodes if not any(_inside(f, c, pad=1.0) for c in chains)]
    boxes = [b for b in boxes if not any(_inside(b, c, pad=2.0) for c in chains)]
    body = body_colour(page.parent)
    across_up = [0, 0]                 # characters set across the page, and running up or down it
    for b in text_blocks:
        for ln in b.get("lines", ()):
            k = 0 if abs(ln["dir"][1]) <= 0.1 else 1 if abs(ln["dir"][0]) < 0.1 else None
            if k is not None:
                across_up[k] += sum(len(sp["text"]) for sp in ln["spans"])

    # A chart read from a picture (with the name, values and axis gathered round it) and a table
    # shown as it looks in the PDF are each one picture, labels and all: their numbers are in the
    # "Chart values" table and checked one by one, not scattered over the page as loose lines.
    # (but a "chart" read from a clipped photo that holds no value, whose only words are lines of
    # the page's own text set outside the photo as the page shows it — its caption, under the hidden
    # part of the photo's placement — is that photo, never a chart: page_words_only)
    placed = [(tuple(info["bbox"]), tuple(sh)) for info, sh in zip(infos, shown_all) if sh is not None]
    whole = {tuple(b["source"]["bbox"]) for sec in schema.get("sections") or [] for b in sec["blocks"]
             if b["type"] == "chart" and (b.get("source") or {}).get("page") == n and b["source"].get("bbox")
             and (b.get("from_table") or (b.get("extracted") and b.get("from_image")))
             and not _page_words_only(b, placed, text_blocks)}
    pics = [tuple(b) for b in boxes]
    drawn_boxes: set[tuple] = set()
    # a timeline (_timeline_bar): its bar, markers and stems are no chart drawn with shapes — its
    # names, badges and photos are read period by period (_mark_timeline)
    timeline = _timeline_bar(page)
    shapes = None
    pies = None
    logos: list = []
    for bb in chart_boxes or []:
        # a region read round a pair's label (a pill read as a one-value chart) is the pair's
        if any(_overlap(tuple(bb), lb) >= 0.9 * _area(lb) or _overlap(tuple(bb), u) >= 0.5 * _area(bb)
               for _lg, lb, u in pairs):
            continue
        # (and one read round a row's label is the row's)
        if any(_overlap(tuple(bb), u) >= 0.5 * _area(bb) for u in row_boxes):
            continue
        if timeline is not None and _overlap(tuple(bb), timeline[0]) >= 0.5 * _area(timeline[0]):
            continue
        if tuple(bb) not in whole and not any(_overlap(tuple(bb), p) >= 0.8 * _area(bb) for p in pics):
            # A chart drawn with shapes: the region the extractor read is wide (shapes within a
            # few lines of each other, the slide's panels and footer bar with them). The chart is
            # the cluster of its bars inside it, with the words set round them — never the
            # whole region, nor its cards of words (those stay the page's text).
            if shapes is None:
                shapes = _filled_paths(page)
            found = _drawn_charts(tuple(bb), shapes, drawn_furniture.get(page.number, []), text_blocks, W, H, logos,
                                  page_frames) \
                or _drawn_lines(tuple(bb), page, text_blocks)
            # a pie drawn with shapes is a chart too: its slices hold their labels, so they read
            # as cards of words to the bar finder, and the pie was lost with only its labels left
            # (a pie that is part of a chart found already — one of a diagram's round gauges — is
            # that chart's: it joins it, never cut out of it as a picture of its own)
            if pies is None:
                pies = _pies(page)
            found = list(found)
            for g in _pie_charts(tuple(bb), pies, text_blocks):
                hit = [k for k, f in enumerate(found) if _overlap(g, f) > 0]
                for k in hit:
                    f = found[k]
                    found[k] = (min(f[0], g[0]), min(f[1], g[1]), max(f[2], g[2]), max(f[3], g[3]))
                if not hit:
                    found.append(g)
            for g in found:
                drawn_boxes.add(g)
            continue
        keep = tuple(bb) in whole
        bb = _without_furniture(tuple(bb), drawn_furniture.get(page.number, []), text_blocks)
        if bb is None:
            continue
        # a "chart" region that holds several text blocks is a panel, not a picture
        inner = sum(1 for t in text_blocks if _inside(t["bbox"], bb))
        if keep:
            # its name or axis can poke a little out of the area read with it: what is centred
            # inside the chart belongs to the chart
            for t in text_blocks:
                tb = t["bbox"]
                if bb[0] <= (tb[0] + tb[2]) / 2 <= bb[2] and bb[1] <= (tb[1] + tb[3]) / 2 <= bb[3]:
                    bb = (min(bb[0], tb[0]), min(bb[1], tb[1]), max(bb[2], tb[2]), max(bb[3], tb[3]))
            boxes.append(list(bb))
        elif inner <= 2:
            boxes.append(list(bb))
    drawn_boxes.update(cycles)
    drawn_boxes.update(chains)
    # A logo drawn in vectors (a mark in two inks or more, no chart round it) set right beside a
    # picture on its row — no farther from it than the logo is wide, or running under its edge —
    # is the brand of what that picture shows (a row of packs after its brand's logo): a picture
    # too, never dropped, nor cut where the picture's box ends.
    for m in logos:
        # (a logo is a small mark — an icon's size at most — with no words on it)
        if MIN_PICTURE_SHARE * W * H <= _area(m) <= ICON_MAX_SHARE * W * H and not _lines_inside(m, text_blocks) \
                and not any(_overlap(m, t["bbox"]) > 0 for t in text_blocks) and any(
                min(m[3], b[3]) - max(m[1], b[1]) >= 0.5 * (m[3] - m[1]) and max(b[0] - m[2], m[0] - b[2]) <= m[2] - m[0]
                for b in pics):
            boxes.append(list(m))
    # ...and so is a logo drawn in vectors anywhere else on the page (vector_logos: beside the
    # picture it brands, or one of a row of like logos), never only inside a region read as a chart
    # (a logo set beside a picture on its row, or over its corner, is one picture with it: the brand
    # with its products, as the PDF sets them — never a piece apart that a caption under the
    # products could be taken from, nor cut where the other picture's box starts)
    # (a logo is kept however small — SPECK_SHARE at least, as its mark is — never dropped as a speck)
    brand_marks = vector_logos(page, text_blocks, [tuple(b) for b in boxes], [*drawn_boxes, *nodes, *icons],
                               drawn_furniture.get(page.number, []))
    mark_words = [tuple(sp["bbox"]) for b in text_blocks for ln in b.get("lines", ()) for sp in ln.get("spans", ())
                  if blk_text({"lines": [{"spans": [sp]}]}).strip()]
    # (only a picture standing taller than the mark — MARK_HOST_TALL of its height — is what it
    # brands, a product shot; one about as tall is another logo of its row: the mark stays a picture
    # of its own)
    for m in brand_marks:
        hb = _beside_picture(m, [tuple(b) for b in boxes if tuple(b) not in drawn_boxes
                                 and b[3] - b[1] >= MARK_HOST_TALL * (m[3] - m[1])], mark_words, row_only=True, page_w=W)
        host = next((k for k, b in enumerate(boxes) if tuple(b) == hb), None) if hb is not None else None
        if host is None:
            boxes.append(list(m))
        else:
            b = boxes[host]
            boxes[host] = [min(b[0], m[0]), min(b[1], m[1]), max(b[2], m[2]), max(b[3], m[3])]
    # A text box drawn as an image (a banner holding a passage: layout.reads_as_prose, no photo) is
    # the ground of the page's text, never a picture (below). A smaller picture with no words on it
    # that overlaps it (a round photo set on the banner's end) is a picture of its own: joined to
    # the banner first, it went with it. (An icon on the box — line art in one ink, _one_ink — is
    # the box's own, and goes with it as before.)
    # (...unless the box is one of a set of cards from one template, _alike, and a like card holds
    # its own picture in the same place — its middle within ALIKE of the card's size from where that
    # card's picture sits: the slot each card fills with its badge. A seal drawn in one ink in the
    # slot where the other cards hold their logos is the card's badge as theirs are.)
    photos0 = photo_boxes(page)
    prose = [b for b in boxes if layout.reads_as_prose(_lines_inside(b, text_blocks))
             and not any(_overlap(b, ph) >= 0.8 * _area(b) for ph in photos0)]

    def on_box(b) -> list:
        return [o for o in boxes if o is not b and _overlap(b, o) > 0 and _area(o) < _area(b) and not _lines_inside(o, text_blocks)]
    inked = {id(o) for b in prose for o in on_box(b) if _one_ink(page, o) is False}

    grounds = [b for b in prose if any(id(o) in inked for o in on_box(b))
               or any(_alike(b, b2) and any(id(o2) in inked and _same_slot(o, b, o2, b2) for o2 in on_box(b2))
                      for o in on_box(b) for b2 in prose if b2 is not b)]
    boxes = [b for b in boxes if not any(b is g for g in grounds)]
    merged = _merge(boxes)
    tiled = _abutting(merged, [t["bbox"] for t in text_blocks], page_frames)
    # a drawing put together from pieces that meet edge to edge (a wheel's quadrants): each piece
    # carries its own words (its name), so those words are the drawing's labels, never a passage
    # set on a photo (below)
    drawings = set(tiled) - {tuple(b) for b in merged}

    def drawing(b) -> bool:
        # the picture is such a drawing (nearly all of it: a picture grown round one is still it)
        return any(_inside(d, b, pad=2.0) and _area(d) >= 0.9 * _area(b) for d in drawings)
    # (a picture under MIN_PICTURE_SHARE is a speck of the page — unless it is one of a set of
    # small pictures alike, side by side, each standing clear of every other picture: a row of
    # hotel-brand logos, in_a_set. A small piece touching another picture is a fragment of a
    # bigger one — a pack in a strip of packs — and goes as before.)
    joined = _merge(tiled)

    def clear(b) -> bool:
        return not any(o is not b and o[0] <= b[2] and b[0] <= o[2] and o[1] <= b[3] and b[1] <= o[3] for o in joined)
    pictures = [b for b in joined if (b[2] - b[0]) * (b[3] - b[1]) >= MIN_PICTURE_SHARE * W * H
                or (_area(b) >= SPECK_SHARE * W * H and clear(b) and in_a_set(b, [o for o in joined if o is not b]))
                or any(_inside(m, b, pad=1.0) for m in brand_marks)]
    # A text box drawn as an image (running text on a plain shape) is not a picture: its text is
    # the page's text, as the extractor reads it (layout.reads_as_prose). Page-sized images
    # (a background, a full-page photo) are left as they are.
    # ...but a photo with a passage set on it stays a picture: the passage is the page's text,
    # the photo is shown behind nothing (cut from the artwork without the words).
    photos = photo_boxes(page)
    backdrops = set()
    kept = []
    text_boxes, labelled = [], []
    for b in pictures:
        lines = _lines_inside(b, text_blocks)
        photo = any(_overlap(b, ph) >= 0.8 * _area(b) for ph in photos)
        if (b[2] - b[0]) * (b[3] - b[1]) >= PAGE_SIZED * W * H:
            kept.append(b)
        elif layout.reads_as_prose(lines):
            if photo or drawing(b):               # (a drawing of pieces is no text box drawn as an image)
                kept.append(b)
                # ...unless its words sit in boxes drawn for them (a diagram's nodes round a hub,
                # a callout box): then they are the picture's own words, laid over it in place
                # (or it is a drawing of pieces, each with its own name, or a callout box laid
                # over such a drawing's rim: those words are its labels too)
                if not drawing(b) and not any(_overlap(b, d) > 0 for d in drawings) \
                        and not _boxed_words(b, text_blocks, _word_box_shapes(page, fills)):
                    backdrops.add(tuple(b))
            else:
                text_boxes.append(tuple(b))
        else:
            kept.append(b)
            if lines:
                labelled.append(tuple(b))
    # ...but boxes of one set are shown alike: a box with more words than a label, set in a column
    # or row of SET_MIN boxes or more like it (_alike) one of which keeps its shape (its words a
    # short label), is a card of that set — a picture with its words laid over it, icon and frame
    # and all — never a bare line of text beside its neighbours' cards
    boxes_ = text_boxes + labelled
    cards = {b for b in text_boxes if any(_alike(b, c) for c in labelled)
             and any(sum(1 for o in boxes_ if o == b or (_alike(b, o) and abs(o[k] - b[k]) <= ALIKE * (b[k + 2] - b[k])))
                     >= SET_MIN for k in (0, 1))}
    # ...and an image holding more than its words, card of no set — a photo under its caption
    # line, a row of logos under its heading — is no text box either, where the document's photos
    # can't be told from its plain boxes (_more_than_its_text): a picture, shown as a photo with a
    # passage set on it is (above), its words the page's text
    more = {b for b in text_boxes if b not in cards and _more_than_its_text(page, b, text_blocks)}
    backdrops |= {b for b in more if not drawing(b) and not any(_overlap(b, d) > 0 for d in drawings)
                  and not _boxed_words(b, text_blocks, _word_box_shapes(page, fills))}
    pictures = [b for b in pictures if tuple(b) not in text_boxes or tuple(b) in cards or tuple(b) in more]
    # A plain bar drawn as an image round a short label (the caption bar under an award photo) is
    # the label's background, not a picture: its words stay the page's text (and become the
    # caption of the picture they sit against, _captions_under).
    # ...and so is a bar shaded with a gradient or a sheen, which the document's photo split can
    # take for a photo (it has some detail) while it has far less than the photo it is set against
    # (BAR_DETAIL_RATIO): checked against those photos alone, it is the label's background too.
    detail = {}
    for info in page.get_image_info(xrefs=True):
        if info.get("xref"):
            detail[tuple(round(v) for v in info["bbox"])] = picture_detail(page.parent, info["xref"])

    def detail_of(b):
        # the image drawn there; a picture put together from several images: the most detailed
        same = [d for k, d in detail.items() if d is not None and all(abs(k[i] - b[i]) <= 1.5 for i in range(4))]
        return max(same or [d for k, d in detail.items() if d is not None and _inside(k, b, pad=1.5)], default=None)

    def shaded_bar(b) -> bool:
        d = detail_of(b)
        return d is not None and _label_bar(b, text_blocks, [ph for ph in photos if (detail_of(ph) or 0.0) >= BAR_DETAIL_RATIO * d > 0])
    pictures = [b for b in pictures if drawing(b) or not shaded_bar(b)]
    pictures = [b for b in pictures if tuple(b) in backdrops or drawing(b) or not _label_bar(b, text_blocks, photos)]
    # A row of product packs is drawn as many small images side by side; keep them as ONE
    # strip (as the PDF shows them) instead of scattering them across a web gallery.
    # ...but pictures each set over a caption of their own (award photos over their name bars)
    # are items of a gallery: never joined to each other
    # (a photo the size of the page is the slide's backdrop: words on it are on no photo of their own)
    spots = [ph for ph in photos if _area(ph) < PAGE_SIZED * W * H]
    # photos with their name set on them (a hotel's name on its photo: a label, not a passage) are
    # items of their own
    named = {tuple(b) for b in pictures if (ws := _lines_inside(b, text_blocks)) and not layout.reads_as_prose(ws)
             and any(_overlap(b, ph) >= 0.8 * _area(b) for ph in photos)}
    pictures = _slices(pictures, named, page_frames)
    # (a border round text and pictures is a panel's; one round a picture alone is the picture's)
    frames = [f for f in page_frames
              if any(f[0] <= (t["bbox"][0] + t["bbox"][2]) / 2 <= f[2] and f[1] <= (t["bbox"][1] + t["bbox"][3]) / 2 <= f[3]
                     for t in text_blocks)]
    pictures = _merge_rows(pictures, [_own_title(b, text_blocks, pictures, lines=PICTURE_TITLE_LINES) for b in pictures],
                           _shared_captions(pictures, [_caption_set(b, text_blocks, pictures, fills, spots) for b in pictures],
                                            text_blocks), frames,
                           {tuple(b) for b in pictures if _lines_inside(b, text_blocks)}, items=named,
                           heads=_title_bars(fills, text_blocks, pictures, W))
    # a chart drawn with shapes is a figure of its own, never joined to a photo beside it; a
    # picture lying inside it (an icon on the chart) is part of it
    for g in sorted(drawn_boxes):
        # ...and a chart drawn over a picture (a trend arrow drawn on a chart's image, the arrow
        # taking the chart's name with it) is that picture's: most of it lies on the picture, so
        # the two are one figure — the image's bars and values with the name and the arrow —
        # never two overlapping pictures that part the chart's name from its values
        host = [p for p in pictures if not _inside(p, g, pad=2.0) and _overlap(p, g) >= 0.8 * _area(g)]
        if host:
            u = (min([g[0]] + [p[0] for p in host]), min([g[1]] + [p[1] for p in host]),
                 max([g[2]] + [p[2] for p in host]), max([g[3]] + [p[3] for p in host]))
            drawn_boxes.discard(g)
            drawn_boxes.add(u)
            pictures = [p for p in pictures if p not in host and not _inside(p, u, pad=2.0)] + [u]
            continue
        # ...and a picture lying on the chart, running a little past its edge (_on_chart) — an
        # image of the chart's own bars, a few points wider than the bars and words read round
        # them — is the chart's too: one figure, never two crops of one chart, the second without
        # the chart's labels
        onit = [p for p in pictures if _on_chart(p, g)]
        if onit:
            u = (min([g[0]] + [p[0] for p in onit]), min([g[1]] + [p[1] for p in onit]),
                 max([g[2]] + [p[2] for p in onit]), max([g[3]] + [p[3] for p in onit]))
            drawn_boxes.discard(g)
            drawn_boxes.add(u)
            pictures = [p for p in pictures if p not in onit and not _inside(p, u, pad=2.0)] + [u]
            continue
        pictures = [p for p in pictures if not _inside(p, g, pad=2.0)] + [g]
    pictures = _keys_under(pictures, drawn_boxes | backdrops)
    # photos packed together with no words among them (a collage of product shots) are one
    # picture of the whole region; figures with their own title or read as charts stay apart
    # (a photo under its own title — "Branded Packaged Foods" over the first of its product
    # shots — joins the shots packed round it: the title is the collage's; so does a picture
    # under its title laid over the shots beside it (a cut-out pack overlapping its neighbours,
    # a tenth of it or more). A chart or map with its title stands alone and stays apart)
    def titled_photo(p) -> bool:
        if not _own_title(p, text_blocks, pictures):
            return False
        return any(_overlap(p, ph) >= 0.8 * _area(p) for ph in photos) or \
            sum(_overlap(p, q) for q in pictures if tuple(q) != tuple(p)) >= 0.1 * _area(p)
    titled_photos = {tuple(p) for p in pictures if titled_photo(p)}
    apart = set(drawn_boxes | backdrops) | {tuple(p) for p in pictures
                                           if (_own_title(p, text_blocks, pictures) and tuple(p) not in titled_photos)
                                           or any(_overlap(p, w) >= 0.5 * _area(w) for w in whole)
                                           or _area(p) >= PAGE_SIZED * W * H}
    before = set(map(tuple, pictures))
    # (a page number in the margin band — a bare mark of a few digits — parts no collage)
    pictures = _collages(pictures, [t["bbox"] for t in text_blocks
                                    if not (len(blk_text(t).strip()) <= SHORT_TEXT and blk_text(t).strip().isdigit()
                                            and (t["bbox"][1] >= (1 - FURNITURE_BAND) * H or t["bbox"][3] <= FURNITURE_BAND * H))],
                         apart, frames, titled_photos)
    collages = {p for p in pictures if p not in before}     # (photos, never a chart with an axis)
    pair_boxes = {u for _lg, _lb, u in pairs}
    pictures += sorted(pair_boxes)
    pictures += sorted(row_boxes)
    pictures += sorted(tuple(b) for b in icons)
    # a drawing's boxes of text are all its own: one running over its edge, filled like a box lying
    # wholly on it, is taken in (_callouts_into)
    grown = _callouts_into([p for p in pictures if tuple(p) in drawn_boxes], fills, text_blocks)
    if grown:
        drawn_boxes |= set(grown.values())
        pictures = [grown.get(tuple(p), p) for p in pictures]
    pieces = pages_mod.page_pieces(page, schema, n)
    # a drawn direction mark goes with the text block it touches on its line (it sits just
    # outside that block's box: "▲" | "12.0%")
    drawn = _drawn_mark_pieces(page, pieces)
    mark_of: dict[int, list] = {}
    for mp in drawn:
        def gap(b):
            bb = b["bbox"]
            on_line = bb[1] - 1 <= mp.baseline - mp.size * 0.3 <= bb[3] + 1
            return max(bb[0] - mp.x1, mp.x0 - bb[2], 0.0) if on_line else 1e9
        k = min(range(len(text_blocks)), key=lambda i: gap(text_blocks[i]), default=None)
        if k is not None and gap(text_blocks[k]) <= mp.size:
            mark_of.setdefault(k, []).append(mp)
    out: list[Element] = []
    on_picture: dict[int, list[Element]] = {}          # picture index -> the words set on it
    # tiles alike: the bars the page's texts sit on, each holding that one text (_alike_bar)
    bars = [pf for b in text_blocks for pf in [_panel_for(tuple(b["bbox"]), fills, outlines)]
            if pf and _only_text_on(pf[0], tuple(b["bbox"]), text_blocks)]
    for bi, blk in enumerate(text_blocks):
        bx = tuple(blk["bbox"])
        first = blk["lines"][0]["bbox"] if blk.get("lines") else bx
        mark = _mark_box(bx, (first[1], first[3]), marks)
        bullet = (mark[1] if mark else None) or blk.get("_bullet")
        panel = _panel_for(bx, fills, outlines) or _alike_bar(bx, fills, bars, text_blocks)
        # a block on a shape of a chart drawn with shapes (its trend arrow, a bar) is one of the
        # chart's words, not a label bar: it stays with the chart — and so for a chart the
        # extractor read from a picture, a shape drawn over it (the trend arrow under its values)
        if panel and any(_inside(bx, g, pad=1.0) and _inside(panel[0], g, pad=2.0) for g in [*drawn_boxes, *whole]):
            panel = None
        label = panel[1] if panel else None
        # a label bar or a bullet point is text, even where it overlaps a picture's box; a label
        # on a picture stays in the picture, and is kept as the picture's own words (its
        # labels), so the web page can carry them as text too
        # (a value or mark of a few characters on a badge of its own, set wholly inside a picture —
        # "30" on the green band of a picture of its words — is one of the picture's words too:
        # laid over it in place, never a stray line of its own away from the words round it)
        badge = label and len(blk_text(blk).strip()) <= SHORT_TEXT
        host = None if bullet or (label and not badge) else next(
            (k for k, p in enumerate(pictures) if (_inside(bx, p) if badge else _on_picture(bx, p)) and tuple(p) not in backdrops), None)
        # text too small for anyone to read (a chart's values hidden behind its bars, as the
        # extractor leaves them out: pdf.MIN_VISIBLE_PT) is no text of the page
        spans = [s for ln in blk["lines"] for s in ln["spans"] if s["text"].strip() and s["size"] >= MIN_VISIBLE_PT]
        if not spans:
            continue
        text = " ".join(" ".join(s["text"] for s in ln["spans"]).strip() for ln in blk["lines"]).strip()
        weight = {}
        for s in spans:
            key = (round(s["size"], 1), is_bold(s), s["color"])
            weight[key] = weight.get(key, 0) + len(s["text"])
        (size, bold, color), _ = max(weight.items(), key=lambda kv: kv[1])
        # some words bold, some not ("Invest in cutting-edge **product development**"): emphasis
        # inside a sentence, not a heading set in bold
        bold_chars = sum(n for (_, b, _), n in weight.items() if b)
        mixed = 0.1 < bold_chars / max(1, sum(weight.values())) < 0.9
        # lines set in two sizes, kept as one block ("Farmer" over a smaller "The Central Figure", a
        # value over its label: _split_type_runs, _value_over_label): a label, never a heading that
        # runs the name into the line under it (each line's size, that of most of its letters; a
        # note mark or a sign set smaller inside a line is no line of its own; two sizes a size step
        # apart, SIZE_STEP)
        line_sizes = set()
        for ln in blk["lines"]:
            per: dict[float, int] = {}
            for sp in ln["spans"]:
                if sp["text"].strip() and sp["size"] >= MIN_VISIBLE_PT:
                    per[round(sp["size"], 1)] = per.get(round(sp["size"], 1), 0) + len(sp["text"].strip())
            if per:
                line_sizes.add(max(per.items(), key=lambda kv: kv[1])[0])
        sized = bool(line_sizes) and max(line_sizes) >= SIZE_STEP * min(line_sizes)
        # the block's typeface, as one of the bundled faces (pages.face_for)
        fonts: dict[tuple, int] = {}
        for sp in spans:
            fonts[(sp["font"], sp["flags"])] = fonts.get((sp["font"], sp["flags"]), 0) + len(sp["text"])
        fname, fflags = max(fonts.items(), key=lambda kv: kv[1])[0]
        fam, fw, fit, _ = pages_mod.face_for(fname, fflags)
        mine = [p for p in pieces if _piece_in(p, bx)]
        # (on one of the block's own lines: a block whose box reaches round the label set beside its
        # last line — "33" beside "Platinum Rated Buildings" — never takes that label's words too)
        lines_at = [ln["bbox"] for ln in blk.get("lines", ())]
        if len(lines_at) > 1:
            mine = [p for p in mine if any(lb[0] - 1 <= (p.x0 + p.x1) / 2 <= lb[2] + 1
                                           and lb[1] - 1 <= p.baseline - p.size * 0.3 <= lb[3] + 1 for lb in lines_at)]
        mine += mark_of.get(bi, [])
        split = _value_over_label(mine, figures)
        if split:
            # a value set over its label ("69,446 cr." over "FY24 Gross Revenue"): the two stay
            # one block, the value set larger above the label, as the PDF stacks them
            # (each part in its own size against the block's, which is the size most of its
            # letters are set in: the web page sizes the block by that)
            top, rest, _ratio = split
            big, small = min(p.size for p in top), max(p.size for p in rest)
            html_ = (f'<span class="tv" style="font-size:{big / size:.2f}em">'
                     f'{_join(top, figures, bold=bold and not mixed, color=color, italic=fit, body=body)}</span> '
                     f'<span class="tl" style="font-size:{small / size:.2f}em">'
                     f'{_join(rest, figures, bold=bold and not mixed, color=color, italic=fit, body=body)}</span>')
        else:
            html_ = _join(mine, figures, bold=bold and not mixed, color=color, italic=fit, body=body)
        # every number printed in the block must have reached the HTML as a figure
        shown_digits = sum(len(_DIGIT.findall(figures[p.fid]["raw"])) for p in mine if p.fid)
        safe = len(_DIGIT.findall(text)) <= shown_digits and bool(mine)
        if not mine and _turned_label(blk, text, across_up):
            # a label set running up or down beside its box: its words are the page's text, as the
            # extractor reads them (pdf.text_layer_words), not a picture of them
            html_, safe = html.escape(text), True
        (out if host is None else on_picture.setdefault(host, [])).append(
            Element(f"t{len(out) + 1}" if host is None else f"l{host + 1}.{len(on_picture.get(host, [])) + 1}",
                    "text", bx, text=text, html=html_, size=size, bold=bold,
                    color=_hex(color), safe=safe, lines=len(blk["lines"]),
                    meta={k: v for k, v in (("bullet", bullet), ("bg", label), ("mixed", mixed), ("sized", sized),
                                            ("after_break", blk.get("_after_break")), ("item", blk.get("_item")),
                                            ("pitch", _pitch(blk["lines"])),
                                            ("unseen", all(unseen_span(s) for s in spans)),
                                            ("bg_box", tuple(panel[0]) if panel else None),
                                            ("mark_box", mark[0] if mark else None),
                                            ("face", pages_mod.face_class(fam, fw, fit))) if v}))
    # Many design-tool PDFs store each wrapped line of a paragraph as its own text object, so a
    # single sentence arrives as several blocks. Re-join them (within one column, same style)
    # into one paragraph element, so the web page reads as prose, not one line per row.
    # (each text's coloured card, if any, known before the joins: a card's paragraphs set a line
    # apart stay apart, _next_paragraph)
    early = _panels(fills, text_blocks, W, H)
    for e in out:
        pc = _panel_at(e.bbox, early, outlines) if e.kind == "text" and early else None
        if pc:
            e.meta["set_in"] = next(tuple(f) for pid, f, _c in early if pid == pc[0])
    texts = _join_wrapped(_join_node_labels(_badge_marks(_rows_across([e for e in out if e.kind == "text"])), nodes))
    _mark_furniture(texts, schema, n, H)
    for i, e in enumerate(texts, start=1):
        e.id = f"t{i}"
    out = texts
    n_text = len(out)
    # A chart, map or picture with its own title — a short line set directly over it, across no
    # other picture — is one unit with it: the title stays its heading, above it, wherever the
    # web page puts the picture.
    # A line of periods set directly under a picture ("Q2 FY22  Q2 FY25  Q2 FY27") is its axis:
    # one of the words set on it.
    for t in list(texts):
        # (a row of periods the PDF stores as one block, a line per label side by side, is one
        # line: the block is one line high)
        row = t.lines > 1 and t.bbox[3] - t.bbox[1] <= 1.5 * (t.size or 1.0)
        lh = (t.bbox[3] - t.bbox[1]) / (1 if row else max(1, t.lines))
        if (t.lines != 1 and not row) or not _axis_words(t.text):
            continue
        for k, p in enumerate(pictures):
            # (a part of the row may start a little above the picture's foot: the picture's box
            # runs into the row, or another part of the row was set on it first)
            if -lh <= t.bbox[1] - p[3] <= 1.5 * lh and p[0] - 2 <= t.bbox[0] and t.bbox[2] <= p[2] + 2 \
                    and tuple(p) not in backdrops and tuple(p) not in collages:
                on_picture.setdefault(k, []).append(t)
                pictures[k] = (p[0], p[1], p[2], max(p[3], t.bbox[3]))
                texts.remove(t)
                break
    # titles each underlined by the rule of the cell they head (_ruled_heads): never a caption of
    # the picture over them
    ruled = _ruled_heads(texts, _rules(page)) if pictures else {}
    # (only a grid of picture cells: RULED_MIN or more, every one holding a picture, as _mark_ruled
    # reads it — a page whose underlined lines head text too, a table's column names, is no such grid)
    held = [bool(_ruled_pictures(t, ruled, texts, pictures, H)) for t in texts if id(t) in ruled]
    if len(held) < RULED_MIN or not all(held):
        ruled = {}
    # (the frames drawn round pictures: a panel's title belongs to the picture in it)
    titles = _titles_over(pictures, texts, [tuple(b) for b in pdf_mod._boxes(page)],
                          {k for k, ws in on_picture.items() if ws})
    # a line in another full-width strip than the picture (the caption under the strip's last
    # item, just over the next strip's picture) is no title of it
    strips = _band_boxes(fills, W, H, pictures)

    def strip_of(b) -> int | None:
        cy = (b[1] + b[3]) / 2
        return next((k for k, s in enumerate(strips) if s[1] - 1 <= cy <= s[3] + 1), None)
    # (a row's label is named by its own words: no line over it titles it)
    titles = {k: t for k, t in titles.items() if strip_of(t.bbox) == strip_of(pictures[k]) and tuple(pictures[k]) not in row_boxes}
    skip = {k for k, p in enumerate(pictures) if tuple(p) in backdrops or tuple(p) in pair_boxes or tuple(p) in icons
            or tuple(p) in row_boxes
            or tuple(p) in drawn_boxes or any(_overlap(p, w) >= 0.5 * _area(w) for w in whole)
            or _area(p) >= PAGE_SIZED * W * H}
    largest = max((sp["size"] for b in text_blocks for ln in b.get("lines", ()) for sp in ln["spans"]
                   if sp["text"].strip()), default=0.0)
    # a line set between two pictures, nearer the one above (its caption) than the one below (as
    # its title), is the caption of the one above
    for k, t in list(titles.items()):
        # (the last line of a text set right above it — a caption's third line, set as its own
        # text — is that text's, never a title of the picture under it)
        if any(u is not t and u.kind == "text" and 0 <= t.bbox[1] - u.bbox[3] <= 0.5 * (u.bbox[3] - u.bbox[1]) / max(1, u.lines)
               and min(t.bbox[2], u.bbox[2]) - max(t.bbox[0], u.bbox[0]) > 0 for u in texts):
            del titles[k]
            continue
        under = _captions_under(pictures, [t], fills, skip | {k}, largest, texts)
        if any(t.bbox[1] - pictures[j][3] < pictures[k][1] - t.bbox[3] for j in under):
            del titles[k]
            continue
        # ...or one set level with the captions of the row above it (captions of a row sit on one
        # line), as that row's caption
        everyone = _captions_under(pictures, [u for u in texts if u is t or id(u) not in
                                              {id(x) for x in titles.values()}], fills, skip | {k}, largest)
        lt = (t.bbox[3] - t.bbox[1]) / max(1, t.lines)
        for j, cs in everyone.items():
            if cs[0] is t and any(j2 != j and cs2[0] is not t and abs(cs2[0].bbox[1] - t.bbox[1]) <= 0.5 * lt
                                  and min(pictures[j2][3], pictures[j][3]) - max(pictures[j2][1], pictures[j][1])
                                  >= 0.5 * min(pictures[j2][3] - pictures[j2][1], pictures[j][3] - pictures[j][1])
                                  for j2, cs2 in everyone.items()):
                del titles[k]
                break
    taken = {id(t) for t in titles.values()}
    texts = [e for e in texts if id(e) not in taken]
    for i, e in enumerate(texts, start=1):
        e.id = f"t{i}"
    out = texts
    n_text = len(out)
    # A picture's caption — the short text set directly under it (on a bar against it, or just
    # below it), within its width and in its panel — is one unit with it: shown under it as its
    # caption, wherever the web page puts the picture, never apart from it.
    # (words set on a photo — a tile's name on its own tile — are that photo's, never a caption;
    # nor is the page's own heading as the extractor read it — a slide title set under its photos)
    def _key(x: str) -> str:
        return " ".join(x.split()).casefold()
    heads = {_key(sec.get("heading_text") or "") for sec in schema.get("sections") or []
             if (sec.get("source") or {}).get("page") == n and sec.get("heading_text")}
    free = [t for t in texts if not any(_on_picture(t.bbox, ph) for ph in spots) and _key(t.text) not in heads
            and id(t) not in ruled]
    # (a name set beside its product is that product's, before any is read as the caption of the
    # product above it)
    beside = _captions_beside(pictures, free, fills, skip, largest)
    held = {id(t) for cs in beside.values() for t in cs}
    captions = _captions_under(pictures, [t for t in free if id(t) not in held], fills, skip | set(beside), largest)
    captions.update(beside)
    # a chart (drawn with shapes, or read from a picture) takes as its caption only a label bar
    # set under it ("Rapidly urbanising population" on its bar under the bars): its axis, legend
    # and notes under it are none
    charts = {k for k in skip if tuple(pictures[k]) not in backdrops and tuple(pictures[k]) not in pair_boxes
              and (tuple(pictures[k]) in drawn_boxes or any(_overlap(pictures[k], w) >= 0.5 * _area(w) for w in whole))
              and _area(pictures[k]) < PAGE_SIZED * W * H}
    if charts:
        held = {id(t) for cs in captions.values() for t in cs}
        bars = [t for t in texts if t.meta.get("bg_box") and id(t) not in held
                and not any(_on_picture(t.bbox, ph) for ph in spots)
                and not _heads_text(t.meta["bg_box"], [u.bbox for u in texts if u is not t])]
        for k, cs in _captions_under(pictures, bars, fills, set(range(len(pictures))) - charts, largest, texts).items():
            captions.setdefault(k, cs)
    taken = {id(t) for cs in captions.values() for t in cs}
    texts = [e for e in texts if id(e) not in taken]
    for i, e in enumerate(texts, start=1):
        e.id = f"t{i}"
    out = texts
    n_text = len(out)
    # (a picture is cut short of every caption's words too, as of the page's other text)
    cap_boxes = [c.bbox for cs in captions.values() for c in cs]
    for k, p in enumerate(pictures, start=1):
        # a caption set on two lines is one label; each caption is read whole, lines in order
        # (a wheel's segment holds one label: its lines, stacked in it, are joined first, as a
        # node's are — 'Multi' / 'Modal Transportation' — so the wheel is read round, segment by
        # segment)
        segs = [g for g in segments if _inside(g, tuple(p), pad=2.0)]
        labels = reading_order(_join_captions(_join_node_labels(on_picture.get(k - 1, []), segs) if segs
                                              else on_picture.get(k - 1, [])))
        # a word set inside a chart the extractor read (its name, axis, values) is the chart's:
        # shown once, in the chart's picture and its "Chart values" table, never also listed
        # under the picture as loose text
        for lb in labels:
            cx, cy = (lb.bbox[0] + lb.bbox[2]) / 2, (lb.bbox[1] + lb.bbox[3]) / 2
            if any(w[0] <= cx <= w[2] and w[1] <= cy <= w[3] for w in whole):
                lb.meta["in_chart"] = True
        meta = {"labels": labels} if labels else {}
        if k - 1 in titles:
            meta["title"] = titles[k - 1]
            titles[k - 1].id = f"p{k}t"
        if tuple(p) in backdrops:
            meta["backdrop"] = True                 # its words are the page's text, set apart
            out.append(Element(f"p{k}", "picture", tuple(p), meta=meta))
            continue
        if tuple(p) in pair_boxes:
            meta["pair"] = True                     # a picture and its label: one item
        if tuple(p) in row_boxes:
            meta["lrow"] = row_boxes[tuple(p)][:2]  # a row's label: one unit with the box beside it
        if k - 1 in captions:
            for j, c in enumerate(captions[k - 1], start=1):
                c.id = f"p{k}c{j}"
            meta["caption"] = captions[k - 1]       # the text set right under it, in reading order
        # a drawing of pieces is kept whole: its pieces are what it draws (a wheel's round rim
        # under a callout's words beside it is no edge to pull back), its own words are on it
        # (a picture filling the page — a photo under its panels — is never cut by a line at its
        # edge: the cut would run through a panel laid on it)
        whole_page = _area(p) >= PAGE_SIZED * W * H
        out.append(Element(f"p{k}", "picture", tuple(p) if drawing(p) or whole_page else
                           # (a point's box reaches back to its drawn bullet: a photo's crop beside a
                           # list stops short of the list's bullets, never shows them as specks on its edge)
                           _off_furniture(_trim(p, [_with_mark(e) for e in texts] + cap_boxes + _node_blocks(texts)),
                                          [] if labels else drawn_furniture.get(page.number, []), H),
                           meta=meta))
    _mark_tiles(out, fills)
    if timeline is not None:
        _mark_timeline(out, *timeline)
    # a grid of cells each headed by an underlined title (web_layout.ruled_cards)
    if len(ruled) >= RULED_MIN:
        _mark_ruled(out, [(e, None, ruled[id(e)]) for e in out if e.kind == "text" and id(e) in ruled]
                    + [(e.meta["title"], e, ruled[id(e.meta["title"])]) for e in out
                       if e.kind == "picture" and e.meta.get("title") is not None and id(e.meta["title"]) in ruled], H)
    # each row's box of text goes with its label (web_layout.label_row_cards)
    for k, i, f in row_boxes.values():
        for e in out:
            if e.kind == "text" and f[0] <= (e.bbox[0] + e.bbox[2]) / 2 <= f[2] and f[1] <= (e.bbox[1] + e.bbox[3]) / 2 <= f[3]:
                e.meta["lrow"] = (k, i)
                # (the row's box is the card it is shown in, not a label bar under its words)
                bg = e.meta.get("bg_box")
                if bg and all(abs(bg[j] - f[j]) <= 2.0 for j in range(4)):
                    e.meta.pop("bg", None)
                    e.meta.pop("bg_box", None)
    _mark_bands(out, fills, W, H)
    _mark_diagram(out, nodes, fills, W, H, frames)
    if fills and any(e.kind == "picture" and e.meta.get("labels") for e in out):
        _mark_keys(out, _connector_lines(page), fills)
    # a coloured card/section behind a group of text: tag its text so the web page paints it
    panels = _panels(fills, text_blocks, W, H)
    if panels:
        for e in out:
            if e.kind == "text":
                pc = _panel_at(e.bbox, panels, outlines)
                if pc:
                    e.meta["panel"] = pc
                    e.meta["panel_box"] = next(tuple(f) for pid, f, _c in panels if pid == pc[0])
        # a bold line set under other text in its card is that card's emphasis, not a heading
        # opening a section inside it (web_layout.heading_level): the card stays one unit
        for e in out:
            if e.kind == "text" and e.bold and e.meta.get("panel"):
                if any(o is not e and o.kind == "text" and o.meta.get("panel") == e.meta["panel"]
                       and o.bbox[3] <= e.bbox[1] + 1 for o in out):
                    e.meta["in_card"] = True
    # (an icon with no free item of its own — its words in a panel's card — says nothing its
    # card's text doesn't, and is left out as before)
    lone = _mark_icon_items(out, icons)
    out = [e for e in out if not any(e is x for x in lone)]
    # (a picture with its own title reads from where its title starts; tops within half a line are one row)
    # Each panel the PDF draws round its contents (a framed or filled box) is read whole.
    # (a frame larger than a box — up to PANEL_MAX_SHARE of the page — is a panel only when it is
    # a column's: taller than it is wide; a wide frame round a whole diagram is no column)
    # (...or one of framed columns: a frame with another frame standing beside it, level with it —
    # the left panel of a slide whose right half is two framed panels one over the other — is that
    # column's panel however wide it is)
    from app.extraction.pdf import BOX_MAX_SHARE, PANEL_MAX_SHARE, _boxes
    every_box = [tuple(b) for b in _boxes(page, PANEL_MAX_SHARE)]
    framed = drawn_frames(page)

    def beside_frame(b) -> bool:
        if not any(all(abs(f[k] - b[k]) <= 1.0 for k in range(4)) for f in framed):
            return False
        # (a column of text: two texts or more inside it, more than its pictures — a frame round
        # a chart and its title tab is that figure's, and stays out of it as before)
        texts = sum(1 for e in out if e.kind == "text" and _inside(e.bbox, b, pad=1.0))
        pics = sum(1 for e in out if e.kind == "picture" and _inside(e.bbox, b, pad=2.0))
        return texts >= 2 and texts > pics and any(
            (f[0] >= b[2] - 1.0 or f[2] <= b[0] + 1.0)
            and min(f[3], b[3]) - max(f[1], b[1]) >= 0.5 * min(f[3] - f[1], b[3] - b[1]) for f in framed)
    # (a group of tiles filled in one go as one outline, _fill_outlines, is a panel whatever its shape)
    whole_boxes = [b for b in every_box
                   if _area(b) <= BOX_MAX_SHARE * W * H or b[3] - b[1] >= b[2] - b[0] or beside_frame(b)
                   or tuple(round(v) for v in b[:4]) in outlines]
    out = panel_order(out, whole_boxes, outlines)
    # a drawn frame that holds all that lies in it (no element of the page outside it reaches into
    # its box) is read whole by the web page (web_layout._panels_whole): a chevron's box reaching
    # over the next chevron's pictures holds what its outline doesn't, so its members keep no
    # such promise
    for f in {e.meta.get("panel_frame") for e in out} - {None}:
        if not any(e.meta.get("panel_frame") != f and _overlap(e.bbox, f) > 1.0 for e in out):
            for e in out:
                if e.meta.get("panel_frame") == f:
                    e.meta["frame_whole"] = True
    # (a box no bigger than BOX_MAX_SHARE of the page, holding some of the page's text: each text
    # wholly in it is tagged with it, so the web page keeps its contents together —
    # web_layout.box_units; a row of text running across a shaded column is not in the column)
    for e in out:
        if e.kind == "text":
            held = [b for b in whole_boxes if _area(b) <= BOX_MAX_SHARE * W * H and _inside(e.bbox, b, pad=2.0)]
            if held:
                e.meta["in_box"] = min(held, key=_area)
    assert len([e for e in out if e.kind == "text"]) == n_text
    return _picture_panels(out, fills, W, H)


PANEL_FILLED = 0.5    # pictures covering more than this share of a panel fill it: the panel is their ground


def _covered(f: tuple, boxes: list[tuple], step: float = 4.0) -> float:
    """The share of box `f` that the boxes cover (their union, sampled every `step` points)."""
    nx, ny = max(1, int((f[2] - f[0]) / step)), max(1, int((f[3] - f[1]) / step))
    hit = 0
    for i in range(nx):
        x = f[0] + (i + 0.5) * (f[2] - f[0]) / nx
        for j in range(ny):
            y = f[1] + (j + 0.5) * (f[3] - f[1]) / ny
            hit += any(b[0] <= x <= b[2] and b[1] <= y <= b[3] for b in boxes)
    return hit / (nx * ny)


def _meets(a: tuple, b: tuple, gap: float = 2.0) -> bool:
    """Boxes `a` and `b` overlap or meet, within `gap` points (a crop pulled back a point from a
    word set on it: _trim)."""
    return a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3]


def _picture_panels(out: list[Element], fills: list[tuple], W: float, H: float) -> list[Element]:
    """A coloured panel the PDF fills behind a composed spread of pictures — photos with cut-outs
    and badges set over their edges, their names on ribbons laid on them (an annual report's
    "Certified crops like coffee" panel) — is ONE picture: the panel as printed, its names laid
    on it as text (its labels). Cut into its pieces the web page deals them out as separate
    cards, a badge apart from its photo, a ribbon apart from the photo it names.
    Such a panel (a fill of colour, PANEL_MIN_SHARE to PANEL_MAX_SHARE of the page) holds pictures
    that are composed on it — COLLAGE_MIN or more with two of them laid over each other, or a band:
    two or more side by side in one row (none over another) filling most of it (PANEL_FILLED) under one name at most (a
    brand's logo on its tint beside its photos, "Premium North Indian" under the logo) — spread over
    at least half of the panel each way; and
    every text in it is a short name set on one of them (meeting its box: a crop is pulled back
    from a word on it, _trim) or a caption of one of them. A panel holding a passage, a figure's
    title or a chart, or a few pictures set apart on its ground, is not one."""
    for f, colour in sorted(fills, key=lambda fc: -_area(fc[0])):
        if _lum(colour) > 0.95 or not (PANEL_MIN_SHARE * W * H <= _area(f) <= PANEL_MAX_SHARE * W * H):
            continue

        def inside(e: Element) -> bool:
            cx, cy = (e.bbox[0] + e.bbox[2]) / 2, (e.bbox[1] + e.bbox[3]) / 2
            return f[0] - 2 <= cx <= f[2] + 2 and f[1] - 2 <= cy <= f[3] + 2
        pics = [e for e in out if e.kind == "picture" and inside(e)]
        # (a chart's words stay with the chart and its "Chart values" table: no chart is merged)
        if len(pics) < 2 or any(e.meta.get(k) for e in pics for k in ("backdrop", "pair", "title", "lrow")) \
                or any(lb.meta.get("in_chart") for e in pics for lb in e.meta.get("labels") or []):
            continue
        # (a composed spread: pictures laid over each other — or pictures filling most of the panel,
        # a band of a logo on its tint beside its photos; never a few items set apart on a ground)
        laid_over = len(pics) >= COLLAGE_MIN and any(_overlap(a.bbox, b.bbox) > 0 for i, a in enumerate(pics)
                                                     for b in pics[i + 1:])
        # (a band: its pictures side by side in one row, each level with the others over half the
        # shorter one's height, under one name — the band's own; a row of products each under its
        # own name, or pictures stacked in rows, are items, not a band)
        named = [c for e in pics for c in (e.meta.get("caption") or [])]
        band = len(named) <= 1 and all(
            min(a.bbox[3], b.bbox[3]) - max(a.bbox[1], b.bbox[1]) >= 0.5 * min(a.bbox[3] - a.bbox[1], b.bbox[3] - b.bbox[1])
            and (a.bbox[2] <= b.bbox[0] or b.bbox[2] <= a.bbox[0])
            for i, a in enumerate(pics) for b in pics[i + 1:])
        if not laid_over and not (band and _covered(f, [e.bbox for e in pics]) > PANEL_FILLED):
            continue
        u = (min(e.bbox[0] for e in pics), min(e.bbox[1] for e in pics), max(e.bbox[2] for e in pics), max(e.bbox[3] for e in pics))
        if u[2] - u[0] < 0.5 * (f[2] - f[0]) or u[3] - u[1] < 0.5 * (f[3] - f[1]):
            continue
        texts = [e for e in out if e.kind == "text" and inside(e)]
        if any(t.lines > CAPTION_MAX_LINES or not any(_meets(tuple(t.meta.get("bg_box") or t.bbox), p.bbox) for p in pics)
               for t in texts):
            continue
        labels = [lb for e in pics for lb in (e.meta.get("labels") or []) + (e.meta.get("caption") or [])] + texts
        box = (min(f[0], u[0]), min(f[1], u[1]), max(f[2], u[2]), max(f[3], u[3]))
        whole = Element(pics[0].id, "picture", box, meta={"labels": reading_order(labels)} if labels else {})
        at = out.index(pics[0])
        gone = {id(e) for e in pics + texts}
        out = [e for e in out[:at] if id(e) not in gone] + [whole] + [e for e in out[at:] if id(e) not in gone]
    return out


def _words_key(text: str) -> str:
    return " ".join("".join(ch for ch in text.lower() if ch.isalnum() or ch.isspace()).split())


def _page_words_only(b: dict, placed: list[tuple], text_blocks: list[dict]) -> bool:
    """A chart block read from an image (no values: no points, no stats) whose region is a clipped
    image's whole placement, and whose every word is a block of the page's own text centred outside
    the part of the image the page shows (the caption under a photo whose hidden part runs under
    it): the photo and its caption, not a chart read from the photo."""
    if b.get("points") or b.get("stats") or b.get("from_table") or not b.get("texts"):
        return False
    bb = b["source"]["bbox"]
    shown = next((sh for pl, sh in placed if all(abs(pl[i] - bb[i]) <= 2 for i in range(4)) and sh != pl), None)
    if shown is None:
        return False
    blocks = [(t["bbox"], _words_key(blk_text(t))) for t in text_blocks]
    for runs in b["texts"]:
        want = _words_key(" ".join(r.get("t", "") for r in runs if isinstance(r, dict)))
        if not want or not any(want in k and not (shown[0] <= (tb[0] + tb[2]) / 2 <= shown[2]
                                                  and shown[1] <= (tb[1] + tb[3]) / 2 <= shown[3])
                               for tb, k in blocks):
            return False
    return True


def _off_furniture(pic: tuple, furniture: list[tuple], H: float) -> tuple:
    """A picture running down into the page's footer bar (a photo set to the page's foot, the
    slide's running bar drawn over its corner) is cut at the bar's top: the bar is page furniture,
    never part of the picture. Only a bar in the bottom band that the picture's foot runs into,
    and only when the cut keeps most of the picture (FURNITURE_KEEP). (A picture with words set
    on it is left whole by the caller: cut, its words would fill it and it would read as a box of text.)"""
    x0, y0, x1, y1 = pic
    for f in furniture:
        if f[1] >= H * (1 - FURNITURE_BAND) and f[1] < y1 <= f[3] + 2 and f[1] > y0 and min(f[2], x1) - max(f[0], x0) > 0 \
                and f[1] - y0 >= FURNITURE_KEEP * (y1 - y0):
            y1 = f[1]
    return (x0, y0, x1, y1)


FURNITURE_KEEP = 0.8     # a cut at the footer bar keeps this share of the picture's height or more


def _drawn_mark_pieces(page: pymupdf.Page, pieces: list) -> list:
    """A direction mark drawn as a triangle beside a value (pdf.drawn_marks) as a piece of text on
    the value's line, set like the value and in the mark's own colour, so "4452 cr. ▲12.0%" keeps
    its ▲."""
    from dataclasses import replace

    from app.extraction.pdf import drawn_marks
    vals = [p for p in pieces if p.fid or any(ch.isdigit() for ch in p.text)]
    if not vals:
        return []
    boxes = [(p.x0, p.baseline - 0.8 * p.size, p.x1, p.baseline + 0.2 * p.size) for p in vals]
    out = []
    for mark, b, colour in drawn_marks(page, boxes):
        near = min(vals, key=lambda p: min(abs(p.x0 - b[2]), abs(b[0] - p.x1)) + abs((p.baseline - 0.3 * p.size) - (b[1] + b[3]) / 2))
        out.append(replace(near, x0=b[0], x1=b[2], color=colour, text=mark, fid=None, chars=[]))
    return out


STACK_GAP_EM = 1.5     # a piece this close under another (in the smaller type) is stacked on it: a value over its label
ROW_CENTRE = 0.25      # pieces whose middles are this share of the shorter one's height apart stand on one row


def _order_box(e: Element) -> tuple:
    """Where an element sits for reading order: a picture with its own title from its title."""
    t = e.meta.get("title")
    if t is None:
        return e.bbox
    return (min(e.bbox[0], t.bbox[0]), min(e.bbox[1], t.bbox[1]), max(e.bbox[2], t.bbox[2]), max(e.bbox[3], t.bbox[3]))


def reading_order(els: list[Element]) -> list[Element]:
    """Elements in reading order: top to bottom, pieces starting at one height left to right —
    except that pieces stacked tight one under the other are read together, whatever starts
    beside them: a value and the label right under it, a picture and the caption under it, a
    caption's second line under its first. So "270 million" over "Person-days Employment …" in
    one tile is never read with the "61 Units …" label of the tile beside it, which starts a
    little lower.

    b is stacked under a when it starts under a's bottom within STACK_GAP_EM of the smaller
    type, overlaps half the narrower of the two across, and each is the only such piece for the
    other. Not when a and b are set alike and so are their neighbours on the same rows, one
    under the other (cells of a grid of rows: those are read across, row by row)."""
    n = len(els)
    if n < 2:
        return list(els)
    boxes = [_order_box(e) for e in els]

    def size(i: int) -> float:
        return els[i].size if els[i].kind == "text" and els[i].size else 0.0

    def under(i: int, j: int) -> bool:
        a, b = boxes[i], boxes[j]
        s = min((x for x in (size(i), size(j)) if x), default=0.0) or 10.0
        gap = b[1] - a[3]
        across = min(a[2], b[2]) - max(a[0], b[0])
        return b[1] > a[1] + 0.3 * s and -0.5 * s <= gap <= STACK_GAP_EM * s \
            and across >= 0.5 * min(a[2] - a[0], b[2] - b[0])

    def beside(i: int, side: int) -> int | None:
        """The nearest piece on i's row (tops within half a line) to its right (side 1) or left (-1)."""
        a = boxes[i]
        s = size(i) or 10.0
        cands = [k for k in range(n) if k != i and abs(boxes[k][1] - a[1]) <= 0.5 * s
                 and (boxes[k][0] >= a[2] - 1 if side > 0 else boxes[k][2] <= a[0] + 1)]
        return min(cands, key=lambda k: abs(boxes[k][0] - a[0]), default=None)

    def alike(i: int, j: int) -> bool:
        return els[i].kind == els[j].kind == "text" and abs(els[i].size - els[j].size) <= 1.0 and els[i].bold == els[j].bold

    below = {i: [j for j in range(n) if j != i and under(i, j)] for i in range(n)}
    above: dict[int, list[int]] = {j: [] for j in range(n)}
    for i, js in below.items():
        for j in js:
            above[j].append(i)
    nxt: dict[int, int] = {}
    for i in range(n):
        if len(below[i]) != 1:
            continue
        j = below[i][0]
        if len(above[j]) != 1:
            continue
        # (but bullet points stacked in columns — a box's brands three across, two deep — are a
        # list set in columns: each column read down, as a list is, never across its rows)
        if alike(i, j) and not (is_bullet(els[i]) and is_bullet(els[j])) and any(
                (c := beside(i, side)) is not None and (d := beside(j, side)) is not None
                and c != j and d != i and d in below.get(c, []) for side in (1, -1)):
            continue                                   # a grid's rows: read across
        # a line alone on its row over one picture of a row of pictures ("FMCG" over Foods,
        # Personal Care, Education) heads the row: read before the row, not as that one picture's
        if els[j].kind == "picture" and beside(i, 1) is None and beside(i, -1) is None \
                and any(beside(j, side) is not None and els[beside(j, side)].kind == "picture" for side in (1, -1)):
            continue
        # ...and so a line alone on its row over the middle one of a row of values set alike
        # ("Growing Urbanization" over "2010 31%" | "2021 35%" | "2031 40%"): it heads the whole
        # row, read before it left to right — never as the middle value's own title
        # (the line a name, no figure in it; the row's pieces each a value, a figure in each)
        if els[i].kind == els[j].kind == "text" and not _DIGIT.search(els[i].text) and _DIGIT.search(els[j].text) \
                and beside(i, 1) is None and beside(i, -1) is None \
                and all((c := beside(j, side)) is not None and alike(j, c) and _DIGIT.search(els[c].text) for side in (1, -1)):
            continue
        nxt[i] = j
    # a column of items set one a line (each next item starting after a break the PDF made, meta
    # "after_break", _item_after) is read together, item under item, as pieces stacked tight are
    items: dict[int, int] = {}
    for i in sorted(range(n), key=lambda i: boxes[i][1]):
        if i in nxt or els[i].kind != "text":
            continue
        j = _item_after(els[i], els)
        if j is not None and j not in set(nxt.values()):
            nxt[i] = items[i] = j
    heads = sorted((i for i in range(n) if i not in set(nxt.values())), key=lambda i: (boxes[i][1], boxes[i][0]))

    def line(i: int) -> float:
        """The type size a piece reads in: its own, or (a picture) that of the caption stacked on it."""
        k: int | None = i
        while k is not None:
            if size(k):
                return size(k)
            k = nxt.get(k)
        return 0.0
    # pieces whose tops lie within half a line of the first of them are one row, read left to
    # right (a label set a point or two lower than its values is still on their row)
    # ...or whose middles lie within a quarter of the shorter's height of each other: tiles of one
    # row set centred on a line ("12 / Future-ready Businesses" a little higher than "69,446 cr. /
    # FY24 Gross Revenue" beside it, as its icon is taller) are one row, read left to right
    # (the first item of a column of items set one a line stands where the whole column stands)
    def stack(i: int) -> tuple:
        b, k = list(boxes[i]), items.get(i)
        while k is not None:
            b = [min(b[0], boxes[k][0]), min(b[1], boxes[k][1]), max(b[2], boxes[k][2]), max(b[3], boxes[k][3])]
            k = items.get(k)
        return tuple(b)

    def centred(i: int, j: int) -> bool:
        a, b = stack(i), stack(j)
        return abs((a[1] + a[3]) - (b[1] + b[3])) / 2 <= ROW_CENTRE * min(a[3] - a[1], b[3] - b[1])
    rows: list[list[int]] = []
    for i in heads:
        if rows and (boxes[i][1] - boxes[rows[-1][0]][1] <= max(3.0, 0.5 * (line(rows[-1][0]) or 12.0))
                     or centred(i, rows[-1][0])):
            rows[-1].append(i)
        else:
            rows.append([i])
    heads = [i for r in rows for i in sorted(r, key=lambda i: boxes[i][0])]
    out: list[Element] = []
    seen: set[int] = set()
    for h in heads:
        k: int | None = h
        while k is not None and k not in seen:
            seen.add(k)
            out.append(els[k])
            k = nxt.get(k)
    out += [els[i] for i in range(n) if i not in seen]   # (never: a chain always has a head)
    return out


HEAD_GAP = 1.5          # a panel's head sits no further above its frame than this many of its type sizes


def _head_over_frame(box: tuple, els: list[Element], taken: set, frames: list) -> "Element | None":
    """The short heading set right over drawn frame `box` (panel_order): a text of a title's few
    words, not a point of a list, within the frame's width, its foot no further above the frame's
    top than HEAD_GAP of its size, nothing set between them; None as well when it stands over
    two frames side by side."""
    best = None
    cands: list = []
    for e in els:
        if id(e) in taken or e.kind != "text" or is_bullet(e) or len(e.text.split()) > TITLE_MAX_WORDS:
            continue
        if not (e.bbox[0] >= box[0] - 2 and e.bbox[2] <= box[2] + 2 and e.bbox[3] <= box[1] + 2
                and box[1] - e.bbox[3] <= HEAD_GAP * (e.size or 10.0)):
            continue
        if any(o is not e and o.bbox[1] >= e.bbox[3] - 1 and o.bbox[3] <= box[1] + 1
               and min(o.bbox[2], e.bbox[2]) > max(o.bbox[0], e.bbox[0]) for o in els):
            continue
        cands.append(e)
        if best is None or e.bbox[3] > best.bbox[3]:
            best = e
    # (one line of its own: texts side by side over the frame — a row of captions over a bar —
    # are no one's heading)
    if best is not None and any(c is not best and min(c.bbox[3], best.bbox[3]) - max(c.bbox[1], best.bbox[1]) > 0
                                for c in cands):
        return None
    if best is not None and any(f != box and best.bbox[0] < f[2] - 2 and best.bbox[2] > f[0] + 2
                                and best.bbox[3] - 2 <= f[1] <= box[1] + (best.size or 10.0)
                                and not _inside(f, box, pad=1.0) for f in frames):
        return None
    return best


def panel_order(els: list[Element], boxes: list[tuple], outlines: dict | None = None) -> list[Element]:
    """Elements in reading order with each drawn panel read whole (layout._panels_first, on the web
    page's elements): the outermost boxes holding two or more elements, and not all of them, are
    one block each. Blocks are read in bands down the page (pieces whose heights overlap are one
    band), a band cut down a panel's edge where every piece lies wholly on one side of it (panels
    side by side: the left one, then the right); a band no edge cuts reads as reading_order reads
    it, its panels opened up. Then each panel's own contents are read the same way. A grid of tiles, each its own panel,
    still reads row by row: its rows are bands.
    A panel drawn as an outline (`outlines`, _fill_outlines: a colour's group of tiles as one
    L-shaped fill) holds what its shape holds, not what its box does; such panels interlock (one's
    box runs under another's arm), so two of them cross only when they share an element, and a
    band holding them reads them whole, one after the other, by where each starts."""
    if len(els) < 3 or not boxes:
        return reading_order(els)

    def shaped(b) -> bool:
        return tuple(round(v) for v in b[:4]) in (outlines or {})

    def holds(e, b) -> bool:
        return layout._in_panel(e, b) and _in_outline((e.bbox[0] + e.bbox[2]) / 2, (e.bbox[1] + e.bbox[3]) / 2, b, outlines)
    held = []
    for b in boxes:
        ms = [e for e in els if holds(e, b)]
        # (a box that text runs out of doesn't hold its contents: no panel)
        if 2 <= len(ms) < len(els) and not any(
                not layout._in_panel(e, b) and e.kind == "text" and b[0] <= (e.bbox[0] + e.bbox[2]) / 2 <= b[2]
                and b[1] <= (e.bbox[1] + e.bbox[3]) / 2 <= b[3]
                and _in_outline((e.bbox[0] + e.bbox[2]) / 2, (e.bbox[1] + e.bbox[3]) / 2, b, outlines) for e in els):
            held.append((b, ms))
    # (a shape crossing a smaller panel's frame — a backdrop band running across the page's
    # columns — frames none of them: the columns' own frames are the panels)
    members = {tuple(b): {id(m) for m in ms} for b, ms in held}

    def crosses(a, b) -> bool:
        if shaped(a) and shaped(b):
            return bool(members.get(tuple(a), set()) & members.get(tuple(b), set()))
        return _overlap(a, b) > 0 and not _inside(a, b, pad=1.0) and not _inside(b, a, pad=1.0)
    held = [(b, ms) for b, ms in held if not any(crosses(b, c) and _area(c) < _area(b) for c, _ in held)]
    held.sort(key=lambda t: -_area(t[0]))
    units: list[Element] = []
    taken: set[int] = set()
    for b, ms in held:
        if any(id(m) in taken for m in ms) or any(_overlap(b, u.meta["box"]) > 0 and not (shaped(b) and shaped(u.meta["box"]))
                                                  for u in units):
            continue
        bb = (min([b[0]] + [m.bbox[0] for m in ms]), min([b[1]] + [m.bbox[1] for m in ms]),
              max([b[2]] + [m.bbox[2] for m in ms]), max([b[3]] + [m.bbox[3] for m in ms]))
        units.append(Element("", "panel", bb, meta={"box": b, "members": ms}))
        taken |= {id(m) for m in ms}
        # (each element keeps the outermost panel it is read in: the web page never runs a card
        # or a gallery across panels either, web_layout.xy_cut, ai_layout.caption_rows)
        for m in ms:
            m.meta.setdefault("panel_frame", tuple(b))
    if not units:
        return reading_order(els)
    # a short heading set right over a panel's frame, nothing between them, is the panel's head:
    # read with it, first (layout._heads_over: each column's name, then that column)
    frames = [u.meta["box"] for u in units]
    for u in units:
        h = _head_over_frame(u.meta["box"], els, taken, frames)
        if h is not None:
            u.meta["members"].insert(0, h)
            taken.add(id(h))
            u.bbox = (min(u.bbox[0], h.bbox[0]), h.bbox[1], max(u.bbox[2], h.bbox[2]), u.bbox[3])

    def cut(items: list[Element]) -> list[Element]:
        """Bands down the page, each cut at a panel's edge when it can be."""
        bands: list[list[Element]] = []
        bottom = None
        for e in sorted(items, key=lambda e: (e.bbox[1], e.bbox[3])):
            if bands and e.bbox[1] < bottom - 1:
                bands[-1].append(e)
                bottom = max(bottom, e.bbox[3])
            else:
                bands.append([e])
                bottom = e.bbox[3]
        out: list[Element] = []
        for band in bands:
            done = False
            if len(band) > 1:
                for u in sorted((x for x in band if x.kind == "panel"), key=lambda u: u.bbox[0]):
                    for x in (u.bbox[0], u.bbox[2]):
                        left = [e for e in band if e.bbox[2] <= x + 1]
                        right = [e for e in band if e.bbox[0] >= x - 1 and e not in left]
                        if left and right and len(left) + len(right) == len(band):
                            out += cut(left) + cut(right)
                            done = True
                            break
                    if done:
                        break
            if not done and sum(1 for e in band if e.kind == "panel" and shaped(e.meta["box"])) >= 2:
                # (outline panels interlocking in the band: each read whole, by where it starts)
                out += sorted(band, key=lambda e: (e.bbox[1], e.bbox[0]))
                done = True
            if not done:
                # (no panel edge parts this band — a picture or a line runs across the panels: it
                # reads as before, piece by piece, its panels opened up)
                flat = [m for e in band for m in (e.meta["members"] if e.kind == "panel" else [e])]
                out += reading_order(flat) if any(e.kind == "panel" for e in band) else \
                    (reading_order(band) if len(band) > 1 else band)
        return out
    out: list[Element] = []
    for e in cut([e for e in els if id(e) not in taken] + units):
        if e.kind == "panel":
            b = e.meta["box"]
            inner = [q for q in boxes if q != b and _inside(q, b, pad=1.0)]
            out += panel_order(e.meta["members"], inner, outlines)
        else:
            out.append(e)
    return out


TEXT_BOX_FILL = 0.5   # a text box drawn as an image is mostly its words: no stretch of it this share of its height or more is free of them and shows something


def _more_than_its_text(page: pymupdf.Page, box, text_blocks: list[dict]) -> bool:
    """An image holding more than the words set on it: the stretch of it above or below its lines,
    TEXT_BOX_FILL of its height or more, shows something (_shows: not a flat patch of one colour)
    — a photo under a caption set on its foot, a row of logos under a heading set on its top. A
    text box drawn as an image (its words on a plain shape) shows nothing beyond its words."""
    lines = [ln["bbox"] for t in text_blocks if _inside(t["bbox"], box) for ln in t["lines"]]
    if not lines:
        return False
    y0, y1 = min(lb[1] for lb in lines), max(lb[3] for lb in lines)
    h = box[3] - box[1]
    return any(r[3] - r[1] >= TEXT_BOX_FILL * h and _shows(page, r)
               for r in ((box[0], box[1], box[2], y0), (box[0], y1, box[2], box[3])))


def _lines_inside(box, text_blocks: list[dict]) -> list[list[str]]:
    """The words of each text line wholly inside `box`."""
    return ["".join(c["c"] for s in ln["spans"] for c in s.get("chars", [])).split() or
            " ".join(s.get("text", "") for s in ln["spans"]).split()
            for t in text_blocks if _inside(t["bbox"], box) for ln in t["lines"]]


def _join_wrapped(texts: list[Element], short: bool = True) -> list[Element]:
    """Merge text elements that are consecutive wrapped lines of ONE paragraph: directly
    below one another in the same column, same size/weight/colour/face, neither a bullet nor a
    label bar. Figures (data-fig) are preserved in reading order; unverified crops are never
    merged so they stay as crops."""
    items = list(texts)
    # (a line the PDF ended short starts a line of its own: _ends_short; a picture's own labels,
    # broken to fit their place on it, are joined whole however their lines end)
    reach = _reaches(items) if short else None
    # (the next item of a column set one a line, _reaches, starts after a break the PDF made, as a
    # piece of a block split by _split_short does: never joined back on to anything above it)
    for b in items:
        if reach and reach.get((id(b), "item")):
            b.meta["after_break"] = b.meta["item"] = True
    # a label set beside a figure larger than it, on the figure's row ("2X" | "Large scale
    # Programme on Doubling Farm Income"), is that figure's label: never the wrapped line of the
    # text above it ("Baareh Mahine Hariyali")
    valued = {id(b) for b in items if any(c is not b and _DIGIT.search(c.text) and len(c.text.split()) <= 2
                                          and c.size >= SIZE_STEP * b.size and c.bbox[2] <= b.bbox[0] + 1
                                          and b.bbox[0] - c.bbox[2] <= c.size
                                          and min(c.bbox[3], b.bbox[3]) - max(c.bbox[1], b.bbox[1]) >= 0.5 * (c.bbox[3] - c.bbox[1])
                                          for c in items)}
    changed = True
    while changed:
        changed = False
        for i, a in enumerate(items):
            best, gap = None, 1e9
            for j, b in enumerate(items):
                if i != j and id(b) not in valued and _wraps(a, b) and not (reach is not None and _ends_short(a, b, reach)):
                    g = b.bbox[1] - a.bbox[3]
                    if g < gap:
                        best, gap = j, g
            if best is not None:
                items[i] = _combine_text(a, items[best])
                items.pop(best)
                changed = True
                break
    return items


def _reaches(texts: list[Element]) -> dict[int, float]:
    """{id(text): how far right its block of lines reaches}: lines set one under the other at one
    left edge in one type size, each within one and a half lines of the one above, are one block
    (layout._measures, on the web page's text pieces)."""
    runs: list[list] = []
    for e in sorted(texts, key=lambda e: e.bbox[1]):
        size = e.size or 10.0
        run = next((r for r in reversed(runs) if _aligned(r[4][-1], e) and abs(r[1] - size) <= 0.5
                    and -0.3 * size <= e.bbox[1] - r[2] <= 1.5 * size), None)
        if run is None:
            run = [e.bbox[0], size, e.bbox[3], 0.0, []]
            runs.append(run)
        run[2], run[3] = e.bbox[3], max(run[3], e.bbox[2] - e.bbox[0])
        run[4].append(e)
    # the page's own pitch for a paragraph's wrapped lines, by type size (as _wrap_pitches, on the
    # pieces: the tightest step from one piece's foot to the next's, in a block, or a piece's own)
    pitches: dict[int, float] = {}
    for r in runs:
        for a, b in zip(r[4], r[4][1:]):
            step = b.bbox[3] - a.bbox[3] if b.lines == 1 else None
            if step is not None and step >= 0.7 * (b.size or 10.0):
                pitches[round(r[1])] = min(pitches.get(round(r[1]), step), step)
        for e in r[4]:
            if e.lines >= 2 and e.meta.get("pitch"):
                pitches[round(r[1])] = min(pitches.get(round(r[1]), e.meta["pitch"]), e.meta["pitch"])
    # (a block of one or two lines — a box's label broken to fit it — is no list of lines: never split)
    out = {}
    for r in runs:
        if len(r[4]) < SHORT_MIN_LINES:
            continue
        # the block's own line spacing: the tightest gap between two of its lines (a wrap)
        gaps = [b.bbox[1] - a.bbox[3] for a, b in zip(r[4], r[4][1:]) if b.bbox[1] - a.bbox[3] >= 0]
        for e in r[4]:
            out[id(e)] = r[3]
            out[(id(e), "gap")] = min(gaps) if gaps else None
        # a column of items set one a line, each line its own piece (_item_breaks; the first
        # word's width taken as its share of the line's characters)
        if all(e.lines == 1 for e in r[4]):
            rows = [(e.bbox, e.text, e.size or 10.0,
                     (e.bbox[2] - e.bbox[0]) * len(e.text.split()[0]) / len(e.text) if e.text.split() else 0.0, e.bbox[3])
                    for e in r[4]]
            for b, cut in zip(r[4][1:], _item_breaks(rows, pitches.get(round(r[1]))) or ()):
                if cut:
                    out[(id(b), "item")] = True
    return out


def _aligned(a, b) -> bool:
    """Two pieces (or two lines, as dicts) set at one left edge or centred on one axis."""
    ab, bb = (a.bbox, b.bbox) if hasattr(a, "bbox") and not isinstance(a, dict) else (a["bbox"], b["bbox"])
    size = getattr(b, "size", 0.0) or 10.0
    return abs(ab[0] - bb[0]) <= 0.5 * size or abs((ab[0] + ab[2]) - (bb[0] + bb[2])) / 2 <= 0.5 * size


SHORT_MIN_LINES = 3    # lines set one a line are told apart only in a block of this many lines: a label's two lines stay one label
PARA_GAP = 0.3         # a gap this share of a line wider than a block's wrapped lines' gap is a paragraph's space


def _ends_short(a: Element, b: Element, reach: dict[int, float]) -> bool:
    """a's last line ended short of its block's reach by more than b's first word (layout.short_line):
    the PDF broke the line there, so b is a line of its own, not a's next line."""
    words = b.text.split()
    if not words or id(b) not in reach or not _aligned(a, b):
        return False
    # a gap clearly wider than the block's tightest (PARA_GAP of a line more) is the space the PDF
    # sets between two paragraphs or items, not a wrap ("Water Stewardship" / "Afforestation" set
    # apart, "Benchmarked Energy &" / "Water Consumption" set close)
    tight = reach.get((id(b), "gap"))
    if tight is not None and b.bbox[1] - a.bbox[3] >= tight + PARA_GAP * (b.size or 10.0):
        return True
    per_line = max(1, len(b.text) // max(1, b.lines))           # the first line's characters, about
    first_w = (b.bbox[2] - b.bbox[0]) * min(per_line, len(" ".join(words[:2]))) / per_line
    # (measured in widths, so lines centred on one axis are judged as lines at one left edge are)
    widest = max(reach.get(id(a), 0.0), reach.get(id(b), 0.0), b.bbox[2] - b.bbox[0])
    return layout.short_line([a.meta.get("last_w", a.bbox[2] - a.bbox[0])], widest, first_w, b.text, b.size or 10.0, a.text)


def _rows_across(texts: list[Element]) -> list[Element]:
    """A small table set as loose lines — row names ("Revenue:" over "Results:") with a value
    beside each for every column ("+16%" | "+19%", "+28%" | "+31%") — read row by row: each row
    one element, its name then its values ("Revenue: +16% +19%"), so a value never loses its
    row's name (joined down the columns, the names would read "Revenue: Results:" and the values
    "+16% +28%"). Only for two rows or more, one under the other, each a name of words with no
    digit and the same number of values (digits, no word) on its row, the values of every row in
    the same columns, the rows stacked as tight as a paragraph's lines."""
    def value(e: Element) -> bool:
        return bool(_DIGIT.search(e.text)) and not layout._letters(e.text)

    def name(e: Element) -> bool:
        return layout._letters(e.text) and not _DIGIT.search(e.text) and e.lines == 1

    def on_row(a: Element, b: Element) -> bool:
        ca, cb = (a.bbox[1] + a.bbox[3]) / 2, (b.bbox[1] + b.bbox[3]) / 2
        return abs(ca - cb) <= 0.3 * min(a.bbox[3] - a.bbox[1], b.bbox[3] - b.bbox[1])

    rows = []
    for n in texts:
        if not (n.safe and name(n)):
            continue
        vals = sorted((v for v in texts if v is not n and v.safe and value(v) and v.bbox[0] >= n.bbox[2] - 1 and on_row(n, v)),
                      key=lambda v: v.bbox[0])
        # nothing but values between the name and its last value
        if vals and not any(t is not n and t not in vals and t.bbox[0] >= n.bbox[2] - 1 and t.bbox[2] <= vals[-1].bbox[2] + 1
                            and on_row(n, t) for t in texts):
            rows.append((n, vals))
    # rows of one table: stacked tight (each next row under the one before as a paragraph's next line
    # is, _wraps: so close that its pieces would be joined down the columns), their names in one
    # column, the same count of values, each value in the column of the one above. (Rows set
    # further apart are read across anyway: reading_order.)
    table: list[tuple] = []
    for n, vals in sorted(rows, key=lambda r: r[0].bbox[1]):
        if table:
            pn, pv = table[-1]
            lh = pn.bbox[3] - pn.bbox[1]
            size = max(n.size, pn.size) or 10.0
            if not (-0.6 * size <= n.bbox[1] - pn.bbox[3] <= 1.4 * size and abs(n.bbox[0] - pn.bbox[0]) <= lh and len(vals) == len(pv)
                    and all(min(a.bbox[2], b.bbox[2]) > max(a.bbox[0], b.bbox[0]) for a, b in zip(pv, vals))):
                if len(table) >= 2:
                    break
                table = []
        table.append((n, vals))
    if len(table) < 2:
        return texts
    merged: dict[int, Element] = {}
    drop: set[int] = set()
    for n, vals in table:
        e = n
        for v in vals:
            e = _combine_text(e, v)
            drop.add(id(v))
        e.meta["row"] = True
        merged[id(n)] = e
    return [merged.get(id(t), t) for t in texts if id(t) not in drop]


def _badge_marks(texts: list[Element]) -> list[Element]:
    """A number or letter set on a badge of its own (a filled circle or square, no wider than
    three times its height) right before a line of text on its row is that line's marker: "1",
    "2", "3" before "Education and Stationery Products"... The two are one element, the marker
    first, so the number is never left on a line of its own, away from the words it numbers.
    (Only a one-line neighbour starting within two type sizes of the badge.)"""
    def mid(e: Element) -> float:
        return (e.bbox[1] + e.bbox[3]) / 2

    out: dict[int, Element] = {}
    drop: set[int] = set()
    for b in texts:
        t, box = b.text.strip(), b.meta.get("bg_box")
        if not (b.meta.get("bg") and box and 0 < len(t) <= 2 and t.isalnum()
                and (box[2] - box[0]) <= 3 * (box[3] - box[1])):
            continue
        h = b.bbox[3] - b.bbox[1]
        near = [e for e in texts if e is not b and id(e) not in drop and id(e) not in out and e.lines == 1
                and not e.meta.get("bg") and 0 <= e.bbox[0] - box[2] <= 2 * max(b.size, e.size, 1.0)
                and abs(mid(e) - mid(b)) <= 0.5 * h]
        if not near:
            continue
        e = min(near, key=lambda x: x.bbox[0])
        out[id(e)] = Element(e.id, "text", (b.bbox[0], min(b.bbox[1], e.bbox[1]), e.bbox[2], max(b.bbox[3], e.bbox[3])),
                             text=f"{t} {e.text}", html=f"{b.html} {e.html}", size=e.size, bold=e.bold, color=e.color,
                             safe=b.safe and e.safe, lines=1, meta={**e.meta, "marker": t})
        drop.add(id(b))
    return [out.get(id(x), x) for x in texts if id(x) not in drop]


def _join_captions(labels: list[Element]) -> list[Element]:
    """The words set on a picture with each caption's wrapped lines joined ("River Sub-basin" /
    "Rejuvenation"), as _join_wrapped joins a paragraph's; a chart's numbers stay one a label."""
    words = [e for e in labels if layout._letters(e.text)]
    return _join_wrapped(words, short=False) + [e for e in labels if not layout._letters(e.text)]


def _wraps(a: Element, b: Element) -> bool:
    """b is the next wrapped line directly under a, in the same paragraph. Weight and face may
    differ (a paragraph can carry bold or differently-set phrases); size and colour must match,
    so a heading or a coloured label never merges into body text."""
    if not (a.safe and b.safe) or (is_bullet(b) and not _dash_goes_on(a, b)) or a.meta.get("bg") or b.meta.get("bg") \
            or a.meta.get("row") or b.meta.get("row") or b.meta.get("after_break"):
        return False
    if a.meta.get("node") != b.meta.get("node"):       # two boxes of a drawing, or a box and text outside it
        return False
    if kpi_line(a.text) and kpi_line(b.text):          # highlight lines stay one each
        return False
    if abs(a.size - b.size) > 1.0 or a.color != b.color:
        return False
    size = max(a.size, b.size) or 10.0
    # a bullet point's wrapped line hangs under its text, right of its mark ("▪ NY Cool Premium" /
    # "Sleeks"); a line at the mark's own edge is a paragraph of its own
    if is_bullet(a) and not (b.bbox[0] > a.bbox[0] + 0.3 * size and b.bbox[1] - a.bbox[3] <= 0.6 * size):
        return False
    gap = b.bbox[1] - a.bbox[3]                         # b starts below a's bottom
    # (or above it, where the type's line box is taller than its line spacing — a face with tall
    # ascenders and descenders set tight, each line's box overlapping the next — when b starts
    # inside the box of a's last line, LINE_STEP_MIN of the type size or more under its top, and
    # ends under a: the line after a's last. Each line's box, a's last and b's, is one line's:
    # at most LINE_BOX_MAX of the type size tall — never a column of a table's rows read as one)
    last_top = _last_line_top(a)
    tight = last_top is not None and b.bbox[3] > a.bbox[3] \
        and 0 < a.bbox[3] - last_top <= LINE_BOX_MAX * size \
        and (b.bbox[3] - b.bbox[1]) / max(1, b.lines) <= LINE_BOX_MAX * size \
        and LINE_STEP_MIN * size <= b.bbox[1] - last_top <= a.bbox[3] - last_top
    if not ((-0.6 * size <= gap or tight) and gap <= 1.4 * size) or b.bbox[1] < a.bbox[1] - 1:
        return False
    if _box_of_text(a) is not None and _box_of_text(a) == _box_of_text(b) and _next_paragraph(a, b):
        return False
    overlap = min(a.bbox[2], b.bbox[2]) - max(a.bbox[0], b.bbox[0])
    return overlap >= 0.5 * min(a.bbox[2] - a.bbox[0], b.bbox[2] - b.bbox[0])


BLANK_STEP = 0.5   # type sizes: a line set this much further down than its paragraph's spacing starts another
WIDEST_LEADING = 1.5  # type sizes: the widest top-to-top step between a paragraph's own lines
LINE_STEP_MIN = 0.5   # type sizes: the next line of a paragraph starts at least this far under the top of the line before
LINE_BOX_MAX = 2.0    # type sizes: one line's box is at most this tall (a face's ascenders and descenders with it)


def _box_of_text(e: Element):
    """The drawn box a text is set in: a diagram's node or a panel (meta), None for free text."""
    box = e.meta.get("node") or e.meta.get("set_in")
    return tuple(box) if box is not None else None


def _next_paragraph(a: Element, b: Element) -> bool:
    """`b`, under `a` in the same drawn box, is set further under a's last line than their
    paragraph's own line spacing (where one of them shows it — two lines or more) by BLANK_STEP of
    the type size: a line's space down, the box's next paragraph ("… manufacturing capability",
    then "Robust fibre sourcing linkages"), not a's next line. (Only in a box: running text in
    columns stays one block a column, so the columns are still read one after the other; and so
    does a box's running text, whose sentences end in a full stop: only phrases, set as a box's
    items, are told apart this way.)"""
    if a.text.rstrip().endswith((".", "!", "?")):
        return False
    size = max(a.size, b.size) or 10.0
    pitch = a.meta.get("pitch") or b.meta.get("pitch")
    if not pitch and a.lines == 1:
        # (two lines of one each, no spacing of their own to go by: a wrapped line is set at most
        # WIDEST_LEADING of the type size under the one above, top to top — "Well-established
        # player in the Industry" with "Installed Capacity: 4.8 lakh MT p.a." two lines down)
        pitch = WIDEST_LEADING * size
    return bool(pitch) and b.bbox[1] - (a.bbox[3] - size) > pitch + BLANK_STEP * size


def _pitch(lines: list[dict]) -> float | None:
    """A block's line spacing, top to top (the median step between its lines); None for one line."""
    tops = sorted(ln["bbox"][1] for ln in lines)
    steps = sorted(b - a for a, b in zip(tops, tops[1:]))
    return steps[len(steps) // 2] if steps else None


def _dash_goes_on(a: Element, b: Element) -> bool:
    """`b`, opened by a dash and going on in lower case ("– large market"), carries on the line
    above it, set at the same left edge and closing nothing ("Strong presence in North"): that
    line's phrase, not a list's point (as layout._dash_carries_on reads the PDF's lines)."""
    t = b.text.lstrip()
    above = a.text.rstrip()
    size = max(a.size, b.size) or 10.0
    return bool(t) and t[0] in "-‐‑‒–—―" and t[1:].lstrip()[:1].islower() and not is_bullet(a) and bool(above) \
        and not above.endswith((".", "!", "?", ":", ";", ",")) and abs(b.bbox[0] - a.bbox[0]) <= 0.5 * size


def _last_line_top(e: Element) -> float | None:
    """The top of a text's last line: its own top for one line, its first line's top and the
    block's line spacing for more, or where the joined line's own last line starts (_combine_text
    keeps it); None when not known."""
    if e.meta.get("last_top") is not None:
        return e.meta["last_top"]
    if e.lines <= 1:
        return e.bbox[1]
    pitch = e.meta.get("pitch")
    return e.bbox[1] + (e.lines - 1) * pitch if pitch else None


def _combine_text(a: Element, b: Element) -> Element:
    return Element(a.id, "text",
                   (min(a.bbox[0], b.bbox[0]), min(a.bbox[1], b.bbox[1]),
                    max(a.bbox[2], b.bbox[2]), max(a.bbox[3], b.bbox[3])),
                   text=f"{a.text} {b.text}".strip(), html=f"{a.html} {b.html}".strip(),
                   size=a.size, bold=a.bold, color=a.color, safe=True,
                   lines=a.lines + b.lines,
                   # a bold line joined with a plain one is a sentence with emphasis, not a heading
                   meta={**{k: v for k, v in a.meta.items() if k != "unseen"}, "last_w": b.meta.get("last_w", b.bbox[2] - b.bbox[0]),
                         # (the joined paragraph's line spacing: the one either shows, or the step between them)
                         "pitch": a.meta.get("pitch") or b.meta.get("pitch") or b.bbox[1] - (a.bbox[3] - (a.size or 10.0)),
                         **({"unseen": True} if a.meta.get("unseen") and b.meta.get("unseen") else {}),
                         **({"mixed": True} if a.bold != b.bold or b.meta.get("mixed") else {}),
                         # (where the joined text's last line starts: b's last line, _last_line_top)
                         "last_top": _last_line_top(b)})


def _trim(pic: tuple, texts: list[tuple]) -> tuple:
    """A picture's crop never shows words that are also set as text: an edge that runs
    into a text block is pulled back to clear it — the
    side that keeps more of the picture. A trim that would leave less than a third of the
    picture is not made.

    Only a line at the picture's edge is trimmed away. A line set inside the picture with more
    of the picture beyond it (a number on a badge in a banner whose drawn captions run on under
    it) is no edge: a cut there would slice through the picture's own drawing and words, so the
    picture is kept whole and the line is shown on it."""
    x0, y0, x1, y1 = pic
    for t in texts:
        if _overlap(t, (x0, y0, x1, y1)) <= 0:
            continue
        options = [(x0, y0, x1, min(y1, t[1] - 1)) if (t[1] + t[3]) / 2 > (y0 + y1) / 2 else (x0, max(y0, t[3] + 1), x1, y1),
                   (x0, y0, min(x1, t[0] - 1), y1) if (t[0] + t[2]) / 2 > (x0 + x1) / 2 else (max(x0, t[2] + 1), y0, x1, y1)]
        if min(t[2], x1) - max(t[0], x0) >= 0.9 * (t[2] - t[0]):
            options = options[:1]                  # text lying across the picture: trim top or bottom
        best = max(options, key=lambda o: max(0.0, o[2] - o[0]) * max(0.0, o[3] - o[1]))
        # how much of the picture lies past the line on the side the cut drops: more than two of
        # the line's heights (room for a margin, not for more drawing) means the line sits inside
        past = max(best[1] - y0 - (t[3] - t[1]), y1 - best[3] - (t[3] - t[1]),
                   best[0] - x0 - (t[2] - t[0]), x1 - best[2] - (t[2] - t[0]))
        if past > 2 * (t[3] - t[1]):
            continue
        if (best[2] - best[0]) * (best[3] - best[1]) >= (pic[2] - pic[0]) * (pic[3] - pic[1]) / 3 and best[2] > best[0] and best[3] > best[1]:
            x0, y0, x1, y1 = best
    return (x0, y0, x1, y1)


def _rgb_hex(c) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v * 255))):02x}" for v in c[:3])


def _drawn(page: pymupdf.Page) -> tuple[list[tuple], list[tuple]]:
    """(bullet marks, filled panels) the design drew: bullet points as small filled
    shapes, and filled bars/boxes text sits on (a coloured label bar). Each with its
    colour as #rrggbb."""
    marks, fills = [], []
    W, H = page.rect.width, page.rect.height
    try:
        for r, fill, *_ in page_paths(page):
            if fill is None:
                continue
            if 1.5 <= r.width <= 7 and 1.5 <= r.height <= 7 and abs(r.width - r.height) <= 1.5:
                marks.append(((r.x0, r.y0, r.x1, r.y1), _rgb_hex(fill)))
            elif r.width >= 12 and r.height >= 6 and r.width * r.height < 0.85 * W * H:
                # label bars and group panels alike; _panel_for and _panels sort them out
                fills.append(((r.x0, r.y0, r.x1, r.y1), _rgb_hex(fill)))
    except Exception:  # noqa: BLE001 - nothing found is a safe answer
        pass
    return marks, fills


def _piece_in(p, bx: tuple) -> bool:
    """A piece of text (pages.page_pieces) is set in block box `bx`: its middle across within the
    box, its body (a little above its baseline) within the box's height — and its baseline too: a
    piece whose baseline lies below the box belongs to a line under it (a title set large reaches
    down to its descent, and the first line of a passage set tight under it has its middle inside
    that box — "To create future-forward categories, …" taken into "Agri Business: Expanding to
    New Horizons" as a tiny second line)."""
    return bx[0] - 1 <= (p.x0 + p.x1) / 2 <= bx[2] + 1 and bx[1] - 1 <= p.baseline - p.size * 0.3 <= bx[3] + 1 \
        and p.baseline <= bx[3] + 1


def _mark_for(bx: tuple, first_line: tuple, marks: list[tuple]) -> str | None:
    """The colour of the bullet drawn just before a block's first line, if any."""
    m = _mark_box(bx, first_line, marks)
    return m[1] if m else None


def _mark_box(bx: tuple, first_line: tuple, marks: list[tuple]) -> tuple | None:
    """(box, colour) of the bullet drawn just before a block's first line (_mark_for), if any."""
    ly0, ly1 = first_line
    for m, colour in marks:
        if bx[0] - 16 <= m[2] <= bx[0] + 1 and ly0 - 2 <= (m[1] + m[3]) / 2 <= ly1 + 2:
            return tuple(m), colour
    return None


def _with_mark(e: "Element") -> tuple:
    """A text's box with the bullet drawn before it (meta "mark_box"): the item reaches from its mark."""
    m = e.meta.get("mark_box")
    if not m:
        return tuple(e.bbox)
    return (min(e.bbox[0], m[0]), min(e.bbox[1], m[1]), max(e.bbox[2], m[2]), max(e.bbox[3], m[3]))


TILE_ALIKE = 1.0   # points: two fills this close in width and height (and of one colour) are tiles alike


def _only_text_on(f: tuple, bx: tuple, text_blocks: list[dict]) -> bool:
    """`bx` is the only text set on fill `f` (no other text block's middle on it)."""
    return not any(tuple(t["bbox"]) != bx and f[0] <= (t["bbox"][0] + t["bbox"][2]) / 2 <= f[2]
                   and f[1] <= (t["bbox"][1] + t["bbox"][3]) / 2 <= f[3] for t in text_blocks)


def _alike_bar(bx: tuple, fills: list[tuple], bars: list[tuple], text_blocks: list[dict]) -> tuple | None:
    """A tile like the bars other texts sit on (_panel_for) — a fill of the same colour and size
    (within TILE_ALIKE), holding this text alone, the text within it across and its middle on it:
    the tile's label, though a single short line ("Digital" on the tile beside "Multiple Drivers
    of Growth" set over two lines) is too short for the tile to pass as a bar of its own. A grid of
    tiles sets each label the same way."""
    cx, cy = (bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2
    for f, colour in fills:
        if not (f[0] - 1 <= bx[0] and bx[2] <= f[2] + 2 and f[1] <= cy <= f[3] and f[0] <= cx <= f[2]):
            continue
        if any(c == colour and abs((g[2] - g[0]) - (f[2] - f[0])) <= TILE_ALIKE and abs((g[3] - g[1]) - (f[3] - f[1])) <= TILE_ALIKE
               for g, c in bars) and _only_text_on(f, bx, text_blocks):
            return (f, colour)
    return None


def _panel_for(bx: tuple, fills: list[tuple], outlines: dict | None = None) -> tuple | None:
    """The fill of a bar the text sits on (a label), when it is a bar for this text — not a
    big panel holding many lines, nor a shape the text only stands in the box of (beside an arm
    of an outline: _fill_outlines). White and near-white fills are no label."""
    h = bx[3] - bx[1]
    best = None
    for f, colour in fills:
        if not _in_outline((bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2, f, outlines):
            continue
        # the text on the bar: within it across, its middle on it, most of its height on it
        # (a text box's descent often pokes out below a tight bar)
        cy = (bx[1] + bx[3]) / 2
        on = min(bx[3], f[3]) - max(bx[1], f[1])
        if not (f[0] - 1 <= bx[0] and bx[2] <= f[2] + 2 and f[1] - 2 <= cy <= f[3] + 2 and on >= 0.6 * h) \
                or (f[3] - f[1]) > max(3.2 * h, 24):
            continue
        if _lum(colour) > 0.92:
            continue
        if best is None or (f[2] - f[0]) * (f[3] - f[1]) < (best[0][2] - best[0][0]) * (best[0][3] - best[0][1]):
            best = (f, colour)
    return best if best else None


# A fill larger than a one-line label bar that sits behind a group of text — a coloured card or
# a section's background. The web page paints these so a colour-blocked PDF page doesn't flatten
# into plain white. Near-white fills carry no colour worth showing; a near-full-page fill is the
# page background, not a panel.
PANEL_MIN_SHARE = 0.015
PANEL_MAX_SHARE = 0.85


def _panels(fills: list[tuple], text_blocks: list[dict], W: float, H: float) -> list[tuple]:
    """(id, bbox, colour) for the colour panels behind grouped content, smallest first so the
    most specific panel wins when they nest (an inner card inside an outer section)."""
    cand = []
    for z, (f, colour) in enumerate(fills):
        area = (f[2] - f[0]) * (f[3] - f[1])
        if not (PANEL_MIN_SHARE * W * H <= area <= PANEL_MAX_SHARE * W * H):
            continue
        if _lum(colour) > 0.95:                     # no colour worth painting
            continue
        if _cut_to_tile(f, colour, fills[:z]):
            continue
        inside = sum(1 for t in text_blocks if _inside(t["bbox"], f, pad=2.0))
        if inside >= 2 or (inside >= 1 and area >= 0.05 * W * H):
            cand.append((f, colour))
    cand.sort(key=lambda fc: (fc[0][2] - fc[0][0]) * (fc[0][3] - fc[0][1]))
    kept: list[tuple] = []
    for f, colour in cand:
        area = (f[2] - f[0]) * (f[3] - f[1])
        if any(_overlap(f, g) >= 0.85 * area for g, _ in kept):
            continue                                # a near-duplicate of a panel already kept
        kept.append((f, colour))
    kept = _seen_parts(kept, [f for f, _c in fills])
    return [(i, f, colour) for i, (f, colour) in enumerate(kept)]


TILE_OVERLAP = 0.25      # a shape over this share of a same-coloured fill painted before it, past both its sides: its decoration


def _cut_to_tile(f: tuple, colour: str, before: list[tuple]) -> bool:
    """A shape painted over a fill of its own colour drawn before it — over a good part of that
    fill (TILE_OVERLAP of it or more) but sticking out past both its sides, neither holding the
    other (a big circle laid on a photo's coloured tile) — is that tile's decoration, cut to the
    tile: the box it reports runs far past what the page shows of it, so it frames no text as a
    panel."""
    for g, c in before:
        if c.lower() != colour.lower() or _inside(g, f, pad=1.0) or _inside(f, g, pad=1.0):
            continue
        # (past the tile on both sides, across or down: a shape bigger than its tile — stripes of
        # a table, set to the same edges, are no such thing)
        if not (f[0] < g[0] - SPAN_PAD and f[2] > g[2] + SPAN_PAD) and not (f[1] < g[1] - SPAN_PAD and f[3] > g[3] + SPAN_PAD):
            continue
        ga = (g[2] - g[0]) * (g[3] - g[1])
        if ga > 0 and _overlap(f, g) >= TILE_OVERLAP * ga:
            return True
    return False


SPAN_PAD = 2.0           # pt: a panel painted over another reaches across it when within this of both its sides
SEEN_MIN = 0.5           # a panel cut back by the band painted over its edge keeps at least this share of its height


def _seen_parts(kept: list[tuple], order: list[tuple]) -> list[tuple]:
    """Each panel cut back to the part of it the page shows: coloured bands stacked down a page
    and laid one over the next (an "Inputs" band whose foot the "Business Activities" band is
    painted over, which in turn is painted over the "Outcomes" band's head) each show only up to
    the edge of the band painted over them, so a line in the overlap is in the band drawn there,
    never in the one hidden under it. Only a panel painted later (`order`: the page's fills in the
    order the PDF paints them) in another colour (one of the same colour shows no edge over it),
    set to the same margin (its left or its right edge on the other's, within SPAN_PAD: bands of
    one column, not a shape cut to a photo's tile), that reaches across the other's whole width and
    runs past its top or its foot cuts it: a card or header strip drawn inside a panel, or a panel
    beside it, cuts nothing; nor does one painted over most of it (less than SEEN_MIN of it left
    to see). Sorted smallest first again."""
    def z(f: tuple) -> int:
        return next((i for i, g in enumerate(order) if g == f), -1)
    out = []
    for f, colour in kept:
        x0, y0, x1, y1 = f
        for g, c in kept:
            if g is f or c.lower() == colour.lower() or z(g) <= z(f) or g[0] > x0 + SPAN_PAD or g[2] < x1 - SPAN_PAD \
                    or (abs(g[0] - x0) > SPAN_PAD and abs(g[2] - x1) > SPAN_PAD):
                continue
            # (a band laid over the other's edge lies mostly beyond it: more of it past that edge
            # than over the other — a stripe set a little lower than the one under it is a layer)
            if y0 < g[1] < y1 < g[3] and g[3] - f[3] > f[3] - g[1]:    # over its foot: it shows down to g's top
                y1 = min(y1, g[1])
            elif g[1] < y0 < g[3] < y1 and f[1] - g[1] > g[3] - f[1]:  # over its head: it shows from g's foot
                y0 = max(y0, g[3])
        # (a band laid over another's edge hides an edge strip of it: one painted over most of it —
        # a table's row stripes drawn as two shapes, a column's header over its body — is a layer of
        # one drawing, not a band over the next one)
        out.append(((x0, y0, x1, y1) if y1 - y0 >= SEEN_MIN * (f[3] - f[1]) else f, colour))
    out.sort(key=lambda fc: (fc[0][2] - fc[0][0]) * (fc[0][3] - fc[0][1]))
    return out


# A filled outline covering less than this share of its box is no box: its shape decides what it holds
OUTLINE_SHARE = 0.9


def _fill_outlines(page: pymupdf.Page) -> dict[tuple, list]:
    """{box rounded to the point: its edges} of each filled path drawn as outlines of lines and
    curves (no rectangles) covering clearly less of its box than the box does (OUTLINE_SHARE): a
    group of tiles filled in one go as one L-shaped outline, whose box takes in what is set beside
    its arms — a tile of another group, the page's title. Each edge a pair of points (a curve by
    its chord: a rounded corner). Streamed with callback= (a page of artwork never built at once)."""
    out: dict[tuple, list] = {}
    m = pdf_mod.upright(page)

    def pt(p) -> tuple:
        q = pymupdf.Point(p) if m is None else pymupdf.Point(p) * m
        return (q.x, q.y)

    def take(d: dict) -> None:
        items = d.get("items") or []
        if not d.get("fill") or len(items) < 6 or any(it[0] not in ("l", "c") for it in items):
            return
        edges, area, ring = [], 0.0, []
        for it in items + [None]:
            a, b = (pt(it[1]), pt(it[-1])) if it else (None, None)
            # (a subpath ends where the next one doesn't start at its end: closed back to its start)
            if ring and (it is None or abs(a[0] - ring[-1][0]) > 0.01 or abs(a[1] - ring[-1][1]) > 0.01):
                edges += list(zip(ring, ring[1:] + ring[:1]))
                area += abs(sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(ring, ring[1:] + ring[:1]))) / 2
                ring = []
            if it is not None:
                ring += ([a] if not ring else []) + [b]
        r = pymupdf.Rect(d["rect"]) if m is None else pymupdf.Rect(d["rect"]) * m
        if r.width * r.height > 0 and area < OUTLINE_SHARE * r.width * r.height:
            out[tuple(round(v) for v in (r.x0, r.y0, r.x1, r.y1))] = edges
    try:
        page.get_cdrawings(callback=take)
    except Exception:  # noqa: BLE001 - no outlines: boxes decide, as before
        return {}
    return out


def _in_outline(x: float, y: float, f: tuple, outlines: dict | None) -> bool:
    """The point lies inside fill `f`'s drawn shape (_fill_outlines: crossings of a ray to the
    right, odd inside); a fill with no outline of its own is its box."""
    edges = (outlines or {}).get(tuple(round(v) for v in f[:4]))
    if not edges:
        return True
    inside = False
    for (x0, y0), (x1, y1) in edges:
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    return inside


def _panel_at(bbox: tuple, panels: list[tuple], outlines: dict | None = None) -> tuple | None:
    """The (id, colour) of the smallest panel whose box contains this element's centre (and whose
    drawn shape does, for a panel drawn as an outline: _fill_outlines). A label
    centred on the edge two stacked panels share (a band's tab set on its top border) is the one
    below's: it heads the band it opens, never closes the one above."""
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    hits = [(pid, f, colour) for pid, f, colour in panels  # smallest first: the first hit is the tightest
            if f[0] - 2 <= cx <= f[2] + 2 and f[1] - 2 <= cy <= f[3] + 2 and _in_outline(cx, cy, f, outlines)]
    if not hits:
        return None
    pid, f, colour = hits[0]
    if abs(cy - f[3]) <= 2:
        below = next((h for h in hits[1:] if abs(cy - h[1][1]) <= 2 and abs(h[1][1] - f[3]) <= 2), None)
        if below is not None:
            pid, f, colour = below
    return (pid, colour)


def _lum(colour: str) -> float:
    r, g, b = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _split_columns(blocks: list[dict], *, fills: list[tuple] = (), pictures: list = ()) -> list[dict]:
    """A one-line block whose words sit far apart ("MISSION    VISION    VALUES") is really
    several headings set in columns: one block per word group. Works on character
    positions (rawdict), since such a line is often a single span padded with spaces.
    Lines of one block set in separate boxes or columns side by side are split first
    (_side_by_side), judged with the page's fills and with what is set around the block (its
    other text lines and `pictures`)."""
    out = []
    around = [(tuple(ln["bbox"]), id(b)) for b in blocks for ln in b.get("lines", [])] + \
        [(tuple(p), None) for p in pictures]
    blocks = [sb for b in blocks for sb in _side_by_side(b, fills=fills, around=around)]
    pitches = _wrap_pitches(blocks)
    blocks = [nb for sb in blocks for pb in _split_bullets(sb) for nb in _split_short(pb, pitches)]
    for b in blocks:
        if len(b["lines"]) != 1:
            out.append(_with_text(b))
            continue
        line = b["lines"][0]
        chars = [(c, sp) for sp in line["spans"] for c in sp["chars"]]
        groups: list[list[tuple[dict, dict]]] = []
        last = None
        for c, sp in chars:
            if c["c"].isspace():
                continue
            if groups and last is not None and c["bbox"][0] - last["bbox"][2] <= COLUMN_GAP_EM * sp["size"]:
                groups[-1].append((c, sp))
            else:
                groups.append([(c, sp)])
            last = c
        if len(groups) <= 1:
            out.append(_with_text(b))
            continue
        for g in groups:
            bbox = (min(c["bbox"][0] for c, _ in g), min(c["bbox"][1] for c, _ in g),
                    max(c["bbox"][2] for c, _ in g), max(c["bbox"][3] for c, _ in g))
            # rebuild the group's text with its own spaces (gaps wider than a third of a size)
            text, prev = "", None
            for c, sp in g:
                if prev is not None and c["bbox"][0] - prev["bbox"][2] > 0.25 * sp["size"]:
                    text += " "
                text += c["c"]
                prev = c
            sp0 = g[0][1]
            span = {**sp0, "text": text, "bbox": bbox}
            out.append({**b, "bbox": bbox, "lines": [{**line, "spans": [span], "bbox": bbox}]})
    return out


def _split_bullets(b: dict) -> list[dict]:
    """A block whose lines each open with a bullet mark ("― Robust GMV growth …" / "― Network
    extended to …") holds one list item a line: a line that opens with a mark starts a block of
    its own, so each item stays its own element (its wrapped lines stay with it)."""
    lines = b["lines"]
    if len(lines) < 2:
        return [b]
    parts: list[list[dict]] = [[]]
    for ln in lines:
        if parts[-1] and lead_list_mark(_line_text(ln)):
            parts.append([])
        parts[-1].append(ln)
    if len(parts) == 1:
        return [b]
    return [{**b, "lines": pl, "bbox": (min(l["bbox"][0] for l in pl), min(l["bbox"][1] for l in pl),
                                        max(l["bbox"][2] for l in pl), max(l["bbox"][3] for l in pl))} for pl in parts]


def _mark_only(text: str) -> bool:
    """A line that is nothing but a list mark ("⁻", "•", "–")."""
    t = text.strip()
    return bool(t) and all(list_mark(ch) or ch.isspace() for ch in t)


def _mark_columns(blocks: list[dict]) -> list[dict]:
    """List marks the PDF sets as a text block of their own, a column of bare marks ("⁻" / "⁻" /
    "⁻") beside the block holding the points' text: each mark opens the line it stands on, so the
    text block is cut into one point per mark (each a bullet point: "_bullet"), and the column of
    marks, said by the points now, is dropped. A mark with no line beside it stays as it is."""
    out = [b for b in blocks]
    for mb in [b for b in blocks if b.get("lines") and all(_mark_only(_line_text(ln)) for ln in b["lines"])]:
        starts: dict[int, dict[int, str]] = {}
        placed = 0
        for ml in mb["lines"]:
            colour = _hex(next((sp.get("color") or 0 for sp in ml["spans"] if (sp.get("text") or "x").strip()), 0))
            size = _text_size(ml) or 10.0
            my = (ml["bbox"][1] + ml["bbox"][3]) / 2
            for k, tb in enumerate(out):
                if tb is mb or not tb.get("lines"):
                    continue
                hit = next((i for i, ln in enumerate(tb["lines"]) if abs((ln["bbox"][1] + ln["bbox"][3]) / 2 - my) <= 0.5 * size
                            and 0 <= ln["bbox"][0] - ml["bbox"][2] <= 3 * size), None)
                if hit is not None:
                    starts.setdefault(k, {})[hit] = colour
                    placed += 1
                    break
        if placed != len(mb["lines"]):
            continue                          # (not every mark opens a line: leave them as they are)
        new: list[dict] = []
        for k, tb in enumerate(out):
            if tb is mb:
                continue
            if k not in starts:
                new.append(tb)
                continue
            cuts = sorted(set(starts[k]) | {0})
            for a, z in zip(cuts, cuts[1:] + [len(tb["lines"])]):
                ls = tb["lines"][a:z]
                if not ls:
                    continue
                piece = {**tb, "lines": ls, "bbox": (min(l["bbox"][0] for l in ls), min(l["bbox"][1] for l in ls),
                                                     max(l["bbox"][2] for l in ls), max(l["bbox"][3] for l in ls))}
                if a in starts[k]:
                    piece["_bullet"] = starts[k][a]          # the mark's own colour
                new.append(piece)
        out = new
    return out


def _drawn_mark_cuts(blocks: list[dict], marks: list[tuple]) -> list[dict]:
    """Bullets the design drew as small shapes (dots, squares: _drawn) standing before lines of
    one text block, its first line among them ("• FoodiesOnly" / "• Happy Tummy" / "• Once Upon
    a Time" / "by Candyman" …): each marked line opens a point of its own (a "_bullet" piece in
    its mark's colour), the unmarked lines are the wrap of the point above. A block with fewer
    than two marked lines is left as it is (_mark_for still reads a mark before its first line)."""
    out: list[dict] = []
    for b in blocks:
        lines = b.get("lines") or []
        if len(lines) < 2:
            out.append(b)
            continue
        starts = {}
        for i, ln in enumerate(lines):
            colour = _mark_for(tuple(ln["bbox"]), (ln["bbox"][1], ln["bbox"][3]), marks)
            if colour:
                starts[i] = colour
        if 0 not in starts or len(starts) < 2:
            out.append(b)
            continue
        cuts = sorted(starts)
        for a, z in zip(cuts, cuts[1:] + [len(lines)]):
            ls = lines[a:z]
            out.append({**b, "lines": ls, "_bullet": starts[a],
                        "bbox": (min(l["bbox"][0] for l in ls), min(l["bbox"][1] for l in ls),
                                 max(l["bbox"][2] for l in ls), max(l["bbox"][3] for l in ls))})
    return out


def _split_short(b: dict, pitches: dict | None = None) -> list[dict]:
    """A block whose lines the PDF broke on purpose holds one line each: a line that ends short
    (layout.short_line: the next line's first word would have fitted on it, within the block's
    width) is the last of its piece, and the next line, at the same left edge, starts a piece of
    its own. A column of items set one a line ("Water Stewardship" / "Afforestation" / "Climate
    Smart Villages") stays one item a line; a paragraph's wrapped lines (each ending where the next
    word no longer fits) and a label broken over lines in a narrow box stay together."""
    lines = b["lines"]
    if len(lines) < SHORT_MIN_LINES:
        return [b]
    # Lines each opening with a figure set larger than the words after it ("400+ scientists" /
    # "900+ patents" / "55 labs"): a list of stats, one a line, whatever their lengths (a line
    # that opens with no such figure is the one above's wrap).
    led = [_figure_led(ln) for ln in lines]
    parts: list[list[dict]] = [[lines[0]]]
    for k, ln in enumerate(lines[1:], start=1):
        prev = parts[-1][-1]
        if led[k] and sum(led) >= 2 and any(led[:k]):
            parts.append([ln])
            continue
        size = _text_size(ln) or 10.0
        # the width of the first two words (a layout program balancing a paragraph may carry one
        # word over, never two)
        first_w = _lead_width(ln, 2)
        # (in widths: lines at one left edge or centred on one axis)
        if first_w and (abs(ln["bbox"][0] - prev["bbox"][0]) <= 0.5 * size
                        or abs((ln["bbox"][0] + ln["bbox"][2]) - (prev["bbox"][0] + prev["bbox"][2])) / 2 <= 0.5 * size) and \
                layout.short_line([prev["bbox"][2] - prev["bbox"][0]],
                                  max(l["bbox"][2] - l["bbox"][0] for l in lines), first_w, _line_text(ln), size, _line_text(prev)):
            parts.append([ln])
        else:
            parts[-1].append(ln)
    if len(parts) < len(lines):
        # (a column of items set one a line, judged as a whole: _item_breaks)
        size = _text_size(lines[0]) or 10.0
        cuts = _item_breaks([(ln["bbox"], _line_text(ln), _text_size(ln) or 10.0, _lead_width(ln, 1), _baseline(ln)) for ln in lines],
                            (pitches or {}).get(round(size)))
        column = cuts is not None
        if column:
            starts = {id(p[0]) for p in parts} | {id(ln) for ln, cut in zip(lines[1:], cuts) if cut}
            parts = []
            for ln in lines:
                if id(ln) in starts or not parts:
                    parts.append([ln])
                else:
                    parts[-1].append(ln)
    else:
        column = False
    if len(parts) == 1:
        return [b]
    # (each piece after the first starts after a break the PDF made: never joined back on, _wraps;
    # the pieces of a column of items are marked so, "_item": read together, _item_after)
    # (a piece starts no higher than the one above ends: lines opening with a figure set large
    # have boxes that reach into the line above, and the pieces must still read one under another)
    out, floor = [], None
    for k, pl in enumerate(parts):
        top = min(l["bbox"][1] for l in pl)
        bottom = max(l["bbox"][3] for l in pl)
        if floor is not None and top < floor < bottom:
            top = floor
        out.append({**b, "lines": pl, **({"_after_break": True} if k else {}), **({"_item": True} if column else {}),
                    "bbox": (min(l["bbox"][0] for l in pl), top, max(l["bbox"][2] for l in pl), bottom)})
        floor = bottom
    return out


def _lead_width(ln: dict, n: int) -> float:
    """The width of a line's first `n` words, from their characters (up to the n-th space after
    a word); 0 when the line has no characters."""
    allc = [c for sp in ln["spans"] for c in sp.get("chars", [])]
    chars = [c for c in allc if not c["c"].isspace()]
    if not chars:
        return 0.0
    run, x1, spaces = 0, chars[0]["bbox"][2], 0
    for c in allc:
        if c["c"].isspace():
            if run:
                spaces += 1
                if spaces == n:
                    break
                run = 0
            continue
        run += 1
        x1 = c["bbox"][2]
    return x1 - chars[0]["bbox"][0]


ITEM_ROOM_PROOFS = 2   # breaks with room for the next line's first word, in a column of items set one a line


def _sentence_case(text: str) -> bool | None:
    """The line is set in sentence case: after its first word, more of its words open in lower
    case than in capitals ("Sales operations enablement"; not "Procurement of Raw", "Mother Brands
    in FMCG", whose words open in capitals but for the small ones). None for a line of one word."""
    rest = [w for w in text.split()[1:] if any(ch.isalpha() for ch in w)]
    if not rest:
        return None
    low = sum(1 for w in rest if next(ch for ch in w if ch.isalpha()).islower())
    return low > len(rest) - low


def _wrap_pitches(blocks: list[dict]) -> dict[int, float]:
    """{type size (rounded): the page's own wrap pitch for it}: the tightest step from one baseline
    to the next between two lines of one block set alike (one type size, at one left edge or on one
    axis) — how close the page sets a paragraph's wrapped lines."""
    out: dict[int, float] = {}
    for b in blocks:
        lines = b.get("lines") or []
        for a, c in zip(lines, lines[1:]):
            sa, sc = _text_size(a) or 10.0, _text_size(c) or 10.0
            if abs(sa - sc) > 0.5 or not (abs(a["bbox"][0] - c["bbox"][0]) <= 0.5 * sc
                                          or abs((a["bbox"][0] + a["bbox"][2]) - (c["bbox"][0] + c["bbox"][2])) / 2 <= 0.5 * sc):
                continue
            step = _baseline(c) - _baseline(a)
            if step >= 0.7 * sc:      # (lines one under the other, not two set over each other)
                k = round(sc)
                out[k] = min(out.get(k, step), step)
    return out


def _item_breaks(rows: list[tuple], wrap_pitch: float | None = None) -> list[bool] | None:
    """A column of items set one a line ("Consumer insights" / "Brand campaigns" / "Sales
    operations enablement" / "E-commerce"; "WH Guntur (2021)" / "ITC Narmada (2022)"), judged as
    a whole where the line-by-line test (`_split_short`, `_ends_short`: the next line's first two
    words would have fitted) finds no break. `rows` are the lines one under the other, each (box,
    text, type size, width of its first word, baseline); `wrap_pitch` is the page's own pitch for a
    paragraph's wrapped lines in this type size (_wrap_pitches), when known. A column:
      - three lines or more at one left edge or on one axis, none after the first going on in
        lower case (a paragraph's lines do);
      - its lines' openings tell: the lines after the first set in sentence case, so a capital at
        a line's head starts something (in Title Case or capitals every word opens so, and a label
        wrapped over lines looks the same — "Spend on Indigenous" / "Procurement of Raw"); or
        every line a name with its note in brackets, closing at the line's end; or the lines set
        further apart than the page sets a paragraph's wrapped lines in this type size (by
        PARA_GAP of a line), but where an item broken over two lines keeps the wrap's pitch;
      - and the PDF's own breaks show in the widths: one line followed by a line longer than it
        by more than that line's first word and a space (moving the word up would leave the two
        lines more even, so neither a filling nor a balancing layout broke there), or
        ITEM_ROOM_PROOFS lines ending short of the column's widest by more than the next line's
        first word (it would have fitted; a balancing layout carries a word over now and then).
    Then the lines part at every break but after a line left unfinished (a connector, comma, colon
    or joining sign: "Brand campaigns &", "Renewable Sources |") or before one opening with a
    joining sign ("& Margin Expansion"): an item broken over two lines (one bool per break, True =
    a new item starts). None for any other block."""
    if len(rows) < SHORT_MIN_LINES:
        return None
    texts = [r[1].strip() for r in rows]
    cases = [_sentence_case(t) for t in texts[1:]]
    sentence = any(cases) and False not in cases
    notes = all(t.endswith(")") and "(" in t for t in texts)
    widest = max(r[0][2] - r[0][0] for r in rows)
    cuts, room, uneven, wide = [], 0, 0, []
    for (pb, last, _ps, _pw, base0), (bb, text, size, lead_w, base1) in zip(rows, rows[1:]):
        if not (abs(bb[0] - pb[0]) <= 0.5 * size or abs((bb[0] + bb[2]) - (pb[0] + pb[2])) / 2 <= 0.5 * size):
            return None
        t, end = text.lstrip(), last.rstrip()
        if not t or layout._continues(t):
            return None
        if unicodedata.category(t[0]) in ("Po", "Pd", "Sm") or layout.unfinished(last) or end.endswith(":") \
                or not any(ch.isalnum() for ch in last) or unicodedata.category(end[-1]) in ("Pd", "Sm"):
            cuts.append(False)
            continue
        cuts.append(True)
        wide.append(wrap_pitch is not None and base1 - base0 >= wrap_pitch + PARA_GAP * size)
        w, need = pb[2] - pb[0], lead_w + layout.SHORT_ROOM * size
        if lead_w and (bb[2] - bb[0]) - w > need:
            uneven += 1
        if lead_w and widest - w > need:
            room += 1
    spaced = bool(wide) and all(wide)
    if not (sentence or notes or spaced):
        return None
    return cuts if any(cuts) and (uneven or room >= ITEM_ROOM_PROOFS) else None


FIGURE_LEAD = 1.0   # points: a line's opening figure set this much larger than its words leads the line


def _figure_led(ln: dict) -> bool:
    """The line opens with a figure (its first span's text starts with a digit) set larger than
    the words that follow it on the line. (Spans of a rawdict block carry their characters,
    not their text.)"""
    def text(sp: dict) -> str:
        return sp.get("text") or "".join(c["c"] for c in sp.get("chars", []))
    spans = [sp for sp in ln["spans"] if text(sp).strip()]
    if len(spans) < 2 or not text(spans[0]).strip()[:1].isdigit():
        return False
    rest = [sp for sp in spans[1:] if any(ch.isalpha() for ch in text(sp))]
    return bool(rest) and spans[0]["size"] >= max(sp["size"] for sp in rest) + FIGURE_LEAD


def _side_by_side(b: dict, *, fills: list[tuple] = (), around: list = ()) -> list[dict]:
    """Lines of one block set side by side ("MISSION" | "VISION" | "VALUES") rather than
    stacked: each column of lines becomes its own block. Lines far apart (COLUMN_GAP_EM of their
    type) are columns; so are lines a narrower gutter apart when it is a column gutter
    (_gutter_between): the text of two tiles or boxes side by side never runs into one."""
    lines = b["lines"]
    if len(lines) < 2:
        return [b]
    cols: list[list[dict]] = []
    for ln in sorted(lines, key=lambda ln: ln["bbox"][0]):
        size = max((sp["size"] for sp in ln["spans"]), default=10)
        for col in cols:
            cx0, cx1 = min(l["bbox"][0] for l in col), max(l["bbox"][2] for l in col)
            if ln["bbox"][0] <= cx1 + COLUMN_GAP_EM * size and ln["bbox"][2] >= cx0 - COLUMN_GAP_EM * size:
                col.append(ln)
                break
        else:
            cols.append([ln])
    cols = [g for col in cols for g in _gutter_split(col, b, fills, around)]
    if len(cols) == 1:
        return [b]
    out = []
    for col in cols:
        col.sort(key=lambda ln: ln["bbox"][1])
        bbox = (min(l["bbox"][0] for l in col), min(l["bbox"][1] for l in col),
                max(l["bbox"][2] for l in col), max(l["bbox"][3] for l in col))
        out.append({**b, "bbox": bbox, "lines": col})
    return out


GUTTER_MIN_EM = 1.0     # a gap between lines side by side this wide (in their smaller type) can be a gutter: no word space is
GUTTER_REACH_EM = 2.5   # how far above / below the block (in its type) the gutter is looked for in the page's other content


def _text_size(ln: dict) -> float:
    """A line's text size: its smallest type ("No.1" set large before "In Branded Atta" is the
    same line; the gutter beside it is judged in the type of its words)."""
    return min((sp["size"] for sp in ln["spans"] if (sp.get("text") or "".join(c["c"] for c in sp.get("chars", []))).strip()),
               default=max((sp["size"] for sp in ln["spans"]), default=10.0))


def _gutter_split(col: list[dict], b: dict, fills, around) -> list[list[dict]]:
    """A column of a block's lines, cut where its lines fall into groups side by side — no line
    of one group reaches across to the other — with a gutter between them (_gutter_between)."""
    if len(col) < 2:
        return [col]
    groups: list[list[dict]] = []
    for ln in sorted(col, key=lambda ln: ln["bbox"][0]):
        if groups and ln["bbox"][0] < max(l["bbox"][2] for l in groups[-1]) + \
                GUTTER_MIN_EM * min(_text_size(l) for l in groups[-1] + [ln]):
            groups[-1].append(ln)
        else:
            groups.append([ln])
    out = [groups[0]]
    for g in groups[1:]:
        if _gutter_between(out[-1], g, b, fills, around):
            out.append(g)
        else:
            out[-1] = out[-1] + g
    return out


def _gutter_between(left: list[dict], right: list[dict], b: dict, fills, around) -> bool:
    """Two groups of a block's lines, side by side, are separate columns — the text of two boxes
    or tiles PyMuPDF read as one block — when they sit on different fills (two tiles, two
    coloured header bands), or the whitespace between them runs on as a gutter through the
    content set right above or below the block (pictures or text on each side of it, nothing
    across it). Not when their lines pair up row by row over two rows or more: that is a
    label and its value on each row, read across."""
    lb = (min(l["bbox"][0] for l in left), min(l["bbox"][1] for l in left),
          max(l["bbox"][2] for l in left), max(l["bbox"][3] for l in left))
    rb = (min(l["bbox"][0] for l in right), min(l["bbox"][1] for l in right),
          max(l["bbox"][2] for l in right), max(l["bbox"][3] for l in right))
    if min(lb[3], rb[3]) <= max(lb[1], rb[1]):
        # one above the other, not side by side — but a line set up to the right of the other,
        # a gap apart, is no wrap of it (a wrapped line starts back at the left, below): a value's
        # note in the next column ("ITC*") read into the block of "2018-19" beside and under it
        return rb[3] <= lb[1]
    size = min(_text_size(l) for l in left + right)
    few, many = sorted((left, right), key=len)

    def cy(ln):
        return (ln["bbox"][1] + ln["bbox"][3]) / 2
    rows = sum(1 for a in few if any(abs(cy(a) - cy(c)) <= 0.25 * (a["bbox"][3] - a["bbox"][1]) for c in many))
    if rows >= 2 and rows == len(few):
        return False

    def fill_of(box):
        cx, cyy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        hits = [f for f, _c in fills if f[0] - 1 <= cx <= f[2] + 1 and f[1] - 1 <= cyy <= f[3] + 1
                and (f[2] - f[0]) * (f[3] - f[1]) >= (box[2] - box[0]) * (box[3] - box[1])]
        return min(hits, key=lambda f: (f[2] - f[0]) * (f[3] - f[1]), default=None)
    if fill_of(lb) != fill_of(rb):
        return True
    g0, g1 = lb[2], rb[0]
    y0, y1 = min(lb[1], rb[1]), max(lb[3], rb[3])
    reach = GUTTER_REACH_EM * size
    others = [bx for bx, owner in around if owner != id(b)]
    above = [bx for bx in others if y0 - reach <= bx[3] <= y0 + 0.3 * size]     # ending right above the block
    below = [bx for bx in others if y1 - 0.3 * size <= bx[1] <= y1 + reach]     # starting right under it
    for near in (above, below):
        if any(bx[0] < g1 - 1 and bx[2] > g0 + 1 for bx in near):
            continue                                      # something runs across the gap: no gutter there
        if any(bx[2] <= g0 + 1 for bx in near) and any(bx[0] >= g1 - 1 for bx in near):
            return True
    return False


def _with_text(b: dict) -> dict:
    """rawdict spans carry chars, not text: give each span its text."""
    return {**b, "lines": [{**ln, "spans": [{**sp, "text": sp.get("text") or "".join(c["c"] for c in sp.get("chars", []))}
                                             for sp in ln["spans"]]} for ln in b["lines"]]}


# Pieces of one drawing cut into images (a wheel's quadrants) meet edge to edge: the seam
# between them, and the misalignment of their ends, is a hair — at most SEAM points, or
# SEAM_SHARE of the side they share when that is more (a large drawing's pieces are cut coarser).
SEAM = 2.0
SEAM_SHARE = 0.025


def _abutting(boxes: list, words: list = (), frames: list = ()) -> list[tuple[float, float, float, float]]:
    """Pictures that tile one drawing (a wheel cut into quadrants) are one picture, so no column
    cut or row of pictures can split the drawing down its seam. Pieces meet when they line up
    along a whole side (each reaches within the seam tolerance of the other's ends) with only a
    hair between them. A set of meeting pieces is one drawing only when it is cut both ways (some
    pieces side by side, some stacked: a grid of at least four) and the pieces fill the box round
    them with no overlap — rows of separate charts or photos stacked one under another are not
    a tiling. Each piece of such a drawing carries words of the page set on it (a quadrant's
    name); pictures with no words on them packed together are a collage instead (_collages).
    Pieces each standing in a border of its own (`frames`, the page's drawn frames: _own_frames)
    are panels set side by side — four charts in a grid, each in its box — never one drawing cut
    into pieces: a quadrant of a drawing has no border round it alone."""
    boxes = [tuple(b) for b in boxes]
    pieces = [b for b in boxes if any(b[0] <= (w[0] + w[2]) / 2 <= b[2] and b[1] <= (w[1] + w[3]) / 2 <= b[3]
                                      for w in words)]

    def meet(a, b) -> int | None:
        for k in (0, 1):                         # 0: side by side (seam runs down), 1: stacked
            lo, hi = (1, 3) if k == 0 else (0, 2)
            near, far = (0, 2) if k == 0 else (1, 3)
            seam = min(abs(a[far] - b[near]), abs(b[far] - a[near]))
            tol = max(SEAM, SEAM_SHARE * min(a[hi] - a[lo], b[hi] - b[lo]))
            if seam <= tol and abs(a[lo] - b[lo]) <= tol and abs(a[hi] - b[hi]) <= tol:
                return k
        return None

    group = list(range(len(boxes)))

    def root(i: int) -> int:
        while group[i] != i:
            i = group[i]
        return i

    ways: dict[int, set] = {}
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            k = meet(boxes[i], boxes[j]) if boxes[i] in pieces and boxes[j] in pieces \
                and not _own_frames(boxes[i], boxes[j], frames) else None
            if k is not None:
                ri, rj = root(i), root(j)
                group[rj] = ri
                ways.setdefault(ri, set()).update(ways.pop(rj, set()) if rj != ri else set())
                ways[ri].add(k)
    out, used = [], set()
    for r in {root(i) for i in range(len(boxes))}:
        members = [boxes[i] for i in range(len(boxes)) if root(i) == r]
        union = (min(m[0] for m in members), min(m[1] for m in members),
                 max(m[2] for m in members), max(m[3] for m in members))
        filled = sum(_area(m) for m in members) / max(_area(union), 1e-6)
        if len(members) >= 4 and ways.get(r) == {0, 1} and 0.9 <= filled <= 1.0 + 1e-6:
            out.append(union)
            used.update(members)
    return out + [b for b in boxes if b not in used]


def _merge(boxes: list[list[float]]) -> list[tuple[float, float, float, float]]:
    """Overlapping picture boxes (by MERGE_SHARE of the smaller or more) become one picture."""
    boxes = [list(b) for b in boxes]
    changed = True
    while changed:
        changed = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
                if small and _overlap(a, b) >= MERGE_SHARE * small:
                    boxes[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    boxes.pop(j)
                    changed = True
                    break
            if changed:
                break
    return [tuple(b) for b in boxes]


def kpi_line(text: str) -> bool:
    """A highlight line: a short label, then its number ("Gross Revenue: +78%", "Results: -27%")
    — at most six words, the last holding a digit and none before it."""
    toks = text.split()
    return 2 <= len(toks) <= 6 and bool(_DIGIT.search(toks[-1])) and not any(_DIGIT.search(t) for t in toks[:-1]) \
        and sum(ch.isalpha() for ch in " ".join(toks[:-1])) >= 3


def lead_figure_line(text: str) -> bool:
    """A highlight line set the other way round: its number, then what it counts ("400+
    scientists", "16 pilot plants for product development") — at most six words, the first holding
    a digit and none after it. Not a numbered item: a number closed by a full stop or a bracket
    ("1." | "2)") numbers a list."""
    toks = text.split()
    return 2 <= len(toks) <= 6 and bool(_DIGIT.search(toks[0])) and toks[0][-1] not in ".)" \
        and not any(_DIGIT.search(t) for t in toks[1:]) and sum(ch.isalpha() for ch in " ".join(toks[1:])) >= 3


def _style(spans: list[dict], is_bold) -> tuple | None:
    """The type a run of spans is set in — (size, bold, colour) — when they all share it (sizes
    within half a point), else None."""
    spans = [sp for sp in spans if sp["text"].strip()]
    if not spans:
        return None
    first = spans[0]
    if all(abs(sp["size"] - first["size"]) <= 0.5 and is_bold(sp) == is_bold(first) and sp["color"] == first["color"]
           for sp in spans):
        return (first["size"], is_bold(first), first["color"])
    return None


def _same_style(a: tuple, b: tuple) -> bool:
    return abs(a[0] - b[0]) <= 0.5 and a[1] == b[1] and a[2] == b[2]


def _wordy(text: str) -> bool:
    """Words, not a figure ("8082 cr.", "▲35.9%"): most of its letters and digits are letters."""
    chars = [c for c in text if c.isalnum()]
    return bool(chars) and sum(c.isalpha() for c in chars) >= 0.7 * len(chars)


def _phrase(text: str) -> bool:
    """A heading's words: no figure first ("67 million+ kl", "#1 in Bridges", "80+ kitchens" are a
    value's, and a value stays with its label), and a title by the extractor's rule
    (layout.not_a_title: not unfinished, not the second half of a line, not a list item)."""
    t = text.strip()
    return _wordy(t) and not re.match(r"[\d#~+₹$€£¥]", t) and not layout.not_a_title(t)


# Tiles come in sets: a page sets this many figures over their labels, in one ink, before that ink
# marks a tile's headline (one figure over its label is a value, not a set of tiles).
TILE_SET_MIN = 2


def _figure_tile_ink(blocks: list[dict], is_bold) -> set[tuple]:
    """(bold, colour) of the figures the page sets over their labels as tiles — a block whose first
    line is a figure ("69,446 cr.", "25+") set a size step (SIZE_STEP) larger than the label lines
    under it, at most three — when TILE_SET_MIN of them or more share it."""
    count: dict[tuple, int] = {}
    for b in blocks:
        lines = b.get("lines") or []
        if not 2 <= len(lines) <= 4:
            continue
        top, under = _style(lines[0]["spans"], is_bold), [_style(ln["spans"], is_bold) for ln in lines[1:]]
        if top is None or any(u is None for u in under) or not _DIGIT.match(_line_text(lines[0]).strip()):
            continue
        if top[0] >= SIZE_STEP * max(u[0] for u in under):
            count[(top[1], top[2])] = count.get((top[1], top[2]), 0) + 1
    return {ink for ink, c in count.items() if c >= TILE_SET_MIN}


def _with_lines(b: dict, lines: list[dict]) -> dict:
    return {**b, "lines": lines, "bbox": (min(ln["bbox"][0] for ln in lines), min(ln["bbox"][1] for ln in lines),
                                          max(ln["bbox"][2] for ln in lines), max(ln["bbox"][3] for ln in lines))}


TITLE_LINES = 3          # a heading is a line or a few (page_titles.MAX_LINES)


def _baseline(ln: dict) -> float:
    """The baseline a line's words sit on (its spans' origin), or its box's foot without one."""
    ys = [sp["origin"][1] for sp in ln.get("spans") or [] if sp.get("origin")]
    return max(ys) if ys else ln["bbox"][3]


def _split_type_runs(blocks: list[dict], is_bold) -> list[dict]:
    """A heading and the phrase set with it in other type are two blocks, never one heading run
    together. The heading: its first lines (up to TITLE_LINES), each set wholly in one type,
    bold or larger than what follows. The phrase: the line under it set wholly in another
    size, weight or colour ("Addressable Market Expansion Potential :" over a yellow "Amongst
    the highest in Indian FMCG space"), or the run of words beside it on its one line, past a
    gap no word space leaves (GUTTER_MIN_EM: "Global Growth moderating, …" then a yellow "India
    Remains Resilient"). Both must be words, not a figure (a value over its label stays one
    tile: _value_over_label), and the heading must end as a phrase does — a line that runs on
    into the next ("Value Added Product" over "sustains …", lower case or unfinished) is one
    sentence. As the extractor splits a title bar's phrases (page_titles.first_phrase, taglines)."""
    out = []
    tile_ink = _figure_tile_ink(blocks, is_bold)
    for b in blocks:
        lines = b.get("lines") or []
        looks = [_style(ln["spans"], is_bold) for ln in lines]
        k = 1
        while k < len(lines) and looks[0] is not None and looks[k] is not None and _same_style(looks[k], looks[0]):
            k += 1
        head_text = " ".join(_line_text(ln) for ln in lines[:k]).strip()
        # a tile's headline in words, set in the ink of the page's figures over their labels and a
        # size step over its own label ("Consistently in the Top League" in the navy of "69,446
        # cr." over "Profits | Market Cap"): one tile, read as a value over its label, never a
        # title and a phrase
        if 0 < k < len(lines) and len(lines) - k <= 3 and looks[0] is not None and looks[k] is not None \
                and (looks[0][1], looks[0][2]) in tile_ink and looks[0][0] >= SIZE_STEP * looks[k][0]:
            out.append(b)
            continue
        if 0 < k < len(lines) and k <= TITLE_LINES and looks[0] is not None and looks[k] is not None:
            nxt = _line_text(lines[k]).strip()
            # both set in bold, in two colours (a title bar's two phrases, white over yellow); a
            # name over its line in other type ("Fabelle" over "India's first Ruby", a brand over
            # its product) is one label, as a bold lead-in is one paragraph
            stronger = looks[0][1] and looks[k][1] and looks[0][2] != looks[k][2]
            # a line across the heading's own words whose top reaches above the heading's baseline
            # is printed over it (the same label in two colours, one laid over the other), not a
            # phrase under or beside it: split, the two would show as two copies of one label
            a, c = lines[k - 1]["bbox"], lines[k]["bbox"]
            over = c[1] < _baseline(lines[k - 1]) and min(a[2], c[2]) > max(a[0], c[0])
            if stronger and not over and _phrase(head_text) and _phrase(nxt):
                out += [_with_lines(b, lines[:k]), _with_lines(b, lines[k:])]
                continue
        if len(lines) == 1:
            spans = [sp for sp in lines[0]["spans"] if sp["text"].strip()]
            j = next((i for i in range(1, len(spans)) if _style(spans[:i], is_bold) is not None
                      and _style(spans[i:], is_bold) is not None
                      and not _same_style(_style(spans[:i], is_bold), _style(spans[i:], is_bold))), None)
            if j is not None:
                left, right = spans[:j], spans[j:]
                a, c = _style(left, is_bold), _style(right, is_bold)
                gap = right[0]["bbox"][0] - max(sp["bbox"][2] - (len(sp["text"]) - len(sp["text"].rstrip())) * 0.25 * sp["size"]
                                                for sp in left)
                lt, rt = " ".join(sp["text"] for sp in left).strip(), " ".join(sp["text"] for sp in right).strip()
                if gap >= GUTTER_MIN_EM * min(a[0], c[0]) and (a[1] or a[0] > c[0] + 0.5) and _phrase(lt) and _phrase(rt):
                    ln = lines[0]
                    mk = lambda sps: {**ln, "spans": sps, "bbox": (min(sp["bbox"][0] for sp in sps), ln["bbox"][1],   # noqa: E731
                                                                  max(sp["bbox"][2] for sp in sps), ln["bbox"][3])}
                    out += [_with_lines(b, [mk(left)]), _with_lines(b, [mk(right)])]
                    continue
        out.append(b)
    return out


def _split_kpi_lines(blocks: list[dict]) -> list[dict]:
    """A block of highlight lines, one under another, is one element per line: each is a figure
    of its own, never run together into one sentence."""
    out = []
    for b in blocks:
        lines = b.get("lines") or []
        if len(lines) >= 2 and all(kpi_line(_line_text(ln)) for ln in lines):
            out.extend({**b, "bbox": ln["bbox"], "lines": [ln]} for ln in lines)
        else:
            out.append(b)
    return out


def _reading_order(els: list[Element]) -> list[Element]:
    """Top to bottom, then left to right: elements whose tops lie within about half a line of
    each other are one row. A picture with its own title reads from where its title starts."""
    def head(e: Element) -> Element:
        return e.meta["title"] if e.meta.get("title") is not None else e

    def top(e: Element) -> float:
        return head(e).bbox[1]

    def line(e: Element) -> float:
        h = head(e)
        return (h.bbox[3] - h.bbox[1]) / max(1, h.lines) if h.kind == "text" else 12.0
    rows: list[list[Element]] = []
    for e in sorted(els, key=top):
        if rows and top(e) - top(rows[-1][0]) <= max(6.0, 0.6 * min(line(e), line(rows[-1][0]))):
            rows[-1].append(e)
        else:
            rows.append([e])
    return [e for r in rows for e in sorted(r, key=lambda e: e.bbox[0])]


KEY_MAX_HEIGHT = 0.9    # a key (a legend, a chart's key) is shorter than its picture; one as tall is the next row


def _keys_under(pictures: list[tuple], keep_apart: set) -> list[tuple]:
    """A small picture set directly under a bigger one and within its width (a map's legend, a
    chart's key) is part of it. A key is never taller than the picture it hangs under: a picture
    taller than a flat banner it hangs under (a trophy under the title bar) is a picture of its own,
    and so is one about as tall as it (over KEY_MAX_HEIGHT of its height: the first ad of a
    collage's second row, under the strip of its first row) — that is the next row of pictures."""
    out = [list(p) for p in pictures]
    changed = True
    while changed:
        changed = False
        for i, a in enumerate(out):
            for j, b in enumerate(out):
                if i == j or tuple(b) in keep_apart or tuple(a) in keep_apart:
                    continue
                if _area(b) <= 0.25 * _area(a) and 0 <= b[1] - a[3] <= 0.1 * (a[3] - a[1]) \
                        and b[0] >= a[0] - 2 and b[2] <= a[2] + 2 and b[3] - b[1] <= KEY_MAX_HEIGHT * (a[3] - a[1]):
                    out[i] = [a[0], a[1], a[2], max(a[3], b[3])]
                    out.pop(j)
                    changed = True
                    break
            if changed:
                break
    return [tuple(p) for p in out]


BAR_DETAIL_RATIO = 2.0    # a shaded bar has at most half the detail of the photo it is set against


def _label_bar(b, text_blocks: list[dict], photos: list[tuple]) -> bool:
    """A plain caption bar drawn as an image against a photo: no photo itself (no detail,
    photo_boxes), one or two lines of words on it that run across at least half of it, no taller
    than those lines plus two of them (the bar hugs its words), and set against a photo above it
    (its top at most a line and a half under the photo's bottom, its middle within the photo's
    width) — or below it: a heading bar set right over the photo it names ("Notebooks, Pens, …"
    over the range's photo) is that photo's caption bar too. A tile of its own (a value under its
    name, a box under another box) is no such bar."""
    if any(_overlap(b, ph) >= 0.5 * _area(b) for ph in photos):
        return False
    lines = [ln["bbox"] for t in text_blocks for ln in t.get("lines", ())
             if _inside(ln["bbox"], b, pad=2.0) and _line_text(ln).strip()]
    if not lines or len(lines) > 2:
        return False
    x0, y0 = min(lb[0] for lb in lines), min(lb[1] for lb in lines)
    x1, y1 = max(lb[2] for lb in lines), max(lb[3] for lb in lines)
    lh = max(lb[3] - lb[1] for lb in lines)
    cx = (b[0] + b[2]) / 2
    against = any((-0.5 * lh <= b[1] - ph[3] <= 1.5 * lh or -0.5 * lh <= ph[1] - b[3] <= 1.5 * lh)
                  and ph[0] <= cx <= ph[2] for ph in photos)
    return against and x1 - x0 >= 0.5 * (b[2] - b[0]) and b[3] - b[1] <= (y1 - y0) + 2 * lh


def _apart(pic, box, fills: list[tuple], pictures: list) -> bool:
    """A filled panel stands between a picture and a text under it: a fill holding one of the two
    (nine-tenths of it or more) but not the other, that also holds another picture — a panel of
    pictures, whose edge a caption never crosses. A fill round the text alone (its caption bar,
    however tall) or round the picture alone (its frame) parts nothing, and a backdrop a few
    points short of a picture still holds it."""
    def holds(f, b) -> bool:
        return _overlap(b, f) >= 0.9 * _area(b)

    def straddles(f, b) -> bool:
        # (a picture or text lying across the fill's edge: a backdrop shape, no panel it is in or out of)
        return 0.1 * _area(b) < _overlap(b, f) < 0.9 * _area(b)
    for f, _c in fills:
        if holds(f, pic) == holds(f, box) or straddles(f, pic) or straddles(f, box):
            continue
        if any(tuple(o) != tuple(pic) and holds(f, o) for o in pictures):
            return True
    return False


def _across_foot(pic: tuple, bar: tuple, under: list = ()) -> bool:
    """A label bar drawn across a picture's foot: it starts in the picture's lower half, runs on
    past its bottom edge, and lies within its width (a panel's caption bar drawn over the bottom
    of the panel's picture) — set right under the picture, as its caption. Not when text is set
    right under the bar (`under`: the page's text boxes; one starting within half the bar's height of its
    bottom, across it, _heads_text): the bar then heads that text ("Paperboards and Packaging" over its points)."""
    return (pic[1] + pic[3]) / 2 <= bar[1] < pic[3] <= bar[3] and bar[0] >= pic[0] - 2 and bar[2] <= pic[2] + 2 \
        and not _heads_text(bar, under)


def _heads_text(bar: tuple, under: list) -> bool:
    """Text is set right under the bar: a box starting within half the bar's height of its
    bottom, across it — the bar is that text's heading, not a caption (the next row of the page,
    a chart's title further down, starts further away)."""
    h = bar[3] - bar[1]
    return any(-0.25 * h <= b[1] - bar[3] <= 0.5 * h and min(b[2], bar[2]) - max(b[0], bar[0]) > 0 for b in under)


CAPTION_MAX_LINES = 3   # a caption under a picture is a name and a line or two


def _captions_under(pictures: list[tuple], texts: list[Element], fills: list[tuple],
                    skip: set[int], largest: float = 0.0, all_texts: list[Element] | None = None) -> dict[int, list[Element]]:
    """{picture index: its caption, as the texts that make it}: a text of at most three lines set
    directly under the picture — its top, or the top of the label bar it sits on, at most two
    of its lines below the picture's bottom (a bar set against it may overlap it a little) —
    centred within the picture's width or across half of it, reaching under no other picture of
    its row (a caption is set to its picture, not to the column), with no other picture between,
    and with no filled panel of pictures between them (_apart: a caption never crosses a panel's edge). A text
    near two pictures is the nearer one's. A second line of the caption set as its own text right
    under the first (on the same bar, or within half a line) joins it.
    Never a caption: a text in the page's largest type (`largest`: a cover's or divider's own
    title over its photo), a list item (it starts with a list mark), or a text with no word in it
    (a chart's values, "▲ 3%")."""
    boxes = [u.bbox for u in all_texts] if all_texts is not None else [u.bbox for u in texts]

    def top(t: Element, p: tuple | None = None) -> float:
        bar = t.meta.get("bg_box")
        if bar and p is not None and _across_foot(p, bar, [b for b in boxes if b != t.bbox]):
            return p[3]                    # a label bar drawn across the picture's foot: right under it
        return min(t.bbox[1], bar[1]) if bar else t.bbox[1]

    def lh(t: Element) -> float:
        return (t.bbox[3] - t.bbox[1]) / max(1, t.lines)

    def cut(k: int, t: Element) -> tuple:
        """Picture `k` as its crop will show it beside text `t`: an edge that runs into the text a
        little (a pack shot's box past the first line of its caption, a photo's box past the
        caption it overlaps) is pulled back to clear it (_trim), so the picture ends where its
        crop does. A line set well inside the picture leaves it whole (_trim)."""
        return _trim(pictures[k], [t.bbox])

    def fits(t: Element, k: int, ref: float | None) -> bool:
        p = cut(k, t)
        ref = p[3] if ref is None else ref
        pw = p[2] - p[0]
        across = min(t.bbox[2], p[2]) - max(t.bbox[0], p[0])
        cx = (t.bbox[0] + t.bbox[2]) / 2
        # (centred on it: its middle within the picture's middle half, or across half of it)
        # (it may be wider than a slim picture, but never reaches under another picture of the
        # row — one sharing half the shorter one's height — : a passage running on under the
        # next picture is no caption of this one; each picture as its crop shows it, `cut`)
        return (abs(cx - (p[0] + p[2]) / 2) <= 0.25 * pw or across >= 0.5 * pw) \
            and not any(j != k and o[1] < top(t) and o[3] < t.bbox[3] and o[0] < t.bbox[2] and t.bbox[0] < o[2]
                        and min(o[3], p[3]) - max(o[1], p[1]) >= 0.5 * min(o[3] - o[1], p[3] - p[1])
                        for j, o in ((j, cut(j, t)) for j in range(len(pictures)))) \
            and -0.5 * lh(t) <= top(t, p) - ref <= 2 * lh(t) \
            and not _apart(pictures[k], t.bbox, fills, pictures)

    # (a caption is a few lines: CAPTION_MAX_LINES, or one more when it is set within the picture's
    # width and in one type size on the page itself, under a picture taller than it — a name over a
    # three-line note under a photo of a grid; never a figure over its label on a tile of its own)
    def short(t: Element, p: tuple) -> bool:
        return t.lines <= CAPTION_MAX_LINES or (
            t.lines == CAPTION_MAX_LINES + 1 and t.bbox[2] - t.bbox[0] <= p[2] - p[0] + 1
            and t.bbox[3] - t.bbox[1] < p[3] - p[1] and not t.meta.get("bg") and not t.meta.get("sized"))

    # (a label bar standing on a picture under it — its foot on the picture's top — is that
    # picture's heading: never the caption of the picture above it; nor is a bar laid on a
    # picture's upper half, inside its box — a ribbon across a photo's top, "Sustainable crops
    # like paddy" on the photo of paddy: the mirror of a bar across a picture's foot, _across_foot)
    def stands_on(t: Element) -> bool:
        bar = t.meta.get("bg_box")
        return bool(bar) and any(q[0] <= (bar[0] + bar[2]) / 2 <= q[2] and (
            -2 <= q[1] - bar[3] <= 2 or q[1] - 2 <= bar[1] < bar[3] <= (q[1] + q[3]) / 2) for q in pictures)

    nearest: dict[int, tuple[float, int]] = {}
    for ti, t in enumerate(texts):
        if t.kind != "text" or t.lines > CAPTION_MAX_LINES + 1 or t.meta.get("bullet") or not any(ch.isalpha() for ch in t.text) \
                or lead_list_mark(t.text) or (largest and t.size >= largest - 0.5) or stands_on(t):
            continue
        # (nor a title on a bar with text set right under the bar: a box's title tab — the box's
        # heading, read with it, however near a picture over the row of boxes)
        if t.meta.get("bg_box") and _heads_text(t.meta["bg_box"], [b for b in boxes if b != t.bbox]):
            continue
        # (nor the first item of a column set one a line, under a bar over the column: "Water
        # Stewardship" over "Afforestation" over …, each next item starting after a break the PDF made)
        if _heads_items(t, all_texts if all_texts is not None else texts):
            continue
        for k, p in enumerate(pictures):
            if k in skip or not fits(t, k, None) or not short(t, p):
                continue
            p = cut(k, t)
            if any(j != k and o[0] < min(p[2], t.bbox[2]) and max(p[0], t.bbox[0]) < o[2]
                   and p[3] - 1 <= o[1] and o[3] <= top(t) + 1 for j, o in enumerate(pictures)):
                continue                         # another picture between them
            gap = top(t, p) - p[3]
            if ti not in nearest or gap < nearest[ti][0]:
                nearest[ti] = (gap, k)
    # each picture's caption starts at the topmost of the texts nearest it (a bar's first line,
    # even when a lower line of the bar was measured from the bar's top)
    out: dict[int, list[Element]] = {}
    for ti, (gap, k) in sorted(nearest.items(), key=lambda kv: texts[kv[0]].bbox[1]):
        if k not in out:
            out[k] = [texts[ti]]
    # texts set alike play one part: a line set between two pictures (under one, over the next)
    # whose like — same weight and ink, on a bar of the same colour or in the same size — heads a picture with none above it is a
    # heading of the picture under it (a panel's title bar), never the caption of the one above
    def over(t) -> bool:
        return any(min(t.bbox[2], q[2]) - max(t.bbox[0], q[0]) > 0 and -0.5 * lh(t) <= q[1] - t.bbox[3] <= 2 * lh(t)
                   for q in pictures)

    def under_any(t) -> bool:
        # (a picture anywhere a few lines above it: a short pack's name sits further under it)
        return any(min(t.bbox[2], q[2]) - max(t.bbox[0], q[0]) > 0 and -0.5 * lh(t) <= top(t) - q[3] <= 5 * lh(t)
                   for q in pictures)

    def alike(a, b) -> bool:
        # (bars of one colour are one part whatever their type size; plain lines go by size)
        same = a.meta.get("bg") == b.meta.get("bg") if a.meta.get("bg") and b.meta.get("bg") else abs(a.size - b.size) < 0.5
        return same and a.color == b.color and a.bold == b.bold
    for k in list(out):
        t = out[k][0]
        if over(t) and any(u is not t and alike(u, t) and over(u) and not under_any(u) for u in texts):
            del out[k]
    # (two titles set level side by side under one picture, set alike — "Foundation" | "Management
    # System" over the two boxes under a photo — head those boxes: neither is the picture's caption)
    every = all_texts if all_texts is not None else texts
    for k in list(out):
        t, p = out[k][0], pictures[k]
        if any(u is not t and u.kind == "text" and abs(u.bbox[1] - t.bbox[1]) <= 0.3 * lh(t)
               and abs(u.size - t.size) < 0.5 and u.bold == t.bold and u.color == t.color
               and (u.bbox[2] <= t.bbox[0] or t.bbox[2] <= u.bbox[0])
               and p[0] - 2 <= u.bbox[0] and u.bbox[2] <= p[2] + 2 for u in every):
            del out[k]
    # captions of a row sit on one line: a text level with the caption of another picture of the
    # row (its top within half a line of that caption's), under a picture of the row that has none
    # of its own, is that picture's caption however far its picture's bottom stops above it (a
    # short pack in a row of tall ones)
    def same_row(a, b) -> bool:
        return min(a[3], b[3]) - max(a[1], b[1]) >= 0.5 * min(a[3] - a[1], b[3] - b[1])
    taken_ids = {id(cs[0]) for cs in out.values()}
    for k, p in enumerate(pictures):
        if k in skip or k in out:
            continue
        level = [cs[0] for j, cs in out.items() if same_row(pictures[j], p)]
        for ti, t in enumerate(texts):
            if id(t) in taken_ids or t.kind != "text" or not short(t, p) or t.meta.get("bullet") \
                    or not any(ch.isalpha() for ch in t.text) or lead_list_mark(t.text) \
                    or (largest and t.size >= largest - 0.5) or top(t) < p[3] - 0.5 * lh(t):
                continue
            if not any(abs(top(t) - top(c)) <= 0.5 * lh(t) for c in level) or not fits(t, k, top(t)):
                continue
            if any(j != k and o[0] < min(p[2], t.bbox[2]) and max(p[0], t.bbox[0]) < o[2]
                   and p[3] - 1 <= o[1] and o[3] <= top(t) + 1 for j, o in enumerate(pictures)):
                continue
            out[k] = [t]
            taken_ids.add(id(t))
            break
    # the caption's next line, set as its own text: on the same bar, or right under it
    used = {id(t) for cs in out.values() for t in cs}
    for k, cs in out.items():
        while True:
            last = cs[-1]
            bar = last.meta.get("bg_box")
            # (on the same bar; or right under it — within half a line — set alike or centred on
            # the same middle, as a centred caption's lines are, whatever their size)
            def centred(t, last=last) -> bool:
                w = max(t.bbox[2] - t.bbox[0], last.bbox[2] - last.bbox[0])
                return abs((t.bbox[0] + t.bbox[2]) - (last.bbox[0] + last.bbox[2])) / 2 <= 0.25 * w
            nxt = next((t for t in texts if id(t) not in used and t.kind == "text" and t.lines <= 3
                        and t.bbox[1] >= last.bbox[3] - 1
                        and ((bar is not None and t.meta.get("bg_box") == bar)
                             or (t.bbox[1] - last.bbox[3] <= 0.5 * lh(last)
                                 and (abs(t.size - last.size) < 0.5 or centred(t))))
                        and min(t.bbox[2], last.bbox[2]) - max(t.bbox[0], last.bbox[0]) > 0), None)
            if nxt is None or len(cs) >= 3:
                break
            cs.append(nxt)
            used.add(id(nxt))
    # a stack of lines standing on the picture under it — its last line's foot within half a line
    # of that picture's top — and set apart from the one over it by more than a line (a title
    # bar's lines over the photo they name) is the heading of the one under it, never this one's caption
    for k, cs in list(out.items()):
        bottom = max(c.bbox[3] for c in cs)
        cx = (cs[0].bbox[0] + cs[0].bbox[2]) / 2
        up = top(cs[0], pictures[k]) - pictures[k][3]
        below = [q[1] - bottom for j, q in enumerate(pictures) if j != k and q[1] >= bottom - 2 and q[0] <= cx <= q[2]]
        if below and min(below) <= 0.5 * lh(cs[-1]) and up > lh(cs[0]) and min(below) < up:
            del out[k]
    return out


def _item_after(t: Element, texts: list[Element]) -> int | None:
    """The index in `texts` of the next item under `t` in a column set one a line: a text set alike
    (its type size and ink) at one left edge or on one axis with it, starting within a line and a
    half under it, an item of a column set one a line starting after a break the PDF made (meta
    "item" and "after_break": _split_short, _item_breaks)."""
    size = t.size or 10.0
    cands = [k for k, u in enumerate(texts) if u is not t and u.kind == "text" and u.meta.get("item") and u.meta.get("after_break")
             and abs(u.size - t.size) <= 0.5 and u.color == t.color and _aligned(t, u)
             and 0 <= u.bbox[1] - t.bbox[3] <= 1.5 * size]
    return min(cands, key=lambda k: texts[k].bbox[1], default=None)


def _heads_items(t: Element, texts: list[Element]) -> bool:
    """`t` heads a column of items set one a line: SHORT_MIN_LINES - 1 items or more follow it down
    the column, one after another (_item_after)."""
    cur, n = t, 0
    while (k := _item_after(cur, texts)) is not None:
        cur, n = texts[k], n + 1
    return n >= SHORT_MIN_LINES - 1


BESIDE_GAP = 1.0        # a caption set beside its picture starts within a line of its right edge
BESIDE_CENTRE = 0.2     # ...its middle level with the picture's: within this share of the picture's height
BESIDE_WORDS = 30       # a caption is a name and a line or two, never a passage
BESIDE_MIN_LINES = 3    # the picture is at least this many of the caption's lines high
BESIDE_MAX_LINES = 12   # ...and at most this many: a product shot, not a photo tile


def _captions_beside(pictures: list[tuple], texts: list[Element], fills: list[tuple],
                     skip: set[int], largest: float = 0.0) -> dict[int, list[Element]]:
    """{picture index: its caption}: a product's name (and the lines under it, a few at most) set right
    beside the picture on its right — starting within a line of its right edge (or a little over
    it), its middle level with the picture's middle, within its height (a line over or under it), nothing between
    them, the same filled panel — as a grid of products names each one at its side. Such a name
    lies centred under the product below it too, so it is read as the caption of the one it sits
    beside first, and never as the caption of the one above it (_captions_under). The lines of
    the caption are a stack of texts each right under the last, sharing its middle or its left
    edge. Never a caption: a list item, a text in the page's largest type, one with no word in it."""
    def lh(t: Element) -> float:
        return (t.bbox[3] - t.bbox[1]) / max(1, t.lines)

    # (a word on a badge of its own beside a picture — "On Track" on its pill — is a status, not its name)
    def ok(t: Element, lines: int = 3) -> bool:
        return (t.kind == "text" and t.lines <= lines and not t.meta.get("bullet") and not t.meta.get("bg")
                and any(ch.isalpha() for ch in t.text)
                and not lead_list_mark(t.text) and not (largest and t.size >= largest - 0.5))
    # (a name opens the caption; the lines under it may run to four: "Coconut | Coriander | Peanut |
    # Tamarind | Tomato Chutney" set narrow beside its packs)
    cands = sorted((t for t in texts if ok(t, 4)), key=lambda t: (t.bbox[1], t.bbox[0]))
    # each picture as it is shown: cut short of the words set on its edge (_trim), as page_elements cuts it
    pictures = [_trim(p, [t.bbox for t in texts]) for p in pictures]
    used: set[int] = set()
    out: dict[int, list[Element]] = {}
    for t in cands:
        if id(t) in used or not ok(t, 4):
            continue
        # the caption's stack: texts right under it (within half a line), centred on it or flush left
        stack = [t]
        for u in cands:
            last = stack[-1]
            if len(stack) >= 3 or id(u) in used or u is t or u in stack:
                continue
            w = max(u.bbox[2] - u.bbox[0], last.bbox[2] - last.bbox[0])
            if -1 <= u.bbox[1] - last.bbox[3] <= 0.5 * lh(last) and (
                    abs((u.bbox[0] + u.bbox[2]) - (last.bbox[0] + last.bbox[2])) / 2 <= 0.25 * w
                    or abs(u.bbox[0] - last.bbox[0]) <= 0.5 * lh(last)):
                stack.append(u)
        box = (min(s.bbox[0] for s in stack), min(s.bbox[1] for s in stack),
               max(s.bbox[2] for s in stack), max(s.bbox[3] for s in stack))
        if sum(len(s.text.split()) for s in stack) > BESIDE_WORDS:
            continue
        line = lh(t)
        # (a name stands alone beside its product: a line in a column of lines — an entry of a
        # contents list beside a photo — has others right over or under it, within two lines)
        if any(o.kind == "text" and all(o is not x for x in stack) and min(o.bbox[2], box[2]) - max(o.bbox[0], box[0]) > 0
               and (0 <= box[1] - o.bbox[3] <= 2 * line or 0 <= o.bbox[1] - box[3] <= 2 * line) for o in texts):
            continue
        # (words set between two pictures — inside a wreath drawn as its two halves — are that
        # drawing's words, no name beside a product)
        if any(-0.5 * line <= p[0] - box[2] <= BESIDE_GAP * line and min(p[3], box[3]) - max(p[1], box[1]) > 0 for p in pictures):
            continue
        best = None
        for k, p in enumerate(pictures):
            if k in skip or k in out:
                continue
            ph = p[3] - p[1]
            gap = box[0] - p[2]
            # (an icon a line or two high beside its text is a list's mark, not a product with its name;
            # a photo many times the line's height beside a small word is a tile beside a card of text)
            if not BESIDE_MIN_LINES * line <= ph <= BESIDE_MAX_LINES * line:
                continue
            if not -0.5 * line <= gap <= BESIDE_GAP * line \
                    or abs((box[1] + box[3]) / 2 - (p[1] + p[3]) / 2) > BESIDE_CENTRE * ph \
                    or box[1] < p[1] - line or box[3] > p[3] + line or _apart(p, box, fills, pictures):
                continue
            lane = (min(p[2], box[0]), max(p[1], box[1]), max(p[2], box[0]), min(p[3], box[3]))
            if any(j != k and _overlap(lane, o) > 0 for j, o in enumerate(pictures)) or \
                    any(_overlap(box, o) > 0.1 * _area(box) for o in pictures):
                continue                   # another picture between them, or the words lie on one
            if best is None or gap < best[0]:
                best = (gap, k)
        if best is not None:
            out[best[1]] = stack
            used |= {id(s) for s in stack}
    return out


def _titles_over(pictures: list[tuple], texts: list[Element], frames: list[tuple] = (),
                 worded: set | frozenset = frozenset()) -> dict[int, Element]:
    """{picture index: its title}: a text of one or two short lines (twelve words at most), set
    directly over the picture — its bottom within a line and a half of the picture's top — and
    within its width, not a label bar, not in the page's largest type (the page's own title),
    and over no other picture. A picture drawn inside a frame of its own (`frames`: the page's
    drawn boxes; one that holds no other picture) takes the title set at the frame's top, within
    the frame's width — a chart's name at its panel's top-left, left of the chart itself."""
    if not texts:
        return {}
    first = _titles_over_pass(pictures, texts, frames, {}, worded)
    # In a grid of pictures each titled from above (two or more found so), a line set between two
    # pictures heads the one under it, when the one above already has its title over it — it is no
    # caption of that one ("Digital capabilities" under the first row's photo, over its own).
    if len(first) >= 2:
        return _titles_over_pass(pictures, texts, frames, first, worded)
    return first


def _titles_over_pass(pictures: list[tuple], texts: list[Element], frames: list, titled: dict,
                      worded: set | frozenset = frozenset()) -> dict[int, Element]:
    """One pass of _titles_over; `titled`: the titles a first pass found (their pictures take no
    caption under them); `worded`: the pictures with words of their own set on them (a label pill
    drawn as an image carries its name, and takes no line centred over it as a title)."""
    largest = max(e.size for e in texts)
    out: dict[int, Element] = dict(titled)
    for k, p in enumerate(pictures):
        if k in out:
            continue
        own = [f for f in frames if _inside(p, f, pad=2.0) and 1.1 * _area(p) < _area(f) < 4 * _area(p)
               and not any(j != k and _inside(q, f, pad=2.0) for j, q in enumerate(pictures))]
        fr = min(own, key=_area) if own else None
        best = None
        for t in texts:
            tb = t.bbox
            lh = (tb[3] - tb[1]) / max(1, t.lines)
            if t.lines > 2 or len(t.text.split()) > TITLE_MAX_WORDS or t.meta.get("bg") or is_bullet(t) or t.size >= largest - 0.1 \
                    or not t.safe:
                continue
            # (within its width: starting over it, at most a fifth of its width past its right edge;
            # a line starting past its right edge shares none of its width — a unit key, "(₹ cr.)",
            # set beside a chart's top-right corner — and is set beside it, not over it)
            within = p[0] - 2 <= tb[0] < p[2] and tb[2] <= p[2] + 0.2 * (p[2] - p[0])
            # (or centred over it: its middle in the picture's middle third — a column's name set
            # wider than the icon under it)
            w3 = (p[2] - p[0]) / 3
            centred = k not in worded and p[0] + w3 <= (tb[0] + tb[2]) / 2 <= p[2] - w3
            framed = fr is not None and _inside(tb, fr, pad=1.0)
            if not (p[1] - 1.5 * lh <= tb[3] <= p[1] + 0.5 * lh and (within or centred or framed)):
                continue
            others = [q for j, q in enumerate(pictures) if j != k and min(tb[2], q[2]) - max(tb[0], q[0]) > 0
                      and 0 <= q[1] - tb[3] <= 2 * lh]
            # a line set directly under another picture as well is that picture's caption
            under = [q for j, q in enumerate(pictures) if j != k and j not in titled and min(tb[2], q[2]) - max(tb[0], q[0]) > 0
                     and -0.5 * lh <= tb[1] - q[3] <= 2 * lh]
            if others or under or any(t is v for v in out.values()):
                continue
            if best is None or tb[3] > best.bbox[3]:
                best = t
        if best is not None:
            out[k] = best
    return out


def _axis_words(text: str) -> bool:
    """Words that can be a chart's axis set under its picture: periods — short tokens with a digit,
    "Q2", "FY27", "Sep-25", "2026" — or dates, and at least two of them unless the one is a period.
    A bare number alone is no axis: a figure set large under a photo ("29" over "hotels in 24
    months") is the page's own text, never a label laid on the photo."""
    ws = text.split()
    return bool(ws) and all(layout._period_word(w) or (_DIGIT.search(w) and len(w) <= 6) for w in ws) \
        and (len(ws) > 1 or layout._period_word(ws[0]))


def _area(b) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _filled_paths(page: pymupdf.Page) -> list[tuple]:
    """(rect, #rrggbb fill, parts) of each filled vector path: `parts` is about how many shapes
    the path draws (a chart's bars of one series are often one path of several rectangles or
    four-sided outlines)."""
    out: list[tuple] = []

    def take(d):
        fill = d.get("fill")
        if not fill:
            return
        items = d.get("items") or []
        rects = sum(1 for it in items if it[0] in ("re", "qu"))
        sides = sum(1 for it in items if it[0] in ("l", "c"))
        r = d["rect"]
        # A path that draws several shapes standing apart (a series' bars, filled in one go) and
        # spans more of the page than a shape can (_drawn_charts takes none over a quarter of it:
        # that is a panel or the page's ground) is those shapes, each with its own box, as the
        # extractor counts them (pdf._filled_marks) — so a bar chart across the slide is still
        # found. A smaller path stays one shape of `parts` shapes, as before.
        big = (r[2] - r[0]) * (r[3] - r[1]) > 0.25 * page.rect.width * page.rect.height
        parts = pdf_mod._subpath_boxes(items) if big and rects + sides // 4 > 1 else []
        if len(parts) >= 2 and not any(a.intersects(b) for i, a in enumerate(parts) for b in parts[i + 1:]):
            out.extend(((b.x0, b.y0, b.x1, b.y1), _rgb_hex(fill), 1) for b in parts)
            return
        out.append(((r[0], r[1], r[2], r[3]), _rgb_hex(fill), max(1, rects + sides // 4)))
    try:
        page.get_cdrawings(callback=take)
    except Exception:  # noqa: BLE001 - nothing found is a safe answer
        return []
    return out


def _drawn_lines(region: tuple, page: pymupdf.Page, text_blocks: list[dict]) -> list[tuple]:
    """A line chart inside an extractor's chart region (pdf._line_series: a stroked series over
    periods with its values by it): the line and its axis, with the words set inside the region
    round it — its values and period labels, each a short block — one picture. Never a block of
    running text (wider than the chart)."""
    out = []
    for r in pdf_mod._line_series(page):
        g = (r.x0, r.y0, r.x1, r.y1)
        if not (region[0] - 1 <= (g[0] + g[2]) / 2 <= region[2] + 1 and region[1] - 1 <= (g[1] + g[3]) / 2 <= region[3] + 1):
            continue
        box = list(g)
        for t in text_blocks:
            tb = t["bbox"]
            lines = [_line_text(ln).split() for ln in t["lines"] if _line_text(ln).strip()]
            # (a block of labels: each line a few words holding a figure or a period, "16%",
            # "Avg 21%", "FY24" — however many such lines one block holds)
            labels = lines and all(len(ws) <= 4 and any(any(ch.isdigit() for ch in w) or layout._period_word(w) for w in ws)
                                   for ws in lines)
            if labels and region[0] <= (tb[0] + tb[2]) / 2 <= region[2] and region[1] <= (tb[1] + tb[3]) / 2 <= region[3] \
                    and tb[2] - tb[0] <= 1.5 * (g[2] - g[0]):
                box = [min(box[0], tb[0]), min(box[1], tb[1]), max(box[2], tb[2]), max(box[3], tb[3])]
        out.append(tuple(box))
    return out


def _drawn_charts(region: tuple, paths: list[tuple], furniture: list[tuple], text_blocks: list[dict],
                  W: float, H: float, logos: list | None = None, frames: list = ()) -> list[tuple]:
    """The charts drawn with shapes inside an extractor's chart region: clusters of at least
    three coloured shapes (bars, slices) that hold no words of their own (a bar may carry its
    value), a bar's width or so apart, each taken with the words set directly round it — its
    values, axis labels, legend and name. A shape behind a sentence or a label (a card, a
    panel, a label bar), the page's background and its running header and footer are not
    bars. Shapes in different panels the page draws (`frames`, _framed_apart: one in a panel, the
    other outside it) belong to different charts, however near: a panel's border parts them."""
    def words_in(f) -> bool:
        return any(_inside(t["bbox"], f, pad=2.0) and sum(ch.isalpha() for ln in t["lines"] for sp in ln["spans"]
                                                          for ch in (sp.get("text") or "".join(c["c"] for c in sp.get("chars", [])))) >= 2
                   for t in text_blocks)
    inner = [(f, colour, k) for f, colour, k in paths
             if region[0] - 1 <= (f[0] + f[2]) / 2 <= region[2] + 1 and region[1] - 1 <= (f[1] + f[3]) / 2 <= region[3] + 1
             and f[2] - f[0] >= 2 and f[3] - f[1] >= 2 and _lum(colour) <= BAR_MAX_LUM and _area(f) <= 0.25 * W * H
             and not any(_overlap(f, r) > 0.5 * _area(f) for r in furniture)]
    # cards of words, in any colour (a near-white card still holds its icon)
    cards = [f for f, _c, _k in paths
             if region[0] - 1 <= (f[0] + f[2]) / 2 <= region[2] + 1 and region[1] - 1 <= (f[1] + f[3]) / 2 <= region[3] + 1
             and _area(f) <= 0.25 * W * H and words_in(f)]
    # a shadow or outline drawn under a card is the card's, not a bar
    # An icon drawn on a card is the card's: the shapes on a card of words that cover little of
    # it (under a quarter). Shapes that fill much of a box of words are a chart's bars on its
    # plot area.
    def on(f, c):
        return _overlap(f, c) > 0.5 * _area(f)
    icons = set()
    for c in cards:
        mine = [f for f, _c, _k in inner if f != c and on(f, c)]
        if mine and sum(_area(f) for f in mine) < 0.25 * _area(c):
            icons.update(mine)
    shapes = [(f, k) for f, _c, k in inner if f not in cards and f not in icons and _area(f) >= BAR_MIN_AREA]
    # brand logos drawn in vectors in a row, on a card or not (_logo_strip): one picture, when
    # no chart is found
    def strip() -> list:
        bare = [(f, c) for f, c, _k in inner if f not in cards and _area(f) >= BAR_MIN_AREA]
        row = _logo_strip(bare)
        if row:
            return [row]
        # (no strip either: the logos drawn in several inks, for the caller to set beside the
        # pictures they name — `logos`)
        if logos is not None:
            logos.extend(tuple(m[0]) for m in _marks(bare) if len(m[1]) >= LOGO_MIN_COLOURS)
        return []
    if sum(k for _f, k in shapes) < 3:
        return strip()
    widths = sorted(min(f[2] - f[0], f[3] - f[1]) / max(1, k ** 0.5) for f, k in shapes)
    gap = max(6.0, 1.5 * widths[len(widths) // 2])      # bars stand about a bar's width apart
    groups: list[list] = [[list(f), k, [f]] for f, k in shapes]
    merged = True
    while merged:
        merged = False
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                a, b = groups[i][0], groups[j][0]
                if a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3] \
                        and not _framed_apart(a, b, frames):
                    groups[i] = [[min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])], groups[i][1] + groups[j][1],
                                 groups[i][2] + groups[j][2]]
                    groups.pop(j)
                    merged = True
                    break
            if merged:
                break
    # A small cluster of shapes (a logo drawn in vectors among others: a grid of brand marks) set
    # next to a drawing big enough to keep — no farther from its shapes than the cluster's own
    # shorter side — is part of that drawing: never a piece cut off and lost. (Shapes holding words,
    # cards, icons on cards and furniture are none of these shapes.) It joins once the drawing's
    # own words are gathered, and brings none: a heading near the cluster stays the page's.
    def kept(g) -> bool:
        return g[1] >= 3 and _area(g[0]) >= 0.01 * W * H
    smalls = [g[0] for g in groups if not kept(g)]
    out = []
    for box, count, bars in groups:
        # three bars or more, over an area a chart takes (not an icon's few strokes)
        if count < 3 or _area(box) < 0.01 * W * H:
            continue
        # the words set round the bars: inside them, or over/under them within a line and a half,
        # across from them; a short block (a value, a label, a legend line, the chart's name), or
        # a block of many lines that are each a value or a period (a chart's values or its axis
        # stored as one block, a line per label: no running text). Beside the bars, within a
        # line's height of them, a block whose every line sits on the row of a bar: the names of
        # bars drawn across the page ("Facewash" ... its bar).
        # A block's line height is the height of one of its lines: a row of labels stored as one
        # block (the years under the bars, a line each, side by side) is one line high, however
        # many lines it holds. A block set on a label bar that is none of the chart's shapes (a
        # caption bar under it, another figure's caption over it) is the page's text, not the
        # chart's words. A row of names set side by side, a line each, under or over the bars
        # (the categories under a column chart) is the chart's labels, however many they are.
        bars0 = list(bars)
        others = [(f, c) for f, c, _k in paths if f not in bars0]
        grew = True
        while grew:
            grew = False
            for t in text_blocks:
                tb = t["bbox"]
                lines = [ln for ln in t["lines"] if _line_text(ln).strip()]
                hs = sorted(ln["bbox"][3] - ln["bbox"][1] for ln in lines) or [0.0]
                lh = max((tb[3] - tb[1]) / max(1, len(t["lines"])), hs[len(hs) // 2])
                if tb[2] - tb[0] > 1.5 * (box[2] - box[0]) or _inside(tb, box, pad=0.5) or _panel_for(tuple(tb), others):
                    continue
                mids = [(ln["bbox"][1] + ln["bbox"][3]) / 2 for ln in lines]
                row = len(lines) >= 2 and max(mids) - min(mids) <= 0.5 * lh
                labels = len(lines) <= 3 or row or all(all(layout._period_word(w) or layout.is_numeric_cell(w.rstrip("%"))
                                                           for w in _line_text(ln).split()) for ln in lines)
                across = min(tb[2], box[2]) - max(tb[0], box[0]) > 0
                near = box[1] - 1.5 * lh <= tb[3] and tb[1] <= box[3] + 1.5 * lh
                beside = (0 <= box[0] - tb[2] <= lh or 0 <= tb[0] - box[2] <= lh) and lines and all(
                    any(f[1] - 1 <= (ln["bbox"][1] + ln["bbox"][3]) / 2 <= f[3] + 1 for f in bars0) for ln in lines)
                if (across and near and labels) or beside:
                    box = [min(box[0], tb[0]), min(box[1], tb[1]), max(box[2], tb[2]), max(box[3], tb[3])]
                    grew = True
        own = [min(f[0] for f in bars0), min(f[1] for f in bars0), max(f[2] for f in bars0), max(f[3] for f in bars0)]
        joined = True
        while joined:
            joined = False
            for sb in list(smalls):
                pad = min(sb[2] - sb[0], sb[3] - sb[1])
                if own[0] - pad <= sb[2] and sb[0] - pad <= own[2] and own[1] - pad <= sb[3] and sb[1] - pad <= own[3] \
                        and not _framed_apart(own, sb, frames):
                    own = [min(own[0], sb[0]), min(own[1], sb[1]), max(own[2], sb[2]), max(own[3], sb[3])]
                    box = [min(box[0], sb[0]), min(box[1], sb[1]), max(box[2], sb[2]), max(box[3], sb[3])]
                    smalls.remove(sb)
                    joined = True
        out.append(tuple(box))
    return out or strip()


PIE_POINT = 1.5       # pt: the slices of one pie meet at one point, to a point and a half
PIE_ROUND = 0.1       # ...and every end of their arcs lies at one distance from it (the radius), within a tenth


def _pies(page: pymupdf.Page) -> list[tuple]:
    """The pies drawn with shapes on the page, each the box round its slices. A slice is a filled
    path of two straight sides from one point (the pie's middle) and its arc between their other
    ends (one curve or more); a pie is two slices or more in two fills or more that meet at the
    same middle, the ends of all their arcs at one distance from it (its radius). Read from the
    paths one at a time (a callback), never page.get_drawings."""
    wedges: list[tuple] = []                        # (middle, radius, box, fill)

    def take(d):
        fill = d.get("fill")
        items = d.get("items") or []
        if not fill or not any(it[0] == "c" for it in items):
            return
        sides = [it for it in items if it[0] == "l"]
        if len(sides) != 2 or any(it[0] not in ("l", "c") for it in items):
            return
        ends = [(float(p[0]), float(p[1])) for it in sides for p in (it[1], it[2])]
        mid = next((q for q in ends if sum(1 for o in ends if abs(o[0] - q[0]) <= PIE_POINT and abs(o[1] - q[1]) <= PIE_POINT) >= 2), None)
        if mid is None:
            return
        rim = [(float(p[0]), float(p[1])) for it in items for p in (it[1], it[-1])
               if abs(p[0] - mid[0]) > PIE_POINT or abs(p[1] - mid[1]) > PIE_POINT]
        dist = [((x - mid[0]) ** 2 + (y - mid[1]) ** 2) ** 0.5 for x, y in rim]
        if not dist or max(dist) > (1 + PIE_ROUND) * min(dist):
            return
        r = d["rect"]
        wedges.append((mid, sum(dist) / len(dist), (r[0], r[1], r[2], r[3]), tuple(fill)))
    try:
        page.get_cdrawings(callback=take)
    except Exception:  # noqa: BLE001 - nothing found is a safe answer
        return []
    out, used = [], set()
    for i, (m, rad, _b, _f) in enumerate(wedges):
        if i in used:
            continue
        group = [k for k, (m2, r2, _b2, _f2) in enumerate(wedges) if k not in used
                 and abs(m2[0] - m[0]) <= PIE_POINT and abs(m2[1] - m[1]) <= PIE_POINT and abs(r2 - rad) <= PIE_ROUND * rad]
        if len(group) >= 2 and len({wedges[k][3] for k in group}) >= 2:
            used.update(group)
            bs = [wedges[k][2] for k in group]
            out.append((min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)))
    return out


def _pie_charts(region: tuple, pies: list[tuple], text_blocks: list[dict]) -> list[tuple]:
    """The pies (_pies) whose middle lies in an extractor's chart region, each with the labels set
    on or across its slices (a text block overlapping its box: "Employees, 5%" set half outside
    its thin slice): one picture, its labels laid over it. A name set above it, clear of it, stays
    the page's text."""
    out = []
    for p in pies:
        cx, cy = (p[0] + p[2]) / 2, (p[1] + p[3]) / 2
        if not (region[0] <= cx <= region[2] and region[1] <= cy <= region[3]):
            continue
        box = list(p)
        for t in text_blocks:
            tb = t["bbox"]
            if _overlap(tb, p) > 0:
                box = [min(box[0], tb[0]), min(box[1], tb[1]), max(box[2], tb[2]), max(box[3], tb[3])]
        out.append(tuple(box))
    return out


MARK_ROW_MIN = 3      # a strip of logos: three marks or more in a row
LOGO_MIN_COLOURS = 2  # a logo is drawn in two inks or more; an icon is line art in one


def _logo_strip(shapes: list[tuple]) -> tuple | None:
    """No chart, but marks drawn in vectors set side by side in a row (_mark_row), most of them
    drawn in several colours (brand logos; an icon is one ink): the strip they make, one picture,
    never dropped for being no chart. `shapes` are (box, #colour) of filled shapes holding no
    words; a mark is a cluster of them about a letter's width apart."""
    if len(shapes) < MARK_ROW_MIN:
        return None
    marks = _marks(shapes)
    run = _mark_row([tuple(m[0]) for m in marks])
    if run is None:
        return None
    inside = [m for m in marks if _inside(m[0], run, pad=0.5)]
    many = sum(1 for m in inside if len(m[1]) >= LOGO_MIN_COLOURS)
    return run if 2 * many > len(inside) else None


def _marks(shapes: list[tuple]) -> list[list]:
    """Filled shapes (box, #colour) about a letter's width apart joined into marks: [box, colours]."""
    if not shapes:
        return []
    sides = sorted(min(f[2] - f[0], f[3] - f[1]) for f, _c in shapes)
    gap = max(3.0, sides[len(sides) // 2])
    # shapes about a letter's width apart are one mark (joined in one pass, union-find)
    up = list(range(len(shapes)))

    def root(i: int) -> int:
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i
    order = sorted(range(len(shapes)), key=lambda i: shapes[i][0][0])
    for x, i in enumerate(order):
        a = shapes[i][0]
        for j in order[x + 1:]:
            b = shapes[j][0]
            if b[0] - gap > a[2]:
                break
            if a[1] - gap <= b[3] and b[1] - gap <= a[3]:
                up[root(j)] = root(i)
    groups: dict[int, list] = {}
    for i, (f, c) in enumerate(shapes):
        g = groups.setdefault(root(i), [list(f), set()])
        g[0] = [min(g[0][0], f[0]), min(g[0][1], f[1]), max(g[0][2], f[2]), max(g[0][3], f[3])]
        g[1].add(c)
    return list(groups.values())


def _mark_row(boxes: list) -> tuple | None:
    """The union of the longest run of boxes set side by side on one row (their heights overlap by
    half the smaller one at least), each no farther from the next than the wider of the two is
    wide — when it holds MARK_ROW_MIN of them or more."""
    best: list = []
    for start in sorted(boxes, key=lambda b: b[0]):
        run = [start]
        for b in sorted(boxes, key=lambda b: b[0]):
            a = run[-1]
            if b[0] <= a[0]:
                continue
            h = min(a[3] - a[1], b[3] - b[1])
            if min(a[3], b[3]) - max(a[1], b[1]) >= 0.5 * h and 0 <= b[0] - a[2] <= max(a[2] - a[0], b[2] - b[0]):
                run.append(b)
        if len(run) > len(best):
            best = run
    if len(best) < MARK_ROW_MIN:
        return None
    return (min(b[0] for b in best), min(b[1] for b in best), max(b[2] for b in best), max(b[3] for b in best))


# A brand mark drawn in vectors (a logo's letterforms and emblem as filled paths, not an image):
# found page-wide, not only inside a region the extractor read as a chart.
MARK_JOIN_MAX = 4.0     # points: the paths of one mark stand at most this far apart (the letters of a
                        # word, a tagline under its name); marks in a row of logos stand further apart
MARK_JOIN_SHARE = 0.5   # ...and at most half the smaller path's size apart (a speck joins only what it touches)
WORD_SPACE = 0.5        # pieces of one wordmark on a line (its words) stand under half their height apart
LETTER_MATCH = 0.1      # ...or a letter's height apart, when set in one ink, one height, one baseline (to a tenth)
LETTERING_WORDS = 3     # a name drawn as lettering: three words or more set as one line of shapes
MARK_BESIDE = 1.5       # a brand mark stands within one and a half of its own size of the picture it brands
MARK_HOST_TALL = 1.5    # ...a picture standing half again as tall as the mark (its products); logos of a row are alike
SPECK_PT = 1.0          # points: a path under a point across is a speck of a drawing's detail, in no mark's outline
MARK_MIN_SEGMENTS = 20  # a mark has many segments (curved letterforms, an emblem); a bar, a box or a rule a handful


def _vector_marks(page: pymupdf.Page, skip: set | frozenset = frozenset()) -> list[list]:
    """The small vector paths of the page joined into marks: [box, inks, segments, curves, words] for each
    group of paths set about a stroke apart (MARK_JOIN_MAX, MARK_JOIN_SHARE), and the groups of one
    line set a word space apart (WORD_SPACE) joined again — so "ITC HOTELS LIMITED" drawn letter by
    letter is one mark. Paths bigger than ICON_MAX_SHARE of the page (a panel, the page's ground),
    bare strokes of a segment or two (a rule, a connector) and the page's running furniture (`skip`,
    rounded boxes) are no part of any mark. Paths are streamed (get_cdrawings with a callback); a
    page's marks are read once per open document (page_elements runs more than once a build)."""
    # (kept with the document itself, _answers: never read for a later one with the same id())
    known = _answers(page.parent).setdefault("marks", {})
    key = (page.number, tuple(sorted(skip)))
    if key not in known:
        known[key] = _read_marks(page, skip)
    return [[list(g[0]), set(g[1]), *g[2:]] for g in known[key]]


PATH_PAGES_KEPT = 4    # pages whose paths stay read (page_paths): the page being laid out, and a few before it


def page_paths(page: pymupdf.Page) -> list[tuple]:
    """(rect, fill, stroke colour, segments, curves, opacity) of every vector path on the page, the rect in
    upright page space (as pdf.vector_paths), read once per page of an open document (kept with
    the document: _answers, the last PATH_PAGES_KEPT pages) by streaming the paths (get_cdrawings
    with a callback) — never all at once. A page of vector art is read once, however many rules
    look at its paths."""
    known = _answers(page.parent).setdefault("paths", {})
    if page.number not in known:
        out: list[tuple] = []
        m = pdf_mod.upright(page)

        cap = ICON_MAX_SHARE * page.rect.width * page.rect.height

        def take(d):
            items = d.get("items") or ()
            r = pymupdf.Rect(d["rect"]) if m is None else pymupdf.Rect(d["rect"]) * m
            # (curves are counted only where a mark can be: never in a speck or a panel)
            mark = max(r.width, r.height) >= SPECK_PT and r.width * r.height <= cap
            out.append((r, d.get("fill"), d.get("color"), len(items),
                        sum(1 for it in items if it[0] == "c") if mark else 0,
                        d.get("fill_opacity") if d.get("fill") is not None else d.get("stroke_opacity")))
        try:
            page.get_cdrawings(callback=take)
        except Exception:  # noqa: BLE001 - nothing read: no paths
            out = []
        # (the last few pages read are kept, never a whole document's art at once)
        while len(known) >= PATH_PAGES_KEPT:
            del known[next(iter(known))]
        known[page.number] = out
    return known[page.number]


def _read_marks(page: pymupdf.Page, skip: set | frozenset) -> list[list]:
    W, H = page.rect.width, page.rect.height
    paths: list[tuple] = []
    for r, fill, stroke, n_items, n_curves, alpha in page_paths(page):
        ink = fill if fill is not None else stroke
        # (a see-through path — a sheen or a watermark, under half opaque — is no part of a mark)
        if ink is None or not n_items or (fill is None and n_items <= 2) or (alpha is not None and alpha < 0.5):
            continue
        if r.width * r.height > ICON_MAX_SHARE * W * H or max(r.width, r.height) < SPECK_PT:
            continue
        box = (r.x0, r.y0, r.x1, r.y1)
        if tuple(round(v) for v in box) in skip:
            continue
        paths.append((box, _rgb_hex(ink), n_items, n_curves))
    if not paths:
        return []
    # Paths about a stroke apart are one mark: each path's box is painted on a grid of half points,
    # grown by half the gap it may close (MARK_JOIN_MAX, or MARK_JOIN_SHARE of its size: a speck
    # closes only what it touches), and the painted areas that touch are one mark — read row by
    # row as runs, so a page of vector art takes one pass, not a comparison of every pair.
    S = 2.0
    x_lo = min(b[0] for b, *_ in paths) - MARK_JOIN_MAX
    y_lo = min(b[1] for b, *_ in paths) - MARK_JOIN_MAX
    x_hi = max(b[2] for b, *_ in paths) + MARK_JOIN_MAX
    y_hi = max(b[3] for b, *_ in paths) + MARK_JOIN_MAX
    grid = np.zeros((int((y_hi - y_lo) * S) + 2, int((x_hi - x_lo) * S) + 2), dtype=bool)
    cells = []
    for b, *_ in paths:
        g = max(0.5, min(MARK_JOIN_MAX, MARK_JOIN_SHARE * max(b[2] - b[0], b[3] - b[1])) / 2)
        c = (int((b[0] - g - x_lo) * S), int((b[1] - g - y_lo) * S), int((b[2] + g - x_lo) * S), int((b[3] + g - y_lo) * S))
        grid[c[1]:c[3] + 1, c[0]:c[2] + 1] = True
        cells.append(c)
    label = np.zeros(grid.shape, dtype=np.int32)
    up: list[int] = [0]

    def root(i: int) -> int:
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i
    prev: list[tuple] = []
    for y in np.flatnonzero(grid.any(axis=1)):
        row = grid[y].astype(np.int8)
        edges = np.flatnonzero(np.diff(np.concatenate(([0], row, [0]))))
        runs = []
        k = 0
        for x0, x1 in zip(edges[::2], edges[1::2]):
            up.append(len(up))
            r_ = len(up) - 1
            while k < len(prev) and prev[k][1] <= x0:
                k += 1
            q = k
            while q < len(prev) and prev[q][0] < x1:
                if prev[q][3] == y - 1:
                    up[root(prev[q][2])] = root(r_)
                q += 1
            runs.append((x0, x1, r_, y))
            label[y, x0:x1] = r_
        prev = runs
    groups: dict[int, list] = {}
    for (b, c, n_, k_), cell in zip(paths, cells):
        g = groups.setdefault(root(int(label[cell[1], cell[0]])), [list(b), set(), 0, 0, 1])
        g[0] = [min(g[0][0], b[0]), min(g[0][1], b[1]), max(g[0][2], b[2]), max(g[0][3], b[3])]
        g[1].add(c)
        g[2] += n_
        g[3] += k_
    pieces = list(groups.values())
    # the words of one wordmark: pieces of like height on one line, a word space apart (one pass,
    # pieces in order across the page; a piece's next word starts within its own height of it)
    pieces.sort(key=lambda g: g[0][0])
    up2 = list(range(len(pieces)))

    def root2(i: int) -> int:
        while up2[i] != i:
            up2[i] = up2[up2[i]]
            i = up2[i]
        return i
    for i, a in enumerate(pieces):
        ha = a[0][3] - a[0][1]
        for j in range(i + 1, len(pieces)):
            b = pieces[j]
            if b[0][0] - a[0][2] > ha:
                break
            hb = b[0][3] - b[0][1]
            lo = min(ha, hb)
            # (words of one lettering — one ink, one letter height, one baseline — stand up to a
            # letter's height apart: a name set in spaced capitals, "ITC  HOTELS  LIMITED")
            lettering = len(a[1]) == 1 and a[1] == b[1] and max(ha, hb) <= (1 + LETTER_MATCH) * lo \
                and abs(a[0][3] - b[0][3]) <= LETTER_MATCH * lo and abs(a[0][1] - b[0][1]) <= LETTER_MATCH * lo
            if lo < 2.0 or max(ha, hb) > 1.5 * lo or min(a[0][3], b[0][3]) - max(a[0][1], b[0][1]) < 0.5 * lo \
                    or b[0][0] - a[0][2] > (1.0 if lettering else WORD_SPACE) * lo:
                continue
            up2[root2(j)] = root2(i)
    joined: dict[int, list] = {}
    for i, g in enumerate(pieces):
        m_ = joined.get(root2(i))
        if m_ is None:
            joined[root2(i)] = [list(g[0]), set(g[1]), g[2], g[3], 1]
            continue
        m_[0] = [min(m_[0][0], g[0][0]), min(m_[0][1], g[0][1]), max(m_[0][2], g[0][2]), max(m_[0][3], g[0][3])]
        m_[1] |= g[1]
        m_[2] += g[2]
        m_[3] += g[3]
        m_[4] += 1
    marks = list(joined.values())
    return [g for g in marks if g[2] >= MARK_MIN_SEGMENTS and g[3] > 0
            and SPECK_SHARE * W * H <= _area(g[0]) <= ICON_MAX_SHARE * W * H]


def _shows(page: pymupdf.Page, b) -> bool:
    """Something shows in the box as the page is drawn: not a flat patch of one colour (a mark
    drawn in white on the white page, or hidden under a panel, shows nothing)."""
    try:
        r = pymupdf.Rect(b)
        z = 48 / max(1.0, r.width, r.height)
        pix = page.get_pixmap(clip=r, matrix=pymupdf.Matrix(z, z), alpha=False)
        n, s = pix.n, pix.samples
    except Exception:  # noqa: BLE001 - a box we can't draw shows nothing we could keep
        return False
    px = [(s[i], s[i + 1], s[i + 2]) for i in range(0, len(s) - n + 1, n)]
    if not px:
        return False
    lo = [min(c[j] for c in px) for j in range(3)]
    hi = [max(c[j] for c in px) for j in range(3)]
    return max(hi[j] - lo[j] for j in range(3)) > 255 * INK_TOLERANCE


def _clear_between(a, b, blockers: list) -> bool:
    """Nothing (no word, no other picture: `blockers`) lies in the gap between boxes a and b."""
    if min(a[3], b[3]) - max(a[1], b[1]) > 0:          # side by side: the gap across their shared rows
        gap = (min(a[2], b[2]), max(a[1], b[1]), max(a[0], b[0]), min(a[3], b[3]))
    else:                                              # one over the other: the gap down their shared columns
        gap = (max(a[0], b[0]), min(a[3], b[3]), min(a[2], b[2]), max(a[1], b[1]))
    if gap[2] <= gap[0] or gap[3] <= gap[1]:
        return True                                    # touching or overlapping: no gap
    return not any(o[0] < gap[2] and gap[0] < o[2] and o[1] < gap[3] and gap[1] < o[3] for o in blockers)


def _beside_picture(m, pictures: list, words: list, row_only: bool = False, page_w: float = 0.0) -> tuple | None:
    """A mark set beside a picture as its brand: on the picture's row (half the mark's height level
    with it) no farther from it than MARK_BESIDE of the mark's own size (its width or height), or over
    or under it (half the mark's width across it) within the mark's own height, or over its corner
    — with no word and no other picture between them. The nearest such picture (one the mark
    meets first: a logo set on the corner of its products' shot belongs to that shot)."""
    mh, mw = m[3] - m[1], m[2] - m[0]
    best, gap = None, None
    for p in pictures:
        if page_w and p[2] - p[0] >= BAND_MIN_WIDTH * page_w:
            continue            # a band across the page (a header strip, a backdrop) is no product shot
        others = [q for q in pictures if q is not p]
        g = max(0.0, p[0] - m[2], m[0] - p[2], p[1] - m[3], m[1] - p[3])
        row = min(m[3], p[3]) - max(m[1], p[1]) >= 0.5 * mh and max(p[0] - m[2], m[0] - p[2]) <= MARK_BESIDE * max(mw, mh)
        col = min(m[2], p[2]) - max(m[0], p[0]) >= 0.5 * mw and max(p[1] - m[3], m[1] - p[3]) <= mh
        # (or set over the picture's corner: the two boxes meet)
        meet = m[0] < p[2] and p[0] < m[2] and m[1] < p[3] and p[1] < m[3]
        if (row or meet or (col and not row_only)) and (gap is None or g < gap) and _clear_between(m, p, words + others):
            best, gap = tuple(p), g
    return best


def _in_mark_row(m, marks: list, words: list) -> bool:
    """A mark in a row of like marks (MARK_ROW_MIN or more, each within SET_SIZE_RATIO of its area,
    their heights half level, each no farther from the next than the wider of the two is wide, no
    word between): a strip of brand logos."""
    alike = [o for o in marks if o is not m and _area(o) and max(_area(m), _area(o)) <= SET_SIZE_RATIO * min(_area(m), _area(o))]
    count = 1
    for side in (1, -1):
        cur = m
        while True:
            nxt = [o for o in alike if side * (o[0] - cur[0]) > 0
                   and min(o[3], cur[3]) - max(o[1], cur[1]) >= 0.5 * min(o[3] - o[1], cur[3] - cur[1])
                   and 0 <= max(o[0] - cur[2], cur[0] - o[2]) <= max(o[2] - o[0], cur[2] - cur[0])
                   and _clear_between(cur, o, words)]
            if not nxt:
                break
            cur = min(nxt, key=lambda o: abs(o[0] - cur[0]))
            alike.remove(cur)
            count += 1
    return count >= MARK_ROW_MIN


def vector_logos(page: pymupdf.Page, text_blocks: list[dict], pictures: list, avoid: list = (),
                 furniture: list = ()) -> list[tuple]:
    """Brand logos drawn in vectors anywhere on the page, each to be kept as a picture (cut from the
    page as drawn): a mark (_vector_marks) with no words of the text layer on it, not already shown
    in a picture or part of a chart or drawing (`avoid`), not the page's running furniture nor the
    template's corner mark (corner_marks) — set beside the picture it brands (a product shot:
    _beside_picture), one of a row of like marks (_in_mark_row), or a name drawn as lettering of
    LETTERING_WORDS words or more (words that exist only as drawn shapes: shown as drawn)."""
    W, H = page.rect.width, page.rect.height
    skip = {tuple(round(v) for v in f) for f in furniture}
    words = [tuple(sp["bbox"]) for b in text_blocks for ln in b.get("lines", ()) for sp in ln.get("spans", ())
             if (sp.get("text") or "".join(c["c"] for c in sp.get("chars", ()))).strip()]
    held = [tuple(p) for p in pictures] + [tuple(a) for a in avoid]
    cands, lettered = [], set()
    for g in _vector_marks(page, skip):
        b = tuple(g[0])
        if any(w[0] < b[2] and b[0] < w[2] and w[1] < b[3] and b[1] < w[3] for w in words):
            continue
        if any(_overlap(b, h) >= 0.5 * _area(b) for h in held) or not _shows(page, b):
            continue
        cands.append(b)
        if g[4] >= LETTERING_WORDS:
            lettered.add(b)
    pics = [tuple(p) for p in pictures]
    small = [p for p in pics if _area(p) <= ICON_MAX_SHARE * W * H]
    # (a set of marks reaching into the corner from the page's content is content, link by link)
    corners = corner_marks(pics + cands, W, H)
    out = []
    for b in cands:
        if b in corners:
            continue
        if b in lettered or _beside_picture(b, pics, words, page_w=W) is not None or _in_mark_row(b, small + cands, words):
            out.append(b)
    return out


def _line_text(ln: dict) -> str:
    """The text of a line of a rawdict block (its spans' text, or their characters)."""
    return "".join(sp.get("text") or "".join(c["c"] for c in sp.get("chars", [])) for sp in ln.get("spans", ()))


def _on_picture(bx, pic) -> bool:
    """A text block set on a picture: inside it, or centred on it with nearly all of it on it
    (a callout whose last letters run a little past the picture's edge)."""
    if _inside(bx, pic):
        return True
    area = (bx[2] - bx[0]) * (bx[3] - bx[1])
    return bool(area) and pic[0] <= (bx[0] + bx[2]) / 2 <= pic[2] and pic[1] <= (bx[1] + bx[3]) / 2 <= pic[3] \
        and _overlap(bx, pic) >= 0.9 * area


def _word_box_shapes(page: pymupdf.Page, fills: list[tuple]) -> list[tuple]:
    """Every box the page draws that words could sit in: its images and its filled shapes."""
    try:
        imgs = [tuple(i["bbox"]) for i in page.get_image_info()]
    except Exception:  # noqa: BLE001 - no images read: the filled shapes alone
        imgs = []
    return imgs + [tuple(f) for f, _c in fills]


def _boxed_words(pic, text_blocks: list[dict], shapes: list[tuple]) -> bool:
    """Every block of words on the picture sits in a box drawn for it — a shape inside the
    picture that hugs the block (at most about three line heights taller and six wider than
    its words, as ai_layout's callout test): the nodes of a diagram, or a callout box. Words
    over a photo (a passage on a backdrop) have no such box of their own."""
    blocks = [t for t in text_blocks if _on_picture(tuple(t["bbox"]), pic)
              and any(s["text"].strip() for ln in t.get("lines", ()) for s in ln["spans"])]
    if not blocks:
        return False
    inner = [s for s in shapes if _inside(s, pic, pad=2.0)]
    held: dict[tuple, list[dict]] = {}
    for t in blocks:
        # the smallest shape round the block (a box holds all the lines of its words)
        s = min((s for s in inner if _inside(tuple(t["bbox"]), s, pad=2.0)), key=_area, default=None)
        if s is None:
            return False
        held.setdefault(s, []).append(t)
    for s, ts in held.items():
        wb = (min(t["bbox"][0] for t in ts), min(t["bbox"][1] for t in ts),
              max(t["bbox"][2] for t in ts), max(t["bbox"][3] for t in ts))
        lh = (wb[3] - wb[1]) / max(1, sum(len(t.get("lines") or ()) for t in ts))
        if s[3] - s[1] > wb[3] - wb[1] + 3 * lh or s[2] - s[0] > wb[2] - wb[0] + 6 * lh:
            return False
    return True


PAIR_OVERLAP = 0.6      # the two share most of the smaller one's height: one row
PAIR_GAP = 0.5          # at most half the label's height apart (or touching): set right beside it
PAIR_LABEL_LINES = 3    # a label is short: a few lines of a few words
PAIR_LABEL_WORDS = 8
PAIR_LABEL_MARGIN = 4   # the label's box hugs its words: at most this many line heights more than they take


def _label_pairs(boxes: list, text_blocks: list[dict]) -> list[tuple]:
    """[(picture, label, their union box)]: a picture with no words on it and, set right beside it
    on its right on the same row, a picture holding only a short label (a ranking pill beside a
    brand's logo). Both stand on their own (each overlaps no other picture but the other: an arrow
    on a pyramid's tier is part of the tier) and nothing lies between them. A picture taller than
    one and a half labels is no logo of a label (a photo beside a caption box)."""
    def words_on(b) -> list[dict]:
        return [t for t in text_blocks if _on_picture(tuple(t["bbox"]), tuple(b))]

    def short(ts: list[dict], b) -> bool:
        lines = [ln for t in ts for ln in t.get("lines", ())]
        if not lines or len(lines) > PAIR_LABEL_LINES or any(len(_line_text(ln).split()) > PAIR_LABEL_WORDS for ln in lines):
            return False
        # a box drawn round its label, not a photo with a few words set on it
        lh = max(ln["bbox"][3] - ln["bbox"][1] for ln in lines)
        return b[3] - b[1] <= (len(lines) + PAIR_LABEL_MARGIN) * lh

    def alone(k: int, other: int) -> bool:
        return not any(m not in (k, other) and _overlap(boxes[k], boxes[m]) > 0 for m in range(len(boxes)))

    on = [words_on(b) for b in boxes]
    out, used = [], set()
    for j, lb in enumerate(boxes):
        if not short(on[j], lb):
            continue
        lh = lb[3] - lb[1]
        best = None
        for i, lg in enumerate(boxes):
            if i == j or i in used or on[i] or not alone(i, j) or not alone(j, i):
                continue
            lo = min(lg[3] - lg[1], lh)
            gap = lb[0] - lg[2]
            if lg[3] - lg[1] > 1.5 * lh or min(lg[3], lb[3]) - max(lg[1], lb[1]) < PAIR_OVERLAP * lo \
                    or not -0.25 * lo <= gap <= PAIR_GAP * lh or lg[0] >= lb[0]:
                continue
            lane = (min(lg[2], lb[0]), max(lg[1], lb[1]), max(lg[2], lb[0]), min(lg[3], lb[3]))
            if gap > 0 and any(_overlap(lane, tuple(t["bbox"])) > 0 for t in text_blocks):
                continue
            if best is None or gap < lb[0] - boxes[best][2]:
                best = i
        if best is not None:
            used |= {best, j}
            lg = boxes[best]
            out.append((tuple(lg), tuple(lb), (min(lg[0], lb[0]), min(lg[1], lb[1]), max(lg[2], lb[2]), max(lg[3], lb[3]))))
    return out


def _own_title(pic, text_blocks: list[dict], pictures: list, lines: int = 1) -> bool:
    """A line of words set directly over this picture, within its width and on no picture —
    the picture's own title ("INR at record lows" over its chart). With `lines`, a title set
    over that many lines or fewer ("Digital" / "capabilities" over its wheel), measured by its
    lines' height."""
    for t in text_blocks:
        tb = t["bbox"]
        n = len(t.get("lines") or [])
        if not 1 <= n <= lines or any(_inside(tb, p) for p in pictures):
            continue
        h = (tb[3] - tb[1]) / n
        if pic[1] - 1.6 * h <= tb[3] <= pic[1] + 0.5 * h and pic[0] - 2 <= tb[0] and tb[2] <= pic[2] + 0.2 * (pic[2] - pic[0]) \
                and pic[0] <= (tb[0] + tb[2]) / 2 <= pic[2]:
            return True
    return False


def _caption_set(pic, text_blocks: list[dict], pictures: list, fills: list[tuple],
                 photos: list[tuple] = ()) -> frozenset:
    """The text blocks set directly under this picture as a caption (each of one to three lines,
    not set on a photo of its own), as their indices: the nearest tier of blocks whose top — or
    the top of the label bar it sits on — lies under the picture's bottom by at most a line and a
    half plus half the picture's height (a short pack in a row of taller ones sits further above
    the row's captions), that run under at least 30% of the narrower of the two, with no other
    picture between them. Pictures over the same caption (packs of one product) share a set;
    pictures over different captions are different items."""
    found = []
    for i, t in enumerate(text_blocks):
        lines = [ln for ln in t.get("lines", ()) if _line_text(ln).strip()]
        if not lines or len(lines) > 3:
            continue
        if any(_on_picture(tuple(t["bbox"]), ph) for ph in photos):
            continue                       # words set on a photo (a tile's name) are that photo's
        lb = lines[0]["bbox"]
        lh = lb[3] - lb[1]
        bar = _panel_for(tuple(t["bbox"]), fills)
        top = min(lb[1], bar[0][1]) if bar else lb[1]
        if bar and _across_foot(pic, bar[0], [tuple(o["bbox"]) for o in text_blocks if o is not t]):
            top = pic[3]                   # a label bar drawn across the picture's foot: right under it
        tb = t["bbox"]
        across = min(tb[2], pic[2]) - max(tb[0], pic[0])
        if not -0.5 * lh <= top - pic[3] <= 1.5 * lh + 0.5 * (pic[3] - pic[1]) \
                or across < 0.3 * min(pic[2] - pic[0], tb[2] - tb[0]):
            continue
        if any(tuple(o) != tuple(pic) and o[1] >= pic[3] - 2 and o[3] <= top + 1 and o[0] < tb[2] and tb[0] < o[2]
               for o in pictures):
            continue                       # another picture between them
        found.append((top, lh, i))
    if not found:
        return frozenset()
    first = min(f[0] for f in found)
    return frozenset(i for top, lh, i in found if top <= first + 0.5 * lh)


def _title_bars(fills: list[tuple], text_blocks: list[dict], pictures: list, W: float) -> list[tuple]:
    """Filled bars with words on them (a text block's middle inside), short of the page's width,
    standing on a picture (its top within a few points of the bar's foot): the titles of the
    pictures under them (_merge_rows `heads`)."""
    out = []
    for f, _c in fills:
        if f[2] - f[0] >= BAND_MIN_WIDTH * W:
            continue
        if not any(f[0] <= (t["bbox"][0] + t["bbox"][2]) / 2 <= f[2] and f[1] <= (t["bbox"][1] + t["bbox"][3]) / 2 <= f[3]
                   for t in text_blocks):
            continue
        if any(-3 <= p[1] - f[3] <= 3 and min(p[2], f[2]) - max(p[0], f[0]) > 0 for p in pictures):
            out.append(tuple(f))
    return out


def _shared_captions(pictures: list, caps: list[frozenset], text_blocks: list[dict]) -> list[frozenset]:
    """One product shot in two images set edge to edge (turmeric and chillies beside a heap of
    pepper) over one caption: a picture with no caption of its own, touching a captioned picture
    on its row (sharing most of the shorter one's height, at most SEAM points apart), takes that
    caption too when the caption is centred on the two together rather than on the captioned one
    alone, and reaches under it. Then the two are read as one picture (_merge_rows)."""
    out = list(caps)
    for i, a in enumerate(pictures):
        if caps[i]:
            continue
        for j, b in enumerate(pictures):
            if j == i or not caps[j]:
                continue
            lo = min(a[3] - a[1], b[3] - b[1])
            if lo <= 0 or min(a[3], b[3]) - max(a[1], b[1]) < 0.6 * lo or max(a[0], b[0]) - min(a[2], b[2]) > SEAM:
                continue
            boxes = [text_blocks[k]["bbox"] for k in caps[j]]
            cap = (min(x[0] for x in boxes), min(x[1] for x in boxes), max(x[2] for x in boxes), max(x[3] for x in boxes))
            cx = (cap[0] + cap[2]) / 2
            union = (min(a[0], b[0]) + max(a[2], b[2])) / 2
            if abs(cx - union) < abs(cx - (b[0] + b[2]) / 2) and min(cap[2], a[2]) - max(cap[0], a[0]) > 0:
                out[i] = caps[j]
                break
    return out


def _slices(boxes: list, named: set | frozenset = frozenset(), frames: list = ()) -> list:
    """One image cut into slices stacked edge to edge — the same left and right edges (within
    SEAM points), no gap between them, overlapping by at most a quarter of the shorter — is one
    picture: its slices are never items of their own (a pack drawn as a top and a bottom half).
    Two photos that each have words of the page set on them (`named`: a hotel's name on each, in
    a grid of named photos) and run over each other's edge (by more than SEAM: a cut image's
    slices meet at the seam) are two framed photos laid one by one, each with its own name. Nor
    are two pictures each standing in a border of its own (`frames`, _own_frames): two panels
    stacked, not two halves of one picture."""
    out = [list(b) for b in boxes]
    changed = True
    while changed:
        changed = False
        for i in range(len(out)):
            for j in range(len(out)):
                a, b = out[i], out[j]
                if i != j and abs(a[0] - b[0]) <= SEAM and abs(a[2] - b[2]) <= SEAM \
                        and -0.25 * min(a[3] - a[1], b[3] - b[1]) <= b[1] - a[3] <= SEAM and a[1] < b[1] \
                        and not (tuple(a) in named and tuple(b) in named and b[1] - a[3] < -SEAM) \
                        and not _own_frames(a, b, frames):
                    out[i] = [min(a[0], b[0]), a[1], max(a[2], b[2]), max(a[3], b[3])]
                    out.pop(j)
                    changed = True
                    break
            if changed:
                break
    return [tuple(b) for b in out]


def drawn_frames(page: pymupdf.Page) -> list[tuple]:
    """The outlines the page draws round a group (a panel's border: a stroked rectangle or rounded
    rectangle, a closed path, at least PANEL_MIN_SHARE of the page and short of PANEL_MAX_SHARE).
    Lines and open strokes (a chart's line, an arrow) are no frame.
    (Paths are read one at a time through a callback, never page.get_drawings: a page of vector
    artwork can hold tens of thousands of paths — see extraction.pdf.vector_paths.)"""
    W, H = page.rect.width, page.rect.height
    lo, hi = PANEL_MIN_SHARE * W * H, PANEL_MAX_SHARE * W * H
    out: list[tuple] = []

    def take(d: dict) -> None:
        x0, y0, x1, y1 = d["rect"]
        items = d.get("items") or []
        if d.get("type") not in ("s", "fs") or not items or not lo <= (x1 - x0) * (y1 - y0) < hi:
            return
        kinds = {it[0] for it in items}
        if kinds <= {"re", "qu"}:
            out.append((x0, y0, x1, y1))
            return
        if not kinds <= {"l", "c"}:
            return
        first, last = items[0][1], items[-1][-1]
        if d.get("closePath") or abs(first[0] - last[0]) + abs(first[1] - last[1]) <= 2:
            out.append((x0, y0, x1, y1))
    try:
        page.get_cdrawings(callback=take)
    except Exception:  # noqa: BLE001 - no frames found is a safe answer
        return []
    return out


def _own_frames(a, b, frames) -> bool:
    """Two pictures each standing in a border of its own: one of the page's drawn frames holds a
    (its middle and most of it) and leaves b outside it, and another holds b and leaves a outside.
    (A picture held by no frame — a reflection under a framed photo — is in no border of its own.)"""
    def holds(f, x) -> bool:
        cx, cy = (x[0] + x[2]) / 2, (x[1] + x[3]) / 2
        return f[0] <= cx <= f[2] and f[1] <= cy <= f[3] and _overlap(x, f) >= 0.5 * _area(x)

    def out(f, x) -> bool:
        return _overlap(x, f) <= 0.1 * _area(x)
    return any(holds(f, a) and out(f, b) for f in frames or ()) and any(holds(f, b) and out(f, a) for f in frames or ())


CHART_OVERHANG = 0.03   # an image of a chart's bars may run past the box read round the chart by this share of its longer side


def _on_chart(p, g) -> bool:
    """Picture `p` lies on the drawn chart `g`, running a little past the box read round the chart
    (by CHART_OVERHANG of its longer side at most: an image of the chart's own bars, a few points
    wider than the bars and words read as the chart) without lying inside it."""
    pad = max(2.0, CHART_OVERHANG * max(g[2] - g[0], g[3] - g[1]))
    return not _inside(p, g, pad=2.0) and _inside(p, g, pad=pad)


def _framed_apart(a, b, frames: list | None) -> bool:
    """Two pictures in different drawn frames: one frame holds one of them (its middle and most
    of it: a photo's reflection may run on below the border) and the other lies outside it
    (nearly all of it). A picture lying across a frame's edge is neither in nor out: it parts
    nothing."""
    def holds(f, x) -> bool:
        cx, cy = (x[0] + x[2]) / 2, (x[1] + x[3]) / 2
        return f[0] <= cx <= f[2] and f[1] <= cy <= f[3] and _overlap(x, f) >= 0.5 * _area(x)

    def out(f, x) -> bool:
        return _overlap(x, f) <= 0.1 * _area(x)
    return any((holds(f, a) and out(f, b)) or (holds(f, b) and out(f, a)) for f in frames or ())


PICTURE_TITLE_LINES = 2  # a picture's own title may be set over two lines (a narrow column's name)
PRESSED_GAP = 6.0        # points: a small mark this close to a picture is pressed up against it


def _merge_rows(boxes: list[tuple], titled: list[bool] | None = None,
                captions: list[frozenset] | None = None, frames: list | None = None,
                bars: set | None = None, items: set | None = None, heads: list | tuple = ()) -> list[tuple]:
    """Join pictures that sit in one horizontal row — similar height, same vertical band, a
    small gap between them — into a single strip, the way a row of product packs reads as one
    image in the PDF. Conservative: only near-equal-height neighbours that nearly touch. Two
    pictures that each carry their own title (`titled`, _own_title) are separate figures — a
    map and a chart side by side — and are never joined; nor are two pictures over different
    captions of their own (`captions`, _caption_set): each is an item of a gallery; nor are two
    pictures in different drawn frames (`frames`, drawn_frames): a strip never crosses a panel's
    border. `bars`: pictures with words set on them (a heading bar drawn as an image). `items`:
    photos with words of the page set on them (a hotel's name on its photo); two such photos are
    two items of a gallery, each with its own name, never one strip (a strip of packs carries no
    words of the page on each pack). `heads`: title bars (filled shapes with words on them)
    standing on the pictures under them: pictures standing under different bars, or one under a
    bar and one not, are different groups ("ITC Hotels" over its two photos beside "ITC
    Infotech" over its own)."""
    def head_of(b) -> int | None:
        cx = (b[0] + b[2]) / 2
        return next((k for k, h in enumerate(heads) if h[0] - 2 <= cx <= h[2] + 2 and -3 <= b[1] - h[3] <= 3), None)
    rows = [list(b) for b in boxes]
    named = list(titled) if titled else [False] * len(rows)
    caps = list(captions) if captions else [frozenset()] * len(rows)
    worded = [tuple(b) in (items or ()) for b in rows]
    changed = True
    while changed:
        changed = False
        for i in range(len(rows)):
            for j in range(i + 1, len(rows)):
                a, b = rows[i], rows[j]
                if named[i] and named[j]:
                    continue
                # (nor a picture under its own title and one beside it clear of it — the next
                # column's logo, more than a pressed-up mark's gap away: "LEED Zero" beside the
                # wheel titled "Digital capabilities" is one of the credentials titled further left)
                if named[i] != named[j] and max(a[0], b[0]) - min(a[2], b[2]) > PRESSED_GAP:
                    continue
                if (caps[i] or caps[j]) and caps[i] != caps[j]:
                    continue                    # (a captioned picture joins only one over the same caption)
                if _framed_apart(a, b, frames) or (worded[i] and worded[j]):
                    continue
                if heads and head_of(a) != head_of(b):
                    continue
                ha, hb = a[3] - a[1], b[3] - b[1]
                lo, hi = min(ha, hb), max(ha, hb)
                if lo <= 0 or min(a[3], b[3]) - max(a[1], b[1]) < 0.6 * lo:   # not the same vertical band
                    continue
                gap = max(a[0], b[0]) - min(a[2], b[2])             # horizontal gap (negative = overlap)
                # A row of similar-height packs with a small gap, OR a small logo pressed right up
                # against a larger image on the same band (a trailing brand mark on a logo wall).
                u = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                # never into a strip that would cut through another picture (a tall photo beside a
                # shorter one reaching into the next row); one it holds whole joins it next — as does
                # a pack over the same caption it overlaps (packs of one product set overlapping), and
                # a strip grazing the edge of a bar with words on it (less than a quarter of it deep:
                # a pack's clear margin under a heading bar) cuts nothing
                def cuts(k) -> bool:
                    o = rows[k]
                    if _overlap(u, o) >= 0.98 * _area(o):
                        # held whole: it joins the strip next — unless it can't (a figure with its
                        # own title or caption beside the pair): then the strip would lie over it
                        cu = caps[i] | caps[j]
                        return (named[k] and (named[i] or named[j])) or bool((caps[k] or cu) and caps[k] != cu)
                    if _overlap(u, o) <= 0.02 * _area(o):
                        return False
                    if caps[k] and caps[k] == (caps[i] or caps[j]):
                        return False
                    if tuple(o) not in (bars or ()):
                        return True
                    dx = min(u[2], o[2]) - max(u[0], o[0])
                    dy = min(u[3], o[3]) - max(u[1], o[1])
                    return dx >= 0.25 * (o[2] - o[0]) and dy >= 0.25 * (o[3] - o[1])
                if any(k not in (i, j) and cuts(k) for k in range(len(rows))):
                    continue
                if (lo / hi >= 0.45 and gap <= 0.35 * lo) or gap <= PRESSED_GAP:
                    rows[i] = u
                    rows.pop(j)
                    nj = named.pop(j)
                    named[i] = named[i] or nj
                    cj = caps.pop(j)
                    caps[i] = caps[i] | cj
                    wj = worded.pop(j)
                    worded[i] = worded[i] or wj
                    changed = True
                    break
            if changed:
                break
    return [tuple(b) for b in rows]


COLLAGE_MIN = 3        # a collage is many photos: three or more set together
COLLAGE_GAP = 0.25     # two photos this close (a share of the smaller one's shorter side) are packed together


def _collages(pictures: list[tuple], texts: list[tuple], keep_apart: set, frames: list | None = None,
              titled: set = frozenset()) -> list[tuple]:
    """Photos packed edge to edge, or nearly so (a gap under COLLAGE_GAP of the smaller one's
    shorter side), with no words anywhere among them — a page of product shots — are ONE
    picture: the whole region, as the PDF shows it. Cut into its photos, the web page reflows
    them into columns that reorder them, and an edge pulled back from a neighbouring photo
    cuts through a photo. COLLAGE_MIN photos or more; a picture in `keep_apart` (a figure with
    its own title, a chart, a photo behind text) never joins one, and a region that would hold
    any text, or reach into a picture kept apart, stays as it is. A photo under its own title
    (`titled`) may join one — at most one such photo: the title is the collage's."""
    boxes = [tuple(p) for p in pictures]
    free = [k for k, b in enumerate(boxes) if b not in keep_apart]

    def side(b) -> float:
        return min(b[2] - b[0], b[3] - b[1])

    def near(a, b) -> bool:
        gap = max(max(a[0], b[0]) - min(a[2], b[2]), max(a[1], b[1]) - min(a[3], b[3]), 0.0)
        return gap <= COLLAGE_GAP * min(side(a), side(b))
    group = {k: k for k in free}

    def root(k: int) -> int:
        while group[k] != k:
            k = group[k]
        return k
    for i in free:
        for j in free:
            if i < j and near(boxes[i], boxes[j]):
                group[root(j)] = root(i)
    sets: dict[int, set[int]] = {}
    for k in free:
        sets.setdefault(root(k), set()).add(k)
    out = list(boxes)
    gone: set[int] = set()
    for members in sets.values():
        if len(members) < COLLAGE_MIN:
            continue
        while True:                    # a photo lying in the region's gaps is one of its photos
            u = (min(boxes[k][0] for k in members), min(boxes[k][1] for k in members),
                 max(boxes[k][2] for k in members), max(boxes[k][3] for k in members))
            more = {k for k in free if k not in members and _overlap(u, boxes[k]) > 0.02 * _area(boxes[k])}
            if not more:
                break
            members |= more
        # (a title over the region whose foot reaches a little into it — the first shot's placement
        # starting above its title's baseline — lies over it, not among its photos)
        if any(_overlap(t, u) > 0.25 * _area(t) for t in texts if _area(t) > 0
               and not (t[1] < u[1] and t[3] - u[1] <= 0.5 * (t[3] - t[1]))):
            continue
        # (one title per collage: photos under two titles are two groups — `titled`, photos with their own)
        if sum(1 for k in members if boxes[k] in titled) > 1:
            continue
        # photos each with its own caption set right under it are a gallery of items, not a
        # collage (a caption: a line starting within a line's height under one of the photos,
        # centred on it, and on no picture — or, under two photos of it or more, within two of
        # its heights, as far as _captions_under reaches: a line that far under one photo only
        # is the whole region's caption)
        # (a line heading the photos under it, like the line heading this region — "Personal Care"
        # under the foods' photos and over its own, set as "Branded Packaged Foods" is over the
        # foods — is the next group's heading, no caption of these)
        def heads_next(t) -> bool:
            th = t[3] - t[1]
            under = any(k not in members and 0 <= boxes[k][1] - t[3] <= 1.5 * th
                        and boxes[k][0] <= (t[0] + t[2]) / 2 <= boxes[k][2] for k in range(len(boxes)))
            return under and any(o != t and abs((o[3] - o[1]) - th) <= 0.2 * th and -0.5 * th <= u[1] - o[3] <= 1.5 * th
                                 and u[0] <= (o[0] + o[2]) / 2 <= u[2] for o in texts)

        # (a line set under two photos of the region or more, reaching across half of each — the
        # packs of a strip over the one line naming them all — is the whole region's caption)
        def spans(t) -> bool:
            return sum(1 for k in members if -1 <= t[1] - boxes[k][3] <= 2 * (t[3] - t[1])
                       and min(t[2], boxes[k][2]) - max(t[0], boxes[k][0]) >= 0.5 * (boxes[k][2] - boxes[k][0])) >= 2

        def captioned(reach: float) -> set[int]:
            return {k for t in texts if not any(_on_picture(t, p) for p in boxes) and not heads_next(t) and not spans(t)
                    for k in members if -1 <= t[1] - boxes[k][3] <= reach * (t[3] - t[1])
                    and boxes[k][0] <= (t[0] + t[2]) / 2 <= boxes[k][2]}
        if captioned(1) or len(captioned(2)) >= 2:
            continue
        if any(b in keep_apart and _overlap(u, b) > 0.02 * _area(b) for b in boxes):
            continue
        # (photos in different drawn frames — a panel's border between them — are no one collage)
        if any(_framed_apart(boxes[i], boxes[j], frames) for i in members for j in members if i < j):
            continue
        first = min(members)
        out[first] = u
        gone |= members - {first}
    return [b for k, b in enumerate(out) if k not in gone]


BAND_MIN_WIDTH = 0.9          # a band runs (nearly) the page's full width
BAND_MAX_HEIGHT = 0.5         # and is a strip, at most half the page high (not the page's backdrop)


def _band_boxes(fills: list[tuple], W: float, H: float, pictures: list[tuple]) -> list[tuple]:
    """The full-width strips drawn on the page, top to bottom, that each hold a picture lying
    wholly inside them — a strip taller than what it holds, however thin (strips that overlap are
    one). A bar with no picture in it (a title bar, a footer) is no strip of items."""
    def holds(f: tuple) -> bool:
        return any(f[1] - 2 <= p[1] and p[3] <= f[3] + 2 and min(f[2], p[2]) - max(f[0], p[0]) > 0 for p in pictures)
    cand = sorted((f for f, _c in fills if (f[2] - f[0]) >= BAND_MIN_WIDTH * W
                   and 0 < (f[3] - f[1]) <= BAND_MAX_HEIGHT * H and holds(f)), key=lambda f: f[1])
    bands: list[tuple] = []
    for f in cand:
        if bands and min(bands[-1][3], f[3]) - max(bands[-1][1], f[1]) > 0.5 * min(bands[-1][3] - bands[-1][1], f[3] - f[1]):
            continue                                   # the same strip drawn twice
        bands.append(f)
    return bands


def _mark_bands(els: list[Element], fills: list[tuple], W: float, H: float) -> None:
    """Full-width strips stacked one under another, each holding its own row of pictures and
    words ("Fortifying the Core" with its four launches, then "Addressing Adjacencies" with its
    four, …): each element is tagged meta["band"] = (band number, from the top), so the web page
    keeps every band's items together, band after band (web_layout.band_groups). Two strips or
    more, each holding a picture; strips that overlap are one."""
    bands = _band_boxes(fills, W, H, [e.bbox for e in els if e.kind == "picture"])

    def band_of(e: Element) -> int | None:
        cy = (e.bbox[1] + e.bbox[3]) / 2
        return next((k for k, b in enumerate(bands) if b[1] - 1 <= cy <= b[3] + 1), None)
    members: dict[int, list[Element]] = {}
    for e in els:
        k = band_of(e)
        # (a page number or stray marks on the strip — no letters — or text on a bar of its own,
        # the footer's, is no item of it)
        if k is not None and (e.kind == "picture" or (any(ch.isalpha() for ch in e.text) and not e.meta.get("bg"))):
            members.setdefault(k, []).append(e)
    good = [k for k, ms in members.items() if any(m.kind == "picture" for m in ms)]
    if len(good) < 2:
        return
    for k in good:
        for e in members[k]:
            e.meta["band"] = k


TITLE_MAX_WORDS = 12     # a title (over a picture, heading a box) is a phrase: two lines of more words are a sentence
BAR_MAX_LUM = 0.92       # a chart's bar is drawn in a colour or a grey, not in white (1.0) or the palest tints
BAR_MIN_AREA = 30.0      # pt²: a bar is more than a speck, about a 5.5pt square (twice MIN_VISIBLE_PT a side)
TILE_MIN_DARK = 0.85     # a tile's fill is a colour (luminance under this), not a white or a pale tint
TILE_SIZE_MATCH = 0.2    # tiles of one set are this alike in width and height, and start this close in height


def _mark_icon_items(els: list[Element], icons: set) -> list[Element]:
    """Each icon of an icon grid (_icon_grid) heads its own item: the icon and the text set right
    of it or right under it (as _icon_grid finds it beside its icon) are one card, tagged as a
    tile's are (meta["tile"]: the text's first block its title, the rest its body, the icon its
    picture; no colour of its own), so the web page shows icon and words together, item by item
    (web_layout.tile_cards), never the icons as specks dropped or a strip of their own. Only free
    items: words set in a panel of their own belong to that panel's card. Returns the icons left
    with no item."""
    if not icons:
        return []
    k = max((e.meta["tile"][0] for e in els if e.meta.get("tile")), default=0)
    texts = [e for e in els if e.kind == "text" and not e.meta.get("furniture") and not e.meta.get("tile")
             and not e.meta.get("panel_box")]
    lone = []
    for e in sorted((e for e in els if e.kind == "picture" and any(_inside(e.bbox, ic, pad=2.0) for ic in icons)),
                    key=lambda e: (e.bbox[1], e.bbox[0])):
        b = e.bbox
        w, h = b[2] - b[0], b[3] - b[1]
        mine = sorted((t for t in texts if (b[2] - 2 <= t.bbox[0] <= b[2] + w
                                             and min(b[3], t.bbox[3]) - max(b[1], t.bbox[1]) >= 0.3 * min(h, t.bbox[3] - t.bbox[1]))
                       or (b[3] - 2 <= t.bbox[1] <= b[3] + h
                           and min(b[2], t.bbox[2]) - max(b[0], t.bbox[0]) >= 0.3 * min(w, t.bbox[2] - t.bbox[0]))),
                      key=lambda t: (t.bbox[1], t.bbox[0]))
        if not mine:
            lone.append(e)
            continue
        k += 1
        e.meta["tile"] = (k, None, "picture")
        for j, t in enumerate(mine):
            t.meta["tile"] = (k, None, "title" if j == 0 else "body")
            texts.remove(t)
    return lone


def _mark_tiles(els: list[Element], fills: list[tuple]) -> None:
    """Coloured tiles set side by side, each with its own title (and maybe an icon) on a fill of
    its own colour, and its explanation right under it ("Calibrated Response" over "Minimise
    disproportionate loss …", four across). A tile is a coloured fill that holds exactly one
    line of title text, has at least one more fill like it (same size, same height on the page,
    each holding a title) and text under it within its width. Each tile's title, explanation and
    icon are tagged meta["tile"] = (tile number, its fill colour, role), so the web page shows
    each as one text card with the PDF's colour as its accent (web_layout.tile_cards). A tile's
    name set under its icon, read as the icon's caption, is still its one title (carried by the
    icon, shown under it); every picture in the tile's column, from its fill down to where its
    explanation may reach, is the tile's too (a pillar's photo over its points)."""
    texts = [e for e in els if e.kind == "text"]
    pics = [e for e in els if e.kind == "picture"]
    heads = []
    for k, (f, colour) in enumerate(fills):
        if _lum(colour) >= TILE_MIN_DARK:
            continue
        # a column drawn as one coloured fill with its body panel laid over its lower part (a
        # pillar: its name on the colour, its points on the panel): the part above the panel is
        # the tile, the panel its explanation under it (a panel drawn after it: laid over it)
        for g in dict.fromkeys((_over_panel(f, fills[k + 1:]), f)):
            on = [e for e in texts if _inside(e.bbox, g, pad=1.0)] or \
                [c for p in pics if _inside(p.bbox, g, pad=2.0) for c in p.meta.get("caption") or () if _inside(c.bbox, g, pad=1.0)]
            # a box, not a label bar: clearly taller than its one line of title (a pillar's name is
            # a phrase, which may take a line more on the narrow column)
            if len(on) == 1 and (g[3] - g[1]) >= 1.6 * (on[0].bbox[3] - on[0].bbox[1]) \
                    and (on[0].lines <= 3 or (g != f and len(on[0].text.split()) <= TITLE_MAX_WORDS)):
                heads.append((g, colour, on[0]))
                break
    sets = []
    for h in heads:
        f = h[0]
        mates = [g for g in heads if abs((g[0][2] - g[0][0]) - (f[2] - f[0])) <= TILE_SIZE_MATCH * (f[2] - f[0])
                 and abs((g[0][3] - g[0][1]) - (f[3] - f[1])) <= TILE_SIZE_MATCH * (f[3] - f[1])
                 and abs(g[0][1] - f[1]) <= TILE_SIZE_MATCH * (f[3] - f[1])]
        if len(mates) >= 2 and not any(any(m[2] is x[2] for x in st) for st in sets for m in mates):
            sets.append(sorted(mates, key=lambda m: m[0][0]))
    k = 0
    for st in sets:
        boxes = [m[0] for m in st]
        for f, colour, title in st:
            reach = _tile_reach(f, fills)
            below = [e for e in texts if e is not title and f[0] - 2 <= (e.bbox[0] + e.bbox[2]) / 2 <= f[2] + 2
                     and f[3] - 2 <= e.bbox[1] <= reach
                     and not any(_inside(e.bbox, g, pad=1.0) for g in boxes)]
            if not below:
                continue
            k += 1
            if any(title is e for e in texts):          # (a caption stays with its icon)
                title.meta["tile"] = (k, colour, "title")
            for e in below:
                e.meta["tile"] = (k, colour, "body")
            for e in pics:
                # (in the column: its middle under the fill, down to the reach — a photo whose frame
                # starts a hair above the panel's edge is still the panel's)
                if _inside(e.bbox, f, pad=2.0) or (f[0] - 2 <= (e.bbox[0] + e.bbox[2]) / 2 <= f[2] + 2
                                                   and f[3] <= (e.bbox[1] + e.bbox[3]) / 2 <= reach
                                                   and not any(_inside(e.bbox, g, pad=1.0) for g in boxes)):
                    e.meta["tile"] = (k, colour, "picture")


def _over_panel(f: tuple, fills: list[tuple]) -> tuple:
    """The part of fill `f` above a panel laid over its lower part: another fill (of `fills`, those
    drawn after it) with the same sides (each within SEAM_SHARE of `f`'s width: one column), its
    top inside `f` and its foot at `f`'s foot or past it. `f` itself when no fill is laid on it so."""
    w = f[2] - f[0]
    tops = [g[1] for g, _c in fills if g != f and abs(g[0] - f[0]) <= SEAM_SHARE * w and abs(g[2] - f[2]) <= SEAM_SHARE * w
            and f[1] + 2 < g[1] < f[3] - 2 and g[3] >= f[3] - 2]
    return (f[0], f[1], f[2], min(tops)) if tops else f


def _tile_reach(f: tuple, fills: list[tuple]) -> float:
    """How far down a tile's explanation may start: to the bottom of the card the tile heads (a
    fill as wide as the tile, holding it and running on below it), else to the next fill below it in its
    column, and never further below the tile than the tile is high."""
    cards = [g[3] for g, _c in fills if g[0] <= f[0] + 2 and g[2] >= f[2] - 2 and g[1] <= f[1] + 2 and g[3] > f[3] + 2
             and (g[2] - g[0]) - (f[2] - f[0]) <= TILE_SIZE_MATCH * (f[2] - f[0])]      # its own column, not the page
    if cards:
        return min(cards)
    nxt = [g[1] for g, _c in fills if g[1] >= f[3] - 1 and g[0] < f[2] and g[2] > f[0] and g != f]
    return min([f[3] + (f[3] - f[1]), *nxt])


def _turned_label(blk: dict, text: str, across_up: list[int]) -> bool:
    """A block of lines all set running up or down a page that reads across, holding words and
    no number: the same text the extractor takes as a turned label (pdf.text_layer_words)."""
    lines = blk.get("lines") or []
    return bool(lines) and all(abs(ln["dir"][1]) > 0.1 and abs(ln["dir"][0]) < 0.1 for ln in lines) \
        and across_up[1] < across_up[0] and not _DIGIT.search(text) and any(c.isalpha() for c in text)


# An icon grid: at least this many small pictures of about one size (each side within ICON_SIZE_SPREAD
# of their median), each drawn in one ink on its ground (_one_ink) and set right beside a text block of its
# own. Three is the smallest repeat that makes a grid (two could be a pair of logos).
ICON_GRID_MIN = 3
ICON_SIZE_SPREAD = 1.5
# a picture covering more of the page than this is never an icon (a photo, a chart)
ICON_MAX_SHARE = 0.03
# One ink: every pixel of the picture, as shown on the page, lies on the line from its ground
# colour to its ink colour (a line drawing's anti-aliased edges are mixes of the two). A pixel may
# stray INK_TOLERANCE of the colour range from that line (JPEG noise, a faint shadow); a picture
# with more than INK_STRAY of its pixels off the line has a second colour (a photo, a logo in colour).
INK_TOLERANCE = 0.1
INK_STRAY = 0.05


FLAT_COLOURS = 4        # a bar or panel drawn without its words: a few colours (its fill, a shading, its edge)
FLAT_SHARE = 0.95       # ...that cover nearly all of it


def flat_image(img) -> bool:
    """A picture (a PIL image, cut from the page's artwork without its words) that is only a
    fill — a bar or panel, plain or shaded — not a photo, a chart or a drawing: its FLAT_COLOURS
    commonest colours (in steps of an eighth of each channel) cover FLAT_SHARE of it."""
    try:
        small = img.convert("RGB")
        small.thumbnail((96, 96))
        raw = small.tobytes()
    except Exception:  # noqa: BLE001 - a picture we can't read is never taken for a bar
        return False
    if not raw:
        return False
    counts: dict[tuple, int] = {}
    for i in range(0, len(raw) - 2, 3):
        k = (raw[i] // 32, raw[i + 1] // 32, raw[i + 2] // 32)
        counts[k] = counts.get(k, 0) + 1
    total = sum(counts.values())
    return sum(sorted(counts.values(), reverse=True)[:FLAT_COLOURS]) >= FLAT_SHARE * total


def _grid_cell_marks(page: pymupdf.Page, icons: set, boxes: list, text_blocks: list[dict],
                     furniture: list = ()) -> set[tuple]:
    """Icons of an icon grid (_icon_grid) drawn in vectors, not placed as images: a mark
    (_vector_marks) with no words on it, in no picture, of the grid's icons' size (ICON_SIZE_SPREAD
    of their middle side), one ink, set in a cell of the grid — level with a row of its icons (their
    heights overlapping by half the smaller) and in line with a column of them (their widths
    overlapping so) — with words of its own just right of it or just under it, as the grid's icons
    have. One such cell drawn in vectors among image icons is that item's icon, never lost."""
    if len(icons) < ICON_GRID_MIN:
        return set()
    sides = sorted(max(c[2] - c[0], c[3] - c[1]) for c in icons)
    mid = sides[len(sides) // 2]
    spans = _word_boxes(text_blocks)
    skip = {tuple(round(v) for v in f) for f in furniture}
    held = [tuple(b) for b in boxes] + [tuple(c) for c in icons]

    def half(a0, a1, b0, b1) -> bool:
        return min(a1, b1) - max(a0, b0) >= 0.5 * min(a1 - a0, b1 - b0)
    out = set()
    for g in _vector_marks(page, skip):
        b = tuple(g[0])
        w, h = b[2] - b[0], b[3] - b[1]
        if w <= 0 or h <= 0 or not mid / ICON_SIZE_SPREAD <= max(w, h) <= mid * ICON_SIZE_SPREAD:
            continue
        if any(b[0] <= (sb[0] + sb[2]) / 2 <= b[2] and b[1] <= (sb[1] + sb[3]) / 2 <= b[3] for sb in spans) \
                or any(_overlap(b, o) > 0 for o in held):
            continue
        if not (any(half(b[1], b[3], c[1], c[3]) for c in icons) and any(half(b[0], b[2], c[0], c[2]) for c in icons)):
            continue
        beside = any(
            (b[2] - 2 <= sb[0] <= b[2] + w and min(b[3], sb[3]) - max(b[1], sb[1]) >= 0.3 * min(h, sb[3] - sb[1]))
            or (b[3] - 2 <= sb[1] <= b[3] + h and min(b[2], sb[2]) - max(b[0], sb[0]) >= 0.3 * min(w, sb[2] - sb[0]))
            for sb in spans)
        if beside and _one_ink(page, b):
            out.add(b)
    return out


def _one_ink(page: pymupdf.Page, b) -> bool | None:
    """Whether a picture is drawn in one ink on its ground, as shown on the page. None when it
    can't be drawn."""
    try:
        r = pymupdf.Rect(b)
        z = 48 / max(1.0, r.width)
        pix = page.get_pixmap(clip=r, matrix=pymupdf.Matrix(z, z), alpha=False)
        n, s = pix.n, pix.samples
        px = [(s[i], s[i + 1], s[i + 2]) for i in range(0, len(s) - n + 1, n)]
    except Exception:  # noqa: BLE001 - a picture we can't draw is never taken for an icon
        return None
    if not px:
        return None
    counts: dict[tuple, int] = {}
    for c in px:
        k = (c[0] // 32, c[1] // 32, c[2] // 32)
        counts[k] = counts.get(k, 0) + 1
    gk = max(counts, key=counts.get)
    ground = [sum(c[j] for c in px if (c[0] // 32, c[1] // 32, c[2] // 32) == gk) / counts[gk] for j in range(3)]
    ink = max(px, key=lambda c: sum((c[j] - ground[j]) ** 2 for j in range(3)))
    d = [ink[j] - ground[j] for j in range(3)]
    dd = sum(x * x for x in d)
    tol2 = (255 * INK_TOLERANCE) ** 2
    if dd < tol2:
        return False                    # a flat patch: nothing drawn on it
    stray = 0
    for c in px:
        t = max(0.0, min(1.0, sum((c[j] - ground[j]) * d[j] for j in range(3)) / dd))
        if sum((c[j] - ground[j] - t * d[j]) ** 2 for j in range(3)) > tol2:
            stray += 1
    return stray <= INK_STRAY * len(px)


ALIKE = 0.1      # boxes of one set (cards from one template): each side within a tenth of the other's
SET_MIN = 3      # a set of cards is three or more in one column or row (two alike boxes may be a pair)


def _same_slot(o, b, o2, b2) -> bool:
    """Picture `o` sits on card `b` where `o2` sits on card `b2`: their middles at the same place
    from each card's top left corner, within ALIKE of the card's width and height."""
    return abs(((o[0] + o[2]) / 2 - b[0]) - ((o2[0] + o2[2]) / 2 - b2[0])) <= ALIKE * (b[2] - b[0]) \
        and abs(((o[1] + o[3]) / 2 - b[1]) - ((o2[1] + o2[3]) / 2 - b2[1])) <= ALIKE * (b[3] - b[1])


def _alike(a, b) -> bool:
    """Two boxes of one set: the same size (width and height each within ALIKE of the larger) and
    set in one column (left edges within ALIKE of the width) or one row (tops within ALIKE of the
    height), apart from each other."""
    wa, ha, wb, hb = a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1]
    if min(wa, ha, wb, hb) <= 0 or abs(wa - wb) > ALIKE * max(wa, wb) or abs(ha - hb) > ALIKE * max(ha, hb):
        return False
    if _overlap(a, b) > 0.1 * min(_area(a), _area(b)):
        return False
    return abs(a[0] - b[0]) <= ALIKE * max(wa, wb) or abs(a[1] - b[1]) <= ALIKE * max(ha, hb)


def _word_boxes(text_blocks: list[dict]) -> list[tuple]:
    """The box of every word on the page, from its characters (a row of tiles is sometimes set as
    one line or one span of text, the tiles' words apart by wide spaces)."""
    out = []
    for t in text_blocks:
        for ln in t.get("lines", ()):
            for sp in ln["spans"]:
                word: list = []
                for c in list(sp.get("chars", [])) + [{"c": " ", "bbox": None}]:
                    if c["c"].strip():
                        word.append(c["bbox"])
                    elif word:
                        out.append((word[0][0], min(w[1] for w in word), word[-1][2], max(w[3] for w in word)))
                        word = []
    return out


def _icon_grid(page: pymupdf.Page, boxes: list, text_blocks: list[dict]) -> set[tuple]:
    """The pictures of an icon grid on the page (ICON_GRID_MIN or more one-ink pictures of about
    one size with no words set on them, each with text of its own just right of it or just under
    it); empty when
    the page has no such grid. Photos, logos in colour and product packs have more inks."""
    W, H = page.rect.width, page.rect.height
    spans = _word_boxes(text_blocks)
    cand = []
    for b in boxes:
        w, h = b[2] - b[0], b[3] - b[1]
        if w <= 0 or h <= 0 or w * h > ICON_MAX_SHARE * W * H:
            continue
        # an icon carries no words: a box drawn as an image with words set on it (a tile of a
        # diagram) holds text, and stays
        if any(b[0] <= (sb[0] + sb[2]) / 2 <= b[2] and b[1] <= (sb[1] + sb[3]) / 2 <= b[3] for sb in spans):
            continue
        # (judged by the words themselves, _word_boxes)
        beside = any(
            (b[2] - 2 <= sb[0] <= b[2] + w and min(b[3], sb[3]) - max(b[1], sb[1]) >= 0.3 * min(h, sb[3] - sb[1]))
            or (b[3] - 2 <= sb[1] <= b[3] + h and min(b[2], sb[2]) - max(b[0], sb[0]) >= 0.3 * min(w, sb[2] - sb[0]))
            for sb in spans)
        if beside:
            cand.append(tuple(b))
    if len(cand) < ICON_GRID_MIN:
        return set()
    sides = sorted(max(c[2] - c[0], c[3] - c[1]) for c in cand)
    mid = sides[len(sides) // 2]
    alike = [c for c in cand if mid / ICON_SIZE_SPREAD <= max(c[2] - c[0], c[3] - c[1]) <= mid * ICON_SIZE_SPREAD]
    # icons through and through: a grid where some pictures are in colour is a grid of logos or
    # photos (a two-colour wordmark among them is a logo too), and every picture of it stays
    if len(alike) < ICON_GRID_MIN or not all(_one_ink(page, c) for c in alike):
        return set()
    return set(alike)


# A value set over its label: the block's first line or two set at least this much larger than
# every line under it. 15% is the smallest step between two type sizes a reader sees as another
# size (type scales step 1.125-1.25); a block set in one size, or a bigger line lower down, is
# left as it is.
SIZE_STEP = 1.15


def _value_over_label(pieces: list, figures: dict | None = None) -> tuple[list, list, float] | None:
    """(the larger top lines' pieces, the label's pieces under them, their size ratio) for a short
    block whose first one or two lines are set a size step (SIZE_STEP) larger than every line under
    them, and whose lines under them are at most three; else None. A mark set raised or lowered
    into a line (a figure marked "sup" or "sub" in `figures`: "tCO" + "2" + "e") is read on that
    line, as _join reads it, never as a smaller line of its own."""
    def marked(p) -> bool:
        f = (figures or {}).get(p.fid) if p.fid else None
        return bool(f and (f.get("sup") or f.get("sub")))

    rows: list[list] = []
    for p in sorted(pieces, key=lambda p: (round(p.baseline), p.x0)):
        q = rows[-1][0] if rows else None
        if q is not None and abs(q.baseline - p.baseline) < (max(p.size, q.size) if marked(p) or marked(q) else p.size) * 0.5:
            rows[-1].append(p)
        else:
            rows.append([p])
    if len(rows) < 2:
        return None
    sizes = [max(p.size for p in r) for r in rows]
    for k in (1, 2):
        if k < len(rows) and len(rows) - k <= 3 and min(sizes[:k]) >= SIZE_STEP * max(sizes[k:]):
            ratio = min(2.0, min(sizes[:k]) / max(sizes[k:]))
            return [p for r in rows[:k] for p in r], [p for r in rows[k:] for p in r], ratio
    return None


def _join(pieces: list, figures: dict, *, bold: bool = False, color: int | None = None, italic: bool = False,
          body: int | None = None) -> str:
    """Pieces as inline HTML in reading order: lines joined with spaces. Words set apart from the
    block's own type — bold in plain text, italic in upright, another shade ("up 19%" in grey) —
    keep that emphasis, as <strong> and <em>; words in a colour of their own against the
    document's running text (`body`: "19%" in blue, a title line in yellow) are a "pc" span the
    site colours in a readable shade of that colour (site.emphasis_css). A note's reference
    number set raised over a line ("ARR" + "2") is read on that line: the raised piece sits within
    half the line's own type size of its baseline, so the larger size of the two decides."""
    def raised(p) -> bool:
        return bool(p.fid and ((figures.get(p.fid) or {}).get("sup") or (figures.get(p.fid) or {}).get("sub")))

    rows: list[list] = []
    for p in sorted(pieces, key=lambda p: (round(p.baseline), p.x0)):
        q = rows[-1][0] if rows else None
        if q is not None and abs(q.baseline - p.baseline) < (max(p.size, q.size) if raised(p) or raised(q) else p.size) * 0.5:
            rows[-1].append(p)
        else:
            rows.append([p])
    parts = []
    for row in rows:
        row.sort(key=lambda p: p.x0)
        line = ""
        for k, p in enumerate(row):
            gap = p.x0 - row[k - 1].x1 if k else 0
            line += (" " if k and gap > p.size * 0.08 else "") + _emphasis(p, pages_mod._inline(p, figures), bold, color,
                                                                             italic, body)
        parts.append(line)
    out = " ".join(parts).replace("</strong> <strong>", " ").replace("</em> <em>", " ")
    return _join_pc(out)


def _join_pc(html_: str) -> str:
    """Two words in one colour next to each other are one span of it."""
    pat = re.compile(r'(<span class="pc" data-pc="#[0-9a-f]{6}">)((?:(?!</span>).)*)</span> \1')
    while (joined := pat.sub(lambda m_: f"{m_.group(1)}{m_.group(2)} ", html_)) != html_:
        html_ = joined
    return html_


def _emphasis(p, html_: str, bold: bool, color: int | None, italic: bool, body: int | None = None) -> str:
    if p.text.strip() and all(direction_mark(ch) or ch.isspace() for ch in p.text) and p.color not in (0, 0xFFFFFF):
        # ▲ green, ▼ red: as printed, in the theme's readable shade of that colour (site.emphasis_css)
        return f'<span class="dir" data-pc="#{p.color:06x}">{html_}</span>'
    if not any(ch.isalnum() for ch in p.text):
        return html_                                   # a mark or a bracket carries no emphasis
    pc = body is not None and own_colour(p.color, body)
    # bold exactly where the PDF sets the word bold: never for another reason (a colour of its own
    # is shown as that colour, not as bold)
    strong = p.weight >= 600
    if p.italic and not italic:
        html_ = f"<em>{html_}</em>"
    if strong:
        html_ = f"<strong>{html_}</strong>"
    return f'<span class="pc" data-pc="#{p.color:06x}">{html_}</span>' if pc else html_


# ------------------------------------------------------------------ diagrams
# A diagram (a framework, a value chain, a flowchart, a cycle) is drawn as boxes, each holding one
# short label. Its words are the boxes' labels, and a box's label is one thing however many text
# objects the PDF wrote it in; the boxes group by what the drawing shows (a box drawn round
# others, a stage drawn over a column of boxes). Everything here is read from the drawing itself.
NODE_MAX_WORDS = TITLE_MAX_WORDS    # a box's label is a phrase, not a sentence (see TITLE_MAX_WORDS)
NODE_MAX_LINES = 6                  # ...set on a few short lines
NODE_MAX_LUM = 0.97                 # a box shows: a white fill on the white page draws nothing
DIAGRAM_MIN_NODES = 6               # a diagram has many boxes; a few are a page's cards or tiles
# Boxes set side by side may share a border strip (a few % of their area); shapes drawn into each
# other (a cycle's arcs, a Venn's circles) overlap by far more than that.
INTERLOCK_SHARE = 0.15
INTERLOCK_MIN = 3                   # a cycle or a Venn: three shapes or more, chained
NODE_HEAD_GAP = 1.5                 # a name box over a drawing sits within half again its own height of it


NODE_PHOTO_SHARE = 0.25             # a picture this share of a box or more: a tile of photos, not a drawing's box


def _node_boxes(fills: list[tuple], texts: list[tuple[tuple, str]], W: float, pictures: list = (),
                H: float | None = None) -> list[tuple]:
    """The boxes of a drawing that each hold one short label: a filled box that shows (not white),
    holds text (`texts`: (bbox, text) pairs, a text counted where its middle is) of at most
    NODE_MAX_WORDS words on NODE_MAX_LINES lines with no digit (a box with a figure is a stat tile,
    left to the tile rules), holds no other filled box with text in it (a leaf, not a panel round
    boxes), and is no full-width strip (a title bar) nor, given the page's height H, a full-height
    one (a side panel holding the page's title). A box whose pictures cover a quarter of it
    or more (`pictures`: product photos, each name under its own) is a tile of photos with their
    captions, not a labelled box: its names are never joined into one label (an icon in a box
    is far smaller)."""
    def mid_in(b, f) -> bool:
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        return f[0] - 1 <= cx <= f[2] + 1 and f[1] - 1 <= cy <= f[3] + 1
    boxes = sorted({tuple(round(v, 1) for v in f) for f, colour in fills
                    if _lum(colour) <= NODE_MAX_LUM and (f[2] - f[0]) < BAND_MIN_WIDTH * W
                    and (H is None or (f[3] - f[1]) < BAND_MIN_WIDTH * H)})
    holding = {f: [t for t in texts if mid_in(t[0], f)] for f in boxes}
    out = []
    for f in boxes:
        on = holding[f]
        if not on or any(g != f and holding[g] and _inside(g, f, pad=2.0) and _area(g) < _area(f) for g in boxes):
            continue
        if sum(_area(p) for p in pictures if _inside(tuple(p), f, pad=2.0)) >= NODE_PHOTO_SHARE * _area(f):
            continue
        words = sum(len(t.split()) for _b, t in on)
        lines = sum(max(1, t.count("\n") + 1) for _b, t in on)
        if words <= NODE_MAX_WORDS and lines <= NODE_MAX_LINES and not any(_DIGIT.search(t) for _b, t in on):
            out.append(f)
    return out


def _interlocked(nodes: list[tuple], like: list[tuple] = (), segments: list | None = None) -> list[tuple]:
    """Labelled shapes drawn into each other — each overlapping the next by INTERLOCK_SHARE of the
    smaller or more, neither holding the other — chained INTERLOCK_MIN or more: one drawing (a
    cycle of arcs, a Venn), as the union of their boxes. Its labels are its words, laid on it.
    `like`: shapes holding words drawn as large as a node (_like_nodes) but no node themselves (a
    wheel's segment whose words hold a figure, 'in 22 States') — a wheel's segments all the same
    (_rings). A wheel's segments are added to `segments` when given."""
    def locked(a, b) -> bool:
        if _inside(a, b, pad=1.0) or _inside(b, a, pad=1.0):
            return False
        return _overlap(a, b) >= INTERLOCK_SHARE * min(_area(a), _area(b))
    seen: set = set()
    out = []
    for n in nodes:
        if n in seen:
            continue
        chain, todo = [], [n]
        while todo:
            x = todo.pop()
            if x in seen:
                continue
            seen.add(x)
            chain.append(x)
            todo += [y for y in nodes if y not in seen and locked(x, y)]
        # a cycle's shapes are drawn alike (each as wide and as tall as the others, within
        # TILE_SIZE_MATCH) and run round in two directions: a row of overlapping tabs or chevrons,
        # their middles level, is a row of headings, not one drawing
        w0, h0 = max(c[2] - c[0] for c in chain), max(c[3] - c[1] for c in chain)
        alike = all(c[2] - c[0] >= (1 - TILE_SIZE_MATCH) * w0 and c[3] - c[1] >= (1 - TILE_SIZE_MATCH) * h0 for c in chain)
        mids = [(c[1] + c[3]) / 2 for c in chain]
        if len(chain) >= INTERLOCK_MIN and alike and max(mids) - min(mids) > 0.5 * h0:
            out.append((min(c[0] for c in chain), min(c[1] for c in chain), max(c[2] for c in chain), max(c[3] for c in chain)))
    return out + _rings([n for n in [*nodes, *like] if not any(_inside(n, o, pad=1.0) for o in out)], segments)


def _like_nodes(fills: list[tuple], nodes: list[tuple], texts: list[tuple[tuple, str]]) -> list[tuple]:
    """Filled shapes that show (as a node's do: NODE_MAX_LUM) drawn as large as one of the nodes
    (as wide and as tall, within TILE_SIZE_MATCH), holding words (a text with its middle on it), no
    node themselves: a segment of the same drawing whose words were too many or held a figure."""
    def alike(f, n) -> bool:
        return abs((f[2] - f[0]) - (n[2] - n[0])) <= TILE_SIZE_MATCH * (n[2] - n[0]) \
            and abs((f[3] - f[1]) - (n[3] - n[1])) <= TILE_SIZE_MATCH * (n[3] - n[1])
    shown = {tuple(round(v, 1) for v in f) for f, colour in fills if _lum(colour) <= NODE_MAX_LUM}
    return sorted(f for f in shown if f not in nodes and any(alike(f, n) for n in nodes)
                  and any(f[0] <= (b[0] + b[2]) / 2 <= f[2] and f[1] <= (b[1] + b[3]) / 2 <= f[3] for b, _t in texts))


RING_MIN = 4          # a wheel of segments: four or more
RING_SPREAD = 0.35    # each segment's middle about as far from the wheel's middle as the others'
RING_GUTTER = 0.1     # a half wheel's segments stand at most this share of a segment's side apart
HALF_RING_SPREAD = 0.15   # ...each one's middle as far from the hub as the others' within this share: the
                          # wedges' arcs on one circle (a grid's boxes stand at two distances from any point)


def _rings(nodes: list[tuple], segments: list | None = None) -> list[tuple]:
    """Labelled segments of a wheel (a pentagon of five wedges round a hub): shapes whose boxes
    overlap one another (wedges cut from one disc), chained round, RING_MIN or more, each one's
    middle about as far from the middle of them all as the others' (within RING_SPREAD), that
    middle in none of them: one drawing, as the union of their boxes, its labels laid on it. A row
    of tabs, a stack of cards or a grid of boxes is no ring."""
    def touch(a, b) -> bool:
        return _overlap(a, b) > 0 and not _inside(a, b, pad=1.0) and not _inside(b, a, pad=1.0)
    seen: set = set()
    used: set = set()
    out = []
    for n in nodes:
        if n in seen:
            continue
        chain, todo = [], [n]
        while todo:
            x = todo.pop()
            if x in seen:
                continue
            seen.add(x)
            chain.append(x)
            todo += [y for y in nodes if y not in seen and touch(x, y)]
        if len(chain) < RING_MIN:
            continue
        u = (min(c[0] for c in chain), min(c[1] for c in chain), max(c[2] for c in chain), max(c[3] for c in chain))
        cx, cy = (u[0] + u[2]) / 2, (u[1] + u[3]) / 2
        if any(c[0] <= cx <= c[2] and c[1] <= cy <= c[3] for c in chain):
            continue
        d = [(((c[0] + c[2]) / 2 - cx) ** 2 + ((c[1] + c[3]) / 2 - cy) ** 2) ** 0.5 for c in chain]
        mean = sum(d) / len(d)
        if mean <= 0 or any(abs(x - mean) > RING_SPREAD * mean for x in d):
            continue
        # ...and closed: the segments go all the way round (no gap between two neighbours wider than
        # half again the even share of the circle) — part of a wheel, the rest of it not found, is
        # never cut out as if it were the whole
        import math
        angles = sorted(math.atan2((c[1] + c[3]) / 2 - cy, (c[0] + c[2]) / 2 - cx) for c in chain)
        gaps = [b - a for a, b in zip(angles, angles[1:])] + [angles[0] + 2 * math.pi - angles[-1]]
        if max(gaps) <= 1.5 * 2 * math.pi / len(chain):
            out.append(u)
            used.update(chain)
            if segments is not None:
                segments.extend(chain)
    return out + _half_rings([n for n in nodes if n not in used], segments)


def _half_rings(nodes: list[tuple], segments: list | None = None) -> list[tuple]:
    """Labelled segments of a half wheel ("Consumer Experience" / "Supply Chain & Manufacturing" /
    "Insights Platform" / "Employee Engagement" round a half disc): segments alike in size (by
    TILE_SIZE_MATCH), set close (overlapping, or no more than RING_GUTTER of a segment's side
    apart: the white seam between two wedges), RING_MIN or more, round a hub at the middle of one
    side of their union (the half disc's flat side) that lies in none of them — each one's middle
    about as far from it as the others' (within HALF_RING_SPREAD), going round half the circle from it:
    reaching each end of the half circle within an even share of it, no step between neighbours
    wider than half again that share. One drawing, as the union of their boxes, its labels laid
    on it; a row of boxes, a grid or an arch of tabs is none (their middles stand at uneven
    distances from any such hub)."""
    import math

    def near(a, b) -> bool:
        side = min(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1])
        return max(b[0] - a[2], a[0] - b[2], b[1] - a[3], a[1] - b[3]) <= RING_GUTTER * side
    seen: set = set()
    out = []
    for n in nodes:
        if n in seen:
            continue
        chain, todo = [], [n]
        while todo:
            x = todo.pop()
            if x in seen:
                continue
            seen.add(x)
            chain.append(x)
            todo += [y for y in nodes if y not in seen and near(x, y)]
        areas = [_area(c) for c in chain]
        if len(chain) < RING_MIN or min(areas) < (1 - TILE_SIZE_MATCH) * max(areas):
            continue
        u = (min(c[0] for c in chain), min(c[1] for c in chain), max(c[2] for c in chain), max(c[3] for c in chain))
        cx, cy = (u[0] + u[2]) / 2, (u[1] + u[3]) / 2
        share = math.pi / len(chain)
        for px, py in ((cx, u[3]), (cx, u[1]), (u[0], cy), (u[2], cy)):
            if any(c[0] < px < c[2] and c[1] < py < c[3] for c in chain):
                continue
            mids = [((c[0] + c[2]) / 2, (c[1] + c[3]) / 2) for c in chain]
            d = [((mx - px) ** 2 + (my - py) ** 2) ** 0.5 for mx, my in mids]
            mean = sum(d) / len(d)
            if mean <= 0 or any(abs(x - mean) > HALF_RING_SPREAD * mean for x in d):
                continue
            # angles round the hub, measured from the direction of the union's middle
            toward = math.atan2(cy - py, cx - px)
            angles = sorted((math.atan2(my - py, mx - px) - toward + math.pi) % (2 * math.pi) - math.pi
                            for mx, my in mids)
            steps = [b - a for a, b in zip(angles, angles[1:])]
            if angles[0] <= -math.pi / 2 + share and angles[-1] >= math.pi / 2 - share and max(steps) <= 1.5 * share:
                out.append(u)
                if segments is not None:
                    segments.extend(chain)
                break
    return out


def _drawn_into(nodes: list[tuple], pictures: list[tuple], texts: list[tuple[tuple, str]] = (),
                fills: list[tuple] = ()) -> list[tuple]:
    """Shapes of a drawing set into each other: the labelled boxes of a diagram (`nodes`), the
    shapes drawn like them (`fills` as large as one of them, within TILE_SIZE_MATCH: a wheel's
    segment whose words run across two) and the pictures round them. Two are linked where one
    runs into the other (they overlap, neither holding the other, by INTERLOCK_SHARE of the
    narrower side of the smaller or more, and not stacked: a thinner overlap is a shadow or a
    border's bleed, and bars as wide as each other laid one on the next are a list) or meets it
    edge to edge (within SEAM, or by such an overlap, along a shared edge).

    A linked group is one drawing (the union of its boxes) when INTERLOCK_MIN of its links, each
    with a labelled shape at one end, run into each other or are laid like bricks, one on the other's edge along only part of it
    (shapes drawn into each other or a framework's pyramid, not cells of a grid set edge to edge,
    left to the tile rules), INTERLOCK_MIN of its shapes are labelled (a box of `nodes`, or a picture with
    a label set in its middle third) and they are set in two directions. A shape lying mostly (half or more) on the
    drawing is part of it, and so is a box set right over it (within its width, nearer to it
    than NODE_HEAD_GAP times its own height, less than half as tall as the drawing: a column's name
    box over the column's boxes), the drawing's heading. Its words are its labels: a drawing
    holding a passage (`texts`: (bbox, text), a block of more than NODE_MAX_WORDS words with its
    middle on it) is a panel of text, read as text, no drawing."""
    def alike(f, n) -> bool:
        return abs((f[2] - f[0]) - (n[2] - n[0])) <= TILE_SIZE_MATCH * (n[2] - n[0]) \
            and abs((f[3] - f[1]) - (n[3] - n[1])) <= TILE_SIZE_MATCH * (n[3] - n[1])
    like = [tuple(round(v, 1) for v in f) for f, colour in fills if _lum(colour) <= NODE_MAX_LUM]
    like = [f for f in like if f not in nodes and any(alike(f, n) for n in nodes)]
    shapes = list(dict.fromkeys([*nodes, *like, *pictures]))
    # labelled: a box of the drawing, or a picture with a label set in its middle (a hexagon drawn
    # as an image, its words on it — never a photo's caption set in its corner)
    def centred(b, p) -> bool:
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        w, h = p[2] - p[0], p[3] - p[1]
        return p[0] + w / 3 <= cx <= p[2] - w / 3 and p[1] + h / 3 <= cy <= p[3] - h / 3
    labelled = set(nodes) | {p for p in pictures if any(centred(b, p) and 0 < len(t.split()) <= NODE_MAX_WORDS
                                                        for b, t in texts)}

    def bleed(a, b) -> float:
        """How far a runs into b: the overlap's thinner side, against the narrower side of the smaller."""
        ow, oh = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
        small = min((a, b), key=_area)
        return min(ow, oh) / max(1e-6, min(small[2] - small[0], small[3] - small[1])) if ow > 0 and oh > 0 else 0.0

    def stacked(a, b) -> bool:
        """Two shapes about as wide as each other, one laid on the next one's edge (bars of a list,
        each with its shadow), or about as tall side by side: a stack, not shapes drawn into each other."""
        for lo, hi in ((0, 2), (1, 3)):
            o = min(a[hi], b[hi]) - max(a[lo], b[lo])
            if o >= (1 - TILE_SIZE_MATCH) * max(a[hi] - a[lo], b[hi] - b[lo]):
                return True
        return False

    def into(a, b) -> bool:
        return bleed(a, b) >= INTERLOCK_SHARE and not _inside(a, b, pad=1.0) and not _inside(b, a, pad=1.0) \
            and not stacked(a, b)

    def staggered(a, b) -> bool:
        """One set on the other's edge (within SEAM) along only part of it: boxes laid like bricks,
        each row's boxes over the joins of the row under it (a framework's pyramid). Cells of a
        grid share whole edges."""
        o = min(a[2], b[2]) - max(a[0], b[0])
        gy = max(a[1], b[1]) - min(a[3], b[3])
        w = min(a[2] - a[0], b[2] - b[0])
        return -SEAM <= gy <= SEAM and TILE_SIZE_MATCH * w < o < (1 - TILE_SIZE_MATCH) * w

    def meets(a, b) -> bool:
        gx = max(a[0], b[0]) - min(a[2], b[2])        # >0: apart across
        gy = max(a[1], b[1]) - min(a[3], b[3])
        return (-SEAM <= gx <= SEAM and gy < 0) or (-SEAM <= gy <= SEAM and gx < 0) \
            or (bleed(a, b) > 0 and not into(a, b) and not _inside(a, b, pad=1.0) and not _inside(b, a, pad=1.0))
    seen: set = set()
    out = []
    for s0 in shapes:
        if s0 in seen:
            continue
        group, todo = [], [s0]
        while todo:
            x = todo.pop()
            if x in seen:
                continue
            seen.add(x)
            group.append(x)
            todo += [y for y in shapes if y not in seen and y not in todo and (into(x, y) or staggered(x, y) or meets(x, y))]
        # (pictures packed into each other with no label among them are a collage, no drawing:
        # only a link with a labelled shape at one end counts)
        deep = sum(1 for i, x in enumerate(group) for y in group[i + 1:]
                   if (x in labelled or y in labelled) and (into(x, y) or staggered(x, y)))
        # (set round in two directions, as a cycle's shapes: a row of overlapping tabs or chevrons,
        # their middles level, is a row of headings — _interlocked)
        mids = [(g[1] + g[3]) / 2 for g in group]
        named = [g for g in group if g in labelled]
        if deep < INTERLOCK_MIN or len(named) < INTERLOCK_MIN \
                or max(mids) - min(mids) <= 0.5 * min(g[3] - g[1] for g in named):
            continue
        u = (min(g[0] for g in group), min(g[1] for g in group), max(g[2] for g in group), max(g[3] for g in group))
        while True:
            more = [x for x in shapes if not _inside(x, u, pad=2.0) and _area(x) < _area(u) and (
                _overlap(x, u) >= 0.5 * _area(x)
                or (u[0] <= (x[0] + x[2]) / 2 <= u[2] and -SEAM <= u[1] - x[3] <= NODE_HEAD_GAP * (x[3] - x[1])
                    and x[3] - x[1] < 0.5 * (u[3] - u[1])))]
            if not more:
                break
            u = (min([u[0]] + [x[0] for x in more]), min([u[1]] + [x[1] for x in more]),
                 max([u[2]] + [x[2] for x in more]), max([u[3]] + [x[3] for x in more]))
        seen.update(x for x in shapes if _inside(x, u, pad=2.0))
        if any(u[0] <= (b[0] + b[2]) / 2 <= u[2] and u[1] <= (b[1] + b[3]) / 2 <= u[3] and len(t.split()) > NODE_MAX_WORDS
               for b, t in texts):
            continue
        out.append(u)
    return out


def _discs(page: pymupdf.Page) -> list[tuple]:
    """Filled shapes drawn round: an outline of curves only (a disc, an ellipse), as boxes.
    (Paths are read one at a time through a callback, never page.get_drawings: a page of vector
    artwork can hold tens of thousands of paths — see extraction.pdf.vector_paths.)"""
    out: list[tuple] = []

    def take(d: dict) -> None:
        items = d.get("items") or ()
        if d.get("fill") is not None and len(items) >= 4 and all(it[0] == "c" for it in items):
            out.append(tuple(d["rect"]))
    try:
        page.get_cdrawings(callback=take)
    except Exception:  # noqa: BLE001 - nothing found is a safe answer
        return []
    return out


def _round_models(discs: list[tuple], nodes: list[tuple], pictures: list[tuple]) -> list[tuple]:
    """A model drawn round a disc: a disc holding a labelled box at its middle (the hub's box, its
    middle in the disc's middle third) with INTERLOCK_MIN or more pictures set on its rim (each
    partly on the disc, partly off it), round it in two directions (on both sides of its middle,
    across and down) — one drawing, as the union of the disc, its rim pictures and the pictures on
    it, with the pictures set edge to edge (within SEAM) on a rim picture's outer side (a label bar
    under its photo). Its words are its labels, laid on it. A photo laid over a plain panel's edge
    is no such model: the panel is no disc, or holds no hub box."""
    out = []
    for d in discs:
        w, h = d[2] - d[0], d[3] - d[1]
        if not any(_inside(n, d, pad=1.0) and d[0] + w / 3 <= (n[0] + n[2]) / 2 <= d[2] - w / 3
                   and d[1] + h / 3 <= (n[1] + n[3]) / 2 <= d[3] - h / 3 for n in nodes):
            continue
        rim = [p for p in pictures if _overlap(p, d) > 0 and not _inside(p, d, pad=1.0) and not _inside(d, p, pad=1.0)]
        cx, cy = (d[0] + d[2]) / 2, (d[1] + d[3]) / 2
        xs = [(p[0] + p[2]) / 2 - cx for p in rim]
        ys = [(p[1] + p[3]) / 2 - cy for p in rim]
        if len(rim) < INTERLOCK_MIN or not (min(xs) < 0 < max(xs) and min(ys) < 0 < max(ys)):
            continue
        group = [d, *rim, *(p for p in pictures if _inside(p, d, pad=1.0))]

        def meets(a, b) -> bool:
            gx = max(a[0], b[0]) - min(a[2], b[2])
            gy = max(a[1], b[1]) - min(a[3], b[3])
            return (-SEAM <= gx <= SEAM and gy < 0) or (-SEAM <= gy <= SEAM and gx < 0)
        group += [p for p in pictures if p not in group and _overlap(p, d) <= 0 and any(meets(p, r) for r in rim)]
        out.append((min(g[0] for g in group), min(g[1] for g in group), max(g[2] for g in group), max(g[3] for g in group)))
    return out


def _join_node_labels(texts: list[Element], nodes: list[tuple]) -> list[Element]:
    """Every text in a box of a drawing is tagged with its box (meta["node"]), and a label the PDF
    wrote as several text objects ("ITC's Sustainability" / "Vision", a bar's line and the line
    under it) is joined into one, its lines top to bottom, when they are stacked in one column of
    the box. A label is never split, and nothing outside the box is ever joined onto it
    (_wraps)."""
    out = list(texts)
    for f in nodes:
        on = [e for e in out if f[0] - 1 <= (e.bbox[0] + e.bbox[2]) / 2 <= f[2] + 1
              and f[1] - 1 <= (e.bbox[1] + e.bbox[3]) / 2 <= f[3] + 1]
        for e in on:
            e.meta["node"] = f
        if len(on) < 2 or not all(e.safe and not e.meta.get("row") for e in on):
            continue                                    # (a table's row, read across: _rows_across)
        on.sort(key=lambda e: (e.bbox[1], e.bbox[0]))
        if not all(min(a.bbox[2], b.bbox[2]) > max(a.bbox[0], b.bbox[0]) for a, b in zip(on, on[1:])):
            continue                                    # side by side: two things in one box
        # lines set alike (as _wraps: size and colour) are one label; a line set apart (a box's
        # title over its smaller note) stays its own element, in the same box
        # (a line opening with a list mark is the next point of a list set in the box, never
        # more of the label above it)
        runs = [[on[0]]]
        for a, b in zip(on, on[1:]):
            if abs(a.size - b.size) <= 1.0 and a.color == b.color and not (b.meta.get("bullet") or is_bullet(b)) \
                    and not _next_paragraph(runs[-1][-1] if len(runs[-1]) == 1 else _combine_text(runs[-1][0], runs[-1][-1]), b):
                runs[-1].append(b)
            else:
                runs.append([b])
        for run in runs:
            if len(run) < 2:
                continue
            joined = run[0]
            for e in run[1:]:
                joined = _combine_text(joined, e)
            joined.meta["node"] = f
            at = next(i for i, e in enumerate(out) if e is run[0])
            out = [e for e in out if not any(e is x for x in run)]
            out.insert(min(at, len(out)), joined)
    return out


def _node_blocks(texts: list[Element]) -> list[tuple]:
    """The text of one box of a drawing as one block, for cutting a picture (_trim): the lines
    tagged with that box (meta["node"]) stacked in one column and set alike (size and colour),
    its points included. _join_node_labels keeps a box's points apart, but a cut that clears one
    point and leaves the next on the picture is no cut: the picture clears them all or none."""
    by_node: dict[tuple, list[Element]] = {}
    for e in texts:
        if e.meta.get("node"):
            by_node.setdefault(tuple(e.meta["node"]), []).append(e)
    out: list[tuple] = []
    for on in by_node.values():
        if len(on) < 2 or not all(e.safe and not e.meta.get("row") for e in on):
            continue
        on = sorted(on, key=lambda e: (e.bbox[1], e.bbox[0]))
        if not all(min(a.bbox[2], b.bbox[2]) > max(a.bbox[0], b.bbox[0]) for a, b in zip(on, on[1:])):
            continue
        runs = [[on[0]]]
        for a, b in zip(on, on[1:]):
            if abs(a.size - b.size) <= 1.0 and a.color == b.color:
                runs[-1].append(b)
            else:
                runs.append([b])
        out += [(min(e.bbox[0] for e in r), min(e.bbox[1] for e in r), max(e.bbox[2] for e in r), max(e.bbox[3] for e in r))
                for r in runs if len(r) >= 2]
    return out


def _diagram_groups(els: list[Element], nodes: list[tuple], fills: list[tuple], W: float, H: float,
                    frames: list[tuple] = ()) -> list[tuple]:
    """The groups of a diagram of DIAGRAM_MIN_NODES boxes or more, as [(head texts, item texts)] in
    the drawing's reading order — or [] when the drawing doesn't say how its boxes group:
      - boxes drawn inside bigger boxes, filled or framed (a framework's columns): each outermost
        such box is a group, its loose text (the column's name) its head — or, with none, a name
        bar drawn as a picture over its boxes, or the box set alone on the group's top row over its
        other boxes — everything else in it its items in reading order. Such a box holds every
        box it touches whole (a fill whose edge runs through boxes is a backdrop, not a group),
        and every box of the diagram is in one;
      - else a row of stages over columns of boxes (a value chain): the top row's boxes, all set
        at one height, are the heads, and every other box lies under exactly one of them; each
        stage's boxes are read column by column, top to bottom."""
    if len(nodes) < DIAGRAM_MIN_NODES:
        return []
    texts = [e for e in els if e.kind == "text"]

    def mid_in(e: Element, f) -> bool:
        cx, cy = (e.bbox[0] + e.bbox[2]) / 2, (e.bbox[1] + e.bbox[3]) / 2
        return f[0] - 1 <= cx <= f[2] + 1 and f[1] - 1 <= cy <= f[3] + 1
    # groups drawn as boxes round boxes
    cands = []
    for f in sorted({tuple(round(v, 1) for v in f) for f in [*(f for f, _c in fills), *frames]}):
        if f in nodes or _area(f) > PANEL_MAX_SHARE * W * H:
            continue
        held = [n for n in nodes if _inside(n, f, pad=2.0)]
        cut = [n for n in nodes if _overlap(n, f) > 0 and not _inside(n, f, pad=2.0)]
        if len(held) >= 2 and not cut:
            cands.append(f)
    tops: list[tuple] = []
    for f in sorted(cands, key=_area, reverse=True):      # outermost first; a box inside one is in its group
        if not any(_inside(f, g, pad=2.0) for g in tops):
            tops.append(f)
    if len(tops) >= 2 and all(any(_inside(n, f, pad=2.0) for f in tops) for n in nodes):
        rows: list[list[tuple]] = []
        for f in sorted(tops, key=lambda f: f[1]):
            if rows and f[1] < min(g[3] for g in rows[-1]):
                rows[-1].append(f)
            else:
                rows.append([f])
        groups = []
        for f in [g for row in rows for g in sorted(row, key=lambda g: g[0])]:
            mem = [e for e in texts if mid_in(e, f)]
            top = min(n[1] for n in nodes if _inside(n, f, pad=2.0))
            head = [e for e in mem if not e.meta.get("node")]
            # its loose words are its name, set above its boxes; loose words among or under the
            # boxes (figures by their labels, a table's cells) make it a panel of text, no diagram
            if any((e.bbox[1] + e.bbox[3]) / 2 >= top for e in head):
                return []
            head.sort(key=lambda e: (e.bbox[1], e.bbox[0]))
            items = _box_rows([e for e in mem if e.meta.get("node")])
            boxes = [n for n in nodes if _inside(n, f, pad=2.0)]
            first = min(boxes, key=lambda n: n[1])
            if not head:
                # ...or a name bar drawn as a picture over the boxes, its words on it
                # (set inside the box or on its top edge, within its width)
                head = [e for e in els if e.kind == "picture" and e.meta.get("labels") and f[0] - 2 <= e.bbox[0]
                        and e.bbox[2] <= f[2] + 2 and f[1] - (e.bbox[3] - e.bbox[1]) <= e.bbox[1] and e.bbox[3] <= top + SEAM]
            if not head and len(boxes) > 2 and all(n[1] >= first[3] - SEAM for n in boxes if n != first):
                head = [e for e in items if e.meta.get("node") == first]
                items = [e for e in items if e.meta.get("node") != first]
            groups.append((head, items))
        return groups
    # stages over columns
    first = min(nodes, key=lambda n: n[1])
    hmin = min(n[3] - n[1] for n in nodes)
    tol = TILE_SIZE_MATCH * max(hmin, first[3] - first[1])
    heads = sorted((n for n in nodes if abs(n[1] - first[1]) <= tol and abs(n[3] - first[3]) <= tol), key=lambda n: n[0])
    rest = [n for n in nodes if n not in heads]
    # the stages are one strip cut in pieces (a header arrow): each meets the next edge to edge
    # (within SEAM); boxes of one size set apart in a row are the grid's first row, not its stages
    if len(heads) < 2 or not rest or any(b[0] - a[2] > SEAM for a, b in zip(heads, heads[1:])):
        return []
    owner: dict[tuple, list[tuple]] = {h: [] for h in heads}
    for n in rest:
        cx = (n[0] + n[2]) / 2
        under = [h for h in heads if h[0] - 1 <= cx <= h[2] + 1]
        if len(under) != 1 or n[1] < max(h[3] for h in heads) - 2:
            return []
        owner[under[0]].append(n)
    if sum(1 for h in heads if owner[h]) < 2:
        return []
    groups = []
    for h in sorted(heads, key=lambda h: h[0]):
        cols: list[list[tuple]] = []
        for n in sorted(owner[h], key=lambda n: (n[0], n[1])):
            if cols and min(n[2], cols[-1][0][2]) - max(n[0], cols[-1][0][0]) >= 0.5 * (n[2] - n[0]):
                cols[-1].append(n)
            else:
                cols.append([n])
        order = [n for col in cols for n in sorted(col, key=lambda n: n[1])]
        head = [e for e in texts if e.meta.get("node") == h]
        items = [e for n in order for e in texts if e.meta.get("node") == n]
        groups.append((head, items))
    return groups


def _box_rows(items: list[Element]) -> list[Element]:
    """Box labels in reading order by their boxes: a row is the boxes whose middles are level
    (within half the smaller box's height), read left to right; rows top to bottom. A label set
    beside a grid (running down its side) reads with the grid's middle row."""
    def box(e: Element) -> tuple:
        return e.meta.get("node") or e.bbox
    rows: list[list[Element]] = []
    for e in sorted(items, key=lambda e: (box(e)[1] + box(e)[3]) / 2):
        b = box(e)
        cy, h = (b[1] + b[3]) / 2, b[3] - b[1]
        if rows:
            a = box(rows[-1][0])
            if abs(cy - (a[1] + a[3]) / 2) <= 0.5 * min(h, a[3] - a[1]):
                rows[-1].append(e)
                continue
        rows.append([e])
    return [e for row in rows for e in sorted(row, key=lambda e: (box(e)[0], e.bbox[1]))]


def _mark_diagram(els: list[Element], nodes: list[tuple], fills: list[tuple], W: float, H: float,
                  frames: list[tuple] = ()) -> None:
    """Tag a diagram's texts meta["dg"] = (group, "head"|"item", place in the group), so whichever
    layout arranges the page shows the diagram as one unit, group by group
    (web_layout.diagram_cards)."""
    for g, (head, items) in enumerate(_diagram_groups(els, nodes, fills, W, H, frames)):
        for k, e in enumerate(head):
            e.meta["dg"] = (g, "pic" if e.kind == "picture" else "head", k)
        for k, e in enumerate(items):
            e.meta["dg"] = (g, "item", k)


# Boxes joined to the parts of a drawing by lines (a box of points beside each quadrant of a
# framework, a dashed elbow running from the box to its quadrant): each box is paired with the
# part its line points at.
CONNECTOR_STROKE = 2.0   # points: a connector is a hairline, stroked no thicker than this
CONNECTOR_JOIN = 1.5     # points: two strokes whose ends meet this close are one line drawn in pieces (an elbow)
CONNECTOR_REACH = 4.0    # points: a line's end this close to a shape's edge, or closer, touches it (a line is
                         # drawn to within a hair of the box it joins, seldom exactly onto its edge)
KEYED_MIN = 2            # a drawing with boxes joined to two of its parts or more: its parts are keys to its boxes


def _connector_lines(page: pymupdf.Page) -> list[tuple[tuple, tuple]]:
    """[(end, end)] of each line the page draws to join two things: a thin open stroke (no fill,
    straight or curved pieces), or several strokes meeting end to end (an elbow drawn as two
    lines), that has exactly two free ends — a branching tree or a closed outline is none.
    (Paths are read one at a time through a callback, never page.get_drawings: a page of vector
    artwork can hold tens of thousands of paths — see extraction.pdf.vector_paths.)"""
    m = pdf_mod.upright(page)
    pieces: list[list] = []

    def pt(q) -> tuple:
        p = pymupdf.Point(q) if m is None else pymupdf.Point(q) * m
        return (p.x, p.y)

    def take(d: dict) -> None:
        if d.get("fill") is not None or d.get("closePath") or (d.get("width") or 1.0) > CONNECTOR_STROKE:
            return
        items = d.get("items") or []
        if not items or any(it[0] not in ("l", "c") for it in items):
            return
        run: list = []
        for it in items:
            a, b = pt(it[1]), pt(it[-1])
            if run and abs(a[0] - run[-1][0]) + abs(a[1] - run[-1][1]) <= 0.5:
                run.append(b)
                continue
            if len(run) >= 2:
                pieces.append([run[0], run[-1]])
            run = [a, b]
        if len(run) >= 2:
            pieces.append([run[0], run[-1]])
    try:
        page.get_cdrawings(callback=take)
    except Exception:  # noqa: BLE001 - no lines found is a safe answer
        return []
    # (a closed run — an outline drawn as one stroke — joins nothing)
    pieces = [p for p in pieces if abs(p[0][0] - p[1][0]) + abs(p[0][1] - p[1][1]) > CONNECTOR_JOIN]
    # ends that meet: found through a grid of cells a join wide, so a page of line art stays quick
    cell: dict[tuple, list[tuple[int, int]]] = {}
    for i, p in enumerate(pieces):
        for j in (0, 1):
            cell.setdefault((int(p[j][0] // CONNECTOR_JOIN), int(p[j][1] // CONNECTOR_JOIN)), []).append((i, j))
    parent = list(range(len(pieces)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    met: set[tuple[int, int]] = set()
    for i, p in enumerate(pieces):
        for j in (0, 1):
            x, y = p[j]
            cx, cy = int(x // CONNECTOR_JOIN), int(y // CONNECTOR_JOIN)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for (k, e) in cell.get((cx + dx, cy + dy), ()):
                        if k != i and abs(pieces[k][e][0] - x) + abs(pieces[k][e][1] - y) <= CONNECTOR_JOIN:
                            met |= {(i, j), (k, e)}
                            parent[root(i)] = root(k)
    free: dict[int, list[tuple]] = {}
    for i, p in enumerate(pieces):
        for j in (0, 1):
            if (i, j) not in met:
                free.setdefault(root(i), []).append(p[j])
    return [(ends[0], ends[1]) for ends in free.values() if len(ends) == 2]


def _edge_gap(p: tuple, r: tuple) -> float:
    """How far point p lies from the edge of box r, inside it or out."""
    x, y = p
    if r[0] <= x <= r[2] and r[1] <= y <= r[3]:
        return min(x - r[0], r[2] - x, y - r[1], r[3] - y)
    return ((max(r[0] - x, 0.0, x - r[2])) ** 2 + (max(r[1] - y, 0.0, y - r[3])) ** 2) ** 0.5


def _mark_keys(els: list[Element], lines: list[tuple[tuple, tuple]], fills: list[tuple]) -> None:
    """Boxes of text joined by a line each to a part of a drawing (a filled shape inside a picture
    that carries words — a framework's quadrant, its name on it): each box's texts are tagged
    meta["key"] = (picture id, the part's place in the drawing's reading order, its fill colour,
    its words), so the web page sets each box under the drawing as the card of its part, in the
    drawing's order, accented with the part's colour (web_layout.keyed_cards). A line's end
    touches the smallest shape whose edge it reaches (CONNECTOR_REACH); a box is a filled shape
    holding text of the page and lying on no picture. A drawing needs KEYED_MIN parts joined so:
    a single leader line from one box is a callout, read where it stands."""
    if not lines:
        return
    texts = [e for e in els if e.kind == "text"]
    pics = [e for e in els if e.kind == "picture" and e.meta.get("labels")]
    if not pics or not texts:
        return

    def touched(p: tuple) -> list[tuple]:
        hits = [(f, c) for f, c in fills if _edge_gap(p, f) <= CONNECTOR_REACH]
        return sorted(hits, key=lambda fc: _area(fc[0]))

    def held(f: tuple) -> list[Element]:
        return [e for e in texts if f[0] <= (e.bbox[0] + e.bbox[2]) / 2 <= f[2] and f[1] <= (e.bbox[1] + e.bbox[3]) / 2 <= f[3]]
    pairs: dict[str, dict[tuple, tuple]] = {}       # picture id -> {part: (colour, box)}
    for a, b in lines:
        for one, other in ((a, b), (b, a)):
            part = next(((f, c) for f, c in touched(one) if any(_inside(f, p.bbox, pad=2.0) for p in pics)), None)
            box = next((f for f, _c in touched(other) if held(f) and not any(_overlap(f, p.bbox) > 0 for p in pics)), None)
            if part is None or box is None or _overlap(part[0], box) > 0:
                continue
            pic = next(p for p in pics if _inside(part[0], p.bbox, pad=2.0))
            # (the part carries words of the picture: its name)
            if not any(part[0][0] <= (lb.bbox[0] + lb.bbox[2]) / 2 <= part[0][2]
                       and part[0][1] <= (lb.bbox[1] + lb.bbox[3]) / 2 <= part[0][3] for lb in pic.meta["labels"]):
                continue
            pairs.setdefault(pic.id, {})[tuple(part[0])] = (part[1], tuple(box))
            break
    for pid, got in pairs.items():
        boxes = [bx for _c, bx in got.values()]
        # one box to one part: a box joined to two parts (or two boxes reading as one) says nothing
        # of which it belongs to
        got = {f: cb for f, cb in got.items() if boxes.count(cb[1]) == 1}
        if len(got) < KEYED_MIN:
            continue
        pic = next(p for p in pics if p.id == pid)
        # the parts in the drawing's reading order: rows of parts level with each other (tops within
        # half a part's height), each read left to right
        rows: list[list[tuple]] = []
        for f in sorted(got, key=lambda f: f[1]):
            if rows and f[1] - rows[-1][0][1] <= 0.5 * (rows[-1][0][3] - rows[-1][0][1]):
                rows[-1].append(f)
            else:
                rows.append([f])
        order = [f for r in rows for f in sorted(r, key=lambda f: f[0])]
        pic.meta["keyed"] = max(len(r) for r in rows)        # the drawing's parts a row: its columns
        for k, f in enumerate(order):
            colour, bx = got[f]
            words = " ".join(lb.text for lb in reading_order([lb for lb in pic.meta["labels"]
                                                              if f[0] <= (lb.bbox[0] + lb.bbox[2]) / 2 <= f[2]
                                                              and f[1] <= (lb.bbox[1] + lb.bbox[3]) / 2 <= f[3]]))
            for e in held(bx):
                e.meta["key"] = (pid, k, colour, " ".join(words.split()))


# A column of rows, each a label drawn as a picture (a dark pill with its name on it, maybe an
# icon before it) and, right beside it, a box of text that explains it ("Retail Tech" | "App for
# online ordering …"): each row is one unit, its label never joined to the label of the next row.
ROW_OVERLAP = 0.6        # a label and its box share most of the taller one's height: one row, as tall as each other
ROWS_MIN = 2             # rows of one column: two or more stacked, their boxes alike (_alike)


def _label_rows(boxes: list, text_blocks: list[dict], fills: list[tuple]) -> list[tuple[int, tuple, tuple, list[tuple]]]:
    """[(set, the row's picture box, its box of text, the images in the row)]: a picture holding
    only a short label (a few lines of a few words, as _label_pairs reads one) set right beside a filled box of text on its
    right — the two sharing most of the taller one's height (ROW_OVERLAP), the label touching the
    box or within half its own height of it (PAIR_GAP) — in a column of ROWS_MIN such rows or more
    whose boxes are alike (_alike: one template). A picture with no words set right before the
    label on its row (an icon) is part of the row's picture. Each row's picture is its own: two
    labels stacked edge to edge are never one picture."""
    def words_on(b) -> list[dict]:
        return [t for t in text_blocks if _on_picture(tuple(t["bbox"]), tuple(b))]

    def short(ts: list[dict]) -> bool:
        # (a few lines of a few words; however tall the picture round them — the row's box sets
        # its height, ROW_OVERLAP)
        lines = [ln for t in ts for ln in t.get("lines", ())]
        return bool(lines) and len(lines) <= PAIR_LABEL_LINES and all(len(_line_text(ln).split()) <= PAIR_LABEL_WORDS for ln in lines)

    on = [words_on(b) for b in boxes]
    rows: list[tuple[tuple, int]] = []                  # (box of text, label index)
    for f, _c in fills:
        held = [t for t in text_blocks if f[0] <= (t["bbox"][0] + t["bbox"][2]) / 2 <= f[2]
                and f[1] <= (t["bbox"][1] + t["bbox"][3]) / 2 <= f[3]]
        # (a box drawn on a picture is part of that picture)
        if not held or any(_overlap(f, b) >= 0.5 * _area(f) for b in boxes):
            continue
        # the box explains its label in one column of text: blocks side by side are a table's
        # cells ("3" | "Channels" | "10"), and a bar inside a larger box holding more text (a
        # card's title bar) is that card's, not a row's box
        if any(min(a["bbox"][3], b["bbox"][3]) - max(a["bbox"][1], b["bbox"][1]) > 0.5 * min(a["bbox"][3] - a["bbox"][1], b["bbox"][3] - b["bbox"][1])
               and (a["bbox"][2] <= b["bbox"][0] or b["bbox"][2] <= a["bbox"][0]) for i, a in enumerate(held) for b in held[i + 1:]):
            continue
        def card_of(g) -> bool:
            # (g holds text of its own and f lies in it, or the two are set flush, edge to edge
            # along most of a side: a card's title bar and its body)
            if g == f or not any(_inside(t["bbox"], g, pad=2.0) and t not in held for t in text_blocks):
                return False
            if _inside(f, g, pad=1.0) and _area(g) > _area(f):
                return True
            across = min(f[2], g[2]) - max(f[0], g[0])
            down = min(f[3], g[3]) - max(f[1], g[1])
            return (across >= 0.5 * (f[2] - f[0]) and -SEAM <= down <= SEAM) or (down >= 0.5 * (f[3] - f[1]) and -SEAM <= across <= SEAM)
        if any(card_of(g) for g, _cg in fills):
            continue
        best = None
        for j, b in enumerate(boxes):
            if not on[j] or not short(on[j]) or b[0] >= f[0] or any(t in held for t in on[j]):
                continue
            # (as tall as each other: their shared height is most of the taller one's)
            hi = max(b[3] - b[1], f[3] - f[1])
            gap = f[0] - b[2]
            if min(b[3], f[3]) - max(b[1], f[1]) < ROW_OVERLAP * hi or not -0.25 * (b[2] - b[0]) <= gap <= PAIR_GAP * (b[3] - b[1]):
                continue
            if best is None or abs(gap) < abs(f[0] - boxes[best][2]):
                best = j
        if best is not None and not any(r[1] == best or r[0] == tuple(f) for r in rows):
            rows.append((tuple(f), best))
    # the rows of one column: boxes alike, one under another
    sets: list[list[tuple[tuple, int]]] = []
    for r in sorted(rows, key=lambda r: r[0][1]):
        st = next((s for s in sets if _alike(s[-1][0], r[0]) and abs(s[-1][0][0] - r[0][0]) <= ALIKE * (r[0][2] - r[0][0])), None)
        if st is not None:
            st.append(r)
        else:
            sets.append([r])
    out = []
    labels = {r[1] for st in sets if len(st) >= ROWS_MIN for r in st}
    for k, st in enumerate(s for s in sets if len(s) >= ROWS_MIN):
        for f, j in st:
            lb = boxes[j]
            lh = lb[3] - lb[1]
            # (an icon before the label: no words, its middle level with the label, at most half the
            # label's height before it, and nearer this label than any other)
            icons = [b for i, b in enumerate(boxes) if i not in labels and not on[i] and b[2] <= lb[0] + 0.25 * (b[2] - b[0])
                     and lb[1] <= (b[1] + b[3]) / 2 <= lb[3] and lb[0] - b[2] <= PAIR_GAP * lh
                     and _area(b) <= _area(lb)]
            group = [tuple(lb)] + [tuple(b) for b in icons]
            # (cut at the box's edge: a label image running a little under its box shows none of it)
            u = (min(g[0] for g in group), min(g[1] for g in group), min(max(g[2] for g in group), f[0]), max(g[3] for g in group))
            out.append((k, u, f, group))
    return out


# A grid of titled cells, each title underlined by a rule drawn across its cell ("Globally
# acclaimed Sustainability credentials" over a rule that runs over its logos): the rule's span is
# the cell's width, so everything set under the rule within it, down to the next title below,
# belongs to that title — a logo beside a picture in the next cell is never read with that one.
RULE_THIN = 3.0          # points: a rule is a hairline stroke, or a fill no taller than this
RULE_GAP = 1.2           # the rule lies under its title within this many of the title's lines
RULED_MIN = 2            # a grid: two cells or more, each holding a picture


def _rules(page: pymupdf.Page) -> list[tuple]:
    """[(x0, y, x1)] of the level hairlines the page draws on their own (a path of straight level
    strokes no thicker than RULE_THIN — an edge of a drawn frame or outline is none — or a filled
    bar no taller than RULE_THIN), leaving out a table's cell borders: a level line with an end on
    an upright hairline is one side of a cell. Paths are read one at a time through a callback,
    never page.get_drawings."""
    m = pdf_mod.upright(page)
    level: list[tuple] = []
    upright: list[tuple] = []          # (x, y0, y1)

    def pt(q) -> pymupdf.Point:
        return pymupdf.Point(q) if m is None else pymupdf.Point(q) * m

    def take(d: dict) -> None:
        r = pymupdf.Rect(d["rect"]) if m is None else pymupdf.Rect(d["rect"]) * m
        if d.get("fill") is not None and d.get("type") == "f":
            if 0 < r.height <= RULE_THIN and r.width >= 4 * RULE_THIN:
                level.append((r.x0, (r.y0 + r.y1) / 2, r.x1))
            elif 0 < r.width <= RULE_THIN and r.height >= RULE_THIN:
                upright.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
            return
        items = d.get("items") or []
        if d.get("type") != "s" or (d.get("width") or 1.0) > RULE_THIN or d.get("closePath") \
                or not items or any(it[0] != "l" for it in items):
            return
        segs = [(pt(it[1]), pt(it[2])) for it in items]
        if all(abs(a.y - b.y) <= 0.5 for a, b in segs):
            level.extend((min(a.x, b.x), (a.y + b.y) / 2, max(a.x, b.x)) for a, b in segs if abs(a.x - b.x) >= 4 * RULE_THIN)
        for a, b in segs:
            if abs(a.x - b.x) <= 0.5 and abs(a.y - b.y) > 0.5:
                upright.append(((a.x + b.x) / 2, min(a.y, b.y), max(a.y, b.y)))
    try:
        page.get_cdrawings(callback=take)
    except Exception:  # noqa: BLE001 - no rules found is a safe answer
        return []

    def on_upright(x: float, y: float) -> bool:
        return any(abs(ux - x) <= RULE_THIN and y0 - RULE_THIN <= y <= y1 + RULE_THIN for ux, y0, y1 in upright)
    return [r for r in level if not on_upright(r[0], r[1]) and not on_upright(r[2], r[1])]


def _ruled_heads(texts: list[Element], rules: list[tuple]) -> dict[int, tuple]:
    """{id(text): its rule}: a title (a few lines of a phrase, no bullet) with a rule drawn right
    under it (within RULE_GAP of its lines) that runs past both its ends — the rule of the cell it
    heads, not a line drawn under its own words (an underline spans the words alone) — and that no
    other text stands on."""
    out: dict[int, tuple] = {}
    for t in texts:
        if t.lines > TITLE_LINES or len(t.text.split()) > TITLE_MAX_WORDS or is_bullet(t) or not t.text.strip():
            continue
        lh = (t.bbox[3] - t.bbox[1]) / max(1, t.lines)
        under = [r for r in rules if t.bbox[3] - 1 <= r[1] <= t.bbox[3] + RULE_GAP * lh
                 and r[0] <= t.bbox[0] - 2 and r[2] >= t.bbox[2] + 2]
        if not under:
            continue
        r = min(under, key=lambda r: r[1])
        # (the rule is its title's alone: a rule two texts stand on is a row's divider under their
        # captions, not a cell's)
        if any(u is not t and r[0] <= (u.bbox[0] + u.bbox[2]) / 2 <= r[2] and t.bbox[1] - lh <= u.bbox[3] <= r[1] + 1
               and _overlap(u.bbox, t.bbox) == 0 for u in texts):
            continue
        out[id(t)] = r
    return out


def _ruled_pictures(t: Element, ruled: dict[int, tuple], texts: list[Element], pictures: list, H: float) -> list:
    """The pictures (boxes) in the cell that underlined title `t` heads (_mark_ruled's cell)."""
    r = ruled[id(t)]
    below = [u.bbox[1] for u in texts if id(u) in ruled and ruled[id(u)][1] > r[1] + RULE_THIN
             and min(ruled[id(u)][2], r[2]) - max(ruled[id(u)][0], r[0]) >= 0.5 * min(ruled[id(u)][2] - ruled[id(u)][0], r[2] - r[0])]
    bottom = min(below) if below else H
    return [p for p in pictures if r[0] <= (p[0] + p[2]) / 2 <= r[2] and r[1] <= (p[1] + p[3]) / 2 <= bottom]


def _mark_ruled(els: list[Element], heads: list[tuple[Element, Element | None, tuple]], H: float) -> None:
    """Tag the cells of a grid of underlined titles (`heads`: (title, the picture it titles or None,
    its rule)) meta["ruled"] = (cell, "head"|"item", the cell's box): a cell runs across its rule's
    span, from the rule down to the next title whose rule lies under it across the same span (or to
    the page's foot); what has its middle in it is the cell's. Only a grid: RULED_MIN cells or more
    that each hold a picture, and no underlined title heading text alone (a page of underlined text
    headings, a table's column names, is read by its columns as before)."""
    cells = []
    for t, pic, r in heads:
        below = [h[0].bbox[1] for h in heads if h[2][1] > r[1] + RULE_THIN
                 and min(h[2][2], r[2]) - max(h[2][0], r[0]) >= 0.5 * min(h[2][2] - h[2][0], r[2] - r[0])]
        box = (r[0], min(t.bbox[1], r[1]), r[2], min(below) if below else H)
        inner = [e for e in els if e is not t and e.meta.get("ruled") is None and not e.meta.get("furniture")
                 and box[0] <= (e.bbox[0] + e.bbox[2]) / 2 <= box[2] and r[1] <= (e.bbox[1] + e.bbox[3]) / 2 <= box[3]]
        cells.append((t, pic, box, inner))
    pictured = [pic is not None or any(e.kind == "picture" for e in inner) for _t, pic, _b, inner in cells]
    if len(pictured) < RULED_MIN or not all(pictured):
        return
    for k, (t, pic, box, inner) in enumerate(cells):
        if pic is None and not inner:
            continue
        if pic is None:
            t.meta["ruled"] = (k, "head", box)
        for e in inner:
            e.meta.setdefault("ruled", (k, "item", box))


# A timeline: a long bar with round markers set on it, each marker with its badge (a decade, a
# year) set over or under it on a stem; what stands between one marker and the next — the names
# set over the bar, the photos under it — belongs to the first marker's period.
TIMELINE_SPAN = 0.5      # the bar runs at least half the page's width
TIMELINE_THIN = 0.05     # ...and is a strip: its height at most this share of its length
TIMELINE_MIN = 3         # three markers or more, each with its badge


def _timeline_bar(page: pymupdf.Page) -> tuple[tuple, list[tuple]] | None:
    """(bar, [marker boxes left to right]) of a timeline: a filled strip at least TIMELINE_SPAN of
    the page wide and TIMELINE_THIN of its length high, with TIMELINE_MIN round marks or more (filled
    paths of curves only, about as wide as tall, no taller than twice the bar) centred on it. Paths
    are read one at a time through a callback, never page.get_drawings."""
    m = pdf_mod.upright(page)
    W = page.rect.width
    strips: list[tuple] = []
    rounds: list[tuple] = []

    def take(d: dict) -> None:
        if d.get("fill") is None:
            return
        r = pymupdf.Rect(d["rect"]) if m is None else pymupdf.Rect(d["rect"]) * m
        items = d.get("items") or []
        if r.width >= TIMELINE_SPAN * W and 0 < r.height <= TIMELINE_THIN * r.width:
            strips.append((r.x0, r.y0, r.x1, r.y1))
        elif items and all(it[0] == "c" for it in items) and r.width > 0 and abs(r.width - r.height) <= 0.2 * max(r.width, r.height):
            rounds.append((r.x0, r.y0, r.x1, r.y1))
    try:
        page.get_cdrawings(callback=take)
    except Exception:  # noqa: BLE001 - no timeline found is a safe answer
        return None
    for bar in strips:
        h = bar[3] - bar[1]
        cy = (bar[1] + bar[3]) / 2
        marks = sorted({tuple(round(v, 1) for v in r) for r in rounds if abs((r[1] + r[3]) / 2 - cy) <= 0.5 * h
                        and r[3] - r[1] <= 2 * h and bar[0] <= (r[0] + r[2]) / 2 <= bar[2]}, key=lambda r: r[0])
        # (one mark a place: rings drawn over each other at one spot are one marker)
        kept: list[tuple] = []
        for r in marks:
            if kept and (r[0] + r[2]) / 2 - (kept[-1][0] + kept[-1][2]) / 2 < (r[2] - r[0]):
                continue
            kept.append(r)
        if len(kept) >= TIMELINE_MIN:
            return bar, kept
    return None


def _mark_timeline(els: list[Element], bar: tuple, marks: list[tuple]) -> None:
    """Tag a timeline's periods meta["tline"] = (period, "head"|"item"|"ground"): each marker's badge
    — the picture or short text centred over its marker, above or below the bar, nearest it — heads
    the period running from that marker to the next (the first from the bar's start); a picture left
    on the badge's disc once its words are off is its ground; every other text and picture set
    between the topmost and bottommost badge's disc, its middle in that run, is the period's. Only
    when every marker has its badge: TIMELINE_MIN periods or more."""
    cy = (bar[1] + bar[3]) / 2
    badges: list[Element] = []
    for r in marks:
        mx = (r[0] + r[2]) / 2
        cand = [e for e in els if e.bbox[0] <= mx <= e.bbox[2] and (e.bbox[3] <= bar[1] + 1 or e.bbox[1] >= bar[3] - 1)
                and (e.kind == "picture" and e.meta.get("labels") or e.kind == "text" and len(e.text.split()) <= 3)
                and (e.bbox[2] - e.bbox[0]) <= 4 * (r[2] - r[0])]
        if not cand:
            return
        badges.append(min(cand, key=lambda e: min(abs(e.bbox[3] - cy), abs(e.bbox[1] - cy))))
    if len({id(b) for b in badges}) < len(badges):
        return
    # (a badge's disc: the shape its words are set on, else its own box)
    discs = [tuple(b.meta.get("bg_box") or b.bbox) for b in badges]
    top, bottom = min(d[1] for d in discs), max(d[3] for d in discs)
    cuts = [(r[0] + r[2]) / 2 for r in marks]
    for k, b in enumerate(badges):
        b.meta["tline"] = (k, "head")
        # what is left of a picture set on the badge's disc once its words are taken off (its
        # ground: within a few points of the disc) is the badge, shown by its words
        pad = 0.25 * (discs[k][2] - discs[k][0])
        for e in els:
            if e is not b and e.kind == "picture" and not e.meta.get("labels") and _inside(e.bbox, discs[k], pad=pad):
                e.meta["tline"] = (k, "ground")
    for e in els:
        if e.meta.get("tline") or e.meta.get("furniture"):
            continue
        cx, ey = (e.bbox[0] + e.bbox[2]) / 2, (e.bbox[1] + e.bbox[3]) / 2
        if not (top <= ey <= bottom and bar[0] - (marks[0][2] - marks[0][0]) <= cx <= bar[2] + (marks[-1][2] - marks[-1][0])):
            continue
        k = max(0, sum(1 for x in cuts if cx >= x) - 1)
        e.meta["tline"] = (k, "item")


def _callouts_into(drawings: list, fills: list[tuple], text_blocks: list[dict]) -> dict[tuple, tuple]:
    """{drawing: the drawing grown}: a drawing's boxes of text are all its own — a filled box of
    text set at the edge of a drawing (partly on it, the rest out past that one side), filled in
    the colour of a box of text
    lying wholly on that drawing (one of its own callouts, "Long-term supply commitments" on the
    curve's second stage), is one of them: the drawing grows to take it in, so its words are laid
    over the drawing with its siblings', never lifted out above it as loose points."""
    def holds_text(f) -> bool:
        return any(f[0] <= (t["bbox"][0] + t["bbox"][2]) / 2 <= f[2] and f[1] <= (t["bbox"][1] + t["bbox"][3]) / 2 <= f[3]
                   for t in text_blocks)
    boxed = [(tuple(f), c) for f, c in fills if holds_text(f)]
    out: dict[tuple, tuple] = {}
    for p in drawings:
        p0 = q = tuple(p)
        inner = {c for f, c in boxed if _inside(f, p0, pad=2.0)}
        for f, c in boxed:
            # (set at its edge: partly on it and out past one side only — a card beside or round the
            # drawing, out past two sides, is no box of it)
            out_sides = sum((f[0] < p0[0] - 2, f[1] < p0[1] - 2, f[2] > p0[2] + 2, f[3] > p0[3] + 2))
            if c in inner and out_sides == 1 and _overlap(f, p0) > 0:
                q = (min(q[0], f[0]), min(q[1], f[1]), max(q[2], f[2]), max(q[3], f[3]))
        if q != p0:
            out[p0] = q
    return out

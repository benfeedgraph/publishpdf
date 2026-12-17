"""The v2 web edition: a v2 report document drawn with the site's templates.

The v2 report document (~/Desktop/pp/v2/SPEC.md, "v2 report document") is a list of sections, one
per topic, each over consecutive PDF pages, each a list of typed blocks: heading, paragraph (with
its role), list, table (with page groups), chart (its data), diagram, image, kpi_tiles. Every digit
is a figure in `figures`, shown through _macros.fig() as its exact printed string.

This module draws that document, with nothing cut out of the PDF's pages:
  - one <section> per topic, its heading the page's own title; a quiet "Page N" marker and an
    #pN anchor where each PDF page starts (inside a joined paragraph, an anchor only);
  - tables as one <table>, a <tbody> per page group with the header rows repeated at its top;
  - charts drawn as SVG from their data (charts_svg), with a values table;
  - diagrams as ordered steps or boxes, images from the PDF's own files, KPI tiles;
  - a long report as one web page per section (a section is never split over two pages), each
    with its title, description, canonical address and JSON-LD (WebPage, Report, and a Dataset
    for every chart and table, pointing at that block on that page), plus report.md (charts as
    fenced `chart` data blocks), a CSV per chart and table, and figures.json / figures.csv.

The site shell (header, footer, sidebar, hero, theme) is the one the current web edition uses.
"""

from __future__ import annotations

import contextvars
import copy
import csv
import io
import json
import logging
import math
import re

from markupsafe import Markup

from app.render import charts_svg, cutouts
from app.render import crawl_v2
from app.render import site
from app.render.site import (ORIGIN_PLACEHOLDER, REPORT_TYPE_TITLE, WEB_CSS, disclaimer_html,
                             page_css, powered_by_html, report_base_path)
from app.render import theme as theming
from app.v2 import docmeta
from app.v2.pieces import cut_out

log = logging.getLogger(__name__)

# A report of at most this many PDF pages is one web page; a longer one has a page per section.
SINGLE_PAGE_MAX_PAGES = 6
PARA_ROLES = ("paragraph", "note", "footnote", "caption", "quote", "disclaimer", "label")
STEP_KINDS = ("process_steps", "flowchart", "timeline", "value_chain", "cycle")
SHOWN_NOWHERE = ("header_footer", "decoration")
# names the bundle uses itself: a section's page never takes one
RESERVED = {"data", "images", "report", "source", "figures", "fonts", "index"}
GALLERY_KINDS = ("logo", "icon", "product_photo", "photo", "illustration", "qr_code", "other_image")
# the same picture file printed on this many pages or more is page furniture (a running logo, a
# footer band): it is shown nowhere, as the page's header and footer aren't
RUNNING_PICTURE_PAGES = 3
RUNNING_SIZE_SLACK = 0.05  # ... at one size: its width and height within this share (or 2 points) of each other
LIGHT_PICTURE = 0.8       # a picture whose drawn pixels average this light (0-1), on a see-through
LIGHT_SEE_THROUGH = 0.05  # ground covering at least this share of it, is drawn on the dark hero colour


# ------------------------------------------------------------------ the document, made regular
#
# The renderer reads the document assemble.py writes (app/v2/assemble.py): text as elements
# {"runs", "ids"}; a `page_marker` block where each page starts (`again`: the page began in the
# section before); a paragraph's `breaks` [{"at", "page"}] where it carries on over a page; a list
# item's, a table page group's or a chart note's `page_start` where a page starts inside them;
# chart `categories` and `series` entries with points naming them by index and their value by
# `figure`; image blocks with the PDF's own picture files in `images`. normalise() turns all of it
# into one shape for the templates (and, leniently, also takes plain runs, label-named points,
# tables without page groups and documents without page markers).


def _runs(x) -> list[dict]:
    return charts_svg.as_runs(x)


def _plain(runs, figures: dict) -> str:
    return charts_svg.plain(runs, figures)


_WORDY = re.compile(r"[^\W\d_]{3,}")
_ROMAN = re.compile(r"^(?=[ivxlc]+$)(c{0,3}|cd|dc{0,3}|xc)?(x{0,3}|xl|lx{0,3}|ix)?(i{0,3}|iv|vi{0,3}|ix)?$")


def weak_name(text: str | None) -> bool:
    """A heading that names nothing to a reader: no word in it ("001", "02.", "•", "IV"), or empty.
    A contents entry or a web page's title needs a real name in its place (chapter_names)."""
    t = " ".join((text or "").split()).strip(" .:-–—·•|/#()[]")
    letters = sum(c.isalpha() for c in t)
    return not t or (not _WORDY.search(t) and letters < 3) or bool(_ROMAN.match(t.replace(".", "").lower()))


def chapter_name(doc: dict, s: dict) -> str | None:
    """The name written for a section whose own heading names nothing (app.v2.build.name_chapters,
    kept in the document as chapter_names: {section id: name}), if any."""
    got = (doc.get("chapter_names") or {}).get(str(s.get("id")))
    return " ".join(got.split()) if isinstance(got, str) and got.strip() else None


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:60].rstrip("-") or "section"


def _page_of(b: dict) -> int | None:
    return (b.get("source") or {}).get("page")


def _start_page(x: dict) -> int | None:
    """The page that starts at this item, group or note (assemble's `page_start` marker)."""
    ps = x.get("page_start")
    return ps.get("page") if isinstance(ps, dict) else ps if isinstance(ps, int) else None


def _reps(marker: object) -> list[list[dict]]:
    """The lines a page marker carries that the page prints again ("4. Investments (Contd.)"): shown
    on that page, quietly, as its marker's line (a running line of page furniture, `chrome`, never)."""
    reps = marker.get("repeats") if isinstance(marker, dict) else None
    return [r for r in (_runs(x) for x in reps or [] if isinstance(x, dict) and not x.get("chrome")) if r]


def bundle_path(key: str | None) -> str | None:
    """Where one of the PDF's own picture files sits in the report's bundle."""
    if not key:
        return None
    key = str(key).lstrip("/")
    return key if key.startswith("images/") else "images/" + key.rsplit("/", 1)[-1]


# the running pictures of the document being normalised (normalise sets them; safe across threads)
_RUNNING: contextvars.ContextVar[frozenset] = contextvars.ContextVar("v2_running_pictures", default=frozenset())


def _pics(x: dict, alt: str = "") -> list[dict]:
    """The PDF's own pictures an element carries (a logo in a card, an icon on a tile), less the
    pictures that run on page after page."""
    out: list[dict] = []
    for im in x.get("images") or []:
        f = im.get("file") if isinstance(im, dict) else im
        box = im.get("bbox") if isinstance(im, dict) else None
        if not f or str(f) in _RUNNING.get():
            continue
        # the same picture drawn again over itself (a PDF that stacks one picture two or three
        # times) is shown once; set again beside itself (two bottles of one pack side by side,
        # overlapping a little), it shows twice, as printed
        if any(o["key"] == f and _over_itself(o.get("bbox"), box) for o in out):
            continue
        out.append({"file": bundle_path(f), "key": f, "alt": alt, "bbox": box})
    return out


def _over_itself(a, b) -> bool:
    """Two placements of one picture lying over each other: at least half of the smaller under the
    other (either box unknown: assume so)."""
    if not a or not b:
        return True
    inter = cutouts._area(cutouts._inter(a, b))
    return inter > 0 and inter >= 0.5 * min(cutouts._area(a), cutouts._area(b))


def _overlap(a, b) -> bool:
    """Two boxes overlapping (either unknown: assume they do)."""
    if not a or not b:
        return True
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def running_pictures(doc: dict) -> set[str]:
    """Picture files the document shows on RUNNING_PICTURE_PAGES pages or more at one size (within
    RUNNING_SIZE_SLACK): a running logo, a footer band — page furniture, printed alike on every page.
    A photo printed again at other sizes — a business's picture on the overview page, in a column of
    the strategy page and full size on its own page — is that page's content each time, never furniture.
    (A placement whose box isn't known counts at any size.)"""
    places: dict[str, list[tuple]] = {}

    def walk(x, page):
        if isinstance(x, dict):
            for im in x.get("images") or []:
                f = im.get("file") if isinstance(im, dict) else im
                if f:
                    bb = im.get("bbox") if isinstance(im, dict) else None
                    size = (float(bb[2]) - float(bb[0]), float(bb[3]) - float(bb[1])) if bb and len(bb) == 4 else None
                    places.setdefault(str(f), []).append((page, size))
            for v in x.values():
                if isinstance(v, (dict, list)):
                    walk(v, page)
        elif isinstance(x, list):
            for v in x:
                walk(v, page)
    for s in doc.get("sections") or []:
        for b in s.get("blocks") or []:
            walk(b, _page_of(b))

    def alike(a, b) -> bool:
        return a is None or b is None or all(abs(u - v) <= max(RUNNING_SIZE_SLACK * max(u, v), 2.0) for u, v in zip(a, b))
    out = set()
    for f, ps in places.items():
        if len({p for p, _ in ps}) < RUNNING_PICTURE_PAGES:
            continue
        if any(len({p for p, s in ps if alike(s, size)}) >= RUNNING_PICTURE_PAGES for _, size in ps):
            out.add(f)
    return out


# The PDF's own logo, for the site header when the workspace uploaded none. A mark sits in the top
# band of its page (elements.FURNITURE_BAND, the band running headers sit in) and is narrower than
# LOGO_MAX_WIDTH of the page: a picture across the top of every page is a banner, not a mark.
LOGO_MAX_WIDTH = 0.5
# what the labeller calls a page's content pictures: a picture it labelled so is never the mark
CONTENT_PICTURE_KINDS = ("product_photo", "photo", "illustration", "qr_code")


def pdf_logo(doc: dict, pieces=None) -> dict | None:
    """The picture the PDF itself carries as its logo ({"key", "xref"}), or None (the header shows
    the company's name). Either a picture the labeller called a logo, in an image block of its own
    (one picture, the only logo of its page: a page of several is a set of brands) at the top of its
    page; or the same picture set at the top of RUNNING_PICTURE_PAGES pages or more (a running mark,
    the pages' furniture, which the labelled pages' pieces show even where no block holds it). Of
    several, the one on the most pages, then the first the reader meets. `doc`: the v2 document as
    assembled (before normalise); `pieces`: the labelled pages (or pieces.py's pages), optional."""
    from app.render.elements import FURNITURE_BAND, frame_strip
    size = {p.get("page"): (float(p.get("width") or 0), float(p.get("height") or 0)) for p in doc.get("pages") or []}
    for lp in pieces if isinstance(pieces, list) else []:
        if isinstance(lp, dict) and lp.get("page") and lp.get("width") and lp.get("height"):
            size.setdefault(lp["page"], (float(lp["width"]), float(lp["height"])))

    def at_top(page, bbox) -> bool:
        W, H = size.get(page) or (0.0, 0.0)
        if not bbox or len(bbox) != 4 or W <= 0 or H <= 0:
            return False
        b = tuple(float(v) for v in bbox)
        return ((b[1] + b[3]) / 2 <= FURNITURE_BAND * H and b[2] - b[0] <= LOGO_MAX_WIDTH * W
                and not frame_strip(b, W, H))

    # one picture is one content (its digest): the same picture placed again may have its own file
    same: dict[str, str] = {}
    placed: dict[str, dict] = {}            # picture -> {"key", "xref", "top": {page: y}}
    pp = cutouts.page_pieces(pieces) if pieces else {}
    for n, lst in pp.items():
        for p in lst:
            f = p.data.get("file") if p.kind == "image" else None
            if f:
                same.setdefault(str(f), str(p.data.get("sha1") or f))
    content: set[str] = set()
    logos: dict[int, list[tuple]] = {}      # page -> [(picture, its file ref)] of the blocks labelled a logo

    def place(f, page, bbox, xref=None) -> None:
        k = same.get(str(f), str(f))
        rec = placed.setdefault(k, {"key": str(f), "xref": xref, "top": {}})
        rec["xref"] = rec["xref"] or xref
        if page and at_top(page, bbox):
            rec["top"].setdefault(page, float(bbox[1]))

    for n, lst in pp.items():
        for p in lst:
            if p.kind == "image" and p.data.get("file"):
                place(p.data["file"], n, p.bbox, p.data.get("xref"))

    def walk(x, page):
        if isinstance(x, dict):
            for im in x.get("images") or []:
                f = im.get("file") if isinstance(im, dict) else im
                if f and not pp:
                    place(f, page, im.get("bbox") if isinstance(im, dict) else None,
                          im.get("xref") if isinstance(im, dict) else None)
            for v in x.values():
                if isinstance(v, (dict, list)):
                    walk(v, page)
        elif isinstance(x, list):
            for v in x:
                walk(v, page)
    for s in doc.get("sections") or []:
        for b in s.get("blocks") or []:
            n = _page_of(b)
            walk(b, n)
            if b.get("type") != "image":
                continue
            refs = [im for im in b.get("images") or [] if isinstance(im, dict) and im.get("file")]
            kinds = {same.get(str(im["file"]), str(im["file"])) for im in refs}
            if b.get("image_kind") in CONTENT_PICTURE_KINDS:
                content |= kinds
            elif b.get("image_kind") == "logo" and len(kinds) == 1 and n:
                logos.setdefault(n, []).append((next(iter(kinds)), refs[0]))

    found: dict[str, dict] = {}
    for n, marks in logos.items():
        if len({k for k, _ in marks}) != 1:
            continue
        k, ref = marks[0]
        if k not in content and at_top(n, ref.get("bbox")):
            rec = placed.setdefault(k, {"key": str(ref["file"]), "xref": ref.get("xref"), "top": {}})
            rec["top"].setdefault(n, float(ref["bbox"][1]))
            found[k] = rec
    for k, rec in placed.items():
        if k not in content and len(rec["top"]) >= RUNNING_PICTURE_PAGES:
            found[k] = rec
    if not found:
        return None
    best = min(found.values(), key=lambda r: (-len(r["top"]), min(r["top"]), r["top"][min(r["top"])]))
    return {"key": best["key"], "xref": best["xref"]}


PLAIN_PICTURE = 4.0       # a picture whose shades vary less than this (0-255, standard deviation) is a plain shape


def plain_picture(data: bytes) -> bool:
    """A picture of one flat colour (a grey box, a coloured band): a shape, no picture to show on
    its own."""
    try:
        from PIL import Image, ImageStat
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGBA")
            im.thumbnail((32, 32))
            alpha = im.getchannel("A")
            grey = im.convert("L")
            stat = ImageStat.Stat(grey, mask=alpha.point(lambda a: 255 if a > 128 else 0))
            if not (stat.count and stat.count[0] > 0 and stat.stddev[0] < PLAIN_PICTURE):
                return False
        with Image.open(io.BytesIO(data)) as im:
            return not cut_out(im)        # (a one-colour logo on a see-through ground is a picture)
    except Exception:  # noqa: BLE001 - an unreadable picture is shown as it is
        return False


SMOOTH_PICTURE = 1.0      # most neighbouring pixels of a picture with no detail differ by less than this (0-255)
SMOOTH_MOST = 5.0         # and three in four by less than this: a band, not a photo on a plain ground
WASH_OPAQUE = 128         # a picture with no pixel more opaque than this (alpha, 0-255) is a wash: a see-through tint
CARD_WORDS = 0.1          # another block's words covering this share of a pale card with no detail: it is their card
CARD_OPAQUE = 250         # (a card's pixels this opaque or more are measured; its soft edge and shadow are not)


def smooth_picture(data: bytes) -> bool:
    """A coloured band with no detail in it — a flat or graded bar, a chevron, a banner's ground: at
    a 64 x 64 sample its neighbouring pixels mostly differ by less than SMOOTH_PICTURE (and three in
    four by less than SMOOTH_MOST), and its commonest colour is no light paper (a product photo on
    white is no band)."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGBA").resize((64, 64))
            px = im.load()
    except Exception:  # noqa: BLE001 - an unreadable picture is shown as it is
        return False
    lum = lambda c: 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]  # noqa: E731
    diffs = []
    counts: dict[tuple, int] = {}
    for y in range(64):
        for x in range(64):
            a = px[x, y]
            if a[3] <= 128:
                continue
            q = (a[0] // 32, a[1] // 32, a[2] // 32)
            counts[q] = counts.get(q, 0) + 1
            for nx, ny in ((x + 1, y), (x, y + 1)):
                if nx < 64 and ny < 64 and px[nx, ny][3] > 128:
                    diffs.append(abs(lum(a) - lum(px[nx, ny])))
    if len(diffs) < 64:
        return False
    diffs.sort()
    top = max(counts, key=counts.get)
    paper = lum(tuple(v * 32 + 16 for v in top)) / 255 >= LIGHT_PICTURE
    return diffs[len(diffs) // 2] < SMOOTH_PICTURE and diffs[3 * len(diffs) // 4] < SMOOTH_MOST and not paper


def wash_picture(data: bytes) -> bool:
    """A see-through tint laid on the page — a pale panel's colour printed at a fraction of its
    strength: some of it is drawn, and none of it more opaque than WASH_OPAQUE. It has no picture
    of its own to show."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            lo, hi = im.convert("RGBA").getchannel("A").getextrema()
    except Exception:  # noqa: BLE001 - an unreadable picture is shown as it is
        return False
    return 0 < hi <= WASH_OPAQUE


def light_card(data: bytes) -> bool:
    """A pale card or bar with no detail in it: at a 64 x 64 sample, its commonest opaque colour light
    paper and nine in ten of its neighbouring opaque pixels differing by less than SMOOTH_MOST (a
    product photo on white has its product's detail: a tenth of it or more)."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGBA").resize((64, 64))
            px = im.load()
    except Exception:  # noqa: BLE001 - an unreadable picture is shown as it is
        return False
    lum = lambda c: 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]  # noqa: E731
    diffs = []
    counts: dict[tuple, int] = {}
    for y in range(64):
        for x in range(64):
            a = px[x, y]
            if a[3] < CARD_OPAQUE:
                continue
            q = (a[0] // 32, a[1] // 32, a[2] // 32)
            counts[q] = counts.get(q, 0) + 1
            for nx, ny in ((x + 1, y), (x, y + 1)):
                if nx < 64 and ny < 64 and px[nx, ny][3] >= CARD_OPAQUE:
                    diffs.append(abs(lum(a) - lum(px[nx, ny])))
    if len(diffs) < 64:
        return False
    diffs.sort()
    top = max(counts, key=counts.get)
    return lum(tuple(v * 32 + 16 for v in top)) / 255 >= LIGHT_PICTURE and diffs[9 * len(diffs) // 10] < SMOOTH_MOST


def band_under_words(b: dict, im: dict, pp: dict, data: bytes) -> bool:
    """A picture of no detail (a band, a banner's ground, a card's see-through tint) that another
    block's words are printed on: those words' backdrop, shown with them as text — never an empty
    bar or a pale square on its own."""
    n = _page_of(b)
    box = im.get("bbox")
    if not box or n not in pp or not data:
        return False
    mine = set(b.get("ids") or [])
    words = [p for p in pp[n] if p.kind == "text" and p.id not in mine and _real(p) and cutouts._centre_in(p, box)]
    if not words:
        return False
    # (a see-through wash under them — a pale card's tint — is their ground as much as a band is; so is
    # a pale card or bar of no detail they cover CARD_WORDS of)
    if smooth_picture(data) or wash_picture(data):
        return True
    cover = cutouts._union_area([p.bbox for p in words], tuple(box)) / max(cutouts._area(box), 1e-9)
    return cover >= CARD_WORDS and light_card(data)


ABUT = 2.0                # points: two pictures this close, edge to edge along the same side, are one picture


def _abutting(a, c) -> bool:
    """Two pictures printed edge to edge as one (a photo in two halves): the same top and bottom
    with their sides touching, or the same sides with their top and bottom touching."""
    same = lambda u, v: abs(u - v) <= ABUT  # noqa: E731
    side = same(a[1], c[1]) and same(a[3], c[3]) and (abs(a[2] - c[0]) <= ABUT or abs(c[2] - a[0]) <= ABUT)
    stack = same(a[0], c[0]) and same(a[2], c[2]) and (abs(a[3] - c[1]) <= ABUT or abs(c[3] - a[1]) <= ABUT)
    return side or stack


def join_pictures(doc: dict, pp: dict, pdf_bytes: bytes, images: dict) -> None:
    """A picture of the page's decoration printed edge to edge with an image block's picture (the
    other half of a photo) is shown with it, as one picture laid out as printed — never half a
    photo. Not one a cut shows, nor a plain shape. `images` gains its file."""
    deco = {p.get("page"): set(p.get("decoration_ids") or []) for p in doc.get("pages") or []}
    clips = {}
    for s in doc["sections"]:
        for b in s["blocks"]:
            c = b.get("cutout")
            if c and c.get("bbox"):
                clips.setdefault(c.get("page"), []).append(tuple(float(v) for v in c["bbox"].split(",")))
    src = None
    try:
        for s in doc["sections"]:
            for b in s["blocks"]:
                n = _page_of(b)
                if b["type"] != "image" or b.get("cutout") or not b.get("files") or n not in pp:
                    continue
                if b.get("image_kind") in ("logo", "icon", "qr_code"):
                    continue
                for p in pp[n]:
                    if p.id not in deco.get(n, ()) or p.kind != "image" or not _real(p) or not p.data.get("file"):
                        continue
                    if str(p.data["file"]) in _RUNNING.get() or any(cutouts._area(cutouts._inter(p.bbox, c)) > 0 for c in clips.get(n, [])):
                        continue
                    if any(f.get("key") == p.data["file"] for f in b["files"]):
                        continue
                    if not any(f.get("bbox") and _abutting(tuple(f["bbox"]), p.bbox) for f in b["files"]):
                        continue
                    key = str(p.data["file"])
                    if key not in images:
                        if src is None:
                            import pymupdf
                            src = pymupdf.open(stream=pdf_bytes, filetype="pdf")
                        from app.v2 import pieces as v2pieces
                        got = v2pieces._image_file(src, int(p.data.get("xref") or 0)) if p.data.get("xref") else None
                        if not got:
                            continue
                        images[key] = got[0]
                    # (each half is the part of its picture the page shows: it fills its place, as printed)
                    b["files"].append({"file": bundle_path(key), "key": key, "alt": b.get("alt") or "", "bbox": list(p.bbox)})
                    for f in b["files"]:
                        f["fit"] = "slice"
                    b["files"].sort(key=lambda f: ((f.get("bbox") or [0, 0])[1], (f.get("bbox") or [0, 0])[0]))
    finally:
        if src is not None:
            src.close()


FRAME_SHARE = 3.0         # a frame picture is at most this many times the area of the photo it holds


def frame_pictures(doc: dict, pp: dict, images: dict) -> None:
    """A frame the PDF draws round each photo of a row — one picture file (a plate, a ring) placed once
    per photo, each photo inside its copy — is shown with every photo it holds, under it, as printed:
    pieces.py sets aside the copies a photo covers (covered_copy), so only the copy a label happened to
    give a photo showed. A copy holds one photo of an image block (inside it, the copy no more than
    FRAME_SHARE of its area); the file must be placed round two photos or more. Not one a cut shows."""
    blocks = [b for s in doc["sections"] for b in s["blocks"]]
    for n, page in pp.items():
        mine = [b for b in blocks if _page_of(b) == n and b["type"] == "image" and not b.get("cutout") and b.get("files")]
        if not mine:
            continue
        pics = [p for p in page if p.kind == "image" and p.data.get("file") and not p.data.get("plain")]
        holds: dict = {}
        for f in pics:
            inner = [q for q in pics if q is not f and _real(q) and cutouts._inside(q.bbox, f.bbox, 1.0)
                     and cutouts._area(f.bbox) <= FRAME_SHARE * cutouts._area(q.bbox)]
            if len(inner) == 1:
                holds[f.id] = (f, inner[0])
        by_file: dict = {}
        for f, q in holds.values():
            by_file.setdefault(str(f.data["file"]), []).append((f, q))
        for key, pairs in by_file.items():
            if len(pairs) < 2 or key not in images:
                continue
            for f, q in pairs:
                b = next((o for o in mine if any(x.get("bbox") and cutouts._same(tuple(x["bbox"]), q.bbox, 1.0) for x in o["files"])), None)
                if b is None or any(x.get("key") == key for x in b["files"]):
                    continue
                b["files"].insert(0, {"file": bundle_path(key), "key": key, "alt": "", "bbox": list(f.bbox)})


def light_picture(data: bytes) -> bool:
    """A picture drawn in light colours on a see-through ground (a white logo made for a dark
    band): invisible on a light page, so it is shown on a dark ground."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGBA")
            im.thumbnail((64, 64))
            px = list(im.getdata())
    except Exception:  # noqa: BLE001 - an unreadable picture is shown as it is
        return False
    drawn = [(r, g, b) for r, g, b, a in px if a > 128]
    if not drawn or len(drawn) > (1 - LIGHT_SEE_THROUGH) * len(px):
        return False
    lum = sum(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in drawn) / (255 * len(drawn))
    return lum >= LIGHT_PICTURE


def _list_tree(items: list[dict], page: int | None) -> list[dict]:
    """A list's items (each with its level, 1 = top) as nested items."""
    root: list[dict] = []
    stack: list[tuple[int, list]] = [(0, root)]
    for it in items or []:
        lvl = max(1, int(it.get("level") or 1))
        node = {"runs": _runs(it.get("runs") if "runs" in it else it), "page": it.get("page") or _page_of(it) or page,
                "start": _start_page(it), "reps": _reps(it.get("page_start")), "anchor": None, "children": [],
                "ordered": bool(it.get("ordered")),
                "marker": _runs(it.get("marker")), "pics": _pics(it)}
        while len(stack) > 1 and stack[-1][0] >= lvl:
            stack.pop()
        stack[-1][1].append(node)
        stack.append((lvl, node["children"]))
    return root


def _flat(tree: list[dict]):
    for n in tree:
        yield n
        yield from _flat(n["children"])


def _cell(c) -> dict:
    if isinstance(c, dict):
        out = {"runs": _runs(c.get("runs")), "colspan": int(c.get("colspan") or 1), "pics": _pics(c)}
    else:
        out = {"runs": _runs(c), "colspan": 1, "pics": []}
    # a cell of words (no figure, or a phrase around one) is set as text: left, wrapping in its
    # column, never one long line pushing the table past the page
    words = " ".join(r.get("t", "") for r in out["runs"] if "t" in r).split()
    out["tl"] = not any("f" in r for r in out["runs"]) and bool(words) or len(words) > 2
    return out


def _table(b: dict) -> dict:
    groups = b.get("page_groups")
    if not groups:          # (a table on one page: one group)
        groups = [{"page": _page_of(b), "header_rows": b.get("header_rows") or [], "rows": b.get("rows") or []}]
    out = []
    for g in groups:
        rows = []
        for r in g.get("rows") or []:
            cells = r.get("cells") if isinstance(r, dict) else r
            label = _runs(r["label"]) if isinstance(r, dict) and r.get("label") is not None else None
            rows.append({"label": label, "cells": [_cell(c) for c in cells or []]})
        out.append({"page": g.get("page"), "start": _start_page(g),
                    "header_rows": [[_cell(c) for c in (r.get("cells") if isinstance(r, dict) else r) or []]
                                    for r in g.get("header_rows") or []],
                    "rows": rows, "caption": _runs(g.get("caption")), "rep_lines": _reps(g.get("page_start")),
                    "notes": [_runs(n) for n in g.get("notes") or []], "anchor": None, "marker": False})
    width = int(b.get("columns") or 0) if isinstance(b.get("columns"), int) else 0
    for g in out:
        for r in g["header_rows"]:
            width = max(width, sum(c["colspan"] for c in r))
        for r in g["rows"]:
            width = max(width, (1 if r["label"] is not None else 0) + sum(c["colspan"] for c in r["cells"]))
    for g in out:
        # a header row narrower than the table (no cell over the row names) starts with an empty corner
        g["header_rows"] = [{"pad": width - sum(c["colspan"] for c in r), "cells": r} for r in g["header_rows"]]
    b["page_groups"] = out
    b["ncols"] = max(width, 1)
    b["row_headers"] = b.get("row_headers", True)
    # the caption: the table's own, else its first page's (a caption printed again over a later
    # page's part is shown at that part)
    b["caption"] = _runs(b.get("caption")) or (out[0]["caption"] if out else [])
    if out and not _runs(b.get("caption")):
        out[0]["caption"] = []
    # a unit the PDF prints is text (runs); a unit name worked out for the figures ("crore") is only
    # the table's data-unit, never a line of text the PDF doesn't print
    unit = b.get("unit")
    b["data_unit"] = unit if isinstance(unit, str) else ""
    b["unit"] = _runs(unit) if not isinstance(unit, str) else []
    return b


def _node(n) -> dict:
    if not isinstance(n, dict):
        n = {"runs": n}
    return {"id": n.get("id"), "index": n.get("index"), "title": _runs(n.get("title")),
            "runs": _runs(n.get("runs") if "runs" in n else n.get("text")),
            "items": [_runs(i) for i in n.get("items") or []], "level": int(n.get("level") or 1), "pics": _pics(n)}


def _diagram(b: dict) -> dict:
    kind = b.get("diagram_kind") or "other_diagram"
    nodes = [_node(n) for n in b.get("nodes") or []]
    b["nodes"] = nodes
    if kind in STEP_KINDS:
        b["layout"] = "steps"
    elif kind == "org_chart" and len({n["level"] for n in nodes}) > 1:
        b["layout"] = "tree"
        b["tree"] = _list_tree([{"runs": n["runs"] or n["title"], "level": n["level"]} for n in nodes], None)
    else:
        b["layout"] = "boxes"

    def find(ref):
        for k, n in enumerate(nodes):
            if ref is not None and (ref == n["id"] or ref == n["index"]):
                return k
        return ref if isinstance(ref, int) and not isinstance(ref, bool) and 0 <= ref < len(nodes) else None
    edges = []
    for e in b.get("edges") or []:
        if not isinstance(e, dict):
            continue
        a, z = find(e.get("from")), find(e.get("to"))
        if a is not None and z is not None:
            edges.append({"a": a, "z": z, "from": nodes[a]["title"] or nodes[a]["runs"],
                          "to": nodes[z]["title"] or nodes[z]["runs"], "label": _runs(e.get("label"))})
    # connections that branch out as a tree (a board over its committees, a group over its
    # businesses) are drawn as that tree, nested lists in the nodes' order
    tree = _edge_tree(nodes, edges) if kind != "cycle" else None
    if tree is not None:
        b["layout"], b["tree"] = "tree", tree
        edges = [e for e in edges if e["label"]]
    # connections are listed in words where the order of the steps doesn't already say them: a
    # labelled connection, or one that isn't simply "this step to the next"
    chain = b["layout"] == "steps" and all(e["z"] == e["a"] + 1 or (kind == "cycle" and e["z"] == 0) for e in edges)
    b["edge_list"] = edges if edges and (any(e["label"] for e in edges) or not chain) else []
    b["title"] = _runs(b.get("title"))
    b["texts"] = [_runs(t) for t in b.get("texts") or []]
    # (its words as its parts, each part's name and what it says: the text a cut diagram carries)
    b["parts"] = [{"label": _runs(p.get("label")), "text": [x for x in (_runs(t) for t in p.get("text") or []) if x]}
                  for p in b.get("parts") or [] if isinstance(p, dict)]
    b["parts"] = [p for p in b["parts"] if p["label"] or p["text"]]
    return b


def _edge_tree(nodes: list[dict], edges: list[dict]) -> list[dict] | None:
    """The nodes as a tree when the connections make one that branches (every node with at most
    one node over it, no loops, some node over two or more): [{"node", "children"}], roots and
    children in the nodes' order. None otherwise."""
    parent: dict[int, int] = {}
    for e in edges:
        if e["a"] == e["z"] or parent.get(e["z"], e["a"]) != e["a"]:
            return None
        parent[e["z"]] = e["a"]
    kids: dict[int, list[int]] = {}
    for z, a in parent.items():
        kids.setdefault(a, []).append(z)
    if not any(len(v) >= 2 for v in kids.values()):
        return None
    for k in range(len(nodes)):                 # no loops
        seen, x = set(), k
        while x in parent:
            if x in seen:
                return None
            seen.add(x)
            x = parent[x]

    def build(k: int) -> dict:
        return {"node": nodes[k], "runs": nodes[k]["runs"] or nodes[k]["title"],
                "children": [build(z) for z in sorted(kids.get(k, []))]}
    return [build(k) for k in range(len(nodes)) if k not in parent]


def _chart_axis_caption(b: dict, figures: dict) -> str:
    """Identify an untitled group's member by its one identifier centered below its category labels."""
    if b["title"] or not b.get("chart_group") or not b.get("points") or len(b["texts"]) != 1:
        return ""

    def figure(runs):
        return figures.get(runs[0].get("f"), {}) if len(runs) == 1 else {}

    caption = figure(b["texts"][0])
    if caption.get("kind") != "identifier" or caption.get("role") != "chart_axis":
        return ""
    src = caption.get("source") or {}
    label = src.get("bbox")
    categories = [(figure(_runs(c)).get("source") or {}) for c in b.get("categories") or []]
    boxes = [c["bbox"] for c in categories if c.get("page") == src.get("page") and c.get("bbox")]
    if not label or len(boxes) < 2 or len(boxes) != len(b["categories"]):
        return ""
    left, right = min(r[0] for r in boxes), max(r[2] for r in boxes)
    bottom = max(r[3] for r in boxes)
    height = max(r[3] - r[1] for r in boxes)
    centered = abs((label[0] + label[2] - left - right) / 2) <= height
    return caption["raw"] if centered and 0 <= label[1] - bottom <= 2 * height else ""


def _chart(b: dict, figures: dict) -> dict:
    b["title"] = _runs(b.get("title"))
    b["unit"] = _runs(b.get("unit"))
    unit, title = _plain(b["unit"], figures), _plain(b["title"], figures)
    b["unit_shown"] = bool(unit) and unit not in title
    b["notes"] = [{"runs": _runs(n), "start": _start_page(n) if isinstance(n, dict) else None, "anchor": None,
                   "page": _page_of(n) if isinstance(n, dict) else None} for n in b.get("notes") or []]
    b["texts"] = [_runs(t) for t in b.get("texts") or []]
    b["axis_caption"] = _chart_axis_caption(b, figures)
    pics = _pics(b)
    key = b.get("image") or b.get("file") or (pics[0]["key"] if pics else None)
    b["image_key"] = key
    b["image"] = bundle_path(key)
    return b


def _image(b: dict, figures: dict) -> dict:
    b["caption"] = _runs(b.get("caption"))
    b["overlay"] = [_runs(o) for o in b.get("overlay") or []]
    b["alt"] = charts_svg.wordy(b.get("alt") or _plain(b["caption"], figures))
    files = _pics(b, b["alt"])
    if not files and (b.get("file") or b.get("image")):
        k = b.get("file") or b.get("image")
        files = [{"file": bundle_path(k), "key": k, "alt": b["alt"]}]
    b["files"] = files
    return b


GROUP_SCALE = 1.6         # a group of pictures is shown at most this many CSS px per PDF point
NEST_SLACK = 0.5          # points: a picture this little past another's edge is still held by it


def picture_group(files: list[dict]) -> dict | None:
    """Pictures of one image block (a product photo with its brand's logo badge) laid out as they sit
    on the page: {"w", "h", "items": [{"file", "x", "y", "w", "h"}]} in points from the group's
    top-left corner, for an SVG of the group that scales as one. None for a single picture or
    pictures without their places."""
    boxes = [im for im in files if im.get("bbox") and im["bbox"][2] > im["bbox"][0] and im["bbox"][3] > im["bbox"][1]]
    if len(files) < 2 or len(boxes) != len(files):
        return None
    x0 = min(im["bbox"][0] for im in boxes)
    y0 = min(im["bbox"][1] for im in boxes)
    x1 = max(im["bbox"][2] for im in boxes)
    y1 = max(im["bbox"][3] for im in boxes)
    items = [{"file": im["file"], "x": round(im["bbox"][0] - x0, 2), "y": round(im["bbox"][1] - y0, 2),
              "w": round(im["bbox"][2] - im["bbox"][0], 2), "h": round(im["bbox"][3] - im["bbox"][1], 2),
              "fit": im.get("fit")} for im in boxes]
    return {"w": round(x1 - x0, 2), "h": round(y1 - y0, 2), "max": round((x1 - x0) * GROUP_SCALE), "items": items}


def _nested(grp: dict) -> bool:
    """One picture of the group holds all the others (a photo set in its frame, a badge on a photo):
    the group is one picture, not a strip of them."""
    its = grp.get("items") or []

    def holds(a: dict, b: dict) -> bool:
        return (a["x"] <= b["x"] + NEST_SLACK and a["y"] <= b["y"] + NEST_SLACK
                and a["x"] + a["w"] >= b["x"] + b["w"] - NEST_SLACK and a["y"] + a["h"] >= b["y"] + b["h"] - NEST_SLACK)
    return len(its) > 1 and any(all(o is a or holds(a, o) for o in its) for a in its)


def group_share(grp: dict | None, page_w) -> float | None:
    """The share of its page's width (%) a group of pictures is printed at — a strip of them, which
    takes a row of pictures to itself. None for one picture set in another (_nested): it takes one
    place in the row, as the pictures beside it do."""
    if not grp or not page_w or _nested(grp):
        return None
    return round(min(100.0, 100.0 * grp["w"] / float(page_w)), 1)


def normalise(doc: dict) -> dict:
    """A copy of the document with every block in one regular shape, ids, slugs and each
    section's reading plan (where its page markers and anchors go)."""
    doc = copy.deepcopy(doc)
    token = _RUNNING.set(frozenset(running_pictures(doc)))
    try:
        return _normalise(doc)
    finally:
        _RUNNING.reset(token)


CAPTION_TYPES = ("heading", "caption", "label")


def place_captions(doc: dict, pp: dict, units: dict) -> None:
    """A panel's caption is read with its panel: a heading, caption or label block printed right under
    (or over) a unit cut from the page — across at least half of the narrower of the two, no further
    from it than two of its own lines — that the reading puts elsewhere, moves right after (or before)
    that unit. One already next to its unit stays."""
    for s in doc.get("sections") or []:
        blocks = s.get("blocks") or []
        for c in [b for b in blocks if (b.get("type") in CAPTION_TYPES or b.get("role") in CAPTION_TYPES)
                  and not b.get("taken_into") and b.get("type") != "page_marker" and not b.get("chart_group_head")]:
            n = _page_of(c)
            if n not in pp:
                continue
            on_page = {p.id: p for p in pp[n]}
            ws = [on_page[i] for i in c.get("ids") or [] if i in on_page and on_page[i].kind == "text"]
            if not ws:
                continue
            cb = cutouts._union([w.bbox for w in ws])
            line = max(w.bbox[3] - w.bbox[1] for w in ws)
            best = None
            for u in blocks:
                if u["id"] not in units or u.get("taken_into") or _page_of(u) != n or u is c:
                    continue
                ub = cutouts._union([p.bbox for p in units[u["id"]]["own"]])
                if not ub:
                    continue
                across = min(cb[2], ub[2]) - max(cb[0], ub[0])
                gap = max(cb[1] - ub[3], ub[1] - cb[3])
                if across >= 0.5 * min(cb[2] - cb[0], ub[2] - ub[0]) and -line <= gap <= 2 * line:
                    if best is None or gap < best[0]:
                        best = (gap, u, cb[1] >= ub[1])
            if best is None:
                continue
            gap, u, below = best
            # (a heading set over a unit heads what follows it, not the unit alone: only a caption or a
            # label printed over its panel names it; and a caption goes with its unit only when nothing
            # else of the page lies nearer it — a source line set under a heading stays with it)
            if not below and c.get("type") == "heading":
                continue
            near = [o for o in blocks if o is not c and o is not u and _page_of(o) == n and not o.get("taken_into")
                    and o.get("type") not in SHOWN_NOWHERE]
            ob = [cutouts._union([on_page[i].bbox for i in o.get("ids") or [] if i in on_page]) for o in near]
            if any(b and min(cb[2], b[2]) - max(cb[0], b[0]) > 0 and max(cb[1] - b[3], b[1] - cb[3]) < gap for b in ob):
                continue
            live = [o for o in blocks if not o.get("taken_into") and o.get("type") != "page_marker"]
            k, at = live.index(u), live.index(c)
            if (below and at == k + 1) or (not below and at == k - 1):
                continue
            blocks.remove(c)
            j = blocks.index(u)
            blocks.insert(j + 1 if below else j, c)


# ------------------------------------------------------------------ cards: groups printed side by side
#
# A page that sets its groups side by side — a heading over its words and pictures in a column of its
# own (a business per column), or pictures each over its caption (a grid of products) — is shown so:
# each group one card, the cards of a printed row in one row, as wide as printed, in the page's order
# (fewer to a row only where the screen is narrower). card_groups() (before normalise) finds them in
# the blocks; plan_cards() (after the reading plan is made) lays the plan's items out in those rows.

CARD_PROSE = 90           # a card holds at most this many words of running text (a column of prose is no card)
CARD_ALONG = 0.5          # cards side by side share at least this much of the shorter one's height
CARD_SLACK = 2.0          # points: a picture this little past its heading's top still lies above it
CARD_OVER = 0.1           # a photo the labels set aside overlaps another card by at most this share of itself
CARD_NEAR = 2.0           # ... and ends at most this many of its heading's heights above the heading


def _block_box(b: dict, on_page: dict, units: dict) -> tuple | None:
    """Where a block is printed on its page: its cut's pieces, else its own."""
    u = units.get(b["id"])
    ps = u["own"] if u else [on_page[i] for i in b.get("ids") or [] if i in on_page]
    return cutouts._union([p.bbox for p in ps]) if ps else None


def _side_by_side(a, b) -> bool:
    """Box `b` stands right of box `a`, in one row with it: each one's middle lies beyond the other's
    edge (pictures' boxes reach a little into their neighbours'), and they share CARD_ALONG of the
    shorter one's height."""
    along = min(a[3], b[3]) - max(a[1], b[1])
    return (b[0] + b[2]) / 2 > a[2] and (a[0] + a[2]) / 2 < b[0] and along >= CARD_ALONG * min(a[3] - a[1], b[3] - b[1])


def _card_rows(boxes: list) -> list[list[int]]:
    """Consecutive boxes in rows: each box right of the one before it starts or joins that row."""
    rows: list[list[int]] = []
    for k, bx in enumerate(boxes):
        if rows and bx and boxes[rows[-1][-1]] and _side_by_side(boxes[rows[-1][-1]], bx):
            rows[-1].append(k)
        else:
            rows.append([k])
    return rows


UNSEEN_DIFF = 24          # a pixel changes when a picture is taken away: one of its colours moves this much (0-255)
UNSEEN_SHARE = 0.05       # a picture whose place changes in less than this share when it is taken away shows nothing


def _translucent_contrast(pdf, xref: int) -> int | None:
    """Colour-change threshold for a picture whose painted pixels are all translucent."""
    import pymupdf
    try:
        kind, ref = pdf.xref_get_key(xref, "SMask")
        if kind != "xref":
            return None
        # Sample the mask at a fixed size, including any PDF colour decoding, without constructing
        # a full-resolution pixmap. The page is appended only to this temporary in-memory document.
        page = pdf.new_page(width=64, height=64)
        page.insert_image(page.rect, xref=int(ref.split()[0]), keep_proportion=False)
        mask = page.get_pixmap(colorspace=pymupdf.csGRAY).samples
    except Exception:  # noqa: BLE001 - no reliable mask: retain the usual opaque-picture threshold
        return None
    peak = max(mask, default=0)
    if not 0 < peak <= WASH_OPAQUE:
        return None
    painted = len(mask) - mask.count(0)
    return round(UNSEEN_DIFF * sum(mask) / (255 * painted))


_RGB_HISTOGRAM_BATCH_PIXELS = 65_536


def _rgb_change_counts(was: bytes, now: bytes) -> list[int]:
    """Histogram of the largest absolute RGB-channel difference at each pixel."""
    from PIL import Image, ImageChops

    # A histogram ignores pixel position. Bounded strips keep temporary images small even when
    # a PDF placement spans an unusually large page. Unchanged strips go straight into bin zero.
    step = 3 * _RGB_HISTOGRAM_BATCH_PIXELS
    counts = [0] * 256
    for start in range(0, len(was), step):
        before, after = was[start:start + step], now[start:start + step]
        pixels = len(before) // 3
        if before == after:
            counts[0] += pixels
            continue
        size = (pixels, 1)
        a = Image.frombytes("RGB", size, before)
        b = Image.frombytes("RGB", size, after)
        red, green, blue = ImageChops.difference(a, b).split()
        batch = ImageChops.lighter(ImageChops.lighter(red, green), blue).histogram()
        if len(was) <= step:
            return batch
        for delta, count in enumerate(batch):
            counts[delta] += count
    return counts


def picture_seen(pdf_bytes: bytes | None, n: int, p) -> bool:
    """Whether page `n` shows picture piece `p`: its place drawn with it and drawn without it (its file
    blanked) differ in UNSEEN_SHARE of it or more. A picture the page clips away shows nothing (a
    form's frame can hold a picture wider than itself, or packs stacked one behind the other: only
    what lies inside it is printed). Can't tell (no PDF at hand, a turned page): seen."""
    xref = int((p.data or {}).get("xref") or 0)
    if not pdf_bytes or not xref:
        return True
    try:
        import pymupdf
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as a, pymupdf.open(stream=pdf_bytes, filetype="pdf") as b:
            if a[n - 1].rotation:
                return True
            clip = pymupdf.Rect(p.bbox) & a[n - 1].rect
            if clip.is_empty:
                return False
            was = a[n - 1].get_pixmap(clip=clip, dpi=72, alpha=False).samples
            cutouts._blank_image(b, xref)
            now = b[n - 1].get_pixmap(clip=clip, dpi=72, alpha=False).samples
            if len(was) != len(now) or len(was) < 3:
                return True
            if was == now:
                return False
            counts = _rgb_change_counts(was, now)
            total = len(was) // 3
            if sum(counts[UNSEEN_DIFF + 1:]) >= UNSEEN_SHARE * total:
                return True
            # A printed reflection can be faint everywhere. Calibrate its colour change to the
            # opacity of its ink, keeping the same minimum area so a clipped edge stays out.
            contrast = _translucent_contrast(a, xref)
            return contrast is not None and sum(counts[contrast + 1:]) >= UNSEEN_SHARE * total
    except Exception:  # noqa: BLE001 - can't tell: seen
        return True


COMPOSED_PAGE_SHARE = 0.03  # a picture covering at least this share of its page is looked at as a composition
COMPOSED_LAYERS = 0.05      # other shapes and pictures printed on or under it covering this share of it
COMPOSED_DIFF = 48          # a pixel whose colour the page prints this far (of 255) from the file's ...
COMPOSED_SHARE = 0.12       # ... over this share of the picture: the page prints something else than the file
COMPOSED_SIDE = 240         # pixels on the longer side the picture and its place on the page are compared at
COMPOSED_KINDS_NOT = ("logo", "icon", "qr_code")
COMPOSED_SEE_THROUGH = 0.15  # the file is see-through over at least this share of it: shaped to be laid on something


def _layers_on(p, page: list) -> float:
    """The share of picture `p` other pictures and filled shapes of its page are printed on or
    under: a frame or panel holding the whole picture (its ground, hidden where the picture is
    opaque) doesn't count, nor do plain shapes, hidden layers or covered copies."""
    box = tuple(p.bbox)
    boxes = []
    for q in page:
        if q is p or q.kind not in ("image", "drawing"):
            continue
        if q.kind == "image" and (not _real(q) or q.data.get("covered_copy") or q.data.get("hidden")):
            continue
        if q.kind == "drawing" and not q.data.get("fill"):
            continue
        if cutouts._inside(box, q.bbox, 1.0):
            continue
        inter = cutouts._inter(q.bbox, box)
        if cutouts._area(inter) > 0:
            boxes.append(inter)
    return cutouts._union_area(boxes, box) / max(cutouts._area(box), 1e-9) if boxes else 0.0


def printed_unlike_file(src, n: int, p, data: bytes, words: list) -> bool:
    """Whether page `n` prints picture piece `p` unlike its own file: a see-through file
    (COMPOSED_SEE_THROUGH) laid on a coloured shape that shows through it, with other pictures and
    shapes printed over it (a cover's collage cut out in the company's mark). The page's place of the picture and the file
    drawn on white differ by COMPOSED_DIFF in COMPOSED_SHARE of it or more; the words printed
    there (`words`, shown as text) are left out of the comparison. Can't tell: False."""
    try:
        import io
        import pymupdf
        from PIL import Image, ImageChops, ImageDraw
        page = src[n - 1]
        if page.rotation:
            return False
        clip = pymupdf.Rect(p.bbox) & page.rect
        if clip.is_empty or clip.width < 1 or clip.height < 1:
            return False
        zoom = COMPOSED_SIDE / max(clip.width, clip.height)
        pix = page.get_pixmap(clip=clip, matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        printed = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        with Image.open(io.BytesIO(data)) as im:
            # (only a file shaped to be laid on something — a cut-out collage, see-through over
            # COMPOSED_SEE_THROUGH of it — is a composition's part: an opaque photo the page crops
            # into a smaller frame shows its file, as before)
            alpha = im.convert("RGBA").getchannel("A").resize((64, 64))
            if sum(alpha.histogram()[:128]) < COMPOSED_SEE_THROUGH * 64 * 64:
                return False
            # (the file as it lies in its whole box; the part the page cuts off is not compared)
            full = (p.bbox[2] - p.bbox[0], p.bbox[3] - p.bbox[1])
            sx, sy = pix.width / max(clip.width, 1e-9), pix.height / max(clip.height, 1e-9)
            fw, fh = max(1, round(full[0] * sx)), max(1, round(full[1] * sy))
            rgba = im.convert("RGBA").resize((fw, fh))
        ox, oy = round((clip.x0 - p.bbox[0]) * sx), round((clip.y0 - p.bbox[1]) * sy)
        rgba = rgba.crop((ox, oy, ox + pix.width, oy + pix.height))
        own = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        own.alpha_composite(rgba)
        diff = ImageChops.difference(printed, own.convert("RGB")).split()
        delta = ImageChops.lighter(ImageChops.lighter(diff[0], diff[1]), diff[2])
        mask = Image.new("L", delta.size, 255)
        draw = ImageDraw.Draw(mask)
        for w in words:
            r = (pymupdf.Rect(w.bbox) & clip)
            if not r.is_empty:
                draw.rectangle([(r.x0 - clip.x0) * sx, (r.y0 - clip.y0) * sy, (r.x1 - clip.x0) * sx, (r.y1 - clip.y0) * sy], fill=0)
        counts = delta.histogram(mask=mask)
        total = sum(counts)
        return total > 0 and sum(counts[COMPOSED_DIFF + 1:]) >= COMPOSED_SHARE * total
    except Exception:  # noqa: BLE001 - can't tell: its own file, as before
        return False


def composed_pictures(doc: dict, pp: dict, pdf_bytes: bytes | None, images: dict | None) -> list[str]:
    """Image blocks whose picture the page prints as a composition rather than as its file
    (printed_unlike_file): a picture of COMPOSED_PAGE_SHARE of its page or more, with other
    pictures or filled shapes laid on or under COMPOSED_LAYERS of it. Such a block is marked
    `printed_look` and cut as printed (plan_units, cutouts.cut(whole=True)), never shown as its
    bare file: the file alone changes the look (a cover's product collage without the shape
    it is clipped into, the photos and arrows laid over it). Returns the blocks' ids."""
    if not pdf_bytes or not images:
        return []
    out: list[str] = []
    src = None
    try:
        for s in doc.get("sections") or []:
            for b in s.get("blocks") or []:
                n = _page_of(b)
                if b.get("type") != "image" or b.get("image_kind") in COMPOSED_KINDS_NOT or n not in pp:
                    continue
                page = pp[n]
                on_page = {q.id: q for q in page}
                pics = [on_page[i] for i in b.get("ids") or [] if i in on_page and on_page[i].kind == "image"
                        and _real(on_page[i]) and on_page[i].data.get("file")
                        and not on_page[i].data.get("covered_copy") and not on_page[i].data.get("hidden")]
                if not pics:
                    continue
                p = max(pics, key=lambda q: cutouts._area(q.bbox))
                page_area = max(q.bbox[2] for q in page) * max(q.bbox[3] for q in page)
                if cutouts._area(p.bbox) < COMPOSED_PAGE_SHARE * max(page_area, 1e-9):
                    continue
                if _layers_on(p, page) < COMPOSED_LAYERS:
                    continue
                data = images.get(str(p.data["file"]))
                if not data:
                    continue
                if src is None:
                    import pymupdf
                    src = pymupdf.open(stream=pdf_bytes, filetype="pdf")
                words = [q for q in page if q.kind == "text"]
                if printed_unlike_file(src, n, p, data, words):
                    b["printed_look"] = True
                    out.append(b["id"])
    finally:
        if src is not None:
            src.close()
    return out


def page_looks(doc: dict, pp: dict) -> list[str]:
    """Pages read from their picture (no text layer: a cover whose title is drawn as outlines) whose
    look is the page's own pictures laid out with drawn shapes — photos clipped into a shape, the
    title's lettering, rules — rather than one page-sized scan. The image block holding the page's
    pictures is marked `page_look`: the ids of everything the page prints that no other block shows
    (its pictures, its drawn shapes; never its header or footer, nor a ground under the whole page).
    plan_units cuts that area from the page as printed (cutouts.cut(whole=True)), so the clipping and
    the drawn lettering are kept, and _scan_plan makes the words read from the picture that cut's text
    layer, as for a scanned slide. The picture files alone, set where they sit, lose the shape they
    are clipped into and the drawn title. Returns the blocks' ids."""
    out: list[str] = []
    pages = {p.get("page"): p for p in doc.get("pages") or [] if p.get("read_from_picture") and p.get("page") in pp}
    if not pages:
        return out
    blocks = [b for s in doc.get("sections") or [] for b in s.get("blocks") or [] if b.get("type") != "page_marker"]
    for n, pg in pages.items():
        page = pp[n]
        area = float(pg.get("width") or max(q.bbox[2] for q in page)) * float(pg.get("height") or max(q.bbox[3] for q in page))
        pics = [b for b in blocks if _page_of(b) == n and b.get("type") == "image" and not b.get("read_from_picture")]
        on_page = {q.id: q for q in page}
        files = [on_page[i] for b in pics for i in b.get("ids") or [] if i in on_page and on_page[i].kind == "image"
                 and _real(on_page[i])]
        if len(pics) != 1 or not files:
            continue
        # (a page that is one picture — a scan — is shown as that picture already: _scan_plan)
        if any(cutouts._area(p.bbox) >= SCAN_COVER * area for p in files):
            continue
        b = pics[0]
        others = {i for o in blocks if o is not b for i in o.get("ids") or []}
        skip = set(pg.get("header_footer_ids") or []) | others
        look = [q.id for q in page if q.id not in skip and q.kind in ("image", "drawing")
                and not q.data.get("hidden") and cutouts._area(q.bbox) < cutouts.GROUND_SHARE * area]
        if not any(on_page[i].kind == "drawing" for i in look) and len(files) < 2:
            continue                       # (one picture and nothing drawn: the picture file shows it)
        b["page_look"] = look
        b["printed_look"] = True
        out.append(b["id"])
    return out


def unseen_pictures(doc: dict, pp: dict, pdf_bytes: bytes | None, units: dict | None = None) -> list[str]:
    """Pictures of image blocks the page clips away (picture_seen) are shown nowhere: a block of only
    such pictures is no block. Only a picture a clip of its page cuts across is tried; a block cut
    from its page (`units`, or taken into one) shows what the page prints already. Returns their ids."""
    if not pdf_bytes or not pp:
        return []
    import pymupdf
    pages: dict[int, list] = {}
    for s in doc.get("sections") or []:
        for b in s.get("blocks") or []:
            if b.get("type") == "image" and _page_of(b) in pp and b.get("images") and b["id"] not in (units or {}) \
                    and not b.get("taken_into"):
                pages.setdefault(_page_of(b), []).append(b)
    gone: list[str] = []
    try:
        src = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception:  # noqa: BLE001 - can't tell: all seen
        return []
    with src:
        for n, bs in sorted(pages.items()):
            if n - 1 >= len(src) or src[n - 1].rotation:
                continue
            clips: list = []

            def remember_clip(drawing: dict) -> None:
                if drawing.get("type") == "clip" and drawing.get("scissor"):
                    clips.append(pymupdf.Rect(drawing["scissor"]))

            try:
                src[n - 1].get_cdrawings(callback=remember_clip, extended=True)
            except Exception:  # noqa: BLE001
                continue
            on_page = {p.id: p for p in pp[n]}
            for b in bs:
                out = set()
                for im in b["images"]:
                    p = on_page.get(im.get("id")) if isinstance(im, dict) else None
                    if p is None or p.kind != "image":
                        continue
                    r = pymupdf.Rect(p.bbox)
                    if any(c.intersects(r) and not (c + (-1, -1, 1, 1)).contains(r) for c in clips) and not picture_seen(pdf_bytes, n, p):
                        out.add(p.id)
                if out:
                    b["images"] = [im for im in b["images"] if not (isinstance(im, dict) and im.get("id") in out)]
                    b["ids"] = [i for i in b.get("ids") or [] if i not in out]
                    gone += sorted(out)
    if gone:
        for s in doc.get("sections") or []:
            s["blocks"] = [b for b in s.get("blocks") or [] if not (b.get("type") == "image" and not b.get("images")
                                                                     and not b.get("caption") and not b.get("ids"))]
    return gone


def card_groups(doc: dict, pp: dict, units: dict, pdf_bytes: bytes | None = None) -> None:
    """Groups printed side by side on a page, marked `_card` {"row", "w"} on the block that leads each
    (cards of one row share a row id; `w` is the card's printed width, in points):
      - heading groups: a heading (not the page's title) and the blocks read after it on its page up
        to the next heading, two or more set side by side (_side_by_side), none holding more than
        CARD_PROSE words of running text. A block read under one heading but printed in the column
        of a heading set before it, under that heading, is that heading's; a card's photo the labels
        set aside (_orphans), printed in its column just above its heading, is shown in it; a heading
        of no blocks of its own, set in a frame (a drawn shape) round two cards or more, names those
        cards: it is read first, they are its subheadings.
      - figure rows: picture blocks read one after another, two or more side by side, at least one
        with a caption (the grid of products, each over its name)."""
    hf = {p.get("page"): set(p.get("header_footer_ids") or []) for p in doc.get("pages") or []}
    titles = {i for p in doc.get("pages") or [] for i in p.get("title_ids") or []}
    titles |= {i for s in doc.get("sections") or [] for i in s.get("heading_ids") or []}
    running = frozenset(running_pictures(doc))
    blocks_all = [b for s in doc.get("sections") or [] for b in s.get("blocks") or [] if b.get("type") != "page_marker"]
    rid = 0
    for s in doc.get("sections") or []:
        for n in sorted({_page_of(b) for b in s.get("blocks") or []} - {None}):
            if n not in pp:
                continue
            on_page = {p.id: p for p in pp[n]}
            page_rect = (0.0, 0.0, max(p.bbox[2] for p in pp[n]), max(p.bbox[3] for p in pp[n]))
            for pg in doc.get("pages") or []:
                if pg.get("page") == n and pg.get("width"):
                    page_rect = (0.0, 0.0, float(pg["width"]), float(pg["height"]))
            mine = [b for b in s["blocks"] if _page_of(b) == n and b.get("type") != "page_marker" and not b.get("taken_into")]
            rid = _heading_cards(s, n, mine, on_page, units, pp, blocks_all, page_rect, titles, running, rid, hf.get(n, set()),
                                 pdf_bytes)
            mine = [b for b in s["blocks"] if _page_of(b) == n and b.get("type") != "page_marker" and not b.get("taken_into")]
            rid = _figure_cards(mine, on_page, units, rid)


def set_aside_files(doc: dict, pdf_bytes: bytes | None, images: dict) -> None:
    """The files of the photos a card shows that the labels had set aside (card_groups): no block of
    the document named them, so the pictures at hand lack them; `images` gains them from the PDF."""
    want = {f["key"]: f for s in doc["sections"] for b in s["blocks"] if b.get("_set_aside") for f in b.get("files") or []
            if f.get("key") and f["key"] not in images}
    xrefs = {im.get("file"): im.get("xref") for s in doc["sections"] for b in s["blocks"] if b.get("_set_aside")
             for im in b.get("images") or []}
    if not want or not pdf_bytes:
        return
    import pymupdf
    from app.v2 import pieces as v2pieces
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as src:
        for key in want:
            got = v2pieces._image_file(src, int(xrefs.get(key) or 0)) if xrefs.get(key) else None
            if got:
                images[key] = got[0]


def _figure_cards(mine: list, on_page: dict, units: dict, rid: int) -> int:
    """Picture blocks read one after another, printed side by side (two or more, one with a caption at
    least): a row of figure cards each."""
    k = 0
    while k < len(mine):
        j = k
        while j < len(mine) and mine[j].get("type") == "image" and not mine[j].get("_in_card") and mine[j]["id"] not in units:
            j += 1
        run = mine[k:j]
        k = max(j, k + 1)
        if len(run) < 2:
            continue
        boxes = [_block_box(b, on_page, units) for b in run]
        for row in _card_rows(boxes):
            if len(row) < 2 or not any(run[x].get("caption") for x in row):
                continue
            rid += 1
            for x in row:
                run[x]["_card"] = {"row": rid, "w": round(boxes[x][2] - boxes[x][0], 2), "figure": True}
    return rid


def _heading_cards(s: dict, n: int, mine: list, on_page: dict, units: dict, pp: dict, blocks_all: list,
                   page_rect, titles: set, running, rid: int, hidden: set, pdf_bytes: bytes | None = None) -> int:
    def groups_of(mine_):
        hs = [k for k, b in enumerate(mine_) if b.get("type") == "heading" and b["id"] not in units
              and not set(b.get("ids") or []) & titles and not b.get("_names")]
        return [mine_[a:b] for a, b in zip(hs, hs[1:] + [len(mine_)])]

    def box(b):
        return _block_box(b, on_page, units)

    def box_of(g):
        return cutouts._union([box(b) for b in g])

    def live():
        return [b for b in s["blocks"] if _page_of(b) == n and b.get("type") != "page_marker" and not b.get("taken_into")]
    groups = groups_of(mine)
    if len(groups) < 2:
        return rid
    # (a heading of no blocks of its own, in a frame drawn round two cards or more, names them)
    for g in [g for g in groups if len(g) == 1]:
        hb = box(g[0])
        others = [o for o in groups if len(o) > 1]
        named = None
        for f in sorted((p for p in pp[n] if p.kind == "drawing" and p.id not in hidden and hb and cutouts._inside(hb, p.bbox, 0.5)),
                        key=lambda p: cutouts._area(p.bbox)):
            placed = [(o, ob) for o in others if (ob := box_of(o)) and
                      cutouts._inside(((ob[0] + ob[2]) / 2, (ob[1] + ob[3]) / 2) * 2, f.bbox, 0.0)]
            # A banner below every group closes the panel. A divider crossing an earlier row's
            # column names the groups below it. A name between columns can span the whole frame.
            below = [o for o, ob in placed if ob[3] + CARD_SLACK >= hb[1]]
            if not below:
                continue
            # A composite illustration in an earlier panel may stretch past the divider, even
            # though that panel's own printed heading is clearly above it in the same column.
            heads = [(o, box(o[0])) for o, _ in placed]
            splits_rows = any(h and h[3] + CARD_SLACK < hb[1] and min(h[2], hb[2]) > max(h[0], hb[0]) for _, h in heads)
            held = [o for o, h in heads if h and h[3] + CARD_SLACK >= hb[1]] if splits_rows else [o for o, _ in placed]
            if len(held) >= 2:
                named = held
                break
        if not named:
            continue
        h = g[0]
        s["blocks"].remove(h)
        s["blocks"].insert(s["blocks"].index(min(named, key=lambda o: s["blocks"].index(o[0]))[0]), h)
        h["_names"] = True
        for o in named:
            # (one level under the heading that names them: two such headings in one frame, or a
            # heading naming cards already under it, never push a card further down — no level skipped)
            o[0]["level"] = min(max(int(o[0].get("level") or 2), int(h.get("level") or 2) + 1), 6)
    groups = groups_of(live())
    if len(groups) < 2:
        return rid
    # (a block read under one heading but printed under another set in a row of headings, in its
    # column — the nearest heading above it whose width holds its middle, its own heading holding it
    # not or standing higher — and reaching across no middle of a heading beside that one, is that
    # heading's: a photo the reading put before the next card's heading, a card's list read before
    # the row)
    heads = [box(g[0]) for g in groups]

    def beside(j: int, h) -> bool:
        return h is not None and heads[j] is not None and min(h[3], heads[j][3]) >= max(h[1], heads[j][1])
    for k, g in enumerate(groups):
        for b in list(g[1:]):
            bb = box(b)
            if not bb or not heads[k] or b.get("role") == "footnote":
                continue
            if b.get("type") == "image" and cutouts._area(cutouts._inter(bb, heads[k])) > 0:
                continue  # A panel can have its heading printed over its artwork.
            cx = (bb[0] + bb[2]) / 2
            to = max((j for j, h in enumerate(heads) if h and h[0] <= cx <= h[2] and h[1] <= bb[1]),
                     key=lambda j: heads[j][1], default=None)
            if to is None or to == k or (heads[k][0] <= cx <= heads[k][2] and heads[to][1] <= heads[k][1]):
                continue
            # A short, left-aligned heading can span an entire later section. A picture printed
            # under it stays there even if it lines up with a column in a row above that section.
            if heads[to][3] < heads[k][1] and bb[1] >= heads[k][1]:
                continue
            row = [h for j, h in enumerate(heads) if j != to and beside(to, h)]
            if not row or any(bb[0] <= (h[0] + h[2]) / 2 <= bb[2] for h in row):
                continue
            s["blocks"].remove(b)
            s["blocks"].insert(s["blocks"].index(groups[to][0]) + 1, b)
            g.remove(b)
            groups[to].insert(1, b)
    groups = groups_of(live())
    # A complete image panel can already contain its heading in the cut. When that heading is
    # beside the preceding card heading, the panel starts its own column.
    inside = {}
    for b in s["blocks"]:
        if b.get("type") == "heading" and b.get("taken_into") in units and not set(b.get("ids") or []) & titles:
            inside.setdefault(b["taken_into"], []).append(b)
    headed = {}
    columns = []
    for g in groups:
        columns.append([g[0]])
        hb = box(g[0])
        for b in g[1:]:
            labels = inside.get(b["id"], [])
            pb = box(b) if b.get("type") == "image" and len(labels) == 1 else None
            th = box(labels[0]) if pb else None
            if hb and th and _side_by_side(hb, th) and pb[0] >= hb[2] - CARD_SLACK:
                columns.append([])
                headed[b["id"]] = hb = th
                b["_panel_heading_id"] = labels[0]["id"]
            columns[-1].append(b)
    groups = columns
    # (a card is its heading and the blocks read after it in its column: a block reaching across under
    # a heading set beside its own — a source line under the whole row — and the blocks after it are
    # the page's, read after the cards)
    heads = [headed.get(g[0]["id"]) or box(g[0]) for g in groups]
    cores = []
    for k, g in enumerate(groups):
        core = [g[0]]
        beside = [h for j, h in enumerate(heads) if j != k and h and heads[k]
                  and min(h[3], heads[k][3]) >= max(h[1], heads[k][1])]
        for j, b in enumerate(g[1:], 1):
            bb = box(b)
            if bb and any(min(bb[2], h[2]) > max(bb[0], h[0]) and bb[1] >= h[1] for h in beside):
                # A note spanning columns can enter the reading before its own column's list and
                # illustration. Collect those blocks first when they are printed above the note.
                later = g[j + 1:]
                if later and b.get("type") == "paragraph" and heads[k]:
                    centres = [(h[0] + h[2]) / 2 for h in [heads[k], *beside]]
                    spans = sum(bb[0] <= cx <= bb[2] for cx in centres)
                    own_centre = centres[0]
                    def above_in_column(item):
                        b2 = box(item)
                        if not b2 or b2[3] > bb[1] + CARD_SLACK:
                            return False
                        cx = (b2[0] + b2[2]) / 2
                        return all(abs(cx - own_centre) < abs(cx - other) and not b2[0] <= other <= b2[2]
                                   for other in centres[1:])
                    if spans >= 2 and all(above_in_column(item) for item in later):
                        core.extend(later)
                        g.append(g.pop(j))
                break
            core.append(b)
        cores.append(core)
    def card_box(core):
        if core[0]["id"] not in headed:
            return box_of(core)
        # A panel with its heading already painted inside the cut can be followed by the
        # repeated page logo. That logo is dropped in normalise and cannot widen the panel.
        def hidden_logo(b):
            return (b.get("type") == "image" and b["id"] not in units and b.get("images")
                    and not (b.get("caption") or b.get("overlay") or b.get("file") or b.get("image"))
                    and all((im.get("file") if isinstance(im, dict) else im) in running for im in b["images"]))
        return box_of([b for b in core if not hidden_logo(b)])

    boxes = [card_box(c) for c in cores]
    rows = []
    for r in _card_rows(boxes):
        # A shared note can be read between columns. If it is printed below the columns it spans,
        # keep the row whole and read the note after its last card.
        notes = []
        for x in r[:-1]:
            tail = groups[x][len(cores[x]):]
            if len(tail) != 1 or tail[0].get("type") != "paragraph" or not (nb := box(tail[0])):
                continue
            spans = [boxes[y] for y in r if nb[0] <= (boxes[y][0] + boxes[y][2]) / 2 <= nb[2]]
            if len(spans) >= 2 and all(nb[1] >= b[3] - CARD_SLACK for b in spans):
                notes.append(groups[x].pop())
        if notes:
            for note in notes:
                s["blocks"].remove(note)
            at = s["blocks"].index(cores[r[-1]][-1]) + 1
            s["blocks"][at:at] = notes
        # (a card with blocks of the page after it ends its row)
        while r:
            k = next((j for j, x in enumerate(r) if len(cores[x]) < len(groups[x])), len(r) - 1)
            rows.append(r[:k + 1])
            r = r[k + 1:]
    shown = {i for o in blocks_all if o.get("type") not in SHOWN_NOWHERE for i in o.get("ids") or []}
    for row in [r for r in rows if len(r) >= 2]:
        if any(sum(_words_of(b) for b in cores[x] if b.get("type") in ("paragraph", "list")) > CARD_PROSE for x in row):
            continue
        # (a card's photo the labels set aside, printed in its column just above its heading)
        orph = sorted(_orphans(pp[n], blocks_all, page_rect, running), key=lambda p: -p.bbox[3])
        for x in row:
            g, hb = cores[x], box(cores[x][0])
            if not hb or not boxes[x] or g[0]["id"] in headed:
                continue
            for p in orph:
                if p.id in shown or not boxes[x][0] <= (p.bbox[0] + p.bbox[2]) / 2 <= boxes[x][2] \
                        or not 0 <= hb[1] + CARD_SLACK - p.bbox[3] <= CARD_NEAR * (hb[3] - hb[1]) + CARD_SLACK:
                    continue
                if any(boxes[y] and cutouts._area(cutouts._inter(p.bbox, boxes[y])) > CARD_OVER * cutouts._area(p.bbox)
                       for y in range(len(boxes)) if y != x) or not picture_seen(pdf_bytes, n, p):
                    continue
                pic = {"id": f"{g[0]['id']}p", "type": "image", "image_kind": "photo", "ids": [p.id],
                       "images": [{"id": p.id, "file": p.data.get("file"), "bbox": list(p.bbox), "xref": p.data.get("xref")}],
                       "caption": [], "source": {"page": n, "bbox": list(p.bbox)}, "_set_aside": True}
                s["blocks"].insert(s["blocks"].index(g[0]) + 1, pic)
                g.insert(1, pic)
                shown.add(p.id)
                boxes[x] = cutouts._union([boxes[x], p.bbox])
                break
        # Headings printed above a shared illustration can be read after it. Keep a trailing
        # photo with its preceding heading when none of the proposed cards has content to show.
        if all(len(cores[x]) == 1 and cores[x][0]["type"] == "heading" for x in row):
            continue
        rid += 1
        for x in row:
            for b in cores[x]:
                b["_in_card"] = rid
            cores[x][0]["_card"] = {"row": rid, "w": round(boxes[x][2] - boxes[x][0], 2),
                                    "order": [b["id"] for b in _column_order(cores[x], box)]}
    return rid


def _column_order(blocks: list, box) -> list:
    """A card's blocks in reading order, except that a block printed above another in the same
    column (sharing some of its width) comes first. Blocks side by side inside the card (a goal,
    its status and its tiles in one sub-column, the next goal in the next) keep their reading order,
    so a card's own columns are never interleaved by height."""
    boxes = [box(b) for b in blocks]

    def above(i: int, j: int) -> bool:
        a, b = boxes[i], boxes[j]
        return bool(a and b and min(a[2], b[2]) > max(a[0], b[0]) and a[3] <= b[1] + CARD_SLACK
                    and a[1] < b[1])
    n = len(blocks)
    before = {j: {i for i in range(n) if i != j and above(i, j)} for j in range(n)}
    out: list[int] = []
    left = set(range(n))
    while left:
        ready = [j for j in sorted(left) if not (before[j] & left)]
        k = ready[0] if ready else min(left)       # (no order fits: the reading's own)
        out.append(k)
        left.remove(k)
    return [blocks[k] for k in out]


FADED = 1.4               # words printed at a contrast below this against the ground under them are faded into it
FADED_PLAIN = 12.0        # a ground whose pixels lie this close (mean, 0-255) to its middle colour is plain, no photo
FADED_TYPES = ("list", "paragraph")
FADED_ZOOM = 2.0


def _contrast(a: tuple, b: tuple) -> float:
    """The contrast ratio of two colours (1 to 21), as WCAG measures it."""
    def lum(c: tuple) -> float:
        def ch(v: float) -> float:
            v = v / 255
            return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
        return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _faded(page, box, colour) -> bool:
    """Words of `colour` in `box` (of the PyMuPDF page) printed faded into a plain ground: the page's
    pixels there other than the words' own ink are of one colour, or a smooth grade of it (within
    FADED_PLAIN of their middle colour), at a contrast below FADED with the words."""
    import pymupdf
    s = str(colour or "").lstrip("#")
    if len(s) != 6:
        return False
    try:
        ink = (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
        r = pymupdf.Rect(box)
        if r.is_empty:
            return False
        pix = page.get_pixmap(matrix=pymupdf.Matrix(FADED_ZOOM, FADED_ZOOM), clip=r, alpha=False, colorspace=pymupdf.csRGB)
    except Exception:  # noqa: BLE001 - words not measured are shown
        return False
    data, n = pix.samples, pix.n
    px = [(data[i], data[i + 1], data[i + 2]) for i in range(0, len(data), n)]
    ground = [c for c in px if abs(c[0] - ink[0]) + abs(c[1] - ink[1]) + abs(c[2] - ink[2]) > 60]
    if len(ground) < 0.3 * len(px):
        ground = px                   # (the ground itself is near the words' colour: its middle is the ground's)
    ground.sort(key=sum)
    mid = ground[len(ground) // 2]
    spread = sum(abs(sum(c) - sum(mid)) for c in ground) / len(ground) / 3
    return spread < FADED_PLAIN and _contrast(ink, mid) < FADED


def faded_blocks(doc: dict, pp: dict, pdf_bytes: bytes, units: dict) -> None:
    """A list or paragraph every line of which is printed faded into the plain ground under it (pale
    words on a pale panel, set behind its title like a watermark: _faded) is the backdrop's
    lettering, not a list to read: it is cut as printed, faded on its ground (its words in the cut's
    text layer, so none is lost), never set as bullets."""
    import pymupdf
    try:
        src = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception:  # noqa: BLE001 - no PDF to measure: every block is shown
        return
    hf = {p.get("page"): set(p.get("header_footer_ids") or []) for p in doc.get("pages") or []}
    heads = {i for s in doc.get("sections") or [] for i in s.get("heading_ids") or []}
    blocks = [b for s in doc.get("sections") or [] for b in s.get("blocks") or []]
    for b in blocks:
        n = _page_of(b)
        if b.get("type") not in FADED_TYPES or b.get("taken_into") or b.get("id") in units or n not in pp \
                or not 0 < n <= src.page_count:
            continue
        on_page = {p.id: p for p in pp[n]}
        words = [on_page[i] for i in b.get("ids") or [] if i in on_page and on_page[i].kind == "text"]
        if words and all(_faded(src[n - 1], w.bbox, w.data.get("colour")) for w in words):
            content = {i for o in blocks if o is not b for i in o.get("ids") or []}
            units[b["id"]] = _unit(n, words, pp[n], None, content, hf.get(n, set()) | heads, set())


def place_icons(doc: dict, pp: dict) -> None:
    """An icon is read with the words it is printed beside: an icon block (one small picture, no
    caption) whose nearest block of words in its own panel (the smallest filled shape round it, or none
    for both) — on its own row first — lies within the icon's own size of it, but which the reading
    puts elsewhere, moves next to those words: before them when printed to their left, after them
    otherwise. An icon already read next to words of its panel it is printed by (within its size), or
    with none near it, stays."""
    for s in doc.get("sections") or []:
        blocks = s.get("blocks") or []
        for b in [b for b in blocks if b.get("type") == "image" and b.get("image_kind") == "icon"
                  and not b.get("caption_ids") and not b.get("caption") and not b.get("taken_into")]:
            n = _page_of(b)
            if n not in pp:
                continue
            on_page = {p.id: p for p in pp[n]}
            area = cutouts._area((0.0, 0.0, max(p.bbox[2] for p in pp[n]), max(p.bbox[3] for p in pp[n])))
            frames = [p for p in pp[n] if p.kind == "drawing" and p.data.get("fill") and PANEL_MIN * area <= cutouts._area(p.bbox)
                      < cutouts.GROUND_SHARE * area]

            def box(o):
                ps = [on_page[i] for i in o.get("ids") or [] if i in on_page]
                return cutouts._union([p.bbox for p in ps]) if ps else None

            def panel(bx):
                c = cutouts.Piece("", "text", bx)
                held = [f for f in frames if cutouts._centre_in(c, f.bbox)]
                return min(held, key=lambda f: cutouts._area(f.bbox)).id if held else None
            bb = box(b)
            if not bb:
                continue
            size = max(bb[2] - bb[0], bb[3] - bb[1])
            mine = panel(bb)
            words = [o for o in blocks if o is not b and _page_of(o) == n and o.get("type") in TEXT_TYPES
                     and not o.get("taken_into") and box(o) and panel(box(o)) == mine]
            row = [o for o in words if min(bb[3], box(o)[3]) - max(bb[1], box(o)[1]) > 0]
            if not (row or words):
                continue
            live = [o for o in blocks if not o.get("taken_into") and o.get("type") != "page_marker"]
            at = live.index(b)
            # (already read with words it is printed by: it stays)
            if any(any(o is w for w in words) and cutouts._gap(bb, box(o)) <= size for o in live[max(0, at - 1):at] + live[at + 1:at + 2]):
                continue
            near = min(row or words, key=lambda o: (cutouts._gap(bb, box(o)), blocks.index(o)))
            if cutouts._gap(bb, box(near)) > size:
                continue
            if abs(at - live.index(near)) == 1:
                continue
            blocks.remove(b)
            k = blocks.index(near)
            blocks.insert(k if (bb[0] + bb[2]) / 2 < box(near)[0] else k + 1, b)


MARK_LINE = (0.6, 1.6)    # a mark among words is this many times as tall as the line it sits on
MARK_WIDE = 2.0           # and at most this many times as wide as it is tall (a rule or a bar is no mark)
MARK_BEFORE = 0.6         # it ends at most this many of the line's heights before the word it goes with
MARK_INTO = 0.5           # (or runs at most this many points into it)


def _letters(runs: list[dict], figures: dict) -> list[tuple[str, int, int]]:
    """The paragraph's letters (spaces not counted), each with its run index and its offset in that
    run's text; a figure's letters all point at its start (a figure is never split)."""
    out: list[tuple[str, int, int]] = []
    for k, r in enumerate(runs):
        if "f" in r:
            out += [(ch, k, 0) for ch in "".join(str((figures.get(r["f"]) or {}).get("raw") or "").split())]
        elif "t" in r and "pa" not in r and "mk" not in r:
            out += [(ch, k, i) for i, ch in enumerate(r["t"]) if not ch.isspace()]
    return out


def _word_starts(runs: list[dict], figures: dict, words: list) -> dict[str, int]:
    """{text piece id: the letter (spaces not counted) its words begin at in the runs}: the pieces, in
    the paragraph's reading order, found one after another (a line printed twice — the same footnote
    under both halves of a spread — is each its own place)."""
    flat = "".join(ch for ch, _, _ in _letters(runs, figures))
    out: dict[str, int] = {}
    at = 0
    for w in words:
        key = "".join(str(w.data.get("text") or "").split())[:12]
        k = flat.find(key, at) if key else -1
        if k >= 0:
            out[w.id] = k
            at = k + len(key)
    return out


def _repeated_legend_marks(src, paragraphs, blocks) -> None:
    """A repeated label can locate a mark that was grouped into neighbouring drawings. Use the
    candidate's own vector cut only if its rendered paths match the known mark exactly."""
    references = {}
    marked = set()
    for _, n, _, found in paragraphs:
        for _, _, mark, word in found:
            references.setdefault((n, word.data["text"]), []).append((word, mark))
            marked.add(word.id)

    cuts = {}
    for block in blocks:
        cut = block.get("cutout") or {}
        if cut.get("bbox"):
            cuts.setdefault(cut.get("page") or _page_of(block), []).append(tuple(map(float, cut["bbox"].split(","))))

    reference_ink = {}
    for block, n, words, found in paragraphs:
        for word in words:
            if word.id in marked:
                continue
            for original, mark in references.get((n, word.data["text"]), ()):
                dx, dy = word.bbox[0] - original.bbox[0], word.bbox[1] - original.bbox[1]
                if abs(word.bbox[2] - original.bbox[2] - dx) > cutouts.SAME_SHAPE or \
                        abs(word.bbox[3] - original.bbox[3] - dy) > cutouts.SAME_SHAPE:
                    continue
                box = (mark.bbox[0] + dx, mark.bbox[1] + dy, mark.bbox[2] + dx, mark.bbox[3] + dy)
                if any(cutouts._area(cutouts._inter(box, clip)) > 0 for clip in cuts.get(n, ())):
                    continue
                candidate = cutouts.Piece(word.id + "-mark", "drawing", box)
                if mark.id not in reference_ink:
                    reference_ink[mark.id] = cutouts.mark_ink(cutouts.mark_svg(src, n, mark, "known", 1))
                expected = reference_ink[mark.id]
                if expected and cutouts.mark_ink(cutouts.mark_svg(src, n, candidate, "candidate", 1)) == expected:
                    found.append((block["ids"].index(word.id), box[0], candidate, word))
                    marked.add(word.id)
                    break


def inline_marks(doc: dict, pp: dict, units: dict, pdf_bytes: bytes) -> None:
    """A mark printed before a paragraph's words — a legend's arrow in its circle, a target's rings —
    is shown before those words, cut as printed (cutouts.mark_svg), as it explains the same marks
    in the tiles or charts nearby. A mark is a shape drawn with several paths (a one-path dot or
    square before words is a bullet, which the page's own styling stands for), about as tall as the
    line it sits on (MARK_LINE), no wider than MARK_WIDE times its height, set on that line and
    ending at most MARK_BEFORE of the line's height before the paragraph's word; no other block names it, no
    cut shows it (a legend's marks are taken out of the tiles' cut, plan_panels: they go with the
    legend's words) and it is no part of the page's header or footer."""
    import pymupdf
    figures = doc.get("figures") or {}
    hf = {p.get("page"): set(p.get("header_footer_ids") or []) for p in doc.get("pages") or []}
    shown: dict = {}
    for u in units.values():
        shown.setdefault(u.get("page"), set()).update(u.get("shown") or ())
    blocks = [b for s in doc.get("sections") or [] for b in s.get("blocks") or []]
    owners: dict[str, set] = {}
    for b in blocks:
        for i in b.get("ids") or []:
            owners.setdefault(i, set()).add(b["id"])
    todo = []
    for b in blocks:
        n = _page_of(b)
        if b.get("type") != "paragraph" or b.get("cutout") or b.get("taken_into") or n not in pp or not b.get("runs"):
            continue
        on_page = {p.id: p for p in pp[n]}
        ids = b.get("ids") or []
        words = [on_page[i] for i in ids if i in on_page and on_page[i].kind == "text" and cutouts._content(on_page[i])]
        found = []
        for m in pp[n]:
            if m.kind != "drawing" or (m.data.get("paths") or 1) < 2 or m.id in shown.get(n, ()) or m.id in hf.get(n, ()) \
                    or owners.get(m.id, set()) - {b["id"]}:
                continue
            mw, mh = m.bbox[2] - m.bbox[0], m.bbox[3] - m.bbox[1]
            if mh <= 0 or mw > MARK_WIDE * mh:
                continue
            best = None
            for w in words:
                wh = w.bbox[3] - w.bbox[1]
                share = min(m.bbox[3], w.bbox[3]) - max(m.bbox[1], w.bbox[1])
                gap = w.bbox[0] - m.bbox[2]
                if MARK_LINE[0] * wh <= mh <= MARK_LINE[1] * wh and share >= 0.5 * min(mh, wh) \
                        and -MARK_INTO <= gap <= MARK_BEFORE * wh and (best is None or gap < best[0]):
                    best = (gap, w)
            if best:
                found.append((ids.index(best[1].id), m.bbox[0], m, best[1]))
        if words:
            todo.append((b, n, words, found))
    if not any(found for _, _, _, found in todo):
        return
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as src:
        _repeated_legend_marks(src, todo, blocks)
        for b, n, words, found in todo:
            if not found:
                continue
            runs = list(b["runs"])
            starts = _word_starts(runs, figures, words)
            for k, (_, _, m, w) in enumerate(sorted(found, key=lambda x: (x[0], x[1]))):
                size = float(w.data.get("size") or 0) or (w.bbox[3] - w.bbox[1])
                if w.id not in starts:
                    continue
                svg = cutouts.mark_svg(src, n, m, f"{b['id']}-mk{k}", (m.bbox[3] - m.bbox[1]) / size)
                if not svg:
                    continue
                _, r, off = _letters(runs, figures)[starts[w.id]]
                mark = {"t": "", "mk": Markup(svg)}
                if off and "t" in runs[r]:
                    runs[r:r + 1] = [{**runs[r], "t": runs[r]["t"][:off]}, mark, {**runs[r], "t": runs[r]["t"][off:]}]
                else:
                    runs.insert(r, mark)
            b["runs"] = runs


def _normalise(doc: dict) -> dict:
    figures = doc.setdefault("figures", {})
    for fid, f in figures.items():
        f.setdefault("id", fid)
        f.setdefault("status", "active")
        if not f.get("kind"):
            f["kind"] = "number" if f.get("value") not in (None, "") else "identifier"
    used: set[str] = set(RESERVED)
    n_block = 0
    anchored: set[int] = set()
    page_w = {p.get("page"): p.get("width") for p in doc.get("pages") or [] if p.get("width")}
    scanned = {p["page"]: float(p.get("width") or 0) * float(p.get("height") or 0) for p in doc.get("pages") or []
               if p.get("read_from_picture") and p.get("page")}
    shown: dict[tuple, list] = {}
    for si, s in enumerate(doc.get("sections") or []):
        s.setdefault("id", f"s{si + 1}")
        s["heading"] = _runs(s.get("heading"))
        s["heading_plain"] = _plain(s["heading"], figures)
        named = chapter_name(doc, s) if weak_name(s["heading_plain"]) else None
        slug = _slugify(named or s.get("slug") or s["heading_plain"] or s["id"])
        base_slug, k = slug, 2
        while slug in used:
            slug = f"{base_slug}-{k}"
            k += 1
        used.add(slug)
        s["slug"] = slug
        blocks = []
        for b in s.get("blocks") or []:
            t = b.get("type")
            if t in SHOWN_NOWHERE:
                continue
            n_block += 1
            b.setdefault("id", f"b{n_block}")
            if t in PARA_ROLES or t == "other":
                b["role"], b["type"] = (t if t in PARA_ROLES else "paragraph"), "paragraph"
            t = b["type"]
            if t == "page_marker":
                b["title"] = _runs(b.get("title"))
                for r in _reps(b):                      # (its repeated lines on the marker's line)
                    b["title"] = b["title"] + ([{"t": " · "}] if b["title"] else []) + r
            elif t == "paragraph":
                b["role"] = b.get("role") if b.get("role") in PARA_ROLES else "paragraph"
                runs = _runs(b.get("runs"))
                for br in sorted(b.get("breaks") or [], key=lambda x: -int(x.get("at") or 0)):
                    if br.get("page"):
                        at = int(br.get("at") or 0)
                        reps = _reps(br)
                        runs = runs[:at] + [{"pa": int(br["page"]), **({"rep": reps} if reps else {})}] + runs[at:]
                b["runs"] = runs
                b["pics"] = _pics(b)
            elif t == "heading":
                b["runs"] = _runs(b.get("runs"))
                b["level"] = int(b.get("level") or 2)
            elif t == "list":
                b["tree"] = _list_tree(b.get("items") or [], _page_of(b))
                b["start"] = int(b.get("start") or 1)
                b["marked"] = any(n["marker"] for n in _flat(b["tree"]))
            elif t == "table":
                _table(b)
            elif t == "chart":
                _chart(b, figures)
            elif t == "diagram":
                _diagram(b)
            elif t == "image":
                _image(b, figures)
                b["page_w"] = page_w.get(_page_of(b))
                # (a picture this page already shows at the same place: the PDF stacked it again)
                b["files"] = [im for im in b["files"]
                              if not any(_overlap(im.get("bbox"), o) for o in shown.get((_page_of(b), im["key"]), []))]
                for im in b["files"]:
                    shown.setdefault((_page_of(b), im["key"]), []).append(im.get("bbox"))
                if not b["files"] and not b["caption"] and not b["overlay"]:
                    continue
            elif t == "kpi_tiles":
                b["tiles"] = [{"value": _runs(x.get("value")), "label": _runs(x.get("label")),
                               "change": _runs(x.get("change")), "pics": _pics(x)} for x in b.get("tiles") or []]
            else:
                log.warning("v2 render: block type %r is not drawn (%s)", b.get("type"), b["id"])
                continue
            if b.get("taken_into"):
                # (shown in the cut of the unit it lies in; kept aside, in its place, for when that
                # unit isn't cut after all: then it shows as itself — never nothing)
                b["_at"] = len(blocks)
                s.setdefault("_taken", []).append(b)
                continue
            blocks.append(b)
        s["blocks"] = blocks
        pages = s.get("pages") or sorted({p for p in (_page_of(b) for b in blocks) if p})
        s["pages"] = pages
        s["first_page"] = pages[0] if pages else None
        _plan(s, anchored)
        _scan_plan(s, scanned)
    return doc


def _plan(s: dict, anchored: set[int]) -> None:
    """Where each PDF page starts in the section, in reading order: a quiet marker block (the
    document's page_marker, or where the first block of a page stands), a marker row at the top of
    a table's page group, an anchor on a list item, inside a joined paragraph or before a chart's
    note. Each page's #pN anchor is set once in the whole document, where the page starts (a page
    that began in the section before shows its marker again without one)."""
    blocks = s["blocks"]
    explicit = any(b["type"] == "page_marker" for b in blocks)
    seen: set[int] = set()
    inline: set[int] = set()
    items: list[dict] = []

    def claim(p) -> bool:
        """The page's anchor goes here (its first start in the document)."""
        if not p or p in anchored:
            return False
        anchored.add(p)
        return True

    # the section's first page: its marker stands over the section's heading
    first = s["first_page"]
    head = None
    if explicit and blocks and blocks[0]["type"] == "page_marker":
        mk = blocks[0]
        head = {"page": mk.get("page"), "anchor": claim(mk.get("page")) and not mk.get("again"), "title": mk["title"]}
        if mk.get("again") and head["anchor"] is False:
            pass
        blocks = blocks[1:]
    elif first:
        head = {"page": first, "anchor": claim(first), "title": []}
    s["head_marker"] = head
    if head:
        seen.add(head["page"])

    def new(p) -> bool:
        return bool(p) and p not in seen

    for b in blocks:
        if b["type"] == "page_marker":
            p = b.get("page")
            if p and p not in seen:
                seen.add(p)
                items.append({"b": None, "marker": p, "anchor": claim(p) and not b.get("again"), "title": b["title"],
                              "page": p})
            continue
        bp = _page_of(b)
        marker = None
        if not explicit and new(bp) and b["type"] != "table":
            marker = bp
            seen.add(bp)
        if b["type"] == "table":
            for gi, g in enumerate(b["page_groups"]):
                p = g["start"] or (g["page"] if not explicit else None)
                if gi == 0 and not explicit and new(g["page"]):
                    marker = g["page"]
                    seen.add(g["page"])
                elif p and new(p):
                    g["marker"] = True
                    g["anchor"] = p if claim(p) else None
                    seen.add(p)
        elif b["type"] == "list":
            for k, it in enumerate(_flat(b["tree"])):
                p = it["start"] or (it["page"] if not explicit else None)
                if p and new(p):
                    if k == 0 and not explicit and marker is None:
                        marker = p
                    else:
                        it["anchor"] = p if claim(p) else None
                    seen.add(p)
        elif b["type"] == "paragraph":
            keep = []
            for r in b["runs"]:
                if "pa" in r:
                    if new(r["pa"]) and claim(r["pa"]):
                        inline.add(r["pa"])
                        keep.append(r)
                    elif r.get("rep"):
                        keep.append({**r, "na": True})      # (the page's repeated lines still shown, no anchor)
                    seen.add(r["pa"])
                    continue
                keep.append(r)
            b["runs"] = keep
        elif b["type"] == "chart":
            for nt in b["notes"]:
                if nt["start"] and new(nt["start"]):
                    nt["anchor"] = nt["start"] if claim(nt["start"]) else None
                    seen.add(nt["start"])
        items.append({"b": b, "marker": marker, "anchor": bool(marker) and claim(marker), "title": [], "page": bp})
    # pages of the section that start nowhere above (a page of pictures only): their markers, in order
    for p in s["pages"]:
        if p in seen:
            continue
        at = next((k for k, it in enumerate(items) if it["page"] and it["page"] > p), len(items))
        items.insert(at, {"b": None, "marker": p, "anchor": claim(p), "title": [], "page": p})
        seen.add(p)
    # consecutive pictures on one page (a row of logos, a strip of photos) are one gallery
    out: list[dict] = []
    for it in items:
        b = it["b"]
        prev = out[-1] if out else None
        if (b and b["type"] == "image" and not it["marker"] and prev and prev["b"] and prev["page"] == it["page"]
                and prev["b"]["type"] == "image" and b.get("image_kind") in GALLERY_KINDS
                and not b.get("_collage_lead") and not prev["b"].get("_collage_lead")
                and not b.get("_card") and not prev["b"].get("_card")
                and prev["b"].get("image_kind") == b.get("image_kind") and not b["caption"] and not prev["b"]["caption"]):
            prev.setdefault("gallery", [prev["b"]]).append(b)
            continue
        out.append(it)
    s["plan"] = out
    s["inline_pages"] = sorted(inline)


SCAN_COVER = 0.8         # the page's own pictures covering this share of it: the page itself, as scanned


def _scan_plan(s: dict, scanned: dict) -> None:
    """A page read from its picture (a scanned slide) is shown once, as that picture, where the page
    starts; the words, lists, tables and charts read from it follow as a text layer of the picture
    for screen readers and crawlers (`scan`), never a second copy of the slide beside it."""
    plan = s["plan"]
    for n, area in scanned.items():
        items = [it for it in plan if it.get("page") == n and (it.get("b") or it.get("gallery"))]

        def members(it):
            return it.get("gallery") or [it["b"]]

        def page_picture(it) -> bool:
            bs = members(it)
            if len(bs) == 1 and bs[0].get("page_look"):
                return True                # (its pictures and drawn shapes, cut as printed: page_looks)
            boxes = [f["bbox"] for b in bs for f in b.get("files") or [] if f.get("bbox")]
            return (area > 0 and all(b["type"] == "image" and not b.get("read_from_picture") for b in bs)
                    and boxes and cutouts._union_area(boxes, (0, 0, 1e9, 1e9)) >= SCAN_COVER * area)
        pic = next((it for it in items if page_picture(it)), None)
        reads = [it for it in items if it is not pic and all(b.get("read_from_picture") for b in members(it))]
        if pic is None or not reads:
            continue
        first = reads[0]
        if first.get("marker") and not pic.get("marker"):
            for k in ("marker", "anchor", "title"):
                pic[k] = first[k]
        rest = [it for it in plan if it is not pic and not any(it is r for r in reads)]
        at = next((k for k, it in enumerate(rest) if plan.index(it) > plan.index(first)), len(rest))
        pic["scan"] = [b for it in reads for b in members(it)]
        rest.insert(at, pic)
        s["plan"] = plan = rest


def content_blocks(s: dict) -> list[dict]:
    """A section's blocks that show content: not its headings and page markers — except a heading
    carrying a cut (plan_panels leads a panel's cut with its first block, a heading printed on the
    panel: the cut holds the panel's tiles and words, taken into it)."""
    return [b for b in s["blocks"] if b["type"] not in ("heading", "page_marker") or b.get("cutout")]


# ------------------------------------------------------------------ chapters (web pages)


def chapters(doc: dict, front_id: str | None) -> list[dict] | None:
    """Web pages of whole sections, for a long report: a page per section, a section with nothing
    under its title (a divider) opening the page of the section after it. None: one web page."""
    secs = [s for s in doc["sections"] if s["id"] != front_id]
    pages = (doc.get("metadata", {}).get("source_pdf") or {}).get("page_count") or \
        max([p for s in doc["sections"] for p in s["pages"]] or [0])
    if pages <= SINGLE_PAGE_MAX_PAGES or len(secs) < 2:
        return None
    out: list[dict] = []
    pending: list[dict] = []
    for s in secs:
        pending.append(s)
        if not content_blocks(s):
            continue
        out.append({"slug": pending[0]["slug"], "title": _group_title(doc, pending),
                    "section_ids": [x["id"] for x in pending], "start_id": pending[0]["id"]})
        pending = []
    if pending:
        if out:
            out[-1]["section_ids"] += [x["id"] for x in pending]
        else:
            out.append({"slug": pending[0]["slug"], "title": _group_title(doc, pending),
                        "section_ids": [x["id"] for x in pending], "start_id": pending[0]["id"]})
    return out


def _group_title(doc: dict, group: list[dict]) -> str:
    """A web page's name in the contents: its first section's heading; when that names nothing
    (a divider's "001"), the name written for it, else the first heading in the page that does,
    else the PDF page's own title, else its first section's heading. A section with no heading
    at all: the name written for it, else its page ("Page 3")."""
    lead = group[0]
    if not weak_name(lead["heading_plain"]):
        return lead["heading_plain"]
    named = chapter_name(doc, lead)
    if named:
        return named
    if not lead["heading_plain"]:
        # (no heading at all: the web page shows its name as its title, so a heading from its
        # content would be on it twice; it is named by its page)
        return _title_of(lead)
    figures = doc.get("figures") or {}
    for s in group:
        if not weak_name(s["heading_plain"]):
            return s["heading_plain"]
        for b in s["blocks"]:
            if b["type"] == "heading" and not weak_name(t := _plain(b.get("runs"), figures)):
                return t
    return page_name(doc, lead.get("first_page")) or _title_of(lead)


def page_name(doc: dict, page: int | None) -> str | None:
    """A PDF page's own title (as printed, else as the model read the page), when it names something."""
    for p in doc.get("pages") or []:
        if p.get("page") == page:
            for t in (p.get("title"), p.get("model_title")):
                t = " ".join(str(t or "").split())
                if not weak_name(t) and len(t) <= 90:
                    return t
    return None


def _title_of(s: dict) -> str:
    """A section's name in the contents: its heading, or (a topic with no title of its own) the
    page it starts on."""
    return s["heading_plain"] or (f"Page {s['first_page']}" if s.get("first_page") else s["slug"])


def front_section(doc: dict) -> dict | None:
    """The cover's section (the first section, on a page the document calls a cover): shown in
    the hero and on the home page, never a page of its own."""
    secs = doc.get("sections") or []
    if not secs:
        return None
    roles = {p.get("page"): p.get("page_role") for p in doc.get("pages") or []}
    s = secs[0]
    if s.get("role") == "cover" or roles.get(s["first_page"]) == "cover":
        return s
    return None


def title_heading(doc: dict, front: dict | None, *, home: bool) -> tuple[list, str | None, dict] | None:
    """(its runs, the id of the section it heads, or None for a heading block, its section) of the first heading
    the report's main web page shows under its hero, when that heading says the document's printed
    title (docmeta.says_title: a statement or a media statement headed by its own title). The hero
    then shows that heading, with its figures, as the page's one h1, and the page doesn't show it a
    second time. `home`: the main page is a long report's home page (only the cover's section is
    on it). None when the page's first heading is another line."""
    from app.v2 import docmeta
    m = doc.get("metadata") or {}
    secs = doc.get("sections") or []
    s = front if home else (secs[0] if secs else None)
    if s is None or not m.get("title"):
        return None
    if s.get("heading") and docmeta.says_title(m, s["heading_plain"]):
        return s["heading"], s["id"], s
    # (a cover headed by the company's logo name, then its title: its first heading block)
    for it in s.get("plan") or []:
        b = it.get("b")
        if b is not None and b.get("type") == "heading" and not b.get("cutout"):
            if docmeta.says_title(m, _plain(b.get("runs"), doc.get("figures") or {})):
                b["in_hero"] = True
                return b["runs"], None, s
            return None
    return None


# ------------------------------------------------------------------ crawlability


# (the meta descriptions, alt texts and JSON-LD: crawl_v2)


def block_csv(b: dict, figures: dict) -> str:
    """A chart's points (label, series, value as printed, where it was read, page) or a table's
    rows (all its page groups, under the first group's header) as CSV."""
    buf = io.StringIO()
    w = csv.writer(buf)
    if b["type"] == "chart":
        m = charts_svg.model(b, figures)
        w.writerow(["label", "series", "value", "read_from", "page"])
        for (ci, si), c in sorted(m.cells.items()):
            w.writerow([m.cats[ci]["name"], m.series[si]["name"], c.raw, "chart image" if c.picture else "pdf text",
                        _page_of(b) or ""])
        return buf.getvalue()
    g0 = b["page_groups"][0] if b["page_groups"] else {"header_rows": []}
    if g0["header_rows"]:
        hr = g0["header_rows"][-1]
        row = [""] * hr["pad"]
        for c in hr["cells"]:
            row += [_plain(c["runs"], figures)] + [""] * (c["colspan"] - 1)
        w.writerow(row + ["page"])
    for g in b["page_groups"]:
        for r in g["rows"]:
            row = ([_plain(r["label"], figures)] if r["label"] is not None else [])
            for c in r["cells"]:
                row += [_plain(c["runs"], figures)] + [""] * (c["colspan"] - 1)
            w.writerow(row + [g.get("page") or ""])
    return buf.getvalue()


def _md(runs, figures: dict) -> str:
    """Runs as Markdown text, each figure as printed, set apart by a space from a sign or word
    printed against it ("₹ 21,256", "+ 8.4%"), so every number in the file is a figure as it stands."""
    out: list[str] = []
    for r in runs or []:
        if "f" in r:
            f = figures.get(r["f"])
            raw = f["raw"] if f else ""
            if f and f.get("mark_drawn") and f.get("direction") in ("up", "down"):
                raw = ("▼ " if f["direction"] == "down" else "▲ ") + raw   # (its drawn arrow, as a glyph)
            if out and out[-1] and not out[-1][-1].isspace():
                out.append(" ")
            out.append(raw)
            out.append("\0")                    # (a mark: the figure ends here)
        elif "t" in r:
            t = r["t"]
            if out and out[-1] == "\0":
                out.pop()
                if t and not t[0].isspace() and t[0] not in ",;:.!?":
                    t = " " + t
            out.append(t)
    return "".join(x for x in out if x != "\0").replace("|", "\\|")


def chart_json(b: dict, figures: dict) -> dict:
    """A chart as data, for report.md's fenced `chart` block: the plan's shape, a point per
    category with each series' value as printed."""
    m = charts_svg.model(b, figures)
    names = [s["name"] or ("value" if len(m.series) == 1 else f"series {chr(97 + i)}") for i, s in enumerate(m.series)]
    points = []
    for ci, c in enumerate(m.cats):
        p = {"label": c["name"]}
        for si, nm in enumerate(names):
            cell = m.cells.get((ci, si))
            if cell is not None:
                p[nm] = cell.raw
        pic = [names[si] for si in range(len(names)) if (cell := m.cells.get((ci, si))) is not None and cell.picture]
        if pic:
            p["read_from_image"] = pic
        points.append(p)
    out = {"type": m.kind, "title": m.title, "unit": m.unit, "series": names, "points": points}
    if b.get("notes"):
        out["notes"] = [_md(n["runs"], figures) for n in b["notes"]]
    return out


def render_markdown_v2(doc: dict, base: str) -> str:
    m = doc["metadata"]
    f = doc["figures"]
    out = [f"# {m['company']}: {docmeta.name(m)}".rstrip(": "), "",
           f"> The PDF filing is the official document: [original PDF]({ORIGIN_PLACEHOLDER}{base}source.pdf). "
           "Figures below are copied from it unchanged.", ""]
    for s in doc["sections"]:
        out += [f"## {_md(s['heading'], f) or 'Section'}", ""]      # (a slug may hold a page number: no number of our own)
        for it in s["plan"]:
            for b in _item_blocks(it):
                out += _md_block(b, f, base)
    return "\n".join(out) + "\n"


def _md_block(b: dict, f: dict, base: str) -> list[str]:
    t = b["type"]
    if t == "heading":
        return ["#" * min(6, b["level"] + 1) + " " + _md(b["runs"], f), ""]
    if t == "paragraph":
        text = _md([r for r in b["runs"] if "pa" not in r], f)
        if b["role"] == "quote":
            return ["> " + text, ""]
        if b["role"] in ("footnote", "disclaimer", "note", "caption"):
            return [f"_{text.strip()}_", ""]
        if b["role"] == "label":
            return [f"**{text.strip()}**", ""]
        return [text, ""]
    if t == "list":
        lines: list[str] = []

        def walk(nodes, depth, ordered, start):
            for k, n in enumerate(nodes):
                mark = "-"            # (a number of our own is no figure of the PDF; its own marks are kept)
                own = (_md(n["marker"], f) + " ") if n["marker"] else ""
                lines.append("   " * depth + f"{mark} {own}{_md(n['runs'], f)}")
                walk(n["children"], depth + 1, n["ordered"], 1)
        walk(b["tree"], 0, bool(b.get("ordered")), b["start"])
        return lines + [""]
    if t == "table":
        out = []
        if b["caption"]:
            out += [f"_{_md(b['caption'], f)}_", ""]
        g0 = b["page_groups"][0]
        head = [""] * b["ncols"]
        if g0["header_rows"]:
            hr = g0["header_rows"][-1]
            head = [""] * hr["pad"]
            for c in hr["cells"]:
                head += [_md(c["runs"], f).replace("\n", " ")] + [""] * (c["colspan"] - 1)
        head = (head + [""] * b["ncols"])[: b["ncols"]]
        out.append("| " + " | ".join(head) + " |")
        out.append("|" + "---|" * b["ncols"])
        notes = []
        for g in b["page_groups"]:
            for r in g["rows"]:
                cells = ([_md(r["label"], f)] if r["label"] is not None else [])
                for c in r["cells"]:
                    cells += [_md(c["runs"], f)] + [""] * (c["colspan"] - 1)
                out.append("| " + " | ".join((cells + [""] * b["ncols"])[: b["ncols"]]) + " |")
            notes += [f"_{_md(n, f)}_" for n in g["notes"]]
        out.append("")
        for n in notes:
            out += [n, ""]
        return out
    if t == "chart":
        out = []
        if b["title"]:
            out += [f"**{_md(b['title'], f)}**", ""]
        out += ["```chart", json.dumps(chart_json(b, f), ensure_ascii=False), "```", ""]
        if b["texts"]:
            out += [" · ".join(_md(t, f) for t in b["texts"]), ""]
        return out
    if t == "diagram":
        lines = []
        if b["title"]:
            lines += [f"**{_md(b['title'], f)}**", ""]
        matrix = b.get("matrix")
        if matrix:
            lines.append("|  | " + " | ".join(_md(c, f) for c in matrix["columns"]) + " |")
            lines.append("|" + "---|" * (1 + len(matrix["columns"])))
            for row in matrix["rows"]:
                cells = ["<br>".join(_md(item, f) for item in cell) for cell in row["cells"]]
                lines.append("| " + " | ".join([_md(row["label"], f)] + cells) + " |")
            return lines + [""]
        for k, n in enumerate(b["nodes"]):
            bits = [x for x in (_md(n["title"], f), _md(n["runs"], f)) if x]
            lines.append("- " + ": ".join(bits))
            lines += [f"   - {_md(i, f)}" for i in n["items"]]
        for e in b["edge_list"]:
            lines.append(f"- {_md(e['from'], f)} → {_md(e['to'], f)}" + (f": {_md(e['label'], f)}" if e["label"] else ""))
        lines += [_md(t, f) for t in b["texts"]]
        return lines + [""]
    if t == "image":
        out = [f"![{im['alt']}]({ORIGIN_PLACEHOLDER}{base}{im['file']})" for im in b["files"]] or [f"_{b['alt']}_"]
        if b["caption"]:
            out.append(f"_{_md(b['caption'], f)}_")
        out += [_md(o, f) for o in b["overlay"]]
        # Headings printed inside a panel's cut are part of its vector artwork. Markdown emits
        # image links instead of that artwork, so retain each heading here if absent.
        words = [im["alt"] for im in b["files"]] or [b["alt"]]
        words += [_md(b["caption"], f), *(_md(o, f) for o in b["overlay"])]
        lead = []
        for heading in b.get("_cut_headings") or ():
            label = _md(heading["runs"], f).strip()
            match = re.compile(r"(?<!\w)" + re.escape(" ".join(label.split())) + r"(?!\w)", re.I)
            if label and not any(match.search(" ".join(text.split())) for text in words):
                lead += _md_block(heading, f, base)
        out = lead + out
        return out + [""]
    if t == "kpi_tiles":
        return [f"- **{_md(x['value'], f)}** {_md(x['label'], f)}" + (f" · {_md(x['change'], f)}" if x["change"] else "")
                for x in b["tiles"]] + [""]
    return []


def figures_v2(doc: dict, base: str) -> tuple[str, str]:
    """figures.json and figures.csv: one record per figure (records.export_rows): its row, column,
    period, basis and sign as its page sets them, and its unit as the page prints it (none when
    the page prints none; never the report's unit by default)."""
    from app.v2 import records
    m = doc["metadata"]
    rows = records.export_rows(doc)
    js = json.dumps({"report": {k: m.get(k) for k in ("company", "report_type", "fiscal_year", "period", "period_label",
                                                     "currency", "reporting_unit")},
                     "source_pdf": {"url": f"{ORIGIN_PLACEHOLDER}{base}source.pdf",
                                    "sha256": (m.get("source_pdf") or {}).get("sha256")},
                     "note": "raw = exactly as printed in the PDF; value = normalised decimal string (signed); "
                             "row_label / column / period / basis = where the figure sits on its page; unit = the unit "
                             "the page prints for it (unit_from: where it is printed; empty when the page prints "
                             "none), scale = its money scale when the unit names one ('absolute' = in the currency "
                             "itself); method picture = read from a chart's image, not printed as text. The PDF is "
                             "the official source.",
                     "figures": rows}, ensure_ascii=False, indent=1)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=records.EXPORT_FIELDS)
    w.writeheader()
    for r in rows:
        w.writerow({**r, "bbox": " ".join(str(x) for x in r["bbox"] or [])})
    return js, buf.getvalue()


# ------------------------------------------------------------------ the pages

_CH = "".join(f".v2c .s{i}{{fill:var(--ch-{i})}}.v2c path.ln.s{i}{{fill:none;stroke:var(--ch-{i})}}"
              f".v2c-legend .sw.s{i}{{background:var(--ch-{i})}}.v2c .val.in.k{i}{{fill:var(--ch-ink-{i})}}"
              for i in range(charts_svg.SLOTS))


def chart_colors(theme: dict) -> list[tuple[str, str]]:
    """The chart series colours (charts_svg.SLOTS, in a fixed order) built from the theme's own
    colours — its primary and secondary, lighter steps of each toward the page, a blend of the
    two, its muted grey — each with the ink (white or the theme's text colour) that reads on it."""
    c = theme["colors"]
    bg, pri, sec = c["background"], c["primary"], c["secondary"]
    mix = theming._mix
    cols = [pri, mix(pri, bg, 0.45), sec, mix(sec, bg, 0.5), mix(pri, bg, 0.75), c["muted"], mix(pri, sec, 0.5),
            mix(sec, bg, 0.75)]
    ink = lambda col: "#FFFFFF" if theming.contrast("#FFFFFF", col) >= theming.contrast(c["text"], col) else c["text"]  # noqa: E731
    return [(col, ink(col)) for col in cols]


def chart_vars(theme: dict) -> str:
    return ":root{" + "".join(f"--ch-{i}:{col};--ch-ink-{i}:{ink};" for i, (col, ink) in enumerate(chart_colors(theme))) + "}"

# A free-trial build's locked pages (app.trial): grey lines of text, blurred, under a note.
LOCKED_CSS = """
.v2-locked{position:relative;margin:clamp(26px,4vw,44px) auto;max-width:860px;border:1px solid var(--c-border);border-radius:14px;overflow:hidden;min-height:300px}
.v2-locked-pages{filter:blur(5px);opacity:.7;padding:28px 32px;user-select:none;pointer-events:none}
.v2-locked-pages i{display:block;height:11px;margin:0 0 13px;border-radius:6px;background:var(--c-border)}
.v2-locked-pages i:nth-child(4n){width:62%;height:16px;margin-top:22px;background:var(--c-muted)}
.v2-locked-pages i:nth-child(3n){width:88%}.v2-locked-pages i:nth-child(5n){width:74%}
.v2-locked-note{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;padding:24px}
.v2-locked-note div{background:var(--c-bg,#fff);border:1px solid var(--c-border);border-radius:12px;padding:20px 24px;max-width:430px;box-shadow:0 10px 30px rgba(0,0,0,.08)}
.v2-locked-note strong{display:block;font-size:1.08em;margin-bottom:.35em}
.v2-locked-note p{margin:0;color:var(--c-muted);font-size:.95em;line-height:1.55}
.v2-locked-note a.v2-upgrade{display:inline-block;margin-top:14px;padding:9px 20px;border-radius:999px;background:var(--c-primary);color:var(--c-on-primary);font-weight:600;font-size:.95em;text-decoration:none;box-shadow:0 2px 8px rgba(0,0,0,.12)}
.v2-locked-note a.v2-upgrade:hover{filter:brightness(1.08)}
.v2-locked-note a.v2-upgrade:focus-visible{outline:2px solid var(--c-focus,var(--c-primary));outline-offset:2px}
"""


def upgrade_href() -> str:
    """Where a free-trial build's "Upgrade" button leads: the platform's public pricing page
    (it opens for anyone, signed in or not; the site itself may be on the client's domain)."""
    from app.config import get_settings
    return f"{get_settings().dashboard_url}/pricing"

V2_CSS = """
/* ---- v2: the report document drawn as web content (no picture cut-outs, no laid-over text) ---- */
.v2 .web-body>*{max-width:860px;margin-left:auto;margin-right:auto}
.v2-sec{padding:clamp(26px,4vw,44px) 0;border-top:1px solid var(--c-border);scroll-margin-top:80px;color:var(--c-text)}
.v2 .web-body>.v2-sec:first-child,.web-main .v2-sec:first-of-type{border-top:0}
.web-main .v2-sec{padding-top:6px}
.v2-sec-h{font-size:clamp(1.35em,2.4vw,1.75em);line-height:1.25;margin:0 0 .7em}
.v2-sec h2,.v2-sec h3,.v2-sec h4{margin:1.3em 0 .5em;line-height:1.3}
.v2-sec h3{font-size:1.18em}.v2-sec h4{font-size:1.05em}
.v2-body,.v2-sec{font-size:1.04em;line-height:1.72}
.v2-sec p{margin:0 0 .95em}
.v2-pm{display:block;margin:0 0 .5em;font-size:.72em;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--c-muted);scroll-margin-top:92px}
.v2-pm+.v2-pm{display:none}
.v2-pm-row>td{padding:12px 18px 4px!important;text-align:left!important;border-bottom:0;background:transparent}
.v2-pm-row .v2-pm{margin:0}
.v2-note{font-size:.96em;color:var(--c-muted);border-left:3px solid var(--c-primary-line);padding-left:.85em}
.v2-footnote{font-size:.82em;line-height:1.5;color:var(--c-muted)}
.v2-caption{font-size:.9em;color:var(--c-muted)}
.v2-quote{margin:1.3em 0;padding:.1em 0 .1em 1.1em;border-left:4px solid var(--c-primary);font-size:1.08em;font-style:italic}
.v2-quote p{margin:0}
.v2-disclaimer{font-size:.8em;line-height:1.5;color:var(--c-muted)}
.v2-label{font-size:.82em;font-weight:700;letter-spacing:.05em;text-transform:uppercase;color:var(--c-link);margin:1.1em 0 .3em!important}
.v2-pm-t{text-transform:none;letter-spacing:0;font-weight:500}
.v2-pm-rep{display:block;margin:.2em 0 .5em;font-size:.82em;font-weight:500;color:var(--c-muted)}
.v2-pm-row .v2-pm-rep{display:inline;margin:0 0 0 .8em}
.v2-list{margin:0 0 1em;padding-left:1.45em}.v2-list .v2-list{margin:.3em 0 .2em}
.v2-list.v2-marked{list-style:none;padding-left:0}.v2-marked .v2-marked{padding-left:1.6em}
.v2-marked>li{display:flex;gap:.55em;align-items:baseline}
.v2-li-m{flex:none;color:var(--c-link);font-variant-numeric:tabular-nums;min-width:1.1em}
.v2-li-b{flex:1 1 auto;min-width:0}.v2-li-m:empty::before{content:"•"}
.v2-pic{display:inline-block;vertical-align:middle;max-height:2.2em;width:auto;margin:0 .5em .2em 0}
.v2-gcap{margin-left:.8em;font-weight:600;color:var(--c-text)}
.v2-note-row>td{text-align:left!important;white-space:normal!important;font-size:.84em;color:var(--c-muted)}
.v2-d-texts,.v2c-texts{display:flex;flex-wrap:wrap;gap:2px 14px;margin:.6em 0 0;font-size:.84em;color:var(--c-muted)}
.v2-img-many{display:flex;flex-wrap:wrap;gap:12px;align-items:center}.v2-img-many figcaption{flex-basis:100%}
.v2-img-o{display:block}
.v2-img-group svg{display:block;height:auto;max-width:100%}
.v2-gallery .v2-img-row{grid-column:1/-1}
.v2-list li{margin:.32em 0}.v2-list li::marker{color:var(--c-link)}
/* tables: one <table>; each page group's header rows again at its top, as the PDF prints them */
.table-wrap.v2-table{box-shadow:none;border-radius:10px}
.table-wrap table tbody tr.v2-rep-head>th{position:static;background:var(--c-primary-deep);color:var(--c-on-primary-deep);text-align:right;font-weight:700;font-size:.86em;white-space:pre-line}
.table-wrap table tbody tr.v2-rep-head>th:first-child{position:sticky;left:0;text-align:left}
.v2-table td.tl{text-align:left;white-space:normal;min-width:8em}
.v2-table td.tl,.v2-table tbody th{overflow-wrap:anywhere}
/* a wide table (six columns or more) runs the page's full width, past the text's measure, so its
   columns and its row names get room; still wider, it scrolls inside its box (the page never
   does), and soft shadows at the box's edges show there is more to see */
.v2-sec .table-wrap.v2-wide{width:min(1040px,calc(100vw - 32px));max-width:none;margin-left:calc(50% - min(520px,50vw - 16px))}
.v2-wide table tbody th{min-width:12em}
/* a table of twelve columns or more (a column per reserve, per year) is set tighter still, so it fits
   the wide width at 1440px instead of scrolling: smaller type, narrow cell sides, a cell's figures free
   to wrap at a space, its column names a little smaller and hyphenated (never broken mid-word), the cells
   of its repeated header rows no wider than their words; its row names keep 11em. Only what can't fit even so scrolls, inside its box. */
.table-wrap.v2-table table:has(tr>:nth-child(12)){font-size:.74em}
.table-wrap.v2-table table:has(tr>:nth-child(12)) :is(th,td){padding-left:4px;padding-right:4px}
.table-wrap.v2-table table:has(tr>:nth-child(12)) :is(thead th,tbody tr.v2-rep-head>th){hyphens:auto;-webkit-hyphens:auto;font-size:.8em}
.table-wrap.v2-table table:has(tr>:nth-child(12)) tbody tr.v2-rep-head>th:not(:first-child){min-width:0;overflow-wrap:normal}
.table-wrap.v2-table table:has(tr>:nth-child(12)) td{white-space:normal}
.table-wrap.v2-table table:has(tr>:nth-child(12)) tbody th[scope=row]{min-width:11em}
.table-wrap.v2-table{background:linear-gradient(to right,var(--c-background) 30%,rgba(255,255,255,0)) left center/32px 100% no-repeat local,linear-gradient(to left,var(--c-background) 30%,rgba(255,255,255,0)) right center/32px 100% no-repeat local,radial-gradient(farthest-side at 0 50%,rgba(0,0,0,.18),rgba(0,0,0,0)) left center/12px 100% no-repeat scroll,radial-gradient(farthest-side at 100% 50%,rgba(0,0,0,.18),rgba(0,0,0,0)) right center/12px 100% no-repeat scroll;background-color:var(--c-background)}
/* charts: drawn from the data, in the theme's colours */
.v2-chart{margin:1.6em 0 1.9em;display:grid;grid-template-columns:minmax(0,1fr);grid-template-areas:"cap" "legend" "plot" "notes" "data"}
.v2-chart>figcaption{display:contents}
.v2c-title{grid-area:cap;font-family:var(--font-heading);font-weight:700;font-size:1.04em;line-height:1.35;margin:0 0 .55em}
.v2c-unit{font-weight:500;color:var(--c-muted)}
.v2c-notes{grid-area:notes;display:block;margin:.5em 0 0}
.v2c-note{display:block;font-size:.82em;line-height:1.5;color:var(--c-muted)}
.v2c-legend{grid-area:legend;list-style:none;display:flex;flex-wrap:wrap;gap:4px 18px;margin:0 0 10px;padding:0;font-size:.86em;line-height:1.4;color:var(--c-text)}
.v2c-legend li{display:inline-flex;align-items:center;gap:7px}
.v2c-legend .sw{display:inline-block;width:12px;height:12px;border-radius:3px;flex:none}
.v2c-legend .sw.ln{height:3px;width:16px;border-radius:2px}
.v2c-plot{grid-area:plot;min-width:0;container-type:inline-size}
/* value labels in a narrow column (charts_svg.NARROW): smaller, or turned along their bars */
@container (max-width:560px){.v2c .sm{font-size:10px}.v2c .wd{display:none}}
@container (min-width:561px){.v2c .tn{display:none}}
.v2c-img{grid-area:plot;display:block;max-width:100%;height:auto;margin:0 auto;border-radius:8px}
.v2-data{grid-area:data;margin:.7em 0 0}
.v2-data>summary{cursor:pointer;font-weight:650;color:var(--c-link);font-size:.88em}
.v2-data .table-wrap{margin:.6em 0 0;box-shadow:none;border-radius:10px}
.v2-parts{margin:.6em 0 0;padding-left:1.4em;font-size:.92em;line-height:1.55}.v2-parts>li{margin:.35em 0}.v2-part-l{font-weight:650}.v2-part-t{display:block}.v2-parts ul{margin:.15em 0 0;padding-left:1.1em}
.v2-chart-pic .v2-data>summary{display:none}
.pic-mark{color:var(--c-muted);font-size:.78em;margin-left:2px;vertical-align:super}
.v2-pic-note{font-size:.8em;color:var(--c-muted);margin:.45em 0 0}
.v2c{display:block;overflow:visible;font-family:var(--font-body)}
.v2c text{font-size:12px;fill:var(--c-text)}
.v2c .cat{fill:var(--c-muted)}
.v2c .val{font-variant-numeric:tabular-nums;font-weight:600}
.v2c .val.pic{font-style:italic;font-weight:500}
.v2c .val.in{font-weight:600}
.v2c .base{stroke:var(--c-muted);stroke-width:1}
.v2c .sep{stroke:var(--c-border);stroke-dasharray:3 3}
.v2c .bar,.v2c .sl{stroke:var(--c-background);stroke-width:1.5}
.v2c path.ln{stroke-width:2.5;stroke-linejoin:round;stroke-linecap:round}
.v2c .ar{stroke:none;opacity:.22}
.v2c .mk{stroke:var(--c-background);stroke-width:2}
.v2c .lead{fill:none;stroke:var(--c-muted);stroke-width:1}
.v2c rect:hover,.v2c path.sl:hover,.v2c circle:hover{opacity:.82}
/* charts, diagrams and picture tables as the PDF prints them, cut from their page */
.v2-unit{margin:1.6em 0 1.9em}
/* a folded details element lays out nothing but its summary (its table and notes take no room at all) */
details:not([open])>:not(summary){display:none}
.v2-cut-box{min-width:0}
.v2-cut{display:block;height:auto;margin:0}
.v2-cut-box{width:var(--share,100%);min-width:min(100%,300px);max-width:100%}
.v2-group{margin:1.2em 0;container-type:inline-size}.v2-group>.v2-h{margin-top:0}.v2-group-grid{display:grid;grid-template-columns:repeat(var(--gc,2),minmax(0,1fr));gap:16px;align-items:start;max-width:var(--gw,none)}.v2-group-cell{min-width:0}.v2-group-cell .v2-unit{margin:0}.v2-group-cell .v2-cut-box{width:100%;min-width:0}
@container (max-width:640px){.v2-group-grid{grid-template-columns:repeat(var(--gm,1),minmax(0,1fr))}}
@container (max-width:400px){.v2-group-grid{grid-template-columns:minmax(0,1fr)}}
.v2-row{display:flex;flex-wrap:wrap;gap:16px;align-items:flex-start;justify-content:space-between;max-width:var(--rw,none);margin:1.2em 0}.v2-row-cell{flex:var(--w,1) 1 0%;min-width:min(100%,220px,var(--m,220px));max-width:var(--m,none)}.v2-row-cell .v2-unit{margin:0}.v2-row-cell .v2-cut-box{width:100%;min-width:0}
.v2-cards{display:flex;flex-wrap:wrap;gap:16px;align-items:stretch;margin:1.4em 0}
.v2-card{flex:var(--w,1) 1 0%;min-width:min(100%,200px);box-sizing:border-box;padding:14px 16px;border:1px solid var(--c-border);border-radius:12px;background:var(--c-surface)}
.v2-card>:first-child{margin-top:0}.v2-card>:last-child{margin-bottom:0}.v2-card .v2-img{margin:.8em 0}.v2-card .v2-gallery{margin:.8em 0}
.v2-card-fig{min-width:min(100%,140px);padding:0;border:0;background:none;text-align:center}.v2-card-fig .v2-img{margin:0}
.v2-card-fig .v2-img:not(.v2-img-many)>img{width:min(100%,var(--pw,100%));object-fit:contain}
.v2-unit .v2c-note{margin:.5em 0 0;font-size:.82em;line-height:1.5;color:var(--c-muted)}
.v2-unit .v2-far{margin:.35em 0;font-size:.9em;line-height:1.45}
.v2-mark{display:inline-block;vertical-align:-.15em;margin-right:.3em}
.v2-mark-word{white-space:nowrap}
/* diagrams: steps in order, or boxes, in reading order (nothing placed over anything) */
.v2-diagram{margin:1.5em 0}
.v2-d-title{display:block;font-family:var(--font-heading);font-weight:700;margin:0 0 .7em}
.v2-steps{list-style:none;margin:0;padding:0}
.v2-step{display:grid;grid-template-columns:26px minmax(0,1fr);gap:10px;padding:0 0 16px;
  background:linear-gradient(var(--c-primary-line),var(--c-primary-line)) 12px 20px/2px calc(100% - 14px) no-repeat}
.v2-step:last-child{background:none;padding-bottom:0}
.v2-step::before{content:"";width:12px;height:12px;margin:7px 0 0 7px;border-radius:50%;background:var(--c-primary);box-shadow:0 0 0 4px var(--c-primary-soft)}
.v2-cycle::after{content:"↺";display:block;margin:2px 0 0 4px;color:var(--c-link);font-size:1.2em}
.v2-node-t{display:block;font-weight:700;color:var(--c-text);line-height:1.4}
.v2-node p{margin:.2em 0 0}.v2-node ul{margin:.35em 0 0;padding-left:1.2em}.v2-node li{margin:.15em 0}
.v2-boxes{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,200px),1fr));gap:12px}
.v2-box{padding:14px 16px;border:1px solid var(--c-border);border-top:3px solid var(--c-primary);border-radius:12px;background:var(--c-surface);line-height:1.55}
.v2-d-matrix_quadrant .v2-boxes{grid-template-columns:repeat(2,minmax(0,1fr))}
.v2-hub{grid-column:1/-1;background:var(--c-primary-soft);border-color:var(--c-primary-line);text-align:center}
.v2-d-pyramid .v2-boxes{grid-template-columns:minmax(0,1fr);justify-items:center}
.v2-d-pyramid .v2-box{width:calc(45% + 55% * var(--i) / var(--d));text-align:center}
.v2-tree,.v2-tree ul{list-style:none;margin:0;padding-left:1.2em;border-left:2px solid var(--c-primary-line)}
.v2-tree{padding-left:.9em}.v2-tree li{margin:.45em 0}
.v2-tree .v2-node{display:inline-block;padding:6px 12px;border:1px solid var(--c-border);border-left:3px solid var(--c-primary);border-radius:8px;background:var(--c-surface)}
.v2-tree .v2-node p{margin:0}
.v2-edges{margin:.8em 0 0;padding-left:1.2em;font-size:.9em;color:var(--c-muted)}
/* images: the PDF's own picture files */
.v2-img{margin:1.4em 0}
.v2-img img{max-width:min(100%,var(--pw,100%));height:auto;max-height:min(75vh,560px);width:auto;border-radius:10px}
.v2-img img.v2-on-dark,.v2-pic.v2-on-dark{background:var(--c-hero-a);padding:10px 14px;border-radius:8px;box-sizing:content-box}
.v2-img-logo img,.v2-img-icon img,.v2-img-qr_code img{border-radius:0}
.v2-img-logo img{max-height:96px;width:auto}.v2-img-icon img{max-height:56px;width:auto}
.v2-img figcaption{margin-top:.5em;font-size:.88em;color:var(--c-muted);line-height:1.5}
.v2-gallery{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,180px),1fr));gap:16px;align-items:center;margin:1.4em 0}
.v2-gallery .v2-img{margin:0}
.v2-gallery.v2-g-logo,.v2-gallery.v2-g-icon{grid-template-columns:repeat(auto-fill,minmax(110px,1fr))}
/* KPI tiles */
.v2-kpis{list-style:none;margin:1.3em 0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,160px),1fr));gap:12px}
.v2-kpi{display:flex;flex-direction:column;gap:4px;padding:14px 16px;border-radius:12px;background:var(--c-surface);border:1px solid var(--c-border);border-top:3px solid var(--c-primary)}
.v2-kpi-v{font-family:var(--font-heading);font-size:1.6em;font-weight:750;line-height:1.15;color:var(--c-link);font-variant-numeric:tabular-nums}
.v2-kpi-l{font-size:.92em;line-height:1.4;color:var(--c-text)}
.v2-kpi-c{font-size:.86em;font-weight:600;color:var(--c-muted)}
""" + _CH


def chart_view(b: dict, figures: dict) -> dict:
    """What the template needs for a chart: its SVG (None: not drawn), legend and values table."""
    svg = charts_svg.chart_svg(b, figures, uid=f"{b['id']}-svg")
    return {"svg": svg, "legend": charts_svg.legend(b, figures) if svg else [],
            "table": charts_svg.values_table(b, figures)}


site._ENV.globals["chart_view"] = chart_view
site._ENV.globals["values_table"] = charts_svg.values_table
site._ENV.globals["picture_group"] = picture_group
site._ENV.globals["group_share"] = group_share


# ------------------------------------------------------------------ charts and diagrams as the PDF prints them

UNIT_TYPES = ("chart", "diagram")
PICTURE_FILES = ("photo", "product_photo", "logo", "icon", "qr_code")
# blocks a chart or diagram takes in when they lie wholly inside it (its callouts, the words in its
# boxes); a text table, another chart or diagram always stays a block of its own
TAKEN_TYPES = ("paragraph", "heading", "list", "kpi_tiles", "image", "other") + PARA_ROLES


def _title_only(o: dict) -> bool:
    """A diagram its labels left with nothing but its title (its boxes and pictures given to a
    neighbour): a title, which a cut lying round it takes in like a heading."""
    if o.get("type") != "diagram" or any("-i" in str(i) for i in o.get("ids") or []):
        return False
    return not any(isinstance(nd, dict) and (nd.get("ids") or _runs(nd.get("runs")) or _runs(nd.get("title")))
                   for nd in o.get("nodes") or [])


def _id_page(pid: str) -> int | None:
    m = re.match(r"^p(\d+)-", str(pid))
    return int(m.group(1)) if m else None


def _picture_table(b: dict) -> bool:
    """A table the PDF prints as a picture: no words in any cell."""
    if b.get("type") != "table":
        return False
    for g in b.get("page_groups") or [b]:
        for r in (g.get("rows") or []) + [{"cells": h} for h in (g.get("header_rows") or [])]:
            cells = r.get("cells") if isinstance(r, dict) else r
            if any(_runs(c.get("runs") if isinstance(c, dict) else c) for c in cells or []):
                return False
    return any(str(i).split("-")[1].startswith("i") for i in b.get("ids") or [] if "-" in str(i))


def _tile_table(b: dict) -> bool:
    """A table of a row or two (header rows counted): figures set out side by side, as tiles are."""
    if b.get("type") != "table":
        return False
    rows = sum(len(g.get("rows") or []) + len(g.get("header_rows") or []) for g in b.get("page_groups") or [b])
    return 0 < rows <= 2


def _marks_by(b: dict, on_page: dict, marks: list, blocks: list) -> list:
    """The drawn direction marks of a page (assemble's `marks`) set by the block's words — on their
    line, or over or under a number — that no other block holds."""
    from app.v2 import marks as mk
    words = [on_page[i] for i in b.get("ids") or [] if i in on_page and on_page[i].kind == "text"]
    if not words or not marks:
        return []
    others = {i for o in blocks if o is not b for i in o.get("ids") or []}
    boxes = [tuple(w.bbox) for w in words]
    nums = [tuple(w.bbox) for w in words if any(ch.isdigit() for ch in str(w.data.get("text") or ""))]
    out = []
    for m in marks:
        p = on_page.get(m["id"])
        if p is None or (m["id"] in others and m["id"] not in (b.get("ids") or [])):
            continue
        if m["id"] in (b.get("ids") or []) or mk._by_number(tuple(m["bbox"]), nums) or mk._by_words(tuple(m["bbox"]), boxes):
            out.append(p)
    return out


def _tile_crops(blocks: list, pp: dict, marks_of: dict) -> tuple[dict, set]:
    """For each table set out as tiles with direction marks by its words (_tile_table, _marks_by): the
    box it is cut to — its cells' words and its marks, not the rules and frames its label reached out
    to — and the words of its caption printed apart from it, inside another such table's box: those
    are that table's lettering (a row of tile names the reading gave the wrong table), shown in its
    cut as printed and no one else's."""
    crops: dict[str, tuple] = {}
    pages: dict[str, int] = {}
    caps: dict[str, list] = {}
    for b in blocks:
        n = _page_of(b)
        if not n or n not in pp or not _tile_table(b) or b.get("taken_into"):
            continue
        on_page = {p.id: p for p in pp[n]}
        marked = _marks_by(b, on_page, marks_of.get(n) or [], blocks)
        if not marked:
            continue
        cap = {i for g in b.get("page_groups") or [b] for i in ((g.get("caption") or {}).get("ids") or [])}
        words = [on_page[i] for i in b.get("ids") or [] if i in on_page and on_page[i].kind == "text" and i not in cap]
        if not words:
            continue
        crops[b["id"]] = cutouts._union([p.bbox for p in words + marked])
        pages[b["id"]] = n
        caps[b["id"]] = [on_page[i] for i in cap if i in on_page]
    released: set[str] = set()
    for bid, words in caps.items():
        for w in words:
            if not cutouts._centre_in(w, crops[bid]) and any(
                    o != bid and pages[o] == pages[bid] and cutouts._centre_in(w, box) for o, box in crops.items()):
                released.add(w.id)
    return crops, released


def _stepped_table(b: dict) -> bool:
    """A "table" whose every row holds one filled cell, the filled column moving across the table
    from row to row (28% under 2000, 31% under 2010…; award boxes set four to a row): no table but
    words set side by side in boxes or over bars, which a grid of rows and columns only scatters.
    It is cut as the PDF prints it."""
    if b.get("type") != "table":
        return False
    cols = []
    for g in b.get("page_groups") or [b]:
        for r in g.get("rows") or []:
            cells = r.get("cells") if isinstance(r, dict) else r
            filled = [k for k, c in enumerate(cells or []) if _runs(c.get("runs") if isinstance(c, dict) else c)]
            if len(filled) != 1:
                return False
            cols.append(filled[0])
    return len(cols) >= 3 and len(set(cols)) >= 2


PANEL_MIN = 0.01          # a filled shape or picture this share of the page or more can be a tile's panel
PANEL_PROSE = 60          # words of running text a panel cut may take in at most (prose stays HTML text)
TEXT_TYPES = ("paragraph", "list", "heading", "other") + PARA_ROLES


def _words_of(b: dict) -> int:
    n = len(" ".join(r.get("t", "") for r in _runs(b.get("runs"))).split())
    for it in b.get("items") or []:
        n += len(" ".join(r.get("t", "") for r in _runs(it.get("runs") if isinstance(it, dict) else it)).split())
    return n


def _stray_words(b: dict, on_page: dict, blocks: list) -> set[str]:
    """A KPI tiles block's words printed far from the rest of it — more than NEAR_LINES of its line
    heights from every other word of it — and less than half as far from another tiles block's words:
    a line of another tile the labels gave it (that tile's badge, across the spread). No part of its
    panel: they stay where they are printed, in the panel they sit on."""
    words = [on_page[i] for i in b.get("ids") or [] if i in on_page and on_page[i].kind == "text" and _real(on_page[i])]
    tiles = [on_page[i] for o in blocks if o is not b and o.get("type") == "kpi_tiles"
             for i in o.get("ids") or [] if i in on_page and on_page[i].kind == "text"]
    if len(words) < 3 or not tiles:
        return set()
    line = _line_h(words)
    out = set()
    for w in words:
        own = min(cutouts._gap(w.bbox, q.bbox) for q in words if q is not w)
        if own > NEAR_LINES * line and 2 * min(cutouts._gap(w.bbox, q.bbox) for q in tiles) < own:
            out.add(w.id)
    return out


def _paint_seq(p) -> int | None:
    """A drawn shape's place in the order the page paints its shapes (pieces.py numbers them so)."""
    m = re.search(r"-d(\d+)$", p.id)
    return int(m.group(1)) if m else None


def plan_panels(doc: dict, pp: dict, units: dict, used: set | None = None) -> None:
    """KPI tiles set on panels of their own (an infographic: tiles on coloured shapes, with icons and
    photos) are cut as the PDF prints them: the panels the tiles sit on, grown to every panel and
    block lying with them, as one unit under its first block (the rest `taken_into` it). Not when the
    panels would take in a chart, diagram or table, or more running text than PANEL_PROSE words
    (the notes read after all its tiles are left out first: they stay text, after the cut). A tile's
    stray line (_stray_words) is no part of its panel; it shows in the cut of the panel it is printed on."""
    hf = {p.get("page"): set(p.get("header_footer_ids") or []) for p in doc.get("pages") or []}
    heads = {i for s in doc.get("sections") or [] for i in s.get("heading_ids") or []}
    taken_heads = _heads_taken(doc, pp)       # (what a cut leaves out: not a picture's own lettering)
    blocks = [b for s in doc.get("sections") or [] for b in s.get("blocks") or [] if b.get("type") != "page_marker"]
    split_grounds: set = set()        # (grounds a panel was bounded on: the next tiles on them are bounded too)
    strays: dict[str, set] = {}
    for o in blocks:
        m = _page_of(o)
        if o.get("type") == "kpi_tiles" and m in pp:
            got = _stray_words(o, {p.id: p for p in pp[m]}, [x for x in blocks if _page_of(x) == m])
            if got:
                strays[o["id"]] = got
    for seed in blocks:
        n = _page_of(seed)
        if seed.get("type") != "kpi_tiles" or seed.get("taken_into") or seed["id"] in units or n not in pp:
            continue
        on_page = {p.id: p for p in pp[n]}
        page_rect = (0.0, 0.0, max(p.bbox[2] for p in pp[n]), max(p.bbox[3] for p in pp[n]))
        for pg in doc.get("pages") or []:
            if pg.get("page") == n and pg.get("width"):
                page_rect = (0.0, 0.0, float(pg["width"]), float(pg["height"]))
        area = cutouts._area(page_rect)
        owned = {i for o in blocks for i in o.get("ids") or []}
        frames = [p for p in pp[n] if p.id not in owned and p.id not in hf.get(n, set())
                  and (p.kind == "image" or (p.kind == "drawing" and p.data.get("fill")))
                  and PANEL_MIN * area <= cutouts._area(p.bbox) < cutouts.GROUND_SHARE * area]
        here = [o for o in blocks if _page_of(o) == n and not o.get("taken_into") and o["id"] not in units]
        pieces = lambda o: [on_page[i] for i in o.get("ids") or [] if i in on_page and i not in strays.get(o["id"], ())]  # noqa: E731
        # (a shape the page paints before an opaque ground is hidden where the ground covers it: it holds
        # no words there — a title band's shape reaching down under the page's ground is no tile's panel)
        grounds = [p for p in pp[n] if p.kind == "drawing" and p.data.get("fill")
                   and cutouts._area(p.bbox) >= cutouts.GROUND_SHARE * area and _paint_seq(p) is not None]

        def holds(f, p) -> bool:
            if not cutouts._centre_in(p, f.bbox):
                return False
            k = _paint_seq(f) if f.kind == "drawing" else None
            return k is None or not any(_paint_seq(g) > k and cutouts._centre_in(p, g.bbox) for g in grounds)
        held = [f for f in frames if any(holds(f, p) for p in pieces(seed) if p.kind == "text")]
        if not held:
            # (the tiles' words lie on a shape the page hides under a ground painted after it: the panel
            # they are seen on is that ground, the smallest such, where it doesn't reach the page's edges)
            words = [p for p in pieces(seed) if p.kind == "text"]
            hid = [f for f in frames if f.kind == "drawing" and any(cutouts._centre_in(p, f.bbox) for p in words)]
            over = [g for g in grounds if any(_paint_seq(g) > _paint_seq(f) for f in hid)
                    and all(cutouts._centre_in(p, g.bbox) for p in words)
                    and g.bbox[0] > page_rect[0] and g.bbox[2] < page_rect[2] and g.bbox[3] < page_rect[3]]
            held = sorted(over, key=lambda g: cutouts._area(g.bbox))[:1]
        if not held:
            continue
        order = {o["id"]: k for k, o in enumerate(blocks)}

        def grow(here_, bound) -> tuple:
            """(ok, group, held) of the panel grown from the seed over `here_`, its frames counted by
            `bound` (a frame's box, or the part of it the unit may take)."""
            group_, held_ = [seed], list(held)
            for _ in range(6):
                region = cutouts._union([p.bbox for o in group_ for p in pieces(o)] + [bound(f) for f in held_])
                grown = False
                for o in here_:
                    if o in group_:
                        continue
                    ps = pieces(o)
                    if not ps or not any(cutouts._area(cutouts._inter(p.bbox, region)) > 0 for p in ps):
                        continue
                    if o.get("type") in UNIT_TYPES or o.get("type") == "table" or not all(_id_page(i) == n for i in o.get("ids") or []):
                        return False, group_, held_
                    group_.append(o)
                    grown = True
                for f in frames:
                    if f not in held_ and any(holds(f, p) for o in group_ for p in pieces(o) if p.kind == "text"):
                        held_.append(f)
                        grown = True
                if not grown:
                    break
            return True, group_, held_
        ok, group, held = grow(here, lambda f: f.bbox)
        bounded = None
        # (a panel grown across headings of the page set outside its ground — goals each under its own
        # title, printed over its photo, their tiles on one column's tint — is one panel per heading:
        # the seed's part of the page is what is read between the headings before and after it, and
        # the shared ground counts only where that part's words lie on it, as their backdrop)
        if ok:
            heads_n = [order[h["id"]] for h in blocks if h.get("type") == "heading" and _page_of(h) == n]
            lo = max([k for k in heads_n if k < order[seed["id"]]], default=-1)
            hi = min([k for k in heads_n if k > order[seed["id"]]], default=len(blocks))

            def shared(f) -> bool:
                """A ground behind words of other headings' parts of the page too."""
                return any(cutouts._centre_in(p, f.bbox) for o in blocks if _page_of(o) == n and not lo < order[o["id"]] < hi
                           and o.get("type") != "heading" for p in pieces(o) if p.kind == "text")
            ks = sorted(order[o["id"]] for o in group)
            between = [h for h in blocks[ks[0] + 1:ks[-1]] if h.get("type") == "heading" and _page_of(h) == n and h not in group]
            across = bool(between) and not any(cutouts._centre_in(p, f.bbox) for h in between for p in pieces(h) for f in held)
            if across or any(f.id in split_grounds for f in held):
                inside = [o for o in here if lo < order[o["id"]] < hi]
                part = [p for o in inside for p in pieces(o)]

                def bounds(f) -> tuple | None:
                    if not shared(f):
                        return f.bbox
                    mine = [p.bbox for p in part if cutouts._centre_in(p, f.bbox)]
                    return cutouts._inter(f.bbox, cutouts._union(mine)) if mine else None
                ok, group, held = grow(inside, bounds)
                bounded = shared
                split_grounds.update(f.id for f in held if shared(f))
        if not ok:
            continue
        group.sort(key=lambda o: order[o["id"]])
        # (the notes read after all the panel's tiles — a legend, a footnote under one column — are left
        # out, last first, while the panel would take in more running text than PANEL_PROSE: they stay
        # text after the cut, taken out of its area)
        last = max((k for k, o in enumerate(group) if o.get("type") == "kpi_tiles"), default=len(group))
        # (and the notes printed under the panel's tiles, read after them all — a legend, a footnote under
        # one column — are no part of it whatever their length: they stay text after the cut, as the notes
        # printed beside a panel do; the shapes printed with them, a legend's marks and the rule over them,
        # go with them)
        tile_words = [p for o in group if o.get("type") == "kpi_tiles" for p in pieces(o) if p.kind == "text"]

        def under(o) -> bool:
            ws = [p for p in pieces(o) if p.kind == "text"]
            over = [t for t in tile_words if ws and t.bbox[0] < max(w.bbox[2] for w in ws) and t.bbox[2] > min(w.bbox[0] for w in ws)]
            return bool(over) and min(w.bbox[1] for w in ws) >= max(t.bbox[3] for t in over)
        notes = []
        while len(group) - 1 > last and group[-1].get("type") in TEXT_TYPES and under(group[-1]):
            notes.append(group.pop())
        while sum(_words_of(o) for o in group if o.get("type") in TEXT_TYPES) > PANEL_PROSE \
                and len(group) - 1 > last and group[-1].get("type") in TEXT_TYPES:
            group.pop()
        if sum(_words_of(o) for o in group if o.get("type") in TEXT_TYPES) > PANEL_PROSE:
            continue
        # (the unit stands where its first block that isn't a picture stands: a logo or a photo can
        # be left out of the page — a running logo, a picture shown already — and the unit with it)
        lead = next((o for o in group if o.get("type") != "image"), group[0])
        # (a ground behind other parts of the page too is not the unit's own: where it reaches the cut it
        # is the backdrop of the unit's words, clipped at the cut's edge)
        own = [p for o in group for p in pieces(o)] + [f for f in held if bounded is None or not bounded(f)]
        for o in group:
            if o is not lead:
                o["taken_into"] = lead["id"]
        content = {i for o in blocks if o not in group for i in o.get("ids") or []}
        # (another panel's stray line printed here, its own block cut already: shown here, as printed)
        content -= {i for o in blocks if o["id"] in strays and (o["id"] in units or o.get("taken_into") in units)
                    for i in strays[o["id"]]}
        if notes:
            # (a loose shape printed in the notes' lines, or within a line and a half of them: theirs)
            ws = [p for o in notes for p in pieces(o)]
            line = 1.5 * _line_h(ws)
            u = cutouts._union([p.bbox for p in ws])
            box = (u[0] - line, u[1] - line, u[2] + line, u[3] + line)
            owned_n = {i for o in blocks for i in o.get("ids") or []}
            content |= {p.id for p in pp[n] if p.kind == "drawing" and p.id not in owned_n and p.id not in {f.id for f in held}
                        and cutouts._inside(p.bbox, box, 0.0)}
        units[lead["id"]] = _unit(n, own, pp[n], cutouts.area_of(own, page_rect), content,
                                  hf.get(n, set()) | taken_heads, used if used is not None else set())
        units[lead["id"]]["page_w"] = page_rect[2] - page_rect[0]
    show_strays(blocks, pp, units, strays, doc.get("figures") or {}, doc.get("pages") or [])


def show_strays(blocks: list, pp: dict, units: dict, strays: dict, figures: dict, pages: list) -> None:
    """Each stray line (_stray_words) of a tiles block cut as a panel is shown all the same. When no
    cut shows it already (in a cut's area, not taken out of it), it shows
      - in the cut of another panel whose area holds it, whichever of the two was cut first (the panel
        cut before its block was took it out as another block's word);
      - else with the tiles it is printed among (the tiles block whose words are nearest it) when those
        show as themselves: a tile of its own, after their tile nearest it;
      - else beside its own block's cut, as text (above it when printed over it, else under it).
    Never nothing: the right-hand panel's "Achieved" tag the labels gave a left-hand tile, the
    right-hand tiles not cut, was on no web page."""
    bounds = {p["page"]: (0, 0, p["width"], p["height"]) for p in pages if p.get("width") and p.get("height")}
    for o in blocks:
        lead = o["id"] if o["id"] in units else o.get("taken_into")
        n = _page_of(o)
        if not strays.get(o["id"]) or lead not in units or n not in pp:
            continue
        on_page = {p.id: p for p in pp[n]}
        page_rect = bounds.get(n) or (0, 0, max(p.bbox[2] for p in pp[n]), max(p.bbox[3] for p in pp[n]))
        clips = {k: cutouts.area_of(u["own"], page_rect) for k, u in units.items() if u["page"] == n}
        # A cut that returns an image file cannot display PDF text printed over the photo.
        panels = {k: clip for k, clip in clips.items() if clip and
                  not ((pic := cutouts.picture_of(units[k]["own"], clip)) and pic.data.get("file"))}
        for i in sorted(strays[o["id"]], key=lambda i: (on_page[i].bbox[1], on_page[i].bbox[0])):
            w = on_page[i]
            holds = [(k, units[k]) for k, clip in panels.items() if cutouts._inside(w.bbox, clip)
                     and i not in units[k]["hidden"]]
            if any(i not in u["content"] and all(p.id != i for p in u["others"]) for _k, u in holds):
                continue
            home = next((u for k, u in holds if k != lead), None)
            if home is not None:
                home["content"].discard(i)
                home["others"] = [p for p in home["others"] if p.id != i]
                continue
            near = sorted((min(cutouts._gap(w.bbox, on_page[j].bbox) for j in ws), k, x)
                          for k, x in enumerate(blocks) if x is not o and x.get("type") == "kpi_tiles" and _page_of(x) == n
                          for ws in [[j for j in x.get("ids") or [] if j in on_page and on_page[j].kind == "text" and j != i]]
                          if ws)
            runs = _piece_runs(w, figures, n)
            if near and near[0][2]["id"] not in units and near[0][2].get("taken_into") not in units:
                x = near[0][2]
                tiles = x.setdefault("tiles", [])
                gaps = [min((cutouts._gap(w.bbox, on_page[j].bbox) for j in _tile_ids(t) if j in on_page), default=1e9)
                        for t in tiles]
                at = min(range(len(tiles)), key=lambda k: gaps[k]) + 1 if tiles else 0
                tiles.insert(at, {"label": {"ids": [i], "runs": runs}})
                x["ids"] = list(x.get("ids") or []) + [i]
                continue
            b = next(x for x in blocks if x["id"] == lead)
            clip = clips[lead]
            cy = (w.bbox[1] + w.bbox[3]) / 2
            up = w.bbox[3] <= clip[1] or (w.bbox[2] <= clip[0] and cy <= (clip[1] + clip[3]) / 2)
            b.setdefault("far_text", {"before": [], "after": []})["before" if up else "after"].append(runs)


def _tile_ids(t: dict) -> list[str]:
    return [i for part in t.values() if isinstance(part, dict) for i in part.get("ids") or []]


def _piece_runs(p, figures: dict, n: int) -> list[dict]:
    """A word's runs as the document writes them: its text, each figure printed in it as that figure
    (bold when the word is)."""
    text = str(p.data.get("text") or "")
    figs = sorted((f["source"]["bbox"][0], fid, str(f["raw"])) for fid, f in figures.items()
                  if (f.get("source") or {}).get("page") == n and f.get("raw") and f["source"].get("bbox")
                  and cutouts._centre_in(cutouts.Piece(fid, "text", tuple(f["source"]["bbox"])), p.bbox))
    runs, at = [], 0
    for _x, fid, raw in figs:
        k = text.find(raw, at)
        if k < 0:
            continue
        if k > at:
            runs.append({"t": text[at:k]})
        runs.append({"f": fid})
        at = k + len(raw)
    if at < len(text):
        runs.append({"t": text[at:]})
    return [{**r, "b": True} for r in runs] if p.data.get("bold") else runs


def _framework_captions(words: list[cutouts.Piece]) -> list[list[cutouts.Piece]] | None:
    """Group consecutive, centred printed caption lines within one framework cell."""
    groups = []
    for word in sorted(words, key=lambda p: (p.bbox[1], p.bbox[0])):
        box = word.bbox
        matches = []
        for group in groups:
            prev = group[-1].bbox
            height = min(prev[3] - prev[1], box[3] - box[1])
            centres = abs((prev[0] + prev[2]) - (box[0] + box[2])) / 2
            if 0 < box[1] - prev[1] <= 1.25 * height and centres <= height:
                matches.append(group)
        if len(matches) > 1:
            return None
        if matches:
            matches[0].append(word)
        else:
            groups.append([word])
    return groups


def _framework_matrix(pieces: list[cutouts.Piece], figures: dict, n: int) -> dict | None:
    """A cut's labelled row and column bands, with the captions printed at their intersections.
    Require a unique source band for each label and a unique cell for every other printed line."""
    words = [p for p in pieces if p.kind == "text" and str(p.data.get("text") or "").strip()]
    side = [p for p in words if p.data.get("turned") and abs((p.data.get("dir") or (1, 0))[1]) > 0.9]
    if len(side) < 2:
        return None
    fills = [p for p in pieces if p.kind == "drawing" and p.data.get("fill")]

    def band(word, vertical):
        options = []
        for shape in fills:
            box = shape.bbox
            width, height = box[2] - box[0], box[3] - box[1]
            long_side, short_side = (height, width) if vertical else (width, height)
            if long_side > 2 * short_side and cutouts._inside(word.bbox, box):
                options.append(box)
        options = sorted(set(options), key=cutouts._area)
        if len(options) > 1 and cutouts._area(options[0]) == cutouts._area(options[1]):
            return None
        return options[0] if options else None

    side.sort(key=lambda p: p.bbox[1])
    rows = [band(word, True) for word in side]
    if any(box is None for box in rows) or len(set(rows)) != len(rows):
        return None
    if max(b[0] for b in rows) >= min(b[2] for b in rows):
        return None
    # Column headers occupy the horizontal strip immediately above the first row.
    headers = [p for p in words if p.bbox[3] <= rows[0][1] + 2 and p.bbox[0] >= max(b[2] for b in rows) - 2]
    columns = {}
    for word in headers:
        box = band(word, False)
        if not box or abs(box[3] - rows[0][1]) > 2:
            return None
        columns.setdefault(box, []).append(word)
    cols = sorted(columns)
    if len(cols) < 2 or any(a[2] > b[0] + 2 for a, b in zip(cols, cols[1:])):
        return None

    cells = [[[] for _ in cols] for _ in rows]
    labels = {p.id for p in side + headers}
    for word in words:
        if word.id in labels:
            continue
        places = [(ri, ci) for ri, row in enumerate(rows) for ci, col in enumerate(cols)
                  if cutouts._inside(word.bbox, (col[0], row[1], col[2], row[3]))]
        if len(places) != 1:
            return None
        ri, ci = places[0]
        cells[ri][ci].append(word)

    # Each source number must retain its figure ID in this additional representation.
    source_runs = {p.id: _piece_runs(p, figures, n) for p in words}
    if any(re.search(r"\d", run["t"]) for line in source_runs.values() for run in line if "t" in run):
        return None

    def runs(lines):
        result = []
        for line in lines:
            if result:
                result.append({"t": " "})
            result.extend(source_runs[line.id])
        return result

    result = []
    for row, label in zip(cells, side):
        captions = [_framework_captions(cell) for cell in row]
        if not all(captions):
            return None
        result.append({"label": runs([label]), "cells": [[runs(item) for item in groups] for groups in captions]})
    return {"columns": [runs(sorted(columns[c], key=lambda p: (p.bbox[1], p.bbox[0]))) for c in cols], "rows": result}


COLLAGE_PICTURES = 3      # a panel holding at least this many pictures (photos, logos, packs) ...
COLLAGE_SPLIT = 2         # ... that the labels split into at least this many blocks is a collage, cut whole
COLLAGE_TEXT = ("caption", "label")
INTRO_SLACK = 2.0         # points: a banded panel's opening words end above its pictures, or this far into them
BAND_LINES = 2.0          # a heading's band is at most this many of its line heights tall
GRID_GUTTER = 0.1         # pictures set this share of the smaller one's side apart or closer, in line, are one grid


def _collage_member(o: dict) -> bool:
    """A block a collage panel is made of: its pictures, their captions and labels, the panel's own
    headings (a grid's column names), a diagram of its tiles and a table of pictures (a logo strip read
    as a grid: no words in its cells); never running text, a list, a table of words, a chart or KPI tiles."""
    t = o.get("type")
    return t in ("image", "diagram", "heading") + COLLAGE_TEXT or (t == "paragraph" and o.get("role") in COLLAGE_TEXT) \
        or _picture_table(o)


def _collage_regions(n: int, pp: dict, blocks: list, page_rect, running: frozenset | set = frozenset()) -> list[tuple]:
    """The areas of page `n` that can hold a collage panel, largest ground first:
      - a ground: filled shapes no content block owns (the page's decoration), each PANEL_MIN of the
        page or more and less than its ground, joined where they touch (a grid's coloured columns);
      - the area under a heading set on a band of its own (a filled shape round its words, at most
        BAND_LINES of its lines tall): as wide as the band, from the band's foot down to the next
        such band across it, or to the foot of the page's content;
      - a grid of pictures set edge to edge (_picture_grids), which grows to the blocks it touches;
      - diagrams dealt each other's pictures (_interleaved);
      - a frame drawn round a group of pictures (_frames), the frame its ground (before the grids
        inside it: the frame's group is cut whole);
      - a row of logos with logos drawn as shapes among its pictures (_logo_rows).
    Each is (box, the ground's shapes, kind: False for a ground, "band", True for a grid, "cards",
    "logos", "frame", and for a band the id of its heading)."""
    on_page = {p.id: p for p in pp[n]}
    area = cutouts._area(page_rect)
    content = {i for o in blocks if o.get("type") not in SHOWN_NOWHERE for i in o.get("ids") or []}
    fills = [p for p in pp[n] if p.kind == "drawing" and p.data.get("fill") and p.id not in content
             and PANEL_MIN * area <= cutouts._area(p.bbox) < cutouts.GROUND_SHARE * area]
    groups: list[list] = []
    for f in sorted(fills, key=lambda p: p.id):
        near = [g for g in groups if any(cutouts._gap(f.bbox, q.bbox) <= ABUT for q in g)]
        for g in near:
            groups.remove(g)
        groups.append([f] + [q for g in near for q in g])
    grounds = sorted(((cutouts._union([q.bbox for q in g]), g) for g in groups),
                     key=lambda r: (-cutouts._area(r[0]), r[0]))
    bands = []
    for o in blocks:
        if o.get("type") != "heading" or _page_of(o) != n:
            continue
        words = [on_page[i] for i in o.get("ids") or [] if i in on_page and on_page[i].kind == "text"]
        if not words:
            continue
        line = max(q.bbox[3] - q.bbox[1] for q in words)
        held = [p for p in pp[n] if p.kind == "drawing" and p.data.get("fill") and cutouts._area(p.bbox) < cutouts.GROUND_SHARE * area
                and p.bbox[3] - p.bbox[1] <= BAND_LINES * line and all(cutouts._centre_in(w, p.bbox) for w in words)]
        if held:
            bands.append((min(held, key=lambda p: cutouts._area(p.bbox)).bbox, o["id"], cutouts._union([w.bbox for w in words])))
    # (one band shape under several headings set side by side — two panels' titles on one strip — is
    # each heading's band only across its own part: up to halfway to the next heading on it)
    split = []
    for b, head, wb in bands:
        side = sorted(w for c, _h, w in bands if c == b)
        k = side.index(wb)
        x0 = b[0] if k == 0 else (side[k - 1][2] + wb[0]) / 2
        x1 = b[2] if k == len(side) - 1 else (wb[2] + side[k + 1][0]) / 2
        split.append(((x0, b[1], x1, b[3]), head))
    bands = split
    under = []
    foot = max((p.bbox[3] for p in pp[n] if p.id in content), default=page_rect[3])
    for b, head in bands:
        below = [c[1] for c, _h in bands if c is not b and c[1] >= b[3] - ABUT and min(b[2], c[2]) - max(b[0], c[0]) > 0]
        under.append(((b[0], b[3], b[2], min(below + [foot])), [], "band", head))
    return [(*r, False, None) for r in grounds] + sorted(under, key=lambda r: (r[0][1], r[0][0])) \
        + [(f.bbox, [f], "frame", None) for f in _frames(pp[n], blocks, area, running)] \
        + [(r, [], True, None) for r in _picture_grids(pp[n], running, area)] \
        + [(r, [], "cards", None) for r in _interleaved(blocks, on_page)] \
        + [(r, [], "logos", None) for r in _logo_rows(blocks, pp[n], area)]


def _frames(page: list, blocks: list, area: float, running: frozenset | set = frozenset()) -> list:
    """The page's frames: a drawn outline (a line, no fill — a dotted box round a group of logos) that
    no block shows, less than a ground of the page, round COLLAGE_PICTURES real pictures or more and
    no picture block with a caption (pictures each over its name show as cards: card_groups),
    smallest first."""
    shown = {i for o in blocks if o.get("type") not in SHOWN_NOWHERE for i in o.get("ids") or []}
    pics = [p for p in page if p.kind == "image" and _real(p) and not p.data.get("covered_copy")
            and str(p.data.get("file") or "") not in running]
    on_page = {p.id: p for p in page}
    named = [cutouts._union([on_page[i].bbox for i in o.get("ids") or [] if i in on_page])
             for o in blocks if o.get("type") == "image" and o.get("caption")]
    out = [f for f in page if f.kind == "drawing" and not f.data.get("fill") and f.data.get("stroke") and f.id not in shown
           and cutouts._area(f.bbox) < cutouts.GROUND_SHARE * area
           and sum(cutouts._centre_in(p, f.bbox) for p in pics) >= COLLAGE_PICTURES
           and not any(b and cutouts._inside(b, f.bbox) for b in named)]
    return sorted(out, key=lambda f: (cutouts._area(f.bbox), f.bbox))


def _interleaved(blocks: list, on_page: dict) -> list[tuple]:
    """The boxes of a page's interleaved diagrams: diagrams the labels dealt each other's pictures (a
    picture of one lying among another's words: award cards, each laurel given to a neighbour) are
    one composition, joined; each group of two or more."""
    diagrams = [o for o in blocks if o.get("type") == "diagram"]
    ps = {o["id"]: [on_page[i] for i in o.get("ids") or [] if i in on_page] for o in diagrams}
    words = {k: cutouts._union([p.bbox for p in v if p.kind == "text"]) for k, v in ps.items()}
    groups: list[set] = []
    for a in diagrams:
        for b in diagrams:
            wb = words.get(b["id"])
            if a is b or not wb or not any(p.kind == "image" and cutouts._centre_in(p, wb) for p in ps[a["id"]]):
                continue
            near = [g for g in groups if a["id"] in g or b["id"] in g]
            for g in near:
                groups.remove(g)
            groups.append({a["id"], b["id"]}.union(*near) if near else {a["id"], b["id"]})
    return sorted((cutouts._union([p.bbox for k in g for p in ps[k]]) for g in groups),
                  key=lambda r: (-cutouts._area(r), r))


LOGO_DRAWN_SHARE = 0.5    # a drawn shape covering this share of a row of logos or more is its panel, not a logo in it


def _logo_rows(blocks: list, page: list, area: float = 0.0) -> list[tuple]:
    """The boxes of the page's rows of logos that hold logos drawn as shapes: the logo blocks' pictures
    (blocks lying over or against one another joined: one band of logos the labels split in two),
    where a drawn shape lies wholly among them — no block's of the band, no panel behind them all, no
    word on it — and they hold COLLAGE_PICTURES pictures or more. Such a band is printed as one: it is
    cut as-is, its drawn logos with its pictures (a row of picture files would show holes there)."""
    on_page = {p.id: p for p in page}
    logos = []
    for o in blocks:
        if o.get("type") != "image" or o.get("image_kind") != "logo":
            continue
        pics = [on_page[i] for i in o.get("ids") or [] if i in on_page and on_page[i].kind == "image" and _real(on_page[i])]
        if pics:
            logos.append(({o["id"]}, [p.bbox for p in pics]))
    groups: list = []
    for ids, boxes in logos:
        box = cutouts._union(boxes)
        near = [g for g in groups if cutouts._gap(box, cutouts._union(g[1])) <= ABUT]
        for g in near:
            groups.remove(g)
        groups.append((ids.union(*(g[0] for g in near)), boxes + [b for g in near for b in g[1]]))
    out = []
    words = [p for p in page if p.kind == "text" and _real(p)]
    for ids, boxes in groups:
        box = cutouts._union(boxes)
        if len(boxes) < COLLAGE_PICTURES:
            continue
        mine = {i for o in blocks if o["id"] in ids for i in o.get("ids") or []}
        drawn = [p for p in page if p.kind == "drawing" and p.id not in mine and cutouts._inside(p.bbox, box, 0.5)
                 and cutouts._area(p.bbox) < LOGO_DRAWN_SHARE * cutouts._area(box)
                 and not (area and cutouts._area(p.bbox) >= cutouts.GROUND_SHARE * area)
                 and not any(cutouts._centre_in(w, p.bbox) for w in words)]
        if drawn:
            out.append(box)
    return sorted(out, key=lambda r: (-cutouts._area(r), r))


def _in_line(a, b) -> bool:
    """Two pictures set in one row or one column of a grid: side by side (or one over the other),
    their gutter at most GRID_GUTTER of the smaller one's side, sharing at least half of it."""
    for x0, x1, y0, y1 in ((0, 2, 1, 3), (1, 3, 0, 2)):
        gap = max(a[x0], b[x0]) - min(a[x1], b[x1])
        share = min(a[y1], b[y1]) - max(a[y0], b[y0])
        side = min(a[y1] - a[y0], b[y1] - b[y0])
        if side > 0 and gap <= GRID_GUTTER * min(a[x1] - a[x0], b[x1] - b[x0]) and share >= side / 2:
            return True
    return False


def _picture_grids(page: list, running: frozenset | set = frozenset(), area: float = 0.0) -> list[tuple]:
    """The boxes of the page's picture grids: its pictures (real ones, no copy covered by another, no
    picture running on page after page like a corner logo, no ground behind the whole page) joined
    where they sit in line, edge to edge across a narrow gutter; a grid of COLLAGE_PICTURES or more."""
    pics = [p for p in page if p.kind == "image" and _real(p) and not p.data.get("covered_copy")
            and str(p.data.get("file") or "") not in running
            and not (area and cutouts._area(p.bbox) >= cutouts.GROUND_SHARE * area)]
    groups: list[list] = []
    for p in sorted(pics, key=lambda q: q.id):
        near = [g for g in groups if any(_in_line(p.bbox, q.bbox) for q in g)]
        for g in near:
            groups.remove(g)
        groups.append([p] + [q for g in near for q in g])
    return sorted((cutouts._union([q.bbox for q in g]) for g in groups if len(g) >= COLLAGE_PICTURES),
                  key=lambda r: (-cutouts._area(r), r))


def _header_row(heads: list, rest: list, pieces) -> bool:
    """The headings inside a panel are its grid's column names: set in one row (their lines sharing
    height), above everything else of the panel. Headings set one under another head panels of
    their own."""
    hb = [p.bbox for o in heads for p in pieces(o) if p.kind == "text"]
    if not hb:
        return False
    top, foot = max(b[1] for b in hb), min(b[3] for b in hb)
    below = min((p.bbox[1] + p.bbox[3]) / 2 for o in rest for p in pieces(o)) if rest else float("inf")
    return top < foot and max(b[3] for b in hb) <= below


def _orphans(page: list, blocks: list, page_rect, running) -> list:
    """The page's pictures no block shows: real pictures (no plain shape, hidden layer or covered copy,
    no picture printed on page after page, no ground behind the page) that the labels left in the
    page's decoration or in no block, with no word printed on them (a backdrop behind words stays one)
    and lying in no chart's, diagram's or table's area, nor a picture's holding words of its own (its cut
    shows them, as printed). A picture that
    shows something is never decoration: a panel of photos the labels set aside."""
    shown = {i for o in blocks if o.get("type") not in SHOWN_NOWHERE for i in o.get("ids") or []}
    words = [p for p in page if p.kind == "text" and _real(p)]
    on_page = {p.id: p for p in page}
    # (a picture holding words of its own is cut as printed too: what lies in it shows in its cut)
    figures = [cutouts._union([on_page[i].bbox for i in o.get("ids") or [] if i in on_page])
               for o in blocks if o.get("type") in UNIT_TYPES + ("table",)
               or (o.get("type") == "image" and any(i in on_page and on_page[i].kind == "text" for i in o.get("ids") or [])
                   and (o.get("image_kind") not in PICTURE_FILES or _words_on_own_picture(o, page)))]
    area = cutouts._area(page_rect)
    return [p for p in page if p.kind == "image" and _real(p) and not p.data.get("covered_copy") and p.id not in shown
            and str(p.data.get("file") or "") not in running and cutouts._area(p.bbox) < cutouts.GROUND_SHARE * area
            and not any(cutouts._on(t, p) for t in words) and not any(f and cutouts._centre_in(p, f) for f in figures)]


def _heading_over(box, page_blocks: list, on_page: dict) -> dict | None:
    """The heading printed nearest above an area, its words' middle within the area's width: the
    heading whose panel the area is."""
    best = None
    for o in page_blocks:
        ws = [on_page[i] for i in o.get("ids") or [] if i in on_page and on_page[i].kind == "text"]
        if o.get("type") != "heading" or not ws:
            continue
        u = cutouts._union([w.bbox for w in ws])
        if u[3] <= box[1] + ABUT and box[0] <= (u[0] + u[2]) / 2 <= box[2] and (best is None or u[3] > best[0]):
            best = (u[3], o)
    return best[1] if best else None


def _place_after(doc: dict, head: dict, b: dict) -> None:
    """Block `b` read at the end of its heading's part of the page: after the heading and the blocks
    read after it on its page, before the next heading or page."""
    for s in doc.get("sections") or []:
        bs = s.get("blocks") or []
        k = next((k for k, o in enumerate(bs) if o is head), None)
        if k is None:
            continue
        j = k + 1
        while j < len(bs) and bs[j].get("type") not in ("heading", "page_marker") and _page_of(bs[j]) == _page_of(head):
            j += 1
        bs.insert(j, b)
        return


def plan_collages(doc: dict, pp: dict, units: dict, used: set) -> None:
    """A collage panel — a page area (a ground, or the area under a banded heading) holding many small
    pictures and their captions that the labels split into several blocks (a brand page: logo, packs
    and caption per brand; a grid of captioned photos) — is cut as the PDF prints it, as ONE unit
    under its first block: its photos inside the cut as themselves, its words in the text layer,
    every picture once, none emptied by a neighbour's cut. Every block with a piece in the area
    must lie wholly inside it and be one of a panel's (_collage_member); at least COLLAGE_PICTURES
    pictures, in at least COLLAGE_SPLIT picture blocks.

    A grid's photos that no block shows (_orphans: the labels set them aside as decoration) are the
    panel's too: a part the labels split off. A grid of only such photos is cut as printed under the
    heading over it (_heading_over), read at the end of that heading's part of the page: a heading
    is never left empty while its photos go unshown."""
    hf = {p.get("page"): set(p.get("header_footer_ids") or []) for p in doc.get("pages") or []}
    heads = {i for s in doc.get("sections") or [] for i in s.get("heading_ids") or []}
    taken_heads = _heads_taken(doc, pp)       # (what a cut leaves out: not a picture's own lettering)
    blocks = [b for s in doc.get("sections") or [] for b in s.get("blocks") or [] if b.get("type") != "page_marker"]
    order = {o["id"]: k for k, o in enumerate(blocks)}
    running = frozenset(running_pictures(doc))
    # (a picture file printed on page after page, shown or not — a corner logo the labels set aside —
    # is never a panel's lost photo)
    on_pages: dict[str, set] = {}
    for m, ps in pp.items():
        for p in ps:
            if p.kind == "image" and p.data.get("file"):
                on_pages.setdefault(str(p.data["file"]), set()).add(m)
    repeated = running | {f for f, ms in on_pages.items() if len(ms) >= RUNNING_PICTURE_PAGES}

    def furniture(o: dict, on_page: dict) -> bool:
        # (a block that is only a picture running on page after page — the corner logo — is shown
        # nowhere: no part of a panel, and nothing in its way)
        ps = [on_page[i] for i in o.get("ids") or [] if i in on_page]
        return bool(ps) and all(p.kind == "image" and str(p.data.get("file") or "") in running for p in ps)
    for n in sorted(pp):
        page_rect = (0.0, 0.0, max(p.bbox[2] for p in pp[n]), max(p.bbox[3] for p in pp[n]))
        for pg in doc.get("pages") or []:
            if pg.get("page") == n and pg.get("width"):
                page_rect = (0.0, 0.0, float(pg["width"]), float(pg["height"]))
        on_page = {p.id: p for p in pp[n]}
        page_blocks = [o for o in blocks if _page_of(o) == n]
        if not page_blocks:
            continue
        for box, ground, grows, head in _collage_regions(n, pp, page_blocks, page_rect, running):
            here = [o for o in page_blocks if not o.get("taken_into") and o["id"] not in units
                    and o.get("type") not in SHOWN_NOWHERE and not furniture(o, on_page)]

            released: set = set()
            opening: list = []

            def pieces(o):
                return [on_page[i] for i in o.get("ids") or [] if i in on_page and i not in released]
            touching: list = []

            def lies_in(o) -> bool:
                # (a block reaches into the area with its words or pictures; a stray shape of another
                # block — a ribbon the labels gave a table below — stays that block's and is no reason)
                ps = pieces(o) if _collage_member(o) else [p for p in pieces(o) if p.kind != "drawing"]
                return any(cutouts._centre_in(p, box) for p in ps)
            for _ in range(8):
                touching = [o for o in here if lies_in(o)]
                if grows == "band":
                    # (a banded panel opens with running text read under its band, above all its
                    # pictures — "ITC is growing its brands portfolio…": the panel starts under those
                    # words, and a picture the labels gave them, set among the panel's, is the panel's)
                    tops = [p.bbox[1] for o in touching if _collage_member(o) for p in pieces(o) if p.kind == "image" and _real(p)]
                    intro = [o for o in touching if not _collage_member(o) and o.get("type") in TEXT_TYPES and tops
                             and [p for p in pieces(o) if p.kind == "text"]
                             and all(p.bbox[3] <= min(tops) + INTRO_SLACK for p in pieces(o) if p.kind == "text")]
                    if intro:
                        opening += [o for o in intro if o not in opening]
                        foot = max(p.bbox[3] for o in intro for p in pieces(o) if p.kind == "text")
                        box = (box[0], max(box[1], foot), box[2], box[3])
                        released.update(i for o in intro for i in o.get("ids") or []
                                        if i in on_page and on_page[i].kind == "image" and cutouts._centre_in(on_page[i], box))
                        touching = [o for o in here if lies_in(o)]
                if grows == "logos":
                    # (a block whose only pieces in a row of logos are drawn shapes, its own picture or
                    # words printed away from it — a drawn logo a label gave the photo below — gives
                    # those shapes to the row: they are logos of it)
                    for o in touching:
                        ins = [p for p in pieces(o) if cutouts._centre_in(p, box)]
                        if o.get("image_kind") != "logo" and ins and all(p.kind == "drawing" and cutouts._inside(p.bbox, box, 0.5) for p in ins) \
                                and any(not cutouts._centre_in(p, box) and (p.kind == "text" or _real(p)) for p in pieces(o)):
                            released.update(p.id for p in ins)
                    touching = [o for o in here if lies_in(o)]
                if grows is not True:
                    break
                # (a picture grid grows to hold the blocks it touches whole: the logos strip a label
                # gave the grid's second row, the first row's photos labelled alone)
                more = cutouts._union([box] + [p.bbox for o in touching if _collage_member(o) for p in pieces(o)])
                if more == box:
                    break
                box = more
            # (the grid's photos no block shows: a part of the panel the labels split off)
            orph = [p for p in _orphans(pp[n], blocks, page_rect, repeated) if cutouts._centre_in(p, box)] if grows is True else []
            home = _heading_over(box, page_blocks, on_page) if orph and not touching else None
            if (not touching and home is None) or any(
                    not _collage_member(o) or not all(_id_page(i) == n for i in o.get("ids") or [])
                    or not all(cutouts._centre_in(p, box) for p in pieces(o)) for o in touching):
                log.debug("collage p%s %s: a block in it is no panel's or crosses it", n, box)
                continue
            # (a panel lies under the page's title: an area holding the title is the slide itself)
            if any(i in on_page and cutouts._centre_in(on_page[i], box) for i in heads):
                log.debug("collage p%s %s: the page's title lies in it", n, box)
                continue
            if home is not None:
                # (only photos no block shows, under a heading: cut as printed, read after that heading)
                pics = [p for p in orph if _real(p)]
                if len(pics) < COLLAGE_PICTURES:
                    log.debug("collage p%s %s: %s pictures no block shows", n, box, len(pics))
                    continue
                bid, k = f"{home['id']}o", 2
                while bid in order or bid in units:         # (two such grids under one heading: an id each)
                    bid, k = f"{home['id']}o{k}", k + 1
                lead = {"id": bid, "type": "image", "image_kind": "photo", "ids": [p.id for p in orph],
                        "images": [{"id": p.id, "file": p.data.get("file"), "bbox": list(p.bbox)} for p in orph],
                        "caption": [], "source": {"page": n, "bbox": list(cutouts._union([p.bbox for p in orph]))}}
                group = [lead]
                content = {i: o["id"] for o in blocks for i in o.get("ids") or [] if i in on_page}
                member = set(lead["ids"]) | {g.id for g in ground}
                loose = [p for p in pp[n] if p.id not in member and p.id not in content and p.kind in ("drawing", "image")
                         and cutouts._inside(p.bbox, box) and cutouts._area(p.bbox) < cutouts.GROUND_SHARE * cutouts._area(page_rect)]
                own = list(orph) + list(ground) + loose
                clip = cutouts.area_of(own, page_rect)
                hidden_n = (hf.get(n, set()) | taken_heads) - {p.id for p in loose}
                shown, gone, _ = cutouts.split(pp[n], own, clip, content, hidden_n, used)
                if not cutouts.worth_cutting(own, clip, gone) or cutouts.unreadable(shown, {p.id for p in own}):
                    log.debug("collage p%s %s: a shell or unreadable", n, box)
                    continue
                lead["_collage_lead"] = True
                _place_after(doc, home, lead)
                blocks = [b for s in doc.get("sections") or [] for b in s.get("blocks") or [] if b.get("type") != "page_marker"]
                order = {o["id"]: k for k, o in enumerate(blocks)}
                page_blocks = [o for o in blocks if _page_of(o) == n]
                units[lead["id"]] = _unit(n, own, pp[n], clip, content, hidden_n, used)
                units[lead["id"]].update(page_w=page_rect[2] - page_rect[0], collage=[lead["id"]], region="grid")
                continue
            # (a grid of pictures found by their gutters holds no heading: pictures under two headings
            # set side by side are two panels; and a panel is read in one go: its blocks follow one
            # another in the reading, nothing of the page's between them)
            # (a grid of pictures each over its own caption shows as cards, a picture and its name each:
            # card_groups)
            named = [o for o in touching if o.get("type") == "image"]
            if grows is True and len(named) >= COLLAGE_SPLIT and len(named) == len(touching) and all(o.get("caption") for o in named):
                log.debug("collage p%s %s: pictures each with its caption", n, box)
                continue
            heads_in = [o for o in touching if o.get("type") == "heading"]
            if heads_in and (grows is True or not _header_row(heads_in, [o for o in touching if o not in heads_in], pieces)):
                log.debug("collage p%s %s: headings of panels of their own", n, box)
                continue
            reading = [o for o in page_blocks if o.get("type") not in SHOWN_NOWHERE and not furniture(o, on_page)]
            # (a banded panel is read with its heading: a photo the reading put just before the heading
            # is still the panel's)
            run = touching + [o for o in reading if head and o["id"] == head and o not in touching] \
                + [o for o in opening if o not in touching]
            at = sorted(next(k for k, x in enumerate(reading) if x is o) for o in run)
            if at[-1] - at[0] + 1 != len(at):
                log.debug("collage p%s %s: its blocks are not read in one go", n, box)
                continue
            pics = [p for o in touching for p in pieces(o) if p.kind == "image" and _real(p)]
            pics += [p for p in orph if p not in pics]
            kind = "diagram" if grows == "cards" else "image"
            split = [o for o in touching if o.get("type") == kind and any(p.kind == "image" and _real(p) for p in pieces(o))]
            if len(pics) < (COLLAGE_SPLIT if grows == "band" else COLLAGE_PICTURES) or len(split) + bool(orph) < (1 if grows in ("logos", "frame") else COLLAGE_SPLIT):
                log.debug("collage p%s %s: %s pictures in %s blocks", n, box, len(pics), len(split))
                continue
            group = sorted(touching, key=lambda o: order[o["id"]])
            lead = next((o for o in group if o.get("type") != "heading"), group[0])
            if head and head in order:
                # (the panel's cut stands under its heading)
                lead = next((o for o in group if o.get("type") != "heading" and order[o["id"]] > order[head]), lead)
            content = {i: o["id"] for o in blocks if o not in group for i in o.get("ids") or [] if i in on_page and i not in released}
            # (the panel's loose shapes and pictures lying wholly in it are its own: a brand's logo drawn
            # as shapes, a caption's dark plate — even one the labels set aside as the page's furniture)
            member = {i for o in group for i in o.get("ids") or []} | {g.id for g in ground} | {p.id for p in orph}
            loose = [p for p in pp[n] if p.id not in member and p.id not in content and p.kind in ("drawing", "image")
                     and cutouts._inside(p.bbox, box) and cutouts._area(p.bbox) < cutouts.GROUND_SHARE * cutouts._area(page_rect)]
            own = [p for o in group for p in pieces(o)] + list(ground) + list(orph) + loose
            clip = cutouts.area_of(own, page_rect)
            hidden_n = (hf.get(n, set()) | taken_heads) - {p.id for p in loose}
            shown, gone, _ = cutouts.split(pp[n], own, clip, content, hidden_n, used)
            if not cutouts.worth_cutting(own, clip, gone) or cutouts.unreadable(shown, {p.id for p in own}):
                log.debug("collage p%s %s: a shell or unreadable", n, box)
                continue
            # (the panel's cut stands as a block of its own, never shrunk into a row of logos)
            lead["_collage_lead"] = True
            for o in page_blocks:
                if released & set(o.get("ids") or []):
                    o["ids"] = [i for i in o["ids"] if i not in released]
                    # (nor is it shown with the words any more: the panel's cut shows it, once)
                    if o.get("images"):
                        o["images"] = [im for im in o["images"] if im.get("id") not in released]
            for o in group:
                if o is not lead:
                    o["taken_into"] = lead["id"]
                    o["_collage"] = lead["id"]
            units[lead["id"]] = _unit(n, own, pp[n], clip, content, hidden_n, used)
            units[lead["id"]].update(page_w=page_rect[2] - page_rect[0], collage=[o["id"] for o in group],
                                     region=grows if grows in ("cards", "band", "logos", "frame") else "grid" if grows else "ground")


def split_tabs(doc: dict, pp: dict, units: dict) -> bool:
    """A heading's tab printed at the top of a panel of pictures, which the labels gave the panel's
    first picture block, is cut on its own, before that block (as a tab the labels read as a block of
    its own is): a picture of a block cut as printed (not one of PICTURE_FILES), on which a heading's
    words lie and none of the block's own, with every other piece of the block below it (their
    centres under its foot), and the block keeping a picture besides. Cut with the block, the tab —
    as wide as the whole panel — widens the block's cut over the panel's other columns, so the cuts
    printed side by side under it can't stand in one row (_rows). The heading, printed on the tab,
    goes into the tab's cut as its lettering. Returns whether a block was split."""
    split = False
    for s in doc.get("sections") or []:
        out = []
        for b in s.get("blocks") or []:
            n = _page_of(b)
            if b.get("type") != "image" or b.get("image_kind") in PICTURE_FILES or b["id"] in units \
                    or b.get("taken_into") or n not in pp:
                out.append(b)
                continue
            on_page = {p.id: p for p in pp[n]}
            own = [on_page[i] for i in b.get("ids") or [] if i in on_page]
            heads = [on_page[i] for o in s.get("blocks") or [] if o.get("type") == "heading" and _page_of(o) == n
                     for i in o.get("ids") or [] if i in on_page and on_page[i].kind == "text"]
            tab = None
            for p in own:
                rest = [q for q in own if q is not p]
                if p.kind == "image" and any(cutouts._on(h, p) for h in heads) \
                        and not any(q.kind == "text" and cutouts._on(q, p) for q in rest) \
                        and any(q.kind == "image" for q in rest) \
                        and all((q.bbox[1] + q.bbox[3]) / 2 > p.bbox[3] for q in rest):
                    tab = p
                    break
            if tab is None:
                out.append(b)
                continue
            ims = b.get("images") or []
            mine = [im for im in ims if im.get("id") == tab.id]
            out.append({"id": f"{b['id']}t", "type": "image", "image_kind": b.get("image_kind"), "images": mine,
                        "description": "", "alt": b.get("alt") or "", "ids": [tab.id],
                        "source": {"page": n, "bbox": list(tab.bbox)}})
            b["images"] = [im for im in ims if im.get("id") != tab.id]
            b["ids"] = [i for i in b.get("ids") or [] if i != tab.id]
            rest = [on_page[i] for i in b["ids"] if i in on_page]
            b["source"] = {**(b.get("source") or {}), "bbox": list(cutouts._union([q.bbox for q in rest]))}
            out.append(b)
            split = True
        s["blocks"] = out
    return split


def _words_on_own_picture(b: dict, page: list | None) -> bool:
    """An image block holding a picture its own words are printed on (a caption box or a badge
    under a photo): the block is cut whole, as printed — the photo inside the cut as itself, the
    words in its text layer — so the box never shows bare beside its words."""
    if not page:
        return False
    on_page = {p.id: p for p in page}
    own = [on_page[i] for i in b.get("ids") or [] if i in on_page]
    pics = [p for p in own if p.kind == "image"]
    words = [p for p in own if p.kind == "text" and str(p.data.get("text") or "").strip()]
    return len(pics) >= 2 and any(any(cutouts._centre_in(w, p.bbox) for w in words) for p in pics)


CARD_TEXT = 6             # words of running text (a paragraph, a list) printed on a pale card make it their card


def _text_card(b: dict, page: list | None, blocks: list, images: dict | None) -> bool:
    """An image block of nothing but pale cards with no detail in them (light_card), each carrying
    another block's running text — a paragraph or a list of CARD_TEXT words or more — over CARD_WORDS
    of its area: the cards are those words' backdrop (a text box), never a picture cut with its
    words. The words show as text; the cards, their ground, aren't shown (band_under_words)."""
    if not page or not images:
        return False
    on_page = {p.id: p for p in page}
    own = [on_page[i] for i in b.get("ids") or [] if i in on_page]
    pics = [p for p in own if p.kind == "image"]
    if not pics or any(p.kind == "text" and _real(p) for p in own):
        return False
    n = _page_of(b)
    prose = {i for o in blocks if o is not b and _page_of(o) == n and o.get("type") in ("paragraph", "list")
             and _words_of(o) >= CARD_TEXT for i in o.get("ids") or []}
    for p in pics:
        data = images.get(str(p.data.get("file") or ""))
        if not data or not light_card(data):
            return False
        words = [q for q in page if q.kind == "text" and q.id in prose and cutouts._centre_in(q, p.bbox)]
        if cutouts._union_area([q.bbox for q in words], tuple(p.bbox)) / max(cutouts._area(p.bbox), 1e-9) < CARD_WORDS:
            return False
    return True


INNER_SHARE = 2 / 3      # a diagram this much of whose area lies within a larger one's can be a part of it


def _inner_diagrams(blocks: list, pp: dict) -> set[str]:
    """{diagram id: the larger diagram on its page it is a part of} (both areas trimmed to their crop
    as plan_units does): a diagram a label split off a composition lies mostly within it (at least
    INNER_SHARE of its area) and has no title of its own printed outside it. A diagram with its own
    title apart from the larger one (an award with its name under it, a panel with its heading) is
    one of its own, sitting next to it, however their areas overlap."""
    areas = []
    for b in blocks:
        n = _page_of(b)
        if b.get("type") != "diagram" or not n or n not in pp:
            continue
        on_page = {p.id: p for p in pp[n]}
        own, _ = cutouts.trim([on_page[i] for i in b.get("ids") or [] if i in on_page], b.get("crop_bbox"))
        box = cutouts.area_of(own, (0.0, 0.0, 1e9, 1e9)) if own else None
        if box:
            title = [on_page[i].bbox for i in (b.get("title") or {}).get("ids") or [] if i in on_page] \
                if isinstance(b.get("title"), dict) else []
            areas.append((b["id"], n, box, title))
    out = {}
    for bid, n, box, title in areas:
        best = None
        for oid, m, obox, _t in areas:
            if oid != bid and m == n and cutouts._area(obox) > cutouts._area(box) \
                    and cutouts._area(cutouts._inter(box, obox)) >= INNER_SHARE * cutouts._area(box) \
                    and all(cutouts._centre_in(cutouts.Piece("", "text", t), obox) for t in title):
                if best is None or cutouts._area(obox) < best[1]:
                    best = (oid, cutouts._area(obox))
        if best:
            out[bid] = best[0]
    return out


NEAR_LINES = 3.0      # a unit's pieces lying more than this many of its words' line heights apart are not one graphic
SPLIT_SHARE = 0.25    # a unit gives up at most this share of its words and pictures to keep its area clear of others


def _real(p) -> bool:
    """A word (letters or digits) or a picture that is no plain shape or hidden layer."""
    return cutouts._content(p)


def _line_h(pieces, fallback: float = 10.0) -> float:
    """The median height of the words among `pieces` (a line height of the unit's lettering)."""
    hs = sorted(p.bbox[3] - p.bbox[1] for p in pieces if p.kind == "text" and _real(p))
    return hs[len(hs) // 2] if hs else fallback


def _gap_to(p, group) -> float:
    return min((cutouts._gap(p.bbox, q.bbox) for q in group if q is not p), default=float("inf"))


def _area_of_content(pieces) -> float:
    return sum(cutouts._area(p.bbox) for p in pieces if _real(p) or p.kind == "drawing")


def regroup_units(blocks: list, pp: dict, hidden: dict, inner: dict, units: dict) -> dict[str, dict]:
    """{block id: {"own", "far", "moved_out"}} for the charts and diagrams whose own pieces (as their
    labels give them) span other blocks: a far word (the unit "(₹ cr.)" in a page corner, a note at
    the page's foot), a rule running across the next panels, a part of a neighbour chart. Each such
    unit keeps its own graphic: its pieces lying within NEAR_LINES line heights of one another (its
    boxes, bars, icons, the words on and beside them, linked through the frames its words sit in),
    the group holding most of its words and pictures; and, should that group still reach over
    another block, less the one or few pieces (at most SPLIT_SHARE of it) that stretch it there. Its
    other pieces are a neighbour's when they lie nearer that unit's graphic and fit with it (a
    label split a chart in two: the part goes back to its chart), or else, its words, `far`: shown
    as text by the cut, never stretching it; its shapes are left out of it. A unit whose pieces
    span nobody else's is left as it is (not in the result)."""
    out: dict[str, dict] = {}
    by_page: dict[int, list] = {}
    for b in blocks:
        n = _page_of(b)
        if (b.get("type") in UNIT_TYPES and not b.get("taken_into") and b["id"] not in units and n in pp
                and b["id"] not in inner):
            by_page.setdefault(n, []).append(b)
    by_id = {b["id"]: b for b in blocks}
    for n, bs in by_page.items():
        on_page = {p.id: p for p in pp[n]}
        owner: dict[str, str] = {}
        for o in blocks:
            for i in o.get("ids") or []:
                if i in on_page:
                    owner.setdefault(i, o["id"])
        hid = set(hidden.get(n) or ())
        page_h = _line_h(pp[n])
        page_area = cutouts._area(cutouts._union([q.bbox for q in pp[n]]) or (0, 0, 0, 0))
        U: dict[str, dict] = {}
        where: dict[str, str] = {}          # piece id -> the unit now holding it
        for b in bs:
            kept, strays = cutouts.trim([on_page[i] for i in b.get("ids") or [] if i in on_page], b.get("crop_bbox"))
            merged = [o for o in blocks if inner.get(o["id"]) == b["id"]]
            for o in merged:
                kept += cutouts.trim([on_page[i] for i in o.get("ids") or [] if i in on_page], o.get("crop_bbox"))[0]
            if kept:
                U[b["id"]] = {"main": list(kept), "out": [], "strays": list(strays), "in": [], "start": {p.id for p in kept},
                              "mine": {b["id"]} | {o["id"] for o in merged}, "L": _line_h(kept, page_h), "touched": False}
                for p in kept:
                    where[p.id] = b["id"]
        if not U:
            continue
        # (each piece's block, the blocks a region could take in whole, the content pieces: once)
        content = []
        for q in pp[n]:
            if q.id in hid:
                continue
            ob = by_id.get(owner.get(q.id))
            if _real(q) or (q.kind == "drawing" and ob is not None and ob.get("type") in UNIT_TYPES):
                content.append(q)

        def takeable(ob, region) -> bool:
            return (ob is not None and ob.get("type") in TAKEN_TYPES and not ob.get("taken_into") and ob["id"] not in units
                    and all(_id_page(i) == n for i in ob.get("ids") or [])
                    and all(cutouts._inside(on_page[i].bbox, region) for i in ob.get("ids") or [] if i in on_page))

        def foreign(uid: str, region, inside=None, skip=()) -> list:
            """Other blocks' words and pictures (and a chart's or diagram's marks) in `region`, beyond
            `inside`, that the unit couldn't take in."""
            u = U[uid]
            found = []
            for q in content:
                if q.id in skip or not cutouts._centre_in(q, region):
                    continue
                if inside is not None and cutouts._centre_in(q, inside):
                    continue
                h = where.get(q.id) or owner.get(q.id)
                if h is None or h in u["mine"]:
                    continue
                if q.kind == "drawing" and q.id not in where:
                    continue                # (a shape no unit draws any more: nobody's mark)
                if takeable(by_id.get(h), region):
                    continue
                found.append(q)
            return found

        loose_frames = [f for f in pp[n] if f.id not in owner and f.id not in hid and f.kind != "text"
                        and cutouts._area(f.bbox) < cutouts.GROUND_SHARE * page_area]

        def frames_of(uid: str, pieces) -> list:
            """Loose frames (no block's content) that hold some of the unit's words and nobody else's."""
            words = [p for p in pieces if p.kind == "text" and _real(p)]
            return [f for f in loose_frames if any(cutouts._centre_in(w, f.bbox) for w in words)
                    and not foreign(uid, f.bbox, skip={f.id})]

        def box(pieces):
            return cutouts._union([q.bbox for q in pieces])

        def shared(uid: str, p) -> bool:
            """A shape or picture holding another block's content: a frame round others, nobody's own."""
            return p.kind != "text" and bool(foreign(uid, p.bbox, skip={p.id}))

        def anchors(p, pieces) -> bool:
            """Whether `p` is the nearest piece to one of the unit's pictures (frames round that
            picture not counted)."""
            for q in pieces:
                if q is p or q.kind != "image" or not _real(q):
                    continue
                others = [r for r in pieces if r is not q and (r is p or not cutouts._centre_in(q, r.bbox))]
                if others and min(others, key=lambda r: cutouts._gap(q.bbox, r.bbox)) is p:
                    return True
            return False

        # 1. a unit spanning others: its main group by nearness
        for uid, u in U.items():
            if not foreign(uid, box(u["main"])):
                continue
            # (a shape or picture round another block's words is nobody's own — unless a picture of
            # the unit's sits by it and nothing else of the unit's: it holds that picture in the cut)
            members = [p for p in u["main"] if not shared(uid, p) or anchors(p, u["main"])]
            fr = frames_of(uid, members)
            near = NEAR_LINES * u["L"]
            left = members + fr
            comps = []
            while left:
                seed = max(left, key=lambda p: (p not in fr, cutouts._area(p.bbox)))
                comp, left = [seed], [p for p in left if p is not seed]
                grown = True
                while grown:
                    grown = False
                    for p in list(left):
                        if _gap_to(p, comp) <= near:
                            comp.append(p)
                            left.remove(p)
                            grown = True
                comps.append(comp)
            # (a chart is its graphic: the group drawing most; a diagram is its words: the group
            # holding most of them, its pictures — laurels, icons — the part a label may have mixed up)
            words_first = by_id[uid].get("type") == "diagram"
            best = max(comps, key=lambda c: (sum(1 for p in c if p.kind == "text" and _real(p)) if words_first else 0,
                                             _area_of_content([p for p in c if p not in fr])))
            main = [p for p in best if p not in fr]
            if len(main) == len(u["main"]):
                continue
            u["strays"] += [p for p in u["main"] if p not in members]
            u["out"] = [p for c in comps if c is not best for p in c if p not in fr]
            u["main"] = main
            u["touched"] = True
            for p in u["out"] + u["strays"]:
                where.pop(p.id, None)

        def rehome() -> bool:
            moved = False
            frames = {bid: frames_of(bid, bu["main"] + bu["in"]) for bid, bu in U.items()}
            for aid, a in U.items():
                cand = [p for p in a["out"] + a["strays"] if not shared(aid, p)]
                groups: dict[str, list] = {}
                # (a shape or picture of its own that holds another unit's words and nothing of its
                # own — the banner under a neighbour's title — is that unit's backdrop: it goes there)
                for p in a["out"] + a["strays"]:
                    if p.kind == "text" or not shared(aid, p) or anchors(p, a["main"] + a["out"] + a["strays"]):
                        continue
                    held = {where.get(q.id) or owner.get(q.id) for q in foreign(aid, p.bbox, skip={p.id})}
                    mine_in = any(cutouts._centre_in(q, p.bbox) for q in a["main"] + a["in"] if _real(q))
                    if len(held) == 1 and not mine_in:
                        (bid,) = held
                        if bid in U and bid != aid and not foreign(bid, box(U[bid]["main"] + U[bid]["in"] + [p]),
                                                                   box(U[bid]["main"] + U[bid]["in"]), skip={p.id}):
                            U[bid]["in"].append(p)
                            U[bid]["touched"] = a["touched"] = moved = True
                            a["out"] = [q for q in a["out"] if q is not p]
                            a["strays"] = [q for q in a["strays"] if q is not p]
                            where[p.id] = bid
                if not cand:
                    continue
                for p in cand:
                    # (a word reaches as far as the frame it sits in: a label on its pill)
                    reach = [p] + [f for f in loose_frames if cutouts._centre_in(p, f.bbox)]
                    own_gap = min(_gap_to(r, a["main"] + a["in"] + frames[aid]) for r in reach)
                    best = None
                    for bid, bu in U.items():
                        if bid == aid:
                            continue
                        g = min(_gap_to(r, bu["main"] + bu["in"] + frames[bid]) for r in reach)
                        if g <= NEAR_LINES * bu["L"] and g < own_gap and (best is None or g < best[1]):
                            best = (bid, g)
                    if best:
                        groups.setdefault(best[0], []).append(p)
                # (a part reaching its chart through its other pieces: the pieces near the part go with it)
                for bid, g in groups.items():
                    near = NEAR_LINES * a["L"]
                    grown = True
                    while grown:
                        grown = False
                        for p in cand:
                            if not any(p in x for x in groups.values()) and _gap_to(p, g) <= near:
                                g.append(p)
                                grown = True
                    bu = U[bid]
                    if foreign(bid, box(bu["main"] + bu["in"] + g), box(bu["main"] + bu["in"]), skip={p.id for p in g}):
                        continue
                    bu["in"] += g
                    bu["touched"] = a["touched"] = moved = True
                    a["out"] = [p for p in a["out"] if p not in g]
                    a["strays"] = [p for p in a["strays"] if p not in g]
                    for p in g:
                        where[p.id] = bid
            # each unit takes back its own pieces that now lie near its graphic
            for uid, u in U.items():
                grown = True
                while grown:
                    grown = False
                    for p in list(u["out"]):
                        allp = u["main"] + u["in"]
                        if _gap_to(p, allp) <= NEAR_LINES * u["L"] and not foreign(uid, box(allp + [p]), box(allp), skip={p.id}):
                            u["main"].append(p)
                            u["out"].remove(p)
                            where[p.id] = uid
                            grown = moved = True
            return moved

        for _ in range(4):
            if not rehome():
                break
        # 2. a unit still reaching over another block: the few pieces that stretch it there leave it
        for uid, u in U.items():
            allp = u["main"] + u["in"]
            bad = foreign(uid, box(allp))
            if not bad:
                continue
            total = _area_of_content(allp)
            gone: list = []
            while bad:
                best = None
                for p in [q for q in u["main"] if q not in gone]:
                    rest = [q for q in allp if q is not p and q not in gone]
                    if not rest:
                        continue
                    k = len(foreign(uid, box(rest)))
                    if k < len(bad) and (best is None or k < best[1]
                                         or (k == best[1] and _area_of_content([p]) < _area_of_content([best[0]]))):
                        best = (p, k)
                if best is None:
                    break
                gone.append(best[0])
                bad = foreign(uid, box([q for q in allp if q not in gone]))
            if not bad and gone and _area_of_content(gone) <= SPLIT_SHARE * total:
                u["main"] = [q for q in u["main"] if q not in gone]
                u["out"] += gone
                u["cut_away"] = gone
                u["touched"] = True
                for p in gone:
                    where.pop(p.id, None)
        for _ in range(4):
            if not rehome():
                break
        # (a part of the unit's own that no neighbour could take — a graphic of its own, pictures or
        # bars with their words — stays in its cut as before: nothing it draws is lost; only its
        # lone words go beside the cut and its lone lines and frames out of it)
        for uid, u in U.items():
            rest = [p for p in u["out"] if not any(p is q for q in u.get("cut_away") or [])]
            near = NEAR_LINES * u["L"]
            while rest:
                comp, rest = [rest[0]], rest[1:]
                grown = True
                while grown:
                    grown = False
                    for p in list(rest):
                        if _gap_to(p, comp) <= near:
                            comp.append(p)
                            rest.remove(p)
                            grown = True
                pictures = any(p.kind == "image" and _real(p) for p in comp)
                marks = any(p.kind == "drawing" and p.data.get("fill") for p in comp) and any(p.kind == "text" for p in comp)
                if pictures or marks:
                    u["main"] += comp
                    u["out"] = [p for p in u["out"] if not any(p is q for q in comp)]
                    for p in comp:
                        where[p.id] = uid
        # 3. what each unit keeps, gives, and shows as words of its own beside its cut
        for uid, u in U.items():
            if not u["touched"]:
                continue
            b = by_id[uid]
            own_ids = {i for i in b.get("ids") or [] if i in on_page}
            keep = u["main"] + u["in"]
            far = {p.id for p in u["out"] if p.kind == "text" and p.id in own_ids}
            # (a word is shown beside the cut only with the whole element it belongs to — a note, a
            # title line, a label; a part of one stays in the cut)
            elems = _elements(b)
            for e in elems:
                ids = [i for i in e.get("ids") or [] if i in on_page]
                back = [i for i in ids if i in far]
                if back and len(back) < len(ids):
                    keep += [on_page[i] for i in back]
                    far -= set(back)
            covered = {i for e in elems for i in e.get("ids") or []}
            keep += [on_page[i] for i in sorted(far - covered)]
            far &= covered
            given = {p.id: vid for vid, v in U.items() if vid != uid for p in v["in"] if p.id in own_ids}
            out[uid] = {"own": keep, "far": sorted(far), "moved_out": given}
    return out


def _elements(b: dict) -> list[dict]:
    """The block's text elements ({"runs", "ids"}) in order: its title, nodes, points, notes, words."""
    found: list[dict] = []

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get("runs"), list) and x.get("ids"):
                found.append(x)
                return
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for k, v in b.items():
        if k not in ("ids", "source", "images", "crop_bbox", "far_text"):
            walk(v)
    return found


def far_text(b: dict, far: set, on_page: dict, clip) -> dict:
    """{"before": [runs], "after": [runs]}: the unit's far elements (each of its own words a cut
    doesn't hold) in reading order, those printed above its cut (or to its left, level with its
    top half) before it, the rest after it."""
    before, after = [], []
    for e in sorted((e for e in _elements(b) if e.get("ids") and all(i in far for i in e["ids"] if i in on_page)
                     and any(i in on_page for i in e["ids"])),
                    key=lambda e: (cutouts._union([on_page[i].bbox for i in e["ids"] if i in on_page])[1],
                                   cutouts._union([on_page[i].bbox for i in e["ids"] if i in on_page])[0])):
        bb = cutouts._union([on_page[i].bbox for i in e["ids"] if i in on_page])
        cy = (bb[1] + bb[3]) / 2
        up = bb[3] <= clip[1] or (bb[2] <= clip[0] and cy <= (clip[1] + clip[3]) / 2)
        (before if up else after).append(_runs(e))
    return {"before": before, "after": after}


def plan_units(doc: dict, pp: dict, images: dict | None = None) -> dict[str, dict]:
    """{block id: {"page", "own", "others"}} for every chart, diagram and picture table — every
    picture with words laid on it, and KPI tiles set on panels of their own — cut from its page
    (cutouts): its own pieces on its page (its title, callouts and notes printed there included),
    every other block lying wholly inside it (marked `taken_into`, shown in the cut and nowhere
    else) and the frames, panels and plain pictures that enclose only its own pieces (its look).
    "others" are the pieces removed from the cut: other content blocks' (shown elsewhere on the
    page), the page's header and footer, the section's heading. The page's decoration stays."""
    hf = {p.get("page"): set(p.get("header_footer_ids") or []) for p in doc.get("pages") or []}
    titles = {p.get("page"): p.get("title_ids") or [] for p in doc.get("pages") or []}
    heads = {i for s in doc.get("sections") or [] for i in s.get("heading_ids") or []}
    taken_heads = _heads_taken(doc, pp)       # (what a cut leaves out: not a picture's own lettering)
    blocks = [b for s in doc.get("sections") or [] for b in s.get("blocks") or [] if b.get("type") != "page_marker"]
    units: dict[str, dict] = {}
    used: set[str] = set()
    # (a page read from its picture, its look its pictures and drawn shapes: cut whole, as printed —
    # page_looks; before collages and panels, which would take its pictures apart)
    for b in blocks:
        n = _page_of(b)
        if not b.get("page_look") or n not in pp:
            continue
        on_page = {p.id: p for p in pp[n]}
        own = [on_page[i] for i in b["page_look"] if i in on_page]
        page_rect = (0.0, 0.0, max(p.bbox[2] for p in pp[n]), max(p.bbox[3] for p in pp[n]))
        for pg in doc.get("pages") or []:
            if pg.get("page") == n and pg.get("width"):
                page_rect = (0.0, 0.0, float(pg["width"]), float(pg["height"]))
        content = {i: o["id"] for o in blocks if o is not b for i in o.get("ids") or [] if i in on_page}
        units[b["id"]] = _unit(n, own, pp[n], cutouts.area_of(own, page_rect), content, hf.get(n, set()), used)
        units[b["id"]].update(page_w=page_rect[2] - page_rect[0], whole=True)
    plan_collages(doc, pp, units, used)
    plan_panels(doc, pp, units, used)
    if split_tabs(doc, pp, units):
        blocks = [b for s in doc.get("sections") or [] for b in s.get("blocks") or [] if b.get("type") != "page_marker"]
    # a diagram whose pieces all lie within another diagram's area on its page is a part of that
    # composition (a label split one model into its parts): the enclosing one is planned first and
    # takes it in whole; a part not taken in is planned after, as itself
    inner = _inner_diagrams(blocks, pp)
    strays: list = []
    marks_of = {p.get("page"): p.get("marks") for p in doc.get("pages") or [] if p.get("marks")}
    tile_crops, released = _tile_crops(blocks, pp, marks_of)
    # (a chart or diagram whose labelled pieces span other blocks keeps its own graphic: its far
    # words are shown beside its cut, a part of a neighbour goes to that neighbour)
    regrouped = regroup_units(blocks, pp, {n: hf.get(n, set()) | heads for n in pp}, inner, units)
    grounds = page_grounds(doc, pp)
    running_files = running_pictures(doc)
    mixed_logo_groups = set()
    for b in [b for b in blocks if b["id"] not in inner] + [b for b in blocks if b["id"] in inner]:
        n = _page_of(b)
        if b.get("taken_into") or b["id"] in units:
            continue
        # (a photo, a logo or an icon is the PDF's own picture file, never a cut: only a shape with
        # words on it — a banner, a chevron, a box and its label — is cut as printed)
        # (assemble's "cut": false — other blocks' words fill much of its area — is advice only: those
        # words are removed from the cut, and the cut's own checks, here and in cutouts, decide)
        # (a picture the page prints as a composition — clipped into a shape, laid over a coloured
        # one, other photos and shapes printed on it — is cut as printed: its file alone looks unlike
        # the page, composed_pictures)
        picture = b.get("type") == "image" and (b.get("image_kind") not in PICTURE_FILES or _words_on_own_picture(b, pp.get(n))
                                                or bool(b.get("printed_look")))
        if b.get("type") == "image" and (not picture or _text_card(b, pp.get(n), blocks, images)):
            continue
        tiles = b.get("type") == "kpi_tiles"
        if not n or n not in pp:
            continue
        on_page = {p.id: p for p in pp[n]}
        # (KPI tiles, or a table of a row or two set out as tiles, whose words have their direction
        # marks drawn by them — "S. Acid Price ↑", "▼ 6%" — are cut as printed, the marks with them)
        marked = _marks_by(b, on_page, marks_of.get(n) or [], blocks) if tiles or _tile_table(b) else []
        if not (b.get("type") in UNIT_TYPES or _picture_table(b) or _stepped_table(b) or picture or tiles or marked):
            continue
        own = [on_page[i] for i in b.get("ids") or [] if i in on_page] + [p for p in marked if p.id not in (b.get("ids") or [])]
        # (a shape or picture the label gave the unit from elsewhere on the page doesn't stretch its cut;
        # a stepped table's graphic is where its words are)
        crop = tile_crops.get(b["id"]) or b.get("crop_bbox")
        if not crop and _stepped_table(b):
            crop = cutouts._union([p.bbox for p in own if p.kind == "text"])
        own, _strays = cutouts.trim(own, crop)
        own0 = own
        own = _off_grounds(own, crop, b, on_page, titles.get(n), sorted(hf.get(n, set())))
        running = [on_page[i] for i in hf.get(n, set()) if i in on_page and on_page[i].kind == "text"]
        run_bands = {p.id for p in own0 if p not in own and any(cutouts._centre_in(q, p.bbox) for q in running)}
        # (the parts of a composition its labels split off — diagrams lying mostly within it — are its own)
        merged = [o for o in blocks if inner.get(o["id"]) == b["id"] and not o.get("taken_into") and o["id"] not in units]
        for o in merged:
            own += cutouts.trim([on_page[i] for i in o.get("ids") or [] if i in on_page], o.get("crop_bbox"))[0]
        rg = regrouped.get(b["id"])
        if rg:
            # (a band behind the running header or footer, given up above, stays given up)
            own = [p for p in rg["own"] if p.id not in run_bands]
        # (the picture the page is printed on — the slides' template with its header band — is the
        # page's furniture: it never stretches the cut over the page, and the cut doesn't draw it,
        # unless the unit's own white lettering is printed on it alone)
        ground_n = grounds.get(n, set())
        if ground_n:
            own = [p for p in own if p.id not in ground_n] or own
            ground_n = {g for g in ground_n if g in on_page and not _ground_needed(own, on_page[g], pp[n], ground_n)}
        if not own:
            continue
        # (a diagram of boxes: its pictures printed outside every box are a row of their own — the
        # brands' logos under the boxes — cut as printed beside it, never set into its boxes)
        if b.get("type") == "diagram":
            row = _row_outside_boxes(own, pp[n])
            if row:
                own = [p for p in own if p not in row]
                strays.append((b, row))
        # (a photo printed under the unit's own words, mostly behind them — a tile's faded backdrop —
        # is the unit's ground: cut with it as printed, never a picture of its own beside it)
        backs = _backdrops(own, blocks, b, on_page, n, units)
        for o in backs:
            own += [on_page[i] for i in o.get("ids") or [] if i in on_page]
        merged += backs
        page_rect = (0.0, 0.0, max(p.bbox[2] for p in pp[n]), max(p.bbox[3] for p in pp[n]))
        for pg in doc.get("pages") or []:
            if pg.get("page") == n and pg.get("width"):
                page_rect = (0.0, 0.0, float(pg["width"]), float(pg["height"]))
        content: dict[str, str] = {}
        cand = {}
        for o in blocks:
            if o is b:
                continue
            ids = [i for i in o.get("ids") or [] if i in on_page]
            for i in ids:
                if i not in released:
                    content[i] = o["id"]
            if o.get("taken_into") or o["id"] in units or (o.get("type") not in TAKEN_TYPES and not _title_only(o)) \
                    or any(o is x for x in merged):
                continue
            # (a photo lying wholly inside the cut is taken in and shown there, once, as printed —
            # the lead's decision; one crossing its edge or outside stays its own picture file)
            all_ids = o.get("ids") or []
            if all_ids and all(_id_page(i) == n for i in all_ids):
                pieces = [on_page[i] for i in all_ids if i in on_page]
                if b["type"] == "diagram" and o.get("type") == "image" and o.get("image_kind") == "logo":
                    # A label can group a diagram's brand with the slide's recurring header logo.
                    # Only the displayed pieces belong in the containment test, as in _pics().
                    displayed = [p for p in pieces if p.kind != "image" or p.data.get("file") not in running_files]
                    if displayed and len(displayed) < len(pieces):
                        mixed_logo_groups.add((b["id"], o["id"]))
                    pieces = displayed
                if pieces:
                    cand[o["id"]] = pieces
        if rg:
            # (its pieces now shown by a neighbour's cut: not in its cut)
            content.update(rg["moved_out"])
        hidden_n = hf.get(n, set()) | taken_heads | ground_n

        def attempt(own_try, content_try):
            """(clip, taken, frames) of the unit's cut with these pieces, or None: no cut to make."""
            mine0 = {p.id for p in own_try}
            loose = [p for p in pp[n] if p.id not in content_try and p.id not in mine0 and p.kind in ("drawing", "image")
                     and p.id not in hf.get(n, set())]
            clip, taken, frames = cutouts.unit_of(own_try, cand, page_rect, loose, content_try, on_page)
            if not clip:
                return None
            own_texts = any(p.kind == "text" for p in own_try)
            # a picture becomes a cut only with words laid on it (a banner, a chevron, a box with its
            # label): picture and words together, as printed; a picture alone stays the PDF's own file
            if picture and not own_texts and not any(any(p.kind == "text" for p in cand[t]) for t in taken):
                return None
            # KPI tiles become a cut only set on panels or pictures of their own (an infographic's tiles),
            # or carrying marks of their own by their numbers (a ▲/▼ arrow, an icon, a picture: drawn as
            # printed, so a fall never reads as growth)
            if tiles and not frames and not any(p.kind in ("drawing", "image") for p in own_try):
                return None
            whole = own_try + [p for t in taken for p in cand[t]] + frames
            # an empty shell — its words and pictures went to other blocks, leaving frames and bands —
            # isn't cut: the block shows as itself (a picture, its words)
            if not _has_content(whole):
                return None
            # a shell — the words and pictures taken out of its area cover more of it than its own — or a
            # cut showing a light word with nothing behind it isn't cut (cutouts measures both; the shell
            # decision is the cut module's)
            shown, gone, _ = cutouts.split(pp[n], whole, clip, content_try, hidden_n, used)
            if not cutouts.worth_cutting(whole, clip, gone, ground_n) or cutouts.unreadable(shown, {p.id for p in whole}):
                return None
            return clip, taken, frames

        far: list[str] = []
        made = None
        alt = None
        if rg and rg["far"]:
            # (its far words stay in its cut while it can be cut with them; only when they stretch it
            # over other blocks so far it can't be, they are shown beside it as text — decided here,
            # or, should the cut itself refuse the stretched area, by make_cuts with `alt`)
            with_far = own + [on_page[i] for i in rg["far"]]
            content_far = {**content, **{i: f"{b['id']}~far" for i in rg["far"]}}
            made = attempt(with_far, content)
            if made:
                alt = (own, content_far, attempt(own, content_far))
                own = with_far
            else:
                far = list(rg["far"])
                content = content_far
        if made is None:
            made = attempt(own, content)
        if not made:
            continue
        clip, taken, frames = made
        for o in merged:
            o["taken_into"] = b["id"]
        for o in blocks:
            if o["id"] in taken:
                o["taken_into"] = b["id"]
                own += cand[o["id"]]
        own += frames
        if alt and alt[2]:
            # (the unit without its far words, kept for make_cuts: only what the cut with them takes in)
            own_a, content_a, (clip_a, taken_a, frames_a) = alt
            taken_a = [t for t in taken_a if t in taken]
            own_a = own_a + [p for t in taken_a for p in cand[t]] + frames_a
            alt_unit = _unit(n, own_a, pp[n], clip_a, content_a, hidden_n, set(used))
            alt_unit.update(page_w=page_rect[2] - page_rect[0], release=[t for t in taken if t not in taken_a],
                            far_text=far_text(b, set(rg["far"]), on_page, clip_a))
        units[b["id"]] = _unit(n, own, pp[n], clip, content, hidden_n, used)
        units[b["id"]]["page_w"] = page_rect[2] - page_rect[0]
        if b.get("printed_look"):
            units[b["id"]]["whole"] = True
        units[b["id"]]["grounds"] = set(ground_n)
        if alt and alt[2]:
            alt_unit["grounds"] = set(ground_n)
            units[b["id"]]["alt"] = alt_unit
        if far:
            b["far_text"] = far_text(b, set(far), on_page, clip)
    # each row of pictures a diagram's boxes left out stands after it, cut as printed
    for b, row in strays:
        if b["id"] not in units:
            continue
        n = _page_of(b)
        page_rect = (0.0, 0.0, max(p.bbox[2] for p in pp[n]), max(p.bbox[3] for p in pp[n]))
        tall = max(p.bbox[3] - p.bbox[1] for p in row)
        loose = [p for p in pp[n] if p.kind == "image" and p not in row and _beside_row(p, row)
                 and p.bbox[3] - p.bbox[1] <= 2 * tall and str(p.data.get("file") or "") not in running_files
                 and not any(p.id in (o.get("ids") or []) for o in blocks)]
        row = sorted(row + loose, key=lambda p: (p.bbox[0], p.bbox[1]))
        rid = f"{b['id']}r"
        clip = cutouts.area_of(row, page_rect)
        content = {i: o["id"] for o in blocks for i in o.get("ids") or [] if i not in {p.id for p in row}}
        hidden_n = {p.get("page"): set(p.get("header_footer_ids") or []) for p in doc.get("pages") or []}.get(n, set())
        units[rid] = _unit(n, row, pp[n], clip, content, hidden_n, used)
        units[rid]["page_w"] = page_rect[2] - page_rect[0]
        for s in doc.get("sections") or []:
            k = next((k for k, o in enumerate(s.get("blocks") or []) if o is b), None)
            if k is not None:
                s["blocks"].insert(k + 1, {"id": rid, "type": "image", "image_kind": "logo", "ids": [p.id for p in row], "_row_of": b["id"],
                                           "images": [{"id": p.id, "file": p.data.get("file"), "bbox": list(p.bbox)} for p in row],
                                           "caption": [], "source": {"page": n, "bbox": list(clip)}})
                break
    # each photo taken into a cut is named there by its own alt text (digit-free, as every name)
    for o in blocks:
        t = o.get("taken_into")
        if t in units and o.get("type") == "image":
            if (t, o["id"]) in mixed_logo_groups:
                # A name for the group can describe the omitted header or the whole slide.
                # A specific placement may still carry its own source label.
                for im in o.get("images") or []:
                    if isinstance(im, dict) and im.get("alt") and im.get("id") and im.get("file") not in running_files:
                        units[t].setdefault("alts", {})[im["id"]] = charts_svg.wordy(im["alt"])
            else:
                alt = charts_svg.wordy(o.get("alt") or "")
                for i in o.get("ids") or []:
                    units[t].setdefault("alts", {})[i] = alt
    return units


def _off_grounds(own: list, crop, b: dict, on_page: dict, title_ids=(), running_ids=()) -> list:
    """A unit's pieces less the page's panel behind its title: a filled shape the labels gave the unit
    that lies behind the page's own title, which the unit's graphic area (`crop`, assemble's) leaves
    out, is the page's panel, not the unit's graphic (a page's title is never in a unit's cut): it
    doesn't stretch the cut, it stays the backdrop, drawn where it reaches the cut, clipped at its edge
    (as a shared ground in plan_panels); and the unit's shapes printed off that panel, while all its
    words lie on it, are the panel's ornaments (a mark at the page's edge by its title), not the
    unit's. Without a crop, or with the title within it (a slide cut whole): as it is.
    So, too, a filled shape of the unit's behind the page's running header or footer (`running_ids`:
    its words), which the crop leaves out: one of its paths is the header's band (a white pill under
    the running line, painted with the graphic's own white shapes as one piece), and the header is
    never in a cut — it doesn't stretch the cut over the page's top, and stays drawn where it reaches
    the cut."""
    if not crop:
        return own
    mine = set(b.get("ids") or [])

    def off_crop(ids):
        return [on_page[i] for i in ids or () if i in on_page and i not in mine and on_page[i].kind == "text"
                and not cutouts._centre_in(on_page[i], crop)]

    def behind(ws):
        return [p for p in own if p.kind == "drawing" and p.data.get("fill")
                and not cutouts._inside(p.bbox, crop) and any(cutouts._centre_in(q, p.bbox) for q in ws)]
    title = off_crop(title_ids)
    grounds = behind(title)
    bands = [p for p in behind(off_crop(running_ids)) if p not in grounds]
    if not grounds:
        return [p for p in own if p not in bands] or own
    kept = [p for p in own if p not in grounds and p not in bands]
    words = [p for p in kept if p.kind == "text"]
    for g in grounds:
        if words and all(cutouts._centre_in(p, g.bbox) for p in words):
            kept = [p for p in kept if p.kind == "text" or cutouts._centre_in(p, g.bbox)]
    return kept or own


BACKDROP_SHARE = 0.5  # a photo at least this share of which lies under a unit's own words and marks is its backdrop


def _backdrops(own: list, blocks: list, b: dict, on_page: dict, n: int, units: dict) -> list[dict]:
    """The picture blocks on page `n` that are the backdrop of a unit (`own`: its pieces): a picture
    alone (no words of its own) with some of the unit's words printed on it, at least BACKDROP_SHARE
    of it lying under the unit's own words and marks — a KPI tile's faded photo. A page-wide ground
    lies mostly elsewhere and is no unit's backdrop."""
    words = [p for p in own if p.kind == "text" and _real(p)]
    if not words:
        return []
    area = cutouts._union([p.bbox for p in own if p.kind in ("text", "drawing") or _real(p)])
    if not area:
        return []
    out = []
    for o in blocks:
        if o is b or o.get("type") != "image" or o.get("taken_into") or o["id"] in units:
            continue
        ids = o.get("ids") or []
        ps = [on_page[i] for i in ids if i in on_page]
        if not ps or len(ps) != len(ids) or any(p.kind != "image" for p in ps):
            continue
        for p in ps:
            pa = cutouts._area(p.bbox)
            if pa <= 0 or not any(cutouts._centre_in(w, p.bbox) for w in words) \
                    or cutouts._area(cutouts._inter(p.bbox, area)) < BACKDROP_SHARE * pa:
                break
        else:
            out.append(o)
    return out


def _boxes_of(own: list, page: list) -> list:
    """A unit's boxes: the filled shapes (its own or the page's) its words sit in."""
    words = [p for p in own if p.kind == "text" and _real(p)]
    return [f for f in page if f.kind == "drawing" and f.data.get("fill") and any(cutouts._centre_in(w, f.bbox) for w in words)
            and not cutouts._inside(f.bbox, cutouts._union([w.bbox for w in words]) or f.bbox, 0)]


def _row_outside_boxes(own: list, page: list) -> list:
    """A diagram's pictures lying outside every box its words sit in, when all its words sit in boxes
    and the boxes hold some of its pictures too: a row printed apart (logos under the panel)."""
    words = [p for p in own if p.kind == "text" and _real(p)]
    pics = [p for p in own if p.kind == "image" and _real(p)]
    boxes = [f for f in _boxes_of(own, page) if cutouts._area(f.bbox) < cutouts.GROUND_SHARE * cutouts._area(
        (0, 0, max(q.bbox[2] for q in page), max(q.bbox[3] for q in page)))]
    if not words or not pics or not boxes or not all(any(cutouts._centre_in(w, f.bbox) for f in boxes) for w in words):
        return []
    span = cutouts._union([f.bbox for f in boxes])
    # (small pictures — logos — each at most half as tall as the boxes: a panel's own picture is none)
    out = [p for p in pics if not any(cutouts._centre_in(p, f.bbox) for f in boxes)
           and p.bbox[3] - p.bbox[1] <= (span[3] - span[1]) / 2]
    if not out:
        return []
    # (a row of its own: wholly above or below the boxes, and reaching past them sideways — not the
    # boxes' own icons set over each card)
    row = cutouts._union([p.bbox for p in out])
    apart = row[1] >= span[3] or row[3] <= span[1]
    wider = row[0] < span[0] - cutouts.INSIDE or row[2] > span[2] + cutouts.INSIDE
    return out if apart and wider else []


def _beside_row(p, row: list) -> bool:
    """A picture set in the row: sharing half its height with one of the row, no further from it
    than its own height."""
    for q in row:
        share = min(p.bbox[3], q.bbox[3]) - max(p.bbox[1], q.bbox[1])
        h = min(p.bbox[3] - p.bbox[1], q.bbox[3] - q.bbox[1])
        if h > 0 and share >= h / 2 and cutouts._gap(p.bbox, q.bbox) <= p.bbox[3] - p.bbox[1]:
            return True
    return False


SHELL_SHARE = 0.2     # a shape-and-words cut whose words and pictures cover less than this share of it is a shell
HOLDING_SHARE = 0.5   # a unit whose filled shapes hold its words in fewer than this share of them is a shell
FILL_MIN = 0.005      # a filled shape this share of the cut or more counts as one of its boxes


def _fills_hold_words(own: list, clip) -> bool:
    """Whether a unit's filled shapes (its boxes, bars, bands and shape pictures) hold its words: at
    least HOLDING_SHARE of them have one of its words (letters or digits) inside. A unit with no
    filled shapes holds its words if it has any word or real picture at all."""
    words = [p for p in own if p.kind == "text" and any(ch.isalnum() for ch in str(p.data.get("text") or ""))]
    a = cutouts._area(clip)
    fills = [p for p in own if a > 0 and cutouts._area(p.bbox) >= FILL_MIN * a
             and ((p.kind == "drawing" and p.data.get("fill")) or (p.kind == "image" and p.data.get("plain")))]
    if not fills:
        return _has_content(own)
    holding = sum(1 for f in fills if any(cutouts._centre_in(w, f.bbox) for w in words))
    return holding >= HOLDING_SHARE * len(fills)


def _content_share(own: list, clip) -> float:
    """How much of a cut its words and pictures cover (its frames, fills and bullet marks not
    counted)."""
    a = cutouts._area(clip)
    if a <= 0:
        return 0.0
    real = [p for p in own if (p.kind == "text" and any(ch.isalnum() for ch in str(p.data.get("text") or "")))
            or (p.kind == "image" and not p.data.get("plain") and not p.data.get("hidden"))]
    return min(1.0, sum(cutouts._area(cutouts._inter(p.bbox, clip)) for p in real) / a)


def _heads_taken(doc: dict, pp: dict) -> set[str]:
    """The section headings' pieces a cut leaves out (shown as the heading instead). Not a title
    printed on a picture (a badge) that took lines of another type so it isn't cut mid-phrase
    (assemble._alike: "Carbon Positive for" over a large "15 years", "in a row"): the title is set
    in that picture's lettering, and the lettering stays in the picture's cut, whole, as printed.
    The page's title repeats it; it never takes it out of the picture. (A picture covering
    GROUND_SHARE of the page or more is the page's ground, never such a picture.)"""
    heads = {i for s in doc.get("sections") or [] for i in s.get("heading_ids") or []}
    on_page: dict = {}
    for n, ps in pp.items():
        for p in ps:
            on_page[p.id] = (n, p)
    sizes = {p.get("page"): float(p.get("width") or 0) * float(p.get("height") or 0) for p in doc.get("pages") or []}
    kept: set[str] = set()
    for s in doc.get("sections") or []:
        joined = [on_page[i] for i in s.get("heading_joined_ids") or [] if i in on_page]
        if not joined:
            continue
        n = joined[0][0]
        ps = pp.get(n) or []
        area = sizes.get(n) or cutouts._area((0.0, 0.0, max((p.bbox[2] for p in ps), default=0.0),
                                             max((p.bbox[3] for p in ps), default=0.0)))
        pictures = [q for q in ps if q.kind == "image" and not q.data.get("plain") and not q.data.get("hidden")
                    and cutouts._area(q.bbox) < cutouts.GROUND_SHARE * area]
        under = [q for q in pictures if any(cutouts._on(p, q) for _, p in joined)]
        kept |= {i for i in s.get("heading_ids") or [] if i in on_page and on_page[i][0] == n
                 and any(cutouts._on(on_page[i][1], q) for q in under)}
    return heads - kept


def page_grounds(doc: dict, pp: dict) -> dict[int, set[str]]:
    """{page: the ids of the pictures it is printed on}: a picture covering GROUND_SHARE of its page
    or more, the same picture (by its digest, else its file) printed so on RUNNING_PICTURE_PAGES
    pages or more — the slides' template, its header band, logo dots and footer band drawn in one
    picture. It is the pages' furniture, as their running header and footer are: no block's own
    piece, never part of what a cut or a picture of the page shows."""
    sizes = {p.get("page"): float(p.get("width") or 0) * float(p.get("height") or 0) for p in doc.get("pages") or []}
    found: dict[str, dict[int, set[str]]] = {}
    for n, ps in pp.items():
        area = sizes.get(n) or cutouts._area((0.0, 0.0, max((p.bbox[2] for p in ps), default=0.0),
                                             max((p.bbox[3] for p in ps), default=0.0)))
        for p in ps:
            key = str(p.data.get("sha1") or p.data.get("file") or "") if p.kind == "image" else ""
            if key and area > 0 and cutouts._area(p.bbox) >= cutouts.GROUND_SHARE * area:
                found.setdefault(key, {}).setdefault(n, set()).add(p.id)
    out: dict[int, set[str]] = {}
    for by_page in found.values():
        if len(by_page) >= RUNNING_PICTURE_PAGES:
            for n, ids in by_page.items():
                out.setdefault(n, set()).update(ids)
    return out


def drop_grounds(doc: dict, pp: dict) -> None:
    """A picture block shows no picture its page is printed on (page_grounds): a strip of product
    photos the labels gave the slide's template ground with is those photos, laid out as they sit,
    without the page's header band and footer band around them."""
    grounds = page_grounds(doc, pp)
    if not grounds:
        return
    for s in doc.get("sections") or []:
        for b in s.get("blocks") or []:
            g = grounds.get(_page_of(b) or 0)
            if b.get("type") != "image" or not g or b.get("cutout") or len(b.get("images") or []) < 2:
                continue
            keep = [im for im in b["images"] if not (isinstance(im, dict) and im.get("id") in g)]
            if keep and len(keep) < len(b["images"]):
                b["images"] = keep


def _ground_needed(own: list, ground, page: list, grounds: set[str]) -> bool:
    """The unit's own light words (white lettering) are printed on the page's ground picture with
    nothing else of the page under them (no other picture, no dark shape): the ground is what makes
    them readable, so their cut keeps it as their backdrop."""
    backs = [q for q in page if q.id not in grounds and (
        (q.kind == "image" and not q.data.get("hidden"))
        or (q.kind == "drawing" and str(q.data.get("fill") or "").startswith("#") and cutouts._lum(q.data["fill"]) < cutouts.LIGHT))]
    for t in own:
        col = str(t.data.get("colour") or "")
        if t.kind != "text" or not cutouts._content(t) or not col.startswith("#") or cutouts._lum(col) < cutouts.LIGHT:
            continue
        if cutouts._centre_in(t, ground.bbox) and not any(cutouts._centre_in(t, b.bbox) for b in backs):
            return True
    return False


def _unit(n: int, own: list, page: list, clip, content, hidden_ids: set, used: set) -> dict:
    """A unit's pieces and the pieces removed from its cut: other content blocks' pieces and the
    page's header, footer and heading; a loose word or picture the cut's edge would slice through
    ("iama" of "Fiama"); a loose picture an earlier cut already shows (each picture in one cut)."""
    mine = {p.id for p in own}
    clip = clip or cutouts.area_of(own, (0, 0, 1e9, 1e9))
    others = []
    for p in page:
        if p.id in mine:
            continue
        crosses = cutouts._area(cutouts._inter(p.bbox, clip)) > 0
        if p.id in content or p.id in hidden_ids:
            others.append(p)
        elif crosses and p.kind in ("text", "image") and not cutouts._inside(p.bbox, clip):
            others.append(p)
        elif crosses and p.kind == "image" and p.id in used:
            others.append(p)
        elif crosses and p.kind == "image":
            used.add(p.id)
    used.update(p.id for p in own if p.kind == "image")
    return {"page": n, "own": own, "others": others, "pieces": page, "content": set(content), "hidden": set(hidden_ids)}


def _has_content(own: list) -> bool:
    """A unit with something of its own to show: a word (letters or digits, not a lone bullet) or a
    picture that is no plain shape."""
    return any((p.kind == "text" and any(ch.isalnum() for ch in str(p.data.get("text") or "")))
               or (p.kind == "image" and not p.data.get("plain") and not p.data.get("hidden")) for p in own)


_LAYER_FIG = re.compile(r'<tspan data-fig="([^"]+)">')


def signed_layer(svg: str, figures: dict) -> str:
    """A cut's text layer with each figure printed by an arrow or triangle (marks.py) carrying its
    signed value: <tspan data-fig data-value="-17">17%</tspan> for a fall, as <data value> does
    in the page's text. Every other figure's tspan as it is."""
    def one(m: re.Match) -> str:
        f = figures.get(m.group(1)) or {}
        if f.get("direction") in ("up", "down") and f.get("value") not in (None, ""):
            return f'<tspan data-fig="{m.group(1)}" data-value="{f["value"]}">'
        return m.group(0)
    return _LAYER_FIG.sub(one, svg) if svg and "data-fig" in svg else svg


_FOLIO = re.compile(r"\W*\d{1,4}\W*")


def printed_width(page: dict | None, pieces, clip, page_w: float | None) -> float | None:
    """The width of the printed page a cut lies on. A PDF page holding two printed pages side by side —
    a spread: its running header or footer prints a page number in each half — is two pages: a cut
    lying within one half is sized by that half, as a cut on a page of its own is (its share of the
    web column is its share of the page it is printed on)."""
    if not page_w or not page or not pieces or not clip or float(page_w) <= float(page.get("height") or 0):
        return page_w                     # (a page taller than wide is one printed page)
    hf = set(page.get("header_footer_ids") or [])
    mid = float(page_w) / 2
    folios = [p for p in pieces if p.id in hf and p.kind == "text" and _FOLIO.fullmatch(str(p.data.get("text") or ""))]
    if not (any(p.bbox[2] <= mid for p in folios) and any(p.bbox[0] >= mid for p in folios)):
        return page_w
    if clip[2] <= mid + cutouts.MARGIN or clip[0] >= mid - cutouts.MARGIN:
        return mid
    return page_w


def make_cuts(doc: dict, units: dict, pdf_bytes: bytes, *, text_as_path: bool) -> dict[str, bytes]:
    """Each unit cut from its page (b["cutout"]); returns the picture files the cuts point at."""
    import pymupdf
    files: dict[str, bytes] = {}
    figures = doc["figures"]
    pages_by_n = {p.get("page"): p for p in doc.get("pages") or []}
    claimed: set[str] = set()      # pictures and loose frames an earlier cut shows (each shown once)
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as src:
        for s in doc["sections"]:
            # (a group's chart with no title of its own is named by its group's heading, its title in the PDF)
            heads = {b["chart_group_head"]: _plain(b.get("runs"), figures) for b in s["blocks"] if b.get("chart_group_head")}
            for b in s["blocks"]:
                u = units.get(b["id"])
                if not u:
                    continue
                if not _has_content(u["own"]):
                    # (a frame, a band or a dashed box with no words or picture of its own left in it —
                    # its words went to other blocks — is an empty shell: nothing to show)
                    b["cut_empty"] = True
                    continue
                # (an SVG's <title> and <desc> carry no number: one there couldn't be marked as the
                # document's figure; the numbers are the cut's own text and the values table)
                if b["type"] == "chart":
                    title = charts_svg.wordy(_plain(b["title"], figures)) \
                        or charts_svg.wordy(heads.get(b.get("chart_group"), "")) or charts_svg.wordy(s["heading_plain"])
                    desc = charts_svg.describe(charts_svg.model(b, figures))
                elif b["type"] == "diagram":
                    title = charts_svg.wordy(_plain(b["title"], figures) or s["heading_plain"])
                    desc = " · ".join(t for t in (charts_svg.wordy(_plain(n["title"] or n["runs"], figures)) for n in b["nodes"]) if t)
                else:
                    title, desc = charts_svg.wordy(_plain(b.get("caption"), figures) or s["heading_plain"]), ""
                n = u["page"]
                figs = [(fid, f["raw"], tuple(f["source"]["bbox"])) for fid, f in figures.items()
                        if (f.get("source") or {}).get("page") == n and f.get("raw") and f["source"].get("bbox")]
                axis_ref = f"{b['id']}-axis" if b.get("axis_caption") else None
                c = cutouts.cut(src, n, u["own"], u["others"], uid=f"{b['id']}-cut", title=title, desc=desc, axis_ref=axis_ref,
                                text_as_path=text_as_path, figures=figs, page=u.get("pieces"),
                                content=u.get("content"), hidden=u.get("hidden"), used=claimed,
                                alts=u.get("alts") or {}, grounds=u.get("grounds") or (), whole=bool(u.get("whole")))
                if c is None and u.get("alt"):
                    # (the cut stretched by its far words is refused: cut without them, the words
                    # shown beside it; a block only the stretched cut took in shows as itself)
                    a = u["alt"]
                    c = cutouts.cut(src, n, a["own"], a["others"], uid=f"{b['id']}-cut", title=title, desc=desc, axis_ref=axis_ref,
                                    text_as_path=text_as_path, figures=figs, page=a.get("pieces"),
                                    content=a.get("content"), hidden=a.get("hidden"), used=claimed,
                                    alts=u.get("alts") or {}, grounds=a.get("grounds") or ())
                    if c is not None:
                        u = a
                        b["far_text"] = a["far_text"]
                        for s2 in doc["sections"]:
                            for o in s2.get("_taken") or []:
                                if o["id"] in a["release"]:
                                    o["taken_into"] = None
                if c is None:
                    # (the cut module found nothing worth cutting: the block shows as itself — its
                    # words, its pictures — never nothing)
                    continue
                if c.missed:
                    log.warning("v2 render: %s numbers in the cut of %s found no figure", c.missed, b["id"])
                units[b["id"]]["shown"] = set(c.shown)      # (what the page shows in a cut: inline_marks)
                # (headings printed inside the cut — a panel's own name bars — stay headings of the
                # page, read before the picture; one only repeating the cut's own name is said once)
                said = {" ".join(t.split()).casefold() for t in (title, s["heading_plain"])}
                b["_cut_headings"] = [h for h in s.get("_taken", ()) if h.get("type") == "heading"
                                      and h.get("taken_into") == b["id"] and h.get("ids") and set(h["ids"]) <= c.shown
                                      and " ".join(charts_svg.wordy(_plain(h.get("runs"), figures)).split()).casefold() not in said | {""}]
                if b.get("diagram_kind") == "framework_boxes" and u.get("collage") and not b.get("edge_list"):
                    printed = [p for p in u["pieces"] if p.id in c.shown]
                    if any(p.kind == "text" and p.id not in b.get("ids", []) for p in printed):
                        b["matrix"] = _framework_matrix(printed, figures, n)
                words = charts_svg.wordy(" ".join(p.data.get("text", "") for p in u["own"] if p.kind == "text"))
                b["cutout"] = {"kind": c.kind, "svg": signed_layer(c.svg, figures), "w": c.width, "h": c.height, "title": title, "desc": desc,
                            "missed": c.missed, "alt": words[:300] or title, "page": n,
                            "bbox": ",".join(f"{v:.2f}" for v in c.clip),
                            "file": bundle_path(c.file) if c.file else None, "key": c.file,
                            "max": round(c.width * cutouts.MAX_SCALE),
                            "share": round(min(1.0, c.width / (printed_width(pages_by_n.get(n), u.get("pieces"), c.clip,
                                                                               u.get("page_w")) or c.width)) * 100, 1)}
                files.update(c.files)
    return files


ROW_OVERLAP = 0.5         # two cuts whose heights on the page share this much of the smaller one sit in one row
ROW_SIDE = 1 / 3          # two cuts side by side may overlap left to right by this share of the narrower one
ROW_GAP = 16              # CSS px between two cuts of a row (the .v2-row gap)


CHART_ROW_W = 960         # CSS px: the report's column at its widest, which a group's charts share in a row
CHART_SCALE = 1.0         # a group's charts are set no smaller than this many CSS px per PDF point, rows allowing


def _chart_groups(s: dict) -> None:
    """Sibling charts printed under one title (assemble's `chart_group`, its heading's
    `chart_group_head`) are one item (`group`): the heading, then the charts in the PDF's order in a
    grid of equal cells, as many to a row as fit in the report's column at their printed size
    (CHART_SCALE), the rows filled evenly (8 charts: two rows of 4; 5: rows of 3 and 2)
    (`group_cols`); on a narrower screen two to a row when they pair up evenly (`group_cols_m`), then
    one. The grid is no wider than its cells at the scale cuts show at most (`group_max`)."""
    out: list[dict] = []
    for it in s.get("plan") or []:
        b = it.get("b")
        key = b.get("chart_group") if b else None
        prev = out[-1] if out else None
        if key and prev is not None and prev.get("group_key") == key and not it.get("marker") \
                and not it.get("gallery") and not it.get("scan"):
            prev["group"].append(b)
            continue
        if b and b.get("chart_group_head") and not it.get("gallery") and not it.get("scan"):
            it = {**it, "group_key": b["chart_group_head"], "group": []}
        elif key and not it.get("gallery") and not it.get("scan"):
            it = {**it, "b": None, "group_key": key, "group": [b]}
        out.append(it)
    plan = []
    for it in out:
        g = it.get("group")
        if g is None:
            plan.append(it)
            continue
        if len(g) < 2:
            # (a heading left with one chart or none: each shows as itself)
            base = {k: v for k, v in it.items() if k not in ("group", "group_key")}
            if base.get("b"):
                plan.append(base)
                base = {"b": None, "marker": None, "anchor": False, "title": [], "page": base.get("page")}
            plan += [{**base, "b": c} for c in g]
            continue
        k = len(g)
        widths = sorted(float((c.get("cutout") or {}).get("w") or 0) for c in g)
        w = widths[len(widths) // 2] * CHART_SCALE
        fit = max(1, int((CHART_ROW_W + ROW_GAP) // (w + ROW_GAP))) if w > 0 else k
        rows = -(-k // min(fit, k))
        cols = -(-k // rows)
        it["group_cols"] = cols
        it["group_cols_m"] = 2 if cols >= 2 and k % 2 == 0 else 1
        maxes = [c["cutout"]["max"] for c in g if (c.get("cutout") or {}).get("max")]
        if len(maxes) == k:
            it["group_max"] = cols * min(maxes) + ROW_GAP * (cols - 1)
        plan.append(it)
    s["plan"] = plan


def _rows(s: dict) -> None:
    """Cuts printed side by side — consecutive in reading order, on one page, their heights on the
    page overlapping, each to the right of the last (overlapping it by at most ROW_SIDE) — are one
    row (`row`), as the PDF lays them out; every other item keeps its place. A row is never wider
    than the cuts' printed span at the scale they show at most (`row_max`, CSS px; never less than
    their widest showing and the gaps between them), so cuts printed close together stay together:
    each cut's cell is no wider than its cut, and the room left over goes between them."""
    def box(it):
        b = it.get("b")
        if not b or it.get("gallery") or it.get("group") or not b.get("cutout") or not b["cutout"].get("bbox"):
            return None
        return tuple(float(v) for v in b["cutout"]["bbox"].split(","))
    out: list[dict] = []
    for it in s.get("plan") or []:
        prev = out[-1] if out else None
        bx = box(it)
        last = None
        if prev is not None and bx and not it.get("marker") and not it["b"].get("_card"):
            members = prev.get("row") or ([prev["b"]] if box(prev) else [])
            if members and members[-1]["cutout"].get("page") == it["b"]["cutout"].get("page"):
                last = tuple(float(v) for v in members[-1]["cutout"]["bbox"].split(","))
        if last is not None:
            share = min(last[3], bx[3]) - max(last[1], bx[1])
            side = min(last[2], bx[2]) - max(last[0], bx[0])
            if (share >= ROW_OVERLAP * min(last[3] - last[1], bx[3] - bx[1]) and bx[0] + bx[2] > last[0] + last[2]
                    and side <= ROW_SIDE * min(last[2] - last[0], bx[2] - bx[0])):
                if not prev.get("row"):
                    prev["row"] = [prev["b"]]
                prev["row"].append(it["b"])
                continue
        out.append(it)
    for it in out:
        if it.get("row"):
            cs = [m["cutout"] for m in it["row"]]
            bs = [tuple(float(v) for v in c["bbox"].split(",")) for c in cs]
            span = max(b[2] for b in bs) - min(b[0] for b in bs)
            it["row_max"] = max(math.ceil(span * cutouts.MAX_SCALE),
                                sum(c.get("max") or 0 for c in cs) + ROW_GAP * (len(cs) - 1))
    s["plan"] = out


def _item_blocks(it: dict) -> list[dict]:
    """The blocks a plan item shows (a gallery's, a row's, its block; a row of cards', theirs)."""
    if it.get("cards"):
        return [b for c in it["cards"] for x in c["items"] for b in _item_blocks(x)]
    blocks = it.get("gallery") or it.get("row") or ([it["b"]] if it.get("b") else [])
    return list(blocks) + list(it.get("group") or []) + list(it.get("scan") or [])


CARD_SHRINK = 0.8         # a cut a row of cards would show at less than this share of its size in the page's column


def _cards_shrink_cuts(items: list, row_w: float) -> bool:
    """Would laying these plan items out as a row of cards (together `row_w` points wide, printed)
    show a cut in them smaller than CARD_SHRINK of its size in the page's column? A card is its
    printed share of the row, so a cut in it is its width's share of the row; in the column it is
    its share of the page it is printed on. Two pages' columns side by side (a spread's) would
    halve every tile and table in them: such a row is read down the column instead."""
    if not row_w:
        return False
    for it in items:
        for b in _item_blocks(it):
            cut = b.get("cutout") or {}
            if cut.get("w") and cut.get("share") and cut["w"] / row_w < CARD_SHRINK * cut["share"] / 100:
                return True
    return False


def plan_cards(s: dict) -> None:
    """The section's reading plan with each row of cards (card_groups) as one item, `cards`: a card
    each, its plan items inside it (a heading card's in the order printed, top down), as wide as
    printed (`w`). An item between them that belongs to no card goes with the card before it; the
    page's marker of the first card stands before the row. A row whose cards don't all show in the
    plan (one cut into another) stays as it was."""
    plan = s.get("plan") or []
    rows: dict[int, list] = {}
    for b in s.get("blocks") or []:
        if b.get("_card"):
            rows.setdefault(b["_card"]["row"], []).append(b)
    for rid, leads in rows.items():
        members = []
        for b in leads:
            ids = set(b["_card"].get("order") or [b["id"]])
            members.append(ids)
        where = []
        for k, it in enumerate(plan):
            ids = {x["id"] for x in _item_blocks(it)}
            hit = [c for c, m in enumerate(members) if ids & m]
            if len(hit) > 1:
                where = None
                break
            if hit:
                where.append((k, hit[0]))
        if not where or {c for _k, c in where} != set(range(len(leads))):
            continue
        first, last = where[0][0], where[-1][0]
        if [c for _k, c in where] != sorted(c for _k, c in where) or plan[first] is not next(
                (it for it in plan if leads[0]["id"] in {x["id"] for x in _item_blocks(it)}), None):
            continue
        cards = [{"w": b["_card"]["w"], "figure": bool(b["_card"].get("figure")), "items": []} for b in leads]
        if _cards_shrink_cuts(plan[first:last + 1], sum(c["w"] for c in cards)):
            continue
        at = dict(where)
        c = 0
        for k in range(first, last + 1):
            c = at.get(k, c)
            cards[c]["items"].append(plan[k])
        out = []
        lead = plan[first]
        if lead.get("marker"):
            out.append({"b": None, "marker": lead["marker"], "anchor": lead.get("anchor"), "title": lead.get("title") or [],
                        "page": lead.get("page")})
            cards[0]["items"][0] = {**lead, "marker": None, "anchor": False}
        for card, b in zip(cards, leads):
            order = {i: k for k, i in enumerate(b["_card"].get("order") or [])}
            if order:
                card["items"].sort(key=lambda it: min((order.get(x["id"], len(order)) for x in _item_blocks(it)), default=len(order)))
        out.append({"b": None, "marker": None, "anchor": False, "title": [], "page": lead.get("page"), "cards": cards})
        plan[first:last + 1] = out
    s["plan"] = plan


def release_taken(doc: dict) -> list[str]:
    """Blocks taken into a unit whose cut wasn't made (an empty shell, nothing to cut) go back in
    their places and show as themselves: what a cut would have shown is never lost. Returns their
    ids."""
    cut = {b["id"] for s in doc.get("sections") or [] for b in s.get("blocks") or [] if b.get("cutout")}
    back: list[str] = []
    for s in doc.get("sections") or []:
        taken = s.pop("_taken", [])
        out = [b for b in taken if b.get("taken_into") not in cut]
        for k, b in sorted(enumerate(out), key=lambda kb: (kb[1]["_at"], kb[0]), reverse=True):
            s["blocks"].insert(min(b.pop("_at"), len(s["blocks"])), b)
            b.pop("taken_into", None)
            back.append(b["id"])
        if out and s.get("plan") is not None:
            _replan(s, {b["id"] for b in out})
    return back


def _same_gallery(it: dict, b: dict) -> bool:
    """Picture block `b` joins plan item `it` as one gallery (as _plan groups consecutive pictures)."""
    a = it.get("b")
    return bool(a and b.get("_collage") and b["type"] == "image" and a["type"] == "image" and not it.get("marker")
                and it.get("page") == _page_of(b) and b.get("image_kind") in GALLERY_KINDS
                and a.get("image_kind") == b.get("image_kind") and not b.get("caption") and not a.get("caption"))


def _replan(s: dict, back: set[str]) -> None:
    """Put blocks that came back into the section's reading plan, each right after the plan item
    of the block before it (the page's marker when it is the first of its page)."""
    plan = s["plan"]
    blocks = s["blocks"]
    for k, b in enumerate(blocks):
        if b["id"] not in back:
            continue
        at = 0
        for j in range(k - 1, -1, -1):
            prev = blocks[j]
            hit = next((i for i, it in enumerate(plan) if it.get("b") is prev or any(g is prev for g in it.get("gallery") or [])), None)
            if hit is not None:
                at = hit + 1
                break
        else:
            n = _page_of(b)
            at = next((i + 1 for i, it in enumerate(plan) if it.get("marker") == n), 0)
        prev = plan[at - 1] if at else None
        if prev and _same_gallery(prev, b):
            # (a picture back after its panel's cut wasn't made rejoins the row of pictures it came from)
            prev.setdefault("gallery", [prev["b"]]).append(b)
            continue
        plan.insert(at, {"b": b, "marker": None, "anchor": False, "title": [], "page": _page_of(b)})


def render_report_v2(doc: dict, *, theme: dict, disclaimer: str | None = None, logo_src: str | None = None,
                     images: dict[str, bytes] | None = None, pdf_bytes: bytes | None = None, pieces=None,
                     text_as_path: bool = True, locked: dict | None = None, exports: bool = True) -> dict[str, bytes]:
    """All files for one v2 report version, keyed by path relative to the site root (as
    site.render_report). `images`: the PDF's own picture files, by the keys the image and piece
    records name. With `pdf_bytes` and `pieces` (app/v2/pieces.py's pages, or the labelled pages
    carrying them), charts, diagrams and picture tables are shown as the PDF prints them: cut from
    their own page with their own title, callouts and notes (cutouts): their lettering the PDF's own
    outlines under a transparent text layer of their words (`text_as_path=False`: their words as
    text in a fallback font instead). Without them (a document with no PDF at hand) charts are drawn
    from their data (charts_svg) and diagrams set as steps or boxes."""
    units: dict = {}
    pp: dict = {}
    # the workspace's uploaded logo heads the pages; without one, the logo the PDF itself carries
    own_logo = None if logo_src else pdf_logo(doc, pieces)
    if pdf_bytes and pieces:
        doc = copy.deepcopy(doc)
        pp = cutouts.page_pieces(pieces)
        composed_pictures(doc, pp, pdf_bytes, images)
        page_looks(doc, pp)
        units = plan_units(doc, pp, images)
        drop_grounds(doc, pp)
        unseen_pictures(doc, pp, pdf_bytes, units)
        place_icons(doc, pp)
        faded_blocks(doc, pp, pdf_bytes, units)
        place_captions(doc, pp, units)
        card_groups(doc, pp, units, pdf_bytes)
    doc = normalise(doc)
    cut_files = make_cuts(doc, units, pdf_bytes, text_as_path=text_as_path) if units else {}
    for s_ in doc["sections"]:
        # (a row of pictures set apart from its boxes shows only as its cut)
        s_["blocks"] = [b for b in s_["blocks"] if not (b.get("_row_of") and not b.get("cutout"))]
    release_taken(doc)
    if pdf_bytes and pp:
        inline_marks(doc, pp, units, pdf_bytes)
    for s_ in doc["sections"]:
        _chart_groups(s_)
        _rows(s_)
        plan_cards(s_)
    if pp:
        images = dict(images or {})
        set_aside_files(doc, pdf_bytes, images)
        join_pictures(doc, pp, pdf_bytes, images)
        frame_pictures(doc, pp, images)
    if pdf_bytes:
        # a chart not cut from its page shows as its own pieces (its title, its picture, its words and
        # its values), never redrawn
        for s_ in doc["sections"]:
            for b in s_["blocks"]:
                if b["type"] == "chart" and not b.get("cutout") and not b.get("cut_empty"):
                    b["plain_chart"] = True
    m = doc["metadata"]
    m["period"] = m.get("period") or "fy"          # (a report not tied to a quarter or half: the year's)
    if not m.get("period_label"):
        # (the report's period as the site names it elsewhere: "Q2 FY27", "FY2026")
        fy = m.get("fiscal_year_label") or f"FY{m['fiscal_year']}"
        m["period_label"] = fy if m.get("period") in (None, "fy") else f"{m['period'].upper()} {fy}"
    crawl_v2.fill_alt(doc)          # every picture's alt text, from its page's own words
    base = report_base_path(m)
    figures = doc["figures"]
    sections = doc["sections"]
    # named by what the PDF prints (docmeta): its own printed title
    named = docmeta.name(m)
    title = f"{named} · {m['company']}" if named else m["company"]
    href = lambda rel: f"{ORIGIN_PLACEHOLDER}{base}{rel}"  # noqa: E731
    front = front_section(doc)
    used: set[str] = set()          # each web page's description is its own sections' words, none repeated
    css = Markup(page_css(theme) + WEB_CSS + "}" + chart_vars(theme) + V2_CSS + (LOCKED_CSS if locked else ""))
    inline = {p for s in sections for p in s["inline_pages"]}
    for s in sections:
        for b in s["blocks"]:
            if b.get("cutout") and b["cutout"]["svg"]:
                b["cutout"]["svg"] = Markup(b["cutout"]["svg"].replace("{base}", href("")))
    logo_file = logo_picture(own_logo, images, pdf_bytes, theme) if own_logo else None
    if logo_file:
        logo_src = href(logo_file[0])
    # the hero's title: the cover's own, unless the document's printed title is another line (a
    # cover headed by the company's logo name: docmeta.doc_title); else the first heading the page
    # shows, when it is that printed title (it is then shown once, as the page's h1)
    front_in_hero = bool(front) and (docmeta.legacy(m) or docmeta.is_title(m, front["heading_plain"]))
    cover_title = front["heading"] if front_in_hero else None
    in_hero = None
    hero_anchor = None
    if not front_in_hero and not docmeta.legacy(m):
        in_hero = title_heading(doc, front, home=bool(chapters(doc, front["id"] if front else None)))
        if in_hero:
            cover_title = in_hero[0]
            # (the page the title is printed on starts at the title: its anchor moves into the hero,
            # before the h1, and the section's page marker stays, without it)
            hm = in_hero[2].get("head_marker")
            if hm and hm.get("anchor"):
                hero_anchor = hm["page"]
                in_hero[2]["head_marker"] = {**hm, "anchor": False}
    common = dict(
        m=m, figures=figures, sections=sections, theme=theme, css=css, company=m["company"],
        report_type_label=REPORT_TYPE_TITLE[m["report_type"]], origin=ORIGIN_PLACEHOLDER, base_path=href(""),
        # (named by the PDF's own printed title and the period it prints: docmeta)
        hero_period=docmeta.period_shown(m) if docmeta.legacy(m) else docmeta.period_extra(m),
        hero_kind=docmeta.kind_shown(m, REPORT_TYPE_TITLE), hero_title=None if docmeta.legacy(m) else m.get("title"),
        pdf_href=href("source.pdf"), disclaimer_html=Markup(disclaimer_html(disclaimer)), logo_src=logo_src,
        powered_by=powered_by_html(theme), fonts_href=theming.google_fonts_href(theme),
        downloads=None if not exports else [{"href": href("report.md"), "title": "Markdown"}, {"href": href("figures.json"), "title": "Figures (JSON)"},
                   {"href": href("figures.csv"), "title": "Figures (CSV)"}],
        alternates=None if not exports else [{"type": "text/markdown", "href": href("report.md"), "title": "Markdown version"},
                    {"type": "application/json", "href": href("figures.json"), "title": "Figures as JSON"},
                    {"type": "text/csv", "href": href("figures.csv"), "title": "Figures as CSV"}],
        front=front, cover_title=cover_title, inline_anchors=inline,
        # (the section whose own heading the hero shows: not shown again in it; a cover's heading
        # the hero doesn't show, the company's logo name over its title, is shown in its section)
        hero_heading_of=front["id"] if front_in_hero else in_hero[1] if in_hero else None, hero_anchor=hero_anchor,
        sections_by_id={s["id"]: s for s in sections},
        # a free-trial build: the PDF's pages from locked.from_page on are shown blurred (app.trial)
        locked=locked, upgrade_href=upgrade_href() if locked else None,
    )
    # a picture of one flat colour alone (a box or band whose words are elsewhere) isn't shown
    if images:
        for s_ in doc["sections"]:
            for b in s_["blocks"]:
                if b["type"] == "image" and not b.get("cutout"):
                    b["files"] = [im for im in b["files"]
                                  if not plain_picture(images.get(im["key"]) or images.get(im["file"]) or b"\x00")
                                  and not (pp and band_under_words(b, im, pp, images.get(im["key"]) or images.get(im["file"]) or b""))]
                    b["hide"] = not b["files"] and not b["caption"] and not b["overlay"]
    # light pictures on see-through grounds get the dark ground they were drawn for
    light = {path for key, path in picture_files(doc, candidates=False) if images and light_picture(images.get(key) or images.get(path) or b"")}
    _mark_light(doc, light)
    tmpl = site._ENV.get_template("web_v2.html")
    files: dict[str, bytes] = {}
    chs = chapters(doc, front["id"] if front else None)
    if chs:
        nav = [{"slug": c["slug"], "title": c["title"], "href": href(c["slug"] + "/")} for c in chs]
        home_secs = [front] if front else []
        desc = crawl_v2.describe(home_secs, doc, used, more=[n["title"] for n in nav])
        files[base.lstrip("/") + "index.html"] = tmpl.render(
            **common, mode="home", nav=nav, current=None, start_href=nav[0]["href"], prev=None, next=None,
            page_title=title, canonical_path=base, description=desc,
            jsonld=Markup(crawl_v2.jsonld(doc, base, href(""), title, desc, home_secs))).encode()
        by_id = common["sections_by_id"]
        for i, c in enumerate(chs):
            sdesc = crawl_v2.describe([by_id[x] for x in c["section_ids"]], doc, used)
            ptitle = f"{c['title']} · {title}"
            url = href(c["slug"] + "/")
            files[base.lstrip("/") + c["slug"] + "/index.html"] = tmpl.render(
                **common, mode="section", nav=nav, current=c, start_href=None,
                prev=(nav[i - 1] if i > 0 else None), next=(nav[i + 1] if i + 1 < len(chs) else None),
                page_title=ptitle, canonical_path=base + c["slug"] + "/", description=sdesc,
                jsonld=Markup(crawl_v2.jsonld(doc, base, url, ptitle, sdesc, [by_id[x] for x in c["section_ids"]]))).encode()
    else:
        first = next((s for s in sections if s is not front), None)
        desc = crawl_v2.describe(sections, doc, used)
        files[base.lstrip("/") + "index.html"] = tmpl.render(
            **common, mode="full", nav=None, current=None, start_href=f"#{first['slug']}" if first else None,
            prev=None, next=None, page_title=title, canonical_path=base, description=desc,
            jsonld=Markup(crawl_v2.jsonld(doc, base, href(""), title, desc, sections))).encode()
    for k in [k for k in files if k.endswith(".html")]:
        files[k] = site._with_emphasis_css(files[k], theme)
    if exports:            # the Markdown, JSON and CSV copies: a Pro plan feature (app.plans)
        files[base.lstrip("/") + "report.md"] = render_markdown_v2(doc, base).encode()
        js, cs = figures_v2(doc, base)
        files[base.lstrip("/") + "figures.json"] = js.encode()
        files[base.lstrip("/") + "figures.csv"] = cs.encode()
        for s in sections:
            for b in s["blocks"]:
                if b["type"] in ("chart", "table"):
                    files[base.lstrip("/") + f"data/{b['id']}.csv"] = block_csv(b, figures).encode()
    # the PDF's own picture files the pages show (and those the cuts point at)
    for path, data in cut_files.items():
        files[base.lstrip("/") + path] = data
    for key, path in picture_files(doc, candidates=False):
        if images and key in images:
            files[base.lstrip("/") + path] = images[key]
        elif images and path in images:
            files[base.lstrip("/") + path] = images[path]
    if logo_file and logo_file[1] is not None:
        files[base.lstrip("/") + logo_file[0]] = logo_file[1]
    return crawl_v2.finish(files, base)     # every Dataset's address is an element of its page


def logo_picture(logo: dict, images: dict | None, pdf_bytes: bytes | None, theme: dict) -> tuple[str, bytes | None] | None:
    """(the bundle path of the PDF's own logo, its file) for the site header, or None (the header
    shows the company's name): a picture of one flat colour is no logo, nor is a light picture on a
    light header (it would not be seen). Its file comes from the pictures at hand, else from the PDF;
    with no pictures at hand at all (a design preview, which links the stored page's pictures), the
    path alone."""
    path = bundle_path(logo["key"])
    data = (images or {}).get(logo["key"]) or (images or {}).get(path)
    if data is None and pdf_bytes and logo.get("xref"):
        import pymupdf
        from app.v2 import pieces as v2pieces
        try:
            with pymupdf.open(stream=pdf_bytes, filetype="pdf") as src:
                got = v2pieces._image_file(src, int(logo["xref"]))
        except Exception:  # noqa: BLE001 - a picture not read: the name shows instead
            got = None
        data = got[0] if got else None
    if data is None:
        return (path, None) if images is None else None
    if plain_picture(data) or (light_picture(data) and _light_header(theme)):
        return None
    return path, data


def _light_header(theme: dict) -> bool:
    """Whether the site header is drawn on a light ground (its style's background colour)."""
    c = theme.get("colors") or {}
    style = (theme.get("header") or {}).get("style")
    bg = c.get("primary") if style == "solid" else c.get("background") if style == "minimal" else c.get("header_bg")
    try:
        return theming.luminance(str(bg or "#FFFFFF")) > 0.5
    except (ValueError, IndexError):
        return True     # a colour that can't be read: take the header as light


def _mark_light(x, light: set[str]) -> None:
    if isinstance(x, dict):
        if "file" in x and "key" in x:
            x["light"] = x["file"] in light
        for v in x.values():
            _mark_light(v, light)
    elif isinstance(x, list):
        for v in x:
            _mark_light(v, light)


def picture_files(doc: dict, candidates: bool = True) -> list[tuple[str, str]]:
    """(the document's key for a picture file, its path in the bundle) for every picture shown.
    With `candidates` (before the cuts are made: the files to fetch), also the pictures of charts,
    diagrams and tables, any of which may be cut as that picture itself (a diagram that is one
    picture and nothing else); after the cuts, only those a page shows."""
    out: dict[str, str] = {}

    def walk(x):
        if isinstance(x, dict):
            if "file" in x and "key" in x and x["file"]:
                out.setdefault(str(x["key"]), x["file"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for s in doc["sections"]:
        for b in s["blocks"]:
            walk(b)
            if b["type"] == "chart" and b.get("image") and b.get("image_key"):
                out.setdefault(str(b["image_key"]), b["image"])
            if (b.get("cutout") or {}).get("key"):
                out.setdefault(str(b["cutout"]["key"]), b["cutout"]["file"])
            if candidates and b["type"] in ("chart", "diagram", "table"):
                for im in b.get("images") or []:
                    k = im.get("file") if isinstance(im, dict) else im
                    if k and str(k) not in _RUNNING.get():
                        out.setdefault(str(k), bundle_path(k))
    return sorted(out.items())


def section_pages(files: dict[str, bytes], base: str) -> list[str]:
    """The report's web pages other than its home page, as the sitemap lists them (reports.py
    reads them from the bundle the same way)."""
    prefix = base.lstrip("/")
    return sorted("/" + rel[: -len("index.html")] for rel in files
                  if rel.startswith(prefix) and rel.endswith("/index.html") and rel != prefix + "index.html")

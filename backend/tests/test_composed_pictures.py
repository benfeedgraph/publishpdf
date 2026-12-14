"""A picture the PDF prints as a composition — a see-through cut-out laid on a coloured shape that
shows through it, with other photos printed over it (ITC's cover: its product collage cut out in
the company's mark, on its navy, under photos and arrows) — is cut from the page as printed. Its
bare file alone would change the look; an ordinary photo still shows as its own file."""

from __future__ import annotations

import io
import random

import pymupdf
from PIL import Image

from app.render import cutouts, site_v2
from app.v2 import pieces as v2p


def _png(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _busy(size, alpha_from=None) -> Image.Image:
    """A photo-like picture of many coloured squares; see-through right of `alpha_from` (a share)."""
    rnd = random.Random(7)
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    for y in range(0, size[1], 20):
        for x in range(0, size[0], 20):
            if alpha_from is None or x < alpha_from * size[0]:
                im.paste((rnd.randrange(256), rnd.randrange(256), rnd.randrange(256), 255), (x, y, x + 20, y + 20))
    return im


def _page(*, navy_under: bool, photo_over: bool, cut_out: bool) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    box = pymupdf.Rect(80, 80, 520, 500)
    if navy_under:
        page.draw_rect(box + (10, 10, -10, -10), color=None, fill=(0.0, 0.18, 0.43))
    page.insert_image(box, stream=_png(_busy((440, 420), 0.5 if cut_out else None)))
    if photo_over:
        page.insert_image(pymupdf.Rect(330, 300, 500, 480), stream=_png(_busy((170, 180)).convert("RGB")))
    return doc.tobytes()


def _build(pdf: bytes, kind: str = "photo"):
    src = pymupdf.open(stream=pdf, filetype="pdf")
    pg = v2p.page_pieces(src[0], {})
    images = {}
    for im in pg["images"]:
        im["file"] = im["name"]
        images[im["name"]] = v2p._image_file(src, im["xref"])[0]
    pp = cutouts.page_pieces({1: pg})
    big = max((p for p in pp[1] if p.kind == "image"), key=lambda p: cutouts._area(p.bbox))
    doc = {"sections": [{"id": "s1", "blocks": [{"id": "b1", "type": "image", "image_kind": kind,
                                                 "source": {"page": 1}, "ids": [big.id]}]}]}
    return src, pp, images, doc, big


def test_a_cut_out_on_a_coloured_shape_under_a_photo_is_cut_as_printed():
    pdf = _page(navy_under=True, photo_over=True, cut_out=True)
    src, pp, images, doc, big = _build(pdf)
    assert site_v2.composed_pictures(doc, pp, pdf, images) == ["b1"]
    assert doc["sections"][0]["blocks"][0]["printed_look"]
    u = site_v2._unit(1, [big], pp[1], None, {}, set(), set())
    c = cutouts.cut(src, 1, u["own"], u["others"], uid="b1-cut", title="Cover", desc="", page=u.get("pieces"),
                    content=u.get("content"), hidden=u.get("hidden"), used=set(), whole=True)
    assert c is not None and c.kind == "svg"            # never handed back as the bare file
    assert "#002e6e" in c.svg.lower()                   # the navy the cut-out shows through to
    # (without `whole`, the one picture of the block is its file, as before)
    plain = cutouts.cut(src, 1, u["own"], u["others"], uid="b1-cut", title="Cover", desc="", page=u.get("pieces"),
                        content=u.get("content"), hidden=u.get("hidden"), used=set())
    assert plain is not None and plain.kind == "picture"


def test_an_opaque_photo_shows_as_its_file():
    pdf = _page(navy_under=True, photo_over=True, cut_out=False)
    _, pp, images, doc, _ = _build(pdf)
    assert site_v2.composed_pictures(doc, pp, pdf, images) == []


def test_a_cut_out_printed_on_white_alone_shows_as_its_file():
    pdf = _page(navy_under=False, photo_over=False, cut_out=True)
    _, pp, images, doc, _ = _build(pdf)
    assert site_v2.composed_pictures(doc, pp, pdf, images) == []


def test_a_logo_is_never_cut_for_this():
    pdf = _page(navy_under=True, photo_over=True, cut_out=True)
    _, pp, images, doc, _ = _build(pdf, kind="logo")
    assert site_v2.composed_pictures(doc, pp, pdf, images) == []


def test_without_the_pdf_nothing_changes():
    pdf = _page(navy_under=True, photo_over=True, cut_out=True)
    _, pp, images, doc, _ = _build(pdf)
    assert site_v2.composed_pictures(doc, pp, None, images) == []

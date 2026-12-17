"""A portrait cover with no text layer — its title drawn as shapes, its photos clipped into the
company's mark (ITC's Report and Accounts cover) — is read from its picture. Its web page shows it
as printed: one cut of the page, the clipping and the drawn title kept, the words read from the
picture as that cut's text layer (for screen readers and crawlers, never shown a second time).
Before, its photo files were set side by side where they sit: the mark fell apart into loose
rectangles and the drawn title was gone. A CMYK photo in a cut is shown in the colours the page
prints it in, not near-black as a browser reads the PDF's CMYK JPEG."""

from __future__ import annotations

import io
import json
import re

import pymupdf
from PIL import Image, ImageChops

from app.render import cutouts, site_v2
from app.render.theme import DEFAULT_THEME
from app.v2 import build as v2build
from app.v2 import label as lb

PROVIDER = lb.Provider("gmi", "test-model", "secret-key", "https://example.invalid/v1", 2)
NAVY = (0.0, 0.18, 0.43)
READ = [["heading", "Enduring Value"], ["paragraph", "Nation First"], ["paragraph", "Report and Accounts 2026"]]
META = {"company_name": "Acme", "report_type": "annual_report", "fiscal_year": "2026", "period": "fy",
        "currency": "INR", "reporting_unit": "crore", "version": 1, "filename": "cover.pdf"}


def _jpeg(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=95)
    return buf.getvalue()


def _photo(colour, size=(200, 160)) -> Image.Image:
    im = Image.new("RGB", size, colour)
    for x in range(0, size[0], 40):                       # (a photo, not a flat fill: never "plain")
        im.paste(tuple(max(0, c - 60) for c in colour), (x, 0, x + 20, size[1]))
    return im


def _cover_pdf() -> bytes:
    """Page 1, A4 portrait, no text: three photos (one a CMYK JPEG) clipped into a triangle, a navy
    band and drawn "letters" under it. Page 2: a page of real text."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(pymupdf.Rect(80, 90, 300, 400), stream=_jpeg(_photo((40, 150, 60))))
    red = page.insert_image(pymupdf.Rect(300, 90, 520, 400), stream=_jpeg(_photo((200, 40, 40))))
    # (the red photo as a print shop leaves it: an Adobe CMYK JPEG, its inks stored inverted, its
    # colour space DeviceCMYK)
    doc.update_stream(red, _jpeg(ImageChops.invert(_photo((200, 40, 40)).convert("CMYK"))), compress=False)
    for k, v in (("ColorSpace", "/DeviceCMYK"), ("Filter", "/DCTDecode"), ("DecodeParms", "null"), ("SMask", "null")):
        doc.xref_set_key(red, k, v)
    page.insert_image(pymupdf.Rect(120, 400, 480, 540), stream=_jpeg(_photo((40, 90, 200))))
    # the photos clipped into the mark: a triangle (PDF coordinates, from the page's foot)
    xrefs = page.get_contents()
    body = b"".join(doc.xref_stream(x) for x in xrefs)
    doc.update_stream(xrefs[0], b"q 297 752 m 520 302 l 75 302 l h W n\n" + body + b"\nQ\n")
    for x in xrefs[1:]:
        doc.update_stream(x, b" ")
    # the title, drawn as shapes: a rule and block "letters"
    page.draw_rect(pymupdf.Rect(75, 600, 520, 604), color=None, fill=NAVY)
    for k in range(8):
        page.draw_rect(pymupdf.Rect(80 + 55 * k, 560, 120 + 55 * k, 596), color=None, fill=NAVY)
    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((60, 100), "Contents", fontsize=24)
    p2.insert_text((60, 140), "Our year at a glance and the reports that follow.", fontsize=11)
    return doc.tobytes()


def _resp(answer: dict) -> dict:
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 10}}


def _fake(parts, schema, *, provider):
    """The model: the cover read from its picture; a text page labelled line by line."""
    text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict))
    props = schema.get("properties") or {}
    if "page_title" in props and "from its picture" in text[:200]:
        return _resp({"page_title": "Enduring Value", "page_role": "cover",
                      "blocks": [{"type": t, "text": x, **({"level": 1} if t == "heading" else {})} for t, x in READ]})
    if "page_title" in props:
        ids = re.findall(r"^(p\d+-t\d+) \|", text, re.M)
        blocks = [{"type": "heading", "level": 1, "ids": ids[:1]}] + [{"type": "paragraph", "ids": [i]} for i in ids[1:]]
        return _resp({"page_title": "Contents", "title_ids": ids[:1], "page_role": "contents",
                      "continues_previous": False, "blocks": blocks})
    if "title_ids" in props:
        return _resp({"title_ids": [], "continues_previous": False})
    if "choice" in props:
        return _resp({"reason": "", "choice": "A"})
    if "value" in props:
        return _resp({"value": ""})
    return _resp({k: [] for k in props})


def _build():
    pdf = _cover_pdf()
    images: dict[str, bytes] = {}
    schema, artifact = v2build.extract_v2(pdf, META, provider=PROVIDER, fallback=None, cache_dir=None, call=_fake,
                                          put_image=lambda name, data: images.__setitem__(name, data))
    pics = {k: images[k.rsplit("/", 1)[-1]] for k in v2build.picture_keys(schema) if k.rsplit("/", 1)[-1] in images}
    files, _ = v2build.render_v2(schema, theme=dict(DEFAULT_THEME), disclaimer=None, logo_src=None, images=pics,
                                 pdf_bytes=pdf, pieces=v2build.stored_pieces(artifact))
    html = "".join(v.decode() for k, v in files.items() if k.endswith(".html"))
    return pdf, schema, files, html


def _page_one(html: str) -> str:
    """The web page's part showing PDF page 1: from its anchor to page 2's."""
    a = html.index('id="p1"')
    return html[a:html.index('id="p2"', a)]


def test_the_cover_is_read_from_its_picture():
    _, schema, _, _ = _build()
    assert schema["pages"][0].get("read_from_picture")


def test_the_cover_shows_as_printed_one_cut_with_its_clipping_and_drawn_title():
    _, _, _, html = _build()
    one = _page_one(html)
    cut = re.search(r'<figure class="v2-unit v2-unit-image"[^>]*data-page="1"[^>]*>(.*?)</figure>', one, re.S)
    assert cut, one[:600]
    svg = cut.group(1)
    assert "clipPath" in svg or "clip-path" in svg           # the photos stay clipped into the mark
    assert svg.lower().count("#002e6e") >= 2                 # the drawn letters and rule, in navy
    # (never the photo files set side by side where they sit)
    assert "v2-img-group" not in one and 'class="v2-img ' not in one


def test_the_words_read_from_the_picture_are_the_cuts_text_layer_not_shown_twice():
    _, _, _, html = _build()
    one = _page_one(html)
    layer = re.search(r'<div class="sr-only v2-scan-text">(.*?)</div>', one, re.S)
    words = re.sub(r"<[^>]+>", "", layer.group(1)) if layer else ""
    assert "Nation First" in words and "Report and Accounts 2026" in words
    shown = re.sub(r'<div class="sr-only v2-scan-text">.*?</div>', "", one, flags=re.S)
    shown = re.sub(r"<svg.*?</svg>", "", shown, flags=re.S)
    assert "Nation First" not in shown


def test_a_cmyk_photo_in_the_cut_shows_in_the_colours_the_page_prints():
    pdf, _, files, _ = _build()
    jpegs = {k: Image.open(io.BytesIO(v)) for k, v in files.items() if "/cuts/" in "/" + k and k.endswith(".jpg")}
    assert jpegs and all(im.mode != "CMYK" for im in jpegs.values())
    # the red photo, as the page prints it, and as the cut's file shows it in a browser
    page = pymupdf.open(stream=pdf, filetype="pdf")[0]
    pix = page.get_pixmap(clip=pymupdf.Rect(310, 220, 360, 300))   # (the red photo, inside the mark's clip)
    printed = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).resize((1, 1)).getpixel((0, 0))
    def mean(im):
        return im.convert("RGB").resize((1, 1)).getpixel((0, 0))
    reddest = max(jpegs.values(), key=lambda im: mean(im)[0] - mean(im)[2])
    got = mean(reddest)
    assert got[0] > 120 and got[0] > got[2] + 60, got
    assert all(abs(a - b) <= 40 for a, b in zip(got, printed)), (got, printed)


def test_rgb_pictures_leaves_rgb_alone_and_turns_cmyk_into_rgb():
    pdf = _cover_pdf()
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    before = {i[0]: i[5] for i in doc[0].get_images(full=True)}
    assert "DeviceCMYK" in before.values()
    cutouts._rgb_pictures(doc)
    after = {i[0]: i[5] for i in doc[0].get_images(full=True)}
    assert "DeviceCMYK" not in after.values()
    assert all(after[x] == "DeviceRGB" for x, cs in before.items() if cs == "DeviceCMYK")
    assert all(after[x] == cs for x, cs in before.items() if cs != "DeviceCMYK")     # (the others as they were)


def test_a_page_that_is_one_scanned_picture_is_left_to_the_scan_plan():
    """A page read from its picture that is one page-sized picture (a scan) keeps its usual path."""
    pg = {"page": 1, "width": 600, "height": 800, "read_from_picture": "no text layer"}
    scan = cutouts.Piece("p1-i1", "image", (0, 0, 600, 800), {"file": "x1.png", "xref": 5})
    doc = {"pages": [pg], "sections": [{"blocks": [{"id": "b1", "type": "image", "source": {"page": 1},
                                                     "ids": ["p1-i1"]}]}]}
    assert site_v2.page_looks(doc, {1: [scan]}) == []
    assert "page_look" not in doc["sections"][0]["blocks"][0]

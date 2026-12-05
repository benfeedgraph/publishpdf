"""An image holding more than the words set on it — a photo with its caption set on its foot, a row
of logos under a heading set on its top — stays a picture even where the document's photos can't be
told from its plain boxes; a text box drawn as an image (its words on a plain shape) is still the
page's text and no picture."""
import random

import pymupdf

from app.render.elements import page_elements

W, H = 595.0, 842.0
PASSAGE = ["ITC Gardenia is now a certified hotel that saves", "water across the whole of its city campus"]


def _noise(w=60, h=40, seed=3):
    rnd = random.Random(seed)
    p = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), 0)
    for y in range(h):
        for x in range(w):
            p.set_pixel(x, y, (rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)))
    return p


def _plain(w=60, h=40):
    p = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), 0)
    p.set_rect(p.irect, (200, 220, 240))
    return p


def _page(pix, lines_top):
    doc = pymupdf.open()
    page = doc.new_page(width=W, height=H)
    page.insert_text((60, 60), "A page heading", fontsize=20)
    page.insert_image(pymupdf.Rect(100, 200, 400, 400), pixmap=pix)
    for k, line in enumerate(PASSAGE):
        page.insert_text((110, lines_top + 12 * k), line, fontsize=9)
    return doc, page


def _pictures(page):
    return [e for e in page_elements(page, {"figures": {}, "sections": []}, 1, []) if e.kind == "picture"]


def test_a_photo_with_its_caption_set_on_its_foot_stays_a_picture():
    doc, page = _page(_noise(), 375)
    pics = _pictures(page)
    assert any(p.bbox[1] <= 205 and p.bbox[3] >= 360 for p in pics)


def test_a_text_box_drawn_as_an_image_is_no_picture():
    # (the passage set over the middle of a plain box: nothing shows beside its words)
    doc, page = _page(_plain(), 300)
    assert not _pictures(page)

"""Brand logos drawn in vectors (no image) are pictures too, found anywhere on the page: a logo
beside the product shot it brands is shown with it, a row of logos and a name drawn as lettering are
shown as drawn, a mark drawn in white on the white page or the template's corner mark is not."""
import random

import pymupdf

from app.render.elements import page_elements, vector_logos

W, H = 595.0, 842.0


def _photo(seed=1, w=48, h=32):
    rnd = random.Random(seed)
    p = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), 0)
    for y in range(h):
        for x in range(w):
            p.set_pixel(x, y, (rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)))
    return p


def _mark(page, x0, y0, inks=((0.1, 0.4, 0.2), (0.6, 0.6, 0.6)), letters=4, step=9.0, size=8.0, opacity=1.0):
    """A small mark drawn as filled curved letter shapes, each letter an outline of six curves."""
    for k in range(letters):
        x = x0 + k * step
        s = page.new_shape()
        pts = [(x, y0 + size), (x + size / 2, y0), (x + size, y0 + size / 2), (x + size, y0 + size),
               (x + size, y0 + 1.5 * size), (x + size / 2, y0 + 2 * size), (x, y0 + size)]
        for a, b in zip(pts, pts[1:]):
            s.draw_bezier(a, ((2 * a[0] + b[0]) / 3, a[1]), ((a[0] + 2 * b[0]) / 3, b[1]), b)
        s.finish(fill=inks[k % len(inks)], color=None, closePath=True, fill_opacity=opacity)
        s.commit()


def _blocks(page):
    return [b for b in page.get_text("rawdict")["blocks"] if b.get("type") == 0]


def test_a_logo_drawn_in_vectors_beside_its_product_shot_is_shown_with_it():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    p.insert_image(pymupdf.Rect(150, 300, 420, 400), pixmap=_photo(), keep_proportion=False)
    _mark(p, 80, 335)                                     # the brand's logo, left of its products
    p.insert_text((160, 420), "Indulgent personal wash brand", fontname="helv", fontsize=9)
    assert vector_logos(p, _blocks(p), [(150, 300, 420, 400)])
    pics = [e for e in page_elements(p, {"figures": {}, "sections": []}, 1, []) if e.kind == "picture"]
    assert any(e.bbox[0] <= 81 and e.bbox[2] >= 419 for e in pics)    # one picture: logo and products


def test_a_mark_drawn_in_white_on_the_white_page_shows_nothing():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    p.insert_image(pymupdf.Rect(150, 300, 420, 400), pixmap=_photo(), keep_proportion=False)
    _mark(p, 80, 335, inks=((1, 1, 1),))
    assert vector_logos(p, _blocks(p), [(150, 300, 420, 400)]) == []


def test_a_mark_with_no_picture_beside_it_and_the_corner_mark_are_no_logos():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    p.insert_image(pymupdf.Rect(150, 300, 420, 400), pixmap=_photo(), keep_proportion=False)
    _mark(p, 60, 600)                                     # far from any picture, in no row
    _mark(p, 520, 20)                                     # the template's mark in the top corner
    assert vector_logos(p, _blocks(p), [(150, 300, 420, 400)]) == []


def test_a_row_of_vector_logos_is_kept_and_a_name_drawn_as_lettering_too():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    for x0 in (100, 150, 200):                             # a row of three logos, no picture near
        _mark(p, x0, 500, inks=((0.7, 0.1, 0.1), (0.2, 0.2, 0.6)))
    found = vector_logos(p, _blocks(p), [])
    assert len(found) == 3 and all(495 <= b[1] and b[3] <= 520 for b in found)
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    # "ITC  HOTELS  LIMITED": three words of one ink and height, a letter's height apart
    for x0, n in ((110, 3), (138, 6), (182, 7)):
        _mark(p, x0, 114, inks=((0.1, 0.2, 0.4),), letters=n, step=5.5, size=6.5)
    (box,) = vector_logos(p, _blocks(p), [])
    assert box[0] <= 111 and box[2] >= 221


def test_a_see_through_sheen_and_a_mark_beside_a_band_across_the_page_are_no_logos():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    p.insert_image(pymupdf.Rect(150, 300, 420, 400), pixmap=_photo(), keep_proportion=False)
    _mark(p, 80, 335, inks=((0.2, 0.2, 0.2),), opacity=0.35)        # a sheen, a third opaque
    p.insert_image(pymupdf.Rect(10, 20, 585, 90), pixmap=_photo(5), keep_proportion=False)  # a header band
    _mark(p, 60, 95)                                                  # under the band, nothing else near
    assert vector_logos(p, _blocks(p), [(150, 300, 420, 400), (10, 20, 585, 90)]) == []


def test_a_logo_beside_another_logo_of_its_size_stays_a_picture_of_its_own():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    p.insert_image(pymupdf.Rect(130, 335, 170, 351), pixmap=_photo(), keep_proportion=False)  # a logo image
    _mark(p, 80, 335)                                                 # the vector logo beside it, alike in size
    pics = [e.bbox for e in page_elements(p, {"figures": {}, "sections": []}, 1, []) if e.kind == "picture"]
    assert any(b[0] <= 81 and b[2] <= 116 for b in pics) and any(b[0] >= 129 for b in pics)

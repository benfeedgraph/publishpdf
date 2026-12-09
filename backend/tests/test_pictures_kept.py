"""No content picture is silently dropped: a picture the AI layout left out goes back where it
falls on the page, and the part of a page-sized photo left uncovered by a title panel laid over
it is a picture of the page (it was taken for the slide's background and the page showed its
title alone)."""
import pymupdf

from app.render import ai_layout
from app.render.elements import Element, page_elements


def _t(i, text, box, size=12.0):
    return Element(i, "text", box, text=text, html=text, size=size)


def test_a_picture_the_ai_layout_left_out_is_added_back_in_reading_order():
    title = _t("t1", "An exemplar in performance", (300, 28, 950, 58), 28)
    label = _t("l1.1", "Gross Sales Value", (550, 110, 690, 130))
    tiles = Element("p1", "picture", (38, 72, 960, 430), meta={"labels": [label]})
    banner = _t("t2", "Over 41 % of total energy from renewable sources", (360, 431, 880, 513), 24)
    els = [title, tiles, banner]
    secs = ai_layout.validate({"sections": [
        {"type": "heading", "level": 1, "ids": ["t1"]},
        {"type": "paragraph", "ids": ["t2"]},                  # the tiles picture is missing
    ]}, els)
    kinds = [(s["type"], s.get("picture") or s.get("ids")) for s in secs]
    assert kinds == [("heading", ["t1"]), ("picture", "p1"), ("paragraph", ["t2"])], kinds
    # the picture's own label is shown with it, never again as a paragraph
    assert not any("l1.1" in (s.get("ids") or []) for s in secs)


def _photo(n=64):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, n, n), False)
    for x in range(n):                                    # a photo-like texture, not a flat fill
        for y in range(n):
            pix.set_pixel(x, y, ((x * 37 + y * 11) % 256, (x * 5 + y * 23) % 256, (x * y) % 256))
    return pix


def _flat(rgb=(3, 42, 85)):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 80), False)
    pix.set_rect(pix.irect, rgb)
    return pix


def _divider(words_on_photo: bool = False, photo: bool = True) -> pymupdf.Page:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_image(page.rect, pixmap=_photo() if photo else _flat((200, 200, 210)))
    page.insert_image(pymupdf.Rect(700, -2, 963, 543), pixmap=_flat())         # the title panel
    page.insert_textbox(pymupdf.Rect(720, 220, 950, 400), "Our Sustainability Vision", fontsize=36,
                        color=(1, 1, 1))
    if words_on_photo:
        page.insert_textbox(pymupdf.Rect(60, 200, 640, 300), "Revenue grew strongly across every segment",
                            fontsize=20, color=(1, 1, 1))
    return page


def _pictures(page):
    return [e.bbox for e in page_elements(page, {"figures": {}, "sections": []}, 1, []) if e.kind == "picture"]


def test_the_photo_beside_a_title_panel_is_shown():
    pics = _pictures(_divider())
    # the photo the panel leaves uncovered is on the page (alone or with the panel round it)
    assert any(b[0] <= 5 and b[2] >= 690 and b[3] - b[1] >= 500 for b in pics), pics


def test_a_page_sized_image_with_words_set_on_it_stays_the_background():
    pics = _pictures(_divider(words_on_photo=True))
    assert not any(b[0] <= 5 and b[2] >= 690 for b in pics), pics


def test_a_plain_page_sized_fill_under_a_panel_is_no_picture():
    pics = _pictures(_divider(photo=False))
    assert not any(b[0] <= 5 and b[2] >= 690 for b in pics), pics


def test_the_extractor_keeps_the_uncovered_photo_as_a_picture_region():
    from app.extraction.pdf import read_page
    regions = read_page(_divider()).image_regions
    assert any(r[0] <= 5 and r[2] >= 690 and r[3] - r[1] >= 500 for r in regions), regions
    assert not any(r[0] <= 5 and r[2] >= 690 for r in read_page(_divider(words_on_photo=True)).image_regions)


def test_see_through_scrims_over_a_full_page_photo_do_not_crop_it():
    # a full-page photo darkened top and bottom by see-through images (for a caption): the photo
    # still shows whole through them, so nothing is cut out of it
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_image(page.rect, pixmap=_photo())
    scrim = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 10), True)
    scrim.set_rect(scrim.irect, (0, 0, 0, 90))
    page.insert_image(pymupdf.Rect(0, 0, 960, 114), pixmap=scrim)
    page.insert_image(pymupdf.Rect(0, 345, 960, 540), pixmap=scrim)
    page.insert_textbox(pymupdf.Rect(200, 470, 760, 520), "Saplings grown in the nursery", fontsize=24,
                        color=(1, 1, 0))                                  # its caption, on the scrim
    from app.extraction.pdf import read_page
    regions = read_page(page).image_regions
    assert not any(r[1] >= 100 and r[3] <= 360 and r[2] - r[0] >= 900 for r in regions), regions
    # ...and the photo is the page's picture, whole (its caption is laid over it as text)
    assert any(r[0] <= 1 and r[1] <= 1 and r[2] >= 959 and r[3] >= 539 for r in regions), regions
    assert any(b[0] <= 1 and b[1] <= 1 and b[2] >= 959 and b[3] >= 539 for b in _pictures(page))

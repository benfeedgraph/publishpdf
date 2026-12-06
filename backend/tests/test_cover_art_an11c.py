"""A cover drawn as artwork (its text layer nearly empty, so the extractor read it by OCR): words
OCR read off a picture placed on it — brand names on the packs of a collage, "ENGAGE Vivel" — are
lettering in the picture, never a line of the cover shown in the hero. Words on the paper ("REPORT
AND ACCOUNTS 2026") stay, and so do words on a picture that covers the page (a scan, a background)."""
from __future__ import annotations

import pymupdf

from app.render import site


def _pdf(image_box: tuple) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    pix.clear_with(200)
    page.insert_image(pymupdf.Rect(*image_box), pixmap=pix)
    return doc.tobytes()


def _schema(method: str) -> dict:
    return {"pages": [{"page": 1, "method": method}]}


def _para(box: tuple) -> dict:
    return {"type": "paragraph", "source": {"page": 1, "bbox": list(box)}, "runs": [{"t": "x"}]}


COLLAGE = (76, 82, 531, 511)


def test_lettering_on_a_picture_of_an_ocr_cover():
    art = site.cover_art_boxes(_pdf(COLLAGE), _schema("ocr"), 1)
    assert len(art) == 1
    assert site._on_art(_para((263.8, 470.9, 317.5, 484.1)), art)          # "ENGAGE Vivel"
    assert not site._on_art(_para((219.1, 735.8, 373.7, 744.5)), art)      # on the paper


def test_a_cover_read_from_its_text_layer_has_no_such_pictures():
    assert site.cover_art_boxes(_pdf(COLLAGE), _schema("text_layer"), 1) == []


def test_a_picture_covering_the_page_is_no_such_picture():
    assert site.cover_art_boxes(_pdf((0, 0, 595, 842)), _schema("ocr"), 1) == []


def test_without_the_pdf_nothing_is_dropped():
    assert site.cover_art_boxes(None, _schema("ocr"), 1) == []

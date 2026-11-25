"""Bold and italic from the font itself, not from its name."""

import pymupdf

from app.extraction.pdf import text_layer_words


def test_bold_and_italic_come_from_the_font_not_its_name():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 100), "Plain words", fontname="helv", fontsize=12)
    page.insert_text((50, 130), "Heavy words", fontname="hebo", fontsize=12)
    page.insert_text((50, 160), "Slanted words", fontname="heit", fontsize=12)
    words, _, _ = text_layer_words(pymupdf.open("pdf", doc.tobytes())[0])
    style = {w.text: w.style[:2] for w in words}
    assert style["Plain"] == (False, False) and style["Heavy"] == (True, False) and style["Slanted"] == (False, True)

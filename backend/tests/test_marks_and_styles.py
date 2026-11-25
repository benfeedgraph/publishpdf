"""List marks by Unicode category, bold/italic from the font (not its name), a tile's reach."""

import pymupdf

from app.extraction.pdf import lead_list_mark, list_mark, text_layer_words
from app.render import elements


def test_list_marks_are_read_by_unicode_category():
    for ch in "•‣·▪●◦■□❖➢►✓✔▶➤–―‒-":
        assert list_mark(ch), ch
    for ch in "*#…&(%a1₹|~":                      # footnote marks, an ellipsis, letters, signs
        assert not list_mark(ch), ch
    assert lead_list_mark("• Revenue grew") == 2 and lead_list_mark("▪Sharp input") == 1
    assert lead_list_mark("– Operating leverage") == 2
    assert not lead_list_mark("-12% YoY") and not lead_list_mark("–")       # a minus, a lone dash
    assert not lead_list_mark("▲ 3%") and not lead_list_mark("►12%")         # a direction mark before a value
    assert lead_list_mark("► Leveraging the spread") == 2
    assert not lead_list_mark("•Sharp", space=True) and lead_list_mark("• Sharp", space=True)


def test_bold_and_italic_come_from_the_font_not_its_name():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 100), "Plain words", fontname="helv", fontsize=12)
    page.insert_text((50, 130), "Heavy words", fontname="hebo", fontsize=12)
    page.insert_text((50, 160), "Slanted words", fontname="heit", fontsize=12)
    words, _, _ = text_layer_words(pymupdf.open("pdf", doc.tobytes())[0])
    style = {w.text: w.style[:2] for w in words}
    assert style["Plain"] == (False, False) and style["Heavy"] == (True, False) and style["Slanted"] == (False, True)


def test_a_tiles_explanation_reaches_to_the_bottom_of_its_card():
    tile, card = (25, 184, 241, 230), (25, 184, 241, 436)
    assert elements._tile_reach(tile, [(tile, "#224088"), (card, "#f2f2f2")]) == 436
    # no card: as far as the next fill below in its column, and never more than the tile's height
    assert elements._tile_reach(tile, [(tile, "#224088"), ((0, 250, 960, 300), "#002060")]) == 250
    assert elements._tile_reach(tile, [(tile, "#224088"), ((0, 0, 960, 540), "#ffffff")]) == 230 + 46

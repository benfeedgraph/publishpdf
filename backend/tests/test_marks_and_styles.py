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


def test_a_value_with_a_reference_mark_after_it_is_still_a_table_value():
    """A table value carrying a reference mark ("75309*", "12.4^", "8.6‡") is a value: the mark is
    trailing punctuation or a symbol by its Unicode category, not one of a list of marks; a
    negative value in brackets keeps its bracket."""
    from app.extraction.layout import is_numeric_cell
    for v in ("75309*", "12.4^", "8.6‡", "1,800#", "(12.4)*"):
        assert is_numeric_cell(v), v
    assert not is_numeric_cell("Total*")


def test_a_row_number_or_a_written_out_value_is_no_value_with_a_reference_mark():
    """A statement numbers its rows "1.", "2." and writes a face value "1/-": the point is part of
    how a number is written and the dash of how a value is written, so neither is a reference mark
    to strip; "1." stays a row number (a label), and the table round it keeps its label column."""
    from app.extraction.layout import is_numeric_cell
    for v in ("1.", "2.", "9.", "1/-", "10/-"):
        assert not is_numeric_cell(v), v


def test_an_em_dash_before_a_title_opens_no_list_item():
    # "— Auf einen Blick": reports set an em dash before their titles; an en dash or a bar with a
    # space after it is still a list dash
    for ch in "—⸺⸻":
        assert not list_mark(ch), ch
    assert not lead_list_mark("— Auf einen Blick") and not lead_list_mark("— Auf einen Blick", space=True)
    assert lead_list_mark("– Operating leverage") == 2 and lead_list_mark("― Robust GMV growth") == 2

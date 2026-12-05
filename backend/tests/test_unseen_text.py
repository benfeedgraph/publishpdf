"""Text that nobody sees on the page is never the page's text or one of its figures.

  - a run set in the colour of the shape it is printed on (white "25%" on a white disc), or
    painted over by a later shape, leaves the page unchanged where it is set: it is no word of
    the page (extraction.pdf.text_layer_words) and is never laid over the artwork as text
    (render.pages.page_pieces);
  - text in another colour than what it is printed on (white on a blue bar, grey on white) stays,
    and so do words a later picture or shape draws again over themselves in their own colour (a
    picture of the caption set over its text, the words' outlines): the page shows them;
  - when such runs hold most of the page's text (a search layer under a scan), the page is left
    as it is.
"""

from __future__ import annotations

import pymupdf

from app.extraction.pdf import text_layer_words, unseen_origins
from app.render import pages


def _page(doc: pymupdf.Document) -> pymupdf.Page:
    page = doc.new_page(width=600, height=400)
    page.draw_rect(pymupdf.Rect(0, 0, 600, 400), color=None, fill=(0.95, 0.95, 0.95))
    page.draw_rect(pymupdf.Rect(20, 20, 200, 60), color=None, fill=(0.1, 0.3, 0.8))     # a blue bar
    page.insert_text((30, 48), "Renewable 12%", fontsize=16, color=(1, 1, 1))              # white on blue
    page.draw_circle((300, 200), 60, color=None, fill=(1, 1, 1))                           # a white disc
    page.insert_text((280, 205), "25%", fontsize=18, color=(1, 1, 1))                      # white on white
    page.insert_text((250, 240), "Certification for Sites", fontsize=10, color=(0.35, 0.35, 0.35))
    page.insert_text((30, 330), "Water 40% target", fontsize=12, color=(0.2, 0.2, 0.2))
    page.insert_text((400, 330), "50% hidden", fontsize=12, color=(0.2, 0.2, 0.2))
    page.draw_rect(pymupdf.Rect(395, 310, 520, 340), color=None, fill=(0.6, 0.1, 0.1))     # painted over it
    page.insert_text((30, 380), "Footnote text that everybody can read", fontsize=9, color=(0, 0, 0))
    return page


def test_text_in_the_colour_it_is_printed_on_or_painted_over_is_no_word_of_the_page():
    doc = pymupdf.open()
    page = _page(doc)
    words = {w.text for w in text_layer_words(page)[0]}
    assert "25%" not in words and "50%" not in words and "hidden" not in words
    assert {"Renewable", "12%", "Certification", "Water", "40%", "Footnote"} <= words


def test_unseen_text_is_never_laid_over_the_artwork():
    doc = pymupdf.open()
    page = _page(doc)
    text = " ".join(p.text for p in pages.page_pieces(page, {"figures": {}}, 1))
    assert "hidden" not in text and "25%" not in text
    assert "Certification for Sites" in text and "Renewable" in text


def test_a_page_whose_text_is_mostly_under_its_artwork_is_left_as_it_is():
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.insert_text((30, 60), "A search layer of a scanned page", fontsize=12)
    page.insert_text((30, 90), "with its words under the picture", fontsize=12)
    page.draw_rect(pymupdf.Rect(0, 0, 600, 400), color=None, fill=(0.8, 0.8, 0.7))       # the "scan" over it
    assert unseen_origins(page) == frozenset()
    assert "search" in {w.text for w in text_layer_words(page)[0]}


def test_words_a_picture_set_over_them_shows_again_stay_the_pages_text():
    src = pymupdf.open()
    sp = src.new_page(width=300, height=40)
    sp.insert_text((10, 26), "Hand-crafted by master chocolatiers", fontsize=14, color=(0.13, 0.12, 0.12))
    png = sp.get_pixmap(matrix=pymupdf.Matrix(3, 3), alpha=False).tobytes("png")
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.insert_text((60, 106), "Hand-crafted by master chocolatiers", fontsize=14, color=(0.13, 0.12, 0.12))
    page.insert_image(pymupdf.Rect(50, 80, 350, 120), stream=png)              # the caption's picture over it
    page.insert_text((60, 200), "A line of the page's own body text", fontsize=12)
    page.insert_text((60, 230), "and a second line of body text", fontsize=12)
    page.insert_text((60, 300), "77%", fontsize=18, color=(0, 0, 0))
    page.draw_rect(pymupdf.Rect(55, 280, 120, 310), color=None, fill=(0.2, 0.5, 0.9))  # an icon over the number
    words = {w.text for w in text_layer_words(page)[0]}
    assert "chocolatiers" in words
    assert "77%" not in words


def _words(raw: dict) -> str:
    return " ".join("".join(ch["c"] for ch in sp["chars"]) for b in raw["blocks"] if b.get("type") == 0
                    for ln in b["lines"] for sp in ln["spans"])


def test_words_painted_under_an_opaque_picture_are_no_line_of_the_page():
    # one rule for both readers of the page's lines (page_pieces, render.elements.page_elements):
    # pages.read_as_drawn leaves out every run unseen_origins finds
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((60, 90), "Hidden label", fontsize=12)          # painted first...
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.clear_with(120)
    page.insert_image(pymupdf.Rect(50, 60, 250, 210), pixmap=pix)      # ...then covered by a photo
    page.insert_text((60, 120), "Shown on it", fontsize=12)            # painted on top: seen
    page.insert_text((60, 260), "Beside it", fontsize=12)
    words = _words(pages.read_as_drawn(page, page.get_text("rawdict")))
    assert "Hidden" not in words and "Shown on it" in words and "Beside it" in words
    # a picture that lets what is under it show through (all of it transparent) hides nothing
    doc2 = pymupdf.open()
    p2 = doc2.new_page(width=400, height=300)
    p2.insert_text((60, 90), "Seen through", fontsize=12)
    p2.insert_text((60, 260), "Beside it", fontsize=12)
    rgba = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), True)
    rgba.clear_with(0)
    p2.insert_image(pymupdf.Rect(50, 60, 250, 210), pixmap=rgba)
    assert "Seen through" in _words(pages.read_as_drawn(p2, p2.get_text("rawdict")))


def test_a_label_in_its_papers_colour_under_a_logo_is_hidden_though_the_logo_has_that_colour():
    # white words on the white page, then a logo on a white ground pasted over them: the logo's
    # white is its own, not the words' (they show nothing by themselves)
    src = pymupdf.open()
    lp = src.new_page(width=200, height=80)
    lp.draw_rect(pymupdf.Rect(0, 0, 200, 80), color=None, fill=(1, 1, 1))
    lp.draw_circle((100, 40), 30, color=None, fill=(0.7, 0.1, 0.3))
    logo = lp.get_pixmap(alpha=False).tobytes("png")
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.insert_text((60, 60), "A heading the reader sees", fontsize=16)
    page.insert_text((230, 205), "Women Empowerment", fontsize=14, color=(1, 1, 1))
    page.insert_image(pymupdf.Rect(200, 160, 400, 240), stream=logo)
    page.insert_text((60, 320), "Body text under the logo", fontsize=12)
    words = _words(pages.read_as_drawn(page, page.get_text("rawdict")))
    assert "Empowerment" not in words
    assert "A heading the reader sees" in words and "Body text under the logo" in words
    assert "Empowerment" not in {w.text for w in text_layer_words(page)[0]}



def _own_mode_page(mode: bytes) -> pymupdf.Page:
    """A statement's column heading "31.03.2026#" (a small "#" set right after the date, as a
    note mark) whose text objects set their own render mode inside BT … ET ("0 Tr", as many
    producers write for every object), with a later filled path whose box spans the heading but
    that paints only two thin rules beside it (a table's frame drawn as one path)."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    x = 100 + pymupdf.get_text_length("31.03.2026", fontsize=6.6)
    page.insert_text((100, 100), "31.03.2026", fontsize=6.6)
    page.insert_text((x, 97), "#", fontsize=4.4)
    page.insert_text((60, 300), "Some running text of the statement", fontsize=10)
    frame = page.new_shape()
    frame.draw_rect(pymupdf.Rect(50, 80, 51, 120))
    frame.draw_rect(pymupdf.Rect(300, 80, 301, 120))
    frame.finish(color=None, fill=(0, 0, 0))
    frame.commit()
    for xref in page.get_contents():
        data = doc.xref_stream(xref)
        if b" Tf " in data:
            doc.update_stream(xref, data.replace(b" Tf ", b" Tf " + mode + b" Tr "))
    return doc.reload_page(page)


def test_words_whose_text_objects_set_their_own_render_mode_are_judged_as_printed():
    # the copy without text must print none of it: a "0 Tr" inside the object would undo the
    # hiding, both renders would match there, and visible words would be taken for unseen
    page = _own_mode_page(b"0")
    assert unseen_origins(page) == frozenset()
    words = " ".join(w.text for w in text_layer_words(page)[0])
    assert "#" in words and "31.03.2026" in words and "statement" in words
    assert "#" in [p.text for p in pages.page_pieces(page, {"figures": {}}, 1)]


def test_hide_text_can_hide_text_whose_objects_set_their_own_render_mode():
    from app.extraction.pdf import hide_text
    stream = b"BT /F1 9 Tf 0 Tr (a) Tj ET BT /F1 9 Tf 2 Tr (b) Tj 5 Tr (c) Tj ET 10 Tr"
    assert hide_text(stream) == stream.replace(b"BT", b"BT 3 Tr")            # (the artwork's own use)
    got = hide_text(stream, own_modes=True)
    assert b" 0 Tr" not in got and b" 2 Tr" not in got and b" 5 Tr" not in got
    assert b"3 Tr (a)" in got and b"3 Tr (b)" in got and b"7 Tr (c)" in got   # (a clipping mode keeps its clip)
    assert got.endswith(b"10 Tr")                                              # (not a render mode operator)

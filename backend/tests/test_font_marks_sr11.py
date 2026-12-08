"""List marks a symbol font draws under a letter's code (the sustainability report's bullets read
"z" from the text layer) are read as list marks, decided by how the document uses the font — one
and the same letter, each opening its line, a gap before the line's first word in another font —
never by the font's name (app/extraction/pdf.py, font_marks). A lettered list, a drop cap, a font
that also sets words, and a letter with a word right before it are left as they are.

Pure-function tests: no PDF, no database."""

from __future__ import annotations

from app.extraction.pdf import LIST_BULLET, PageData, Word, font_marks


def _w(text, x0, y0, font="Body", size=9.0) -> Word:
    return Word(text, (x0, y0, x0 + max(len(text), 1) * 0.5 * size, y0 + size + 1), 1.0, size, False, font=font)


def _page(words) -> PageData:
    return PageData(1, 1191.0, 842.0, "text_layer", words, "")


def _point(x, y, mark="z", font="Dingbat", size=9.0):
    """A point: its mark, a gap, then the line's words (one column at x)."""
    return [_w(mark, x, y, font, size), _w("Create", x + 11, y), _w("multiple", x + 40, y), _w("drivers", x + 80, y)]


def test_a_font_used_only_for_one_letter_opening_lines_draws_list_marks():
    # two columns: words of the left column end far left of the right column's points
    words = _point(51, 451) + _point(51, 529) + [_w("across", 140, 601), _w("the", 169, 601)] + _point(221, 601)
    pages = [_page(words)]
    font_marks(pages)
    assert [w.text for w in pages[0].words if w.font == "Dingbat"] == [LIST_BULLET] * 3
    assert "Create" in [w.text for w in pages[0].words]


def test_a_lettered_list_a_drop_cap_and_a_word_font_are_left_alone():
    lettered = _point(51, 100, "A") + _point(51, 130, "B")
    pages = [_page(lettered)]
    font_marks(pages)
    assert [w.text for w in pages[0].words if w.font == "Dingbat"] == ["A", "B"]

    drop = _point(51, 100, "T", size=30.0) + _point(51, 200, "T", size=30.0)
    pages = [_page(drop)]
    font_marks(pages)
    assert [w.text for w in pages[0].words if w.font == "Dingbat"] == ["T", "T"]

    words = _point(51, 100) + _point(51, 130) + [_w("Heading", 51, 300, "Dingbat")]
    pages = [_page(words)]
    font_marks(pages)
    assert "z" in [w.text for w in pages[0].words if w.font == "Dingbat"]


def test_a_letter_with_a_word_right_before_it_is_no_mark():
    words = _point(51, 100) + [_w("size", 30, 130), _w("z", 51, 130, "Dingbat"), _w("next", 62, 130)]
    pages = [_page(words)]
    font_marks(pages)
    assert [w.text for w in pages[0].words if w.font == "Dingbat"] == ["z", "z"]


def test_the_use_is_read_across_the_document():
    pages = [_page(_point(51, 100)), _page(_point(51, 100) + [_w("Word", 300, 500, "Dingbat")])]
    font_marks(pages)
    assert all(w.text == "z" for p in pages for w in p.words if w.font == "Dingbat" and len(w.text) == 1)

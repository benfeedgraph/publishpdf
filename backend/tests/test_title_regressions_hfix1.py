"""Page titles the ITC rounds lost on other reports (test_page_headings_pdfs), by rule."""

import pymupdf

from app.extraction import pdf
from app.extraction.layout import split_segments
from app.extraction.pdf import Word


def _w(text, x0, x1, size, y0=100.0):
    return Word(text, (x0, y0, x1, y0 + size), size=size)


def test_a_big_point_number_reads_with_the_words_after_it():
    # "1  › ADR Delisting": the number set at twice the size of its words, a type size apart, is
    # a numbered point, not a table's value with a note beside it
    line = [_w("1", 111, 152, 80), _w("›", 239, 252, 40), _w("ADR", 274, 344, 40), _w("Delisting", 353, 493, 40)]
    assert len(split_segments(line, 100.0)) == 1
    # a value and words set in one size a type size apart stay apart (a note beside a table)
    note = [_w("-17.0%", 100, 130, 10), _w("ITC", 150, 165, 10), _w("Infotech", 168, 200, 10)]
    assert [s.text for s in split_segments(note, 100.0)] == ["-17.0%", "ITC Infotech"]


class _Page:
    """A slide whose picture is found by reference, and whose list of drawn images also has the
    panel behind it (drawn inside a form) and a second picture elsewhere."""
    rect = pymupdf.Rect(0, 0, 960, 540)
    rotation = 0

    def get_images(self, full=False):
        return [(7,)]

    def get_image_rects(self, xref):
        return [pymupdf.Rect(20, 284, 215, 487)]

    def get_image_info(self):
        return [{"bbox": (10, 56, 227, 488)}, {"bbox": (20, 284, 215, 487)}, {"bbox": (400, 100, 900, 400)}]


def test_a_panel_behind_a_found_picture_is_not_a_picture_of_its_own():
    # the slide's title is set on the panel (Hindalco "Driving Circularity Through Responsible
    # Waste"): the panel is no picture, so its words stay the page's text; a picture drawn in the
    # form elsewhere on the page is still found
    regions = [tuple(round(v) for v in r) for r in pdf._image_regions(_Page())]
    assert regions == [(20, 284, 215, 487), (400, 100, 900, 400)]

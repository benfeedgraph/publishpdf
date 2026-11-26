"""Text set running up or down the page beside its box ("Short-term impact horizon" along a
photo grid, "Output" along a flow diagram) is text a reader sees: it becomes the page's words, one
run per line read along it, and a label of its own where it stands. A slanted watermark, a turned
number (a bar value, until the checks re-read turned figures) and a page set mostly turned are not."""

from __future__ import annotations

from app.extraction.layout import TextEl, analyse_page
from app.extraction.page_titles import _candidates
from app.extraction.pdf import PageData, text_layer_words


def _line(text: str, x: float, y: float, direction: tuple[float, float], size: float = 10.0) -> dict:
    """A line of characters 5 pt apart along `direction` (PDF dir: (0, -1) runs up the page)."""
    dx, dy = direction
    chars = []
    for i, c in enumerate(text):
        cx, cy = x + 5 * i * dx, y + 5 * i * dy
        box = (cx, cy - 5, cx + 5, cy) if dy < 0 else (cx, cy, cx + 5, cy + 5)
        if dx:
            box = (cx, cy, cx + 5, cy + 10)
        chars.append({"c": c, "bbox": box})
    return {"dir": direction, "spans": [{"size": size, "flags": 0, "font": "Arial", "chars": chars}]}


class _Page:
    def __init__(self, lines: list[dict]):
        self.lines = lines

    def get_text(self, kind, flags=0):
        return {"blocks": [{"type": 0, "lines": self.lines}]}


ACROSS = [_line("Water Stewardship and Social Forestry programmes", 80, 100 + 14 * i, (1.0, 0.0)) for i in range(6)]


def test_a_line_running_up_the_side_of_a_box_is_one_run_of_words():
    words, *_ = text_layer_words(_Page(ACROSS + [_line("Short-term  impact horizon", 40, 300, (0.0, -1.0), 14.0)]))
    turned = [w for w in words if w.turned]
    assert [w.text for w in turned] == ["Short-term impact horizon"]
    x0, y0, x1, y1 = turned[0].bbox
    assert x1 - x0 < 10 and y1 - y0 > 100           # where it stands: a narrow upright strip
    assert turned[0].size == 14.0
    assert not any(w.turned for w in words if w not in turned)


def test_watermarks_turned_numbers_and_mostly_turned_pages_are_left_out():
    slanted = _line("CONFIDENTIAL", 100, 400, (0.7, -0.7))
    bar_value = _line("37972", 200, 300, (0.0, -1.0))
    words, *_ = text_layer_words(_Page(ACROSS + [slanted, bar_value]))
    assert not any(w.turned for w in words)
    # a landscape table printed on a portrait page: most of its text runs up the page
    table = [_line(f"Balance at the beginning of year {chr(65 + i)}", 60 + 14 * i, 700, (0.0, -1.0)) for i in range(8)]
    words, *_ = text_layer_words(_Page(ACROSS[:1] + table))
    assert not any(w.turned for w in words)


def test_a_turned_label_is_its_own_text_block_and_never_the_page_title():
    words, *_ = text_layer_words(_Page(ACROSS + [_line("Output", 400, 200, (0.0, -1.0), 20.0)]))
    p = PageData(1, 600, 800, "text_layer", words, "usable text layer")
    els = analyse_page(p, set(), 10.0)
    label = [e for e in els if isinstance(e, TextEl) and any(w.turned for w in e.words)]
    assert [[w.text for w in ln] for e in label for ln in e.lines] == [["Output"]]
    # every line read across the page is still its own text, without the label in it
    across = " ".join(w.text for e in els if isinstance(e, TextEl) and e not in label for w in e.words)
    assert "Output" not in across and across.count("Stewardship") == 6
    assert label[0] not in _candidates(els, 10.0, 800)


def _turned_pdf():
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    for i in range(8):
        page.insert_text((120, 100 + 20 * i), "Water Stewardship and Social Forestry programmes reach districts", fontsize=11)
    page.insert_text((60, 400), "Short-term impact horizon", fontsize=14, rotate=90)
    page.insert_text((80, 400), "Bar 37972", fontsize=10, rotate=90)
    return pymupdf.open("pdf", doc.tobytes())


def test_a_real_turned_line_is_read_along_it_and_its_number_is_left_in_the_artwork():
    words, *_ = text_layer_words(_turned_pdf()[0])
    assert [w.text for w in words if w.turned] == ["Short-term impact horizon"]
    assert "37972" not in " ".join(w.text for w in words)


def test_on_a_page_the_pdf_turns_a_label_turned_as_shown_is_still_read():
    # a landscape slide set on a portrait sheet with /Rotate 90: its lines run up the sheet but
    # read across the page as shown, and a line set across the sheet runs down it as shown, a
    # turned label. Whether the page reads across is judged as it is shown, like the lines.
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=800, height=600)
    for i in range(8):
        page.insert_text((100 + 20 * i, 560), "Water Stewardship and Social Forestry programmes reach districts",
                         fontsize=11, rotate=90)
    page.insert_text((300, 40), "Short-term impact horizon", fontsize=14)
    page.set_rotation(90)
    words, *_ = text_layer_words(pymupdf.open("pdf", doc.tobytes())[0])
    assert [w.text for w in words if w.turned] == ["Short-term impact horizon"]
    assert sum(w.text == "Stewardship" and not w.turned for w in words) == 8


def test_a_designed_page_shows_a_turned_label_as_text_not_a_picture():
    from app.render.elements import page_elements

    els = page_elements(_turned_pdf()[0], {"figures": {}}, 1)
    label = [e for e in els if e.kind == "text" and "impact horizon" in e.text]
    assert label and label[0].safe and label[0].html == "Short-term impact horizon"
    # the turned line holding a number is still shown as printed (a crop), never as unverified text
    assert all(not e.safe for e in els if e.kind == "text" and "37972" in e.text)

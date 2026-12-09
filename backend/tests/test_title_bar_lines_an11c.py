"""A block of short lines under a title bar of its own (a report's "Executive Directors" bar over
the directors' names, one a line) is read one line at a time: the bar marks out the column, and
each name would have fitted on the line above, so the PDF broke the lines on purpose. Prose under
a bar it fills, and two columns of names under one bar, read as before."""
from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import PageData, Word

SIZE = 9.0
CH = 4.5   # a character's width at SIZE


def _words(text: str, x0: float, y: float, size: float = SIZE) -> list[Word]:
    out, x = [], x0
    for t in text.split():
        w = len(t) * CH * size / SIZE
        out.append(Word(t, (x, y, x + w, y + size), size=size, seq=len(out) + 1))
        x += w + CH
    return out


def _texts(words: list[Word], boxes: list[tuple]) -> list[str]:
    page = PageData(1, 600, 842, "text_layer", words, "usable text layer", boxes=boxes)
    return [" ".join(w.text for ln in e.lines for w in ln) for e in layout.analyse_page(page, set(), SIZE)
            if type(e).__name__ == "TextEl"]


def _names_under_bar(names: list[str], bar_right: float) -> tuple[list[Word], list[tuple]]:
    words = _words("Executive Directors", 50, 140, size=11)
    y = 160.0
    for n in names:
        words += _words(n, 50, y)
        y += SIZE * 1.3
    return words, [(0, 137, bar_right, 154)]


NAMES = ["Sumant Bhargavan", "Supratim Dutta", "Hemant Malik"]


def test_names_under_their_bar_are_one_a_line():
    words, boxes = _names_under_bar(NAMES, 243)
    texts = _texts(words, boxes)
    assert "Executive Directors" in texts
    for n in NAMES:
        assert n in texts, texts


def test_without_the_bar_the_lines_read_as_before():
    words, _ = _names_under_bar(NAMES, 243)
    texts = _texts(words, [])
    assert "Sumant Bhargavan Supratim Dutta Hemant Malik" in texts, texts


def test_prose_filling_its_bar_stays_one_paragraph():
    lines = ["The Company continues to invest in new", "capacity across its businesses and in",
             "brands that serve the consumer well."]
    words = _words("Executive Directors", 50, 140, size=11)
    y = 160.0
    for ln in lines:
        words += _words(ln, 50, y)
        y += SIZE * 1.3
    right = max(w.bbox[2] for w in words[2:])
    texts = _texts(words, [(0, 137, right + 6, 154)])
    assert " ".join(lines) in texts, texts


def _two_columns(pairs, bar_right=561):
    words = _words("Non-Executive Directors", 273, 116, size=11)
    y = 135.0
    for a, b in pairs:
        words += _words(a, 273, y) + _words(b, 407, y)
        y += SIZE * 1.3
    return words, [(267, 113, bar_right, 130)]


def test_two_columns_of_names_under_one_bar_read_as_before():
    # read one a line, the two columns' lines (level with each other) would be read across the
    # rows: the columns stay as they are
    pairs = [("Navin Agarwal", "Shyamal Mukherjee"), ("Hemant Bhargava", "Anand Nayak"),
             ("Amitabh Kant", "Sunil Panray")]
    words, boxes = _two_columns(pairs)
    assert _texts(words, boxes) == _texts(words, [])


def test_a_block_filling_its_bar_measures_itself():
    words, _ = _names_under_bar(NAMES, 243)
    right = max(w.bbox[2] for w in words[2:])
    run = [50.0, SIZE, 190.0, right, [layout.Segment(_words(n, 50, 160 + 11.7 * i)) for i, n in enumerate(NAMES)]]
    head = layout.Segment(_words("Executive Directors", 50, 140, size=11))
    assert layout._bar_reach([run], [(0, 137, right + 2, 154)], run[4] + [head], []) == {}


def test_columns_not_level_get_no_room():
    words = _words("Non-Executive Directors", 273, 116, size=11)
    y = 135.0
    for a in ("Navin Agarwal", "Hemant Bhargava", "Amitabh Kant"):
        words += _words(a, 273, y)
        y += SIZE * 1.3
    words += _words("Shyamal Mukherjee", 407, 135) + _words("Anand Nayak", 407, 135 + SIZE * 2.6)
    boxes = [(267, 113, 561, 130)]
    assert _texts(words, boxes) == _texts(words, [])


def test_a_picture_beside_the_block_takes_the_room():
    words, boxes = _names_under_bar(NAMES, 243)
    run = [50.0, SIZE, 190.0, 122.0, [layout.Segment(_words(n, 50, 160 + 11.7 * i)) for i, n in enumerate(NAMES)]]
    head = layout.Segment(_words("Executive Directors", 50, 140, size=11))
    segs = run[4] + [head]
    assert layout._bar_reach([run], boxes, segs, []) == {0: 243}
    assert layout._bar_reach([run], boxes, segs, [(150, 158, 240, 200)]) == {}
    head_far = layout.Segment(_words("Executive Directors", 120, 140, size=11))
    assert layout._bar_reach([run], boxes, run[4] + [head_far], []) == {}


def test_a_photo_box_with_a_label_on_its_foot_is_no_title_bar():
    # (the box of a photo with its label tab set on the photo's foot holds one line too)
    run = [50.0, SIZE, 230.0, 122.0, [layout.Segment(_words(n, 50, 200 + 11.7 * i)) for i, n in enumerate(NAMES)]]
    tab = layout.Segment(_words("Paperboards and Packaging", 50, 182, size=11))
    assert layout._bar_reach([run], [(0, 60, 243, 196)], run[4] + [tab], []) == {}
    assert layout._bar_reach([run], [(0, 179, 243, 196)], run[4] + [tab], []) == {0: 243}

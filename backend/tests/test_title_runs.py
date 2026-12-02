"""Two phrases drawn over each other in a title bar ("ROBUST FINANCIAL PERFORMANCE" set over a
"Track Record – Last 10 Years" in other type, on another baseline) are two runs of text: never
woven word by word into one line by their left edges. The run drawn last (on top, the one the
reader sees) is the page's title and the other its subheading. Decided from the words' baselines,
boxes and the page's drawing order, never from the words themselves."""
from __future__ import annotations

from app.extraction import page_titles
from app.extraction.layout import TextEl, group_lines
from app.extraction.pdf import Word


def _phrase(text: str, x: float, top: float, size: float, h: float, seq0: int = 0) -> list[Word]:
    out = []
    for i, t in enumerate(text.split()):
        w = 0.5 * size * len(t)
        out.append(Word(t, (x, top, x + w, top + h), 1.0, size, True, seq=seq0 + i if seq0 else 0))
        x += w + 0.3 * size
    return out


def _texts(lines) -> list[str]:
    return [" ".join(w.text for w in ln) for ln in lines]


def test_two_phrases_printed_over_each_other_stay_two_lines_each_in_its_own_order():
    under = _phrase("Track Record – Last 10 Years", 485, 31.5, 24, 24, seq0=45)
    top = _phrase("ROBUST FINANCIAL PERFORMANCE", 298, 40.4, 22, 26.6, seq0=51)
    assert _texts(group_lines(under + top)) == ["Track Record – Last 10 Years", "ROBUST FINANCIAL PERFORMANCE"]


def test_ocr_boxes_running_over_each_other_are_not_two_runs():
    # an OCR misread's box runs over its neighbours' ("develops" over "in NO"): no drawing order,
    # the line is read as before
    line = _phrase("Wheat variety that", 839, 372.5, 8.6, 8.6) + \
        [Word("in", (926.4, 372.5, 932.2, 381.1), 1.0, 8.6), Word("NO", (935.8, 372.5, 943.0, 381.1), 1.0, 8.6),
         Word("develops", (898.1, 373.4, 942.2, 379.2), 1.0, 5.8)]
    assert len(group_lines(line)) == 1


def test_a_line_with_a_raised_or_emphasised_word_stays_one_line():
    line = _phrase("Revenue grew strongly", 50, 300, 12, 12)
    note = Word("1", (line[-1].bbox[2] + 1, 299, line[-1].bbox[2] + 5, 307), 1.0, 7.0)       # a raised note mark
    bold = Word("12%", (note.bbox[2] + 4, 300, note.bbox[2] + 30, 313), 1.0, 13.0, True)      # set a little larger
    assert _texts(group_lines(line + [note, bold])) == ["Revenue grew strongly 1 12%"]
    # a drop shadow's copy a point off shares its baseline: left as it is (not two runs)
    shadow = _phrase("Key Highlights", 51, 41, 24, 24)
    assert len(group_lines(_phrase("Key Highlights", 50, 40, 24, 24) + shadow)) == 1


def _bar(under_seq: int, top_seq: int):
    under = TextEl("heading", [_phrase("Track Record – Last 10 Years", 485, 31.5, 24, 24, seq0=under_seq)], 24.0)
    top = TextEl("heading", [_phrase("ROBUST FINANCIAL PERFORMANCE", 298, 40.4, 22, 26.6, seq0=top_seq)], 22.0)
    body = TextEl("paragraph", [_phrase("Gross Sales Value grew in the decade", 40, 120, 14, 14)], 14.0)
    return under, top, [under, top, body]


def test_the_phrase_drawn_on_top_is_the_title_and_the_one_under_it_its_subheading():
    under, top, els = _bar(under_seq=45, top_seq=51)
    title = page_titles.title_element(els, 18.0, 540)
    assert title is top
    assert page_titles.taglines(els, title) == [under]
    # drawn the other way round, the other phrase is on top
    under, top, els = _bar(under_seq=60, top_seq=51)
    assert page_titles.title_element(els, 18.0, 540) is under


def test_without_a_drawing_order_the_title_is_picked_as_before():
    under, top, els = _bar(under_seq=0, top_seq=0)          # OCR words: no drawing order
    assert page_titles.title_element(els, 18.0, 540) is under    # the largest type, as before

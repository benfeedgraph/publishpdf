"""Round 11 (sr11b): digits set lowered into a word ("tCO" + lowered "2" + "e").

  - a digit set smaller with its baseline dropped against the letter before it is part of that
    word: the word keeps its digit as printed, the digit is a figure of its own marked lowered, and
    the web page sets it in <sub> ("tCO<sub>2</sub>e") — so a line holding it is text, not a crop;
  - a digit on the line, one set apart from its word, or one after a digit is no such mark;
  - a raised note mark stays a raised note mark.
"""

from __future__ import annotations

import pymupdf

from app.extraction.pdf import PageData, lowered_digits, text_layer_words
from app.extraction.schema_builder import Builder
from app.extraction.tokens import tokenize

META = {"company_name": "Acme Ltd", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore", "reporting_unit_canonical": "crore"}


def _page_with(lines) -> pymupdf.Page:
    doc = pymupdf.open()
    page = doc.new_page()
    for (x, y), text, size in lines:
        page.insert_text((x, y), text, fontname="helv", fontsize=size)
    return pymupdf.open("pdf", doc.tobytes())[0]


def _lowered_line(word: str, mark: str, after: str, *, size=20.0, small=12.0, drop=3.0, y=100.0, gap=0.0, tail=" GHG"):
    w = pymupdf.get_text_length(word, "helv", size)
    m = pymupdf.get_text_length(mark, "helv", small)
    return [((50, y), word, size), ((50 + w + gap, y + drop), mark, small), ((50 + w + gap + m, y), after + tail, size)]


def test_a_lowered_digit_inside_a_unit_is_part_of_its_word_and_a_figure_set_lowered():
    page = _page_with(_lowered_line("tCO", "2", "e"))
    words, _, _ = text_layer_words(page)
    unit = next(w for w in words if w.text.startswith("tCO"))
    assert unit.text == "tCO2e" and unit.sup[:2] == (3, 4) and unit.sub
    assert abs(unit.size - 20.0) < 0.01                          # the word keeps its own type size
    b = Builder(META, [PageData(1, 595, 842, "text_layer", words, "test")])
    runs = b.runs(tokenize(words), 1, section_id="s1")
    figs = [b.figures[r["f"]] for r in runs if "f" in r]
    two = next(f for f in figs if f["raw"] == "2")
    assert two.get("sub") and not two.get("sup") and two["kind"] == "identifier"
    text = "".join(b.figures[r["f"]]["raw"] if "f" in r else r["t"] for r in runs)
    assert "tCO2e GHG" in text                                   # one word, as printed


def test_digits_on_the_line_apart_or_after_a_digit_are_not_lowered_marks():
    page = _page_with([((50, 100), "Scope", 12.0), ((90, 100), "3", 8.0)]       # on the line
                      + _lowered_line("Unit", "4", "Plant", y=200, gap=20)   # set well apart
                      + _lowered_line("Year 12", "3", "x", y=300))           # after a digit
    words, _, _ = text_layer_words(page)
    assert not any(w.sub for w in words), [(w.text, w.sup) for w in words if w.sub]


def test_a_raised_note_mark_stays_raised():
    size, small = 10.6, 7.0
    w = pymupdf.get_text_length("ARR", "helv", size)
    page = _page_with([((50, 100), "ARR", size), ((50 + w, 96.5), "2", small), ((50 + w + 7, 100), "grew", size)])
    words, _, _ = text_layer_words(page)
    arr = next(x for x in words if x.text.startswith("ARR"))
    assert arr.sup and not arr.sub


def test_lowered_digits_needs_the_mark_against_a_letter():
    span = lambda t, x0, size, base: {"size": size, "origin": (x0, base),  # noqa: E731
                                      "chars": [{"c": c, "origin": (x0 + k, base), "bbox": (x0 + k, base - size, x0 + k + 1, base)}
                                                for k, c in enumerate(t)]}
    near = [span("tCO", 10, 20.0, 100), span("2", 13.2, 12.0, 103)]
    far = [span("tCO", 10, 20.0, 100), span("2", 40, 12.0, 103)]
    level = [span("tCO", 10, 20.0, 100), span("2", 13.2, 12.0, 100)]
    assert lowered_digits(near) == {1: 20.0} and lowered_digits(far) == {} and lowered_digits(level) == {}


def test_a_lowered_digit_renders_as_sub_in_the_page_in_runs_and_in_markdown():
    from app.render.pages import Piece, _inline
    from app.render.site import _md_runs, _runs_html
    figs = {"f1": {"id": "f1", "kind": "identifier", "raw": "2", "sub": True}}
    p = Piece(0, 1, 0, 6, 0, "arimo", 400, False, "sans", "2", "f1", [])
    # (the <sub> is the figure itself: sr11c, the word reads whole, "tCO2e")
    assert _inline(p, figs) == '<sub data-fig="f1">2</sub>'
    assert _runs_html([{"t": "tCO"}, {"f": "f1"}, {"t": "e"}], figs) == 'tCO<sub data-fig="f1">2</sub>e'
    assert _md_runs([{"t": "tCO"}, {"f": "f1"}, {"t": "e"}], figs) == "tCO<sub>2</sub>e"


def test_a_lowered_mark_is_read_on_its_line_not_as_a_label_under_it():
    from types import SimpleNamespace

    from app.render import elements

    def piece(text, size, baseline, x0, fid=None):
        return SimpleNamespace(text=text, size=size, baseline=baseline, x0=x0, x1=x0 + len(text) * size * 0.5,
                               fid=fid, chars=[])
    figs = {"f2": {"id": "f2", "kind": "identifier", "raw": "2", "sub": True}}
    lines = [piece("~7.6 million", 20, 540, 900), piece("tCO", 20, 566, 900), piece("2", 11.6, 572, 938, "f2"),
             piece("e", 20, 566, 945)]
    assert elements._value_over_label(lines, figs) is None          # one size: no value over a label
    # (without the mark known, the lowered digit would read as a small line of its own)
    assert elements._value_over_label(lines) is not None

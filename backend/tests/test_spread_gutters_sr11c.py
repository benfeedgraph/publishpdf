"""Round 11 (sr11c): on a spread (two pages printed side by side, layout.spread_fold), the columns of
running text are looked for page by page (app/extraction/layout.py analyse_page): a channel is never
found running from one page's column into the facing page's, which cut a sentence of the
sustainability report's p17/p20 in two ("… through timely" / "developmental inputs."). Tests on word
boxes through analyse_page: no PDF."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import PageData, Word

SIZE = 9.0


def _line(x0, y, text):
    out, x = [], x0
    for t in text.split():
        out.append(Word(t, (x, y, x + 4.5 * len(t), y + SIZE + 1), size=SIZE))
        x += 4.5 * len(t) + 2.5
    return out


def _spread():
    words = []
    for k in range(8):
        words += _line(40, 120 + 13 * k, "Our business grew across every region this year led by demand")
        words += _line(650, 120 + 13 * k, "The Board met five times during the year to review")
        words += _line(900, 120 + 13 * k, "Each committee reports to the Board on its work")
    folio = [Word("30", (40, 808, 51, 818), size=SIZE), Word("31", (1143, 808, 1153, 818), size=SIZE)]
    return PageData(1, 1191, 842, "text_layer", words + folio, "ok"), {id(w) for w in folio}


def test_columns_are_looked_for_page_by_page_on_a_spread(monkeypatch):
    p, folio = _spread()
    assert layout.spread_fold(p, folio) is not None
    calls = []
    real = layout.column_gutters

    def spy(words, obstacles=None):
        calls.append([w.xc for w in words])
        return real(words, obstacles)
    monkeypatch.setattr(layout, "column_gutters", spy)
    # (the lines' own columns, as the text is built; the page's reading order is spread_order's)
    monkeypatch.setattr(layout, "_order", lambda elements, *a, **k: elements)
    layout.analyse_page(p, folio, SIZE)
    assert calls and all(max(xs) < 595.5 or min(xs) >= 595.5 for xs in calls if xs)


def test_a_single_page_is_looked_at_whole(monkeypatch):
    p, folio = _spread()
    single = PageData(1, 1191, 842, "text_layer", [w for w in p.words if id(w) not in folio], "ok")
    calls = []
    real = layout.column_gutters

    def spy(words, obstacles=None):
        calls.append([w.xc for w in words])
        return real(words, obstacles)
    monkeypatch.setattr(layout, "column_gutters", spy)
    monkeypatch.setattr(layout, "_order", lambda elements, *a, **k: elements)
    layout.analyse_page(single, set(), SIZE)
    assert any(min(xs) < 595.5 <= max(xs) for xs in calls if xs)

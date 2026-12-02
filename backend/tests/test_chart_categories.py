"""Charts read by their own geometry:

  - the row of names set along one baseline under the bars is the chart's axis, even when the
    names look like numbers ("08-09", "09-10"); each value is paired with the name of the bar it
    stands on, never by reading order;
  - a picture laid over another (bars over their frame) doesn't hold the chart's values away;
  - small charts stacked one over another, each with its name in a box on its left, give one
    table of values: a row per category and a column per chart, headed by the charts' names;
  - bars that run across the page are named by the words on their row, left of the bars, and
    read top to bottom; the chart's name keeps the mark the drawn area cut ("%").
"""

from __future__ import annotations

import pymupdf

from app.extraction import layout
from app.extraction.pdf import PageData, Word
from app.extraction.schema_builder import _combine_small_charts, extract

META = {"company_name": "Acme Ltd", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore"}
YEARS = ("08-09", "09-10", "10-11", "11-12", "12-13")


def _png() -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 10), 0)
    pix.set_rect(pix.irect, (190, 220, 235))
    return pix.tobytes("png")


def _text(page, s, x, y, size=10.0):
    page.insert_text((x, y), s, fontsize=size, fontname="helv")


def _stacked_pdf(series: dict[str, tuple[int, ...]]) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    _text(page, "Ranking amongst listed companies", 330, 60, 14)
    png = _png()
    for k, (name, values) in enumerate(series.items()):
        top = 90 + 140 * k
        # the bars' picture, and a frame drawn as a second picture just over it
        page.insert_image(pymupdf.Rect(220, top + 20, 790, top + 100), stream=png, keep_proportion=False)
        page.insert_image(pymupdf.Rect(223, top + 20, 787, top + 96), stream=png, keep_proportion=False)
        for i, (year, v) in enumerate(zip(YEARS, values)):
            x = 260 + 110 * i
            _text(page, str(v), x + 6, top + 30 + 8 * v)          # at the end of a bar of its height
            _text(page, year, x, top + 112)                       # the category row under the bars
        _text(page, name, 120, top + 64, 12)                      # the chart's name, in a box on its left
    return doc.tobytes()


HEADINGS: list[str] = []


def _blocks(pdf: bytes, page: int = 1) -> tuple[list[dict], dict]:
    schema, _ = extract(pdf, META)
    HEADINGS[:] = [s["heading_text"] for s in schema["sections"]]
    return [b for s in schema["sections"] for b in s["blocks"] if b["source"]["page"] == page], schema["figures"]


def _t(runs, figs) -> str:
    return " ".join(r["t"].strip() if "t" in r else figs[r["f"]]["raw"] for r in runs).strip()


def test_stacked_small_charts_with_numeric_year_labels_give_one_table_by_category():
    series = {"PBT": (7, 6, 6, 5, 5), "PAT": (8, 8, 7, 6, 5), "Market Cap.": (4, 7, 4, 3, 3)}
    blocks, figs = _blocks(_stacked_pdf(series))
    charts = [b for b in blocks if b["type"] == "chart" and b.get("points")]
    assert [b.get("title_text") for b in charts] == list(series)
    for b, values in zip(charts, series.values()):
        # each value with the year under its bar, never a year read as a value
        assert [(p["label_text"], _t(p["value"], figs)) for p in b["points"]] == \
            [(y, str(v)) for y, v in zip(YEARS, values)]
    (st,) = [b["series_table"] for b in charts if b.get("series_table")]
    assert [_t(c, figs) for c in st["columns"]] == list(series)
    assert [(_t(r["label"], figs), [_t(c, figs) for c in r["cells"]]) for r in st["rows"]] == \
        [(y, [str(v[i]) for v in series.values()]) for i, y in enumerate(YEARS)]
    # the box's title stays the page's text (here its only line, so its heading), and no chart
    # name is left behind as a heading or a line of its own
    texts = [b.get("runs") and "".join(r.get("t", "") for r in b["runs"]) for b in blocks if b["type"] != "chart"]
    assert "Ranking amongst listed companies" in texts + HEADINGS
    assert not [t for t in texts + HEADINGS if t in series]


def test_horizontal_bars_are_named_by_their_rows_top_to_bottom():
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    rows = (("Facewash", 24), ("Floor Cleaner", 23), ("Handwash", 21), ("Body Lotion", 15), ("Juices", 6), ("Bodywash", 3))
    _text(page, "% Share (All Urban)", 268, 128)
    for i, (name, v) in enumerate(rows):
        y = 150 + 22 * i
        page.draw_rect(pymupdf.Rect(300, y, 300 + 8 * v, y + 12), color=None, fill=(0.2, 0.4, 0.8))
        _text(page, str(v), 304 + 8 * v, y + 10)
        width = pymupdf.get_text_length(name, fontname="helv", fontsize=10)
        _text(page, name, 292 - width, y + 10)                     # right-aligned, flush against the bars
    _text(page, "A passage of the page's own text set well away from the chart.", 40, 420)
    blocks, figs = _blocks(doc.tobytes())
    (c,) = [b for b in blocks if b["type"] == "chart" and b.get("points")]
    assert [(p["label_text"], _t(p["value"], figs)) for p in c["points"]] == [(n, str(v)) for n, v in rows]
    assert c["title_text"] == "% Share (All Urban)"


def _w(text, x, y, size=10.0):
    return Word(text, (x, y, x + 0.55 * size * len(text), y + size), 1.0, size, False)


def test_a_lowest_row_that_is_not_one_name_per_bar_stays_values():
    # values at different heights, the lowest one not under any other: no category row
    ws = [_w("12", 100, 60), _w("15", 160, 50), _w("9", 400, 120), _w("11", 460, 120)]
    p = PageData(1, 960, 540, "text_layer", ws, "test", image_regions=[(80, 40, 500, 140)])
    (c,) = [e for e in layout.analyse_page(p, set(), 10.0) if isinstance(e, layout.ChartEl)]
    assert sorted(w.text for w in c.labels) == ["11", "12", "15", "9"] and not c.axis


def test_few_charts_with_a_long_axis_run_down_the_page_and_many_charts_across():
    def chart(cid, title, values, axis):
        pts = [{"label": [{"t": a}], "label_text": a, "value": [{"t": v}]} for a, v in zip(axis, values)]
        return {"id": cid, "type": "chart", "extracted": True, "title": [{"t": title}], "points": pts}
    axis = ("A", "B", "C")
    a, b = chart("b1", "X", ("1", "2", "3"), axis), chart("b2", "Y", ("4", "5", "6"), axis)
    _combine_small_charts([a, b])
    st = a["series_table"]
    assert [c[0]["t"] for c in st["columns"]] == ["X", "Y"]
    assert [(r["label"][0]["t"], [c[0]["t"] for c in r["cells"]]) for r in st["rows"]] == \
        [("A", ["1", "4"]), ("B", ["2", "5"]), ("C", ["3", "6"])]


def test_values_along_the_bars_foot_stay_values_and_a_multiple_on_the_arrow_is_a_note():
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    for x, h, v, year in ((520, 60, "265", "FY17"), (700, 150, "688", "FY19")):
        page.draw_rect(pymupdf.Rect(x, 380 - h, x + 50, 380), color=None, fill=(0.9, 0.6, 0.2))
        _text(page, v, x + 14, 372)                               # set along the bars' foot
        _text(page, year, x + 12, 400)                            # the category under each bar
    page.draw_rect(pymupdf.Rect(600, 190, 690, 196), color=None, fill=(0.3, 0.3, 0.3))   # the trend arrow
    _text(page, "2.60x", 702, 214)                                # its growth multiple, over the FY19 bar
    blocks, figs = _blocks(doc.tobytes())
    (c,) = [b for b in blocks if b["type"] == "chart" and b.get("points")]
    assert [(p["label_text"], _t(p["value"], figs)) for p in c["points"]] == [("FY17", "265"), ("FY19", "688")]
    assert "2.60x" in [_t(ln, figs) for ln in c.get("texts") or []]

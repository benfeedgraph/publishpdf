"""Charts, maps and numbers drawn over pictures carry their words as web text.

  - highlight figures set on a photo ("Segment Revenue" over "3016 cr. 35.9%") are read as
    tiles — label, value, change — not as a chart whose numbers get guessed labels;
  - a chart's data labels (set smaller than its name, several to a row) stay a chart.
"""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import PageData, Word
from app.extraction.schema_builder import Builder

W, H = 960.0, 540.0
BODY = 16.0
META = {"company_name": "Acme Ltd", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore", "reporting_unit_canonical": "crore"}


def line(text, x, y, size=BODY) -> list[Word]:
    out, cx = [], x
    for t in text.split():
        w = Word(t, (cx, y, cx + 0.55 * size * len(t), y + size), 1.0, size, False)
        out.append(w)
        cx = w.bbox[2] + 0.3 * size
    return out


def chart_block(words, region):
    p = PageData(1, W, H, "text_layer", words, "test", image_regions=[region])
    (el,) = [e for e in layout.analyse_page(p, set(), BODY) if isinstance(e, layout.ChartEl)]
    b = Builder(META, [p])
    return b, b.chart_block(el, 1, "s1", "b1")


def test_highlight_figures_on_a_photo_are_tiles_label_value_change():
    ws = (line("Segment Revenue", 46, 116, 24) + line("3016 cr.", 52, 148, 32) + line("35.9%", 188, 157, 20)
          + line("Segment Results", 53, 220, 24) + line("282 cr.", 57, 254, 32) + line("47.6%", 176, 263, 20))
    b, blk = chart_block(ws, (16, 70, 265, 330))
    assert blk["points"] == [] and len(blk["stats"]) == 2
    text = lambda runs: "".join(b.figures[r["f"]]["raw"] if "f" in r else r["t"] for r in runs)  # noqa: E731
    assert [(t["label_text"], text(t["value"]), text(t["change"])) for t in blk["stats"]] == \
        [("Segment Revenue", "3016 cr.", "35.9%"), ("Segment Results", "282 cr.", "47.6%")]
    # each number is a figure named by its own label
    fig = next(b.figures[r["f"]] for r in blk["stats"][1]["value"] if "f" in r)
    assert fig["raw"] == "282" and fig["row_label"] == "Segment Results"


def test_a_charts_data_labels_under_its_name_stay_a_chart():
    ws = line("Revenue", 40, 100, 16) + line("120", 50, 130, 10) + line("135", 120, 130, 10) + line("150", 190, 130, 10)
    _b, blk = chart_block(ws, (30, 110, 260, 300))
    assert "stats" not in blk and len(blk["points"]) == 3


def test_two_tiles_side_by_side_are_not_read_as_a_value_and_its_change():
    ws = line("Revenue", 40, 100, 16) + line("Margin", 300, 100, 16) + line("100 cr.", 40, 122, 24) + line("25%", 300, 122, 24)
    _b, blk = chart_block(ws, (30, 90, 420, 200))
    assert "stats" not in blk

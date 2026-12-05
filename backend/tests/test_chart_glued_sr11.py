"""A number set a word space after the words before it carries their line on ("Sustainability 2.0",
"monitor Scope 3" in a column of text laid over a picture): no bar runs between a name and it, so
it is no bar's value and no row of a "Chart values" table. Bars that run across, each value set
past its bar beside a column of names, are still paired (app/extraction/schema_builder.py).

Pure-function tests: no PDF, no database."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import PageData, Word
from app.extraction.schema_builder import Builder

W, H = 960.0, 540.0
META = {"company_name": "Acme Ltd", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore", "reporting_unit_canonical": "crore"}


def line(text, x, y, size=10.0) -> list[Word]:
    out, cx = [], x
    for t in text.split():
        w = Word(t, (cx, y, cx + 0.55 * size * len(t), y + size), 1.0, size, False)
        out.append(w)
        cx = w.bbox[2] + 0.3 * size
    return out


def ending_at(text, x1, y, size=10.0) -> list[Word]:
    width = 0.55 * size * len(text.replace(" ", "")) + 0.3 * size * text.count(" ")
    return line(text, x1 - width, y, size)


def block(words, region):
    p = PageData(1, W, H, "text_layer", words, "test", image_regions=[region])
    els = [e for e in layout.analyse_page(p, set(), 10.0) if isinstance(e, layout.ChartEl)]
    if not els:
        return None, None
    b = Builder(META, [p])
    blk = b.chart_block(els[0], 1, "s1", "b1")
    text = lambda runs: "".join(b.figures[r["f"]]["raw"] if "f" in r else r["t"] for r in runs)  # noqa: E731
    return blk, text


def test_numbers_glued_to_their_phrase_are_no_bar_values():
    ws = line("agenda, an integral pillar", 600, 120) + ending_at("Sustainability", 660, 140) + line("2.0", 663, 140) \
        + line("is designed to scale up", 600, 160) + ending_at("monitor Scope", 660, 180) + line("3", 663, 180) \
        + line("emissions in line with", 600, 200)
    blk, text = block(ws, (590, 100, 760, 220))
    assert blk is None or not any(p["label_text"] in ("Sustainability", "monitor Scope") for p in blk["points"])


def test_values_set_past_their_bars_beside_a_column_of_names_are_paired():
    ws = []
    for y, name, v in ((80, "Cigarettes", "41"), (110, "FMCG Others", "27"), (140, "Agri Business", "18")):
        ws += ending_at(name, 150, y) + line(v, 260, y)
    blk, text = block(ws, (40, 60, 320, 170))
    assert blk is not None
    assert [(p["label_text"], text(p["value"])) for p in blk["points"]] == \
        [("Cigarettes", "41"), ("FMCG Others", "27"), ("Agri Business", "18")]

"""Highlight lines set figure first ("400+ scientists", "900+ patents", "55 labs", "16 pilot plants
for product development"), one under another, are shown as stat tiles — one line each, as the PDF
sets them — never run together into one paragraph."""
from __future__ import annotations

from app.render import ai_layout
from app.render.elements import Element, kpi_line, lead_figure_line


def _t(i: str, y: float, text: str) -> Element:
    return Element(i, "text", (60, y, 190, y + 20), text=text, html=text, size=10.0, lines=1)


def _render(els: list[Element]) -> str:
    secs = [{"type": "paragraph", "ids": [e.id for e in els]}]
    return ai_layout.render(ai_layout.validate({"sections": secs}, els), els, crop_url=lambda e: "x", W=600, H=800)


def test_figure_first_lines_are_highlight_lines():
    for t in ("400+ scientists", "900+ patents", "55 labs", "16 pilot plants for product development"):
        assert lead_figure_line(t), t
        assert not kpi_line(t), t


def test_not_highlight_lines():
    assert not lead_figure_line("1. Overview of the results")       # a numbered item
    assert not lead_figure_line("2) Strategy")
    assert not lead_figure_line("400+")                              # a figure alone
    assert not lead_figure_line("12 of 15 plants")                   # two figures
    assert not lead_figure_line("16 pilot plants for product development across India")   # a sentence


def test_stacked_figure_lines_render_as_tiles():
    els = [_t("t1", 247, "400+ scientists"), _t("t2", 279, "900+ patents"), _t("t3", 302, "55 labs"),
           _t("t4", 324, "16 pilot plants for product development")]
    html = _render(els)
    assert html.count('class="ai-stat"') == 4
    assert "<p" not in html.split('class="ai-stats"')[1].split("</div></div>")[0]


def test_a_paragraph_of_prose_is_not_tiled():
    els = [_t("t1", 247, "400+ scientists"), _t("t2", 279, "work at the centre on new products every year")]
    html = _render(els)
    assert "ai-stats" not in html

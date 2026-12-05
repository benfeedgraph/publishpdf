"""Partly-fixed tables, charts and order (P3):
  - a cluster of coloured shapes holding a table of words and, round it, running text is the
    table's panel among the page's text boxes, not a chart picture (layout.analyse_page
    mostly_table);
  - a column of text with a box in it beside a column of nothing but panels, no panel level
    with one across, is read column by column (layout._column_order cut, _tiles_level);
  - numbered steps are peers: a step's short line set in the same type as the other steps'
    paragraphs is a paragraph, not a heading cutting its number off (layout._steps_alike);
  - a figure right over a heading ("70+" over "Internal stakeholders") is read right after that
    heading, in its section (layout._figures_under_headings);
  - a sentence ended at a line, then a line set a step further down than the lines under it,
    starts a new paragraph (layout LEADING_STEP);
  - a heading under the ends of two columns, over what runs across them below, is read after
    both columns (layout._column_order heads_next).
Word boxes only: no PDF, no database."""
from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import PageData, Word

S = 9.0


def line(text, x, y, *, size=S, bold=False, colour=0, h=None) -> list[Word]:
    out, cx = [], x
    for t in text.split():
        w = 0.5 * size * len(t)
        out.append(Word(t, (cx, y, cx + w, y + (h or size)), 1.0, size, bold, style=(bold, False, colour)))
        cx += w + 0.3 * size
    return out


def texts(els):
    return [" / ".join(" ".join(w.text for w in ln) for ln in e.lines) for e in els if isinstance(e, layout.TextEl)]


PROSE = "governance processes must ensure that they are utilised in a manner that meets"


def _panel_page(with_table: bool):
    ws = []
    for k in range(6):
        ws += line(PROSE, 40, 230 + 11 * k, size=7.5)
    ws += line("Name", 318, 268, bold=True) + line("Designation", 418, 268, bold=True)
    rules = []
    for k in range(6):
        y = 282 + 12 * k
        ws += line(f"Mr. Person No{k}", 318, y, size=7.5) + line("Independent Director", 418, y, size=7.5)
        rules += [(314, y + 9, 414), (414, y + 9, 531)]
    boxes = [(298, 219, 544, 527), (314, 264, 415, 280), (415, 264, 531, 280), (40, 568, 286, 679)]
    ws += line("ITC's Governance framework enjoins the highest standards of ethical conduct", 54, 610, size=7.5)
    chart = [(30, 205, 564, 690)]
    return PageData(1, 1190, 842, "text_layer", ws, "test", rules=rules if with_table else [], boxes=boxes,
                    chart_regions=chart)


def test_shapes_round_a_table_and_running_text_are_no_chart():
    els = layout.analyse_page(_panel_page(True), set(), 7.5)
    assert not any(isinstance(e, layout.ChartEl) for e in els)
    assert any(isinstance(e, layout.TableEl) for e in els)
    assert any(t.startswith("governance processes") for t in texts(els))
    # (with no table found in it, the cluster is still a chart, as before)
    assert any(isinstance(e, layout.ChartEl) for e in layout.analyse_page(_panel_page(False), set(), 7.5))


def test_a_text_column_with_a_box_beside_a_column_of_panels_reads_column_by_column():
    left = [layout.TextEl("paragraph", [line("governance processes must ensure that they are", 40, 226 + 11 * k, size=7.5)
                                        for k in range(4)], 7.5),
            layout.TextEl("paragraph", [line("Strategic Supervision", 122, 419)], S),
            layout.TextEl("paragraph", [line("by the Board of Directors (the Board)", 96, 441)], S),
            layout.TextEl("paragraph", [line("Material issues addressed in this section", 48, 694)], S),
            layout.TextEl("paragraph", [line("Brand and Reputation; Data Security", 48, 721)], S)]
    right = [layout.TextEl("heading", [line("Strategic Supervision by the Board", 313, 225, size=10)], 10),
             layout.TextEl("paragraph", [line("Data as on March 31, 2026", 314, 507)], S),
             layout.TextEl("heading", [line("Strategic Management", 313, 552, size=10)], 10),
             layout.TextEl("paragraph", [line("Data as on March 31, 2026", 314, 765)], S)]
    boxes = [(298, 219, 544, 527), (298, 545, 544, 791), (40, 687, 287, 748)]
    order = layout._order(left + right, [], boxes)
    assert [e for e in order if e in left] == left and order.index(left[-1]) < order.index(right[0])


def _steps(last: str):
    blue = 0x1c499b
    ws = []
    for k, (y, t) in enumerate([(84, "Hotels Business has matured over the years; well poised to chart its own growth path"),
                                (162, "Creation of a separate Pure Play Hotels entity to enable crafting the next horizon"),
                                (261, "New entity would operate with an optimal capital structure, with the ability to access"),
                                (380, last)]):
        ws += line(str(k + 1), 41.5, y + 3, size=18) + line(t, 76, y, size=18, bold=True, colour=blue)
        ws += line("- Sharper business focus anchored on a differentiated strategy", 76, y + 27, size=16)
    return PageData(1, 960, 540, "text_layer", ws, "test")


def test_a_steps_short_line_set_like_the_other_steps_is_no_heading():
    els = layout.analyse_page(_steps("Unlock Value for ITC shareholders"), set(), 16)
    kinds = {layout._text(e): e.kind for e in els if isinstance(e, layout.TextEl)}
    assert kinds["Unlock Value for ITC shareholders"] == "paragraph"
    order = texts(els)
    assert order.index("4") == order.index("Unlock Value for ITC shareholders") - 1


def test_a_figure_over_a_heading_is_read_right_after_it():
    ws = line("ITC undertook a comprehensive stakeholder consultation process in FY 2023-24 as part", 40, 337)
    ws += line("70+", 49, 383, size=20, colour=0x7a2c5c) + line("Internal stakeholders", 48, 400, size=14, bold=True)
    ws += line("covering sustainability practitioners and senior management", 48, 422)
    ws += line("~45", 307, 383, size=20, colour=0x7a2c5c) + line("External stakeholders", 306, 400, size=14, bold=True)
    ws += line("representing sustainability experts and civil society", 306, 424)
    els = layout.analyse_page(PageData(1, 1190, 842, "text_layer", ws, "test"), set(), S)
    heads = [layout._text(e) for e in els if isinstance(e, layout.TextEl) and e.kind == "heading"]
    assert heads == ["Internal stakeholders", "External stakeholders"]      # (a number is never part of a title)
    order = texts(els)
    assert order.index("70+") == order.index("Internal stakeholders") + 1
    assert order.index("~45") == order.index("External stakeholders") + 1


def test_a_line_set_a_step_further_down_after_a_full_stop_opens_a_paragraph():
    # (glyph boxes a fifth taller than the type, as the PDF gives them: the lines under it overlap
    # by a little, so the page's tightest spacing alone lets the 3.8 pt gap through)
    ws = line("The accompanying notes 1 to 32 are an integral part of the Standalone Financial Statements.", 69, 471.5, size=8, h=9.6)
    ws += line("In terms of our report attached", 69, 484.9, size=8, h=9.6)
    ws += line("For S R B C & CO LLP", 69, 494.1, size=8, h=9.6) + line("Chartered Accountants", 69, 503.7, size=8, h=9.6)
    ws += line("Firm Registration Number", 69, 512.5, size=8, h=9.6)
    out = texts(layout.analyse_page(PageData(1, 842, 595, "text_layer", ws, "test"), set(), 8))
    assert out[0] == "The accompanying notes 1 to 32 are an integral part of the Standalone Financial Statements."
    assert out[1].startswith("In terms of our report attached")
    # (lines set evenly stay one paragraph)
    even = line("The accompanying notes 1 to 32 are an integral part of the Statements.", 69, 471.5, size=8)
    even += line("In terms of our report attached", 69, 481.0, size=8) + line("For S R B C & CO LLP", 69, 490.5, size=8)
    assert texts(layout.analyse_page(PageData(1, 842, 595, "text_layer", even, "test"), set(), 8))[0].startswith(
        "The accompanying notes 1 to 32 are an integral part of the Statements. / In terms")


def test_a_heading_under_both_columns_ends_over_what_runs_across_below_it():
    left = [layout.TextEl("heading", [line("Board of Directors", 50, 66, size=16)], 16),
            layout.TextEl("paragraph", [line("Sumant Bhargavan", 50, 159 + 12 * k) for k in range(4)], S),
            layout.TextEl("heading", [line("Board Committees", 50, 218, size=16)], 16)]
    right = [layout.TextEl("heading", [line("Non-Executive Directors", 273, 113, size=12)], 12),
             layout.TextEl("paragraph", [line("Navin Agarwal", 273, 134 + 12 * k) for k in range(6)], S)]
    across = layout.TextEl("paragraph", [line("Audit Committee", 51, 264) + line("Nomination Committee", 224, 264)
                                         + line("CSR Committee", 407, 264)], S)
    # (a line drawn down between the two columns, down to the foot of the left one)
    order = [layout._text(e)[:16] for e in layout._order(left + right + [across], [(250, 60, 250, 240)], [])]
    assert order.index("Navin Agarwal Na") < order.index("Board Committees")
    assert order.index("Board Committees") == order.index("Audit Committee ") - 1

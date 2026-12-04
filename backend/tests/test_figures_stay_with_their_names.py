"""A figure is shown only with the name the PDF gives it, in its own place.

  - a number set over its name ("62-67" over "Creating Sustained / Economic Value", then "68-135"
    under it) keeps that name: the name's last line is never taken for the label of the next
    number down (layout.analyse_page's KPI tiles);
  - words on either side of a line the PDF draws down between columns are two cells, never one
    phrase ("Gross Revenue" | "Net Revenue" over a grid of tiles), so each tile reads label, value;
  - a direction mark set before a figure ("▲" then "28%") is the figure's, not a list bullet
    (story.bullet_runs), so growth and decline can still be told apart;
  - a picture with its own title is never merged into one picture with the pictures beside it
    (web_layout._apart): the merged picture has no title, so the title would be lost.
"""

from __future__ import annotations

import pymupdf

from app.extraction import layout, pdf
from app.render import story, web_layout
from app.render.elements import Element


def _contents() -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    page.insert_text((60, 120), "Introduction", fontsize=16)
    page.insert_text((60, 300), "62-67", fontsize=22, color=(0.58, 0.58, 0.6))
    page.insert_text((60, 318), "Creating Sustained", fontsize=16, color=(0, 0.47, 0.73))
    page.insert_text((60, 336), "Economic Value", fontsize=16, color=(0, 0.47, 0.73))
    page.insert_text((60, 395), "68-135", fontsize=22, color=(0.58, 0.58, 0.6))
    page.insert_text((60, 413), "Environmental Stewardship", fontsize=16, color=(0, 0.63, 0.38))
    page.insert_text((60, 600), "A closing line of ordinary body text on the page.", fontsize=11)
    return doc


def test_a_number_over_its_name_keeps_it_and_the_next_number_never_takes_its_last_line():
    p = pdf.read_pages(_contents(), [0])[0]
    els = layout.analyse_page(p, set(), 11.0)
    stats = [(" ".join(w.text for w in e.label), " ".join(w.text for w in e.value))
             for e in els if isinstance(e, layout.StatEl)]
    assert ("Economic Value", "68-135") not in stats, stats


def _tile_grid() -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((20, 45), "Key Highlights", fontsize=24)
    page.draw_line((234, 157), (234, 383), color=(0.6, 0.6, 0.6), width=1)      # the grid's divider
    page.draw_line((73, 269), (384, 269), color=(0.6, 0.6, 0.6), width=1)
    for x, t in ((80, "Gross Revenue"), (246, "Net Revenue")):                  # a word space or so apart
        page.insert_text((x, 180), t, fontsize=20)
    for x, t in ((144, "28%"), (302, "14%")):
        page.insert_text((x, 220), t, fontsize=22)
    for x, t in ((115, "EBITDA"), (292, "PAT")):
        page.insert_text((x, 312), t, fontsize=22)
    for x, t in ((144, "26%"), (302, "27%")):
        page.insert_text((x, 350), t, fontsize=22)
    page.insert_text((60, 480), "Robust performance by Group companies across the quarter", fontsize=16)
    return doc


def test_words_either_side_of_a_drawn_divider_are_two_cells_and_each_tile_reads_label_value():
    p = pdf.read_pages(_tile_grid(), [0])[0]
    assert any(abs(d[0] - 234) < 2 for d in p.dividers)
    els = layout.analyse_page(p, set(), 16.0)
    texts = [" ".join(w.text for w in e.words) for e in els if isinstance(e, layout.TextEl)]
    stats = [" ".join(w.text for w in e.label + e.value) for e in els if isinstance(e, layout.StatEl)]
    every = texts + stats
    assert not any("Gross Revenue Net Revenue" in t for t in every), every
    # each label is followed by its own value before the other column's label
    flat = " | ".join(t for t in every)
    assert flat.index("Gross Revenue") < flat.index("28%") < flat.index("Net Revenue") < flat.index("14%"), flat


def test_a_label_beside_a_row_label_is_no_section_title():
    # two grids of tiles, each label centred over its value: "EBITDA" printed twice is a label,
    # and so is "PAT" set on its baseline beside it — never a section title cutting the grid
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((20, 45), "Key Highlights", fontsize=24)
    for x0, pat in ((0, "PAT"), (480, "PAT (bei)")):                # "PAT" itself is printed once
        for x, t, v in ((115, "EBITDA", "26%"), (292, pat, "27%")):
            page.insert_text((x0 + x, 312), t, fontsize=22)
            page.insert_text((x0 + x - 30, 350), v, fontsize=22)        # the value set left of its label
    page.insert_text((60, 480), "Robust performance by Group companies across the quarter", fontsize=16)
    p = pdf.read_pages(doc, [0])[0]
    els = layout.analyse_page(p, set(), 16.0)
    kinds = [(" ".join(w.text for w in e.words), e.kind) for e in els if isinstance(e, layout.TextEl)]
    assert ("PAT", "paragraph") in kinds and ("PAT", "heading") not in kinds, kinds
    assert ("EBITDA", "heading") not in kinds, kinds


def test_a_direction_mark_before_a_figure_is_the_figures_not_a_bullet():
    up = {"type": "paragraph", "runs": [{"t": "▲"}, {"f": "p8f2"}]}
    assert story.bullet_runs(up) is None
    down = {"type": "paragraph", "runs": [{"t": "▼"}, {"t": "14%"}]}
    assert story.bullet_runs(down) is None
    point = {"type": "paragraph", "runs": [{"t": "▪"}, {"t": "Sharp input cost increase"}]}
    assert story.bullet_runs(point) == [{"t": "Sharp input cost increase"}]


def _pic(id_, box, title=None):
    meta = {}
    if title is not None:
        meta["title"] = Element(f"{id_}t", "text", (box[0], box[1] - 30, box[2], box[1] - 2), text=title, html=title,
                                size=16.0, safe=True, lines=1)
    return Element(id_, "picture", box, meta=meta)


def test_a_picture_with_its_own_title_is_never_merged_with_the_pictures_beside_it():
    hands, people = _pic("p3", (188, 130, 262, 204)), _pic("p21", (333, 126, 441, 217), "High quality Talent Pool")
    assert web_layout._apart([hands, people])
    secs = web_layout._Builder([hands, people]).flow([hands, people])
    assert [s["picture"] for s in secs if s["type"] == "picture"] == ["p3", "p21"], secs
    # untitled pictures set together are still one picture
    a, b = _pic("p1", (10, 10, 100, 100)), _pic("p2", (105, 10, 200, 100))
    assert not web_layout._apart([a, b])


def test_a_small_label_tucked_inside_a_big_numbers_box_stays_its_own_word():
    from app.render import pages
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.insert_text((100, 200), "275", fontsize=30)
    page.insert_text((136, 199), "districts", fontsize=8)          # set inside the number's line box
    num = next(w for w in pdf.text_layer_words(page)[0] if w.text == "275")
    fig = {"id": "p1f1", "raw": "275", "kind": "number", "value": 275, "status": "active",
           "source": {"page": 1, "bbox": list(num.bbox)}}
    ps = pages.page_pieces(page, {"figures": {"p1f1": fig}}, 1)
    assert [p.text for p in ps if p.fid == "p1f1"] == ["275"]
    assert "districts" in " ".join(p.text for p in ps if p.fid is None)


def _notes() -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.insert_text((31, 90), "1.", fontsize=9)
    page.insert_text((50, 90), "The unaudited Consolidated Financial Results were reviewed by the Audit", fontsize=9)
    page.insert_text((50, 100), "Committee, and approved by the Board of Directors of the Company.", fontsize=9)
    page.insert_text((31, 125), "2.", fontsize=9)
    page.insert_text((50, 125), "10,48,850 Ordinary Shares of Rs. 1 each were issued and allotted under the", fontsize=9)
    page.insert_text((50, 135), "Company's Employee Stock Option Scheme during the quarter.", fontsize=9)
    page.insert_text((31, 160), "3.", fontsize=9)
    page.insert_text((50, 160), "This statement is as per Regulation 33 of the Listing Regulations.", fontsize=9)
    page.insert_text((31, 236), "#", fontsize=4.4)                                    # a raised note mark
    page.insert_text((33.5, 238), " The figures for the preceding 3 months are the balancing figures.", fontsize=6.6)
    page.insert_text((47, 200), "(4)", fontsize=7)                                     # a tab to its text
    page.insert_text((77, 200), "The business groups comprise the following segments of the", fontsize=7)
    page.insert_text((77, 209), "Company, as reported to the Board.", fontsize=7)
    return doc


def test_a_numbered_notes_lines_are_one_paragraph_with_its_number():
    p = pdf.read_pages(_notes(), [0])[0]
    els = layout.analyse_page(p, set(), 9.0)
    texts = [" ".join(w.text for w in e.words) for e in els if isinstance(e, layout.TextEl)]
    assert any(t.startswith("1. The unaudited") and t.endswith("of the Company.") for t in texts), texts
    assert any(t.startswith("2. 10,48,850 Ordinary Shares") and t.endswith("during the quarter.") for t in texts), texts
    assert not any(t in ("2.", "3.", "(4)") for t in texts), texts
    assert any(t.startswith("(4) The business groups") and t.endswith("to the Board.") for t in texts), texts
    assert any(t.startswith("# The figures for the preceding") for t in texts) and "#" not in texts, texts


def test_a_spreads_running_header_repeats_on_its_own_beside_a_changing_chapter_name():
    def page(n: int, chapter: str) -> pdf.PageData:
        ws, x = [], 44.0
        for t in "ITC Sustainability Report 2026".split():
            ws.append(pdf.Word(t, (x, 34, x + 6 * len(t), 44), 1.0, 9.0))
            x += 6 * len(t) + 3
        ws.append(pdf.Word(chapter, (857, 35, 857 + 6 * len(chapter), 44), 1.0, 9.0))
        ws += [pdf.Word(f"Body{k}", (44 + 60 * k, 300, 94 + 60 * k, 312), 1.0, 11.0) for k in range(5)]
        return pdf.PageData(n, 1191.0, 842.0, "text_layer", ws, "usable text layer")
    pages = [page(1, "Introduction"), page(2, "Introduction"), page(3, "Approach"), page(4, "Economic"),
             page(5, "Environmental"), page(6, "Social")]
    out = layout.header_footer_words(pages)
    for p in pages:
        header = [w for w in p.words if w.bbox[1] == 34]
        assert all(id(w) in out[p.number] for w in header), p.number
        assert not any(id(w) in out[p.number] for w in p.words if w.text.startswith("Body"))


def test_a_number_on_a_justified_line_is_a_word_of_its_sentence():
    line, x = [], 34.0
    for t in "Chief Executive Officer in February 2017 and".split():
        w = 5.0 * len(t)
        line.append(pdf.Word(t, (x, 213, x + w, 224), 1.0, 9.5))
        x += w + 12.5                                  # every space stretched alike, past a type size
    assert len(layout.split_segments(line, 20.9)) == 1
    row, x = [], 34.0                                  # a table's row of values, set evenly: cells
    for t in ("Revenue", "120", "135", "150", "171"):
        row.append(pdf.Word(t, (x, 300, x + 5.0 * len(t), 311), 1.0, 9.5))
        x += 5.0 * len(t) + 12.5
    assert len(layout.split_segments(row, 20.9)) > 1


def test_a_dash_opening_a_wrapped_line_carries_on_the_sentence_above():
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=500)
    lines = ["The sustainability data in this Report is", "excerpted from the Report & Accounts, audited",
             "by independent External Auditors stated here", "- Messrs. S R B C & CO LLP. ITC has also"]
    for k, t in enumerate(lines):
        page.insert_text((40, 100 + 12 * k), t, fontsize=9)
    page.insert_text((40, 200), "Key initiatives:", fontsize=9)
    page.insert_text((40, 212), "- Water stewardship across sites", fontsize=9)
    page.insert_text((40, 224), "- Climate smart agriculture", fontsize=9)
    p = pdf.read_pages(doc, [0])[0]
    texts = [" ".join(w.text for w in e.words) for e in layout.analyse_page(p, set(), 9.0) if isinstance(e, layout.TextEl)]
    assert any("External Auditors stated here - Messrs." in t for t in texts), texts
    assert not any("Key initiatives: - Water" in t for t in texts), texts

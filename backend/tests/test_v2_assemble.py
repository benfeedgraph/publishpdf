"""v2 assemble + verify (v2/SPEC.md), on hand-made labelled pages; no network, no PDF.

The demo fixture (tests/fixtures/v2/{pieces,labelled}/demo) is eight pages:
  p1 title "Annual Results", a paragraph cut mid-sentence     p5 title "Note 9 Investments", a table
  p2 no title: the sentence goes on; a list 1-3               p6 no title: the table goes on, header printed again
  p3 the same title (contd.): the list goes on 4-5; a chart   p7 no title: the table goes on, no header; a footnote
  p4 no title: the chart's source line, a paragraph           p8 a line ending the note, then the new title "Outlook"
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from app.v2.assemble import assemble, same_title
from app.v2.verify import elements, runs_text, verify

FIX = Path(__file__).parent / "fixtures" / "v2"
META = {"company": "Demo", "currency": "INR", "reporting_unit": "₹ crore"}


def _load(kind: str, stem: str = "demo") -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((FIX / kind / stem).glob("p*.json"))]


@pytest.fixture(scope="module")
def demo():
    pieces, labels = _load("pieces"), _load("labelled")
    return pieces, labels, assemble(pieces, labels, META)


def _check(report: dict, key: str) -> dict:
    return next(c for c in report["checks"] if c["key"] == key)


def _text(doc: dict, runs: list[dict]) -> str:
    return runs_text(runs, doc["figures"])


def _blocks(doc: dict, typ: str) -> list[dict]:
    return [b for s in doc["sections"] for b in s["blocks"] if b["type"] == typ]


# ------------------------------------------------------------------ tiny pages built in the test


def _page(n: int, title: str | None, lines: list[str], *, body: str = "paragraph") -> tuple[dict, dict]:
    pieces, blocks, k, y = [], [], 0, 40.0
    title_ids = []
    if title:
        k += 1
        pieces.append({"id": f"p{n}-t{k}", "text": title, "bbox": [50, y, 50 + 9 * len(title), y + 20], "size": 18, "bold": True})
        title_ids = [f"p{n}-t{k}"]
        blocks.append({"type": "heading", "level": 2, "ids": title_ids})
        y += 40
    for line in lines:
        k += 1
        pieces.append({"id": f"p{n}-t{k}", "text": line, "bbox": [50, y, 50 + 5 * len(line), y + 12], "size": 10})
        blocks.append({"type": body, "ids": [f"p{n}-t{k}"]})
        y += 20
    return ({"page": n, "width": 600, "height": 800, "pieces": pieces},
            {"page": n, "page_title": title, "title_ids": title_ids, "blocks": blocks})


def _doc(pages: list[tuple[dict, dict]]) -> tuple[list, list, dict]:
    pieces, labels = [p for p, _ in pages], [lb for _, lb in pages]
    return pieces, labels, assemble(pieces, labels, META)


# ------------------------------------------------------------------ sections


def test_sections_of_the_demo(demo):
    _, _, doc = demo
    got = [(s["pages"], s["heading_text"]) for s in doc["sections"]]
    assert got == [([1, 2, 3, 4], "Annual Results"), ([5, 6, 7, 8], "Note 9 Investments"), ([8], "Outlook")]
    joins = {p["page"]: p["join"] for p in doc["pages"]}
    assert joins == {1: "first", 2: "no_title", 3: "same_title", 4: "no_title", 5: "new_title", 6: "no_title",
                     7: "no_title", 8: "split"}


def test_a_new_title_starts_a_section_and_an_untitled_page_joins():
    _, _, doc = _doc([_page(1, "Overview", ["One."]), _page(2, None, ["Two."]), _page(3, "Strategy", ["Three."])])
    assert [s["pages"] for s in doc["sections"]] == [[1, 2], [3]]
    assert [s["heading_text"] for s in doc["sections"]] == ["Overview", "Strategy"]


def test_an_untitled_page_the_labels_call_a_topic_of_its_own_is_its_own_section():
    # (label.apply_no_title: no title printed, the first read saying a new topic starts) a section of its
    # own with no heading (the site names it by its page); an untitled page without that note still joins
    p3 = _page(3, None, ["Four."])
    p3[1]["new_topic"] = True
    pieces, labels, doc = _doc([_page(1, "Overview", ["One."]), _page(2, None, ["Two."]), p3, _page(4, "Strategy", ["Five."])])
    assert [(s["pages"], s["heading_text"]) for s in doc["sections"]] == \
        [([1, 2], "Overview"), ([3], ""), ([4], "Strategy")]
    assert {p["page"]: p["join"] for p in doc["pages"]}[3] == "new_topic"
    assert doc["sections"][1]["slug"] == "page-3"
    assert verify(doc, pieces, labels)["pass"]


def test_a_first_page_with_no_title_is_named_by_its_heading():
    p1 = _page(1, None, ["Dated today."])
    p1[0]["pieces"].append({"id": "p1-t9", "text": "Results", "bbox": [50, 10, 120, 30], "size": 20})
    p1[1]["blocks"].insert(0, {"type": "heading", "level": 1, "ids": ["p1-t9"]})
    pieces, labels, doc = _doc([p1, _page(2, "Strategy", ["Two."])])
    assert [(s["pages"], s["heading_text"], s["heading_ids"]) for s in doc["sections"]] == \
        [([1], "Results", ["p1-t9"]), ([2], "Strategy", ["p2-t1"])]
    assert verify(doc, pieces, labels)["pass"]


def test_only_consecutive_pages_join():
    # the same title again after another topic is a new section, never a jump back
    _, _, doc = _doc([_page(1, "Overview", ["One."]), _page(2, "Strategy", ["Two."]), _page(3, "Overview", ["Three."])])
    assert [s["pages"] for s in doc["sections"]] == [[1], [2], [3]]
    for s in doc["sections"]:
        assert s["pages"] == list(range(s["pages"][0], s["pages"][-1] + 1))


def test_the_same_title_again_joins():
    _, _, doc = _doc([_page(1, "Notes to accounts", ["One."]), _page(2, "Notes to accounts (contd.)", ["Two."]),
                      _page(3, "NOTES TO ACCOUNTS", ["Three."]), _page(4, "Notes to accounts and more", ["Four."])])
    assert [s["pages"] for s in doc["sections"]] == [[1, 2, 3], [4]]
    # the repeated title is kept, as the quiet page marker's text
    markers = [b for b in doc["sections"][0]["blocks"] if b["type"] == "page_marker"]
    assert [m["page"] for m in markers] == [1, 2, 3]
    assert markers[1]["title"]["ids"] == ["p2-t1"]


def test_same_title_rule():
    assert same_title("Note 9 Investments", "Note 9 Investments (Continued)")
    assert same_title("Notes to accounts", "notes to accounts contd.")
    assert not same_title("Outlook remains strong.", "Outlook remains weak.")
    assert not same_title("Segment results", "Segment results Agri business")


def test_only_a_true_continuation_goes_back_before_a_new_title(demo):
    _, _, doc = demo
    s2, s3 = doc["sections"][1], doc["sections"][2]
    note = next(b for b in s2["blocks"] if "p8-t1" in b["ids"])
    assert note["ids"] == ["p7-t7", "p8-t1"] and note["breaks"][0]["page"] == 8     # p7's footnote, carried on
    assert "p8-t3" in [i for b in s3["blocks"] for i in b["ids"]]
    assert s3["blocks"][0] == {**s3["blocks"][0], "type": "page_marker", "page": 8, "again": True}


def test_text_above_a_new_title_that_does_not_carry_on_stays_on_its_page():
    p1 = _page(1, "Overview", ["Revenue grew."])
    p2 = _page(2, "Strategy", ["Two."])
    p2[0]["pieces"].append({"id": "p2-t9", "text": "A tagline set above the title.", "bbox": [50, 5, 200, 15], "size": 10})
    p2[1]["blocks"].insert(0, {"type": "paragraph", "ids": ["p2-t9"]})
    pieces, labels, doc = _doc([p1, p2])
    assert [s["pages"] for s in doc["sections"]] == [[1], [2]]
    assert "p2-t9" in [i for b in doc["sections"][1]["blocks"] for i in b["ids"]]
    assert _check(verify(doc, pieces, labels), "own_title")["pass"]


def test_a_top_line_set_like_the_titles_is_the_page_title():
    pages = [_page(n, f"Topic {chr(64 + n)}", ["Body."]) for n in range(1, 4)]
    p4 = _page(4, "A mid-page heading", ["Body."])
    for p in p4[0]["pieces"]:                       # the labelled title sits mid-page
        p["bbox"] = [p["bbox"][0], p["bbox"][1] + 200, p["bbox"][2], p["bbox"][3] + 200]
    p4[0]["pieces"].append({"id": "p4-t9", "text": "Topic D", "bbox": [50, 40, 113, 60], "size": 18, "bold": True})
    p4[1]["blocks"].insert(0, {"type": "paragraph", "ids": ["p4-t9"]})
    for pg in pages + [p4]:
        for p in pg[0]["pieces"]:
            p.setdefault("bold", p.get("size") == 18)
    pieces, labels, doc = _doc(pages + [p4])
    assert [s["heading_text"] for s in doc["sections"]] == ["Topic A", "Topic B", "Topic C", "Topic D"]
    info = doc["pages"][3]
    assert (info["title_source"], info["title_ids"], info["model_title_ids"]) == ("top_line", ["p4-t9"], ["p4-t1"])
    heads = [b for b in doc["sections"][3]["blocks"] if b["type"] == "heading"]
    assert [h["ids"] for h in heads] == [["p4-t1"]]              # the labelled title, now a subheading
    assert verify(doc, pieces, labels)["pass"]


def test_a_small_top_line_above_a_large_title_is_not_the_title():
    pages = [_page(n, f"Topic {chr(64 + n)}", ["Body."]) for n in range(1, 4)]
    p4 = _page(4, "A large headline", ["Body."])
    p4[0]["pieces"][0].update(bbox=[50, 300, 400, 340], size=36)       # the labelled title: large, mid-page
    p4[0]["pieces"].append({"id": "p4-t9", "text": "Running label", "bbox": [50, 40, 113, 60], "size": 18, "bold": True})
    p4[1]["blocks"].insert(0, {"type": "label", "ids": ["p4-t9"]})
    for pg in pages:
        for p in pg[0]["pieces"]:
            p.setdefault("bold", p.get("size") == 18)
    p4[0]["pieces"][0]["bold"] = True
    _, _, doc = _doc(pages + [p4])
    assert doc["sections"][3]["heading_text"] == "A large headline"
    assert doc["pages"][3]["title_source"] == "model"


def test_a_line_set_apart_from_the_title_is_its_own_heading():
    pg = _page(1, "Global growth moderating", ["Body."])
    pg[0]["pieces"][0].update(size=24, bold=True)
    pg[0]["pieces"].append({"id": "p1-t9", "text": "Home market resilient", "bbox": [500, 42, 640, 60], "size": 20, "bold": True})
    pg[1]["title_ids"] = ["p1-t1", "p1-t9"]
    pg[1]["page_title"] = "Global growth moderating Home market resilient"
    pg[1]["blocks"][0]["ids"] = ["p1-t1", "p1-t9"]
    pieces, labels, doc = _doc([pg])
    assert doc["sections"][0]["heading_text"] == "Global growth moderating"
    assert doc["pages"][0]["title_source"] == "trimmed"
    assert [b["ids"] for b in doc["sections"][0]["blocks"] if b["type"] == "heading"] == [["p1-t9"]]
    assert verify(doc, pieces, labels)["pass"]


def _note_table_page(n: int, header: list[tuple[str, float]], rows: list[list[list[tuple[str, float]]]]) -> tuple[dict, dict]:
    pieces, labels = _page(n, "Notes to accounts", [])
    k, cells = 10, []
    for y, line in [(100, [[h] for h in header])] + [(120 + 16 * i, r) for i, r in enumerate(rows)]:
        out = []
        for cell in line:
            ids = []
            for txt, x in cell:
                k += 1
                pieces["pieces"].append({"id": f"p{n}-t{k}", "text": txt, "bbox": [x, y, x + 5 * len(txt), y + 10]})
                ids.append(f"p{n}-t{k}")
            out.append(ids)
        cells.append(out)
    labels["blocks"].append({"type": "table", "header_rows": [cells[0]], "rows": cells[1:]})
    return pieces, labels


def test_a_table_whose_next_page_cuts_its_cells_otherwise_is_still_one_table():
    # page 1 prints the note's name over the name column; page 2 leaves that header out, sits 17pt to the
    # right (a facing page), and its label runs the face value into the next column's cell
    p1 = _note_table_page(1, [("9. Investments", 40), ("Face Value", 275), ("As at 31st March 2026", 340),
                              ("As at 31st March 2025", 450)],
                          [[[("Bond A", 40)], [("100", 280)], [("38.93", 400)], [("37.10", 510)]]])
    p2 = _note_table_page(2, [("Face Value", 292), ("As at 31st March 2026", 357), ("As at 31st March 2025", 467)],
                          [[[("Bond B", 57)], [("1,00,000", 297), ("250.00", 417)], [("240.00", 527)]]])
    pieces, labels, doc = _doc([p1, p2])
    tables = _blocks(doc, "table")
    assert len(tables) == 1 and [g["page"] for g in tables[0]["page_groups"]] == [1, 2]
    row = tables[0]["page_groups"][1]["rows"][0]["cells"]
    assert [_text(doc, c["runs"]) for c in row] == ["Bond B", "1,00,000", "250.00", "240.00"]
    head = tables[0]["page_groups"][1]["header_rows"][0]
    assert [(c["colspan"], _text(doc, c["runs"])) for c in head] == \
        [(1, ""), (1, "Face Value"), (1, "As at 31st March 2026"), (1, "As at 31st March 2025")]
    assert verify(doc, pieces, labels)["pass"]


def test_a_header_printed_in_other_rows_is_the_same_header():
    # page 1 sets the header in two rows ("As at 2026" over "Number"), page 2 in one row of the same words
    def page(n: int, header: list[list[str]], title: str | None) -> tuple[dict, dict]:
        pieces, labels = _page(n, title, [])
        k, hdr = 10, []
        for y, row in enumerate(header):
            cells = []
            for c, txt in enumerate(row):
                k += 1
                if txt:
                    pieces["pieces"].append({"id": f"p{n}-t{k}", "text": txt, "bbox": [50 + 150 * c, 80 + 12 * y, 140 + 150 * c, 90 + 12 * y]})
                cells.append([f"p{n}-t{k}"] if txt else [])
            hdr.append(cells)
        body = []
        for c, txt in enumerate(["Bond", "10", "9"]):
            k += 1
            pieces["pieces"].append({"id": f"p{n}-t{k}", "text": txt, "bbox": [50 + 150 * c, 120, 90 + 150 * c, 130]})
            body.append([f"p{n}-t{k}"])
        labels["blocks"].append({"type": "table", "header_rows": hdr, "rows": [body]})
        return pieces, labels
    pieces, labels, doc = _doc([page(1, [["", "As at 2026", "As at 2025"], ["", "Number", "Number"]], "Note 9"),
                                page(2, [["", "As at 2026 Number", "As at 2025 Number"]], None)])
    assert [len(t["page_groups"]) for t in _blocks(doc, "table")] == [2]


def _two_column_header_page(head: str, words: list[tuple[str, float, float]]) -> tuple[dict, dict]:
    # one header line set over two figure columns (x 117-156 and 221-259), as the label's
    # header_spans gives it: the line starts a cell spanning both columns
    pieces, labels = _page(1, "Segment", [])
    x0, x1 = words[0][1], words[-1][2]
    pieces["pieces"].append({"id": "p1-t10", "text": head, "bbox": [x0, 100, x1, 112], "size": 10,
                             "words": [{"text": t, "bbox": [a, 100, b, 112]} for t, a, b in words]})
    rows = []
    for k, (name, v1, v2) in enumerate([("Revenue:", "+16%", "+19%"), ("Results:", "+28%", "+31%")]):
        y = 130 + 20 * k
        ids = [f"p1-t{20 + 3 * k + j}" for j in range(3)]
        for pid, txt, (a, b) in zip(ids, (name, v1, v2), ((28, 94), (117, 156), (221, 259))):
            pieces["pieces"].append({"id": pid, "text": txt, "bbox": [a, y, b, y + 12], "size": 10})
        rows.append([[i] for i in ids])
    labels["blocks"].append({"type": "table", "header_rows": [[[], ["p1-t10"], []]], "rows": rows,
                             "header_spans": [[0, 1, 2]]})
    return pieces, labels


def test_a_header_line_whose_words_stand_over_two_columns_heads_each_column():
    page = _two_column_header_page("Standalone Consolidated", [("Standalone", 100, 170), ("Consolidated", 178, 280)])
    pieces, labels, doc = _doc([page])
    (table,) = _blocks(doc, "table")
    head = table["page_groups"][0]["header_rows"][0]
    assert [(c["colspan"], _text(doc, c["runs"])) for c in head] == [(1, ""), (1, "Standalone"), (1, "Consolidated")]
    assert table["col_labels"] == ["", "Standalone", "Consolidated"]
    report = verify(doc, pieces, labels)
    assert _check(report, "ids")["pass"] and _check(report, "words")["pass"] and _check(report, "tables")["pass"]


def test_a_header_centred_over_two_columns_with_a_word_over_the_gap_spans_both():
    page = _two_column_header_page("Year ended 2026", [("Year", 120, 150), ("ended", 160, 200), ("2026", 225, 255)])
    pieces, labels, doc = _doc([page])
    (table,) = _blocks(doc, "table")
    head = table["page_groups"][0]["header_rows"][0]
    assert [(c["colspan"], _text(doc, c["runs"])) for c in head] == [(1, ""), (2, "Year ended 2026")]
    assert verify(doc, pieces, labels)["pass"]


def test_two_columns_headers_the_text_layer_joined_into_one_line_head_each_column():
    # "6 Months" over the first column, "Twelve Months" over the second, set wider than the figures
    # ("Twelve" over the gap between them) and joined into one line: cut at their wide gap
    page = _two_column_header_page("6 Months Twelve Months", [("6", 117, 121), ("Months", 124, 150),
                                                              ("Twelve", 200, 228), ("Months", 231, 262)])
    pieces, labels, doc = _doc([page])
    (table,) = _blocks(doc, "table")
    head = table["page_groups"][0]["header_rows"][0]
    assert [(c["colspan"], _text(doc, c["runs"])) for c in head] == [(1, ""), (1, "6 Months"), (1, "Twelve Months")]
    assert table["col_labels"] == ["", "6 Months", "Twelve Months"]
    assert verify(doc, pieces, labels)["pass"]


def test_a_header_over_two_columns_with_its_words_evenly_spaced_spans_both():
    # (a word gap over the gap between the columns, no wider than the line's other gaps: one header)
    page = _two_column_header_page("As at 31st March 2026", [("As", 112, 125), ("at", 130, 140), ("31st", 145, 170),
                                                             ("March", 175, 215), ("2026", 220, 262)])
    pieces, labels, doc = _doc([page])
    head = _blocks(doc, "table")[0]["page_groups"][0]["header_rows"][0]
    assert [(c["colspan"], _text(doc, c["runs"])) for c in head] == [(1, ""), (2, "As at 31st March 2026")]


def test_charts_keep_the_area_they_are_cut_from(demo):
    _, _, doc = demo
    chart = _blocks(doc, "chart")[0]
    assert chart["crop_bbox"] == [100.0, 300.0, 500.0, 517.0] and chart["cut"] is True   # its drawing and the words on it


def test_a_title_repeated_at_the_same_place_is_flagged():
    pages = [_page(n, "Notes to accounts", ["Body."]) for n in range(1, 5)]
    pieces, labels, doc = _doc(pages)
    report = verify(doc, pieces, labels)
    assert report["pass"]                                    # a warning, not a failure
    assert "pages 1-4" in _check(report, "pages")["warnings"][0]


def test_a_figures_text_from_another_page_fails_verify(demo):
    pieces, labels, doc = demo
    report = verify(doc, pieces, labels)
    assert _check(report, "figure_text")["pass"] and _check(report, "figure_text")["review"] == 0
    bad = copy.deepcopy(doc)
    chart = _blocks(bad, "chart")[0]
    para = bad["sections"][0]["blocks"][-1]                # page 4's paragraph, not a marked continuation
    chart["texts"] = [{"runs": para["runs"], "ids": para["ids"]}]
    assert not _check(verify(bad, pieces, labels), "figure_text")["pass"]


def test_a_figures_text_far_from_it_is_listed_for_review():
    pieces, labels, _ = _doc([_page(1, "Sales", [])])
    pieces[0]["pieces"] += [{"id": "p1-d1", "bbox": [100, 100, 300, 200]}, {"id": "p1-t5", "text": "Source: filings", "bbox": [100, 700, 180, 710]}]
    labels[0]["blocks"].append({"type": "chart", "chart_kind": "bar_vertical", "ids": ["p1-d1"], "note_ids": ["p1-t5"], "points": []})
    doc = assemble(pieces, labels, META)
    fig = _check(verify(doc, pieces, labels), "figure_text")
    assert fig["pass"] and fig["review"] == 1 and "away from its area" in fig["warnings"][0]
    assert _blocks(doc, "chart")[0]["crop_bbox"] == [100.0, 100.0, 300.0, 200.0]      # a far note doesn't stretch it


def test_a_title_labelled_with_the_chart_below_the_next_goes_over_its_own():
    pieces, labels, _ = _doc([_page(1, "Two charts", [])])
    pieces[0]["pieces"] += [{"id": "p1-t5", "text": "Inflation rising", "bbox": [50, 80, 150, 92]},
                            {"id": "p1-i1", "bbox": [50, 100, 300, 180]}, {"id": "p1-i2", "bbox": [50, 200, 300, 280]}]
    labels[0]["blocks"] += [{"type": "chart", "chart_kind": "line", "ids": ["p1-i1"], "points": []},
                            {"type": "chart", "chart_kind": "line", "title_ids": ["p1-t5"], "ids": ["p1-i2"], "points": []}]
    doc = assemble(pieces, labels, META)
    first, second = _blocks(doc, "chart")
    assert first["title"]["ids"] == ["p1-t5"] and "title" not in second     # the title goes over its own picture
    fig = _check(verify(doc, pieces, labels), "figure_text")
    assert fig["pass"] and any("chart title moved" in w for w in fig["warnings"])


def test_a_frame_around_other_blocks_is_not_part_of_a_charts_crop():
    pieces, labels, _ = _doc([_page(1, "Panel", ["A list item beside the chart."])])
    pieces[0]["pieces"] += [{"id": "p1-d1", "bbox": [20, 60, 580, 400]}, {"id": "p1-i1", "bbox": [300, 120, 560, 300]}]
    labels[0]["blocks"].append({"type": "chart", "chart_kind": "bar_vertical", "ids": ["p1-i1", "p1-d1"], "points": []})
    doc = assemble(pieces, labels, META)
    chart = _blocks(doc, "chart")[0]
    assert chart["crop_bbox"] == [300.0, 120.0, 560.0, 300.0] and chart["source"]["bbox"] == [300.0, 120.0, 560.0, 300.0]
    assert "p1-d1" in chart["ids"]                         # still its own piece, used once


def test_text_labelled_running_but_not_repeated_is_shown_in_its_place(demo):
    pieces, labels, doc = demo
    hidden = _check(verify(doc, pieces, labels), "hidden_text")
    assert hidden["pass"] and hidden["total"] == 8 and hidden["review"] == 0    # the demo's page numbers, at each foot
    labels = copy.deepcopy(labels)
    labels[0]["blocks"][2]["type"] = "header_footer"         # p1's paragraph labelled a running line
    labels[3]["blocks"][1]["type"] = "header_footer"         # p4's last paragraph too
    doc = assemble(pieces, labels, META)
    shown = [b for s in doc["sections"] for b in s["blocks"] if b.get("unhidden")]
    assert [(b["ids"], b["type"], b.get("role")) for b in shown] == \
        [(["p1-t2", "p1-t3", "p2-t1"], "paragraph", "paragraph"), (["p4-t2"], "paragraph", "paragraph")]
    assert doc["sections"][0]["blocks"][1]["ids"][0] == "p1-t2"          # in its place, right after the page marker
    report = verify(doc, pieces, labels)
    hidden = _check(report, "hidden_text")
    assert report["pass"] and hidden["review"] == 2 and "shown although labelled header_footer" in hidden["warnings"][0]
    bad = copy.deepcopy(doc)                                 # hidden after all: fails
    bad["pages"][0]["header_footer_ids"] += ["p1-t2"]
    para = next(b for b in bad["sections"][0]["blocks"] if b.get("unhidden"))
    para["ids"].remove("p1-t2")
    assert not _check(verify(bad, pieces, labels), "hidden_text")["pass"]


def test_a_note_at_the_foot_labelled_running_is_shown_as_a_footnote():
    p1 = _page(1, "Topic", ["Body text."])
    p1[0]["pieces"].append({"id": "p1-t9", "text": "^ A note on the figures above.", "bbox": [50, 740, 250, 750], "size": 8})
    p1[1]["blocks"].append({"type": "header_footer", "ids": ["p1-t9"]})
    pieces, labels, doc = _doc([p1, _page(2, "Other", ["More."])])
    note = [b for b in doc["sections"][0]["blocks"] if b.get("unhidden")]
    assert [(b["ids"], b["role"]) for b in note] == [(["p1-t9"], "footnote")]
    assert verify(doc, pieces, labels)["pass"]


def test_a_running_line_may_be_hidden():
    pages = []
    for n in range(1, 3):
        pg = _page(n, f"Topic {n}", ["Body."])
        pg[0]["pieces"].append({"id": f"p{n}-t9", "text": f"Annual Report 2026 | Page {n}", "bbox": [50, 770, 200, 780]})
        pg[1]["blocks"].append({"type": "header_footer", "ids": [f"p{n}-t9"]})
        pages.append(pg)
    pieces, labels, doc = _doc(pages)
    assert _check(verify(doc, pieces, labels), "hidden_text")["pass"]


def test_a_running_line_turned_with_a_landscape_page_may_be_hidden():
    p1 = _page(1, "Topic one", ["Body."])
    p1[0]["pieces"].append({"id": "p1-t9", "text": "Company Name", "bbox": [62, 780, 120, 790]})
    p1[1]["blocks"].append({"type": "header_footer", "ids": ["p1-t9"]})
    p2 = _page(2, "Topic two", ["Body."])
    p2[0].update(width=800, height=600)
    p2[0]["pieces"].append({"id": "p2-t9", "text": "Company Name", "bbox": [10, 62, 22, 120]})
    p2[1]["blocks"].append({"type": "header_footer", "ids": ["p2-t9"]})
    pieces, labels, doc = _doc([p1, p2])
    assert _check(verify(doc, pieces, labels), "hidden_text")["pass"]


def test_a_heading_shown_out_of_its_pages_order_fails_verify(demo):
    pieces, labels, doc = demo
    bad = copy.deepcopy(doc)
    blocks = bad["sections"][2]["blocks"]                  # page 8: marker, paragraph, image, paragraph, tiles
    blocks.insert(1, blocks.pop(3))
    words = _check(verify(bad, pieces, labels), "words")
    assert not words["pass"] and any("though the page sets it before" in p for p in words["problems"])


def test_page_content_under_another_pages_title_fails_verify(demo):
    pieces, labels, doc = demo
    assert _check(verify(doc, pieces, labels), "own_title")["pass"]
    bad = copy.deepcopy(doc)
    para = next(b for b in bad["sections"][2]["blocks"] if b["type"] == "paragraph")
    bad["sections"][2]["blocks"].remove(para)
    bad["sections"][1]["blocks"].append(para)              # page 8's text under page 5's title
    own = _check(verify(bad, pieces, labels), "own_title")
    assert not own["pass"] and "under page 5's title" in own["problems"][0]


# ------------------------------------------------------------------ continuations


def test_a_table_over_three_pages_is_one_table(demo):
    _, _, doc = demo
    tables = _blocks(doc, "table")
    assert len(tables) == 1
    t = tables[0]
    assert [g["page"] for g in t["page_groups"]] == [5, 6, 7]
    heads = [[[_text(doc, c["runs"]) for c in r] for r in g["header_rows"]] for g in t["page_groups"]]
    assert heads[0] == heads[1] == [["Particulars", "2026", "2025"]]
    assert heads[2] == [] and t["page_groups"][2]["repeat_header"] is True   # not printed on p7: the first group's is shown
    labels = [_text(doc, r["cells"][0]["runs"]) for g in t["page_groups"] for r in g["rows"]]
    assert labels == ["Quoted equity", "Mutual funds", "Bonds", "Debentures", "Total investments"]
    # the cells' figures know their column and the table's unit (its caption on p5)
    f = doc["figures"][t["page_groups"][1]["rows"][0]["cells"][1]["runs"][0]["f"]]
    assert (f["raw"], f["col_label"], f["unit"], f["table_id"], f["source"]["page"]) == ("300", "2026", "crore", t["id"], 6)


def _table_page(n: int, title: str | None, header: list[str], row: list[str]) -> tuple[dict, dict]:
    pieces, labels = _page(n, title, [])
    cells = []
    for k, (y, words) in enumerate(((100, header), (120, row))):
        line = []
        for c, txt in enumerate(words):
            pid = f"p{n}-t{10 * (k + 1) + c}"
            pieces["pieces"].append({"id": pid, "text": txt, "bbox": [50 + 150 * c, y, 100 + 150 * c, y + 12]})
            line.append([pid])
        cells.append(line)
    labels["blocks"].append({"type": "table", "header_rows": [cells[0]], "rows": [cells[1]]})
    return pieces, labels


def test_a_table_with_another_header_is_not_joined():
    _, _, doc = _doc([_table_page(1, "Statements", ["Item", "2026", "2025"], ["Sales", "10", "9"]),
                      _table_page(2, None, ["Item", "Q2", "Q1"], ["Sales", "4", "3"])])
    assert len(_blocks(doc, "table")) == 2
    _, _, doc = _doc([_table_page(1, "Statements", ["Item", "2026", "2025"], ["Sales", "10", "9"]),
                      _table_page(2, None, ["Item", "2026", "2025"], ["Costs", "4", "3"])])
    assert [len(t["page_groups"]) for t in _blocks(doc, "table")] == [2]


def test_a_table_with_a_header_of_its_own_over_other_columns_is_not_joined_when_the_labels_say_it_carries_on():
    # (the AR's p15 operating-lease table, then p16's depreciation table, labelled as carrying on: it
    # prints its own header over another number of columns, so it is a table of its own; the p15
    # table's header kept its column count, not padded to p16's)
    first = _table_page(1, "Property", ["Particulars", "Gross Block", "Net Block"], ["Land", "1.48", "1.48"])
    second = _table_page(2, None, ["Particulars", "Upto 2024", "For the year", "Upto 2025"], ["Land", "1", "2", "3"])
    second[1]["continues_previous"] = True
    second[1]["blocks"][-1]["continues_previous"] = True
    _, _, doc = _doc([first, second])
    assert [len(t["page_groups"]) for t in _blocks(doc, "table")] == [1, 1]
    # (a part with no header of its own, or the table's own header, still carries on when the labels say so)
    for head in ([], ["Particulars", "Gross Block", "Net Block"]):
        second = _table_page(2, None, head or ["x"], ["Buildings", "1.82", "0.75"])
        if not head:
            second[1]["blocks"][-1]["header_rows"] = []
        second[1]["continues_previous"] = True
        second[1]["blocks"][-1]["continues_previous"] = True
        _, _, doc = _doc([first, second])
        assert [len(t["page_groups"]) for t in _blocks(doc, "table")] == [2]


def test_a_sentence_cut_at_the_page_end_is_joined(demo):
    _, _, doc = demo
    para = doc["sections"][0]["blocks"][1]
    assert para["ids"] == ["p1-t2", "p1-t3", "p2-t1"]
    text = _text(doc, para["runs"])
    assert text.endswith("the margin expanded in the second half, ending the year at 18.5%.")
    brk = para["breaks"][0]
    assert brk["page"] == 2 and _text(doc, para["runs"][brk["at"]:]).startswith("second half")
    assert [p["page"] for p in para["parts"]] == [1, 2]


def test_a_finished_sentence_is_not_joined():
    _, _, doc = _doc([_page(1, "Overview", ["Revenue grew."]), _page(2, None, ["costs fell."])])
    paras = _blocks(doc, "paragraph")
    assert [p["ids"] for p in paras] == [["p1-t2"], ["p2-t1"]]


def test_a_numbered_list_counts_on(demo):
    _, _, doc = demo
    lists = _blocks(doc, "list")
    assert len(lists) == 1
    lst = lists[0]
    assert lst["ordered"] and lst["start"] == 1
    assert [_text(doc, i["marker"]) for i in lst["items"]] == ["1.", "2.", "3.", "4.", "5."]
    assert [i["page"] for i in lst["items"]] == [2, 2, 2, 3, 3]
    assert lst["items"][3]["page_start"]["page"] == 3        # the page marker sits at the break


def test_a_list_starting_mid_count_keeps_its_number():
    pg = _page(1, "Steps", ["7. Seventh", "8. Eighth"], body="paragraph")
    pg[1]["blocks"] = [pg[1]["blocks"][0], {"type": "list", "ordered": True, "items": [{"ids": ["p1-t2"]}, {"ids": ["p1-t3"]}]}]
    _, _, doc = _doc([pg])
    assert _blocks(doc, "list")[0]["start"] == 7


def test_a_charts_source_line_on_the_next_page_joins_it(demo):
    _, _, doc = demo
    chart = _blocks(doc, "chart")[0]
    assert [n["ids"] for n in chart["notes"]] == [["p4-t1"]]
    assert chart["notes"][0]["page_start"] == {"page": 4}
    assert "p4-t1" in chart["ids"]


# ------------------------------------------------------------------ charts and overlaps


def test_chart_points_are_figures(demo):
    _, _, doc = demo
    chart = _blocks(doc, "chart")[0]
    p1, p2 = chart["points"]
    f1, f2 = doc["figures"][p1["figure"]], doc["figures"][p2["figure"]]
    assert (p1["source"], f1["raw"], f1["method"], f1["source"]["page"]) == ("text_layer", "300", "text_layer", 3)
    assert (p2["source"], f2["raw"], f2["method"]) == ("picture", "345", "picture")
    assert [c["ids"] for c in chart["categories"]] == [["p3-t5"], ["p3-t6"]]      # the chart's own words
    assert chart["decor_ids"] == ["p3-d1", "p3-d2", "p3-d3"]


def test_numbers_on_a_chart_belong_to_the_chart():
    pieces, labels, _ = _doc([_page(1, "Sales", [])])
    pieces[0]["pieces"] += [{"id": "p1-d1", "bbox": [100, 100, 400, 300]}, {"id": "p1-t5", "text": "42%", "bbox": [200, 150, 230, 162]}]
    labels[0]["blocks"] += [{"type": "chart", "chart_kind": "bar_vertical", "ids": ["p1-d1"], "points": []},
                            {"type": "label", "ids": ["p1-t5"]}]
    doc = assemble(pieces, labels, META)
    chart = _blocks(doc, "chart")[0]
    assert [t["ids"] for t in chart["texts"]] == [["p1-t5"]]
    assert not _blocks(doc, "paragraph")
    assert doc["pages"][0]["moves"]


def test_text_on_a_photo_is_its_caption_and_a_picture_of_text_is_dropped(demo):
    _, _, doc = demo
    img = _blocks(doc, "image")
    assert len(img) == 1 and img[0]["images"][0]["id"] == "p8-i1"
    assert img[0]["caption"]["ids"] == ["p8-t4"] and img[0]["alt"] == "Our new plant"
    p8 = doc["pages"][7]
    assert p8["dropped"] == [{"ids": ["p8-i2"], "reason": "picture_of_text", "bbox": [320.0, 150.0, 560.0, 200.0]}]
    # its words stay, as text
    assert any(b["ids"] == ["p8-t5", "p8-t6"] for b in _blocks(doc, "paragraph"))


def test_shapes_and_running_lines_are_not_content(demo):
    _, _, doc = demo
    p1 = doc["pages"][0]
    assert p1["decoration_ids"] == ["p1-d1"] and p1["header_footer_ids"] == ["p1-t4"]
    assert p1["excluded_header_footer"][0]["ids"] == ["p1-t4"]       # its digit is not a missing figure


def test_kpi_tiles(demo):
    _, _, doc = demo
    tiles = _blocks(doc, "kpi_tiles")[0]["tiles"]
    assert [(_text(doc, t["value"]["runs"]), _text(doc, t["label"]["runs"])) for t in tiles] == \
        [("₹ 450 crore", "Capex planned"), ("12", "New stores")]


# ------------------------------------------------------------------ verify


def test_the_demo_passes_every_check(demo):
    pieces, labels, doc = demo
    report = verify(doc, pieces, labels)
    assert report["pass"], [c["problems"] for c in report["checks"] if not c["pass"]]
    assert [c["key"] for c in report["checks"]] == ["pages", "ids", "words", "charts", "tables", "figures", "own_title",
                                                    "figure_text", "hidden_text"]
    assert report["picture_values"] == [{"page": 3, "chart": _blocks(doc, "chart")[0]["id"], "label": "Q2", "series": None,
                                         "value": "345", "figure": _blocks(doc, "chart")[0]["points"][1]["figure"]}]
    assert _check(report, "tables")["total"] == 21


def test_a_doubled_id_fails_verify(demo):
    pieces, labels, _ = demo
    labels = copy.deepcopy(labels)
    labels[1]["blocks"][1]["ids"].append("p2-t3")         # p2-t3 is also the list's first item
    doc = assemble(pieces, labels, META)
    report = verify(doc, pieces, labels)
    ids = _check(report, "ids")
    assert not ids["pass"] and any("doubled in the labels" in p and "p2-t3" in p for p in ids["problems"])
    # the document still shows it once
    assert sum(b["ids"].count("p2-t3") for s in doc["sections"] for b in s["blocks"]) == 1


def test_a_missing_id_fails_verify_but_its_words_are_kept(demo):
    pieces, labels, _ = demo
    labels = copy.deepcopy(labels)
    del labels[1]["blocks"][1]                             # "Priorities for the year:" labelled nowhere
    doc = assemble(pieces, labels, META)
    report = verify(doc, pieces, labels)
    ids = _check(report, "ids")
    assert not ids["pass"] and any("missing in the labels" in p and "p2-t2" in p for p in ids["problems"])
    assert _check(report, "words")["pass"]
    kept = [b for b in _blocks(doc, "paragraph") if b.get("role") == "unlabelled"]
    assert [b["ids"] for b in kept] == [["p2-t2"]]


def test_a_doubled_id_in_the_document_fails_verify(demo):
    pieces, labels, doc = demo
    doc = copy.deepcopy(doc)
    doc["pages"][0]["decoration_ids"].append("p1-t2")
    assert not _check(verify(doc, pieces, labels), "ids")["pass"]


def test_page_words_never_land_in_another_pages_section(demo):
    pieces, labels, doc = demo
    for s in doc["sections"]:
        for el in elements(s["blocks"]):
            for pid in el["ids"]:
                n = int(re.match(r"p(\d+)-", pid).group(1))
                assert n in s["pages"], (pid, s["id"], s["pages"])
    bad = copy.deepcopy(doc)
    moved = next(b for b in bad["sections"][2]["blocks"] if b["type"] == "kpi_tiles")
    bad["sections"][2]["blocks"].remove(moved)
    bad["sections"][0]["blocks"].append(moved)             # page 8's tiles in the section of pages 1-4
    words = _check(verify(bad, pieces, labels), "words")
    assert not words["pass"] and any("holds pages [1, 2, 3, 4]" in p for p in words["problems"])


def test_words_out_of_order_fail_verify(demo):
    pieces, labels, doc = demo
    bad = copy.deepcopy(doc)
    blocks = bad["sections"][0]["blocks"]
    para4 = blocks.pop()                                   # page 4's paragraph before page 3's list
    blocks.insert(3, para4)
    words = _check(verify(bad, pieces, labels), "words")
    assert not words["pass"] and any("out of order" in p for p in words["problems"])


def test_changed_words_fail_verify(demo):
    pieces, labels, doc = demo
    bad = copy.deepcopy(doc)
    bad["sections"][2]["blocks"][1]["runs"][0]["t"] = "We expect decline of "
    assert not _check(verify(bad, pieces, labels), "words")["pass"]


def test_every_digit_is_a_figure(demo):
    pieces, labels, doc = demo

    def all_runs(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("runs", "marker", "model_runs", "heading") and isinstance(v, list):
                    yield from v
                else:
                    yield from all_runs(v)
        elif isinstance(x, list):
            for v in x:
                yield from all_runs(v)
    runs = list(all_runs(doc["sections"]))
    assert runs and not [r for r in runs if "t" in r and re.search(r"\d", r["t"])]
    assert all(r["f"] in doc["figures"] for r in runs if "f" in r)
    # every digit the shown text pieces print is a text-layer figure's
    hidden = {i for p in doc["pages"] for i in p["header_footer_ids"] + p["decoration_ids"]}
    shown = [p for pg in pieces for p in pg["pieces"] if p.get("text") and p["id"] not in hidden]
    digits = sum(len(re.findall(r"\d", p["text"])) for p in shown)
    figs = sum(len(re.findall(r"\d", f["raw"])) for f in doc["figures"].values() if f["method"] == "text_layer")
    assert digits == figs
    # a digit slipped into plain text fails verify
    bad = copy.deepcopy(doc)
    bad["sections"][2]["blocks"][1]["runs"].append({"t": " 2027"})
    assert any("digit outside a figure" in p for p in _check(verify(bad, pieces, labels), "words")["problems"])


def test_a_value_id_on_the_wrong_piece_is_traced_to_the_right_one():
    pieces, labels, _ = _doc([_page(1, "Sales", [])])
    pieces[0]["pieces"] += [{"id": "p1-d1", "bbox": [100, 100, 400, 300]},
                            {"id": "p1-t5", "text": "FY26", "bbox": [150, 305, 180, 317]},
                            {"id": "p1-t6", "text": "3,288", "bbox": [150, 200, 190, 212]}]
    labels[0]["blocks"].append({"type": "chart", "chart_kind": "bar_vertical", "ids": ["p1-d1", "p1-t5", "p1-t6"],
                                "points": [{"label": "FY26", "value": "3,288", "value_id": "p1-t5"}]})
    doc = assemble(pieces, labels, META)
    pt = _blocks(doc, "chart")[0]["points"][0]
    assert (pt["value_id"], pt["labelled_value_id"], pt["source"]) == ("p1-t6", "p1-t5", "text_layer")
    assert doc["figures"][pt["figure"]]["raw"] == "3,288"
    assert _blocks(doc, "chart")[0]["categories"][0]["ids"] == ["p1-t5"]       # the label stays the label
    report = verify(doc, pieces, labels)
    assert _check(report, "words")["pass"] and not _check(report, "charts")["pass"]   # the label error is reported


def test_a_picture_above_a_new_title_stays_with_it():
    p1 = _page(1, "Overview", ["One."])
    p2 = _page(2, "Strategy", ["Two."])
    p2[0]["pieces"].append({"id": "p2-i1", "bbox": [500, 10, 560, 40], "file": "logo.png"})
    p2[1]["blocks"].insert(0, {"type": "image", "image_kind": "logo", "ids": ["p2-i1"]})
    _, _, doc = _doc([p1, p2])
    assert [s["pages"] for s in doc["sections"]] == [[1], [2]]
    assert any(b["type"] == "image" for b in doc["sections"][1]["blocks"])


def test_a_chart_value_that_is_not_its_piece_fails_verify(demo):
    pieces, labels, _ = demo
    labels = copy.deepcopy(labels)
    labels[2]["blocks"][2]["points"][0]["value"] = "310"
    doc = assemble(pieces, labels, META)
    charts = _check(verify(doc, pieces, labels), "charts")
    assert not charts["pass"] and "prints “300”" in charts["problems"][0]


def test_a_page_title_not_as_printed_fails_verify(demo):
    pieces, labels, _ = demo
    labels = copy.deepcopy(labels)
    labels[4]["page_title"] = "Note 9: Investments"
    doc = assemble(pieces, labels, META)
    assert doc["sections"][1]["heading_text"] == "Note 9 Investments"      # the heading is the PDF's words
    assert not _check(verify(doc, pieces, labels), "pages")["pass"]


def test_figure_checks_run_on_the_table(demo):
    pieces, labels, doc = demo
    fig = _check(verify(doc, pieces, labels), "figures")
    assert "arithmetic" in fig["ran"] and fig["pass"]
    # a wrong total across the page groups is caught by today's arithmetic check
    bad = copy.deepcopy(doc)
    t = _blocks(bad, "table")[0]
    total = t["page_groups"][2]["rows"][1]["cells"][1]["runs"][0]["f"]
    bad["figures"][total].update(raw="2,500", value="2500")
    fig = _check(verify(bad, pieces, labels), "figures")
    assert not fig["pass"] and fig["by_check"]["arithmetic"]["blocking"] == 1


# ------------------------------------------------------------------ odd input never stops the build


def test_odd_pages_never_stop_the_build():
    empty = ({"page": 2, "width": 600, "height": 800, "pieces": []}, {"page": 2, "page_title": None, "title_ids": [], "blocks": []})
    images = ({"page": 3, "width": 600, "height": 800, "pieces": [{"id": "p3-i1", "bbox": [0, 0, 600, 800], "file": "a.png"}]},
              {"page": 3, "page_title": "", "title_ids": [], "blocks": [{"type": "image", "image_kind": "photo", "ids": ["p3-i1"]}]})
    unlabelled = _page(4, None, ["Words with no labels.", "Two lines, 2026."])
    japanese = _page(5, "売上高の推移", ["売上高は前年比12%増の1,234億円となりました。"])
    german = _page(6, "Umsatzentwicklung", ["Der Umsatz stieg um 7,5 % auf 2.345 Mio. €."])
    pieces, labels, _ = _doc([_page(1, "Overview", ["One."]), empty, images, unlabelled, japanese, german])
    labels = [lb for lb in labels if lb["page"] != 4]                    # page 4 has no labelled page
    doc = assemble(pieces, labels, META)
    assert [p["page"] for p in doc["pages"]] == [1, 2, 3, 4, 5, 6]
    assert doc["pages"][3]["label_problems"]["unlabelled_page"] is True
    kept = [b for s in doc["sections"] for b in s["blocks"] if b.get("role") == "unlabelled"]
    assert [b["ids"] for b in kept] == [["p4-t1", "p4-t2"]]               # its words kept, in order
    assert [s["heading_text"] for s in doc["sections"]][-2:] == ["売上高の推移", "Umsatzentwicklung"]
    report = verify(doc, pieces, labels)
    assert {c["key"]: c["pass"] for c in report["checks"]}["words"] is True
    assert not _check(report, "pages")["pass"] and any("no labelled page" in p for p in _check(report, "pages")["problems"])
    assert any("no usable labels" in p for row in report["per_page"] if row["page"] == 4 for p in row["problems"])


def test_odd_labels_never_stop_the_build():
    pg = _page(1, "Odd labels", ["Alpha.", "Beta 12.", "Gamma.", "Delta."])
    pg[1]["title_ids"] = "p1-t1"                                           # one id, not a list
    pg[1]["blocks"] = [
        {"type": "heading", "level": "h2", "ids": ["p1-t1"]},
        {"type": "table", "header_rows": "nonsense", "rows": [[["p1-t2"], {"ids": ["p1-t3"], "colspan": "x"}]]},
        {"type": "chart", "chart_kind": None, "ids": ["p1-t4"], "points": [{"label": None, "value": None, "value_id": 7}],
         "series": [None]},
        {"type": "mystery_block", "description": "a thing", "ids": ["p1-t5"]},
        "not a block",
        {"type": "list", "ordered": True, "start": "five", "items": [["p1-t9"], None]},
    ]
    pieces, labels, doc = _doc([pg])
    assert doc["sections"][0]["heading_text"] == "Odd labels"
    shown = [i for b in doc["sections"][0]["blocks"] for i in b.get("ids") or []]
    assert sorted(shown) == ["p1-t2", "p1-t3", "p1-t4", "p1-t5"]
    report = verify(doc, pieces, labels)
    assert _check(report, "words")["pass"], _check(report, "words")["problems"]
    assert _check(report, "ids")["pass"] is False                                    # p1-t9 is no piece


def test_an_unfinished_line_before_a_capital_on_the_next_page_is_not_joined():
    # the page 17 / 18 case: "Revenue growth at 14 Quarter High" then, under the same title, "Segment PBIT up 28% YoY"
    p1 = _page(1, "Others", ["Revenue growth at 14 Quarter High"])
    p2 = _page(2, "Others", ["Segment PBIT up 28% YoY"])
    pieces, labels, doc = _doc([p1, p2])
    paras = _blocks(doc, "paragraph")
    assert [p["ids"] for p in paras] == [["p1-t2"], ["p2-t2"]]
    assert verify(doc, pieces, labels)["pass"]


def test_a_joined_paragraph_under_a_repeated_title_keeps_the_title_with_its_marker():
    p1 = _page(1, "Others", ["Revenue grew in the"])
    p2 = _page(2, "Others", ["second half."])
    pieces, labels, doc = _doc([p1, p2])
    para = _blocks(doc, "paragraph")[0]
    assert para["ids"] == ["p1-t2", "p2-t2"] and para["breaks"][0]["title"]["ids"] == ["p2-t1"]
    assert verify(doc, pieces, labels)["pass"]


# ------------------------------------------------------------------ pages read from their picture (scans)


def _scan_pages() -> tuple[list[dict], list[dict]]:
    """Two pages of a mixed PDF that have no text layer, as the labels give them: blocks read from the
    page's picture (source "picture", ids [], the words as text), and the page's scan as an image piece.
    Renumbered as pages 1 and 2."""
    labels = []
    for k, path in enumerate(sorted((FIX / "labelled" / "scan").glob("p*.json")), start=1):
        raw = path.read_text().replace(f"p{int(path.stem[1:])}-i1", f"p{k}-i1")
        lb = json.loads(raw)
        lb["page"] = k
        labels.append(lb)
    pieces = [{"page": lb["page"], "width": 960, "height": 540,
               "pieces": [{"id": f"p{lb['page']}-i1", "bbox": [0, 0, 960, 540], "file": "scan.png"}]} for lb in labels]
    return pieces, labels


def test_a_scanned_page_keeps_the_text_read_from_its_picture():
    pieces, labels = _scan_pages()
    doc = assemble(pieces, labels, META)
    assert [(s["pages"], s["heading_text"], s.get("heading_source")) for s in doc["sections"]] == \
        [([1], "Bold by Design", "picture"), ([2], "Capitalize on market leadership", "picture")]
    s1 = doc["sections"][0]["blocks"]
    assert [(b["type"], b.get("read_from_picture")) for b in s1] == \
        [("page_marker", None), ("image", True), ("image", True), ("heading", True), ("paragraph", True), ("image", None)]
    assert _text(doc, s1[4]["runs"]) == "Dr Anish Shah | 04 November 2025"
    tables = _blocks(doc, "table")
    assert [_text(doc, c["runs"]) for c in tables[0]["page_groups"][0]["rows"][0]["cells"]] == ["SUV rev. market share", "25.7%", "390 bps"]
    figs = doc["figures"].values()
    assert figs and all(f["method"] == "picture" and f["review"] == {"reason": "read_from_picture"} for f in figs)
    assert doc["pages"][0]["read_from_picture"] and doc["pages"][1]["picture_hidden_text"] == ["5"]
    report = verify(doc, pieces, labels)
    assert report["pass"], [c["problems"] for c in report["checks"] if not c["pass"]]
    assert [r["page"] for r in report["review"]] == [1, 2] and "is a scan" in report["review"][0]["message"]


def test_a_scanned_page_never_joins_the_page_before():
    pieces, labels = _scan_pages()
    labels[1]["page_title"] = labels[0]["page_title"]       # the same title again
    labels[1]["blocks"][0]["text"] = labels[0]["page_title"]
    doc = assemble(pieces, labels, META)
    assert [s["pages"] for s in doc["sections"]] == [[1, 2]]
    assert verify(doc, pieces, labels)["pass"]


# ------------------------------------------------------------------ charts paired with their titles by geometry


def _two_by_three(labels_for: str) -> tuple[list, list, dict]:
    """A page of six charts in two rows of three, each a picture with its title just over it; the
    middle top chart also has a dashed box drawn inside its picture. `labels_for` picks the labels:
    "right" pairs each title with its own picture; "crossed" gives the middle top title to the
    middle bottom picture (with the dashed box), the middle top picture no title, and the middle
    bottom title a chart of its own with no picture."""
    pieces, labels, _ = _doc([_page(1, "Six charts", [])])
    ps = pieces[0]["pieces"]
    xs, ys = [30, 345, 655], [(84, 101, 271), (305, 324, 494)]
    k = 0
    title, pic = {}, {}
    for r, (ty, y0, y1) in enumerate(ys):
        for c, x in enumerate(xs):
            k += 1
            title[(r, c)], pic[(r, c)] = f"p1-t{10 + k}", f"p1-i{k}"
            ps.append({"id": title[(r, c)], "text": f"Series {k} rising", "bbox": [x + 5, ty, x + 200, ty + 13], "size": 13})
            ps.append({"id": pic[(r, c)], "bbox": [x, y0, x + 280, y1]})
    ps.append({"id": "p1-d1", "bbox": [460, 115, 520, 247]})            # a dashed box inside the middle top picture
    blocks = labels[0]["blocks"]
    if labels_for == "right":
        for key in title:
            blocks.append({"type": "chart", "chart_kind": "line", "title_ids": [title[key]],
                           "ids": [pic[key]] + (["p1-d1"] if key == (0, 1) else []), "points": []})
    else:
        for key in title:
            if key == (0, 1):
                blocks.append({"type": "chart", "chart_kind": "line", "title_ids": [], "ids": [pic[key]], "points": []})
            elif key == (1, 1):
                blocks.append({"type": "chart", "chart_kind": "line", "title_ids": [title[(0, 1)]],
                               "ids": [pic[key], "p1-d1"], "points": [{"label": "A", "value": "5", "value_id": None}]})
                blocks.append({"type": "chart", "chart_kind": "line", "ids": [title[key]], "points": []})
            else:
                blocks.append({"type": "chart", "chart_kind": "line", "title_ids": [title[key]], "ids": [pic[key]], "points": []})
    return pieces, labels, {"title": title, "pic": pic}


def test_chart_titles_crossed_by_the_labels_are_paired_by_geometry():
    pieces, labels, ref = _two_by_three("crossed")
    doc = assemble(pieces, labels, META)
    charts = _blocks(doc, "chart")
    got = {tuple(i for i in c["ids"] if i.startswith("p1-i")): (c.get("title") or {}).get("ids") for c in charts}
    for key, t in ref["title"].items():
        assert got[(ref["pic"][key],)] == [t], key                       # each picture under its own title
    middle = next(c for c in charts if ref["pic"][(0, 1)] in c["ids"])
    assert "p1-d1" in middle["ids"]                                      # the dashed box with the picture it sits in
    bottom = next(c for c in charts if ref["pic"][(1, 1)] in c["ids"])
    assert len(bottom["points"]) == 1                                    # the data stays with its picture
    report = verify(doc, pieces, labels)
    fig = _check(report, "figure_text")
    assert fig["pass"], fig["problems"]
    assert any("chart title moved" in w for w in fig["warnings"])


def test_a_chart_title_not_over_its_graphic_fails_verify():
    pieces, labels, ref = _two_by_three("right")
    doc = assemble(pieces, labels, META)
    assert _check(verify(doc, pieces, labels), "figure_text")["pass"]
    bad = copy.deepcopy(doc)
    a, b = _blocks(bad, "chart")[:2]
    a["title"], b["title"] = b["title"], a["title"]                      # two titles swapped after the fact
    fig = _check(verify(bad, pieces, labels), "figure_text")
    assert not fig["pass"] and any("not directly over its graphic" in p for p in fig["problems"])


def test_a_title_over_two_graphics_alike_is_their_groups_heading():
    # (a title spanning two charts alike side by side is no one chart's title: it heads both, as one group;
    # before chart groups this was left for review, as no chart could be given it)
    pieces, labels, _ = _doc([_page(1, "Two charts", [])])
    ps = pieces[0]["pieces"]
    ps += [{"id": "p1-t9", "text": "Both series", "bbox": [100, 80, 500, 93], "size": 13},
           {"id": "p1-i1", "bbox": [100, 100, 290, 260]}, {"id": "p1-i2", "bbox": [310, 100, 500, 260]}]
    labels[0]["blocks"] += [{"type": "chart", "chart_kind": "line", "title_ids": ["p1-t9"], "ids": ["p1-i1"], "points": []},
                            {"type": "chart", "chart_kind": "line", "ids": ["p1-i2"], "points": []}]
    doc = assemble(pieces, labels, META)
    head = [b for b in _blocks(doc, "heading") if b.get("chart_group_head")]
    charts = _blocks(doc, "chart")
    assert len(head) == 1 and "p1-t9" in head[0]["ids"]
    assert [c.get("chart_group") for c in charts] == [head[0]["chart_group_head"]] * 2
    assert not any((c.get("title") or {}).get("ids") for c in charts)
    assert _check(verify(doc, pieces, labels), "figure_text")["pass"]


def test_a_band_or_panel_behind_a_chart_title_is_not_its_graphic():
    pieces, labels, _ = _doc([_page(1, "Panel chart", [])])
    pieces[0]["pieces"] += [{"id": "p1-t9", "text": "Quarterly trend", "bbox": [200, 250, 330, 268], "size": 18},
                            {"id": "p1-i1", "bbox": [150, 240, 400, 285]},           # a band behind the title
                            {"id": "p1-d1", "bbox": [120, 230, 460, 520]},           # a panel round title and chart
                            {"id": "p1-d2", "bbox": [150, 316, 430, 465]}]           # the chart's drawing
    labels[0]["blocks"].append({"type": "chart", "chart_kind": "bar_vertical", "title_ids": ["p1-t9"],
                                "ids": ["p1-i1", "p1-d1", "p1-d2"], "points": []})
    doc = assemble(pieces, labels, META)
    assert _check(verify(doc, pieces, labels), "figure_text")["pass"]


# ------------------------------------------------------------------ a note's table over pages, its caption repeated


def _note_page(n: int, caption: str | None, rows: list[str], *, title: str | None = None, lead: list[tuple[str, str]] = (),
               base: int = 10):
    pieces, labels = _page(n, title, [])
    ps, blocks, k, y = pieces["pieces"], labels["blocks"], 20, 60
    for typ, txt in lead:                                    # lines printed above the table
        k += 1
        ps.append({"id": f"p{n}-t{k}", "text": txt, "bbox": [50, y, 50 + 6 * len(txt), y + 12]})
        blocks.append({"type": typ, "ids": [f"p{n}-t{k}"], **({"level": 2} if typ == "heading" else {})})
        y += 20
    tb: dict = {"type": "table", "header_rows": [], "rows": []}
    if caption:
        k += 1
        ps.append({"id": f"p{n}-t{k}", "text": caption, "bbox": [50, y, 50 + 6 * len(caption), y + 12]})
        tb["caption_ids"] = [f"p{n}-t{k}"]
        y += 20
    cells = []
    for c, txt in enumerate(["Particulars", "As at 2026", "As at 2025"]):
        k += 1
        ps.append({"id": f"p{n}-t{k}", "text": txt, "bbox": [50 + 150 * c, y, 140 + 150 * c, y + 12]})
        cells.append([f"p{n}-t{k}"])
    tb["header_rows"].append(cells)
    for r, name in enumerate(rows):
        y += 16
        cells = []
        for c, txt in enumerate([name, str(base + r), str(base - 1 + r)]):
            k += 1
            ps.append({"id": f"p{n}-t{k}", "text": txt, "bbox": [50 + 150 * c, y, 90 + 150 * c, y + 12]})
            cells.append([f"p{n}-t{k}"])
        tb["rows"].append(cells)
    blocks.append(tb)
    return pieces, labels


def test_a_notes_table_goes_on_under_its_repeated_caption_and_running_title():
    pages = [_note_page(1, "9. Current Investments (at fair value)", ["Bond A", "Bond B"], title="Notes to the Accounts"),
             _note_page(2, "9. Current Investments (at fair value) (Contd.)", ["Bond C"]),
             _note_page(3, "9. Current Investments (at fair value) (Contd.)", ["Bond D"],
                        lead=[("paragraph", "Notes to the Accounts"), ("heading", "9. Current Investments (Contd.)")])]
    pieces, labels, doc = _doc(pages)
    tables = _blocks(doc, "table")
    assert len(tables) == 1 and [g["page"] for g in tables[0]["page_groups"]] == [1, 2, 3]
    start = tables[0]["page_groups"][2]["page_start"]
    assert [r["ids"] for r in start["repeats"]] == [["p3-t21"], ["p3-t22"]]     # they ride on the page marker
    assert not any(r.get("chrome") for r in start["repeats"])                   # (titles: shown on their page)
    assert verify(doc, pieces, labels)["pass"]


def test_a_table_under_another_notes_caption_is_a_new_table():
    pages = [_note_page(1, "8. Inventories", ["Raw materials"], title="Notes to the Accounts"),
             _note_page(2, "9. Current Investments", ["Bond A"], base=40)]
    _, _, doc = _doc(pages)
    assert [len(t["page_groups"]) for t in _blocks(doc, "table")] == [1, 1]


def test_the_labels_continues_previous_joins_the_page_and_the_block():
    p1 = _page(1, "Overview", ["Our strategy rests on"])
    p2 = _page(2, "Another title", ["Three pillars."])
    p2[1]["continues_previous"] = True
    p2[1]["blocks"][1]["continues_previous"] = True
    pieces, labels, doc = _doc([p1, p2])
    assert [s["pages"] for s in doc["sections"]] == [[1, 2]]
    para = _blocks(doc, "paragraph")[0]
    assert para["ids"] == ["p1-t2", "p2-t2"] and para["breaks"][0]["title"]["ids"] == ["p2-t1"]
    assert verify(doc, pieces, labels)["pass"]


def test_a_figure_whose_area_holds_other_blocks_is_not_cut():
    pieces, labels, _ = _doc([_page(1, "Two photos and a story", [])])
    pieces[0]["pieces"] += [{"id": "p1-i1", "bbox": [50, 100, 200, 250]}, {"id": "p1-i2", "bbox": [400, 100, 550, 250]},
                            {"id": "p1-t9", "text": "A story set between the two pictures, in a block of its own.",
                             "bbox": [210, 110, 390, 240], "size": 10}]
    labels[0]["blocks"] += [{"type": "diagram", "diagram_kind": "other_diagram", "ids": ["p1-i1", "p1-i2"], "nodes": []},
                            {"type": "paragraph", "ids": ["p1-t9"]}]
    doc = assemble(pieces, labels, META)
    diagram = _blocks(doc, "diagram")[0]
    assert diagram["cut"] is False
    assert any("not cut" in w for w in _check(verify(doc, pieces, labels), "figure_text")["warnings"])


def test_a_running_footer_set_as_a_paragraph_above_the_table_doesnt_break_it():
    pages = []
    for n, (cap, rows) in enumerate([("9. Current Investments", ["Bond A"]), (None, ["Bond B"]), (None, ["Bond C"])], start=1):
        pg = _note_page(n, cap, rows, title="Notes to the Accounts" if n == 1 else None,
                        lead=[("paragraph", f"{150 + n} REPORT AND ACCOUNTS ITC")] if n > 1 else ())
        for p in pg[0]["pieces"]:                       # the footer line sits at the same place on every page
            if p["text"].endswith("REPORT AND ACCOUNTS ITC"):
                p["bbox"] = [50, 770, 250, 782]
        if n == 1:                                       # page 1 prints it too, labelled a running line
            pg[0]["pieces"].append({"id": "p1-t90", "text": "151 REPORT AND ACCOUNTS ITC", "bbox": [50, 770, 250, 782]})
            pg[1]["blocks"].append({"type": "header_footer", "ids": ["p1-t90"]})
        pages.append(pg)
    pieces, labels, doc = _doc(pages)
    tables = _blocks(doc, "table")
    assert len(tables) == 1 and [g["page"] for g in tables[0]["page_groups"]] == [1, 2, 3]
    assert verify(doc, pieces, labels)["pass"]


def test_a_table_whose_note_name_is_a_heading_goes_on_under_its_repeated_caption():
    pages = [_note_page(1, None, ["Bond A"], title="Notes to the Accounts", lead=[("heading", "9. Current Investments")]),
             _note_page(2, "9. Current Investments (Contd.)", ["Bond B"])]
    pieces, labels, doc = _doc(pages)
    assert [[g["page"] for g in t["page_groups"]] for t in _blocks(doc, "table")] == [[1, 2]]
    assert verify(doc, pieces, labels)["pass"]


def test_a_total_carried_over_and_brought_forward_joins_and_its_split_fails_verify():
    p1 = _note_page(1, "Holdings", ["Bond A", "Carried over"], title="Notes to the Accounts")
    p2 = _note_page(2, None, ["Brought forward", "Bond B"])
    for p in p2[0]["pieces"]:                           # a header of other words: only the rows tell
        if p["text"].startswith("As at"):
            p["text"] = p["text"].replace("As at", "Balance")
    # page 2's first row prints the numbers page 1's last row printed (11 and 10)
    firsts = {c[0] for c in p2[1]["blocks"][-1]["rows"][0][1:]}
    for p in p2[0]["pieces"]:
        if p["id"] in firsts:
            p["text"] = "11" if p["bbox"][0] < 300 else "10"
    pieces, labels, doc = _doc([p1, p2])
    assert [[g["page"] for g in t["page_groups"]] for t in _blocks(doc, "table")] == [[1, 2]]
    bad = copy.deepcopy(doc)
    t = _blocks(bad, "table")[0]
    second = {**t, "id": t["id"] + "x", "page_groups": [t["page_groups"].pop()]}
    sec = bad["sections"][0]["blocks"]
    sec.insert(sec.index(t) + 1, second)
    assert not _check(verify(bad, pieces, labels), "tables")["pass"]


def test_a_note_line_inside_a_statement_table_starts_its_own_sum():
    pieces, labels, _ = _doc([_page(1, "Notes to the Accounts", [])])
    ps, rows, k = pieces[0]["pieces"], [], 20
    grid = [("3E. Other Intangibles", None, True), ("Trademarks", "10", False), ("Software", "5", False), ("TOTAL", "15", False),
            ("3F. Assets under development", "7", True), ("3G. Right-of-use assets", None, True),
            ("Land", "3", False), ("Buildings", "4", False), ("TOTAL", "7", False)]
    for y, (name, val, bold) in enumerate(grid):
        k += 1
        ps.append({"id": f"p1-t{k}", "text": name, "bbox": [50, 100 + 14 * y, 200, 110 + 14 * y], "bold": bold})
        row = [[f"p1-t{k}"]]
        if val:
            k += 1
            ps.append({"id": f"p1-t{k}", "text": val, "bbox": [300, 100 + 14 * y, 320, 110 + 14 * y]})
            row.append([f"p1-t{k}"])
        else:
            row.append([])
        rows.append(row)
    ps.append({"id": "p1-t90", "text": "Net Book Value", "bbox": [280, 80, 360, 90]})
    labels[0]["blocks"].append({"type": "table", "header_rows": [[[], ["p1-t90"]]], "rows": rows})
    doc = assemble(pieces, labels, META)
    t = _blocks(doc, "table")[0]
    assert [r.get("title", False) for r in t["page_groups"][0]["rows"]] == [g[2] for g in grid]
    fig = _check(verify(doc, pieces, labels), "figures")
    assert fig["pass"] and "arithmetic" in fig["ran"], fig["problems"]


def test_page_numbers_in_any_numbering_stay_page_furniture():
    # roman page numbers at the foot, mirrored on facing pages: each page's number, hidden; every
    # page keeps its own section and anchor (the next page's number never carries the last one on)
    p1, p2 = _page(1, "Agri Business", ["Our crops grow."]), _page(2, "Fresh Food", ["Brands that lead."])
    for (pc, lb), n, txt, x in ((p1, 1, "xiii", 580), (p2, 2, "xiv", 6)):
        pc["pieces"].append({"id": f"p{n}-t9", "text": txt, "bbox": [x, 780, x + 8, 790], "size": 8})
        lb["blocks"].insert(0, {"type": "header_footer", "ids": [f"p{n}-t9"]})
    pieces, labels, doc = _doc([p1, p2])
    assert [s["pages"] for s in doc["sections"]] == [[1], [2]]
    assert [p["header_footer_ids"] for p in doc["pages"]] == [["p1-t9"], ["p2-t9"]]
    assert verify(doc, pieces, labels)["pass"]
    # a lone short token printed on one page only is no page number: it is shown
    p3 = _page(3, "Notes", ["See below."])
    p3[0]["pieces"].append({"id": "p3-t9", "text": "A1", "bbox": [300, 780, 312, 790], "size": 8})
    p3[1]["blocks"].insert(0, {"type": "header_footer", "ids": ["p3-t9"]})
    _, _, doc = _doc([p3])
    assert "p3-t9" not in doc["pages"][0]["header_footer_ids"]


def test_a_repeated_line_inside_the_content_is_shown_a_repeated_footer_is_hidden():
    # two pages print "Standalone figures" at like places: on page 1 as the chart's note, inside the
    # page's content (a footnote follows below it); on page 2 at the foot, under everything. Page
    # 2's line is labelled a running footer, but its only twin lies inside page 1's content: it is
    # the note printed again, and shown. A footer outside the content on both pages is hidden.
    def page(n: int, note_y: float, note_type: str) -> tuple[dict, dict]:
        pc, lb = _page(n, f"Revenue {n}", ["Sales grew this year."])
        pc["pieces"] += [{"id": f"p{n}-t8", "text": "Standalone figures", "bbox": [50, note_y, 140, note_y + 10], "size": 8},
                         {"id": f"p{n}-t9", "text": "Annual Report 2026", "bbox": [450, 785, 550, 795], "size": 8}]
        lb["blocks"] += [{"type": note_type, "ids": [f"p{n}-t8"]}, {"type": "header_footer", "ids": [f"p{n}-t9"]}]
        return pc, lb
    p1, p2 = page(1, 750, "footnote"), page(2, 770, "header_footer")
    p1[0]["pieces"].append({"id": "p1-t7", "text": "Source: company data", "bbox": [50, 765, 160, 775], "size": 8})
    p1[1]["blocks"].append({"type": "footnote", "ids": ["p1-t7"]})
    pieces, labels, doc = _doc([p1, p2])
    assert doc["pages"][1]["header_footer_ids"] == ["p2-t9"]                  # the footer: hidden
    shown = {i for s in doc["sections"] for b in s["blocks"] for i in b.get("ids") or []}
    assert "p2-t8" in shown                                                    # the note: shown
    assert _check(verify(doc, pieces, labels), "hidden_text")["pass"]


def test_a_chart_note_at_the_foot_of_its_panel_is_inside_the_content():
    # page 1: the note is the lowest line on the page, but it sits inside the chart's panel (a drawn
    # shape of the chart block); page 2 prints the same words at its foot, labelled a footer: its
    # only twin is inside page 1's content, so page 2's line is shown
    p1, p2 = _page(1, "Revenue", ["Sales grew."]), _page(2, "Margins", ["Margins held."])
    p1[0]["pieces"] += [{"id": "p1-d1", "bbox": [40, 500, 400, 770]},
                        {"id": "p1-t7", "text": "FY27", "bbox": [60, 720, 90, 730], "size": 8},
                        {"id": "p1-t8", "text": "Standalone figures", "bbox": [50, 750, 140, 760], "size": 8}]
    p1[1]["blocks"].append({"type": "chart", "chart_kind": "bar_vertical", "ids": ["p1-d1", "p1-t7", "p1-t8"], "points": []})
    p2[0]["pieces"].append({"id": "p2-t8", "text": "Standalone figures", "bbox": [50, 775, 140, 785], "size": 8})
    p2[1]["blocks"].append({"type": "header_footer", "ids": ["p2-t8"]})
    pieces, labels, doc = _doc([p1, p2])
    assert "p2-t8" not in doc["pages"][1]["header_footer_ids"]
    assert _check(verify(doc, pieces, labels), "hidden_text")["pass"]


def test_a_shape_the_labels_gave_a_chart_from_another_block_doesnt_stretch_its_area():
    # a KPI tile's arrow (next to the tile's "+12.0%") labelled into the chart below it: its nearest
    # words are the tile's, so it is no part of the chart's graphic and the chart's area stays its own
    pieces, labels, _ = _doc([_page(1, "Agri Business", [])])
    pieces[0]["pieces"] += [{"id": "p1-t8", "text": "+12.0%", "bbox": [175, 120, 215, 134], "size": 12},
                            {"id": "p1-d1", "bbox": [160, 121, 172, 133]},                       # the tile's arrow
                            {"id": "p1-d2", "bbox": [60, 400, 100, 480]}, {"id": "p1-d3", "bbox": [140, 380, 180, 480]},
                            {"id": "p1-t9", "text": "FY22", "bbox": [65, 485, 95, 495], "size": 9},
                            {"id": "p1-t10", "text": "FY27", "bbox": [145, 485, 175, 495], "size": 9}]
    labels[0]["blocks"] += [{"type": "paragraph", "ids": ["p1-t8"]},
                            {"type": "chart", "chart_kind": "bar_vertical", "ids": ["p1-d1", "p1-d2", "p1-d3", "p1-t9", "p1-t10"],
                             "points": []}]
    doc = assemble(pieces, labels, META)
    chart = _blocks(doc, "chart")[0]
    assert chart["crop_bbox"] == [60.0, 380.0, 180.0, 480.0] and chart["cut"] is True        # (the arrow is left out)


def test_a_running_label_on_its_own_pill_is_still_a_running_line():
    # a section label printed white on a small pill at the top of each page: the pill is the
    # label's backdrop, not the page's content, so the label is a running line and stays hidden
    pages = []
    for n in (1, 2):
        pc, lb = _page(n, f"Topic {n}", ["Body text."])
        pc["pieces"] = [{**p, "bbox": [p["bbox"][0], p["bbox"][1] + 30, p["bbox"][2], p["bbox"][3] + 30]} for p in pc["pieces"]]
        pc["pieces"] += [{"id": f"p{n}-d1", "bbox": [440, 14, 560, 34]},
                         {"id": f"p{n}-t9", "text": "Introduction", "bbox": [460, 18, 540, 30], "size": 9, "colour": "#ffffff"}]
        lb["blocks"] += [{"type": "decoration", "ids": [f"p{n}-d1"]} if n == 1 else {"type": "paragraph", "ids": [f"p{n}-d1"]},
                         {"type": "header_footer", "ids": [f"p{n}-t9"]}]
        pages.append((pc, lb))
    pieces, labels, doc = _doc(pages)
    assert [p["header_footer_ids"] for p in doc["pages"]] == [["p1-t9"], ["p2-t9"]]


def test_a_label_on_every_page_is_running_even_over_a_full_page_panel():
    # a section label at the same place on three pages; on page 2 a diagram's panel runs to the top
    # of the page behind it: printed alike on two other pages, it is still a running line
    pages = []
    for n in (1, 2, 3):
        pc, lb = _page(n, f"Topic {n}", ["Body text."])
        pc["pieces"].append({"id": f"p{n}-t9", "text": "Introduction", "bbox": [460, 8, 540, 18], "size": 9})
        lb["blocks"].append({"type": "header_footer", "ids": [f"p{n}-t9"]})
        if n == 2:
            pc["pieces"] += [{"id": "p2-d1", "bbox": [300, 2, 590, 400]}, {"id": "p2-t8", "text": "Inputs", "bbox": [320, 200, 360, 210], "size": 9}]
            lb["blocks"].append({"type": "diagram", "diagram_kind": "value_chain", "ids": ["p2-d1"], "nodes": [{"ids": ["p2-t8"]}]})
        pages.append((pc, lb))
    pieces, labels, doc = _doc(pages)
    assert [p["header_footer_ids"] for p in doc["pages"]] == [["p1-t9"], ["p2-t9"], ["p3-t9"]]
    assert _check(verify(doc, pieces, labels), "hidden_text")["pass"]


def test_a_chart_line_unbound_from_its_point_stays_the_charts_and_a_picture_tile_stays_shown():
    # a pie's point whose printed line ("Capital, 22%") didn't equal its value was unbound
    # (value_id_mismatch): the line is still the chart's; and a KPI tile of a picture alone (an
    # icon tile) is kept with the tiles. Every piece is used exactly once (check 2)
    pieces, labels, _ = _doc([_page(1, "Share of Value Added", [])])
    pieces[0]["pieces"] += [{"id": "p1-d1", "bbox": [100, 100, 300, 300]},
                            {"id": "p1-t8", "text": "Capital, 22%", "bbox": [310, 150, 380, 162], "size": 9},
                            {"id": "p1-t9", "text": "Employees, 5%", "bbox": [310, 170, 380, 182], "size": 9},
                            {"id": "p1-t10", "text": "1,200", "bbox": [100, 400, 140, 420], "size": 18},
                            {"id": "p1-i1", "bbox": [200, 400, 230, 430]}]
    labels[0]["blocks"] += [{"type": "chart", "chart_kind": "pie", "ids": ["p1-d1", "p1-t9"],
                             "points": [{"label": "Capital", "value": "22%", "value_id": None, "value_id_mismatch": "p1-t8"},
                                        {"label": "Employees", "value": "5%", "value_id": "p1-t9"}]},
                            {"type": "kpi_tiles", "tiles": [{"value_ids": ["p1-t10"], "label_ids": []},
                                                            {"value_ids": ["p1-i1"], "label_ids": []}]}]
    doc = assemble(pieces, labels, META)
    assert "p1-t8" in _blocks(doc, "chart")[0]["ids"]
    assert "p1-i1" in _blocks(doc, "kpi_tiles")[0]["ids"]
    assert _check(verify(doc, pieces, labels), "ids")["pass"]


def test_a_tables_own_line_printed_above_its_cells_reads_before_it():
    page = _two_column_header_page("Standalone Consolidated", [("Standalone", 100, 170), ("Consolidated", 178, 280)])
    pieces, labels = page
    pieces["pieces"].append({"id": "p1-t40", "text": "(in Crores)", "bbox": [220, 86, 270, 96], "size": 8})
    labels["blocks"][-1]["ids"] = ["p1-t40"]
    pieces_, labels_, doc = _doc([(pieces, labels)])
    (table,) = _blocks(doc, "table")
    g = table["page_groups"][0]
    assert _text(doc, g["caption"]["runs"]) == "(in Crores)" and not g.get("notes")
    assert verify(doc, pieces_, labels_)["pass"]


def test_a_table_carried_over_goes_on_past_its_running_title_read_after_it():
    # the note's running title is printed again inside the table's area on its next page, and the
    # labels read it after the table: the next page's table, brought forward, still goes on with it
    p1 = _note_page(1, "4. Investments", ["Bond A", "Carried over"], title="Notes to the Accounts")
    p1[0]["pieces"].append({"id": "p1-t90", "text": "4. Investments (Contd.)", "bbox": [50, 75, 200, 87]})
    p1[1]["blocks"].append({"type": "heading", "level": 2, "ids": ["p1-t90"]})
    p2 = _note_page(2, None, ["Brought forward", "Bond B"])
    firsts = {c[0] for c in p2[1]["blocks"][-1]["rows"][0][1:]}
    for p in p2[0]["pieces"]:
        if p["id"] in firsts:
            p["text"] = "11" if p["bbox"][0] < 300 else "10"
    pieces, labels, doc = _doc([p1, p2])
    assert [[g["page"] for g in t["page_groups"]] for t in _blocks(doc, "table")] == [[1, 2]]
    assert not [b for b in _blocks(doc, "heading") if "p1-t90" in (b.get("ids") or [])]
    # (it rides on its own page's marker, the page its table starts on: never on the next page's)
    (pm,) = [b for b in _blocks(doc, "page_marker") if b.get("page") == 1]
    assert [r["ids"] for r in pm.get("repeats") or []] == [["p1-t90"]]
    assert not (_blocks(doc, "table")[0]["page_groups"][1].get("page_start") or {}).get("repeats")
    assert _check(verify(doc, pieces, labels), "ids")["pass"]
    assert _check(verify(doc, pieces, labels), "tables")["pass"]


def test_a_running_title_read_after_a_tables_part_rides_on_that_parts_own_page_marker():
    # (fy26sa p29: the title printed again inside the table's area on a middle page, read after the
    # table, rode on the next page's marker: shown nowhere, the page lost its words)
    p1 = _note_page(1, "4. Investments", ["Bond A", "Carried over"], title="Notes to the Accounts")
    p2 = _note_page(2, None, ["Brought forward", "Bond B", "Carried over"])
    p2[0]["pieces"].append({"id": "p2-t90", "text": "4. Investments (Contd.)", "bbox": [50, 130, 200, 142]})
    p2[1]["blocks"].append({"type": "heading", "level": 2, "ids": ["p2-t90"]})
    p3 = _note_page(3, None, ["Brought forward", "Bond C"])
    for pg, (a, b) in ((p2, ("11", "10")), (p3, ("12", "11"))):
        firsts = {c[0] for c in next(x for x in pg[1]["blocks"] if x["type"] == "table")["rows"][0][1:]}
        for p in pg[0]["pieces"]:
            if p["id"] in firsts:
                p["text"] = a if p["bbox"][0] < 300 else b
    pieces, labels, doc = _doc([p1, p2, p3])
    (t,) = _blocks(doc, "table")
    assert [g["page"] for g in t["page_groups"]] == [1, 2, 3]
    g2, g3 = t["page_groups"][1:]
    assert g2["page_start"]["page"] == 2 and [r["ids"] for r in g2["page_start"]["repeats"]] == [["p2-t90"]]
    assert not (g3.get("page_start") or {}).get("repeats")
    report = verify(doc, pieces, labels)
    assert _check(report, "ids")["pass"] and _check(report, "tables")["pass"]


def test_a_new_heading_after_a_table_still_starts_its_own_table():
    p1 = _note_page(1, "4. Investments", ["Bond A", "Carried over"], title="Notes to the Accounts")
    p1[0]["pieces"].append({"id": "p1-t90", "text": "5. Loans", "bbox": [50, 300, 120, 312]})
    p1[1]["blocks"].append({"type": "heading", "level": 2, "ids": ["p1-t90"]})
    p2 = _note_page(2, None, ["Brought forward", "Bond B"])
    pieces, labels, doc = _doc([p1, p2])
    assert len(_blocks(doc, "table")) == 2


def test_a_one_page_documents_labelled_footer_in_its_margin_is_page_furniture():
    pieces, labels = _page(1, "Statement of Profit and Loss", ["Revenue from operations 100", "Other income 20"])
    pieces["pieces"].append({"id": "p1-t80", "text": "ITC Limited REPORT AND ACCOUNTS 2026 131", "bbox": [355, 770, 558, 781]})
    labels["blocks"].append({"type": "header_footer", "ids": ["p1-t80"]})
    pieces2, labels2, doc = _doc([(pieces, labels)])
    assert not [b for s in doc["sections"] for b in s["blocks"] if "p1-t80" in (b.get("ids") or [])]
    assert _check(verify(doc, pieces2, labels2), "hidden_text")["pass"]


def test_a_labelled_footer_line_in_the_content_area_of_a_one_page_document_is_still_shown():
    pieces, labels = _page(1, "Statement of Profit and Loss", ["Revenue from operations 100", "Other income 20"])
    pieces["pieces"].append({"id": "p1-t80", "text": "Notes form part of the statement", "bbox": [50, 95, 300, 106]})
    labels["blocks"].append({"type": "header_footer", "ids": ["p1-t80"]})
    _p, _l, doc = _doc([(pieces, labels)])
    assert [b for s in doc["sections"] for b in s["blocks"] if "p1-t80" in (b.get("ids") or [])]

def test_a_tables_note_column_is_carried_to_the_view_the_checks_read():
    from app.v2.verify import v1_view
    pieces, labels = _note_page(1, "Balance Sheet", ["Property", "Capital work"], title="Balance Sheet")
    labels["blocks"][-1]["note_columns"] = [1]
    _p, _l, doc = _doc([(pieces, labels)])
    t = _blocks(doc, "table")[0]
    assert t["note_columns"] == [1]
    view = v1_view(doc, {})
    vt = next(b for s in view["sections"] for b in s["blocks"] if b["type"] == "table")
    assert vt["columns"][0].get("role") == "note" and "role" not in vt["columns"][1]


def _fused_table(rows: list[list[tuple[str, list[float], list[tuple[str, list[float]]] | None]]], head: list[str]) -> tuple[dict, dict]:
    """A one-table page: each cell a text line (text, box, its words with their boxes or None)."""
    pieces, labels = _page(1, "Balance Sheet", [])
    ps, k, hdr = pieces["pieces"], 50, []
    for c, txt in enumerate(head):
        k += 1
        ps.append({"id": f"p1-t{k}", "text": txt, "bbox": [50 + 230 * c, 70, 140 + 230 * c, 80], "size": 8})
        hdr.append([f"p1-t{k}"])
    body = []
    for r in rows:
        cells = []
        for cell in r:
            ids = []
            for txt, box, words in cell:
                k += 1
                d = {"id": f"p1-t{k}", "text": txt, "bbox": box, "size": 8}
                if words:
                    d["words"] = [{"text": w, "bbox": [b[0], box[1], b[1], box[3]]} for w, b in words]
                ps.append(d)
                ids.append(f"p1-t{k}")
            cells.append(ids)
        body.append(cells)
    labels["blocks"].append({"type": "table", "header_rows": [hdr], "rows": body})
    return pieces, labels


def test_a_text_line_holding_an_item_and_its_subtotal_is_cut_into_their_columns():
    def line(txt, x0, x1, y):
        return (txt, [x0, y, x1, y + 9], [(txt, (x0, x1))])
    pieces, labels = _fused_table([
        [[line("(i) Investments", 62, 124, 100)], [line("19409.05", 268, 305, 100)]],
        [[line("(iii) Others", 62, 103, 112)], [("324.21 19736.95", [278, 112, 351, 121],
                                                 [("324.21", (278, 305)), ("19736.95", (314, 351))])]],
        [[line("Total", 48, 80, 124)], [line("42772.47", 314, 351, 124)]]], ["Particulars", "31st March, 2026"])
    pieces2, labels2, doc = _doc([(pieces, labels)])
    t = _blocks(doc, "table")[0]
    g = t["page_groups"][0]
    cells = [[_text(doc, c["runs"]).strip() for c in r["cells"]] for r in g["rows"]]
    assert cells == [["(i) Investments", "19409.05", ""], ["(iii) Others", "324.21", "19736.95"], ["Total", "", "42772.47"]]
    assert [c.get("colspan", 1) for c in g["header_rows"][0] if _text(doc, c["runs"]).strip()] == [1, 2]
    report = verify(doc, pieces2, labels2)
    assert _check(report, "tables")["pass"] and _check(report, "ids")["pass"] and _check(report, "words")["pass"]


def test_a_value_glued_to_the_next_breakdowns_label_goes_to_its_own_column():
    def line(txt, x0, x1, y):
        return (txt, [x0, y, x1, y + 9], [(txt, (x0, x1))])
    pieces, labels = _fused_table([
        [[line("Exports", 111, 166, 100)], [("+1,550 Volume", [206, 100, 254, 109], [("+1,550", (206, 225)), ("Volume", (232, 254))])]],
        [[line("US dollar", 117, 137, 110)], [("+450 Value chain", [211, 110, 271, 119], [("+450", (211, 224)), ("Value", (232, 250)), ("chain", (252, 271))])]],
        [[line("Euro", 117, 137, 120)], [line("+800", 211, 224, 120), line("Finance", 232, 258, 120)]]], ["*1", "*2"])
    pieces2, labels2, doc = _doc([(pieces, labels)])
    g = _blocks(doc, "table")[0]["page_groups"][0]
    cells = [[_text(doc, c["runs"]).strip() for c in r["cells"]] for r in g["rows"]]
    assert cells == [["Exports", "+1,550", "Volume"], ["US dollar", "+450", "Value chain"], ["Euro", "+800", "Finance"]]
    assert _blocks(doc, "table")[0]["part_columns"] == [2]          # (cut from the column on its left)
    assert _check(verify(doc, pieces2, labels2), "tables")["pass"]


def test_a_column_of_one_figure_per_cell_is_not_cut():
    def line(txt, x0, x1, y):
        return (txt, [x0, y, x1, y + 9], [(txt, (x0, x1))])
    pieces, labels = _fused_table([
        [[line("Sales", 62, 124, 100)], [line("19409.05", 268, 305, 100)]],
        [[line("Total", 48, 80, 124)], [line("42772.47", 314, 351, 124)]]], ["Particulars", "2026"])
    _p, _l, doc = _doc([(pieces, labels)])
    g = _blocks(doc, "table")[0]["page_groups"][0]
    assert [len(r["cells"]) for r in g["rows"]] == [2, 2]


def test_a_header_line_placed_by_its_x_spans_the_columns_cut_under_it():
    def line(txt, x0, x1, y):
        return (txt, [x0, y, x1, y + 9], [(txt, (x0, x1))])
    pieces, labels = _fused_table([
        [[line("(i) Investments", 62, 124, 100)], [line("19409.05", 268, 305, 100)]],
        [[line("(iii) Others", 62, 103, 112)], [("324.21 19736.95", [278, 112, 351, 121],
                                                 [("324.21", (278, 305)), ("19736.95", (314, 351))])]],
        [[line("Total", 48, 80, 124)], [line("42772.47", 314, 351, 124)]]], ["31st March, 2026"])
    head = labels["blocks"][-1]["header_rows"][0][0][0]
    next(p for p in pieces["pieces"] if p["id"] == head)["bbox"] = [262, 70, 352, 80]
    _p, _l, doc = _doc([(pieces, labels)])
    g = _blocks(doc, "table")[0]["page_groups"][0]
    assert [[_text(doc, c["runs"]).strip() for c in r["cells"]] for r in g["rows"]][1] == ["(iii) Others", "324.21", "19736.95"]
    assert [(_text(doc, c["runs"]).strip(), c.get("colspan", 1)) for c in g["header_rows"][0]] == [("", 1), ("31st March, 2026", 2)]


def test_a_cut_columns_header_lines_set_side_by_side_go_each_over_its_own_column():
    # (the annual report's changes in equity: three reserves' columns read as one, their header
    # lines set side by side over them)
    def line(txt, x0, x1, y):
        return (txt, [x0, y, x1, y + 9], [(txt, (x0, x1))])
    pieces, labels = _fused_table([
        [[line("Balance at the start", 62, 150, 100)],
         [line("–", 300, 304, 100), line("0.14", 340, 356, 100), line("47729.22", 390, 425, 100)]],
        [[line("Profit for the year", 62, 140, 112)],
         [line("–", 300, 304, 112), line("–", 352, 356, 112), line("20286.42", 390, 425, 112)]]],
        ["Particulars", "General Reserve"])
    cell = labels["blocks"][-1]["header_rows"][0][1]
    next(p for p in pieces["pieces"] if p["id"] == cell[0])["bbox"] = [280, 70, 306, 80]
    for k, (txt, box) in enumerate((("Subsidy Reserve", [332, 70, 358, 80]), ("Retained Earnings", [388, 70, 426, 80]))):
        pieces["pieces"].append({"id": f"p1-t9{k}", "text": txt, "bbox": box, "size": 8})
        cell.append(f"p1-t9{k}")
    pieces2, labels2, doc = _doc([(pieces, labels)])
    g = _blocks(doc, "table")[0]["page_groups"][0]
    assert [(_text(doc, c["runs"]).strip(), c.get("colspan", 1)) for c in g["header_rows"][0]] == \
        [("Particulars", 1), ("General Reserve", 1), ("Subsidy Reserve", 1), ("Retained Earnings", 1)]
    assert [[_text(doc, c["runs"]).strip() for c in r["cells"]] for r in g["rows"]] == \
        [["Balance at the start", "–", "0.14", "47729.22"], ["Profit for the year", "–", "–", "20286.42"]]
    assert _check(verify(doc, pieces2, labels2), "tables")["pass"]


def test_breakdown_names_set_over_their_items_head_their_items_and_values():
    # (Toyota p20/p21: "*1 内訳" over its items, each item's value then the next breakdown's items:
    # the labels read "value + next items" as one column; cut apart, each name heads its own items
    # and their values, not the next breakdown's)
    def line(txt, x0, x1, y):
        return (txt, [x0, y, x1, y + 6], [(txt, (x0, x1))])
    pieces, labels = _fused_table([
        [[line("Exports", 111, 166, 100)], [("+1,550 Volume", [206, 100, 254, 106], [("+1,550", (206, 225)), ("Volume", (232, 254))])],
         [line("+100", 352, 366, 100)]],
        [[line("US dollar", 117, 150, 110)], [("+450 Value chain", [211, 110, 271, 116], [("+450", (211, 224)), ("Value", (232, 250)), ("chain", (252, 271))])],
         [line("+300", 352, 366, 110)]]], ["*1 内訳", "*2 内訳", "x"])
    heads = labels["blocks"][-1]["header_rows"][0]
    heads[2] = []                                       # (no header over the last values, as printed)
    for cell, box in zip(heads, ([111, 58, 130, 64], [227, 58, 245, 64])):
        next(p for p in pieces["pieces"] if p["id"] == cell[0])["bbox"] = box
    pieces2, labels2, doc = _doc([(pieces, labels)])
    g = _blocks(doc, "table")[0]["page_groups"][0]
    assert [[_text(doc, c["runs"]).strip() for c in r["cells"]] for r in g["rows"]] == \
        [["Exports", "+1,550", "Volume", "+100"], ["US dollar", "+450", "Value chain", "+300"]]
    assert [(_text(doc, c["runs"]).strip(), c.get("colspan", 1)) for c in g["header_rows"][0] if _text(doc, c["runs"]).strip()] == \
        [("*1 内訳", 2), ("*2 内訳", 2)]
    assert _check(verify(doc, pieces2, labels2), "tables")["pass"]


def test_a_continued_pages_lines_go_in_the_tables_own_columns_where_they_print():
    # (the annual report's changes in equity continued on p4: the labels read two of the table's
    # columns as one there; each line goes to the column it prints in, as on the first page)
    pages = [_note_page(1, "9. Current Investments", ["Bond A", "Bond B"], title="Notes to the Accounts"),
             _note_page(2, "9. Current Investments (Contd.)", ["Bond C", "Bond D"])]
    tb2 = pages[1][1]["blocks"][-1]
    for r in tb2["header_rows"] + tb2["rows"]:
        r[1] = r[1] + r[2]                               # (the two amounts' columns read as one)
        del r[2]
    pieces, labels, doc = _doc(pages)
    (t,) = _blocks(doc, "table")
    assert [g["page"] for g in t["page_groups"]] == [1, 2]
    g2 = t["page_groups"][1]
    assert [[_text(doc, c["runs"]).strip() for c in r["cells"]] for r in g2["rows"]] == [["Bond C", "10", "9"], ["Bond D", "11", "10"]]
    assert [_text(doc, c["runs"]).strip() for c in g2["header_rows"][0]] == ["Particulars", "As at 2026", "As at 2025"]
    report = verify(doc, pieces, labels)
    assert _check(report, "tables")["pass"] and _check(report, "ids")["pass"]


def test_a_continued_page_set_further_right_still_goes_in_the_tables_own_columns():
    # (the annual report's cash flow statement continued on p6, a facing page set 17pt right of p5,
    # amounts set right-aligned: the "–" of the first amounts' column prints inside where the second
    # column stands on p5; the table's columns move with the page's edges, so it stays in its own)
    pages = [_note_page(1, "9. Current Investments", ["Bond A", "Bond B"], title="Notes to the Accounts"),
             _note_page(2, "9. Current Investments (Contd.)", ["Bond C", "Bond D"])]
    cols = {1: (200, 260), 2: (270, 330)}
    texts = {1: [("2000.00", "(15694.23)"), ("–", "–")], 2: [("–", "9.02"), ("41.52", "8.09")]}
    for n, (pcs, lab) in enumerate(pages, 1):
        by = {pc["id"]: pc for pc in pcs["pieces"]}
        tb = lab["blocks"][-1]
        dx = 0 if n == 1 else 17
        for c, ids in enumerate(tb["header_rows"][0][1:], 1):
            by[ids[0]]["bbox"] = [cols[c][0], by[ids[0]]["bbox"][1], cols[c][1], by[ids[0]]["bbox"][3]]
        for r, row in enumerate(tb["rows"]):
            for c, ids in enumerate(row[1:], 1):
                t = texts[n][r][c - 1]
                by[ids[0]].update(text=t, bbox=[cols[c][1] - 6 * len(t), by[ids[0]]["bbox"][1], cols[c][1], by[ids[0]]["bbox"][3]])
        for pc in pcs["pieces"]:
            pc["bbox"] = [pc["bbox"][0] + dx, pc["bbox"][1], pc["bbox"][2] + dx, pc["bbox"][3]]
    tb2 = pages[1][1]["blocks"][-1]
    for r in tb2["header_rows"] + tb2["rows"]:
        r[1] = r[1] + r[2]                               # (the two amounts' columns read as one)
        del r[2]
    pieces, labels, doc = _doc(pages)
    (t,) = _blocks(doc, "table")
    g2 = t["page_groups"][1]
    assert [[_text(doc, c["runs"]).strip() for c in r["cells"]] for r in g2["rows"]] == [["Bond C", "–", "9.02"], ["Bond D", "41.52", "8.09"]]
    assert [_text(doc, c["runs"]).strip() for c in g2["header_rows"][0]] == ["Particulars", "As at 2026", "As at 2025"]

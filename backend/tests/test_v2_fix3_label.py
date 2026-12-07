"""Fix round 3, label post-steps: a paragraph of lines each opened by a list mark is a list; a heading
printed in the page's top band (a slide's tagline) reads first."""

from __future__ import annotations

def test_a_paragraph_of_marked_lines_becomes_a_list_and_a_top_tagline_reads_first():
    from app.v2 import label as lb
    page = {"page": 1, "width": 960, "height": 540, "images": [], "drawings": [], "text": [
        {"id": "p1-t1", "text": "Others", "bbox": [29, 24, 160, 48]},
        {"id": "p1-t2", "text": "▪ Dairy, Snacks (20%+ growth)", "bbox": [44, 104, 716, 123]},
        {"id": "p1-t3", "text": "▪ Atta performance reflects", "bbox": [44, 133, 778, 151]},
        {"id": "p1-t4", "text": "transient factors", "bbox": [60, 152, 300, 170]},
        {"id": "p1-t5", "text": "▪ Notebooks rebound", "bbox": [44, 180, 371, 198]},
        {"id": "p1-t6", "text": "Robust Revenue growth", "bbox": [681, 14, 856, 32]},
        {"id": "p1-t7", "text": "+16% (ex-Staples)", "bbox": [704, 36, 833, 54]},
        {"id": "p1-t8", "text": "Revenue up in a year of change.", "bbox": [44, 300, 400, 318]}]}
    labelled = {"page": 1, "title_ids": ["p1-t1"], "blocks": [
        {"type": "heading", "level": 1, "ids": ["p1-t1"]},
        {"type": "paragraph", "ids": ["p1-t2", "p1-t3", "p1-t4", "p1-t5"]},
        {"type": "paragraph", "ids": ["p1-t8"]},
        {"type": "heading", "level": 2, "ids": ["p1-t6", "p1-t7"]}]}
    assert lb.marked_lines(page, labelled) == 1
    lst = labelled["blocks"][1]
    assert lst["type"] == "list" and [it["ids"] for it in lst["items"]] == [["p1-t2"], ["p1-t3", "p1-t4"], ["p1-t5"]]
    assert labelled["blocks"][2]["type"] == "paragraph"            # (a single line: no list)
    assert lb.top_heading_first(page, labelled) == 1
    assert [b["ids"] if "ids" in b and b["ids"] else b["type"] for b in labelled["blocks"]] == \
        [["p1-t1"], ["p1-t6", "p1-t7"], "list", ["p1-t8"]]
    assert lb.top_heading_first(page, labelled) == 0              # (in place: nothing moves again)

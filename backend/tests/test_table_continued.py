"""A table carried over to the next PDF page is one table on the web page: the next page's rows
join it under the one header, and its first row carries that page's anchor (#pN), so links and the
page map still land where the page starts. Only a continuation joins: the next page's first shown
block is a table of the same columns under the same column names, with nothing between but a repeat
of the running title; a page's corner logo, which the web page doesn't draw, is no break."""

from __future__ import annotations

import copy

from app.render import site

HEAD = [[{"colspan": 1, "runs": [{"t": "Face Value"}]}, {"colspan": 1, "runs": [{"t": "Number"}]},
         {"colspan": 1, "runs": [{"t": "₹ Crores"}]}]]


def table(bid, page, names, head=HEAD):
    return {"id": bid, "type": "table", "source": {"page": page}, "columns": [{"label": ""}] * 3, "header_rows": head,
            "rows": [{"label": [{"t": n}], "label_text": n, "cells": [{"runs": []}] * 3} for n in names]}


def section(sid, page, blocks, heading="Notes to the Financial Statements"):
    return {"id": sid, "source": {"page": page}, "heading_text": heading, "heading": [{"t": heading}] if heading else [],
            "blocks": blocks}


def logo(bid, page):
    return {"id": bid, "type": "chart", "source": {"page": page}}


def join(sections, **kw):
    doc_order = {s["id"]: list(s["blocks"]) for s in sections}
    anchors = {s["id"]: [s["source"]["page"]] for s in sections}
    out = site.join_continued_tables(sections, doc_order, {}, anchors, quiet=set(), hidden=set(), pictures={},
                                     silent=lambda b: b["type"] == "chart", **kw)
    return out, doc_order, anchors


def test_a_schedule_over_three_pages_is_one_table_with_each_pages_anchor_on_its_first_row():
    secs = [section("s1", 19, [logo("c1", 19), table("t1", 19, ["Brought forward", "Sproutlife", "Carried over"])]),
            section("s2", 20, [logo("c2", 20), table("t2", 20, ["Brought forward", "Blupin", "Carried over"])]),
            section("s3", 21, [table("t3", 21, ["Brought forward", "Zero Coupon 2026", "Carried over"]),
                               {"id": "p1", "type": "paragraph", "source": {"page": 21}}])]
    before = copy.deepcopy(secs)
    out, doc_order, anchors = join(secs)
    joined = [b for b in doc_order["s1"] if b["type"] == "table"][0]
    assert [r["label_text"] for r in joined["rows"]] == ["Brought forward", "Sproutlife", "Carried over"] * 1 + \
        ["Brought forward", "Blupin", "Carried over", "Brought forward", "Zero Coupon 2026", "Carried over"]
    assert [r.get("page_start") for r in joined["rows"]] == [None, None, None, 20, None, None, 21, None, None]
    assert joined["header_rows"] == HEAD                          # the header once
    # the later pages keep what else they have (the logo drawing nothing, the paragraph after the table)
    assert [b["id"] for b in doc_order["s2"]] == ["c2"] and [b["id"] for b in doc_order["s3"]] == ["p1"]
    assert out["rows"] == {20: "s1", 21: "s1"} and out["moved"] == {"t2", "t3"} and out["emptied"] == {"s2"}
    # each page's anchor moved onto its first row: never two elements with one id
    assert anchors == {"s1": [19], "s2": [], "s3": []}
    assert secs == before                                         # the schema itself is untouched


def test_only_a_continuation_joins():
    other = [[{"colspan": 3, "runs": [{"t": "As at 31st March, 2026"}]}]]
    cases = {
        "another heading between": [section("s1", 5, [table("t1", 5, ["A"])]),
                                    section("s2", 6, [table("t2", 6, ["B"])], heading="6. Other Financial Assets")],
        "other column names": [section("s1", 5, [table("t1", 5, ["A"])]), section("s2", 6, [table("t2", 6, ["B"], head=other)])],
        "text between": [section("s1", 5, [table("t1", 5, ["A"])]),
                         section("s2", 6, [{"id": "p", "type": "paragraph", "source": {"page": 6}}, table("t2", 6, ["B"])])],
        "not the next page": [section("s1", 5, [table("t1", 5, ["A"])]), section("s2", 7, [table("t2", 7, ["B"])])],
    }
    for why, secs in cases.items():
        out, doc_order, _a = join(secs)
        assert not out["rows"], why
        assert [b["id"] for b in doc_order["s2"] if b["type"] == "table"] == ["t2"], why
    # nor across two chapter pages
    secs = [section("s1", 5, [table("t1", 5, ["A"])]), section("s2", 6, [table("t2", 6, ["B"])])]
    out, _d, _a = join(secs, chapter_of={"s1": 0, "s2": 1})
    assert not out["rows"]


def test_the_joined_rows_carry_the_page_anchor_and_stay_shown():
    rows = [{"label": [{"t": f"Row {k}"}], "label_text": f"Row {k}", "cells": [{"runs": []}]} for k in range(20)]
    rows[14] = dict(rows[14], page_start=20)
    b = {"id": "b9", "type": "table", "header_rows": [], "columns": [{"label": ""}], "unit": None, "caption": None, "rows": rows}
    src = '{% from "_macros.html" import table with context %}{{ table(b, figures, sec, m) }}'
    html = site._ENV.from_string(src).render(b=b, figures={}, sec={"id": "s1", "heading": None, "type": "other"}, m={})
    assert '<tr id="p20"' in html and html.count('id="p20"') == 1
    # a long table holding a page's anchor is not folded behind "Show all rows": the anchor must show
    assert "rows-toggle" not in html and 'class="extra"' not in html
    assert 'tr[id^="p"]{scroll-margin-top:92px}' in site.WEB_CSS + site.BASE_CSS

"""v2 step 2: the model's labels checked and settled by code (app/v2/label.py), with a fake model.

  - every piece id ends in exactly one block: ids left out or used twice go to one repair call that
    lists only them; what is still wrong after it is settled by code (an "unassigned" block; a
    doubled id kept in its first block), never lost silently;
  - ids the model invents are dropped; the spec's shapes (rows of cells, node id lists) come out;
  - a chart's focused reading takes its title and values from the lines in its crop, moving them
    out of plain blocks, never from the page's title or another chart; the chart check flags
    numbers in its plot left unused and printed numbers with no points;
  - responses are cached on disk, rate limits are retried, both providers' requests are well formed.
"""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

import pymupdf

from app.v2 import label as lb
from app.v2.pieces import all_ids

PROVIDER = lb.Provider("gmi", "test-model", "secret-key", "https://example.invalid/v1", 2)


def _page(n: int = 1) -> dict:
    t = lambda k, text, y: {"id": f"p{n}-t{k}", "text": text, "bbox": [40, y, 300, y + 12], "size": 10,  # noqa: E731
                            "bold": False, "italic": False, "colour": "#000000", "font": "Helvetica"}
    return {"page": n, "width": 600, "height": 400,
            "text": [t(1, "Results", 20), t(2, "Sales grew", 60), t(3, "in every market", 74), t(4, "Page 1", 380)],
            "images": [{"id": f"p{n}-i1", "bbox": [320, 100, 560, 300], "xref": 5, "pixels": [100, 80],
                        "format": "png", "name": "x5.png"}],
            "drawings": [{"id": f"p{n}-d1", "bbox": [0, 0, 600, 400], "fill": "#ffffff", "stroke": None, "paths": 1}]}


def _resp(answer: dict, tin: int = 100, tout: int = 20) -> dict:
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}],
            "usageMetadata": {"promptTokenCount": tin, "candidatesTokenCount": tout, "thoughtsTokenCount": 0}}


class Fake:
    """A model that answers each kind of call from a script, and records what it was sent."""

    def __init__(self, page_answer: dict, repair_answer: dict | None = None, chart_answer: dict | None = None):
        self.page_answer, self.repair_answer, self.chart_answer = page_answer, repair_answer, chart_answer
        self.sent: list[tuple[str, str]] = []

    def __call__(self, parts, schema, *, provider):
        kind = {id(lb.PAGE_SCHEMA): "page", id(lb.REPAIR_SCHEMA): "repair", id(lb.CHART_SCHEMA): "chart"}[id(schema)]
        self.sent.append((kind, parts[1]["text"]))
        return _resp({"page": self.page_answer, "repair": self.repair_answer, "chart": self.chart_answer}[kind])


def _label(fake: Fake, page: dict | None = None, **kw) -> dict:
    page = page or _page()
    return lb.label_page(page, 3, b"jpeg", sha="0" * 64, provider=PROVIDER, call=fake, **kw)


GOOD = {"page_title": "Results", "title_ids": ["p1-t1"], "page_role": "content", "continues_previous": False, "blocks": [
    {"type": "heading", "level": 1, "ids": ["p1-t1"]},
    {"type": "paragraph", "ids": ["p1-t2", "p1-t3"]},
    {"type": "image", "image_kind": "photo", "description": "", "ids": ["p1-i1"], "caption_ids": []},
    {"type": "header_footer", "ids": ["p1-t4"]},
    {"type": "decoration", "ids": ["p1-d1"]}]}


def test_a_page_covered_once_needs_no_repair():
    fake = Fake(GOOD)
    out = _label(fake)
    assert [k for k, _ in fake.sent] == ["page"]
    cov = out["meta"]["coverage"]
    assert cov["first_pass"] == {"once": 6, "missing": 0, "doubled": 0, "invented": 0, "text_in_decoration": 0} and cov["repair"] is None
    assert out["page_title"] == "Results" and out["title_ids"] == ["p1-t1"]
    assert "description" not in out["blocks"][2]                 # ("" says nothing)
    assert out["meta"]["tokens_in"] == 100 and out["meta"]["tokens_thinking"] == 0


def test_missing_and_doubled_ids_go_to_one_repair_call_that_lists_only_them():
    first = {**GOOD, "blocks": [
        {"type": "heading", "level": 1, "ids": ["p1-t1"]},
        {"type": "paragraph", "ids": ["p1-t2", "p1-t3", "p1-t4"]},          # the footer doubled...
        {"type": "header_footer", "ids": ["p1-t4"]},
        {"type": "decoration", "ids": ["p1-d1", "p1-x9"]}]}                 # ...the image left out, an id invented
    repair = {"assign": [{"id": "p1-t4", "block": 2, "new_type": "paragraph"},
                         {"id": "p1-i1", "block": -1, "new_type": "image"}]}
    fake = Fake(first, repair)
    out = _label(fake)
    assert [k for k, _ in fake.sent] == ["page", "repair"]
    problems = fake.sent[1][1].split("PROBLEM IDS")[1]
    assert "p1-i1" in problems and "p1-t4" in problems and "p1-t2 " not in problems and "p1-d1" not in problems
    cov = out["meta"]["coverage"]
    assert cov["first_pass"] == {"once": 4, "missing": 1, "doubled": 1, "invented": 1, "text_in_decoration": 0}
    assert cov["repair"] == {"missing": 0, "doubled": 0, "cached": False}
    assert cov["unassigned"] == 0 and cov["doubles_kept_first"] == 0
    blocks = out["blocks"]
    assert blocks[1]["ids"] == ["p1-t2", "p1-t3"] and next(b for b in blocks if b["type"] == "header_footer")["ids"] == ["p1-t4"]
    assert [b["type"] for b in blocks].index("image") < [b["type"] for b in blocks].index("header_footer")   # (where it's printed)
    assert {"type": "image", "ids": ["p1-i1"], "image_kind": "other_image"} in blocks
    assert all("p1-x9" not in lb.block_ids(b) for b in blocks)
    lb.finish(out, _page())
    assert out["meta"]["coverage"]["assigned_once"] == 6


def test_whatever_the_repair_leaves_wrong_is_settled_by_code_never_lost():
    first = {**GOOD, "blocks": [
        {"type": "heading", "level": 1, "ids": ["p1-t1"]},
        {"type": "paragraph", "ids": ["p1-t2", "p1-t3", "p1-t4"]},
        {"type": "header_footer", "ids": ["p1-t4"]}]}                        # image and backdrop left out
    fake = Fake(first, {"assign": [{"id": "p1-t4", "block": 0, "new_type": "paragraph"}]})   # a block that never held it
    out = lb.finish(_label(fake), _page())
    cov = out["meta"]["coverage"]
    assert cov["unassigned"] == 2 and cov["doubles_kept_first"] == 1
    assert cov["assigned_once"] == 4 and cov["missing"] == 0 and cov["doubled"] == 0
    left = [b for b in out["blocks"] if b["type"] == "unassigned"]
    assert left == [{"type": "unassigned", "ids": ["p1-i1", "p1-d1"]}]
    assert next(b for b in out["blocks"] if b["type"] == "paragraph")["ids"] == ["p1-t2", "p1-t3", "p1-t4"]
    assert all(b["type"] != "header_footer" for b in out["blocks"])


def test_a_failed_repair_call_still_settles_the_page(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def call(parts, schema, *, provider):
        if schema is lb.REPAIR_SCHEMA:
            raise lb.LabelError("HTTP 500")
        return _resp({**GOOD, "blocks": GOOD["blocks"][:2]})
    out = lb.finish(_label(call), _page())
    assert out["meta"]["coverage"]["repair"] == {"error": "gmi: HTTP 500 / gmi: HTTP 500"}   # (tried twice; no fallback key)
    assert next(b for b in out["blocks"] if b["type"] == "unassigned") == {"type": "unassigned", "ids": ["p1-t4", "p1-i1", "p1-d1"]}


def test_tables_and_diagrams_come_out_in_the_specs_shape():
    page = _page()
    answer = {**GOOD, "blocks": [
        {"type": "table", "title_ids": ["p1-t1"], "ids": ["p1-d1"],
         "header_rows": [{"cells": [{"ids": []}, {"ids": ["p1-t2"]}]}],
         "rows": [{"cells": [{"ids": ["p1-t3"]}, {"ids": ["p1-t4", "p1-t3"]}]}]},    # p1-t3 twice in the table
        {"type": "diagram", "diagram_kind": "process_steps", "description": "", "title_ids": [],
         "nodes": [{"ids": ["p1-i1"]}], "edges": [], "ids": []}]}
    out = lb.normalise(answer, page)
    table, diagram = out["blocks"]
    assert table["header_rows"] == [[[], ["p1-t2"]]] and table["rows"] == [[["p1-t3"], ["p1-t4"]]]
    assert diagram["nodes"] == [["p1-i1"]]
    assert lb.coverage(all_ids(page), out["blocks"])["doubled"] == {}


CHART_PAGE_ANSWER = {"page_title": "Results", "title_ids": ["p1-t1"], "page_role": "content", "blocks": [
    {"type": "heading", "level": 1, "ids": ["p1-t1"]},
    {"type": "paragraph", "ids": ["p1-t2"]},                                  # the chart's title, read as text
    {"type": "chart", "chart_kind": "bar_vertical", "description": "", "title_ids": [], "ids": ["p1-i1", "p1-t3"]},
    {"type": "header_footer", "ids": ["p1-t4"]},
    {"type": "decoration", "ids": ["p1-d1"]}]}


def _chart_page() -> dict:
    page = _page()
    page["text"][1]["bbox"] = [320, 84, 500, 96]                              # "Sales grew": over the chart
    page["text"][2].update(text="42", bbox=[400, 200, 420, 212])             # a value printed on the chart
    return page


def test_a_charts_focused_reading_takes_its_title_and_values_from_its_crop():
    page = _chart_page()
    chart = {"charts": [{"title_ids": ["p1-t2", "p1-t1"], "title": "Sales grew", "chart_kind": "bar_vertical",
                         "description": "", "unit": "%", "series": [], "values_printed": True,
                         "points": [{"label": "2025", "series": "", "value": "42", "value_id": "p1-t3"},
                                    {"label": "2026", "series": "", "value": "45", "value_id": None}],
                         "label_ids": ["p1-t4"], "note_ids": [], "piece_ids": ["p1-i1", "p1-d1"]}]}
    labelled = _label(Fake(CHART_PAGE_ANSWER))
    region = lb.chart_region(page, labelled["blocks"][2])
    lines = lb.chart_lines(page, labelled, 2, region)
    assert [t["id"] for t in lines] == ["p1-t2", "p1-t3"]                     # never the page title or the footer
    lb.merge_chart(labelled, 2, chart, {t["id"] for t in lines})
    lb.finish(labelled, page)
    b = next(blk for blk in labelled["blocks"] if blk["type"] == "chart")
    assert b["title_ids"] == ["p1-t2"] and b["title"] == "Sales grew"          # the page's title stays the page's
    assert b["points"][0]["value_id"] == "p1-t3" and b["points"][1]["value_id"] is None
    assert b["ids"] == ["p1-i1"] and b["check"] == {"ok": True}
    assert all(blk["type"] != "paragraph" for blk in labelled["blocks"])      # its only line moved to the chart
    assert labelled["meta"]["coverage"]["assigned_once"] == 6


def test_a_block_holding_two_charts_comes_out_as_two_in_its_place():
    page = _chart_page()
    page["images"].append({"id": "p1-i2", "bbox": [320, 310, 560, 390], "xref": 6, "pixels": [90, 40],
                           "format": "png", "name": "x6.png"})
    answer = {**CHART_PAGE_ANSWER, "blocks": [dict(b, ids=b["ids"] + ["p1-i2"]) if b["type"] == "chart" else b
                                              for b in CHART_PAGE_ANSWER["blocks"]]}
    labelled = _label(Fake(answer), page=page)
    k = next(i for i, b in enumerate(labelled["blocks"]) if b["type"] == "chart")
    region = lb.chart_region(page, labelled["blocks"][k])
    allowed = {t["id"] for t in lb.chart_lines(page, labelled, k, region)}
    two = {"charts": [
        {"title_ids": [], "title": "A", "chart_kind": "bar_vertical", "description": "", "unit": "", "series": [],
         "values_printed": True, "points": [{"label": "x", "series": "", "value": "42", "value_id": "p1-t3"}],
         "label_ids": [], "note_ids": [], "piece_ids": ["p1-i1", "p1-i9"]},          # (an id not its own: ignored)
        {"title_ids": ["p1-t2"], "title": "Sales grew", "chart_kind": "pie", "description": "", "unit": "%",
         "series": [], "values_printed": False, "points": [{"label": "y", "series": "", "value": "", "value_id": None}],
         "label_ids": [], "note_ids": [], "piece_ids": ["p1-i2", "p1-i1"]}]}             # (p1-i1 is the first's)
    lb.merge_chart(labelled, k, two, allowed)
    lb.finish(labelled, page)
    charts = [b for b in labelled["blocks"] if b["type"] == "chart"]
    assert [c["title"] for c in charts] == ["A", "Sales grew"] and [c["chart_kind"] for c in charts] == ["bar_vertical", "pie"]
    assert charts[0]["ids"] == ["p1-i1"] and charts[1]["ids"] == ["p1-i2"] and charts[1]["title_ids"] == ["p1-t2"]
    assert labelled["meta"]["coverage"]["assigned_once"] == 7 and labelled["meta"]["coverage"]["doubled"] == 0


def test_the_chart_check_flags_unused_numbers_and_printed_numbers_without_points():
    page = _chart_page()
    labelled = _label(Fake({**CHART_PAGE_ANSWER, "blocks": [
        {"type": "heading", "level": 1, "ids": ["p1-t1"]},
        {"type": "paragraph", "ids": ["p1-t2", "p1-t3"]},                    # the value "42" read as a paragraph
        {"type": "chart", "chart_kind": "bar_vertical", "description": "", "title_ids": [], "ids": ["p1-i1"]},
        {"type": "header_footer", "ids": ["p1-t4"]},
        {"type": "decoration", "ids": ["p1-d1"]}]}))
    lb.finish(labelled, page)
    assert labelled["blocks"][2]["check"] == {"ok": False, "unused_numbers": ["p1-t3"]}
    page2 = _chart_page()
    labelled = _label(Fake(CHART_PAGE_ANSWER))
    lb.finish(labelled, page2)
    assert labelled["blocks"][2]["check"] == {"ok": True}                    # (a number in its ids may be a tick)
    labelled["blocks"][2]["values_printed"] = True                         # (its reading says values are printed)
    lb.finish(labelled, page2)
    assert labelled["blocks"][2]["check"] == {"ok": False, "no_points": True}


def test_label_runs_pages_then_charts_without_the_network(tmp_path):
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=600, height=400)
    pdf = doc.tobytes()
    pages = [_chart_page(), _chart_page()]
    pages[1] = json.loads(json.dumps(pages[0]).replace('"p1-', '"p2-'))
    pages[1]["page"] = 2
    pages[1]["text"][0]["text"] = "Outlook"                                   # (its own title, not a running header)
    answers = {1: CHART_PAGE_ANSWER, 2: json.loads(json.dumps(CHART_PAGE_ANSWER).replace('"p1-', '"p2-'))}
    calls = []

    def call(parts, schema, *, provider):
        n = int(parts[1]["text"].split("PAGE ")[1].split()[0].rstrip(","))
        if schema is lb.SECOND_SCHEMA:
            calls.append((n, "second"))
            return _resp({"points": [{"n": 0, "label": "A", "series": "", "value": "42"}]})
        calls.append((n, "chart" if schema is lb.CHART_SCHEMA else "page"))
        if schema is lb.CHART_SCHEMA:
            return _resp({"charts": [{"title_ids": [], "title": "", "chart_kind": "bar_vertical", "description": "",
                                      "unit": "", "series": [], "values_printed": True, "label_ids": [], "note_ids": [],
                                      "piece_ids": [f"p{n}-i1"],
                                      "points": [{"label": "A", "series": "", "value": "42", "value_id": f"p{n}-t3"}]}]})
        return _resp(answers[n])
    got = lb.label(pdf, pages, provider=PROVIDER, cache_dir=str(tmp_path), call=call)
    assert [p["page"] for p in got] == [1, 2]
    # (a page with a chart, and each chart area, are read twice, independently: here they agree)
    assert sorted(calls) == [(n, kind) for n in (1, 2) for kind in ("chart", "chart", "page", "page", "second")]
    for p in got:
        assert p["meta"]["coverage"]["assigned_once"] == 6 and p["meta"]["charts"]["calls"] == 1
        assert p["meta"]["tokens_in"] == 500                                   # (pages, charts, second read)
        assert p["meta"]["consistency"] == {"agree": True, "tiebreak": None, "read_twice": True,
                                            "charts": {"agree": 1, "tiebreak": 0}}
    again = lb.label(pdf, pages, provider=PROVIDER, cache_dir=str(tmp_path), call=call)   # all from the disk cache
    assert len(calls) == 10 and again[0]["meta"]["cached"] and again[0]["blocks"] == got[0]["blocks"]


def test_rate_limits_are_retried_with_waits_and_other_errors_are_not():
    waits, tries = [], []

    def post(provider, parts, schema, thinking):
        tries.append(thinking)
        if len(tries) < 3:
            raise urllib.error.HTTPError("u", 429, "busy", {}, io.BytesIO(b'{"retryDelay": "7s"} secret-key'))
        return {"ok": True}
    assert lb.call_model([], {}, provider=PROVIDER, post=post, sleep=waits.append) == {"ok": True}
    assert len(waits) == 2 and all(w >= 7 for w in waits)

    def refused(provider, parts, schema, thinking):
        raise urllib.error.HTTPError("u", 403, "no", {}, io.BytesIO(b"denied for secret-key"))
    try:
        lb.call_model([], {}, provider=PROVIDER, post=refused, sleep=waits.append)
        raise AssertionError("a refusal is not retried")
    except lb.LabelError as e:
        assert "403" in str(e) and "secret-key" not in str(e)               # the key is never repeated


def test_the_providers_requests_are_well_formed():
    parts = [{"text": "hello"}, {"inline_data": {"mime_type": "image/jpeg", "data": "QUJD"}}]
    body = lb._gmi_body(parts, lb.PAGE_SCHEMA, "google/model")
    assert body["temperature"] == 0 and body["model"] == "google/model"
    assert body["messages"][0]["content"][1] == {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,QUJD"}}
    schema = body["response_format"]["json_schema"]["schema"]
    assert schema["type"] == "object" and schema["additionalProperties"] is False
    assert list(schema["properties"]) == ["page_title", "title_ids", "page_role", "continues_previous", "blocks"]
    chart = lb.json_schema(lb.CHART_SCHEMA)["properties"]["charts"]["items"]["properties"]["points"]["items"]["properties"]["value_id"]
    assert chart == {"type": ["string", "null"]}
    g = lb._gemini_body(parts, lb.PAGE_SCHEMA, True)["generationConfig"]
    assert g["temperature"] == 0 and g["thinkingConfig"] == {"thinkingLevel": "minimal"}
    # a decoding seed fixed by the request's text: the same request, the same seed; another request
    # (a page's second, independent reading), another seed
    assert body["seed"] == g["seed"] == lb.seed_of(parts) == lb._gmi_body(parts, lb.PAGE_SCHEMA, "m")["seed"]
    assert lb.seed_of([{"text": "hello B"}]) != body["seed"] and 0 <= body["seed"] < 2 ** 31
    resp = lb._from_gmi({"choices": [{"message": {"content": '{"a": 1}'}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 10, "completion_tokens": 4,
                                   "completion_tokens_details": {"reasoning_tokens": 0}}})
    assert lb._answer(resp) == {"a": 1} and lb._usage(resp) == {"in": 10, "out": 4, "thinking": 0}


def test_the_provider_is_a_setting(monkeypatch):
    monkeypatch.setenv("GMI_API_KEY", "k1")
    monkeypatch.setenv("GEMINI_API_KEY", "k2")
    monkeypatch.delenv("V2_PROVIDER", raising=False)
    monkeypatch.delenv("GMI_MODEL", raising=False)
    p = lb.provider_from_env()
    assert (p.name, p.in_flight, p.model) == ("gmi", 8, "google/gemini-3.5-flash-lite")
    assert "k1" not in repr(p)
    monkeypatch.setenv("V2_PROVIDER", "gemini")
    assert lb.provider_from_env().in_flight == 4


def _two_charts_page() -> dict:
    t = lambda k, text, box: {"id": f"p1-t{k}", "text": text, "bbox": box, "size": 10, "bold": False,  # noqa: E731
                              "italic": False, "colour": "#000000", "font": "F"}
    return {"page": 1, "width": 600, "height": 400,
            "text": [t(1, "Results", [40, 10, 200, 22]),
                     t(2, "Revenue (Rs cr)", [40, 60, 200, 72]),            # chart A's title
                     t(3, "CAGR 12%", [330, 60, 420, 72]),                 # a callout over chart B
                     t(4, "Source: annual report", [40, 300, 220, 310])],  # chart A's source
            "images": [{"id": "p1-i1", "bbox": [40, 80, 280, 280], "xref": 5, "pixels": [10, 10], "format": "png", "name": "a.png"},
                       {"id": "p1-i2", "bbox": [320, 80, 560, 280], "xref": 6, "pixels": [10, 10], "format": "png", "name": "b.png"}],
            "drawings": []}


TWO = {"page_title": "Results", "title_ids": ["p1-t1"], "page_role": "content", "blocks": [
    {"type": "heading", "level": 1, "ids": ["p1-t1"]},
    {"type": "chart", "chart_kind": "bar_vertical", "description": "", "title_ids": ["p1-t2"], "ids": ["p1-i1"]},
    {"type": "paragraph", "ids": ["p1-t3"]},
    {"type": "chart", "chart_kind": "line", "description": "", "title_ids": [], "ids": ["p1-i2"]},
    {"type": "footnote", "ids": ["p1-t4"]}]}


def test_a_chart_may_take_only_the_lines_it_stands_nearest_to():
    page = _two_charts_page()
    labelled = _label(Fake(TWO), page=page)
    region = pymupdf.Rect(0, 0, 600, 400)                                  # (a crop reaching over both charts)
    a = [t["id"] for t in lb.chart_lines(page, labelled, 1, region)]
    b = [t["id"] for t in lb.chart_lines(page, labelled, 3, region)]
    assert a == ["p1-t2", "p1-t4"] and b == ["p1-t3"]                     # B's callout never goes to A; never the page title


def test_a_figures_text_must_lie_by_it_and_never_in_another_figure():
    page = _two_charts_page()
    labelled = _label(Fake({**TWO, "blocks": [
        {"type": "heading", "level": 1, "ids": ["p1-t1"]},
        {"type": "chart", "chart_kind": "bar_vertical", "description": "", "title_ids": ["p1-t2"],
         "ids": ["p1-i1", "p1-t3"]},                                         # B's callout given to A
        {"type": "chart", "chart_kind": "line", "description": "", "title_ids": [], "ids": ["p1-i2"]},
        {"type": "footnote", "ids": ["p1-t4"]}]}), page=page)
    page["images"][1]["bbox"] = [320, 50, 560, 280]                         # (B's plot reaches over its callout)
    lb.finish(labelled, page)
    a, b = [blk for blk in labelled["blocks"] if blk["type"] == "chart"]
    assert a["text_check"] == {"ok": False, "far": ["p1-t3"], "in_other_figure": ["p1-t3"]}
    assert b["text_check"] == {"ok": True}
    assert labelled["meta"]["figures"] == {"text_far": 1, "text_in_other_figure": 1, "captions_misplaced": 0}


def test_a_page_without_a_text_layer_is_read_from_its_picture_and_flagged():
    page = {"page": 1, "width": 600, "height": 800, "text": [],
            "images": [{"id": "p1-i1", "bbox": [0, 0, 600, 800], "xref": 4, "pixels": [1200, 1600], "format": "jpeg",
                        "name": "x4.jpeg"}],
            "drawings": [{"id": "p1-d1", "bbox": [10, 10, 20, 20], "fill": "#000000", "stroke": None, "paths": 1}]}
    assert lb.picture_reason(page).startswith("no text layer")
    seen = []

    def call(parts, schema, *, provider):
        seen.append(schema is lb.PICTURE_SCHEMA)
        return _resp({"page_title": "年次報告", "page_role": "content", "blocks": [
            {"type": "heading", "level": 1, "text": "年次報告"},
            {"type": "table", "title": "", "header_rows": [{"cells": ["", "2025"]}], "rows": [{"cells": ["売上", "1,234"]}],
             "notes": ""}]})
    out = lb.finish(_label(call, page=page), page)
    assert seen == [True]
    assert out["page_title"] == "年次報告" and out["read_from_picture"].startswith("no text layer")
    assert out["meta"]["review"] and out["meta"]["coverage"]["assigned_once"] == 2
    table = out["blocks"][1]
    assert table["source"] == "picture" and table["rows"] == [["売上", "1,234"]] and "column_check" not in table
    assert out["blocks"][-2:] == [
        {"type": "image", "image_kind": "other_image", "ids": ["p1-i1"],
         "description": "the page's own pictures (the page was read from its picture)"},
        {"type": "decoration", "ids": ["p1-d1"]}]


def test_a_bad_answer_is_never_cached_and_goes_on_to_the_fallback_provider(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k2")
    tried = []

    def call(parts, schema, *, provider):
        tried.append(provider.name)
        if provider.name == "gmi":
            return {"candidates": [{"content": {"parts": [{"text": '{"page_title": "cut off'}]}, "finishReason": "MAX_TOKENS"}]}
        return _resp(GOOD)
    out = lb.label_page(_page(), 3, b"jpeg", sha="1" * 64, provider=PROVIDER, cache_dir=str(tmp_path), call=call)
    assert tried == ["gmi", "gmi", "gemini"]
    assert out["meta"]["provider"] == "gemini" and out["meta"]["review"] == ["labelled by the fallback provider (gemini)"]
    cached = [str(p) for p in tmp_path.rglob("*.json")]
    assert len(cached) == 1 and "gemini-" in cached[0]                       # only the good answer was kept


def test_an_answer_the_fallback_already_gave_is_used_before_any_new_call(tmp_path, monkeypatch):
    # GMI ran out of credit, the fallback read the page, then GMI came back: the page is not read again.
    gmi = lb.Provider("gmi", "google/gemini-x", "secret-key", "https://example.invalid/v1", 2)
    monkeypatch.setenv("GEMINI_API_KEY", "k2")
    monkeypatch.setenv("V2_GEMINI_MODEL", "gemini-x")
    tried = []

    def call(parts, schema, *, provider):
        tried.append(provider.name)
        if provider.name == "gmi":
            raise lb.LabelError("HTTP 402: no credit")
        return _resp(GOOD)
    first = lb.label_page(_page(), 3, b"jpeg", sha="1" * 64, provider=gmi, cache_dir=str(tmp_path), call=call)
    assert tried == ["gmi", "gmi", "gemini"] and first["meta"]["provider"] == "gemini"

    tried.clear()

    def call_ok(parts, schema, *, provider):
        tried.append(provider.name)
        return _resp(GOOD)
    again = lb.label_page(_page(), 3, b"jpeg", sha="1" * 64, provider=gmi, cache_dir=str(tmp_path), call=call_ok)
    assert tried == [] and again["blocks"] == first["blocks"]

    # an answer from another model is never taken for this one
    monkeypatch.setenv("V2_GEMINI_MODEL", "gemini-y")
    lb.label_page(_page(), 3, b"jpeg", sha="1" * 64, provider=gmi, cache_dir=str(tmp_path), call=call_ok)
    assert tried == ["gmi"]


def test_a_page_every_provider_fails_is_flagged_never_dropped(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    doc = pymupdf.open()
    doc.new_page(width=600, height=400)

    def call(parts, schema, *, provider):
        raise lb.LabelError("HTTP 503")
    out = lb.label(doc.tobytes(), [_page()], provider=PROVIDER, cache_dir="", call=call)[0]
    assert out["blocks"] == [{"type": "unassigned", "ids": all_ids(_page())}]
    assert "HTTP 503" in out["meta"]["error"] and out["meta"]["review"]


def test_a_very_large_page_is_sent_at_a_bounded_size():
    doc = pymupdf.open()
    doc.new_page(width=3370, height=2384)                                    # (A0, landscape)
    doc.new_page(width=600, height=4000)                                     # (a tall strip)
    doc.new_page(width=595, height=842)
    sizes = []
    for n in range(3):
        pix = pymupdf.Pixmap(lb.page_jpeg(doc, n))
        sizes.append((pix.width, pix.height))
    assert max(sizes[0]) <= lb.IMAGE_MAX_SIDE and sizes[0][0] >= lb.IMAGE_WIDTH
    assert sizes[1][1] <= lb.IMAGE_MAX_SIDE
    assert sizes[2][0] == lb.IMAGE_WIDTH


def test_values_read_only_from_the_picture_get_a_second_independent_read(tmp_path):
    doc = pymupdf.open()
    doc.new_page(width=600, height=400)
    page = _chart_page()
    sent = []

    def call(parts, schema, *, provider):
        if schema is lb.PAGE_SCHEMA:
            return _resp(CHART_PAGE_ANSWER)
        if schema is lb.CHART_SCHEMA:
            return _resp({"charts": [{"title_ids": [], "title": "Sales", "chart_kind": "bar_vertical", "description": "",
                                      "unit": "", "series": [], "values_printed": True, "label_ids": [], "note_ids": [],
                                      "piece_ids": ["p1-i1"], "points": [
                                          {"label": "2023", "series": "", "value": "42", "value_id": "p1-t3"},
                                          {"label": "2024", "series": "", "value": "−12.5", "value_id": None},
                                          {"label": "2025", "series": "", "value": "61", "value_id": None},
                                          {"label": "2026", "series": "", "value": "", "value_id": None}]}]})
        if schema is lb.REPAIR_SCHEMA:                                         # (its lone footer line: left as it is)
            return _resp({"assign": []})
        assert schema is lb.SECOND_SCHEMA
        sent.append(parts[1]["text"])
        return _resp({"points": [{"n": 0, "label": "2023", "series": "", "value": "42"},       # agrees (a text value)
                                 {"n": 1, "label": "2024", "series": "", "value": "-12.5"},    # agrees (a minus is a minus)
                                 {"n": 2, "label": "2025", "series": "", "value": "67"}]})     # disagrees
    pdf = doc.tobytes()                                                        # (one file: tobytes writes a new ID each time)
    got = lb.label(pdf, [page], provider=PROVIDER, cache_dir=str(tmp_path), call=call)[0]
    assert len(sent) == 1 and "0 | 2023 |" in sent[0] and "1 | 2024 |" in sent[0] and "2 | 2025 |" in sent[0]
    assert "2026" not in sent[0]                                                         # (nothing printed: not read)
    pts = next(b for b in got["blocks"] if b["type"] == "chart")["points"]
    assert pts[0].get("value_id") == "p1-t3" and pts[0]["confirmed_by_second_read"] is True   # (its slot checked too)
    assert pts[1]["confirmed_by_second_read"] is True and "review" not in pts[1]
    assert pts[2]["review"] is True and pts[2]["second_read"] == "67" and pts[2]["value"] == "61"
    assert pts[3]["review"] is True and pts[3]["unread"] is True                        # (printed, but not read: flagged)
    assert got["meta"]["second_read"] == {"charts": 1, "points": 3, "confirmed": 2, "review": 1, "errors": 0, "unread": 1}
    again = lb.label(pdf, [page], provider=PROVIDER, cache_dir=str(tmp_path), call=call)[0]
    assert len(sent) == 1 and again["blocks"] == got["blocks"]                          # (cached like the first read)


def test_a_page_that_carries_on_says_so_on_its_first_block():
    out = _label(Fake({**GOOD, "continues_previous": True}))
    assert out["continues_previous"] is True and out["blocks"][0]["continues_previous"] is True
    assert "continues_previous" not in _label(Fake(GOOD))["blocks"][0]


def test_the_page_title_is_its_title_lines_own_text():
    page = _page()
    page["text"][0]["text"] = "Q7. Results"
    out = _label(Fake({**GOOD, "page_title": "Results"}), page=page)       # (the model left the number out)
    assert out["page_title"] == "Q7. Results"
    out = _label(Fake({**GOOD, "title_ids": [], "page_title": "A title only in the picture"}), page=page)
    assert out["page_title"] == "A title only in the picture"


def test_a_shape_the_charts_close_reading_says_is_no_chart_is_decoration():
    page = _chart_page()
    page["drawings"].append({"id": "p1-d2", "bbox": [30, 50, 590, 110], "fill": None, "stroke": "#1f3864", "paths": 1})
    answer = {**CHART_PAGE_ANSWER, "blocks": [dict(b, ids=b["ids"] + ["p1-d2"]) if b["type"] == "chart" else b
                                              for b in CHART_PAGE_ANSWER["blocks"]]}
    labelled = _label(Fake(answer), page=page)
    k = next(i for i, b in enumerate(labelled["blocks"]) if b["type"] == "chart")
    one = {"not_chart_ids": ["p1-d2"],
           "charts": [{"title_ids": [], "title": "", "chart_kind": "bar_vertical", "description": "", "unit": "",
                       "series": [], "values_printed": True, "label_ids": [], "note_ids": [], "piece_ids": ["p1-i1"],
                       "points": [{"label": "a", "series": "", "value": "42", "value_id": "p1-t3"}]}]}
    lb.merge_chart(labelled, k, one, {"p1-t3"})
    lb.finish(labelled, page)
    chart = next(b for b in labelled["blocks"] if b["type"] == "chart")
    assert chart["ids"] == ["p1-i1"] and "p1-d2" in next(b for b in labelled["blocks"] if b["type"] == "decoration")["ids"]
    assert labelled["meta"]["coverage"]["assigned_once"] == 7


def test_a_hidden_picture_is_never_shown_to_the_model_and_is_decoration():
    page = _page()
    page["images"].append({"id": "p1-i2", "bbox": [320, 100, 560, 300], "xref": 7, "pixels": [100, 80],
                           "format": "png", "name": "x7.png", "hidden": True})
    fake = Fake(GOOD)
    out = _label(fake, page=page)
    assert "p1-i2" not in fake.sent[0][1]
    assert out["blocks"][-1] == {"type": "decoration", "ids": ["p1-d1", "p1-i2"]}
    assert out["meta"]["coverage"]["first_pass"]["missing"] == 0


def test_a_caption_must_lie_by_its_own_picture():
    page = _page()
    page["images"].append({"id": "p1-i2", "bbox": [40, 100, 280, 300], "xref": 8, "pixels": [10, 10],
                           "format": "png", "name": "x8.png"})
    page["text"][2]["bbox"] = [40, 305, 280, 315]                           # "in every market": under p1-i2
    labelled = _label(Fake({**GOOD, "blocks": [
        {"type": "heading", "level": 1, "ids": ["p1-t1"]},
        {"type": "paragraph", "ids": ["p1-t2"]},
        {"type": "image", "image_kind": "photo", "description": "", "ids": ["p1-i1"], "caption_ids": ["p1-t3"]},
        {"type": "image", "image_kind": "photo", "description": "", "ids": ["p1-i2"], "caption_ids": []},
        {"type": "header_footer", "ids": ["p1-t4"]},
        {"type": "decoration", "ids": ["p1-d1"]}]}), page=page)
    assert lb.caption_check(page, labelled["blocks"][2], labelled["blocks"]) == {"ok": False, "misplaced": ["p1-t3"]}
    lb.finish(labelled, page)
    # (finish pairs it again with the picture it clearly sits under: captions_paired_again)
    assert {b["ids"][0]: b.get("caption_ids") or [] for b in labelled["blocks"] if b["type"] == "image"} == \
        {"p1-i1": [], "p1-i2": ["p1-t3"]}
    assert labelled["meta"]["figures"]["captions_misplaced"] == 0


def test_a_footer_line_found_on_no_other_page_goes_back_for_relabelling(tmp_path):
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=600, height=400)
    pdf = doc.tobytes()
    p1, p2 = _page(1), _page(2)
    p2["text"][3]["text"] = "Page 2"                                       # (a running footer: same place, its number aside)
    p2["text"][0]["text"] = "Outlook"                                       # (its own title)
    p1["text"].append({"id": "p1-t5", "text": "Source: annual survey", "bbox": [40, 360, 300, 370], "size": 8,
                       "bold": False, "italic": False, "colour": "#000000", "font": "F"})
    p1["text"].append({"id": "p1-t6", "text": "| 1 |", "bbox": [560, 380, 590, 392], "size": 8,
                       "bold": False, "italic": False, "colour": "#000000", "font": "F"})
    ans1 = {**GOOD, "blocks": GOOD["blocks"][:3] + [{"type": "header_footer", "ids": ["p1-t4", "p1-t5", "p1-t6"]},
                                                    GOOD["blocks"][4]]}
    ans2 = json.loads(json.dumps(GOOD).replace('"p1-', '"p2-'))
    sent = []

    def call(parts, schema, *, provider):
        if schema is lb.REPAIR_SCHEMA:
            sent.append(parts[1]["text"])
            return _resp({"assign": [{"id": "p1-t5", "block": -1, "new_type": "footnote"}]})
        return _resp(ans1 if "PAGE 1 of" in parts[1]["text"] else ans2)
    got = lb.label(pdf, [p1, p2], provider=PROVIDER, cache_dir=str(tmp_path), call=call)
    assert len(sent) == 1 and "p1-t5 |" in sent[0].split("LINES")[1]
    assert "p1-t4 |" not in sent[0].split("LINES")[1] and "p1-t6 |" not in sent[0].split("LINES")[1]   # running; a bare number
    blocks = got[0]["blocks"]
    assert {"type": "footnote", "ids": ["p1-t5"]} in blocks
    assert next(b for b in blocks if b["type"] == "header_footer")["ids"] == ["p1-t4", "p1-t6"]
    assert got[0]["meta"]["footers"] == {"lone": 1, "moved": 1} and "footers" not in got[1]["meta"]
    assert got[0]["meta"]["coverage"]["assigned_once"] == 8


def test_charts_paired_wrongly_with_their_pictures_go_back_for_pairing(tmp_path):
    doc = pymupdf.open()
    doc.new_page(width=600, height=400)
    page = _two_charts_page()
    page["text"].append({"id": "p1-t5", "text": "Margin (%)", "bbox": [330, 60, 450, 72], "size": 10, "bold": False,
                         "italic": False, "colour": "#000000", "font": "F"})
    swapped = {**TWO, "blocks": [
        {"type": "heading", "level": 1, "ids": ["p1-t1"]},
        {"type": "chart", "chart_kind": "bar_vertical", "description": "", "title_ids": ["p1-t2"], "ids": ["p1-i2"]},
        {"type": "paragraph", "ids": ["p1-t3"]},
        {"type": "chart", "chart_kind": "line", "description": "", "title_ids": ["p1-t5"], "ids": []},
        {"type": "footnote", "ids": ["p1-t4"]},
        {"type": "decoration", "ids": ["p1-i1"]}]}
    labelled = _label(Fake(swapped), page=page)
    assert lb.pairing_faults(page, labelled) == [1, 3]
    seen = []

    def call(parts, schema, *, provider):
        if schema is lb.PAGE_SCHEMA:
            return _resp(swapped)
        if schema is lb.PAIR_SCHEMA:
            seen.append(parts[1]["text"])
            return _resp({"charts": [{"block": 1, "title_ids": ["p1-t2"], "piece_ids": ["p1-i1"]},
                                     {"block": 3, "title_ids": ["p1-t5"], "piece_ids": ["p1-i2"]}]})
        if schema is lb.CHART_SCHEMA:
            return _resp({"not_chart_ids": [], "charts": []})
        return _resp({"assign": []})
    got = lb.label(doc.tobytes(), [page], provider=PROVIDER, cache_dir=str(tmp_path), call=call)[0]
    assert len(seen) == 1 and "p1-i1 |" in seen[0]
    a, b = [blk for blk in got["blocks"] if blk["type"] == "chart"]
    assert "p1-i1" in a["ids"] and "p1-i2" not in a["ids"] and "p1-i2" in b["ids"]
    assert got["meta"]["pairing"] == {"faults_before": 2, "faults_after": 0}
    assert got["meta"]["coverage"]["assigned_once"] == 7


def test_text_put_in_decoration_goes_back_to_the_model_as_content():
    first = {**GOOD, "blocks": GOOD["blocks"][:3] + [{"type": "decoration", "ids": ["p1-d1", "p1-t4"]}]}
    fake = Fake(first, {"assign": [{"id": "p1-t4", "block": -1, "new_type": "footnote"}]})
    out = _label(fake)
    assert [k for k, _ in fake.sent] == ["page", "repair"]
    assert "p1-t4 |" in fake.sent[1][1] and "text is content" in fake.sent[1][1]
    assert out["meta"]["coverage"]["first_pass"]["text_in_decoration"] == 1
    assert {"type": "footnote", "ids": ["p1-t4"]} in out["blocks"]
    assert next(b for b in out["blocks"] if b["type"] == "decoration")["ids"] == ["p1-d1"]


def test_captions_given_to_the_wrong_picture_are_paired_again(tmp_path):
    doc = pymupdf.open()
    doc.new_page(width=600, height=400)
    t = lambda k, text, box: {"id": f"p1-t{k}", "text": text, "bbox": box, "size": 9, "bold": False,  # noqa: E731
                              "italic": False, "colour": "#000000", "font": "F"}
    page = {"page": 1, "width": 600, "height": 400,
            "text": [t(1, "Crops", [40, 10, 200, 22]), t(2, "Wheat", [40, 205, 200, 215]), t(3, "Maize", [320, 205, 480, 215])],
            "images": [{"id": "p1-i1", "bbox": [40, 40, 280, 200], "xref": 5, "pixels": [9, 9], "format": "png", "name": "a.png"},
                       {"id": "p1-i2", "bbox": [320, 40, 560, 200], "xref": 6, "pixels": [9, 9], "format": "png", "name": "b.png"}],
            "drawings": []}
    swapped = {"page_title": "Crops", "title_ids": ["p1-t1"], "page_role": "content", "continues_previous": False, "blocks": [
        {"type": "heading", "level": 1, "ids": ["p1-t1"]},
        {"type": "image", "image_kind": "photo", "description": "", "ids": ["p1-i1"], "caption_ids": ["p1-t3"]},
        {"type": "image", "image_kind": "photo", "description": "", "ids": ["p1-i2"], "caption_ids": ["p1-t2"]}]}

    def call(parts, schema, *, provider):
        if schema is lb.PAGE_SCHEMA:
            return _resp(swapped)
        if schema is lb.CAPTION_SCHEMA:
            return _resp({"images": [{"block": 1, "caption_ids": ["p1-t2"]}, {"block": 2, "caption_ids": ["p1-t3"]}]})
        return _resp({"assign": []})
    got = lb.label(doc.tobytes(), [page], provider=PROVIDER, cache_dir=str(tmp_path), call=call)[0]
    assert [b.get("caption_ids") for b in got["blocks"][1:3]] == [["p1-t2"], ["p1-t3"]]
    # (each caption sits right under one picture only: code pairs them, no call needed)
    assert got["meta"]["captions"] == {"faults_before": 2, "by_position": 2, "asked": 0, "faults_after": 0}
    assert got["meta"]["figures"]["captions_misplaced"] == 0


def test_a_value_bound_to_a_line_that_prints_another_value_is_rebound_or_flagged():
    page = _chart_page()
    page["text"].append({"id": "p1-t5", "text": "45", "bbox": [440, 200, 460, 212], "size": 10, "bold": False,
                         "italic": False, "colour": "#000000", "font": "F"})
    block = {"type": "chart", "chart_kind": "bar_vertical", "title_ids": [], "ids": ["p1-i1", "p1-t5"], "note_ids": [],
             "points": [{"label": "a", "series": "", "value": "45", "value_id": "p1-t3"},     # p1-t3 prints "42"
                        {"label": "b", "series": "", "value": "50", "value_id": "p1-t5"}]}   # p1-t5 prints "45"
    assert lb.bind_values(page, block) == 2
    a, b = block["points"]
    assert a["value_id"] == "p1-t5" and a["value_id_rebound"] is True                  # the line that prints 45
    assert b["value_id"] is None and b["value_id_mismatch"] == "p1-t5" and b["review"] is True
    assert "p1-t3" in lb.block_ids(block)                                    # (the line let go stays the chart's)


def test_a_legend_nearer_another_charts_picture_is_a_pairing_fault():
    page = _two_charts_page()
    page["images"].append({"id": "p1-i3", "bbox": [330, 285, 450, 295], "xref": 9, "pixels": [9, 9],
                           "format": "png", "name": "c.png"})                           # a legend under chart B
    labelled = _label(Fake({**TWO, "blocks": [
        {"type": "heading", "level": 1, "ids": ["p1-t1"]},
        {"type": "chart", "chart_kind": "bar_vertical", "description": "", "title_ids": ["p1-t2"], "ids": ["p1-i1", "p1-i3"]},
        {"type": "paragraph", "ids": ["p1-t3"]},
        {"type": "chart", "chart_kind": "line", "description": "", "title_ids": [], "ids": ["p1-i2"]},
        {"type": "footnote", "ids": ["p1-t4"]}]}), page=page)
    assert lb.pairing_faults(page, labelled) == [1]


def test_a_title_given_without_its_lines_is_bound_to_the_pages_own_lines():
    page = _page()
    out = _label(Fake({**GOOD, "title_ids": [], "page_title": "Sales grew in every market"}), page=page)
    assert out["title_ids"] == ["p1-t2", "p1-t3"] and out["page_title"] == "Sales grew in every market"


def test_a_title_that_is_a_running_header_is_asked_again():
    doc = pymupdf.open()
    for _ in range(4):
        doc.new_page(width=600, height=400)
    pdf = doc.tobytes()
    pages = [json.loads(json.dumps(_page()).replace('"p1-', f'"p{n}-')) for n in (1, 2, 3, 4)]
    for n, pg in enumerate(pages, 1):
        pg["page"] = n
        pg["text"][0]["text"] = "Notes to the Statements"                    # the same top line on every page
        pg["text"][1]["text"] = f"{n + 8}. Investments"

    def call(parts, schema, *, provider):
        n = int(parts[1]["text"].split("PAGE ")[1].split()[0])
        if schema is lb.REPAIR_SCHEMA:
            return _resp({"assign": []})
        if schema is lb.OWN_TITLE_SCHEMA:                                    # (the pages whose title was the header)
            owned.append(n)
            assert "Notes to the Statements" not in parts[1]["text"]          # (the running header is not offered)
            return _resp({"title_ids": [f"p{n}-t2"] if n in (1, 4) else [], "continues_previous": n == 3})
        return _resp(json.loads(json.dumps(GOOD).replace('"p1-', f'"p{n}-')))
    owned = []
    got = lb.label(pdf, pages, provider=PROVIDER, cache_dir="", call=call)
    # (the repeated line is printed in each page's top band: a running header, decided by code)
    assert sorted(owned) == [1, 2, 3, 4]
    assert [g["page_title"] for g in got] == ["9. Investments", "", "", "12. Investments"]
    assert [g["continues_previous"] for g in got] == [False, False, True, False]
    assert next(b for b in got[0]["blocks"] if b["type"] == "header_footer") == {"type": "header_footer", "ids": ["p1-t1", "p1-t4"]}
    assert all(g["meta"]["coverage"]["assigned_once"] == 6 and g["meta"]["title_was_running_header"] for g in got)


def test_a_topic_title_repeated_below_the_running_header_stays_the_title(tmp_path):
    doc = pymupdf.open()
    for _ in range(4):
        doc.new_page(width=600, height=400)
    pdf = doc.tobytes()
    pages = [json.loads(json.dumps(_page()).replace('"p1-', f'"p{n}-')) for n in (1, 2, 3, 4)]
    for n, pg in enumerate(pages, 1):
        pg["page"] = n
        pg["text"][0].update(text="Report 2026", bbox=[40, 5, 200, 13])      # the running header, in the top band
        pg["text"][1].update(text="Approach to Value Creation", bbox=[40, 40, 400, 60], size=20)   # the topic's title

    def call(parts, schema, *, provider):
        n = int(parts[1]["text"].split("PAGE ")[1].split()[0])
        if schema is lb.REPAIR_SCHEMA:
            return _resp({"assign": []})
        assert schema is lb.PAGE_SCHEMA
        return _resp(json.loads(json.dumps({**GOOD, "title_ids": ["p1-t2"], "page_title": "x", "blocks": [
            {"type": "header_footer", "ids": ["p1-t1", "p1-t4"]}, {"type": "heading", "level": 1, "ids": ["p1-t2"]},
            {"type": "paragraph", "ids": ["p1-t3"]}, GOOD["blocks"][2], GOOD["blocks"][4]]}).replace('"p1-', f'"p{n}-')))
    got = lb.label(pdf, pages, provider=PROVIDER, cache_dir="", call=call)
    assert [g["page_title"] for g in got] == ["Approach to Value Creation"] * 4
    assert all(g["meta"]["title_repeats"].startswith("kept") for g in got)

def test_a_new_block_goes_where_its_lines_are_printed_not_where_the_stream_has_them():
    page = _page()
    page["text"].append({"id": "p1-t5", "text": "Note: data as reported", "bbox": [40, 360, 300, 370], "size": 8,
                         "bold": False, "italic": False, "colour": "#000000", "font": "F"})
    page["text"].insert(0, page["text"].pop())                               # (first in the content stream)
    labelled = {"blocks": [dict(b) for b in GOOD["blocks"]]}
    lb._insert(labelled, page, [{"type": "footnote", "ids": ["p1-t5"]}])
    types = [b["type"] for b in labelled["blocks"]]
    assert types.index("footnote") > types.index("paragraph") and types[0] == "heading"


def test_a_title_carried_over_three_slides_is_never_asked_about():
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page(width=600, height=400)
    pages = [json.loads(json.dumps(_page()).replace('"p1-', f'"p{n}-')) for n in (1, 2, 3)]
    for n, pg in enumerate(pages, 1):
        pg["page"] = n
        pg["text"][0]["text"] = "Key Highlights"
    asked = []

    def call(parts, schema, *, provider):
        n = int(parts[1]["text"].split("PAGE ")[1].split()[0])
        if schema is lb.OWN_TITLE_SCHEMA:
            asked.append(n)
        if schema is lb.REPAIR_SCHEMA:
            return _resp({"assign": []})
        return _resp(json.loads(json.dumps(GOOD).replace('"p1-', f'"p{n}-')))
    got = lb.label(doc.tobytes(), pages, provider=PROVIDER, cache_dir="", call=call)
    assert asked == [] and [g["page_title"] for g in got] == ["Key Highlights"] * 3


# ---------------------------------------------------------------------------------------------
# stability: two independent readings of a page's figures and a tie-break; chart-like groups

def _two_chart_page() -> dict:
    """Two chart pictures side by side, each with its own title line and printed values."""
    t = lambda k, text, box: {"id": f"p1-t{k}", "text": text, "bbox": box, "size": 10,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "Helvetica"}
    return {"page": 1, "width": 600, "height": 400,
            "text": [t(1, "Results", [40, 20, 300, 32]), t(2, "Sales", [40, 84, 200, 96]), t(3, "Profit", [320, 84, 480, 96]),
                     t(4, "42", [100, 150, 120, 162]), t(5, "45", [150, 150, 170, 162]),
                     t(6, "7.1", [380, 150, 400, 162]), t(7, "8.4", [430, 150, 450, 162])],
            "images": [{"id": "p1-i1", "bbox": [40, 100, 280, 300], "xref": 5, "pixels": [100, 80], "format": "png", "name": "a.png"},
                       {"id": "p1-i2", "bbox": [320, 100, 560, 300], "xref": 6, "pixels": [100, 80], "format": "png", "name": "b.png"}],
            "drawings": [{"id": "p1-d1", "bbox": [0, 0, 600, 400], "fill": "#ffffff", "stroke": None, "paths": 1}]}


def _chart_block(title, ids, values):
    return {"type": "chart", "chart_kind": "bar_vertical", "description": "", "title_ids": title, "ids": ids + values}


TWO_CHARTS = {"page_title": "Results", "title_ids": ["p1-t1"], "page_role": "content", "continues_previous": False, "blocks": [
    {"type": "heading", "level": 1, "ids": ["p1-t1"]},
    _chart_block(["p1-t2"], ["p1-i1"], ["p1-t4", "p1-t5"]), _chart_block(["p1-t3"], ["p1-i2"], ["p1-t6", "p1-t7"]),
    {"type": "decoration", "ids": ["p1-d1"]}]}
MERGED = {**TWO_CHARTS, "blocks": [TWO_CHARTS["blocks"][0], _chart_block(["p1-t2"], ["p1-i1", "p1-i2"], ["p1-t3", "p1-t4", "p1-t5", "p1-t6", "p1-t7"]),
                            TWO_CHARTS["blocks"][3]]}


def _paged(answers: dict, tie: str | None = None):
    """A model whose first page reading answers answers["A"], its second answers["B"]."""
    sent = []

    def call(parts, schema, *, provider):
        body = parts[1]["text"]
        if schema is lb.PAGE_SCHEMA:
            sent.append("B" if lb.SECOND_MARK.strip() in body else "A")
            return _resp(answers[sent[-1]])
        if schema is lb.TIE_SCHEMA:
            sent.append(("tie", body))
            return _resp({"reason": "two titles, two pictures", "choice": tie})
        if schema is lb.CLUSTER_SCHEMA:
            sent.append("clusters")
            return _resp({"groups": []})
        raise AssertionError(schema)
    return call, sent


def test_a_page_with_figures_is_read_twice_and_readings_that_agree_need_no_tiebreak():
    call, sent = _paged({"A": TWO_CHARTS, "B": TWO_CHARTS})
    out = lb.label_page(_two_chart_page(), 3, b"jpeg", sha="0" * 64, provider=PROVIDER, call=call)
    assert sent == ["A", "B"]
    assert out["meta"]["consistency"] == {"agree": True, "tiebreak": None, "read_twice": True}
    assert out["meta"]["tokens_in"] == 200                                     # (both readings counted)


def test_readings_that_disagree_on_the_figures_go_to_one_tiebreak_that_sees_both():
    call, sent = _paged({"A": MERGED, "B": TWO_CHARTS}, tie="B")
    out = lb.label_page(_two_chart_page(), 3, b"jpeg", sha="0" * 64, provider=PROVIDER, call=call)
    assert sent[:2] == ["A", "B"] and sent[2][0] == "tie" and len(sent) == 3
    body = sent[2][1]
    assert "READING A:" in body and "READING B:" in body and "figure 2: chart" in body
    assert "p1-i2 533,250,933,750" in body                                   # (each picture with its box)
    charts = [b for b in out["blocks"] if b["type"] == "chart"]
    assert [b["title_ids"] for b in charts] == [["p1-t2"], ["p1-t3"]]          # (reading B kept)
    con = out["meta"]["consistency"]
    assert con["agree"] is False and con["tiebreak"] == "B" and con["differ"] == ["figure count"]
    call, sent = _paged({"A": TWO_CHARTS, "B": MERGED}, tie="A")                      # (and the other way round)
    out = lb.label_page(_two_chart_page(), 3, b"jpeg", sha="0" * 64, provider=PROVIDER, call=call)
    assert len([b for b in out["blocks"] if b["type"] == "chart"]) == 2 and out["meta"]["consistency"]["tiebreak"] == "A"


def test_a_page_without_figures_is_read_once():
    fake = Fake(GOOD)
    out = _label(fake)
    assert [k for k, _ in fake.sent] == ["page"]
    assert out["meta"]["consistency"] == {"agree": True, "tiebreak": None, "read_twice": False}


def test_a_title_the_readings_disagree_on_goes_to_the_tiebreak():
    other = {**TWO_CHARTS, "page_title": "Sales", "title_ids": ["p1-t2"]}
    call, sent = _paged({"A": TWO_CHARTS, "B": other}, tie="A")
    out = lb.label_page(_two_chart_page(), 3, b"jpeg", sha="0" * 64, provider=PROVIDER, call=call)
    assert out["page_title"] == "Results" and out["meta"]["consistency"]["differ"][0] == "title"


def test_graphic_groups_follow_the_pages_own_spacing():
    page = _two_chart_page()
    groups = lb.graphic_clusters(page)
    assert [g["ids"] for g in groups] == [["p1-i1"], ["p1-i2"]]              # (40 pt apart; the backdrop in none)
    assert all(g["chart_like"] for g in groups)                               # (pictures with values printed by them)
    page["images"][1]["bbox"] = [285, 100, 560, 300]                         # (5 pt apart: under one type size)
    assert [g["ids"] for g in lb.graphic_clusters(page)] == [["p1-i1", "p1-i2"]]
    page["text"] = page["text"][:3]                                          # (no values by them: not chart-like)
    assert not lb.graphic_clusters(page)[0]["chart_like"]


def test_a_chart_picture_left_in_decoration_goes_to_the_group_repair_and_becomes_a_chart():
    page = _two_chart_page()
    page["images"][1]["bbox"] = [285, 100, 560, 300]                         # (touching the first chart's picture)
    lost = {**TWO_CHARTS, "blocks": [TWO_CHARTS["blocks"][0], TWO_CHARTS["blocks"][1],
                              {"type": "paragraph", "ids": ["p1-t3", "p1-t6", "p1-t7"]},
                              {"type": "decoration", "ids": ["p1-d1", "p1-i2"]}]}
    labelled = lb.normalise(lost, page)
    faults = lb.cluster_faults(page, labelled)
    assert [f["loose"] for f in faults] == [["p1-i2"]]
    body = lb.cluster_text(page, labelled, faults)
    assert "p1-i2" in body and "in 3 decoration" in body and "p1-t3 |" in body
    moved = lb.apply_clusters(labelled, page, {"groups": [{"group": 0, "block": -1, "chart_kind": "bar_vertical",
                                                           "title_ids": ["p1-t3", "p1-t1"]}]}, faults)
    assert moved == 1 and not lb.cluster_faults(page, labelled)
    new = [b for b in labelled["blocks"] if b["type"] == "chart"][1]
    assert new["ids"] == ["p1-i2"] and new["title_ids"] == ["p1-t3"]          # (never the page's own title)
    assert "p1-i2" not in next(b for b in labelled["blocks"] if b["type"] == "decoration")["ids"]


def test_a_backdrop_behind_text_is_no_chart_fault():
    page = _two_chart_page()
    page["text"].append({"id": "p1-t8", "text": "A long paragraph set over the picture", "bbox": [330, 260, 550, 272],
                         "size": 10, "bold": False, "italic": False, "colour": "#000000", "font": "Helvetica"})
    held = {**TWO_CHARTS, "blocks": [TWO_CHARTS["blocks"][0], TWO_CHARTS["blocks"][1], {"type": "paragraph", "ids": ["p1-t3", "p1-t6", "p1-t7", "p1-t8"]},
                              {"type": "decoration", "ids": ["p1-d1", "p1-i2"]}]}
    labelled = lb.normalise(held, page)
    assert lb.cluster_faults(page, labelled) == []                           # (it backs a paragraph's text)


def test_a_chart_areas_two_readings_that_disagree_go_to_one_tiebreak():
    one = {"charts": [{"title_ids": ["p1-t2"], "title": "Sales", "chart_kind": "bar_vertical", "description": "", "unit": "",
                       "series": [], "values_printed": True, "points": [], "label_ids": [], "note_ids": [],
                       "piece_ids": ["p1-i1", "p1-i2"]}], "not_chart_ids": []}
    two = {"charts": [{**one["charts"][0], "piece_ids": ["p1-i1"]},
                      {**one["charts"][0], "title_ids": ["p1-t3"], "title": "Profit", "piece_ids": ["p1-i2"]}],
           "not_chart_ids": []}
    sent = []

    def call(parts, schema, *, provider):
        if schema is lb.CHART_SCHEMA:
            sent.append("B" if lb.SECOND_MARK.strip() in parts[1]["text"] else "A")
            return _resp(one if sent[-1] == "A" else two)
        assert schema is lb.TIE_SCHEMA and "READING A:" in parts[1]["text"] and "chart 2:" in parts[1]["text"]
        sent.append("tie")
        return _resp({"reason": "two titles", "choice": "B"})
    job = {"page": 1, "k": 1, "text": "PAGE 1, a chart area", "allowed": set(), "shapes": {"p1-i1", "p1-i2"}, "jpeg": b"x"}
    got = lb.chart_pass(job, sha="0" * 64, provider=PROVIDER, cache_dir=None, call=call)
    assert sent == ["A", "B", "tie"] and got["answer"] is not None and len(got["answer"]["charts"]) == 2
    assert got["consistency"]["tiebreak"] == "B" and got["usage"]["in"] == 300
    sent.clear()
    agree = lb.chart_pass({**job, "text": "PAGE 1, another area"}, sha="0" * 64, provider=PROVIDER, cache_dir=None,
                          call=lambda parts, schema, provider: _resp(one))
    assert agree["consistency"] == {"agree": True, "tiebreak": None}


def test_a_tiles_backdrop_photo_never_draws_a_chart_made_of_shapes():
    page = _two_chart_page()
    page["drawings"].append({"id": "p1-d2", "bbox": [60, 220, 260, 290], "fill": "#cc0000", "stroke": None, "paths": 3})
    page["text"].append({"id": "p1-t8", "text": "Value added products", "bbox": [330, 260, 550, 272], "size": 10,
                         "bold": False, "italic": False, "colour": "#000000", "font": "Helvetica"})
    labelled = lb.normalise({**TWO_CHARTS, "blocks": [TWO_CHARTS["blocks"][0],
                                               _chart_block(["p1-t2"], ["p1-d2", "p1-i2"], ["p1-t4", "p1-t5"]),
                                               {"type": "kpi_tiles", "tiles": [{"value_ids": ["p1-t6"], "label_ids": ["p1-t8"]}]},
                                               {"type": "paragraph", "ids": ["p1-t3", "p1-t7"]},
                                               {"type": "decoration", "ids": ["p1-d1", "p1-i1"]}]}, page)
    assert lb.backdrops_out(page, labelled) == ["p1-i2"]                     # (it backs the tile's label)
    chart = next(b for b in labelled["blocks"] if b["type"] == "chart")
    assert chart["ids"][:1] == ["p1-d2"] and "p1-i2" in labelled["blocks"][-1]["ids"]


def test_an_arrow_by_a_number_is_part_of_that_value():
    page = _two_chart_page()
    page["drawings"].append({"id": "p1-d2", "bbox": [368, 151, 377, 161], "fill": "#ff0000", "stroke": None, "paths": 1})
    labelled = lb.normalise({**TWO_CHARTS, "blocks": [TWO_CHARTS["blocks"][0], TWO_CHARTS["blocks"][1],
                                               {"type": "kpi_tiles", "tiles": [{"value_ids": ["p1-t6"], "label_ids": ["p1-t3"]},
                                                                               {"value_ids": ["p1-t7"], "label_ids": []}]},
                                               {"type": "decoration", "ids": ["p1-d1", "p1-d2", "p1-i2"]}]}, page)
    assert lb.value_marks(page, labelled) == ["p1-d2"]
    tiles = next(b for b in labelled["blocks"] if b["type"] == "kpi_tiles")["tiles"]
    assert tiles[0]["value_ids"] == ["p1-t6", "p1-d2"] and "p1-d2" not in labelled["blocks"][-1]["ids"]


def _photo_page() -> dict:
    """Two photos side by side, each with a two-line caption printed under it."""
    t = lambda k, text, box: {"id": f"p1-t{k}", "text": text, "bbox": box, "size": 9,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "Helvetica"}
    return {"page": 1, "width": 600, "height": 400,
            "text": [t(1, "Farm", [40, 20, 300, 32]),
                     t(2, "Wheat crop", [40, 205, 200, 215]), t(3, "in the field", [40, 216, 200, 226]),
                     t(4, "Paddy crop", [320, 205, 480, 215]), t(5, "near the river", [320, 216, 480, 226])],
            "images": [{"id": "p1-i1", "bbox": [40, 60, 280, 200], "xref": 5, "pixels": [100, 80], "format": "png", "name": "a.png"},
                       {"id": "p1-i2", "bbox": [320, 60, 560, 200], "xref": 6, "pixels": [100, 80], "format": "png", "name": "b.png"}],
            "drawings": []}


def test_captions_go_to_the_picture_they_sit_under_by_code():
    page = _photo_page()
    labelled = lb.normalise({"page_title": "Farm", "title_ids": ["p1-t1"], "page_role": "content", "blocks": [
        {"type": "heading", "level": 1, "ids": ["p1-t1"]},
        {"type": "image", "image_kind": "photo", "ids": ["p1-i1"], "caption_ids": ["p1-t4", "p1-t3"]},
        {"type": "image", "image_kind": "photo", "ids": ["p1-i2"], "caption_ids": ["p1-t2", "p1-t5"]}]}, page)
    assert len(lb.caption_faults(page, labelled)) == 2
    assert lb.caption_units(page, ["p1-t5", "p1-t2", "p1-t3", "p1-t4"]) == [["p1-t2", "p1-t3"], ["p1-t4", "p1-t5"]]
    unclear, paired = lb.pair_captions(page, labelled)
    assert unclear == [] and paired == {"p1-t2", "p1-t3", "p1-t4", "p1-t5"}
    assert [b.get("caption_ids") for b in labelled["blocks"][1:]] == [["p1-t2", "p1-t3"], ["p1-t4", "p1-t5"]]
    assert lb.caption_faults(page, labelled) == []


def test_a_caption_between_two_pictures_is_left_to_the_model():
    page = _photo_page()
    page["images"][1]["bbox"] = [40, 230, 280, 370]                          # (a second photo right under the caption)
    page["text"] = page["text"][:3]
    labelled = lb.normalise({"page_title": "Farm", "title_ids": ["p1-t1"], "page_role": "content", "blocks": [
        {"type": "heading", "level": 1, "ids": ["p1-t1"]},
        {"type": "image", "image_kind": "photo", "ids": ["p1-i1"], "caption_ids": []},
        {"type": "image", "image_kind": "photo", "ids": ["p1-i2"], "caption_ids": ["p1-t2", "p1-t3"]}]}, page)
    unclear, paired = lb.pair_captions(page, labelled)
    assert unclear == [["p1-t2", "p1-t3"]] and paired == set()             # (5 pt under one, 4 pt over the other)
    assert labelled["blocks"][2]["caption_ids"] == ["p1-t2", "p1-t3"]         # (left as labelled)


def _note_page() -> dict:
    t = lambda k, text, box, bold=False: {"id": f"p1-t{k}", "text": text, "bbox": box, "size": 9,  # noqa: E731
                                          "bold": bold, "italic": False, "colour": "#000000", "font": "F"}
    return {"page": 1, "width": 600, "height": 800,
            "text": [t(1, "Notes to the Financial Statements", [40, 20, 300, 30]),
                     t(2, "the end of the earlier note's text.", [40, 60, 400, 70]),
                     t(3, "9. Current Investments", [40, 100, 300, 110], True),
                     t(4, "Quoted", [40, 130, 200, 140]), t(5, "Standalone Financials", [40, 400, 200, 410]),
                     t(6, "120", [540, 780, 560, 790])],
            "images": [], "drawings": []}


def test_a_running_header_page_takes_the_note_that_starts_on_it_as_its_title():
    page = _note_page()
    labelled = lb.normalise({"page_title": "", "title_ids": [], "page_role": "statement", "continues_previous": True,
                             "blocks": [{"type": "header_footer", "ids": ["p1-t1", "p1-t6"]},
                                        {"type": "paragraph", "ids": ["p1-t2"]},
                                        {"type": "table", "title_ids": ["p1-t3"], "header_rows": [], "rows": [{"cells": [{"ids": ["p1-t4"]}]}],
                                         "note_ids": ["p1-t5"], "ids": []}]}, page)
    got = lb.apply_own_title(labelled, page, {"title_ids": ["p1-t3", "p1-t1"], "continues_previous": True}, {"p1-t1"})
    assert got == {"title": "9. Current Investments", "continues_previous": False}   # (a note starts on it)
    assert labelled["title_ids"] == ["p1-t3"] and not labelled["continues_previous"]
    heading = next(b for b in labelled["blocks"] if b["type"] == "heading")
    assert heading == {"type": "heading", "level": 1, "ids": ["p1-t3"]}
    assert labelled["blocks"].index(heading) == 2                            # (where it is printed)
    got = lb.apply_own_title(labelled, page, {"title_ids": [], "continues_previous": True}, {"p1-t1"})
    assert got == {"title": "", "continues_previous": True} and labelled["blocks"][0]["continues_previous"] is True


def test_a_repeated_line_inside_the_content_is_no_running_footer():
    page = _note_page()
    labelled = lb.normalise({"page_title": "", "title_ids": [], "page_role": "statement", "continues_previous": False,
                             "blocks": [{"type": "header_footer", "ids": ["p1-t1", "p1-t5", "p1-t6"]},
                                        {"type": "paragraph", "ids": ["p1-t2", "p1-t3", "p1-t4"]}]}, page)
    page["text"].append({**page["text"][3], "id": "p1-t7", "text": "More text", "bbox": [40, 500, 200, 510]})
    labelled["blocks"][1]["ids"].append("p1-t7")
    running = {"p1-t1", "p1-t5", "p1-t6"}                                    # (all three repeat on other pages)
    assert lb.lone_footers(page, labelled, running) == ["p1-t5"]             # (content above and below it)


def test_a_logo_comes_right_before_the_text_of_its_own_row():
    t = lambda k, text, box: {"id": f"p1-t{k}", "text": text, "bbox": box, "size": 9,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    page = {"page": 1, "width": 600, "height": 400,
            "text": [t(1, "Recognitions", [40, 10, 300, 22]),
                     t(2, "Listed in an index", [130, 60, 500, 70]), t(3, "for the tenth year", [130, 72, 500, 82]),
                     t(4, "Rated a leader", [130, 160, 500, 170])],
            "images": [{"id": "p1-i1", "bbox": [40, 150, 120, 180], "xref": 5, "pixels": [9, 9], "format": "png", "name": "a.png"},
                       {"id": "p1-i2", "bbox": [40, 55, 120, 85], "xref": 6, "pixels": [9, 9], "format": "png", "name": "b.png"}],
            "drawings": []}
    labelled = lb.normalise({"page_title": "Recognitions", "title_ids": ["p1-t1"], "page_role": "content", "blocks": [
        {"type": "heading", "level": 1, "ids": ["p1-t1"]},
        {"type": "image", "image_kind": "logo", "ids": ["p1-i1"], "caption_ids": []},     # (the second row's logo)
        {"type": "paragraph", "ids": ["p1-t2", "p1-t3"]},
        {"type": "image", "image_kind": "logo", "ids": ["p1-i2"], "caption_ids": []},     # (the first row's logo)
        {"type": "paragraph", "ids": ["p1-t4"]}]}, page)
    assert lb.logo_rows(page, labelled) == 2
    assert [lb.block_ids(b) for b in labelled["blocks"]] == [["p1-t1"], ["p1-i2"], ["p1-t2", "p1-t3"], ["p1-i1"], ["p1-t4"]]
    assert lb.logo_rows(page, labelled) == 0                                 # (already in place)


def test_a_chart_found_twice_is_one_and_plots_keep_their_own_legends():
    """Q2 p4's shape: three chart pictures with legend and label pictures by them; two chart areas
    each read both of the right-hand charts, with the pictures paired wrongly."""
    im = lambda k, box: {"id": f"p4-i{k}", "bbox": box, "xref": k, "pixels": [9, 9], "format": "png", "name": f"{k}.png"}  # noqa: E731
    page = {"page": 4, "width": 960, "height": 540,
            "text": [{"id": "p4-t11", "text": "FY27", "bbox": [839, 346, 861, 358], "size": 11, "bold": False,
                      "italic": False, "colour": "#000000", "font": "F"},
                     {"id": "p4-t12", "text": "(%)", "bbox": [135, 146, 150, 157], "size": 11, "bold": False,
                      "italic": False, "colour": "#000000", "font": "F"}],
            "images": [im(2, [762, 140, 941, 289]), im(3, [11, 114, 525, 330]), im(4, [27, 320, 254, 345]),
                       im(5, [708, 273, 782, 300]), im(6, [571, 132, 718, 322]), im(7, [614, 323, 717, 346]),
                       im(8, [564, 317, 622, 343]), im(9, [784, 325, 908, 344])],
            "drawings": []}
    pts = lambda label, series, values: [{"label": label, "series": s, "value": v, "value_id": None}  # noqa: E731
                                         for s, v in zip(series, values)]
    india, fy27 = (["2024", "2025", "2026"], ["7.3", "7.2", "7.8"]), (["Aug", "Oct"], ["6.7", "7.1"])
    chart = lambda title, ids, label, sv: {"type": "chart", "chart_kind": "bar_grouped", "title": title,  # noqa: E731
                                           "title_ids": [], "ids": ids, "note_ids": [], "series": sv[0],
                                           "points": pts(label, *sv)}
    labelled = {"page": 4, "title_ids": [], "blocks": [
        chart("Real GDP Growth (%)", ["p4-t12", "p4-i3"], "World", (["2025"], ["3.5"])),
        chart("India*", ["p4-i2"], "India*", india), chart("FY27", ["p4-i4"], "FY27", fy27),
        chart("", ["p4-i6", "p4-i8"], "India*", india), chart("", ["p4-t11", "p4-i5", "p4-i7", "p4-i9"], "FY27", fy27)]}
    assert lb.regroup_charts(page, labelled) == {"twins_merged": 2, "pieces_moved": 4}
    got = {b["title"]: sorted(lb.block_ids(b)) for b in labelled["blocks"]}
    assert got == {"Real GDP Growth (%)": ["p4-i3", "p4-i4", "p4-t12"],
                   "India*": ["p4-i5", "p4-i6", "p4-i7", "p4-i8"],
                   "FY27": ["p4-i2", "p4-i9", "p4-t11"]}
    assert lb.regroup_charts(page, labelled) is None                         # (settled: nothing more to do)


def test_an_own_title_is_one_heading_never_two_columns_headings():
    page = _note_page()
    page["text"].append({**page["text"][2], "id": "p1-t7", "text": "Investments", "bbox": [40, 111, 300, 121]})
    page["text"].append({**page["text"][2], "id": "p1-t8", "text": "10. Loans", "bbox": [320, 100, 560, 110]})
    labelled = lb.normalise({"page_title": "", "title_ids": [], "page_role": "statement", "continues_previous": False,
                             "blocks": [{"type": "header_footer", "ids": ["p1-t1", "p1-t6"]},
                                        {"type": "paragraph", "ids": ["p1-t2", "p1-t3", "p1-t7", "p1-t8", "p1-t4", "p1-t5"]}]}, page)
    got = lb.apply_own_title(labelled, page, {"title_ids": ["p1-t3", "p1-t7", "p1-t8"], "continues_previous": False}, {"p1-t1"})
    assert got["title"] == "9. Current Investments Investments" and labelled["title_ids"] == ["p1-t3", "p1-t7"]


def test_a_frame_touching_another_charts_plot_goes_to_that_chart():
    im = lambda k, box: {"id": f"p5-i{k}", "bbox": box, "xref": k, "pixels": [9, 9], "format": "png", "name": f"{k}.png"}  # noqa: E731
    page = {"page": 5, "width": 960, "height": 540, "text": [],
            "images": [im(6, [32, 101, 316, 271]), im(7, [348, 105, 626, 272])],
            "drawings": [{"id": "p5-d5", "bbox": [344, 102, 628, 273], "fill": None, "stroke": "#cccccc", "paths": 4}]}
    labelled = {"page": 5, "title_ids": [], "blocks": [
        {"type": "chart", "title": "A", "title_ids": [], "ids": ["p5-i6", "p5-d5"], "points": []},
        {"type": "chart", "title": "B", "title_ids": [], "ids": ["p5-i7"], "points": []}]}
    assert lb.regroup_charts(page, labelled) == {"pieces_moved": 1}
    assert [b["ids"] for b in labelled["blocks"]] == [["p5-i6"], ["p5-i7", "p5-d5"]]


def test_a_footer_line_on_only_two_pages_is_asked_about():
    page = _note_page()
    labelled = lb.normalise({"page_title": "", "title_ids": [], "page_role": "statement", "continues_previous": False,
                             "blocks": [{"type": "header_footer", "ids": ["p1-t1", "p1-t5", "p1-t6"]},
                                        {"type": "paragraph", "ids": ["p1-t2", "p1-t3", "p1-t4"]}]}, page)
    running = {"p1-t1", "p1-t5", "p1-t6"}
    counts = {lb._line_key(t): 9 for t in page["text"]}
    assert lb.lone_footers(page, labelled, running, counts) == []           # (in the margin, on every page)
    counts[lb._line_key(page["text"][4])] = 2                                # ("Standalone Financials" on two pages)
    assert lb.lone_footers(page, labelled, running, counts) == ["p1-t5"]
    assert lb.page_counts([page, page])[lb._line_key(page["text"][0])] == 2


def test_two_overlapping_diagrams_are_one_composition():
    page = _two_chart_page()
    page["images"][1]["bbox"] = [60, 120, 260, 280]                          # (a collage set into the grid)
    labelled = lb.normalise({**TWO_CHARTS, "blocks": [
        TWO_CHARTS["blocks"][0],
        {"type": "diagram", "diagram_kind": "other_diagram", "title_ids": ["p1-t2"], "nodes": [{"ids": ["p1-i1", "p1-t4"]}],
         "edges": [], "note_ids": [], "ids": []},
        {"type": "paragraph", "ids": ["p1-t5"]},
        {"type": "diagram", "diagram_kind": "other_diagram", "title_ids": ["p1-t3"], "nodes": [{"ids": ["p1-i2", "p1-t6"]}, {"ids": ["p1-t7"]}],
         "edges": [{"from": 0, "to": 1}], "note_ids": [], "ids": []},
        {"type": "decoration", "ids": ["p1-d1"]}]}, page)
    assert lb.merge_overlapping_diagrams(page, labelled) == 1
    d = [b for b in labelled["blocks"] if b["type"] == "diagram"]
    # (the paragraph read between them lies inside the composition: it joins it in its place)
    assert len(d) == 1 and d[0]["nodes"] == [["p1-i1", "p1-t4"], ["p1-t5"], ["p1-i2", "p1-t6"], ["p1-t7"]]
    assert d[0]["title_ids"] == ["p1-t2", "p1-t3"] and d[0]["edges"] == [{"from": 2, "to": 3}]
    assert [b["type"] for b in labelled["blocks"]] == ["heading", "diagram", "decoration"]


def test_overlapping_diagrams_with_other_text_read_between_them_stay_apart():
    page = _two_chart_page()
    page["images"][1]["bbox"] = [60, 120, 260, 280]
    page["text"][4]["bbox"] = [40, 350, 200, 362]                            # (a paragraph below both, read between)
    labelled = lb.normalise({**TWO_CHARTS, "blocks": [
        TWO_CHARTS["blocks"][0],
        {"type": "diagram", "diagram_kind": "other_diagram", "title_ids": ["p1-t2"], "nodes": [{"ids": ["p1-i1", "p1-t4"]}],
         "edges": [], "note_ids": [], "ids": []},
        {"type": "paragraph", "ids": ["p1-t5"]},
        {"type": "diagram", "diagram_kind": "other_diagram", "title_ids": ["p1-t3"], "nodes": [{"ids": ["p1-i2", "p1-t6"]}, {"ids": ["p1-t7"]}],
         "edges": [], "note_ids": [], "ids": []},
        {"type": "decoration", "ids": ["p1-d1"]}]}, page)
    assert lb.merge_overlapping_diagrams(page, labelled) == 0


def test_an_own_title_that_repeats_the_topic_before_carries_it_on():
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page(width=600, height=400)
    pages = [json.loads(json.dumps(_page()).replace('"p1-', f'"p{n}-')) for n in (1, 2, 3)]
    heads = {1: "9. Investments", 2: "9. Investments (carried on)", 3: "10. Loans"}
    for n, pg in enumerate(pages, 1):
        pg["page"] = n
        pg["text"][0]["text"] = "Notes to the Statements"
        pg["text"][1]["text"] = heads[n]

    def call(parts, schema, *, provider):
        n = int(parts[1]["text"].split("PAGE ")[1].split()[0])
        if schema is lb.REPAIR_SCHEMA:
            return _resp({"assign": []})
        if schema is lb.OWN_TITLE_SCHEMA:
            return _resp({"title_ids": [f"p{n}-t2"], "continues_previous": False})
        return _resp(json.loads(json.dumps({**GOOD, "title_ids": [], "page_title": ""}).replace('"p1-', f'"p{n}-')))
    got = lb.label(doc.tobytes(), pages, provider=PROVIDER, cache_dir="", call=call)
    assert [(g["page_title"], g["continues_previous"]) for g in got] == [("9. Investments", False), ("", True), ("10. Loans", False)]
    assert got[1]["meta"]["own_title"]["same_topic_as_page_before"] is True


def test_readings_that_differ_only_by_a_piece_keep_every_piece_either_gives():
    page = _two_chart_page()
    page["images"].append({"id": "p1-i3", "bbox": [40, 302, 200, 312], "xref": 7, "pixels": [9, 9], "format": "png", "name": "c.png"})
    less = {**TWO_CHARTS, "blocks": TWO_CHARTS["blocks"][:3] + [{"type": "decoration", "ids": ["p1-d1", "p1-i3"]}]}
    more = {**TWO_CHARTS, "blocks": [TWO_CHARTS["blocks"][0], _chart_block(["p1-t2"], ["p1-i1", "p1-i3"], ["p1-t4", "p1-t5"]),
                                     TWO_CHARTS["blocks"][2], {"type": "decoration", "ids": ["p1-d1"]}]}
    for a, b in ((less, more), (more, less)):                                 # (either way round: the same answer)
        call, sent = _paged({"A": a, "B": b})
        out = lb.label_page(page, 3, b"jpeg", sha="0" * 64, provider=PROVIDER, call=call)
        assert sent == ["A", "B"]                                              # (no tie-break call)
        chart = next(b for b in out["blocks"] if b["type"] == "chart")
        assert "p1-i3" in chart["ids"] and out["meta"]["consistency"]["tiebreak"] == "union"


def test_a_chart_areas_readings_that_differ_only_by_a_piece_are_joined():
    base = {"title_ids": ["p1-t2"], "title": "Sales", "chart_kind": "bar_vertical", "description": "", "unit": "",
            "series": [], "values_printed": True, "points": [], "label_ids": [], "note_ids": []}
    a = {"charts": [{**base, "piece_ids": ["p1-i1"]}], "not_chart_ids": ["p1-i2"]}
    b = {"charts": [{**base, "piece_ids": ["p1-i1", "p1-i2"]}], "not_chart_ids": []}
    got = lb.union_chart_pieces(a, b, {"p1-i1", "p1-i2"})
    assert got["charts"][0]["piece_ids"] == ["p1-i1", "p1-i2"] and got["not_chart_ids"] == []
    assert lb.union_chart_pieces(b, a, {"p1-i1", "p1-i2"})["charts"][0]["piece_ids"] == ["p1-i1", "p1-i2"]


def test_word_boxes_in_a_row_become_one_diagram_of_boxes():
    t = lambda k, text, box: {"id": f"p1-t{k}", "text": text, "bbox": box, "size": 10,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    page = {"page": 1, "width": 960, "height": 540,
            "text": [t(1, "Navigating", [40, 20, 400, 40])] + [x for n in range(3) for x in (
                t(2 + 2 * n, f"Step {n}", [40 + 300 * n, 200, 200 + 300 * n, 212]),
                t(3 + 2 * n, f"what step {n} does", [40 + 300 * n, 220, 240 + 300 * n, 232]))],
            "images": [{"id": "p1-i1", "bbox": [60, 160, 90, 190], "xref": 5, "pixels": [9, 9], "format": "png", "name": "a.png"}],
            "drawings": [{"id": f"p1-d{n + 1}", "bbox": [25 + 300 * n, 150, 265 + 300 * n, 300], "fill": "#e8ebf3",
                          "stroke": None, "paths": 1} for n in range(3)]
                        + [{"id": "p1-d4", "bbox": [25, 150, 265, 300], "fill": None, "stroke": "#000000", "paths": 1}]}
    blocks = [{"type": "heading", "level": 1, "ids": ["p1-t1"]}]
    for n in range(3):
        blocks += [{"type": "heading", "level": 2, "ids": [f"p1-t{2 + 2 * n}"]}, {"type": "paragraph", "ids": [f"p1-t{3 + 2 * n}"]}]
    blocks += [{"type": "image", "image_kind": "icon", "ids": ["p1-i1"], "caption_ids": []},
               {"type": "decoration", "ids": ["p1-d1", "p1-d2", "p1-d3", "p1-d4"]}]
    labelled = {"page": 1, "title_ids": ["p1-t1"], "blocks": blocks}
    assert lb.cards_to_diagram(page, labelled) == 3
    d = next(b for b in labelled["blocks"] if b["type"] == "diagram")
    assert d["nodes"] == [["p1-i1", "p1-t2", "p1-t3"], ["p1-t4", "p1-t5"], ["p1-t6", "p1-t7"]]
    assert sorted(d["ids"]) == ["p1-d1", "p1-d2", "p1-d3", "p1-d4"]          # (the box drawn twice: one card)
    assert [b["type"] for b in labelled["blocks"]] == ["heading", "diagram"]


def test_a_running_header_is_one_template_line_a_topic_title_may_grow():
    pages = []
    for n, size in ((1, 22.0), (2, 18.0), (3, 18.0), (4, 18.0)):
        pg = _page(n)
        pg["text"][0].update(text="Portfolios for the Future", size=size)
        pages.append(pg)
    assert not lb.same_size_everywhere(pages, pages[1], ["p2-t1"])
    for pg in pages:
        pg["text"][0]["size"] = 16.0
    assert lb.same_size_everywhere(pages, pages[1], ["p2-t1"])
    assert lb.in_top_band(pages[1], ["p2-t1"]) and not lb.in_top_band(pages[1], ["p2-t2"])


def test_charts_take_the_picture_printed_under_their_own_title():
    t = lambda k, text, box: {"id": f"p5-t{k}", "text": text, "bbox": box, "size": 10,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    im = lambda k, box: {"id": f"p5-i{k}", "bbox": box, "xref": k, "pixels": [9, 9], "format": "png", "name": f"{k}.png"}  # noqa: E731
    page = {"page": 5, "width": 960, "height": 540,
            "text": [t(1, "Brent", [657, 84, 914, 97]), t(2, "US 10Y", [39, 303, 239, 318]), t(3, "India 10Y", [352, 305, 510, 318])],
            "images": [im(3, [652, 101, 935, 271]), im(4, [33, 324, 317, 494]), im(5, [345, 324, 629, 494])], "drawings": []}
    chart = lambda title, pic: {"type": "chart", "chart_kind": "line", "title_ids": [title], "ids": [pic], "points": []}  # noqa: E731
    labelled = {"page": 5, "title_ids": [], "blocks": [chart("p5-t1", "p5-i4"), chart("p5-t2", "p5-i5"), chart("p5-t3", "p5-i3")]}
    assert lb.pair_by_position(page, labelled) == 3
    assert [b["ids"] for b in labelled["blocks"]] == [["p5-i3"], ["p5-i4"], ["p5-i5"]]
    assert lb.pairing_faults(page, labelled) == []


def test_a_pages_charts_are_read_row_by_row():
    im = lambda k, box: {"id": f"p5-i{k}", "bbox": box, "xref": k, "pixels": [9, 9], "format": "png", "name": f"{k}.png"}  # noqa: E731
    page = {"page": 5, "width": 960, "height": 540, "text": [],
            "images": [im(1, [30, 100, 300, 270]), im(2, [330, 100, 600, 270]), im(3, [30, 320, 300, 490]), im(4, [650, 100, 930, 270])],
            "drawings": []}
    chart = lambda pic: {"type": "chart", "chart_kind": "line", "title_ids": [], "ids": [pic], "points": []}  # noqa: E731
    labelled = {"page": 5, "title_ids": [], "blocks": [chart("p5-i1"), chart("p5-i2"), chart("p5-i3"), {"type": "paragraph", "ids": []},
                                                       chart("p5-i4")]}
    assert lb.charts_in_rows(page, labelled) == 2
    assert [b["ids"] for b in labelled["blocks"]] == [["p5-i1"], ["p5-i2"], ["p5-i4"], [], ["p5-i3"]]


def test_a_rule_under_a_row_of_charts_does_not_move_the_chart_it_was_given_to_the_left():
    # two charts side by side; the baseline drawn under both was given to the right one, so its
    # drawn area starts left of the left chart: left to right is still by where each chart lies
    t = lambda k, text, box: {"id": f"p10-t{k}", "text": text, "bbox": box, "size": 10,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    d = lambda k, box: {"id": f"p10-d{k}", "bbox": box, "fill": "#002060", "stroke": None, "paths": 1}  # noqa: E731
    page = {"page": 10, "width": 960, "height": 540, "images": [],
            "text": [t(1, "Revenue", [170, 118, 360, 140]), t(2, "PBIT Margin", [600, 118, 790, 140]),
                     t(3, "FY19", [124, 357, 157, 375]), t(4, "FY24", [405, 357, 438, 375]),
                     t(5, "FY19", [523, 358, 559, 377]), t(6, "FY24", [831, 358, 867, 377])],
            "drawings": [d(1, [123, 196, 438, 343]), d(2, [112, 342, 880, 343]), d(3, [540, 268, 850, 298])]}
    right = {"type": "chart", "chart_kind": "line", "title_ids": ["p10-t2"], "ids": ["p10-d2", "p10-d3", "p10-t5", "p10-t6"],
             "points": []}
    left = {"type": "chart", "chart_kind": "bar_vertical", "title_ids": ["p10-t1"], "ids": ["p10-d1", "p10-t3", "p10-t4"],
            "points": []}
    labelled = {"page": 10, "title_ids": [], "blocks": [right, left]}
    assert lb.charts_in_rows(page, labelled) == 2
    assert labelled["blocks"] == [left, right]


def test_a_chart_read_before_the_table_printed_left_of_it_is_read_after_it():
    # (the CMD deck's p13: "FMCG Per Capita Consumption", a chart whose title is all the labels gave
    # it, read before the "% Penetration" table printed left of it in the same row)
    t = lambda k, text, box: {"id": f"p13-t{k}", "text": text, "bbox": box, "size": 10,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    d = lambda k, box: {"id": f"p13-d{k}", "bbox": box, "fill": "#002060", "stroke": None, "paths": 1}  # noqa: E731
    page = {"page": 13, "width": 960, "height": 540, "images": [],
            "text": [t(1, "FMCG Per Capita Consumption", [674, 346, 815, 357]), t(2, "% Penetration (All India Urban)", [480, 314, 640, 326]),
                     t(3, "Facewash", [480, 340, 540, 352]), t(4, "24", [600, 340, 612, 352]),
                     t(5, "Juices", [480, 460, 540, 472]), t(6, "6", [600, 460, 606, 472]),
                     t(7, "Rapidly urbanising population", [187, 495, 362, 509])],
            "drawings": [d(1, [672, 300, 900, 480])]}
    chart = {"type": "chart", "chart_kind": "bar_vertical", "title_ids": ["p13-t1"], "ids": [], "points": []}
    table = {"type": "table", "title_ids": ["p13-t2"], "ids": [], "header_rows": [],
             "rows": [[["p13-t3"], ["p13-t4"]], [["p13-t5"], ["p13-t6"]]]}
    caption = {"type": "caption", "ids": ["p13-t7"]}
    labelled = {"page": 13, "title_ids": [], "blocks": [caption, chart, table]}
    assert lb.panels_left_to_right(page, labelled) == 1
    assert labelled["blocks"] == [caption, table, chart]
    # (read left to right already, or one under the other: as they are)
    assert lb.panels_left_to_right(page, labelled) == 0
    below = {**chart, "title_ids": ["p13-t7"]}
    labelled = {"page": 13, "title_ids": [], "blocks": [table, below]}
    assert lb.panels_left_to_right(page, labelled) == 0


def test_pictures_go_into_the_panel_of_their_own_heading():
    t = lambda k, text, box: {"id": f"p1-t{k}", "text": text, "bbox": box, "size": 10,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    im = lambda k, box: {"id": f"p1-i{k}", "bbox": box, "xref": k, "pixels": [9, 9], "format": "png", "name": f"{k}.png"}  # noqa: E731
    page = {"page": 1, "width": 600, "height": 800,
            "text": [t(1, "Title", [40, 20, 300, 40]), t(2, "Left panel", [40, 100, 200, 112]), t(3, "Right panel", [320, 100, 480, 112]),
                     t(4, "Lower panel", [40, 420, 200, 432]), t(5, "a crop", [40, 312, 200, 322]), t(6, "a field", [40, 600, 200, 610])],
            "images": [im(1, [40, 130, 280, 300]), im(2, [320, 130, 560, 300]), im(3, [40, 450, 280, 590])], "drawings": []}
    blocks = [{"type": "heading", "level": 1, "ids": ["p1-t1"]}, {"type": "heading", "level": 2, "ids": ["p1-t2"]},
              {"type": "heading", "level": 2, "ids": ["p1-t3"]},
              {"type": "image", "image_kind": "photo", "ids": ["p1-i3", "p1-i1"], "caption_ids": ["p1-t5", "p1-t6"]},
              {"type": "heading", "level": 2, "ids": ["p1-t4"]},
              {"type": "image", "image_kind": "photo", "ids": ["p1-i2"], "caption_ids": []}]
    labelled = {"page": 1, "title_ids": ["p1-t1"], "blocks": blocks}
    assert lb.pictures_under_headings(page, labelled) == 1
    got = [(b["type"], b.get("ids"), b.get("caption_ids")) for b in labelled["blocks"]]
    assert got == [("heading", ["p1-t1"], None), ("heading", ["p1-t2"], None),
                   ("heading", ["p1-t3"], None),
                   ("image", ["p1-i3", "p1-i1"], ["p1-t5", "p1-t6"]),         # (pictures under two headings: left as labelled)
                   ("image", ["p1-i2"], []),                                  # (the right panel's photo, moved into its section)
                   ("heading", ["p1-t4"], None)]


def test_a_panels_photo_with_only_its_heading_on_it_is_shown_after_that_heading():
    t = lambda k, text, box: {"id": f"p1-t{k}", "text": text, "bbox": box, "size": 10,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    im = lambda k, box: {"id": f"p1-i{k}", "bbox": box, "xref": k, "pixels": [9, 9], "format": "png", "name": f"{k}.png"}  # noqa: E731
    page = {"page": 1, "width": 960, "height": 540,
            "text": [t(1, "Title", [40, 10, 400, 30]), t(2, "Leading marketer", [150, 97, 400, 110]),
                     t(3, "Hotels", [520, 97, 700, 110]), t(4, "Rooms across the country", [520, 200, 900, 212])],
            "images": [im(1, [24, 93, 466, 315]), im(2, [500, 93, 940, 315])], "drawings": []}
    labelled = {"page": 1, "title_ids": ["p1-t1"], "blocks": [
        {"type": "heading", "level": 1, "ids": ["p1-t1"]}, {"type": "heading", "level": 2, "ids": ["p1-t2"]},
        {"type": "heading", "level": 2, "ids": ["p1-t3"]}, {"type": "paragraph", "ids": ["p1-t4"]},
        {"type": "decoration", "ids": ["p1-i1", "p1-i2"]}]}
    assert lb.panel_photos(page, labelled) == 1                              # (the second backs a paragraph: a backdrop)
    assert [b["type"] for b in labelled["blocks"]] == ["heading", "heading", "image", "heading", "paragraph", "decoration"]
    assert labelled["blocks"][2]["ids"] == ["p1-i1"] and labelled["blocks"][-1]["ids"] == ["p1-i2"]


def test_own_titles_keep_the_documents_topic_title_style():
    def page(n, lines):
        return {"page": n, "width": 600, "height": 800, "images": [], "drawings": [],
                "text": [{"id": f"p{n}-t{k}", "text": text, "bbox": [40, 100 + 20 * k, 400, 110 + 20 * k], "size": 9,
                          "bold": True, "italic": False, "colour": colour, "font": "F"} for k, (text, colour) in enumerate(lines, 1)]}
    blue, black = "#02377c", "#231f20"
    pieces = [page(1, [("1. Policies", blue)]), page(2, [("Impairment of Assets", black)]), page(3, [("2. Estimates", blue)]),
              page(4, [("3. Property", blue), ("Gross Block", black)]), page(5, [("4. Investments", blue)])]
    def lab(n, title):
        lp = {"page": n, "title_ids": title, "page_title": "", "continues_previous": False,
              "blocks": [{"type": "heading", "level": 1, "ids": [f"p{n}-t1"]}] + ([{"type": "paragraph", "ids": [f"p{n}-t2"]}] if n == 4 else []),
              "meta": {"own_title": {}}}
        lp["page_title"] = pieces[n - 1]["text"][0]["text"] if title else ""
        return lp
    pages = [lab(1, ["p1-t1"]), lab(2, ["p2-t1"]), lab(3, ["p3-t1"]), lab(4, []), lab(5, ["p5-t1"])]
    lb.topic_style_titles(pages, pieces, set())
    assert [(p["page_title"], p["continues_previous"]) for p in pages] == [
        ("1. Policies", False), ("", True),                                   # (a sub-heading's style: it carries on)
        ("2. Estimates", False), ("3. Property", False), ("4. Investments", False)]   # (p4: its heading in the topic style)


def test_a_page_number_held_by_a_chart_goes_to_the_footer():
    page = _two_chart_page()
    page["text"].append({"id": "p1-t8", "text": "| 27 |", "bbox": [540, 380, 590, 392], "size": 10,
                         "bold": False, "italic": False, "colour": "#000000", "font": "F"})
    labelled = lb.normalise({**TWO_CHARTS, "blocks": [TWO_CHARTS["blocks"][0],
                                                      _chart_block(["p1-t2"], ["p1-i1"], ["p1-t4", "p1-t5", "p1-t8"]),
                                                      TWO_CHARTS["blocks"][2], TWO_CHARTS["blocks"][3]]}, page)
    assert lb.page_numbers_out(page, labelled) == 1
    assert "p1-t8" not in lb.block_ids(labelled["blocks"][1])
    assert next(b for b in labelled["blocks"] if b["type"] == "header_footer")["ids"] == ["p1-t8"]


def test_a_covered_copy_is_shown_to_the_model_and_hidden_after_labelling():
    page = _two_chart_page()
    page["images"].append({"id": "p1-i3", "bbox": [330, 110, 400, 160], "xref": 6, "pixels": [9, 9], "format": "png",
                           "name": "b.png", "covered_copy": True})
    assert "p1-i3 |" in lb.describe(page, 3)                                 # (the model's request is unchanged)
    labelled = lb.normalise({**TWO_CHARTS, "blocks": TWO_CHARTS["blocks"][:3] + [
        {"type": "image", "image_kind": "logo", "description": "", "ids": ["p1-i3"], "caption_ids": []},
        TWO_CHARTS["blocks"][3]]}, page)
    lb.finish(labelled, page)
    assert "p1-i3" in next(b for b in labelled["blocks"] if b["type"] == "decoration")["ids"]
    assert not any(b["type"] == "image" for b in labelled["blocks"]) and labelled["meta"]["covered_copies_hidden"] == 1


def _logo_png() -> bytes:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (40, 20), "white")
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 19, 19], fill="red")
    d.ellipse([22, 2, 38, 18], fill="blue")
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_a_picture_placed_twice_shows_only_where_the_page_prints_it():
    # a logo laid down twice, the second placement painted over: the page shows the first only. The
    # model was given the covered copy: the shown one takes its place in its block
    from app.v2 import pieces as pc
    doc = pymupdf.open()
    pg = doc.new_page(width=400, height=300)
    xref = pg.insert_image(pymupdf.Rect(50, 50, 130, 90), stream=_logo_png())
    pg.insert_image(pymupdf.Rect(200, 50, 280, 90), xref=xref)
    pg.draw_rect(pymupdf.Rect(195, 45, 285, 95), color=None, fill=(1, 1, 1))
    pdf = doc.tobytes()
    page = pc.pieces(pdf)[0]
    first, second = page["images"]
    shown = pymupdf.open(stream=pdf, filetype="pdf")
    assert lb.copies_shown(shown, page) == 1
    assert first.get("shown_copy") and second.get("unseen_copy")
    labelled = {"page": 1, "title_ids": [], "blocks": [{"type": "image", "image_kind": "logo", "ids": [second["id"]]},
                                                       {"type": "decoration", "ids": [first["id"]]}]}
    assert lb.unseen_copies_out(page, labelled) == 1
    assert labelled["blocks"][0]["ids"] == [first["id"]]
    assert labelled["blocks"][1]["type"] == "decoration" and labelled["blocks"][1]["ids"] == [second["id"]]
    assert second.get("hidden") and not first.get("hidden")


def test_a_picture_the_page_never_shows_leaves_its_block():
    from app.v2 import pieces as pc
    doc = pymupdf.open()
    pg = doc.new_page(width=400, height=300)
    xref = pg.insert_image(pymupdf.Rect(50, 50, 130, 90), stream=_logo_png())
    pg.insert_image(pymupdf.Rect(200, 50, 280, 90), xref=xref)
    pg.draw_rect(pymupdf.Rect(45, 45, 285, 95), color=None, fill=(0.2, 0.6, 0.2))
    pdf = doc.tobytes()
    page = pc.pieces(pdf)[0]
    for im in page["images"]:
        im.pop("hidden", None)                   # (as if the pieces had not seen the cover)
    assert lb.copies_shown(pymupdf.open(stream=pdf, filetype="pdf"), page) == 2
    ids = [im["id"] for im in page["images"]]
    labelled = {"page": 1, "title_ids": [], "blocks": [{"type": "image", "image_kind": "logo", "ids": [ids[0]]},
                                                       {"type": "image", "image_kind": "logo", "ids": [ids[1]]}]}
    assert lb.unseen_copies_out(page, labelled) == 2
    assert [b["type"] for b in labelled["blocks"]] == ["decoration"] and sorted(labelled["blocks"][0]["ids"]) == sorted(ids)


def _cols_page(lines: list[tuple[int, str, list[float]]]) -> dict:
    t = lambda k, text, box: {"id": f"p3-t{k}", "text": text, "bbox": box, "size": 9,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    return {"page": 3, "width": 1190, "height": 842, "images": [], "drawings": [],
            "text": [t(k, text, box) for k, text, box in lines]}


def test_a_columns_opening_lines_put_after_the_blocks_below_them_go_back_to_its_top():
    # two columns of risk cards: each column opens with the end of the risk before it; the labels
    # put those openings after the cards
    page = _cols_page([(1, "Strategic Risk Management", [40, 76, 238, 94]),
                       (2, "Risk Mitigation Strategy", [46, 141, 159, 152]), (3, "• Continuously build supply", [39, 158, 272, 168]),
                       (4, "Diversified Business Portfolio", [109, 431, 232, 447]), (5, "• ITC's Strategy of Organisation", [40, 593, 283, 603]),
                       (6, "• ITC believes that the balance", [298, 140, 525, 150]),
                       (7, "Product and Plastic Packaging", [367, 352, 474, 368]), (8, "• Pursue initiatives in line", [298, 650, 516, 659])])
    b = lambda typ, *ids: {"type": typ, "ids": [f"p3-t{i}" for i in ids]}  # noqa: E731
    blocks = [b("heading", 1), b("heading", 4), b("list", 5), b("heading", 7), b("list", 6), b("list", 8),
              b("list", 3), b("heading", 2), {"type": "header_footer", "ids": []}]
    labelled = {"page": 3, "title_ids": ["p3-t1"], "blocks": blocks}
    assert lb.columns_in_order(page, labelled) > 0
    assert [x["ids"] for x in labelled["blocks"]] == [["p3-t1"], ["p3-t2"], ["p3-t3"], ["p3-t4"], ["p3-t5"],
                                                     ["p3-t6"], ["p3-t7"], ["p3-t8"], []]


def test_rows_of_labels_and_values_read_row_by_row_stay_as_labelled():
    page = _cols_page([(1, "Title", [40, 40, 200, 60]), (2, "Revenue", [40, 100, 120, 110]), (3, "grew 19%", [300, 100, 420, 110]),
                       (4, "Results", [40, 130, 120, 140]), (5, "grew 31%", [300, 130, 420, 140])])
    b = lambda typ, *ids: {"type": typ, "ids": [f"p3-t{i}" for i in ids]}  # noqa: E731
    labelled = {"page": 3, "title_ids": ["p3-t1"], "blocks": [b("heading", 1), b("label", 2), b("paragraph", 3),
                                                             b("label", 4), b("paragraph", 5)]}
    assert lb.columns_in_order(page, labelled) == 0


def test_a_page_with_a_picture_is_not_read_by_columns():
    page = _cols_page([(1, "Title", [40, 40, 200, 60]), (2, "a", [40, 100, 280, 110]), (3, "b", [40, 300, 280, 310]),
                       (4, "c", [300, 100, 520, 110]), (5, "d", [300, 300, 520, 310])])
    page["images"] = [{"id": "p3-i1", "bbox": [600, 100, 700, 200], "xref": 5, "pixels": [9, 9]}]
    b = lambda typ, *ids: {"type": typ, "ids": list(ids)}  # noqa: E731
    labelled = {"page": 3, "title_ids": ["p3-t1"], "blocks": [b("heading", "p3-t1"), b("paragraph", "p3-t3"), b("paragraph", "p3-t2"),
                                                             b("paragraph", "p3-t4"), b("paragraph", "p3-t5"),
                                                             b("image", "p3-i1")]}
    assert lb.columns_in_order(page, labelled) == 0


def test_side_by_side_panels_own_what_is_printed_under_their_headings():
    # two panels side by side under a full-width one: the left panel's bullets were read under the
    # right panel's heading, and one picture block holds a photo of each lower panel
    t = lambda k, text, box: {"id": f"p17-t{k}", "text": text, "bbox": box, "size": 9,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    im = lambda k, box: {"id": f"p17-i{k}", "bbox": box, "xref": k, "pixels": [9, 9], "format": "png", "name": f"{k}.png"}  # noqa: E731
    page = {"page": 17, "width": 595, "height": 842, "drawings": [],
            "text": [t(1, "Agri Business", [42, 88, 498, 125]), t(5, "Nicotine", [53, 168, 226, 187]),
                     t(42, "Biological Extracts", [311, 167, 415, 186]), t(8, "• 99.5% purity", [60, 195, 241, 208]),
                     t(35, "• High-quality extracts", [310, 195, 489, 208]), t(10, "Farming as a Service", [57, 425, 175, 444]),
                     t(13, "ITC is aligning crop production", [256, 479, 535, 492]), t(28, "Maize crop", [53, 521, 81, 530]),
                     t(23, "Climate Resilient Seeds", [57, 631, 189, 649]), t(24, "ITC is strengthening", [46, 669, 250, 682])],
            "images": [im(9, [19, 238, 277, 384]), im(1, [20, 431, 224, 546]), im(5, [223, 719, 312, 771]),
                       im(8, [303, 238, 543, 373])]}
    b = lambda typ, ids, **kw: {"type": typ, "ids": [f"p17-{i}" for i in ids], **kw}  # noqa: E731
    blocks = [b("heading", ["t1"], level=1), b("heading", ["t5"], level=2), b("image", ["i9"], caption_ids=[]),
              b("heading", ["t42"], level=2), b("list", ["t8"]), b("list", ["t35"]),
              b("image", ["i1", "i5"], caption_ids=["p17-t28"]), b("image", ["i8"], caption_ids=[]),
              b("heading", ["t10"], level=2), b("paragraph", ["t13"]),
              b("heading", ["t23"], level=2), b("paragraph", ["t24"])]
    labelled = {"page": 17, "title_ids": ["p17-t1"], "blocks": blocks}
    assert lb.blocks_in_their_regions(page, labelled) == 3
    got = [(x["type"], x["ids"], x.get("caption_ids")) for x in labelled["blocks"]]
    assert got == [("heading", ["p17-t1"], None), ("heading", ["p17-t5"], None),
                   ("list", ["p17-t8"], None),                                   # (the left panel's bullets)
                   ("image", ["p17-i9"], []),
                   ("heading", ["p17-t42"], None), ("list", ["p17-t35"], None), ("image", ["p17-i8"], []),
                   ("heading", ["p17-t10"], None),
                   ("image", ["p17-i1"], ["p17-t28"]),                           # (its photo with its caption)
                   ("paragraph", ["p17-t13"], None),
                   ("heading", ["p17-t23"], None), ("paragraph", ["p17-t24"], None),
                   ("image", ["p17-i5"], [])]


def test_centred_panel_headings_own_their_panels_from_gutter_to_gutter():
    # three framed panels side by side, each heading centred over its panel and its bullets set from
    # the panel's left edge: the right panel's bullets start left of its own heading
    t = lambda k, text, box: {"id": f"p11-t{k}", "text": text, "bbox": box, "size": 16,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    d = lambda k, box: {"id": f"p11-d{k}", "bbox": box, "fill": None, "stroke": "#000000", "paths": 1}  # noqa: E731
    page = {"page": 11, "width": 960, "height": 540, "images": [],
            "text": [t(1, "Focus areas", [340, 28, 619, 57]), t(2, "Environment", [94, 121, 237, 150]),
                     t(3, "• Water", [35, 186, 226, 208]), t(4, "Social", [450, 121, 521, 150]),
                     t(5, "• Livelihoods", [308, 186, 544, 208]), t(6, "Governance", [732, 125, 879, 154]),
                     t(7, "• Ethics", [684, 225, 869, 248])],
            "drawings": [d(1, [0, 0, 960, 540]), d(2, [27, 174, 286, 505]), d(3, [301, 174, 659, 532]),
                         d(4, [676, 174, 935, 489])]}
    b = lambda typ, ids, **kw: {"type": typ, "ids": [f"p11-{i}" for i in ids], **kw}  # noqa: E731
    blocks = [b("heading", ["t1"], level=1), b("heading", ["t2"], level=2), b("list", ["t3"]),
              b("heading", ["t4"], level=2), b("list", ["t5"]), b("heading", ["t6"], level=2), b("list", ["t7"]),
              b("decoration", ["d1", "d2", "d3", "d4"])]
    labelled = {"page": 11, "title_ids": ["p11-t1"], "blocks": [dict(x) for x in blocks]}
    assert lb.blocks_in_their_regions(page, labelled) == 0          # (each list already under its own heading)
    assert [x["ids"] for x in labelled["blocks"]] == [x["ids"] for x in blocks]
    _heads, _hbox, home = lb._heading_homes(page, labelled)
    assert home([684, 225, 869, 248], rows=False) is labelled["blocks"][5]     # (Governance's, not Social's)
    assert home([308, 186, 544, 208], rows=False) is labelled["blocks"][3]     # (Social's, not Environment's)


def test_a_picture_block_over_four_panels_is_cut_per_panel():
    # 2 x 2 panels, headings centred over them; one picture block holds the first panel's photos,
    # the second panel's photos and a third panel's photo
    t = lambda k, text, box: {"id": f"p2-t{k}", "text": text, "bbox": box, "size": 12,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    im = lambda k, box: {"id": f"p2-i{k}", "bbox": box, "xref": k, "pixels": [9, 9], "format": "png", "name": f"{k}.png"}  # noqa: E731
    page = {"page": 2, "width": 960, "height": 540,
            "text": [t(1, "Title", [204, 29, 757, 57]), t(2, "Marketer", [155, 112, 335, 130]),
                     t(3, "Hotels", [506, 111, 915, 130]), t(4, "Agri", [68, 330, 420, 346]),
                     t(5, "Paper", [498, 329, 922, 345])],
            "images": [im(6, [40, 142, 169, 258]), im(13, [182, 144, 300, 209]), im(14, [290, 148, 335, 185]),
                       im(30, [310, 266, 447, 309]), im(31, [379, 138, 462, 177]),
                       im(10, [502, 138, 633, 227]), im(11, [639, 136, 783, 311]), im(5, [35, 358, 271, 490]),
                       im(37, [276, 359, 453, 512]), im(35, [494, 358, 641, 508])],
            "drawings": [{"id": "p2-d5", "bbox": [23, 105, 932, 350], "fill": "#1d1815", "stroke": None, "paths": 1}]}
    b = lambda typ, ids, **kw: {"type": typ, "ids": [f"p2-{i}" for i in ids], **kw}  # noqa: E731
    blocks = [b("heading", ["t1"], level=1), b("heading", ["t2"], level=2),
              b("image", ["i6", "i13", "i14", "i30", "i31", "i10", "i11", "i5"], caption_ids=[]),
              b("heading", ["t3"], level=2), b("heading", ["t4"], level=2), b("image", ["i37"], caption_ids=[]),
              b("heading", ["t5"], level=2), b("image", ["i35"], caption_ids=[]), b("decoration", ["d5"])]
    labelled = {"page": 2, "title_ids": ["p2-t1"], "blocks": blocks}
    assert lb.blocks_in_their_regions(page, labelled) == 2
    got = [(x["type"], x["ids"]) for x in labelled["blocks"]]
    assert got == [("heading", ["p2-t1"]), ("heading", ["p2-t2"]), ("image", ["p2-i6", "p2-i13", "p2-i14", "p2-i30", "p2-i31"]),
                   ("heading", ["p2-t3"]), ("image", ["p2-i10", "p2-i11"]),
                   ("heading", ["p2-t4"]), ("image", ["p2-i5"]), ("image", ["p2-i37"]),
                   ("heading", ["p2-t5"]), ("image", ["p2-i35"]), ("decoration", ["p2-d5"])]


def test_panels_stacked_one_under_another_are_left_to_pictures_under_headings():
    t = lambda k, text, box: {"id": f"p2-t{k}", "text": text, "bbox": box, "size": 9,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    page = {"page": 2, "width": 595, "height": 842, "drawings": [], "images": [],
            "text": [t(1, "A", [40, 100, 200, 112]), t(2, "a text", [40, 300, 200, 312]),
                     t(3, "B", [40, 400, 200, 412]), t(4, "b text", [40, 130, 200, 142])]}
    blocks = [{"type": "heading", "ids": ["p2-t1"]}, {"type": "paragraph", "ids": ["p2-t2"]},
              {"type": "heading", "ids": ["p2-t3"]}, {"type": "paragraph", "ids": ["p2-t4"]}]
    labelled = {"page": 2, "title_ids": [], "blocks": blocks}
    assert lb.blocks_in_their_regions(page, labelled) == 0


def test_two_blocks_given_each_others_pictures_take_them_back():
    # a chart read under Q20 holds the tiles' picture printed under Q21, and the tiles hold the chart;
    # the chart also holds the page's top rule
    t = lambda k, text, box: {"id": f"p15-t{k}", "text": text, "bbox": box, "size": 9,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    im = lambda k, box: {"id": f"p15-i{k}", "bbox": box, "xref": k, "pixels": [9, 9], "format": "png", "name": f"{k}.png"}  # noqa: E731
    page = {"page": 15, "width": 595, "height": 842,
            "text": [t(4, "Q20. What is the Dividend policy?", [58, 117, 538, 129]), t(6, "As per the policy", [89, 152, 268, 164]),
                     t(25, "Q21. Please explain the Triple Bottom Line", [58, 453, 538, 465])],
            "images": [im(1, [68, 478, 552, 628]), im(2, [277, 153, 562, 286])],
            "drawings": [{"id": "p15-d1", "bbox": [57, 49, 557, 53], "fill": "#34aba2", "stroke": None, "paths": 1}]}
    blocks = [{"type": "heading", "ids": ["p15-t4"]}, {"type": "paragraph", "ids": ["p15-t6"]},
              {"type": "chart", "chart_kind": "combo_bar_line", "title_ids": [], "ids": ["p15-i1", "p15-d1"], "points": []},
              {"type": "heading", "ids": ["p15-t25"]},
              {"type": "kpi_tiles", "tiles": [{"value_ids": ["p15-i2"], "label_ids": []}]},
              {"type": "decoration", "ids": []}]
    labelled = {"page": 15, "title_ids": [], "blocks": blocks}
    assert lb.pictures_swapped_back(page, labelled) == 2
    assert labelled["blocks"][2]["ids"] == ["p15-i2"]
    assert labelled["blocks"][4]["tiles"][0]["value_ids"] == ["p15-i1"]
    assert labelled["blocks"][5]["ids"] == ["p15-d1"]


def test_a_page_whose_title_is_only_in_a_picture_is_titled_by_its_first_heading():
    def lp(n, title, blocks, cont=False):
        return {"page": n, "page_title": title, "title_ids": [f"p{n}-t1"] if title else [], "continues_previous": cont,
                "page_role": "content", "blocks": blocks, "meta": {}}
    pieces = [{"page": n, "text": [{"id": f"p{n}-t{k}", "text": f"line {n}.{k}"} for k in (1, 2, 3)]} for n in range(1, 9)]
    pages = [lp(1, "Infotech", [{"type": "heading", "ids": ["p1-t1"]}, {"type": "paragraph", "ids": ["p1-t2"]}]),
             lp(2, "", [{"type": "kpi_tiles", "tiles": []}, {"type": "heading", "level": 2, "ids": ["p2-t2"]},
                        {"type": "paragraph", "ids": ["p2-t3"]}]),
             lp(3, "", [{"type": "paragraph", "ids": ["p3-t1"]}, {"type": "heading", "ids": ["p3-t2"]}]),
             lp(4, "Board", [{"type": "heading", "ids": ["p4-t1"]}])]
    pages += [lp(n, f"Topic {n}", [{"type": "heading", "ids": [f"p{n}-t1"]}]) for n in range(5, 9)]  # (6 of 8 titled)
    assert lb.heading_titles(pages, pieces) == 1
    assert pages[1]["title_ids"] == ["p2-t2"] and pages[1]["page_title"] == "line 2.2"
    assert pages[2]["title_ids"] == []                 # (it opens with running text: it carries on)


def test_diagrams_inside_one_drawn_frame_are_one_composition():
    t = lambda k, text, box: {"id": f"p9-t{k}", "text": text, "bbox": box, "size": 12,  # noqa: E731
                              "bold": True, "italic": False, "colour": "#ffffff", "font": "F"}
    page = {"page": 9, "width": 960, "height": 540, "images": [],
            "text": [t(1, "STRATEGY", [34, 13, 343, 74]), t(2, "PORTFOLIO", [560, 120, 680, 140]),
                     t(3, "SUPERIORITY", [720, 300, 860, 320]), t(4, "ORGANIZATION", [450, 330, 600, 350])],
            "drawings": [{"id": "p9-d1", "bbox": [0, 0, 960, 540], "fill": "#003aa2", "stroke": None, "paths": 1},
                         {"id": "p9-d2", "bbox": [423, 10, 941, 530], "fill": "#289ee1", "stroke": None, "paths": 5}]}
    dg = lambda title, node: {"type": "diagram", "diagram_kind": "framework_boxes", "title_ids": [title], "nodes": [[node]] if node else [], "ids": []}  # noqa: E731
    blocks = [{"type": "heading", "ids": ["p9-t1"]}, dg("p9-t4", None), dg("p9-t2", None), dg("p9-t3", None),
              {"type": "decoration", "ids": ["p9-d1", "p9-d2"]}]
    labelled = {"page": 9, "title_ids": ["p9-t1"], "blocks": blocks}
    assert lb.diagrams_in_one_frame(page, labelled) == 2
    (d,) = [b for b in labelled["blocks"] if b["type"] == "diagram"]
    assert d["title_ids"] == [] and d["nodes"] == [["p9-t4"], ["p9-t2"], ["p9-t3"]] and "p9-d2" in d["ids"]
    assert labelled["blocks"][-1]["ids"] == ["p9-d1"]


def test_photos_laid_edge_to_edge_in_a_grid_with_their_headings_are_one_figure():
    t = lambda k, text, box: {"id": f"p24-t{k}", "text": text, "bbox": box, "size": 8,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#ffffff", "font": "F"}
    im = lambda k, box: {"id": f"p24-i{k}", "bbox": box, "xref": k, "pixels": [9, 9], "format": "png", "name": f"{k}.png"}  # noqa: E731
    page = {"page": 24, "width": 595, "height": 842,
            "text": [t(1, "Programme", [44, 130, 270, 150]), t(2, "Natural Resources", [104, 210, 266, 223]),
                     t(3, "Human Capital", [311, 210, 414, 223]), t(4, "Water", [100, 335, 180, 346]),
                     t(5, "Skilling", [350, 342, 375, 354])],
            "images": [im(1, [75, 230, 300, 380]), im(2, [290, 230, 550, 380]), im(3, [75, 370, 300, 520]), im(4, [290, 370, 550, 520])],
            "drawings": [{"id": "p24-d1", "bbox": [75, 203, 303, 520], "fill": "#b9d5b2", "stroke": None, "paths": 1},
                         {"id": "p24-d2", "bbox": [303, 203, 551, 520], "fill": "#edd987", "stroke": None, "paths": 1}]}
    blocks = [{"type": "heading", "ids": ["p24-t1"]}, {"type": "heading", "level": 3, "ids": ["p24-t2"]},
              {"type": "image", "ids": ["p24-i1"], "caption_ids": ["p24-t4"]}, {"type": "image", "ids": ["p24-i3"]},
              {"type": "heading", "level": 3, "ids": ["p24-t3"]},
              {"type": "image", "ids": ["p24-i2"], "caption_ids": ["p24-t5"]}, {"type": "image", "ids": ["p24-i4"]},
              {"type": "decoration", "ids": ["p24-d1", "p24-d2"]}]
    labelled = {"page": 24, "title_ids": [], "blocks": blocks}
    assert lb.mosaic_to_one(page, labelled) == 6
    assert [b["type"] for b in labelled["blocks"]] == ["heading", "diagram"]
    grid = labelled["blocks"][1]
    assert grid["nodes"][0] == ["p24-t2"] and grid["nodes"][1] == ["p24-i1", "p24-t4"]
    assert sorted(grid["ids"]) == ["p24-d1", "p24-d2"]


def test_charts_holding_only_their_titles_take_the_picture_under_them_and_its_labels():
    t = lambda k, text, box: {"id": f"p8-t{k}", "text": text, "bbox": box, "size": 9,  # noqa: E731
                              "bold": False, "italic": False, "colour": "#000000", "font": "F"}
    im = lambda k, box: {"id": f"p8-i{k}", "bbox": box, "xref": k, "pixels": [9, 9], "format": "png", "name": f"{k}.png"}  # noqa: E731
    page = {"page": 8, "width": 960, "height": 540, "drawings": [{"id": "p8-d1", "bbox": [53, 136, 206, 214], "fill": "#222a35", "stroke": None, "paths": 4}],
            "text": [t(1, "Snacks", [28, 126, 67, 140]), t(2, "Spices", [268, 128, 304, 142]),
                     t(3, "2020", [36, 275, 59, 286]), t(4, "2025", [91, 275, 113, 286]), t(5, "32000", [43, 221, 70, 231]),
                     t(6, "56000", [99, 198, 126, 209]), t(7, "2020", [280, 277, 302, 288]), t(8, "2025", [330, 277, 352, 288]),
                     t(9, "22000", [288, 233, 311, 242]), t(10, "39000", [338, 212, 361, 221])],
            "images": [im(2, [18, 129, 267, 290]), im(4, [264, 134, 491, 292])]}
    blocks = [{"type": "label", "ids": [f"p8-t{k}" for k in range(3, 11)]},
              {"type": "image", "image_kind": "other_image", "ids": ["p8-i2", "p8-i4"]},
              {"type": "decoration", "ids": ["p8-d1"]},
              {"type": "chart", "chart_kind": "bar_vertical", "title_ids": [], "ids": ["p8-t1"], "points": []},
              {"type": "chart", "chart_kind": "bar_vertical", "title_ids": ["p8-t2"], "ids": [], "points": []}]
    labelled = {"page": 8, "title_ids": [], "blocks": blocks}
    assert lb.charts_take_their_pictures(page, labelled) == 2
    snacks, spices = [b for b in labelled["blocks"] if b["type"] == "chart"]
    assert snacks["ids"][:2] == ["p8-t1", "p8-i2"] and "p8-d1" in snacks["ids"] and "p8-t5" in snacks["ids"]
    assert [(p["label"], p["value"], p["value_id"]) for p in snacks["points"]] == [("2020", "32000", "p8-t5"), ("2025", "56000", "p8-t6")]
    assert [(p["label"], p["value"]) for p in spices["points"]] == [("2020", "22000"), ("2025", "39000")]
    assert not any(b["type"] in ("label", "image") for b in labelled["blocks"])


def test_a_picture_marked_hidden_that_the_page_shows_is_shown_again():
    from app.v2 import pieces as pc
    doc = pymupdf.open()
    pg = doc.new_page(width=400, height=300)
    pg.insert_image(pymupdf.Rect(50, 50, 130, 90), stream=_logo_png())
    pdf = doc.tobytes()
    page = pc.pieces(pdf)[0]
    (im,) = page["images"]
    im["hidden"] = True                           # (as if an overlay painted over it were taken for opaque)
    lb.copies_shown(pymupdf.open(stream=pdf, filetype="pdf"), page)
    assert im.get("shown_hidden")
    labelled = {"page": 1, "title_ids": [], "blocks": [{"type": "decoration", "ids": [im["id"]]}], "meta": {}}
    lb.finish(labelled, page)
    assert not im.get("hidden") and labelled["meta"]["hidden_pictures_shown"] == 1
def test_the_tie_break_request_lists_pieces_at_one_place_in_id_order():
    # two pictures stacked at the same place, in a figure in one reading and in none in the other:
    # the request lists them in one order on every run (by place, then id), never a set's order
    im = lambda k: {"id": f"p2-i{k}", "bbox": [100, 100, 200, 200], "xref": k, "pixels": [9, 9], "format": "png",  # noqa: E731
                    "name": f"{k}.png"}
    page = {"page": 2, "width": 600, "height": 800, "text": [], "drawings": [], "images": [im(12), im(3)]}
    a = {"page_title": "", "blocks": [{"type": "decoration", "ids": ["p2-i12", "p2-i3"]}]}
    b = {"page_title": "", "blocks": [{"type": "diagram", "diagram_kind": "other_diagram", "ids": ["p2-i12", "p2-i3"],
                                       "nodes": [], "title_ids": []}]}
    text = lb.tie_text(page, [a, b])
    line = next(r for r in text.splitlines() if "in no figure here" in r)
    assert line.index("p2-i12") < line.index("p2-i3")


# ---- fix round l3: post-steps on the page's own geometry and styles, and the panels repair call

def _T(n: int, k, text: str, box, size: float = 10, bold: bool = False, colour: str = "#000000") -> dict:
    return {"id": f"p{n}-t{k}", "text": text, "bbox": box, "size": size, "bold": bold, "italic": False,
            "colour": colour, "font": "F"}


def _I(n: int, k, box, **kw) -> dict:
    return {"id": f"p{n}-i{k}", "bbox": box, "xref": 100 + k, "pixels": [9, 9], "format": "png", "name": f"{k}.png", **kw}


def test_a_card_heading_keeps_its_own_lines_and_its_label_and_description_are_blocks_of_their_own():
    page = {"page": 23, "width": 1190, "height": 842, "images": [], "drawings": [],
            "text": [_T(23, 1, "Strategic Risk", [40, 76, 238, 94], 16, True),
                     _T(23, 59, "Diversified", [109, 431, 174, 447], 14, True, "#9c416f"),
                     _T(23, 60, "Business Portfolio", [109, 447, 220, 463], 14, True, "#9c416f"),
                     _T(23, 73, "10", [300, 431, 316, 450], 16, True, "#ffffff"),
                     _T(23, 61, "Risk Description", [109, 471, 168, 480], 8, True, "#45559c"),
                     _T(23, 62, "Increasing complexity of operations", [109, 481, 232, 489], 7.5),
                     _T(23, 63, "in a diversified portfolio.", [109, 490, 232, 499], 7.5)]}
    h = {"type": "heading", "level": 2, "ids": ["p23-t61", "p23-t62", "p23-t63", "p23-t59", "p23-t60", "p23-t73"]}
    labelled = {"page": 23, "title_ids": ["p23-t1"], "blocks": [{"type": "heading", "level": 1, "ids": ["p23-t1"]}, h]}
    assert lb.headings_by_style(page, labelled) == 3
    assert [(b["type"], b["ids"]) for b in labelled["blocks"][1:]] == [
        ("heading", ["p23-t59", "p23-t60"]), ("label", ["p23-t73"]), ("label", ["p23-t61"]),
        ("paragraph", ["p23-t62", "p23-t63"])]


def test_a_two_colour_heading_and_its_footnote_mark_stay_one_heading():
    page = {"page": 8, "width": 960, "height": 540, "images": [], "drawings": [],
            "text": [_T(8, 1, "Market Expansion", [12, 21, 341, 40], 19, True, "#ffffff"),
                     _T(8, 2, "Amongst the highest", [12, 44, 349, 63], 19, True, "#ffff00"),
                     _T(8, 3, "3", [350, 44, 356, 52], 9, True, "#ffff00")]}
    labelled = {"page": 8, "title_ids": [], "blocks": [{"type": "heading", "level": 2, "ids": ["p8-t1", "p8-t2", "p8-t3"]}]}
    assert lb.headings_by_style(page, labelled) == 0
    assert labelled["blocks"][0]["ids"] == ["p8-t1", "p8-t2", "p8-t3"]


def test_a_paragraph_of_marked_lines_is_a_list():
    page = {"page": 16, "width": 960, "height": 540, "images": [], "drawings": [],
            "text": [_T(16, 23, "▪ Dairy, Snacks (20%+ growth)", [44, 104, 716, 123]),
                     _T(16, 24, "▪ Atta performance reflects impact", [44, 133, 778, 151]),
                     _T(16, 25, "of transient factors", [58, 143, 400, 160]),
                     _T(16, 26, "▪ Notebooks business rebound", [44, 162, 371, 180])]}
    labelled = {"page": 16, "title_ids": [], "blocks": [{"type": "paragraph", "ids": ["p16-t23", "p16-t24", "p16-t25", "p16-t26"]}]}
    assert lb.marked_lines_to_list(page, labelled) == 1
    b = labelled["blocks"][0]
    assert b["type"] == "list" and [it["ids"] for it in b["items"]] == [["p16-t23"], ["p16-t24", "p16-t25"], ["p16-t26"]]
    plain = {"page": 16, "title_ids": [], "blocks": [{"type": "paragraph", "ids": ["p16-t25", "p16-t23"]}]}
    assert lb.marked_lines_to_list(page, plain) == 0


def test_a_tagline_on_the_title_row_reads_right_after_the_title():
    page = {"page": 16, "width": 960, "height": 540, "images": [], "drawings": [],
            "text": [_T(16, 19, "FMCG Others", [29, 24, 160, 48], 24, True), _T(16, 27, "Robust growth", [681, 14, 856, 32], 18, True),
                     _T(16, 28, "+16%", [704, 36, 833, 54], 18, True), _T(16, 23, "Some text", [44, 104, 716, 123])]}
    tag = {"type": "heading", "level": 2, "ids": ["p16-t27", "p16-t28"]}
    labelled = {"page": 16, "title_ids": ["p16-t19"], "blocks": [{"type": "heading", "level": 1, "ids": ["p16-t19"]},
                                                                 {"type": "paragraph", "ids": ["p16-t23"]}, tag]}
    assert lb.tagline_after_title(page, labelled) == 1
    assert labelled["blocks"][1] is tag
    assert lb.tagline_after_title(page, labelled) == 0


def test_a_sentence_cut_at_a_column_foot_carries_on_at_the_next_column_head():
    page = {"page": 9, "width": 1190, "height": 842, "images": [], "drawings": [],
            "text": [_T(9, 26, "• Build robust business models", [51, 673, 206, 683]),
                     _T(9, 30, "leveraging enterprise strengths", [63, 721, 200, 731]),
                     _T(9, 91, "and megatrends of Digital", [232, 157, 346, 167]),
                     _T(9, 92, "to address opportunities.", [232, 169, 374, 179]),
                     _T(9, 96, "−Horizon 1: Extend and Defend", [232, 223, 367, 233])]}
    a = {"type": "list", "ordered": False, "start": 1, "items": [{"ids": ["p9-t26", "p9-t30"], "level": 1}]}
    b = {"type": "list", "ordered": False, "start": 1, "items": [{"ids": ["p9-t91", "p9-t92"], "level": 1},
                                                                  {"ids": ["p9-t96"], "level": 1}]}
    labelled = {"page": 9, "title_ids": [], "blocks": [a, b]}
    assert lb.carried_over_columns(page, labelled) == 1
    assert a["items"][-1]["ids"] == ["p9-t26", "p9-t30", "p9-t91", "p9-t92"]
    assert [it["ids"] for it in b["items"]] == [["p9-t96"]]


def test_one_caption_under_two_picture_blocks_reads_after_both():
    page = {"page": 9, "width": 595, "height": 842, "drawings": [],
            "text": [_T(9, 2, "Solving the time crunch", [101, 355, 479, 369])],
            "images": [_I(9, 1, [47, 157, 355, 345]), _I(9, 18, [361, 245, 595, 345])]}
    a = {"type": "image", "image_kind": "product_photo", "ids": ["p9-i1"], "caption_ids": ["p9-t2"]}
    b = {"type": "image", "image_kind": "product_photo", "ids": ["p9-i18"], "caption_ids": []}
    labelled = {"page": 9, "title_ids": [], "blocks": [a, b]}
    assert lb.caption_under_two(page, labelled) == 1
    assert labelled["blocks"] == [{**a, "ids": ["p9-i1", "p9-i18"]}]


def test_a_picture_block_in_two_tiers_is_cut_at_the_caption_between_them():
    page = {"page": 9, "width": 595, "height": 842, "drawings": [],
            "text": [_T(9, 5, "Allowing consumers to create their own atta", [81, 511, 506, 524]),
                     _T(9, 6, "of staples for local tastes", [204, 520, 383, 533]),
                     _T(9, 4, "Developing spice mixes", [187, 607, 400, 621])],
            "images": [_I(9, 12, [92, 416, 338, 509]), _I(9, 14, [259, 432, 595, 513]), _I(9, 17, [45, 544, 555, 604])]}
    b = {"type": "image", "image_kind": "product_photo", "ids": ["p9-i12", "p9-i14", "p9-i17"], "caption_ids": ["p9-t5", "p9-t6"]}
    labelled = {"page": 9, "title_ids": [], "blocks": [b, {"type": "paragraph", "ids": ["p9-t4"]}]}
    assert lb.pictures_cut_at_captions(page, labelled) == 1
    assert [(x["ids"], x["caption_ids"]) for x in labelled["blocks"]] == [
        (["p9-i12", "p9-i14"], ["p9-t5", "p9-t6"]), (["p9-i17"], ["p9-t4"])]


def test_a_photo_grid_read_out_of_its_columns_and_rows_is_read_by_its_columns():
    # three columns of captioned photos; the labels read the third column's middle photo first
    page = {"page": 9, "width": 960, "height": 540, "drawings": [], "text": [],
            "images": [_I(9, 6, [12, 0, 309, 232]), _I(9, 3, [13, 236, 309, 366]), _I(9, 8, [12, 371, 309, 515]),
                       _I(9, 10, [313, 77, 630, 366]), _I(9, 9, [312, 371, 630, 515]),
                       _I(9, 11, [633, 77, 949, 222]), _I(9, 12, [634, 226, 950, 366]), _I(9, 4, [634, 371, 950, 515])]}
    order = [6, 3, 8, 10, 12, 11, 9, 4]
    labelled = {"page": 9, "title_ids": [], "blocks": [{"type": "image", "image_kind": "photo", "ids": [f"p9-i{n}"], "caption_ids": []}
                                                       for n in order]}
    assert lb.pictures_in_page_order(page, labelled) > 0
    assert [b["ids"][0] for b in labelled["blocks"]] == [f"p9-i{n}" for n in (6, 3, 8, 10, 9, 11, 12, 4)]
    again = [b["ids"][0] for b in labelled["blocks"]]
    assert lb.pictures_in_page_order(page, labelled) == 0 and [b["ids"][0] for b in labelled["blocks"]] == again


def test_charts_framed_together_are_put_in_rows_by_their_own_lines():
    # a 2 x 2 grid of charts; one chart holds a frame round all four, another the page's backdrop
    page = {"page": 7, "width": 960, "height": 540, "images": [],
            "text": [_T(7, 40, "Room Inventory", [200, 80, 300, 95]), _T(7, 38, "FY03", [228, 267, 246, 276]),
                     _T(7, 21, "Revenue", [600, 80, 700, 95]), _T(7, 17, "FY03", [523, 268, 545, 279]),
                     _T(7, 11, "EBITDA", [200, 300, 300, 315]), _T(7, 7, "FY03", [183, 490, 205, 501]),
                     _T(7, 31, "EBIT", [600, 300, 700, 315]), _T(7, 27, "FY03", [522, 491, 544, 502])],
            "drawings": [{"id": "p7-d5", "bbox": [145, 72, 811, 509], "fill": None, "stroke": "#000000", "paths": 1},
                         {"id": "p7-d3", "bbox": [0, 125, 960, 540], "fill": "#1f4e79", "stroke": None, "paths": 1},
                         {"id": "p7-d6", "bbox": [485, 73, 811, 285], "fill": "#ffffff", "stroke": None, "paths": 1},
                         {"id": "p7-d13", "bbox": [520, 330, 700, 480], "fill": "#002060", "stroke": None, "paths": 1}]}
    c = lambda t, ids: {"type": "chart", "chart_kind": "bar_vertical", "title_ids": [t], "ids": ids, "points": []}  # noqa: E731
    room, ebitda = c("p7-t40", ["p7-t38", "p7-d5"]), c("p7-t11", ["p7-t7", "p7-d3"])
    ebit, rev = c("p7-t31", ["p7-t27", "p7-d13"]), c("p7-t21", ["p7-t17", "p7-d6"])
    labelled = {"page": 7, "title_ids": [], "blocks": [room, ebitda, ebit, rev]}
    assert lb.charts_in_rows(page, labelled) > 0
    assert labelled["blocks"] == [room, rev, ebitda, ebit]


def test_a_charts_pictures_under_another_figures_title_go_to_that_figure():
    page = {"page": 16, "width": 960, "height": 540,
            "text": [_T(16, 20, "Revenue", [268, 271, 326, 287]), _T(16, 2, "Q1", [127, 472, 143, 486]),
                     _T(16, 22, "Digital-First Portfolio", [547, 275, 849, 291])],
            "images": [_I(16, 3, [532, 264, 863, 306]), _I(16, 6, [570, 309, 677, 379]), _I(16, 7, [709, 318, 835, 374]),
                       _I(16, 5, [572, 394, 680, 490]), _I(16, 4, [697, 378, 847, 500])],
            "drawings": [{"id": "p16-d4", "bbox": [100, 290, 494, 508], "fill": "#ffffff", "stroke": None, "paths": 1},
                         {"id": "p16-d9", "bbox": [89, 277, 875, 512], "fill": None, "stroke": "#000000", "paths": 1}]}
    chart = {"type": "chart", "chart_kind": "bar_vertical", "title_ids": ["p16-t20"], "points": [],
             "ids": ["p16-d4", "p16-d9", "p16-t2", "p16-i3", "p16-i6", "p16-i7", "p16-i5"]}
    diagram = {"type": "diagram", "diagram_kind": "other_diagram", "title_ids": ["p16-t22"], "nodes": [[], [], [], []], "ids": []}
    logo = {"type": "image", "image_kind": "logo", "ids": ["p16-i4"], "caption_ids": []}
    labelled = {"page": 16, "title_ids": [], "blocks": [chart, diagram, logo]}
    assert lb.pictures_to_their_figures(page, labelled) == 5
    assert chart["ids"] == ["p16-d4", "p16-d9", "p16-t2"]
    assert diagram["ids"] == ["p16-i3"] and diagram["nodes"] == [["p16-i6"], ["p16-i7"], ["p16-i5"], ["p16-i4"]]
    assert labelled["blocks"] == [chart, diagram]


def test_a_running_header_read_as_a_heading_on_a_few_pages_is_a_running_header_on_all():
    pieces, pages = [], []
    for n in range(1, 7):
        text = [_T(n, 1, "Chapter: Building the Future", [40, 62, 390, 82], 12), _T(n, 2, f"Topic {n}", [40, 90, 300, 110], 20, True)]
        pieces.append({"page": n, "width": 595, "height": 842, "text": text, "images": [], "drawings": []})
        head = {"type": "heading" if n in (2, 5) else "header_footer", "ids": [f"p{n}-t1"]}
        if n in (2, 5):
            head["level"] = 2
        pages.append({"page": n, "page_title": f"Topic {n}", "title_ids": [f"p{n}-t2"], "meta": {},
                      "blocks": [head, {"type": "heading", "level": 1, "ids": [f"p{n}-t2"]}]})
    assert lb.running_headers_everywhere(pages, pieces) == 2
    for lp in pages:
        assert [b["type"] for b in lp["blocks"]] in (["header_footer", "heading"], ["heading", "header_footer"])
        assert next(b for b in lp["blocks"] if b["type"] == "header_footer")["ids"] == [f"p{lp['page']}-t1"]


def test_text_scattered_over_panels_goes_to_one_repair_call_and_comes_back_by_panel():
    page = {"page": 26, "width": 1190, "height": 842,
            "text": [_T(26, 1, "Ambitions", [40, 76, 239, 94], 16, True),
                     _T(26, 21, "Agriculture", [656, 148, 738, 166], 14, True), _T(26, 8, "Promote climate smart practices", [1001, 148, 1092, 158]),
                     _T(26, 9, "across agriculture", [1001, 160, 1084, 170]), _T(26, 42, "by 2030", [1001, 373, 1115, 383]),
                     _T(26, 26, "provided by nature", [1000, 571, 1127, 581]),
                     _T(26, 11, "4 million", [1052, 229, 1110, 246]), _T(26, 39, "Livelihoods", [657, 361, 739, 379], 14, True),
                     _T(26, 41, "Supporting livelihoods for many", [1001, 361, 1138, 371]), _T(26, 44, "10 million", [1052, 440, 1116, 457]),
                     _T(26, 23, "Biodiversity", [657, 559, 741, 577], 14, True), _T(26, 25, "Revive ecosystem services", [1000, 559, 1117, 569]),
                     _T(26, 31, "1 million", [1051, 644, 1104, 661])],
            "images": [_I(26, 3, [645, 140, 986, 335], hidden=True), _I(26, 4, [637, 131, 994, 337], plain=True),
                       _I(26, 7, [646, 350, 986, 538]), _I(26, 5, [645, 551, 985, 747])],
            "drawings": [{"id": f"p26-d{n}", "bbox": b, "fill": "#9c416f", "stroke": None, "paths": 1}
                         for n, b in ((1, [990, 140, 1150, 335]), (2, [990, 350, 1150, 538]), (3, [990, 551, 1150, 747]))]}
    para = {"type": "paragraph", "ids": ["p26-t8", "p26-t9", "p26-t11", "p26-t41", "p26-t42", "p26-t44", "p26-t25", "p26-t26", "p26-t31"]}
    heads = {"type": "heading", "ids": ["p26-t21", "p26-t39", "p26-t23"]}
    labelled = {"page": 26, "title_ids": ["p26-t1"], "blocks": [
        {"type": "heading", "level": 1, "ids": ["p26-t1"]}, heads, {"type": "image", "image_kind": "photo", "ids": ["p26-i7"], "caption_ids": []},
        para, {"type": "image", "image_kind": "photo", "ids": ["p26-i5"], "caption_ids": []},
        {"type": "decoration", "ids": ["p26-i3", "p26-i4", "p26-d1", "p26-d2", "p26-d3"]}]}
    spread = lb.scattered(page, labelled)
    assert spread == [1, 3]
    text, lines, pics = lb.panels_job(page, labelled, spread)
    assert set(lines) == set(heads["ids"]) | set(para["ids"]) and pics == ["p26-i3", "p26-i7", "p26-i5"]
    assert "p26-i4" not in text and "p26-t1 " not in text
    answer = {"blocks": [
        {"type": "heading", "level": 2, "ids": ["p26-t21"]}, {"type": "image", "image_kind": "photo", "ids": ["p26-i3"], "caption_ids": []},
        {"type": "paragraph", "ids": ["p26-t8", "p26-t9"]}, {"type": "kpi_tiles", "tiles": [{"value_ids": ["p26-t11"], "label_ids": []}]},
        {"type": "heading", "level": 2, "ids": ["p26-t39", "p26-t39"]}, {"type": "image", "image_kind": "photo", "ids": ["p26-i7"], "caption_ids": []},
        {"type": "paragraph", "ids": ["p26-t41", "p26-t42", "p26-x99"]}, {"type": "kpi_tiles", "tiles": [{"value_ids": ["p26-t44"], "label_ids": []}]},
        {"type": "heading", "level": 2, "ids": ["p26-t23"]}, {"type": "image", "image_kind": "photo", "ids": ["p26-i5"], "caption_ids": []},
        {"type": "paragraph", "ids": ["p26-t25", "p26-t26"]}]}             # (p26-t31 left out)
    got = lb.apply_panels(page, labelled, answer, spread, lines, pics)
    assert got["applied"] and got["left_out"] == 1 and got["hidden_shown"] == 1
    assert [b["type"] for b in labelled["blocks"]] == ["heading", "heading", "image", "paragraph", "kpi_tiles", "heading", "image",
                                                       "paragraph", "kpi_tiles", "heading", "image", "paragraph", "decoration"]
    assert labelled["blocks"][11]["ids"] == ["p26-t25", "p26-t26", "p26-t31"]
    assert labelled["blocks"][-1]["ids"] == ["p26-i4", "p26-d1", "p26-d2", "p26-d3"]
    assert lb.coverage(lb.all_ids(page), labelled["blocks"])["missing"] == []
    assert lb.apply_panels(page, {"page": 26, "title_ids": [], "blocks": [dict(heads)]}, {"blocks": []}, [0], lines, pics)["applied"] is False


def test_running_lines_and_page_numbers_on_facing_pages_are_running_lines_on_all():
    # facing pages set the running header and the page number on the outer side (left on odd pages,
    # right on even ones): each place holds half the pages, one place and its mirror hold them all.
    # Two pages read the header's line and the page number as paragraphs: they are running lines too;
    # a bare number printed the same on every page (no page number: it doesn't count with the pages)
    # stays where it was read
    roman = ["XXV", "XXVI", "XXVII", "XXVIII", "XXIX", "XXX", "XXXI", "XXXII"]
    pieces, pages = [], []
    for n in range(1, 9):
        left = n % 2 == 1
        hx = [50, 173] if left else [422, 545]
        px = [53, 78] if left else [517, 543]
        text = [_T(n, 1, "REPORT AND ACCOUNTS 2026", [hx[0], 41, hx[1], 53], 9), _T(n, 2, f"Topic {n}", [50, 90, 300, 110], 14, True),
                _T(n, 3, "Body text of the page.", [50, 130, 500, 142], 10), _T(n, 4, roman[n - 1], [px[0], 802, px[1], 815], 10),
                _T(n, 5, "100", [280, 700, 300, 712], 10)]
        pieces.append({"page": n, "width": 595, "height": 842, "text": text, "images": [], "drawings": []})
        odd = n in (4, 6)
        blocks = [{"type": "paragraph" if odd else "header_footer", "ids": [f"p{n}-t1"]},
                  {"type": "heading", "level": 1, "ids": [f"p{n}-t2"]}, {"type": "paragraph", "ids": [f"p{n}-t3"]},
                  {"type": "label", "ids": [f"p{n}-t5"]}, {"type": "paragraph" if odd else "header_footer", "ids": [f"p{n}-t4"]}]
        pages.append({"page": n, "page_title": f"Topic {n}", "title_ids": [f"p{n}-t2"], "meta": {}, "blocks": blocks})
    assert lb.running_headers_everywhere(pages, pieces) == 4
    for lp in pages:
        n = lp["page"]
        hf = [i for b in lp["blocks"] if b["type"] == "header_footer" for i in b["ids"]]
        assert sorted(hf) == [f"p{n}-t1", f"p{n}-t4"]
        assert any(b["type"] == "label" and b["ids"] == [f"p{n}-t5"] for b in lp["blocks"])
    assert [lb._page_number(x) for x in ("XLVIII", "- 12 -", "iv", "41.3%", "MIX", "")] == [48, 12, 4, None, 1009, None]


def test_a_running_line_set_sideways_at_the_page_edge_is_furniture_wherever_it_was_read():
    pieces, pages = [], []
    for n in range(1, 6):
        side = {**_T(n, 1, f"REPORT AND ACCOUNTS 2026 {130 + n}", [570, 300, 582, 540], 8), "turned": True, "dir": [0, -1]}
        text = [side, _T(n, 2, f"Note {n}", [40, 90, 300, 110], 14, True), _T(n, 3, "12.5", [400, 200, 430, 210], 8)]
        pieces.append({"page": n, "width": 595, "height": 842, "text": text, "images": [], "drawings": []})
        blocks = [{"type": "heading", "level": 1, "ids": [f"p{n}-t2"]},
                  {"type": "table", "title_ids": [], "ids": [], "header_rows": [], "rows": [[[f"p{n}-t3"], [f"p{n}-t1"]]]}
                  if n % 2 else {"type": "table", "title_ids": [], "ids": [], "header_rows": [], "rows": [[[f"p{n}-t3"]]]}]
        if not n % 2:
            blocks.append({"type": "paragraph", "ids": [f"p{n}-t1"]})
        pages.append({"page": n, "page_title": f"Note {n}", "title_ids": [f"p{n}-t2"], "meta": {}, "blocks": blocks})
    assert lb.running_headers_everywhere(pages, pieces) == 5
    for lp in pages:
        assert next(b for b in lp["blocks"] if b["type"] == "header_footer")["ids"] == [f"p{lp['page']}-t1"]
        assert lp["blocks"][1]["rows"] == [[[f"p{lp['page']}-t3"], []]] or lp["blocks"][1]["rows"] == [[[f"p{lp['page']}-t3"]]]


def test_a_line_over_the_title_in_its_style_is_a_heading_of_its_own():
    page = {"page": 1, "width": 595, "height": 842, "images": [], "drawings": [],
            "text": [_T(1, 4, "Media Statement", [263, 87, 339, 97], 10.56, True), _T(1, 5, "November 2, 2026", [261, 103, 341, 114], 10.56, True),
                     _T(1, 6, "Financial Results for the Quarter", [168, 119, 435, 131], 10.56, True),
                     _T(1, 8, "Robust growth across segments", [64, 378, 337, 391], 10.56, False)]}
    labelled = {"page": 1, "title_ids": ["p1-t6"], "blocks": [{"type": "heading", "level": 1, "ids": ["p1-t6"]},
                                                              {"type": "paragraph", "ids": ["p1-t4", "p1-t5"]},
                                                              {"type": "paragraph", "ids": ["p1-t8"]}]}
    assert lb.kicker_over_title(page, labelled) == 1
    assert [(b["type"], b["ids"]) for b in labelled["blocks"]] == [("heading", ["p1-t6"]), ("heading", ["p1-t4"]),
                                                                   ("paragraph", ["p1-t5"]), ("paragraph", ["p1-t8"])]


def test_captions_of_a_row_of_awards_never_join_the_row_into_one_picture():
    # three award pictures in a row; the labels gave the first block all three captions
    page = {"page": 13, "width": 960, "height": 540, "drawings": [],
            "text": [_T(13, 5, "World Business Award", [64, 269, 289, 283]), _T(13, 1, "UNDP-ICC Award", [385, 280, 542, 294]),
                     _T(13, 4, "Leadership Award, Zurich", [648, 279, 877, 293])],
            "images": [_I(13, 24, [150, 116, 202, 259]), _I(13, 5, [379, 136, 547, 248]), _I(13, 17, [718, 133, 812, 254])]}
    blocks = [{"type": "image", "image_kind": "photo", "ids": ["p13-i24"], "caption_ids": ["p13-t4", "p13-t5", "p13-t1"]},
              {"type": "image", "image_kind": "photo", "ids": ["p13-i5"], "caption_ids": []},
              {"type": "image", "image_kind": "photo", "ids": ["p13-i17"], "caption_ids": []}]
    labelled = {"page": 13, "title_ids": [], "blocks": blocks}
    assert lb.caption_under_two(page, labelled) == 0
    assert lb.pictures_in_page_order(page, labelled) == 0


def test_a_row_holding_only_a_wrapped_label_goes_to_the_rows_call_and_joins_the_row_above():
    page = {"page": 1, "width": 595, "height": 842, "images": [], "drawings": [],
            "text": [_T(1, 1, "PAID UP EQUITY SHARE CAPITAL (Ordinary Shares of 1/-", [34, 583, 220, 591], 7),
                     _T(1, 2, "1253.05", [269, 588, 294, 595], 7), _T(1, 3, "each)", [34, 591, 51, 599], 7),
                     _T(1, 4, "EXPENSES", [34, 612, 70, 619], 7),
                     _T(1, 5, "a) Cost of materials consumed", [39, 620, 136, 627], 7), _T(1, 6, "7481.97", [269, 620, 294, 627], 7)]}
    table = {"type": "table", "title_ids": [], "ids": [], "header_rows": [],
             "rows": [[["p1-t1"], ["p1-t2"]], [["p1-t3"], []], [["p1-t4"], []], [["p1-t5"], ["p1-t6"]]]}
    labelled = {"page": 1, "title_ids": [], "blocks": [table]}
    flagged = lb.label_only_rows(page, labelled)
    assert flagged == [(0, 1)]                      # ("EXPENSES" stands apart from the row above it)
    text = lb.rows_job(page, labelled, flagged)
    assert "0 | above:" in text and "each)" in text
    assert lb.apply_rows(labelled, {"rows": [{"n": 0, "continues": True}]}, flagged) == 1
    assert table["rows"] == [[["p1-t1", "p1-t3"], ["p1-t2"]], [["p1-t4"], []], [["p1-t5"], ["p1-t6"]]]
    assert lb.apply_rows(labelled, None, flagged) == 0


def test_a_maps_legend_lying_on_the_map_stays_with_the_map():
    page = {"page": 5, "width": 960, "height": 540, "drawings": [],
            "text": [_T(5, 1, "Brent Crude", [20, 90, 200, 100]), _T(5, 2, "Rainfall deficit", [650, 110, 900, 122]),
                     _T(5, 3, "Global Uncertainty", [20, 310, 200, 320]), _T(5, 4, "Crude Palm Oil", [320, 310, 500, 320])],
            "images": [_I(5, 6, [19, 103, 303, 274]), _I(5, 2, [621, 131, 932, 462]), _I(5, 7, [758, 376, 935, 478]),
                       _I(5, 3, [15, 327, 298, 498]), _I(5, 4, [316, 327, 600, 497])]}
    c = lambda t, ids, kind="line": {"type": "chart", "chart_kind": kind, "title_ids": [t], "ids": ids, "points": []}  # noqa: E731
    brent, rain = c("p5-t1", ["p5-i6"]), c("p5-t2", ["p5-i2", "p5-i7"], "map")
    glob, palm = c("p5-t3", ["p5-i3"]), c("p5-t4", ["p5-i4"])
    labelled = {"page": 5, "title_ids": [], "blocks": [brent, rain, glob, palm]}
    assert lb.pictures_to_their_figures(page, labelled) == 0
    assert rain["ids"] == ["p5-i2", "p5-i7"]


def test_no_module_constant_or_step_is_defined_twice():
    # (a second "X = ..." further down silently changes every step that read the first one)
    import ast
    import inspect
    from app.v2 import assemble, tables, verify
    for mod in (lb, tables, assemble, verify):
        names = []
        for node in ast.parse(inspect.getsource(mod)).body:
            if isinstance(node, ast.Assign):
                names += [t.id for t in node.targets if isinstance(t, ast.Name) and t.id.isupper()]
            elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                names.append(node.name)
        assert not {n for n in names if names.count(n) > 1}, mod.__name__
    assert lb.PANEL_SHARE == 0.6 and lb.SCATTER_SHARE == 0.8


def test_pictures_cut_at_their_captions_keep_each_captions_lines_in_order():
    # a logo, a six-line caption set tight under it (each box starting 2 pt above the last one's
    # foot), the products under the caption: the caption keeps its lines' order
    page = {"page": 12, "width": 595, "height": 842, "drawings": [],
            "text": [_T(12, 7, "The range comprises certified organic", [46, 230, 199, 243]),
                     _T(12, 8, "products grown without synthetic", [46, 241, 180, 254]),
                     _T(12, 9, "pesticides or chemicals, while promoting", [46, 252, 210, 265]),
                     _T(12, 10, "sustainable farming and offering a", [46, 263, 186, 276])],
            "images": [_I(12, 1, [78, 183, 122, 228]), _I(12, 2, [110, 300, 400, 360])]}
    caps = ["p12-t7", "p12-t8", "p12-t9", "p12-t10"]
    labelled = {"page": 12, "title_ids": [], "blocks": [
        {"type": "image", "image_kind": "other_image", "ids": ["p12-i1", "p12-i2"], "caption_ids": caps}]}
    assert lb.pictures_cut_at_captions(page, labelled) == 1
    assert labelled["blocks"][0]["caption_ids"] == caps and labelled["blocks"][1]["ids"] == ["p12-i2"]


def test_a_column_headed_on_the_row_above_carries_on_down_beside_the_next_rows_last_panel():
    # a group page: Foods | Education | Paperboards headed on one row, Personal Care | Safety
    # Matches on the next; Paperboards' four photos (two rows of two) run down beside Safety
    # Matches, whose own pack stands under it. The lower two photos are Paperboards'.
    page = {"page": 3, "width": 960, "height": 540, "drawings": [],
            "text": [_T(3, 1, "Foods", [100, 103, 265, 119]), _T(3, 2, "Education", [431, 105, 584, 121]),
                     _T(3, 3, "Paperboards", [672, 83, 887, 118]), _T(3, 4, "Personal Care", [137, 239, 228, 255]),
                     _T(3, 5, "Safety Matches", [402, 236, 613, 252])],
            "images": [_I(3, 1, [17, 125, 380, 181]), _I(3, 2, [401, 133, 516, 219]), _I(3, 3, [518, 133, 621, 218]),
                       _I(3, 4, [648, 132, 782, 233]), _I(3, 5, [786, 133, 909, 233]), _I(3, 6, [785, 237, 908, 337]),
                       _I(3, 7, [649, 237, 781, 338]), _I(3, 8, [434, 251, 586, 338]), _I(3, 9, [25, 270, 365, 333])]}
    h = lambda k: {"type": "heading", "level": 3, "ids": [f"p3-t{k}"]}             # noqa: E731
    im = lambda *ks: {"type": "image", "image_kind": "photo", "ids": [f"p3-i{k}" for k in ks], "caption_ids": []}  # noqa: E731
    labelled = {"page": 3, "title_ids": [], "blocks": [h(1), im(1), h(4), im(9), h(2), im(2, 3), h(5), im(6, 7), im(8),
                                                        h(3), im(4, 5)]}
    assert lb.blocks_in_their_regions(page, labelled) == 1
    got = [(b["type"], block_ids_of(b)) for b in labelled["blocks"]]
    assert got[got.index(("heading", ["p3-t5"])) + 1] == ("image", ["p3-i8"])
    assert got[got.index(("heading", ["p3-t3"])) + 1:] == [("image", ["p3-i4", "p3-i5"]), ("image", ["p3-i6", "p3-i7"])]


def block_ids_of(b: dict) -> list[str]:
    return list(b.get("ids") or [])


def test_a_sub_heading_alone_on_its_row_keeps_to_its_own_panel():
    # three cards side by side (Environmental | Social | Governance), each with sub-headings; the
    # Social card's CSR list stands level with the Environmental card's "Water" sub-heading
    page = {"page": 12, "width": 960, "height": 540, "drawings": [], "images": [],
            "text": [_T(12, 1, "Environmental", [70, 228, 195, 246], 16, True), _T(12, 2, "Social", [340, 228, 400, 246], 16, True),
                     _T(12, 3, "Governance", [555, 228, 660, 246], 16, True),
                     _T(12, 4, "Energy", [28, 262, 70, 274], 11, True), _T(12, 5, "Employee wellbeing", [265, 262, 380, 274], 11, True),
                     _T(12, 6, "Corporate Governance", [503, 262, 633, 274], 11, True),
                     _T(12, 7, "41% Energy sourced from renewable", [40, 277, 200, 289]),
                     _T(12, 8, "6,978 new hires", [280, 277, 360, 289]), _T(12, 9, "92.9% attendance", [517, 277, 680, 289]),
                     _T(12, 10, "Corporate Social Responsibility", [265, 336, 445, 348], 11, True),
                     _T(12, 11, "Water", [28, 357, 63, 369], 11, True),
                     _T(12, 12, "INR 1,424 million spent on CSR", [280, 351, 448, 363]),
                     _T(12, 13, "Over 1 million lives touched", [280, 380, 473, 392]),
                     _T(12, 14, "25% reduction in water use", [40, 372, 233, 384])]}
    h = lambda k, lv: {"type": "heading", "level": lv, "ids": [f"p12-t{k}"]}          # noqa: E731
    li = lambda *ks: {"type": "list", "ordered": False, "ids": [f"p12-t{k}" for k in ks]}  # noqa: E731
    labelled = {"page": 12, "title_ids": [], "blocks": [
        h(1, 2), h(4, 3), li(7), h(11, 3), li(12, 13), li(14), h(2, 2), h(5, 3), li(8), h(10, 3),
        h(3, 2), h(6, 3), li(9)]}
    assert lb.blocks_in_their_regions(page, labelled) == 1
    ids = [b["ids"] for b in labelled["blocks"]]
    assert ids.index(["p12-t12", "p12-t13"]) == ids.index(["p12-t10"]) + 1
    assert ids.index(["p12-t14"]) == ids.index(["p12-t11"]) + 1


def test_a_box_printed_across_two_panels_is_neither_panels():
    # US | India side by side; under both, a box of totals printed across the gutter: it stays read
    # after India's text, under no panel's heading of its own
    page = {"page": 10, "width": 960, "height": 540, "drawings": [], "images": [],
            "text": [_T(10, 1, "US Formulations", [45, 140, 350, 155], 14, True),
                     _T(10, 2, "India Formulations", [390, 140, 690, 155], 14, True),
                     _T(10, 3, "Innovative Medicines & Generics, over 600 approved", [55, 163, 345, 175]),
                     _T(10, 4, "Largest pharma company in India with 8.3% share", [398, 163, 680, 175]),
                     _T(10, 5, "Gross sales: Rs 520,412 mn", [248, 270, 395, 282]),
                     _T(10, 6, "Innovative Medicines share 20% of sales", [248, 326, 466, 338])]}
    h = lambda k: {"type": "heading", "level": 2, "ids": [f"p10-t{k}"]}               # noqa: E731
    li = lambda *ks: {"type": "list", "ordered": False, "ids": [f"p10-t{k}" for k in ks]}  # noqa: E731
    labelled = {"page": 10, "title_ids": [], "blocks": [h(1), li(3), h(2), li(4), li(5, 6)]}
    assert lb.blocks_in_their_regions(page, labelled) == 0
    assert [b["ids"] for b in labelled["blocks"]][-1] == ["p10-t5", "p10-t6"]


def test_a_heading_set_across_two_panels_heads_the_width_of_both():
    # Innovation | Portfolio side by side; under them a heading centred over both columns, with its
    # items in three columns from the left edge to the right: they are that heading's, not Innovation's
    page = {"page": 14, "width": 960, "height": 540, "drawings": [], "images": [],
            "text": [_T(14, 1, "Innovation", [221, 80, 303, 98], 18, True), _T(14, 2, "Portfolio Fortification", [638, 81, 799, 100], 18, True),
                     _T(14, 3, "• Gold Flake Indie", [65, 108, 280, 127], 17), _T(14, 4, "• Gold Flake", [534, 108, 631, 128], 17),
                     _T(14, 5, "Recent Introductions/ New Variants", [338, 230, 606, 248], 18, True),
                     _T(14, 6, "• Rothmans GT & XT", [63, 263, 218, 283], 17), _T(14, 7, "• Classic Longs", [351, 267, 539, 286], 17),
                     _T(14, 8, "• Gold Flake Deluxe", [631, 261, 854, 281], 17)]}
    h = lambda k: {"type": "heading", "level": 2, "ids": [f"p14-t{k}"]}                # noqa: E731
    li = lambda *ks: {"type": "list", "ordered": False, "items": [{"ids": [f"p14-t{k}"], "level": 1} for k in ks]}  # noqa: E731
    labelled = {"page": 14, "title_ids": [], "blocks": [h(1), li(3), li(6, 7, 8), h(2), li(4), h(5)]}
    assert lb.blocks_in_their_regions(page, labelled) == 1
    assert [b.get("ids") or [i for it in b["items"] for i in it["ids"]] for b in labelled["blocks"]][-1] == ["p14-t6", "p14-t7", "p14-t8"]


def test_a_lower_rows_first_panel_starts_where_a_column_carried_down_beside_it_ends():
    # a photo panel headed at the top left runs down beside the next row of panels: a picture in it,
    # read under the lower row's first heading, is its own panel's
    page = {"page": 15, "width": 1190, "height": 842, "drawings": [],
            "text": [_T(15, 1, "Annual Summit", [55, 151, 302, 187], 16, True), _T(15, 2, "Partners", [690, 150, 881, 180], 16, True),
                     _T(15, 3, "Farmers", [945, 153, 1000, 168], 16, True), _T(15, 4, "The summit brought together", [347, 207, 520, 219]),
                     _T(15, 5, "Consultation", [656, 227, 785, 240], 11, True), _T(15, 6, "Consultation", [914, 227, 1043, 240], 11, True),
                     _T(15, 7, "• Vendor meets", [656, 243, 801, 255]), _T(15, 8, "• Farmer training", [914, 243, 1113, 255])],
            "images": [_I(15, 1, [37, 196, 330, 463])]}
    h = lambda k, lv: {"type": "heading", "level": lv, "ids": [f"p15-t{k}"]}            # noqa: E731
    labelled = {"page": 15, "title_ids": [], "blocks": [
        h(1, 2), {"type": "paragraph", "ids": ["p15-t4"]}, h(2, 2), h(5, 3), {"type": "list", "ordered": False, "ids": ["p15-t7"]},
        {"type": "image", "image_kind": "photo", "ids": ["p15-i1"], "caption_ids": []},
        h(3, 2), h(6, 3), {"type": "list", "ordered": False, "ids": ["p15-t8"]}]}
    lb.blocks_in_their_regions(page, labelled)
    got = [b["ids"] for b in labelled["blocks"]]
    assert got.index(["p15-i1"]) < got.index(["p15-t2"])


def _off_column_page() -> tuple[dict, dict]:
    # two panels side by side; a tag printed in the right panel above its heading, read under the
    # left panel's heading: no heading stands above it in its own column, so the code can't place it
    page = {"page": 4, "width": 600, "height": 400, "drawings": [], "images": [],
            "text": [_T(4, 1, "Water", [40, 100, 140, 114], 14, True), _T(4, 2, "Energy", [340, 100, 440, 114], 14, True),
                     _T(4, 3, "Less water used in every plant", [40, 120, 280, 132]),
                     _T(4, 4, "41% from renewable sources", [340, 120, 560, 132]),
                     _T(4, 5, "NEW: two solar parks", [340, 80, 520, 92])]}
    blocks = [{"type": "heading", "level": 2, "ids": ["p4-t1"]}, {"type": "paragraph", "ids": ["p4-t3"]},
              {"type": "label", "ids": ["p4-t5"]},
              {"type": "heading", "level": 2, "ids": ["p4-t2"]}, {"type": "paragraph", "ids": ["p4-t4"]}]
    return page, {"page": 4, "title_ids": [], "blocks": blocks}


def test_an_item_read_under_another_columns_heading_is_sent_to_a_targeted_call():
    page, labelled = _off_column_page()
    assert lb.blocks_in_their_regions(page, labelled) == 0          # (no heading above it in its own column)
    assert lb.off_column(page, labelled) == [2]
    text = lb.homes_job(page, labelled, [2])
    assert "0 | " in text and "Water" in text and "1 | " in text and "Energy" in text and "NEW: two solar parks" in text
    assert lb.apply_homes(page, labelled, {"items": [{"n": 0, "heading": 1}]}, [2]) == 1
    assert [b["ids"] for b in labelled["blocks"]] == [["p4-t1"], ["p4-t3"], ["p4-t2"], ["p4-t5"], ["p4-t4"]]
    assert lb.off_column(page, labelled) == []


def test_an_item_the_call_puts_under_no_heading_stays_where_it_is_read():
    page, labelled = _off_column_page()
    before = json.dumps(labelled["blocks"])
    assert lb.apply_homes(page, labelled, {"items": [{"n": 0, "heading": -1}]}, [2]) == 0
    assert lb.apply_homes(page, labelled, None, [2]) == 0
    assert json.dumps(labelled["blocks"]) == before


def test_a_band_across_two_panels_and_a_line_on_the_notes_are_not_off_column():
    page, labelled = _off_column_page()
    page["text"] += [_T(4, 6, "Group totals: sales 520,412 and margin 29%", [200, 200, 420, 212]),
                     _T(4, 7, "Note:", [40, 360, 60, 368], 8), _T(4, 8, "(1) As of March 2025", [40, 368, 200, 376], 8)]
    labelled["blocks"] = labelled["blocks"][:2] + labelled["blocks"][3:] + [
        {"type": "paragraph", "ids": ["p4-t6"]}, {"type": "paragraph", "ids": ["p4-t7"]}, {"type": "footnote", "ids": ["p4-t8"]}]
    assert lb.off_column(page, labelled) == []


def test_label_asks_where_an_item_read_under_another_columns_heading_belongs():
    page, labelled = _off_column_page()
    doc = pymupdf.open()
    for _ in range(4):
        doc.new_page(width=600, height=400)
    answer = {"page_title": "", "title_ids": [], "page_role": "content", "continues_previous": False,
              "blocks": labelled["blocks"]}
    asked = []

    def call(parts, schema, *, provider):
        if schema is lb.PAGE_SCHEMA:
            return _resp(answer)
        if schema is lb.HOMES_SCHEMA:
            asked.append(parts[1]["text"])
            return _resp({"items": [{"n": 0, "heading": 1}]})
        return _resp({"assign": []} if schema is lb.REPAIR_SCHEMA else {})
    got = lb.label(doc.tobytes(), [page], provider=PROVIDER, cache_dir="", call=call)[0]
    assert len(asked) == 1 and got["meta"]["columns"]["moved"] == 1
    ids = [b.get("ids") for b in got["blocks"]]
    assert ids.index(["p4-t5"]) == ids.index(["p4-t2"]) + 1


def test_a_heading_under_the_panels_with_its_picture_beside_it_heads_the_full_width():
    # two panels side by side, then a heading at the left under them whose picture is set at the
    # right, starting just under the heading's own row: the picture is that heading's
    page = {"page": 22, "width": 595, "height": 842, "drawings": [],
            "text": [_T(22, 1, "Risk Modelling", [53, 558, 192, 575], 12, True), _T(22, 2, "Smart Manufacturing", [327, 561, 438, 579], 12, True),
                     _T(22, 3, "AI-enabled climate risk tools", [54, 580, 196, 633]), _T(22, 4, "Industry 4.0 technologies", [326, 582, 470, 626]),
                     _T(22, 5, "Smart Distribution", [53, 660, 227, 677], 12, True),
                     _T(22, 6, "A data-driven omnichannel ecosystem", [53, 680, 299, 784])],
            "images": [_I(22, 1, [315, 678, 546, 780])]}
    h = lambda k: {"type": "heading", "level": 2, "ids": [f"p22-t{k}"]}               # noqa: E731
    labelled = {"page": 22, "title_ids": [], "blocks": [
        h(1), {"type": "paragraph", "ids": ["p22-t3"]}, h(2), {"type": "paragraph", "ids": ["p22-t4"]},
        h(5), {"type": "paragraph", "ids": ["p22-t6"]}, {"type": "image", "image_kind": "photo", "ids": ["p22-i1"], "caption_ids": []}]}
    assert lb.blocks_in_their_regions(page, labelled) == 0
    assert [b["ids"] for b in labelled["blocks"]][-1] == ["p22-i1"]


def test_a_heading_across_the_page_ends_the_columns_above_it():
    # Nicotine | Extracts side by side; a section heading across the page under them; then a heading
    # at the left with its photo at the right, level with it: the photo is that heading's
    page = {"page": 17, "width": 595, "height": 842, "drawings": [],
            "text": [_T(17, 1, "Nicotine", [53, 168, 226, 187], 12, True), _T(17, 2, "Biological Extracts", [311, 167, 415, 186], 12, True),
                     _T(17, 3, "High-quality extracts", [310, 194, 523, 227]), _T(17, 4, "Farming as a Service", [57, 425, 175, 444], 12, True),
                     _T(17, 5, "ITC is aligning crop production", [255, 479, 546, 536]),
                     _T(17, 6, "Climate Resilient Seeds", [57, 631, 189, 649], 12, True), _T(17, 7, "ITC is strengthening seeds", [46, 669, 250, 738])],
            "images": [_I(17, 1, [18, 238, 277, 383]), _I(17, 2, [274, 635, 545, 788])]}
    h = lambda k: {"type": "heading", "level": 2, "ids": [f"p17-t{k}"]}               # noqa: E731
    im = lambda k: {"type": "image", "image_kind": "photo", "ids": [f"p17-i{k}"], "caption_ids": []}  # noqa: E731
    labelled = {"page": 17, "title_ids": [], "blocks": [
        h(1), im(1), h(2), {"type": "list", "ordered": False, "ids": ["p17-t3"]}, h(4), {"type": "paragraph", "ids": ["p17-t5"]},
        h(6), {"type": "paragraph", "ids": ["p17-t7"]}, im(2)]}
    assert lb.blocks_in_their_regions(page, labelled) == 0
    assert [b["ids"] for b in labelled["blocks"]][-1] == ["p17-i2"]


def test_marked_lines_set_deeper_in_a_list_item_are_its_sub_items():
    # one item holding its dash sub-points and their bullets (each line marked, set further right)
    page = {"page": 10, "width": 960, "height": 540, "drawings": [], "images": [],
            "text": [_T(10, 1, "➢ Deepen engagement in core catchments", [78, 247, 600, 268], 18),
                     _T(10, 2, "for higher impact", [105, 274, 300, 290], 18),
                     _T(10, 3, "– Drive behavioural change", [114, 310, 500, 330], 16),
                     _T(10, 4, "• Enabling participation", [150, 340, 520, 360], 16),
                     _T(10, 5, "– Strengthen capability", [114, 371, 500, 390], 16),
                     _T(10, 6, "catchments", [141, 392, 230, 410], 16),
                     _T(10, 7, "➢ Build capability through partnerships", [78, 475, 600, 495], 18)]}
    labelled = {"page": 10, "title_ids": [], "blocks": [
        {"type": "list", "ordered": False, "items": [{"ids": [f"p10-t{k}" for k in range(1, 7)], "level": 1},
                                                     {"ids": ["p10-t7"], "level": 1}]}]}
    assert lb.lists_nested_by_indent(page, labelled) == 4
    assert [(it["ids"], it["level"]) for it in labelled["blocks"][0]["items"]] == [
        (["p10-t1", "p10-t2"], 1), (["p10-t3"], 2), (["p10-t4"], 3), (["p10-t5", "p10-t6"], 2), (["p10-t7"], 1)]


def test_items_set_deeper_under_an_item_go_a_level_down_but_side_by_side_columns_do_not():
    page = {"page": 3, "width": 595, "height": 842, "drawings": [], "images": [],
            "text": [_T(3, 1, "• Aashirvaad Atta led growth", [64, 100, 500, 112]),
                     _T(3, 2, "- Value-added atta grew", [81, 116, 500, 128]),
                     _T(3, 3, "• Sunrise Spices grew", [64, 132, 500, 144]),
                     _T(3, 4, "• Left column item", [40, 300, 250, 312]), _T(3, 5, "• Right column item", [320, 290, 550, 302])]}
    labelled = {"page": 3, "title_ids": [], "blocks": [
        {"type": "list", "ordered": False, "items": [{"ids": [f"p3-t{k}"], "level": 1} for k in (1, 2, 3)]},
        {"type": "list", "ordered": False, "items": [{"ids": [f"p3-t{k}"], "level": 1} for k in (4, 5)]}]}
    assert lb.lists_nested_by_indent(page, labelled) == 1
    assert [it["level"] for it in labelled["blocks"][0]["items"]] == [1, 2, 1]
    assert [it["level"] for it in labelled["blocks"][1]["items"]] == [1, 1]


def test_list_marks_a_little_out_of_line_keep_their_items_level():
    # two top-level items whose marks stand a few points apart (less than a type size): siblings
    page = {"page": 12, "width": 960, "height": 540, "drawings": [], "images": [],
            "text": [_T(12, 1, "▪ Paperboards: strong recovery", [22, 100, 600, 118], 18),
                     _T(12, 2, "▪ LTL revenue up 10%", [94, 124, 600, 142], 18),
                     _T(12, 3, "▪ Fresh Food: robust growth", [31, 160, 600, 178], 18)]}
    labelled = {"page": 12, "title_ids": [], "blocks": [
        {"type": "list", "ordered": False, "items": [{"ids": [f"p12-t{k}"], "level": 1} for k in (1, 2, 3)]}]}
    lb.lists_nested_by_indent(page, labelled)
    assert [it["level"] for it in labelled["blocks"][0]["items"]] == [1, 2, 1]


def test_a_wrapped_line_starting_with_an_ampersand_carries_on_its_item():
    page = {"page": 24, "width": 960, "height": 540, "drawings": [], "images": [],
            "text": [_T(24, 1, "• Loans to self employed", [170, 200, 400, 214], 14),
                     _T(24, 2, "& Professionals", [188, 216, 330, 230], 14),
                     _T(24, 3, "• Business Loans", [170, 236, 400, 250], 14)]}
    labelled = {"page": 24, "title_ids": [], "blocks": [
        {"type": "list", "ordered": False, "items": [{"ids": ["p24-t1", "p24-t2"], "level": 1}, {"ids": ["p24-t3"], "level": 1}]}]}
    assert lb.lists_nested_by_indent(page, labelled) == 0


def test_marked_lines_under_an_items_lead_in_are_its_points_though_set_in_only_a_little():
    # (the CMD deck p8: "Make a significant and growing contribution towards :" and its two bullets,
    # set in less than a type size, read as one item running them inline)
    page = {"page": 8, "width": 960, "height": 540, "drawings": [], "images": [],
            "text": [_T(8, 1, "Make a significant and growing contribution towards :", [136, 112, 583, 132], 20),
                     _T(8, 2, "• mitigating societal challenges", [145, 146, 406, 166], 20),
                     _T(8, 3, "• enhancing shareholder rewards", [145, 176, 429, 196], 20),
                     _T(8, 4, "Grow the business", [136, 210, 400, 230], 20),
                     _T(8, 5, "- a line that only wraps", [136, 234, 400, 254], 20)]}
    labelled = {"page": 8, "title_ids": [], "blocks": [
        {"type": "list", "ordered": False, "items": [{"ids": ["p8-t1", "p8-t2", "p8-t3"], "level": 1},
                                                     {"ids": ["p8-t4", "p8-t5"], "level": 1}]}]}
    assert lb.lists_nested_by_indent(page, labelled) == 3
    assert [(it["ids"], it["level"]) for it in labelled["blocks"][0]["items"]] == [
        (["p8-t1"], 1), (["p8-t2"], 2), (["p8-t3"], 2), (["p8-t4", "p8-t5"], 1)]


def test_a_columns_title_read_as_its_lists_first_item_heads_the_list():
    # three columns of bulleted items, each under its own title set larger above it with no bullet: the
    # title read as the list's first item becomes a heading over the list; a list whose first line is
    # marked, or set no larger than its items, stays as it is
    page = {"page": 16, "width": 960, "height": 540, "images": [], "drawings": [],
            "text": [_T(16, 1, "ESG KEY FOCUS AREAS", [355, 39, 604, 67], 23, True, "#ffffff"),
                     _T(16, 2, "Environment", [94, 121, 237, 150], 24, True, "#ffffff"),
                     _T(16, 3, "• Climate Resilience", [35, 186, 226, 208], 19.56, True),
                     _T(16, 4, "• Water Security", [35, 221, 193, 244], 19.56, True),
                     _T(16, 5, "Governance", [732, 125, 879, 154], 24, True, "#ffffff"),
                     _T(16, 6, "•", [684, 179, 691, 201], 19.58),
                     _T(16, 7, "3-tier Governance", [711, 179, 877, 201], 19.58, True),
                     _T(16, 8, "• Ethics & Integrity", [684, 225, 869, 248], 19.56, True),
                     _T(16, 9, "• Code of Conduct", [684, 249, 862, 271], 19.56, True),
                     _T(16, 10, "Key points", [35, 300, 120, 320], 19.56, True),
                     _T(16, 11, "• One", [35, 330, 120, 350], 19.56),
                     _T(16, 12, "• Two", [35, 360, 120, 380], 19.56)]}
    labelled = {"page": 16, "title_ids": ["p16-t1"], "blocks": [
        {"type": "heading", "level": 1, "ids": ["p16-t1"]},
        {"type": "list", "ordered": False, "start": 1, "ids": [], "items": [
            {"ids": ["p16-t2"], "level": 1}, {"ids": ["p16-t3"], "level": 1}, {"ids": ["p16-t4"], "level": 1}]},
        {"type": "list", "ordered": False, "start": 1, "ids": [], "items": [
            {"ids": ["p16-t5"], "level": 1}, {"ids": ["p16-t6", "p16-t7"], "level": 1},
            {"ids": ["p16-t8"], "level": 1}, {"ids": ["p16-t9"], "level": 1}]},
        {"type": "list", "ordered": False, "start": 1, "ids": [], "items": [
            {"ids": ["p16-t10"], "level": 1}, {"ids": ["p16-t11"], "level": 1}, {"ids": ["p16-t12"], "level": 1}]}]}
    assert lb.list_heads_out(page, labelled) == 2
    kinds = [(b["type"], b.get("ids") or [i for it in b["items"] for i in it["ids"]]) for b in labelled["blocks"]]
    assert kinds == [("heading", ["p16-t1"]),
                     ("heading", ["p16-t2"]), ("list", ["p16-t3", "p16-t4"]),
                     ("heading", ["p16-t5"]), ("list", ["p16-t6", "p16-t7", "p16-t8", "p16-t9"]),
                     ("list", ["p16-t10", "p16-t11", "p16-t12"])]
    assert labelled["blocks"][1]["level"] == 2
    assert lb.list_heads_out(page, labelled) == 0          # (repeats safely)


def test_an_untitled_page_of_a_titled_document_takes_the_title_it_is_asked_for():
    # slides with their own titles; one slide's title is a boxed line read as a paragraph, another
    # prints none: both are asked (not the first page, not one carrying on the page before); the
    # answer's title becomes the page's title and top heading, or the page carries on the one before
    def slide(n: int, title: str | None, body: str, cont: bool = False) -> tuple[dict, dict]:
        text = [_T(n, 2, body, [100, 300, 400, 320], 12)]
        blocks = [{"type": "paragraph", "ids": [f"p{n}-t2"]}]
        if title:
            text.insert(0, _T(n, 1, title, [100, 40, 400, 70], 24, True))
            blocks.insert(0, {"type": "heading", "level": 1, "ids": [f"p{n}-t1"]})
        return ({"page": n, "width": 960, "height": 540, "text": text, "images": [], "drawings": []},
                {"page": n, "page_title": title or "", "title_ids": [f"p{n}-t1"] if title else [], "page_role": "content",
                 "continues_previous": cont, "blocks": blocks, "meta": {}})
    pairs = [slide(1, "Cover", "x"), slide(2, "Biodiversity", "y"), slide(3, None, "PIONEERING GREEN BUILDINGS"),
             slide(4, None, "41.3% of energy is renewable"), slide(5, None, "more of the same", True)] + \
        [slide(n, f"Topic {n}", "z") for n in range(6, 14)]
    pieces, pages = [p for p, _ in pairs], [lp for _, lp in pairs]
    assert lb.untitled_pages(pages, pieces) == [2, 3]
    got = lb.apply_no_title(pages[2], pieces[2], {"title_ids": ["p3-t2"], "continues_previous": False}, set())
    assert got == {"title": "PIONEERING GREEN BUILDINGS", "continues_previous": False}
    assert pages[2]["title_ids"] == ["p3-t2"] and pages[2]["blocks"][0] == {"type": "heading", "level": 1, "ids": ["p3-t2"]}
    # (no title printed, the first read saying a new topic: a section of its own, "Page N", whatever the
    # answer says of continuing — the user's rule, 2026-12-08)
    got = lb.apply_no_title(pages[3], pieces[3], {"title_ids": [], "continues_previous": True}, set())
    assert got == {"title": "", "continues_previous": False} and pages[3]["title_ids"] == []
    assert not pages[3]["blocks"][0].get("continues_previous") and pages[3]["new_topic"] is True
    assert "new_topic" not in pages[2]                     # (a page given its title is a section by its title)
    # (a page the first read gave no topic signal follows the answer)
    pages[4].pop("continues_previous", None)
    got = lb.apply_no_title(pages[4], pieces[4], {"title_ids": [], "continues_previous": True}, set())
    assert got == {"title": "", "continues_previous": True} and "new_topic" not in pages[4]
    # (a document whose pages mostly carry no title asks nothing)
    for lp in pages[1:]:
        lp["title_ids"] = []
    assert lb.untitled_pages(pages, pieces) == []


def _notes_page() -> dict:
    # a results page's notes: "Notes:", (1) with two lines, (2) with its lead line and a grid of business
    # groups (name, ":" sub-name, "-", a description wrapped onto a second line), (3) one line
    t = lambda k, s, x0, y0, x1: _T(4, k, s, [x0, y0, x1, y0 + 8], 7.08)
    return {"page": 4, "width": 595, "height": 842, "images": [], "drawings": [], "text": [
        t(1, "Notes:", 48, 43, 70), t(2, "(1)", 48, 57, 56), t(3, "The Group's corporate strategy aims at", 77, 57, 537),
        t(4, "three business groups.", 77, 66, 300),
        t(5, "(2)", 48, 132, 56), t(6, "The business groups comprise the following :", 77, 132, 219),
        t(7, "FMCG", 77, 149, 98), t(8, ":", 112, 149, 114), t(9, "Cigarettes", 126, 149, 157), t(10, "-", 227, 149, 229),
        t(11, "Cigarettes, Cigars etc.", 281, 149, 352),
        t(12, ":", 112, 167, 114), t(13, "Others", 126, 167, 145), t(14, "-", 227, 167, 229),
        t(15, "Branded Packaged Foods Businesses (Staples &", 281, 167, 537), t(16, "Meals; Snacks)", 281, 176, 360),
        t(17, "Agri Business", 77, 221, 121), t(18, "-", 227, 221, 229), t(19, "Agri commodities such as wheat", 281, 221, 500),
        t(20, "Others", 77, 248, 98), t(21, "-", 227, 248, 229), t(22, "Information Technology services", 281, 248, 470),
        t(23, "(3)", 48, 275, 56), t(24, "Segment results of 'FMCG : Others' are after", 77, 275, 537)]}


def test_numbered_notes_read_as_one_paragraph_are_a_block_each():
    page = _notes_page()
    ids = [f"p4-t{k}" for k in range(1, 25)]
    labelled = {"page": 4, "title_ids": [], "blocks": [{"type": "paragraph", "ids": ids, "continues_previous": True}]}
    assert lb.numbered_notes(page, labelled) == 3
    got = [b["ids"] for b in labelled["blocks"]]
    assert got == [["p4-t1"], ["p4-t2", "p4-t3", "p4-t4"], [f"p4-t{k}" for k in range(5, 23)], ["p4-t23", "p4-t24"]]
    assert [b.get("continues_previous") for b in labelled["blocks"]] == [True, None, None, None]
    # (marks that don't count up by one, or a mark with no text on its row, are no run of notes)
    page2 = _notes_page()
    page2["text"][22]["text"] = "(5)"
    labelled = {"page": 4, "title_ids": [], "blocks": [{"type": "paragraph", "ids": ids}]}
    assert lb.numbered_notes(page2, labelled) == 0 and len(labelled["blocks"]) == 1


def test_a_grid_of_lines_inside_a_note_is_found_and_made_a_table():
    page = _notes_page()
    note = {"type": "paragraph", "ids": [f"p4-t{k}" for k in range(5, 23)]}
    grid = lb.text_grid(page, note)
    cells = lambda rows: [[" ".join(next(t["text"] for t in page["text"] if t["id"] == i) for i in c) for c in r] for r in rows]
    assert cells(grid["rows"]) == [
        ["FMCG", ":", "Cigarettes", "-", "Cigarettes, Cigars etc."],
        ["", ":", "Others", "-", "Branded Packaged Foods Businesses (Staples & Meals; Snacks)"],
        ["Agri Business", "", "", "-", "Agri commodities such as wheat"],
        ["Others", "", "", "-", "Information Technology services"]]
    labelled = {"page": 4, "title_ids": [], "blocks": [{"type": "paragraph", "ids": ["p4-t1"]}, note]}
    assert lb.apply_grid(page, labelled, 1, grid)
    assert [b["type"] for b in labelled["blocks"]] == ["paragraph", "paragraph", "table"]
    assert labelled["blocks"][1]["ids"] == ["p4-t5", "p4-t6"]
    table = labelled["blocks"][2]
    held = [i for r in table["rows"] for c in r for i in c]
    assert sorted(held) == sorted(f"p4-t{k}" for k in range(7, 23)) and table["header_rows"] == []
    # (running text in one column, or two lines side by side, is no grid)
    assert lb.text_grid(page, {"type": "paragraph", "ids": ["p4-t2", "p4-t3", "p4-t4", "p4-t23", "p4-t24"]}) is None


def test_a_grid_keeps_its_columns_when_a_group_name_spans_two_of_them():
    # "Paperboards, Paper & Packaging" printed from the group column across the sub-name column: the
    # table's column bands would join the two (FMCG : Cigarettes in one cell); the grid's own stand
    page = _notes_page()
    t = page["text"]
    t.append({**t[16], "id": "p4-t25", "text": "Paperboards, Paper & Packaging", "bbox": [77, 203, 182, 211]})
    t.append({**t[17], "id": "p4-t26", "bbox": [227, 203, 229, 211]})
    t.append({**t[18], "id": "p4-t27", "text": "Paperboards, Paper including Specialty Paper", "bbox": [281, 203, 530, 211]})
    note = {"type": "paragraph", "ids": [f"p4-t{k}" for k in range(5, 23)] + ["p4-t25", "p4-t26", "p4-t27"]}
    grid = lb.text_grid(page, note)
    labelled = {"page": 4, "title_ids": [], "blocks": [note]}
    assert lb.apply_grid(page, labelled, 0, grid)
    table = labelled["blocks"][-1]
    words = {x["id"]: x["text"] for x in t}
    rows = [[" ".join(words[i] for i in c) for c in r] for r in table["rows"]]
    assert rows[0] == ["FMCG", ":", "Cigarettes", "-", "Cigarettes, Cigars etc."]
    assert rows[1][:3] == ["", ":", "Others"]
    assert ["Paperboards, Paper & Packaging", "", "", "-", "Paperboards, Paper including Specialty Paper"] in rows
    assert table["column_check"]["grid_columns_kept"] == 5


def test_centred_lines_read_as_one_paragraph_are_split_when_the_call_reads_separate_statements():
    # an award panel: lines set centred one under another; the call says they are three statements
    t = lambda k, s, x0, y0, x1: _T(26, k, s, [x0, y0, x1, y0 + 12], 9)
    page = {"page": 26, "width": 595, "height": 842, "images": [], "drawings": [], "text": [
        t(14, "Awarded", 384, 679, 420), t(15, "'World's Leading Sustainable Organisation'", 302, 690, 502),
        t(16, "at World Sustainable Travel & Hospitality Awards 2025", 275, 702, 529),
        t(17, "World's First 12 LEED Zero Carbon Certified Hotels", 287, 721, 507),
        t(18, "Leading Hotel Chain globally with", 323, 737, 473), t(19, "12 LEED Zero Water Certified Hotels", 318, 749, 478)]}
    ids = [f"p26-t{k}" for k in range(14, 20)]
    labelled = {"page": 26, "title_ids": [], "blocks": [{"type": "paragraph", "ids": ids}]}
    rows = lb.centred_lines(page, labelled["blocks"][0])
    assert rows == [[i] for i in ids]
    answer = {"kind": "items", "groups": [{"ids": ids[:3]}, {"ids": ids[3:4]}, {"ids": ids[4:]}]}
    assert lb.apply_centred(labelled, 0, rows, answer) == 2
    assert [b["ids"] for b in labelled["blocks"]] == [ids[:3], ids[3:4], ids[4:]]
    # ("paragraph", a group that skips a row, or a line left out: nothing changes)
    for bad in ({"kind": "paragraph", "groups": []}, {"kind": "items", "groups": [{"ids": [ids[0], ids[2]]}, {"ids": [ids[1]] + ids[3:]}]},
                {"kind": "items", "groups": [{"ids": ids[:2]}, {"ids": ids[2:5]}]}):
        lab = {"page": 26, "title_ids": [], "blocks": [{"type": "paragraph", "ids": ids}]}
        assert lb.apply_centred(lab, 0, rows, bad) == 0 and lab["blocks"] == [{"type": "paragraph", "ids": ids}]
    # (lines set flush left are no centred lines)
    flush = {"page": 26, "width": 595, "height": 842, "images": [], "drawings": [],
             "text": [_T(26, k, "a line of running text", [50, 100 + 14 * k, 300 + 20 * (k % 2), 112 + 14 * k], 9) for k in range(1, 6)]}
    assert lb.centred_lines(flush, {"type": "paragraph", "ids": [f"p26-t{k}" for k in range(1, 6)]}) is None


def test_a_caption_as_near_the_picture_under_it_goes_with_the_picture_over_it_when_the_page_captions_under():
    # a grid of products, each captioned under its picture; one caption sits just as near the
    # picture of the next row as its own picture over it, and was given to a picture far away
    T, I = _T, _I
    page = {"page": 25, "width": 960, "height": 540, "drawings": [],
            "text": [T(25, 1, "Dark Fantasy", [54, 235, 190, 249]), T(25, 2, "Wonderz", [435, 256, 541, 270]),
                     T(25, 3, "B Natural", [613, 254, 705, 268]), T(25, 4, "YiPPee! noodles", [258, 245, 398, 259]),
                     T(25, 5, "round shape", [258, 262, 398, 276]), T(25, 6, "Bounce Minis", [773, 239, 908, 253]),
                     T(25, 7, "Bingo! No Rulz", [210, 442, 295, 456])],
            "images": [I(25, 1, [44, 107, 228, 221]), I(25, 2, [445, 142, 536, 240]), I(25, 3, [588, 124, 720, 237]),
                       I(25, 4, [245, 127, 399, 229]), I(25, 5, [803, 99, 899, 238]), I(25, 6, [211, 292, 317, 430])]}
    im = lambda k, caps: {"type": "image", "image_kind": "photo", "ids": [f"p25-i{k}"], "caption_ids": [f"p25-t{c}" for c in caps]}  # noqa: E731
    labelled = {"page": 25, "title_ids": [], "blocks": [im(1, [1]), im(2, [2]), im(3, [3]), im(4, []), im(5, [4, 5, 6]), im(6, [7])]}
    assert lb.captions_paired_again(page, labelled) == 2
    caps = [b["caption_ids"] for b in labelled["blocks"]]
    assert caps[3] == ["p25-t4", "p25-t5"] and caps[4] == ["p25-t6"]
    # (without the page's habit the unit stays where the labels put it)
    labelled = {"page": 25, "title_ids": [], "blocks": [im(4, []), im(5, [4, 5, 6]), im(6, [7])]}
    lb.captions_paired_again(page, labelled)
    assert labelled["blocks"][1]["caption_ids"] == ["p25-t4", "p25-t5", "p25-t6"]


def test_a_table_under_a_section_heading_set_across_the_columns_is_that_headings():
    # a board page: "Non-Executive Directors" heads the right column's names; "Board Committees"
    # under it heads the committee tables set across the columns; the labels read the tables
    # after the names: they go to Board Committees
    page = {"page": 27, "width": 595, "height": 842, "drawings": [], "images": [],
            "text": [_T(27, 1, "Executive Directors", [50, 138, 158, 153], 12, True), _T(27, 2, "Non-Executive Directors", [273, 113, 407, 128], 12, True),
                     _T(27, 3, "Navin Agarwal", [272, 133, 400, 143]), _T(27, 4, "Sumant Bhargavan", [50, 158, 163, 168]),
                     _T(27, 5, "Board Committees", [50, 218, 187, 237], 12, True), _T(27, 6, "Audit Committee", [50, 243, 139, 258]),
                     _T(27, 7, "CSR Committee", [224, 257, 284, 271]), _T(27, 8, "S Puri", [224, 277, 284, 287]),
                     _T(27, 9, "Chairman", [300, 277, 340, 287]),
                     _T(27, 10, "Corporate Management Committee", [51, 564, 226, 604], 12, True),
                     _T(27, 11, "Company Secretary", [302, 566, 527, 578], 12, True)]}
    h = lambda k: {"type": "heading", "level": 2, "ids": [f"p27-t{k}"]}               # noqa: E731
    tb = {"type": "table", "title_ids": ["p27-t7"], "header_rows": [], "rows": [[["p27-t8"], ["p27-t9"]]]}
    labelled = {"page": 27, "title_ids": [], "blocks": [
        h(1), {"type": "paragraph", "ids": ["p27-t4"]}, h(5), {"type": "paragraph", "ids": ["p27-t6"]},
        h(2), {"type": "paragraph", "ids": ["p27-t3"]}, tb, h(10), h(11)]}
    lb.blocks_in_their_regions(page, labelled)
    types = [(b["type"], (b.get("ids") or b.get("title_ids") or [None])[0]) for b in labelled["blocks"]]
    assert types.index(("table", "p27-t7")) < types.index(("heading", "p27-t2"))


def test_a_table_captioned_from_below_stays_with_its_caption():
    # panels captioned under them: a table set right over its own caption heading stays there
    page = {"page": 13, "width": 960, "height": 540, "drawings": [], "images": [],
            "text": [_T(13, 1, "Increasing affluence", [427, 273, 544, 287], 12, True),
                     _T(13, 2, "Low penetration", [582, 495, 800, 509], 12, True),
                     _T(13, 3, "Facewash", [480, 346, 540, 356]), _T(13, 4, "24", [600, 346, 639, 356]),
                     _T(13, 5, "Handwash", [480, 461, 540, 471]), _T(13, 6, "21", [600, 461, 639, 471])]}
    h = lambda k: {"type": "heading", "level": 2, "ids": [f"p13-t{k}"]}               # noqa: E731
    tb = {"type": "table", "title_ids": [], "header_rows": [], "rows": [[["p13-t3"], ["p13-t4"]], [["p13-t5"], ["p13-t6"]]]}
    labelled = {"page": 13, "title_ids": [], "blocks": [h(1), h(2), tb]}
    assert lb.blocks_in_their_regions(page, labelled) == 0


def test_a_caption_by_its_own_picture_stays_though_another_picture_is_nearer():
    # (the annual report's product pages: a caption under its own picture, the next picture closer
    # under it; the labels' pairing stands: only a caption stranded away from its block moves)
    page = {"page": 21, "width": 595, "height": 842, "drawings": [],
            "text": [_T(21, 1, "Right Shift: Jaggery cookies", [40, 210, 200, 220])],
            "images": [_I(21, 1, [40, 100, 200, 200]), _I(21, 2, [40, 224, 200, 320])]}
    im = lambda k, caps: {"type": "image", "image_kind": "photo", "ids": [f"p21-i{k}"], "caption_ids": caps}  # noqa: E731
    labelled = {"page": 21, "title_ids": [], "blocks": [im(1, ["p21-t1"]), im(2, [])]}
    assert lb.captions_paired_again(page, labelled) == 0
    assert [b["caption_ids"] for b in labelled["blocks"]] == [["p21-t1"], []]


def test_a_stranded_caption_never_goes_to_a_picture_with_a_caption_of_its_own():
    # (narr p21: "Right Shift"'s pack is in no picture block; its caption, given to a picture across
    # the page, is nearest Dermafique's photo, which has its own caption: it stays as the labels set it)
    page = {"page": 21, "width": 595, "height": 842, "drawings": [],
            "text": [_T(21, 1, "Right Shift: Jaggery cookies", [69, 489, 166, 501]),
                     _T(21, 2, "Dermafique: Science-backed", [70, 590, 174, 600])],
            "images": [_I(21, 1, [459, 423, 488, 486]), _I(21, 2, [60, 511, 189, 587])]}
    im = lambda k, caps: {"type": "image", "image_kind": "photo", "ids": [f"p21-i{k}"], "caption_ids": caps}  # noqa: E731
    labelled = {"page": 21, "title_ids": [], "blocks": [im(1, ["p21-t1"]), im(2, ["p21-t2"])]}
    assert lb.captions_paired_again(page, labelled) == 0
    assert [b["caption_ids"] for b in labelled["blocks"]] == [["p21-t1"], ["p21-t2"]]


def test_a_table_over_a_heading_that_heads_lines_of_its_own_is_not_captioned_by_it():
    # (narr p27, as printed: the committee tables at the foot of "Board Committees" stand just over
    # "Executive Vice President & Company Secretary", which heads its own name right under it: they
    # are Board Committees', not that heading's, and leave "Non-Executive Directors")
    T = _T
    page = {"page": 27, "width": 595, "height": 842, "drawings": [], "images": [],
            "text": [T(27, 1, "Executive Directors", [50, 138, 158, 153], 12, True), T(27, 2, "Non-Executive Directors", [273, 113, 407, 128], 12, True),
                     T(27, 3, "Navin Agarwal", [273, 134, 331, 145]), T(27, 4, "Sumant Bhargavan", [50, 159, 127, 169]),
                     T(27, 5, "Board Committees", [50, 218, 187, 237], 12, True),
                     T(27, 6, "Audit Committee", [50, 243, 139, 258]), T(27, 7, "H Bhargava", [51, 264, 98, 275]), T(27, 8, "Chairman", [150, 264, 189, 275]),
                     T(27, 9, "CSR Committee", [224, 244, 353, 258]), T(27, 10, "S Puri", [224, 277, 248, 288]), T(27, 11, "Chairman", [323, 277, 362, 288]),
                     T(27, 12, "Nomination Committee", [407, 244, 552, 259]), T(27, 13, "A Nayak", [407, 278, 441, 288]), T(27, 14, "Chairman", [506, 278, 545, 288]),
                     T(27, 15, "Securityholders Committee", [224, 414, 358, 428]), T(27, 16, "A K Seth", [224, 447, 259, 458]),
                     T(27, 17, "Chairman", [323, 447, 362, 458]), T(27, 18, "R K Singhi", [224, 488, 266, 499]), T(27, 19, "Secretary", [323, 488, 362, 499]),
                     T(27, 20, "Independent Directors Committee", [407, 414, 531, 428]), T(27, 21, "H Bhargava", [407, 447, 454, 458]),
                     T(27, 22, "Member", [506, 447, 539, 458]), T(27, 23, "P Subrahmanyam", [407, 543, 479, 553]), T(27, 24, "Member", [506, 543, 539, 553]),
                     T(27, 25, "Corporate Management Committee", [51, 564, 226, 584], 12, True),
                     T(27, 26, "Executive Vice President & Company Secretary", [302, 566, 527, 578], 12, True),
                     T(27, 27, "Rajendra Kumar Singhi", [302, 578, 395, 588])]}
    h = lambda k: {"type": "heading", "level": 2, "ids": [f"p27-t{k}"]}               # noqa: E731
    tb = lambda title, rows: {"type": "table", "title_ids": [f"p27-t{title}"], "header_rows": [],      # noqa: E731
                              "rows": [[[f"p27-t{a}"], [f"p27-t{b}"]] for a, b in rows]}
    labelled = {"page": 27, "title_ids": [], "blocks": [
        h(1), {"type": "paragraph", "ids": ["p27-t4"]}, h(5), tb(6, [(7, 8)]), tb(9, [(10, 11)]), tb(12, [(13, 14)]), h(25),
        h(2), {"type": "paragraph", "ids": ["p27-t3"]}, tb(15, [(16, 17), (18, 19)]), tb(20, [(21, 22), (23, 24)]),
        h(26), {"type": "paragraph", "ids": ["p27-t27"]}]}
    lb.blocks_in_their_regions(page, labelled)
    types = [(b["type"], (b.get("ids") or b.get("title_ids") or [None])[0]) for b in labelled["blocks"]]
    assert types.index(("table", "p27-t15")) < types.index(("heading", "p27-t2"))
    assert types.index(("table", "p27-t20")) < types.index(("heading", "p27-t2"))


def test_a_table_of_pictures_only_stays_where_the_labels_read_it():
    # (CMD p13 as labelled: a grid of panels, each captioned by a heading under it; the top panel's
    # picture (a "table" of pictures only) and the bottom right panel's bar table, captioned by
    # "Low penetration ..." with only the page number under that, stay where the labels read them)
    data = json.loads((Path(__file__).parent / "fixtures" / "v2" / "cmd_p13_page.json").read_text())
    page, labelled = data["page"], data["labelled"]
    lb.blocks_in_their_regions(page, labelled)
    order = [(b["type"], (b.get("ids") or b.get("title_ids") or [None])[0]) for b in labelled["blocks"]]
    assert order.index(("table", "p13-i5")) < order.index(("heading", "p13-t26"))
    assert order.index(("table", "p13-d12")) > order.index(("heading", "p13-t28"))


def test_a_table_set_across_both_columns_under_them_stays_where_the_labels_read_it():
    # (BRSR p22: two columns of questions, then the CSR beneficiaries table across the page under
    # both; read after item 6 at the foot of the right column, it stays there, though its first line
    # (and the column rule it holds) stands in the left column's region)
    T = _T
    page = {"page": 22, "width": 595, "height": 842, "images": [],
            "drawings": [{"id": "p22-d1", "bbox": [298, 71, 298.5, 447], "fill": None, "stroke": "#000000", "paths": 1}],
            "text": [T(22, 1, "3. a. Do you have a preferential procurement policy", [51, 68, 287, 80], 9, True),
                     T(22, 2, "The Board-approved Policy", [51, 106, 287, 119]),
                     T(22, 3, "4. Details of the benefits derived", [51, 381, 287, 393], 9, True), T(22, 4, "Nil", [51, 433, 63, 445]),
                     T(22, 5, "5. Details of corrective actions", [309, 68, 544, 80], 9, True), T(22, 6, "Nil", [309, 109, 321, 121]),
                     T(22, 7, "6. Details of beneficiaries of CSR Projects:", [309, 136, 492, 148], 9, True),
                     T(22, 8, "In the social sector, the two most important", [309, 152, 545, 165]),
                     *[T(22, 20 + j, "line of item 6 text", [309, 170 + 25 * j, 545, 182 + 25 * j]) for j in range(10)],
                     T(22, 9, "marginalised groups.", [309, 420, 400, 432]),
                     T(22, 10, "CSR Projects", [50, 465, 200, 475]), T(22, 11, "No. of Beneficiaries", [220, 465, 330, 475]),
                     T(22, 12, "Natural Resources Management", [50, 490, 200, 500]), T(22, 13, "66,870", [220, 490, 330, 500])]}
    h = lambda k: {"type": "heading", "level": 2, "ids": [f"p22-t{k}"]}               # noqa: E731
    p = lambda k: {"type": "paragraph", "ids": [f"p22-t{k}"]}                         # noqa: E731
    tb = {"type": "table", "title_ids": [], "ids": ["p22-d1"], "header_rows": [[["p22-t10"], ["p22-t11"]]],
          "rows": [[["p22-t12"], ["p22-t13"]]]}
    six = {"type": "paragraph", "ids": ["p22-t8"] + [f"p22-t{20 + j}" for j in range(10)]}
    labelled = {"page": 22, "title_ids": [], "blocks": [h(1), p(2), h(3), p(4), h(5), p(6), h(7), six, p(9), tb]}
    lb.blocks_in_their_regions(page, labelled)
    order = [(b["type"], (b.get("ids") or [None])[0]) for b in labelled["blocks"]]
    assert order[-1] == ("table", "p22-d1") and order.index(("paragraph", "p22-t9")) < order.index(("table", "p22-d1"))


def test_a_caption_over_its_own_picture_and_under_an_uncaptioned_one_goes_to_that_one():
    # (the ESG deck's p13 awards: every caption printed under its picture; "Inaugural UNDP-ICC
    # Award" under the e-Choupal plaque (no caption of its own) and over the next row's globe, given
    # to the globe with its own caption: it is the plaque's)
    T, I = _T, _I
    page = {"page": 13, "width": 960, "height": 540, "drawings": [],
            "text": [T(13, 1, "World Business & Development Award", [64, 269, 289, 283]),
                     T(13, 2, "Sustainability Leadership Award, Zurich", [648, 279, 877, 293]),
                     T(13, 3, "Inaugural UNDP-ICC Award", [385, 280, 542, 294]),
                     T(13, 4, "Porter Prize 2017", [87, 479, 287, 493]),
                     T(13, 5, "The Stockholm Challenge Award", [388, 492, 575, 506]),
                     T(13, 6, "Development Gateway Award", [678, 490, 852, 504])],
            "images": [I(13, 24, [150, 116, 202, 259]), I(13, 5, [379, 136, 547, 248]), I(13, 17, [718, 133, 812, 254]),
                       I(13, 28, [106, 340, 268, 454]), I(13, 13, [422, 308, 559, 474]), I(13, 9, [691, 315, 853, 464])]}
    im = lambda k, caps: {"type": "image", "image_kind": "photo", "ids": [f"p13-i{k}"], "caption_ids": [f"p13-t{c}" for c in caps]}  # noqa: E731
    labelled = {"page": 13, "title_ids": [], "blocks": [im(24, [1]), im(5, []), im(17, [2]), im(28, [4]), im(13, [3, 5]), im(9, [6])]}
    assert lb.captions_paired_again(page, labelled) == 1
    assert {b["ids"][0]: b["caption_ids"] for b in labelled["blocks"]} == {
        "p13-i24": ["p13-t1"], "p13-i5": ["p13-t3"], "p13-i17": ["p13-t2"], "p13-i28": ["p13-t4"],
        "p13-i13": ["p13-t5"], "p13-i9": ["p13-t6"]}


def test_two_pictures_side_by_side_read_as_one_are_cut_each_with_its_captions():
    # (the Morgan deck's p12: Nimyle and Nimwash read as one picture under one scrambled caption)
    T, I = _T, _I
    page = {"page": 12, "width": 960, "height": 540, "drawings": [],
            "text": [T(12, 1, "Nimwash", [209, 469, 263, 483]), T(12, 2, "Nimyle", [60, 485, 107, 501]),
                     T(12, 3, "Fruits & Veggie Cleaner;", [168, 486, 304, 500]), T(12, 4, "Nimeasy Dish Wash Gel", [168, 503, 303, 517]),
                     T(12, 5, "Floor Cleaner", [45, 504, 121, 518])],
            "images": [I(12, 2, [19, 328, 104, 469]), I(12, 3, [101, 340, 148, 463]), I(12, 4, [243, 333, 301, 458]),
                       I(12, 5, [177, 329, 236, 458])]}
    labelled = {"page": 12, "title_ids": [], "blocks": [
        {"type": "image", "image_kind": "product_photo", "ids": ["p12-i2", "p12-i3", "p12-i4", "p12-i5"],
         "caption_ids": ["p12-t1", "p12-t2", "p12-t3", "p12-t4", "p12-t5"]}]}
    assert lb.pictures_cut_side_by_side(page, labelled) == 1
    assert [(b["ids"], b["caption_ids"]) for b in labelled["blocks"]] == [
        (["p12-i2", "p12-i3"], ["p12-t2", "p12-t5"]), (["p12-i4", "p12-i5"], ["p12-t1", "p12-t3", "p12-t4"])]


def test_a_caption_under_two_uncaptioned_pictures_touching_side_by_side_makes_them_one_picture():
    # (the Morgan deck's p12: "Aashirvaad Nature's Super Food" under its products, read as two
    # pictures, given to the panel's banner far above: one picture, its caption)
    T, I = _T, _I
    page = {"page": 12, "width": 960, "height": 540, "drawings": [],
            "text": [T(12, 1, "Aashirvaad Nature's Super Food", [374, 225, 586, 241]), T(12, 2, "Organic Atta & Dals", [425, 244, 535, 257]),
                     T(12, 3, "Sunfeast", [541, 306, 598, 322]), T(12, 4, "Aashirvaad", [362, 487, 436, 503]),
                     T(12, 5, "B Natural", [515, 486, 577, 502]), T(12, 6, "Sunbean", [849, 480, 907, 496])],
            "images": [I(12, 34, [368, 86, 584, 127]), I(12, 43, [332, 131, 442, 213]), I(12, 42, [440, 136, 622, 208]),
                       I(12, 35, [335, 268, 516, 300]), I(12, 32, [339, 385, 458, 480]), I(12, 40, [534, 383, 631, 482]),
                       I(12, 30, [837, 387, 921, 478])]}
    im = lambda k, caps: {"type": "image", "image_kind": "product_photo", "ids": [f"p12-i{k}"], "caption_ids": [f"p12-t{c}" for c in caps]}  # noqa: E731
    labelled = {"page": 12, "title_ids": [], "blocks": [im(34, [1, 2]), im(43, []), im(42, []), im(35, [3]), im(32, [4]),
                                                        im(40, [5]), im(30, [6])]}
    lb.captions_paired_again(page, labelled)
    got = {tuple(b["ids"]): b["caption_ids"] for b in labelled["blocks"]}
    assert got[("p12-i43", "p12-i42")] == ["p12-t1", "p12-t2"] and got[("p12-i34",)] == []


def test_a_section_printed_above_a_heading_over_its_column_reads_before_it():
    # (narr p27, as printed: "Non-Executive Directors" and its names at the top of the right column,
    # read after "Board Committees" (set over all the columns under it): they come before it; the
    # committees' tables stay under Board Committees)
    T = _T
    page = {"page": 27, "width": 595, "height": 842, "drawings": [], "images": [],
            "text": [T(27, 1, "Executive Directors", [50, 138, 158, 153], 12, True), T(27, 2, "Non-Executive Directors", [273, 113, 407, 128], 12, True),
                     T(27, 3, "Navin Agarwal", [273, 134, 331, 145]), T(27, 4, "Sumant Bhargavan", [50, 159, 127, 169]),
                     T(27, 5, "Board Committees", [50, 218, 187, 237], 12, True),
                     T(27, 6, "Audit Committee", [50, 243, 139, 258]), T(27, 7, "H Bhargava", [51, 264, 98, 275]), T(27, 8, "Chairman", [150, 264, 189, 275]),
                     T(27, 9, "CSR Committee", [224, 244, 353, 258]), T(27, 10, "S Puri", [224, 277, 248, 288]), T(27, 11, "Chairman", [323, 277, 362, 288]),
                     T(27, 12, "Nomination Committee", [407, 244, 552, 259]), T(27, 13, "A Nayak", [407, 278, 441, 288]), T(27, 14, "Chairman", [506, 278, 545, 288]),
                     T(27, 25, "Corporate Management Committee", [51, 564, 226, 584], 12, True),
                     T(27, 26, "Executive Vice President & Company Secretary", [302, 566, 527, 578], 12, True),
                     T(27, 27, "Rajendra Kumar Singhi", [302, 578, 400, 588])]}
    h = lambda k: {"type": "heading", "level": 2, "ids": [f"p27-t{k}"]}               # noqa: E731
    tb = lambda title, rows: {"type": "table", "title_ids": [f"p27-t{title}"], "header_rows": [],      # noqa: E731
                              "rows": [[[f"p27-t{a}"], [f"p27-t{b}"]] for a, b in rows]}
    labelled = {"page": 27, "title_ids": [], "blocks": [
        h(1), {"type": "paragraph", "ids": ["p27-t4"]}, h(5), tb(6, [(7, 8)]), tb(9, [(10, 11)]), tb(12, [(13, 14)]), h(25),
        h(2), {"type": "paragraph", "ids": ["p27-t3"]}, h(26), {"type": "paragraph", "ids": ["p27-t27"]}]}
    lb.blocks_in_their_regions(page, labelled)
    assert lb.sections_in_print_order(page, labelled) == 1
    order = [(b["type"], (b.get("ids") or b.get("title_ids") or [None])[0]) for b in labelled["blocks"]]
    assert order[:4] == [("heading", "p27-t1"), ("paragraph", "p27-t4"), ("heading", "p27-t2"), ("paragraph", "p27-t3")]
    assert order[4:8] == [("heading", "p27-t5"), ("table", "p27-t6"), ("table", "p27-t9"), ("table", "p27-t12")]


def test_a_section_beside_a_heading_in_another_column_stays_where_it_is_read():
    # (the sustainability report's contents, p2: "Social Stewardship" set at the top of the right
    # column, read after "Environmental Stewardship" low in the left one, whose table stays in its
    # own column; a picture the labels read after it but printed above it, under "Social
    # Stewardship", is no sign of its panel reaching there: the left column is read first)
    T, I = _T, _I
    page = {"page": 2, "width": 1190, "height": 842, "drawings": [],
            "text": [T(2, 1, "Environmental Stewardship", [311, 606, 507, 624], 12, True),
                     T(2, 2, "Environmental Management", [311, 635, 450, 647]), T(2, 3, "69", [520, 635, 539, 647]),
                     T(2, 4, "Social Stewardship", [646, 126, 878, 144], 12, True),
                     T(2, 5, "Sustainable Supply Chain", [646, 170, 800, 182]), T(2, 6, "137", [855, 170, 875, 182])],
            "images": [I(2, 1, [650, 400, 870, 500])]}
    h = lambda k: {"type": "heading", "level": 2, "ids": [f"p2-t{k}"]}               # noqa: E731
    labelled = {"page": 2, "title_ids": [], "blocks": [
        h(1), {"type": "table", "header_rows": [], "rows": [[["p2-t2"], ["p2-t3"]]]},
        {"type": "image", "ids": ["p2-i1"]},
        h(4), {"type": "table", "header_rows": [], "rows": [[["p2-t5"], ["p2-t6"]]]}]}
    before = [dict(b) for b in labelled["blocks"]]
    assert lb.sections_in_print_order(page, labelled) == 0
    assert labelled["blocks"] == before


def _q2_p19_page():
    # (the Q2 FY27 deck's p19, as printed: three rows of product pictures, each caption under its own)
    T, I = _T, _I
    text = [T(19, 6, "Sunfeast Farmlite", [220, 188, 322, 203]), T(19, 7, "Protein Oats & Almonds Cookies", [206, 205, 336, 215]),
            T(19, 10, "Sunrise", [472, 190, 514, 204]), T(19, 11, "Dehati Chicken | Kadai Paneer", [387, 206, 598, 216]),
            T(19, 12, "Engage", [685, 194, 726, 208]), T(19, 13, "Brazilian Maracuja Cognac | Wine", [637, 210, 775, 220]),
            T(19, 8, "Mangaldeep", [843, 193, 916, 207]), T(19, 9, "Temple Sandal Gold", [839, 209, 920, 219]),
            T(19, 14, "Aashirvaad", [253, 356, 318, 370]), T(19, 15, "Dal Paratha | Matar Pudina Paratha", [212, 372, 359, 382]),
            T(19, 18, "Aashirvaad", [638, 362, 703, 377]), T(19, 19, "Uthukuli Ghee", [642, 379, 700, 389]),
            T(19, 16, "Sunfeast Dark Fantasy", [434, 362, 562, 376]), T(19, 17, "Rocky Rolls Brownie Almond", [441, 378, 555, 388]),
            T(19, 20, "Classmate", [814, 364, 873, 378]), T(19, 21, "Twyst", [832, 380, 856, 390]),
            T(19, 24, "Fabelle", [279, 509, 321, 523]), T(19, 25, "The Nav-Ras Collection", [254, 525, 346, 535]),
            T(19, 26, "Sunfeast", [456, 507, 507, 521]), T(19, 27, "25gm Protein Choco Mocha", [426, 523, 538, 533]),
            T(19, 28, "ITC Master Chef", [607, 506, 698, 520]), T(19, 29, "Crunchy Chicken Nuggets", [601, 522, 704, 532])]
    images = [I(19, 4, [178, 78, 365, 173]), I(19, 6, [393, 87, 591, 171]), I(19, 5, [887, 78, 929, 184]),
              I(19, 7, [613, 89, 819, 165]), I(19, 15, [835, 75, 882, 186]), I(19, 18, [186, 234, 298, 350]),
              I(19, 9, [635, 234, 702, 359]), I(19, 8, [432, 231, 561, 360]), I(19, 20, [784, 231, 849, 362]),
              I(19, 21, [843, 234, 909, 364]), I(19, 16, [179, 399, 317, 504]), I(19, 12, [463, 394, 512, 507]),
              I(19, 13, [613, 394, 697, 505])]
    return {"page": 19, "width": 960, "height": 540, "drawings": [], "text": text, "images": images}


def _pic(ids, caps):
    return {"type": "image", "image_kind": "product_photo", "ids": [f"p19-i{k}" for k in ids],
            "caption_ids": [f"p19-t{k}" for k in caps]}


def test_a_caption_set_level_with_its_rows_captions_goes_to_the_picture_over_it():
    # (the Engage caption, set level with the top row's captions and under the Engage picture, was
    # read with the Aashirvaad ghee's under it: the row's captions sit as far under their pictures)
    page = _q2_p19_page()
    labelled = {"page": 19, "title_ids": [], "blocks": [
        _pic([4], [6, 7]), _pic([6], [10, 11]), _pic([7], []), _pic([15], [8, 9]), _pic([18], [14, 15]),
        _pic([8], [16, 17]), _pic([9], [18, 19, 12, 13]), _pic([20, 21], [20, 21]), _pic([16], [24, 25]),
        _pic([12], [26, 27]), _pic([13], [28, 29])]}
    lb.captions_paired_again(page, labelled)
    caps = {tuple(b["ids"]): b.get("caption_ids") for b in labelled["blocks"]}
    assert caps[("p19-i7",)] == ["p19-t12", "p19-t13"] and caps[("p19-i9",)] == ["p19-t18", "p19-t19"]
    assert caps[("p19-i4",)] == ["p19-t6", "p19-t7"] and caps[("p19-i15",)] == ["p19-t8", "p19-t9"]


def test_a_picture_read_with_another_block_goes_to_the_block_whose_caption_is_under_it():
    # (the second Mangaldeep pack, read with Sunrise's packs across the row: Mangaldeep's caption is
    # printed under it, so it is Mangaldeep's picture)
    page = _q2_p19_page()
    labelled = {"page": 19, "title_ids": [], "blocks": [
        _pic([4], [6, 7]), _pic([6, 5], [10, 11]), _pic([7], [12, 13]), _pic([15], [8, 9])]}
    assert lb.pictures_cut_side_by_side(page, labelled) == 1
    ids = [b["ids"] for b in labelled["blocks"]]
    assert ids == [["p19-i4"], ["p19-i6"], ["p19-i7"], ["p19-i15", "p19-i5"]]
    assert labelled["blocks"][1]["caption_ids"] == ["p19-t10", "p19-t11"]


def test_a_picture_read_with_another_whose_caption_is_read_with_the_picture_under_it_gets_that_caption():
    # (the Q2 FY27 deck's p19 as labelled in ITC-Q2-FY27-pages-1-30: the Aashirvaad ghee jar read with
    # Dark Fantasy's pouch (and the Engage caption from the row above), its caption "Aashirvaad /
    # Uthukuli Ghee", printed right under the jar and over the nuggets, read with the nuggets: the jar
    # is a picture of its own with that caption; the Engage caption goes to the Engage picture)
    page = _q2_p19_page()
    labelled = {"page": 19, "title_ids": [], "blocks": [
        _pic([4], [6, 7]), _pic([6, 5], [10, 11]), _pic([7], []), _pic([15], [8, 9]), _pic([18], [14, 15]),
        _pic([9, 8], [12, 13, 16, 17]), _pic([20, 21], [20, 21]), _pic([16], [24, 25]), _pic([12], [26, 27]),
        _pic([13], [18, 19, 28, 29])]}
    assert lb.pictures_cut_side_by_side(page, labelled) == 2
    lb.captions_paired_again(page, labelled)
    caps = {tuple(b["ids"]): b.get("caption_ids") for b in labelled["blocks"]}
    assert caps[("p19-i9",)] == ["p19-t18", "p19-t19"] and caps[("p19-i13",)] == ["p19-t28", "p19-t29"]
    assert caps[("p19-i8",)] == ["p19-t16", "p19-t17"] and caps[("p19-i7",)] == ["p19-t12", "p19-t13"]
    assert caps[("p19-i15", "p19-i5")] == ["p19-t8", "p19-t9"] and caps[("p19-i6",)] == ["p19-t10", "p19-t11"]
    assert sorted(i for b in labelled["blocks"] for i in b["caption_ids"]) == sorted(
        f"p19-t{k}" for k in (6, 7, 10, 11, 12, 13, 8, 9, 14, 15, 16, 17, 18, 19, 20, 21, 24, 25, 26, 27, 28, 29))


def test_a_picture_read_with_another_keeps_out_of_a_caption_under_it_on_a_page_captioned_from_above():
    # (the same row, on a page that sets its captions over its pictures: the caption under the jar and
    # over the nuggets is the nuggets' own; the jar is not cut out to take it)
    T, I = _T, _I
    page = {"page": 5, "width": 960, "height": 540, "drawings": [],
            "text": [T(5, 1, "Pouch", [434, 362, 562, 376]), T(5, 2, "Bottle", [184, 205, 300, 219]),
                     T(5, 3, "Box", [790, 205, 900, 219]), T(5, 4, "Nuggets", [638, 362, 703, 377])],
            "images": [I(5, 8, [432, 231, 561, 360]), I(5, 9, [635, 234, 702, 359]), I(5, 1, [186, 234, 298, 350]),
                       I(5, 2, [784, 231, 909, 364]), I(5, 13, [613, 394, 697, 505])]}
    im = lambda ids, caps: {"type": "image", "image_kind": "product_photo", "ids": [f"p5-i{k}" for k in ids],  # noqa: E731
                            "caption_ids": [f"p5-t{c}" for c in caps]}
    labelled = {"page": 5, "title_ids": [], "blocks": [im([1], [2]), im([9, 8], [1]), im([2], [3]), im([13], [4])]}
    lb.pictures_cut_side_by_side(page, labelled)
    caps = {tuple(b["ids"]): b.get("caption_ids") for b in labelled["blocks"]}
    assert caps[("p5-i13",)] == ["p5-t4"] and ("p5-i9",) not in caps


def test_headings_printed_under_their_panels_are_those_panels_captions():
    # (CMD p13 as labelled: a grid of panels, each captioned by a pill under it; the labels read the
    # captions as headings, so each read as the title of the panel after it. Each heading right under
    # a panel becomes its caption, read right after it; "Low penetration and per capita usage", under
    # the % Penetration panel and the per-capita chart side by side, after the later of them)
    data = json.loads((Path(__file__).parent / "fixtures" / "v2" / "cmd_p13_page.json").read_text())
    page, labelled = data["page"], data["labelled"]
    assert lb.headings_under_panels(page, labelled) == 4
    order = [(b["type"], (b.get("ids") or b.get("title_ids") or [None])[0]) for b in labelled["blocks"]]
    for panel, caption in ((("table", "p13-d1"), "p13-t27"), (("table", "p13-i5"), "p13-t26"),
                           (("diagram", "p13-i7"), "p13-t44"), (("table", "p13-d12"), "p13-t28")):
        assert order[order.index(panel) + 1] == ("caption", caption)
    assert not any(t == "heading" for t, i in order if i != "p13-t2")



def test_the_captions_under_their_panels_are_read_after_them_through_the_whole_finish():
    # (CMD p13 as labelled, through every finish step: each pill under a panel read right after it;
    # the % Penetration table and the per-capita chart printed right of it are read left to right,
    # then the pill under both)
    data = json.loads((Path(__file__).parent / "fixtures" / "v2" / "cmd_p13_page.json").read_text())
    page, labelled = data["page"], data["labelled"]
    lb.finish(labelled, page)
    order = [(b["type"], (b.get("ids") or b.get("title_ids") or [None])[0]) for b in labelled["blocks"]]
    for panel, caption in ((("table", "p13-d1"), "p13-t27"), (("table", "p13-i5"), "p13-t26"),
                           (("diagram", "p13-i7"), "p13-t44")):
        assert order[order.index(panel) + 1] == ("caption", caption)
    at = order.index(("table", "p13-d12"))
    assert order[at + 1][0] == "chart" and order[at + 2] == ("caption", "p13-t28")


def _cmd_framed_plot():
    data = json.loads((Path(__file__).parent / "fixtures" / "v2" / "cmd_p13_page.json").read_text())
    labelled = data["labelled"]
    diagram = next(b for b in labelled["blocks"] if b["type"] == "diagram")
    chart = next(b for b in labelled["blocks"] if b.get("title_ids") == ["p13-t24"])
    # The saved focused chart read recognizes the four points. Its bars, axes and printed lines
    # were read as part of the image-based diagram above it in the page read.
    diagram["nodes"] = [[f"p13-t{i}"] for i in range(16, 24)]
    chart["points"] = [{"label": name, "value": value, "value_id": None, "confirmed_by_second_read": True}
                       for name, value in zip(("India", "Indonesia", "China", "Philippines"), ("X", "2X", "4X", "5x"))]
    return data["page"], labelled, diagram, chart


def test_a_chart_whose_printed_plot_was_assigned_to_a_neighbor_keeps_its_artwork_and_point_sources():
    page, labelled, diagram, chart = _cmd_framed_plot()
    lb.finish(labelled, page)
    assert set(lb.block_ids(diagram)) == {"p13-i7", "p13-i8", "p13-d18", "p13-d22"}
    assert set(lb.block_ids(chart)) == ({f"p13-t{i}" for i in range(16, 25)}
                                       | {"p13-d9", "p13-d10", "p13-d11", "p13-d13"})
    assert [point["value_id"] for point in chart["points"]] == [f"p13-t{i}" for i in range(16, 20)]
    penetration = next(b for b in labelled["blocks"] if "p13-t43" in lb.block_ids(b))
    assert labelled["blocks"].index(chart) == labelled["blocks"].index(penetration) + 1
    assert lb.charts_reclaim_framed_plot(page, labelled) == 0


def test_a_partial_value_match_or_a_frame_containing_the_diagram_picture_keeps_the_original_owners():
    for mismatch in ("value", "picture"):
        page, labelled, diagram, chart = _cmd_framed_plot()
        if mismatch == "value":
            chart["points"][0]["value"] = "a different reading"
        else:
            next(im for im in page["images"] if im["id"] == "p13-i7")["bbox"] = [690, 372, 890, 451]
        before = lb.block_ids(diagram)
        lb.finish(labelled, page)
        assert set(lb.block_ids(diagram)) == set(before)
        assert set(lb.block_ids(chart)) == {"p13-t24"}


def test_a_heading_under_a_panel_that_heads_lines_of_its_own_stays_a_heading():
    # (a slide of charts captioned from below, and a heading under one of them over a paragraph of
    # its own: it heads that paragraph, it is no caption)
    T, n = _T, 5
    page = {"page": n, "width": 960, "height": 540, "drawings": [],
            "images": [_I(n, 1, [40, 60, 300, 200]), _I(n, 2, [340, 60, 600, 200]), _I(n, 3, [640, 60, 900, 200])],
            "text": [T(n, 1, "Slide title", [40, 10, 500, 40], 24, True),
                     T(n, 2, "Sales by year", [60, 206, 280, 220], 14, True), T(n, 3, "Sales by region", [360, 206, 580, 220], 14, True),
                     T(n, 4, "Outlook", [660, 206, 880, 220], 14, True),
                     T(n, 5, "Demand stays firm through the year.", [660, 224, 880, 236])]}
    labelled = {"page": n, "title_ids": ["p5-t1"], "blocks": [
        {"type": "heading", "level": 1, "ids": ["p5-t1"]},
        {"type": "chart", "ids": ["p5-i1"], "title_ids": ["p5-t2"]}, {"type": "chart", "ids": ["p5-i2"], "title_ids": ["p5-t3"]},
        {"type": "image", "ids": ["p5-i3"], "caption_ids": []},
        {"type": "heading", "level": 2, "ids": ["p5-t4"]}, {"type": "paragraph", "ids": ["p5-t5"]}]}
    assert lb.headings_under_panels(page, labelled) == 0
    assert [b["type"] for b in labelled["blocks"]] == ["heading", "chart", "chart", "image", "heading", "paragraph"]



def test_a_heading_under_a_captioned_panel_or_reaching_past_it_heads_what_follows():
    # (the narrative's p9 and p21, pages that caption their pictures from below: section bars set right
    # under a picture. Under a picture whose own caption already stands under it ("Accessible Chocolate
    # Indulgence" and "Homecare" under the spice strip and its caption), or reaching out past the
    # picture's sides ("Creating superior ..." under the lab photo), each heads the pictures under it)
    T, n = _T, 9
    page = {"page": n, "width": 595, "height": 842, "drawings": [],
            "images": [_I(n, 1, [45, 544, 555, 604]), _I(n, 2, [58, 674, 236, 751]), _I(n, 3, [341, 661, 481, 750])],
            "text": [T(n, 1, "Portfolios Developed for the Future", [40, 85, 348, 114], 24, True),
                     T(n, 2, "Developing spice mixes catering to regional flavours", [187, 607, 400, 621], 9, True),
                     T(n, 3, "Accessible Chocolate Indulgence", [49, 628, 237, 647], 14, True),
                     T(n, 4, "Homecare", [296, 628, 355, 647], 14, True),
                     T(n, 5, "Chocolates, molten chocolates, eclairs, wafers", [53, 759, 252, 773], 9),
                     T(n, 6, "Kitchen cleaner and Vegetable & fruit wash", [309, 759, 525, 773], 9)]}
    labelled = {"page": n, "title_ids": ["p9-t1"], "blocks": [
        {"type": "heading", "level": 1, "ids": ["p9-t1"]},
        {"type": "image", "ids": ["p9-i1"], "caption_ids": ["p9-t2"]},
        {"type": "heading", "level": 2, "ids": ["p9-t3"]}, {"type": "heading", "level": 2, "ids": ["p9-t4"]},
        {"type": "image", "ids": ["p9-i2"], "caption_ids": ["p9-t5"]}, {"type": "image", "ids": ["p9-i3"], "caption_ids": ["p9-t6"]}]}
    assert lb.headings_under_panels(page, labelled) == 0
    assert [b["type"] for b in labelled["blocks"]] == ["heading", "image", "heading", "heading", "image", "image"]
    n = 21
    page = {"page": n, "width": 595, "height": 842, "drawings": [],
            "images": [_I(n, 1, [216, 239, 549, 373]), _I(n, 2, [75, 417, 147, 487]), _I(n, 3, [251, 410, 319, 489]),
                       _I(n, 4, [408, 440, 459, 486])],
            "text": [T(n, 1, "Creating superior and differentiated products for the consumer", [52, 379, 443, 399], 14, True),
                     T(n, 2, "Right Shift: Jaggery cookies", [69, 489, 166, 501], 9),
                     T(n, 3, "Aashirvaad Besan: Specially", [237, 492, 337, 504], 9),
                     T(n, 4, "Mangaldeep: Lo Smoke", [411, 489, 495, 501], 9)]}
    labelled = {"page": n, "title_ids": [], "blocks": [
        {"type": "image", "ids": ["p21-i1"], "caption_ids": []}, {"type": "heading", "level": 2, "ids": ["p21-t1"]},
        {"type": "image", "ids": ["p21-i2"], "caption_ids": ["p21-t2"]}, {"type": "image", "ids": ["p21-i3"], "caption_ids": ["p21-t3"]},
        {"type": "image", "ids": ["p21-i4"], "caption_ids": ["p21-t4"]}]}
    assert lb.headings_under_panels(page, labelled) == 0
    assert [b["type"] for b in labelled["blocks"]] == ["image", "heading", "image", "image", "image"]

def test_signatories_set_side_by_side_in_one_paragraph_are_read_column_by_column():
    # the address on the left, "For and on behalf of the Board" over two signatories, each one's
    # "Sd/-", title and DIN right-aligned under each other: one paragraph read across the rows ->
    # a paragraph per column (the address parted from the date and place by its gap)
    t = lambda k, s, x0, y0, x1: _T(6, k, s, [x0, y0, x1, y0 + 9], 7.92)  # noqa: E731
    page = {"page": 6, "width": 612, "height": 792, "images": [], "drawings": [], "text": [
        t(21, "Registered Office :", 30, 359, 96), t(22, "Virginia House, 37 J.L. Nehru Road,", 30, 369, 158),
        t(23, "Kolkata 700 071, India", 30, 378, 109), t(24, "Dated : 2nd November, 2026", 30, 398, 132),
        t(25, "Place : Bengaluru, India", 30, 408, 115), t(43, "For and on behalf of the Board", 344, 369, 452),
        t(26, "Sd/-", 379, 408, 394), t(27, "Sd/-", 512, 408, 526),
        t(44, "Director & Chief Financial Officer", 283, 418, 394), t(45, "Chairman & Managing Director", 422, 418, 526),
        t(46, "(DIN: 01804345)", 338, 427, 394), t(47, "(DIN: 00280529)", 470, 427, 526)]}
    ids = [f"p6-t{k}" for k in (21, 22, 23, 24, 25, 43, 26, 27, 44, 45, 46, 47)]
    labelled = {"page": 6, "title_ids": [], "blocks": [{"type": "paragraph", "ids": ids}]}
    assert lb.side_by_side_stacks(page, labelled) == 4
    assert [b["ids"] for b in labelled["blocks"]] == [
        ["p6-t21", "p6-t22", "p6-t23"], ["p6-t24", "p6-t25"], ["p6-t43"],
        ["p6-t26", "p6-t44", "p6-t46"], ["p6-t27", "p6-t45", "p6-t47"]]
    # (labels beside their values, the values right-aligned: one stack only, the paragraph stays)
    v = lambda k, s, x0, y0, x1: _T(7, k, s, [x0, y0, x1, y0 + 9], 8)  # noqa: E731
    page2 = {"page": 7, "width": 612, "height": 792, "images": [], "drawings": [], "text": [
        v(1, "Revenue from operations", 30, 100, 150), v(2, "Rs. 12,345 crore", 400, 100, 480),
        v(3, "Profit before tax", 30, 112, 110), v(4, "Rs. 5,432 crore", 405, 112, 480),
        v(5, "Earnings per share", 30, 124, 120), v(6, "Rs. 4.12 each", 412, 124, 480)]}
    one = {"type": "paragraph", "ids": [f"p7-t{k}" for k in range(1, 7)]}
    labelled2 = {"page": 7, "title_ids": [], "blocks": [one]}
    assert lb.side_by_side_stacks(page2, labelled2) == 0 and labelled2["blocks"] == [one]


def test_column_headings_read_after_their_tiles_go_over_them():
    # an infographic's columns, each a heading printed over its tiles, read tile-first (each column's
    # heading after its tiles, a logo of the title bar between): each heading goes before its own tiles;
    # the page's title stays where it is
    t = lambda k, s, box: _T(25, k, s, box)  # noqa: E731
    page = {"page": 25, "width": 960, "height": 540, "drawings": [],
            "images": [{"id": "p25-i1", "bbox": [882, 0, 960, 85]}],
            "text": [t(1, "ITC: A Global Exemplar", [10, 45, 210, 62]),
                     t(2, "Action on Climate Change", [25, 97, 150, 125]), t(3, "41.2% Energy", [25, 130, 150, 330]),
                     t(4, "Water Security for All", [180, 97, 300, 125]), t(5, "40 million kl", [180, 130, 300, 330]),
                     t(6, "Sustainable Livelihoods", [640, 105, 760, 135]), t(7, "6 million", [640, 145, 760, 330])]}
    blk = lambda typ, *ks: {"type": typ, "ids": [f"p25-t{k}" for k in ks]}  # noqa: E731
    logo = {"type": "image", "ids": ["p25-i1"]}
    labelled = {"page": 25, "title_ids": ["p25-t1"], "blocks": [
        blk("heading", 1), blk("kpi_tiles", 3), logo, blk("heading", 2), blk("kpi_tiles", 5), blk("heading", 4),
        blk("kpi_tiles", 7), blk("heading", 6)]}
    assert lb.headings_over_their_blocks(page, labelled) == 3
    assert [b["ids"] for b in labelled["blocks"]] == [
        ["p25-t1"], ["p25-t2"], ["p25-t3"], ["p25-i1"], ["p25-t4"], ["p25-t5"], ["p25-t6"], ["p25-t7"]]
    # (a heading read after a block printed beside it, or under it, or after a block that has its own
    # heading over it already, stays where it is read)
    page2 = {"page": 26, "width": 960, "height": 540, "drawings": [], "images": [], "text": [
        _T(26, 1, "Overview", [25, 97, 300, 125]), _T(26, 2, "Our year in brief", [25, 130, 300, 330]),
        _T(26, 3, "Outlook", [25, 340, 300, 360]), _T(26, 4, "Markets", [400, 97, 700, 125]),
        _T(26, 5, "Exports doubled", [25, 370, 300, 420]), _T(26, 6, "Footnote heading", [25, 80, 300, 92]),
        _T(26, 7, "Closing", [25, 430, 300, 445])]}
    b = lambda typ, *ks: {"type": typ, "ids": [f"p26-t{k}" for k in ks]}  # noqa: E731
    keep = [b("heading", 1), b("paragraph", 2), b("heading", 6), b("heading", 3), b("paragraph", 5), b("heading", 4), b("heading", 7)]
    labelled2 = {"page": 26, "title_ids": [], "blocks": [dict(x) for x in keep]}
    assert lb.headings_over_their_blocks(page2, labelled2) == 0 and labelled2["blocks"] == keep


def test_the_rows_call_says_a_wrapped_row_label_is_one_row_and_a_wrapped_column_header_one_column():
    """Gemini itself is told, in the table-rows call (ROWS_PROMPT), what the code enforces after it:
    a row label printed over several lines is ONE row (its values on that row), a column header
    printed over several lines is ONE column header, while each printed item stays a row of its own;
    worded as a general rule (no document's or company's own words). The page read's prompt is left
    as it was: a change there would read every page again (new requests, new seeds), tables or not."""
    import re
    low = lb.ROWS_PROMPT.lower()
    assert "a row label printed over several lines is one row, with its values on that one row" in low
    assert "a column header printed over several lines is one column header" in low
    assert "each printed item (such as a), b), (i), (ii)) is its own row" in low
    assert "a label wrapped onto two lines is one row." in lb.PROMPT.lower()
    assert not re.search(r"\bITC\b", lb.ROWS_PROMPT)

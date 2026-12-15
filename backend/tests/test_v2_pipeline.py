"""v2 in the app (PIPELINE_V2): the setting switches the build path; a v2 document is drawn by the
v2 renderer and checked by today's checks plus the v2 review items; Step 1's confirm works on a
value read off a chart's picture. No network: the model is a fake behind the provider's HTTP call.
"""

from __future__ import annotations

import io
import json
import re
import uuid

import pytest
from sqlalchemy import text

from app import db, storage
from app.config import get_settings
from app.reports import extraction_key
from app.tenancy import system_context, worker_context
from app.v2 import build as v2build
from app.v2 import label as lb
from tests.test_pipeline_e2e import META, admin_client, drain  # noqa: F401 - admin_client is a fixture

TITLES = ("Quarterly Highlights", "Segment Revenue", "Segment Revenue")


def _pdf() -> bytes:
    """Three pages: a titled page with a paragraph and a bar chart whose values are printed nowhere
    (they can only be read off the picture); a titled page with a small table; the same title again,
    set lower (it carries the topic on)."""
    from reportlab.lib.pagesizes import landscape, A4
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(A4))
    W, H = landscape(A4)
    c.setFont("Helvetica-Bold", 22)
    c.drawString(40, H - 60, TITLES[0])
    c.setFont("Helvetica", 11)
    c.drawString(40, H - 95, "Revenue grew 12.4% to Rs.1,234.56 crore in the quarter.")
    c.setFillColorRGB(0.2, 0.4, 0.7)
    for k, h in enumerate((120, 150, 90)):
        c.rect(420 + k * 70, 120, 40, h, fill=1, stroke=0)
    c.setFillColorRGB(0, 0, 0)
    c.showPage()
    for n in (1, 2):
        top = 60 + 60 * (n - 1)              # (the title again, set lower: no running header)
        c.setFont("Helvetica-Bold", 22)
        c.drawString(40, H - top, TITLES[n])
        c.setFont("Helvetica", 11)
        y = H - top - 50
        for label, a, b in (("Consumer", "812.40", "760.15"), ("Industrial", "422.16", "401.90")):
            c.drawString(40, y, label)
            c.drawRightString(330, y, a)
            c.drawRightString(430, y, b)
            y -= 20
        c.showPage()
    c.save()
    return buf.getvalue()


def _lines(body: dict) -> list[tuple[str, str]]:
    """(id, text) of every piece the request lists ("p1-t1 | box | size | style | text")."""
    txt = "\n".join(p.get("text", "") for p in body["messages"][0]["content"] if p.get("type") == "text")
    out = []
    for ln in txt.splitlines():
        m = re.match(r"^(p\d+-[tid]\d+) \| (.*)$", ln)
        if m:
            out.append((m.group(1), m.group(2).rsplit(" | ", 1)[-1]))
    return out


def _fake_answer(body: dict) -> dict:
    if "contents" in body:                # Google's own API (the fallback provider)
        props = body["generationConfig"]["responseSchema"]["properties"]
        body = {"messages": [{"content": [{"type": "text", "text": p["text"]} for p in body["contents"][0]["parts"]
                                          if "text" in p]}]}
    else:
        props = body["response_format"]["json_schema"]["schema"]["properties"]
    pieces = _lines(body)
    if "charts" in props:                 # a chart's close reading: values printed nowhere
        return {"charts": [{"title_ids": [], "title": "", "chart_kind": "bar_vertical", "description": "", "unit": "",
                            "series": ["FY26"], "values_printed": False,
                            "points": [{"label": "North", "series": "FY26", "value": "12.5", "value_id": None},
                                       {"label": "South", "series": "FY26", "value": "15.0", "value_id": None}],
                            "label_ids": [], "note_ids": [], "piece_ids": []}]}
    if "assign" in props:
        return {"assign": []}
    texts = [(i, t) for i, t in pieces if "-t" in i]
    shapes = [i for i, _ in pieces if "-d" in i]
    images = [i for i, _ in pieces if "-i" in i]
    blocks: list[dict] = [{"type": "paragraph", "ids": [i]} for i, _ in texts[1:]]
    if shapes:
        blocks.append({"type": "chart", "chart_kind": "bar_vertical", "description": "", "title_ids": [], "ids": shapes})
    blocks += [{"type": "image", "image_kind": "photo", "description": "", "ids": [i], "caption_ids": []} for i in images]
    return {"page_title": texts[0][1] if texts else "", "title_ids": [texts[0][0]] if texts else [],
            "page_role": "content", "blocks": blocks}


class FakeModel:
    """Stands in for GMI's chat-completions endpoint: counts requests, answers from the request."""

    def __init__(self) -> None:
        self.requests: list[dict] = []

    def __call__(self, url: str, body: dict, headers: dict, timeout: float = 300) -> dict:
        assert url.endswith("/chat/completions") and headers["Authorization"] == "Bearer test-key"
        self.requests.append(body)
        return {"model": body["model"], "choices": [{"message": {"content": json.dumps(_fake_answer(body))},
                                                     "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 200}}


@pytest.fixture
def v2_on(monkeypatch, tmp_path):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "pipeline_v2", True)
    monkeypatch.setattr(cfg, "v2_provider", "gmi")
    monkeypatch.setattr(cfg, "gmi_api_key", "test-key")
    monkeypatch.setattr(cfg, "gmi_model", "fake/model-1")
    monkeypatch.setattr(cfg, "v2_cache_dir", str(tmp_path / "cache"))
    fake = FakeModel()
    monkeypatch.setattr(lb, "_http", fake)
    v2build._dead.clear()                    # (a provider marked as refusing in another test)
    yield fake
    v2build._dead.clear()


def _create(client, t, data: bytes, **meta) -> tuple[str, str]:
    ins = client.post(f"/api/tenants/{t.id}/reports/inspect", files={"file": ("deck.pdf", data, "application/pdf")})
    assert ins.status_code == 200, ins.text
    body = ins.json()
    credits = next(o["max_credits"] for o in body["build_options"]["options"] if o["mode"] == "layout")
    r = client.post(f"/api/tenants/{t.id}/reports/create", json={
        "source_file_id": body["source_file_id"], **{**META, **meta}, "build_mode": "layout", "credits_shown": credits})
    assert r.status_code == 201, r.text
    return r.json()["report_id"], r.json()["version"]["id"]


def _base(t, rid, vid) -> str:
    return f"/api/tenants/{t.id}/reports/{rid}/versions/{vid}"


def test_setting_off_builds_the_current_way(admin_client, monkeypatch):  # noqa: F811
    client, t, _ = admin_client
    monkeypatch.setattr(get_settings(), "pipeline_v2", False)
    rid, vid = _create(client, t, _pdf())
    drain()
    schema = client.get(_base(t, rid, vid) + "/schema").json()
    assert schema["schema_version"].startswith("1.")


def test_setting_on_reads_labels_assembles_renders_and_checks(admin_client, v2_on):  # noqa: F811
    client, t, _ = admin_client
    rid, vid = _create(client, t, _pdf())
    drain()
    v = client.get(_base(t, rid, vid)).json()
    assert v["status"] in ("needs_review", "validation_issues"), v
    assert [j["kind"] for j in v["jobs"]][:3] == ["pipeline.extract", "pipeline.render", "pipeline.validate"]
    schema = client.get(_base(t, rid, vid) + "/schema").json()
    assert schema["schema_version"] == "2.0"
    # one model call per page, and one close reading per chart; sent as GMI's API takes them
    props = [b["response_format"]["json_schema"]["schema"]["properties"] for b in v2_on.requests]
    # (a page with a figure may be read twice, for a tie-break: at least one call per page)
    assert sum("page_title" in p for p in props) >= 3 and sum("charts" in p for p in props) >= 1
    assert all(b["model"] == "fake/model-1" and b["temperature"] == 0 for b in v2_on.requests)
    # one section per new title; the repeated title joins the section before
    assert [s["pages"] for s in schema["sections"]] == [[1], [2, 3]]
    assert [s["heading_text"] for s in schema["sections"]] == list(TITLES[:2])
    raws = {f["raw"] for f in schema["figures"].values()}
    assert {"12.4%", "812.40", "401.90"} <= raws and any("1,234.56" in r for r in raws)
    pics = [f for f in schema["figures"].values() if f["method"] == "picture"]
    assert {f["raw"] for f in pics} >= {"12.5", "15.0"}

    # the artifact: labelled pages with their pieces, the verify report, times and use
    art = json.loads(storage.get(worker_context(t.id), extraction_key(uuid.UUID(vid))))
    assert art["pipeline_version"] == "v2" and [p["page"] for p in art["pages"]] == [1, 2, 3]
    assert len(art["v2"]["labelled"]) == 3 and art["v2"]["labelled"][0]["pieces"]["text"]
    assert {c["key"] for c in art["v2"]["verify"]["checks"]} >= {"pages", "ids", "words", "charts", "tables", "own_title"}
    assert set(art["v2"]["timing"]) == {"read_seconds", "label_seconds", "assemble_seconds", "verify_seconds"}
    n = len(v2_on.requests)
    assert art["v2"]["usage"]["calls"] == n and art["v2"]["usage"]["tokens_in"] == 1000 * n

    # the build's model, tokens and seconds are in the AI usage ledger (the Credits page)
    with db.session(system_context()) as s:
        rows = s.execute(text("SELECT feature, provider, model, input_tokens, output_tokens, seconds FROM ai_usage "
                              "WHERE version_id = :v"), {"v": vid}).all()
    assert len(rows) == 1
    feature, provider, model, tin, tout, secs = rows[0]
    assert (feature, provider, model, tin, tout) == ("v2_read", "gmi", "fake/model-1", 1000 * n, 200 * n)
    assert secs is not None and float(secs) >= 0

    # the web page: the v2 edition, its chart drawn from the data, no AI layout
    page = client.get(_base(t, rid, vid) + "/preview/")
    assert page.status_code == 200
    site = page.text + "".join(client.get(_base(t, rid, vid) + "/preview/" + p).text
                               for p in set(re.findall(r'href="[^"]*?/(segment-revenue/)"', page.text)))
    assert "Quarterly Highlights" in site and "812.40" in site
    # the chart is there: cut as the PDF prints it, or drawn, or its values as figures
    assert "<svg" in site or "cuts/" in site or any(f'data-fig="{f["id"]}"' in site for f in pics)

    # Step 1: a value read off the picture is a review item (a note), tied to its figure
    issues = client.get(_base(t, rid, vid) + "/issues").json()["issues"]
    picture = [i for i in issues if i["fid"] and i["figure"] and i["figure"]["method"] == "picture"]
    assert picture and all(i["severity"] == "warning" and i["check"] == "low_confidence" for i in picture)
    assert all(i["bbox"] and i["page"] == 1 for i in picture)
    assert not [i for i in issues if i["check"] == "schema"]
    # (the web page check runs on the v2 page: test_v2_web_page_numbers_are_all_figures)

    # ... confirmed by a person, it is resolved and stays resolved after the rebuild and re-check
    first = picture[0]
    r = client.post(_base(t, rid, vid) + f"/issues/{first['id']}/resolve", json={"action": "confirm"})
    assert r.status_code == 200, r.text
    drain()
    schema = client.get(_base(t, rid, vid) + "/schema").json()
    assert schema["figures"][first["fid"]]["review"]["action"] == "confirm"
    after = client.get(_base(t, rid, vid) + "/issues").json()["issues"]
    mine = [i for i in after if i["fid"] == first["fid"]]
    assert mine and all(i["status"] == "resolved" for i in mine)


# ------------------------------------------------------------------ pure: no database


def _doc(sections: list[dict], pages: list[dict], figures: dict | None = None) -> dict:
    return {"schema_version": "2.0", "metadata": {"source_pdf": {"page_count": len(pages)}},
            "pages": pages, "sections": sections, "figures": figures or {}}


def test_a_page_under_another_pages_title_blocks():
    pages = [{"page": 1, "title": "Alpha", "title_ids": ["p1-t1"]},
             {"page": 2, "title": "Beta", "title_ids": ["p2-t1"]},
             {"page": 3, "title": "Beta", "title_ids": ["p3-t1"]}]
    secs = [{"id": "s1", "pages": [1, 2], "heading_ids": ["p1-t1"], "heading_text": "Alpha", "blocks": []},
            {"id": "s2", "pages": [3], "heading_ids": ["p3-t1"], "heading_text": "Beta", "blocks": []}]
    found = v2build.review_items(_doc(secs, pages), None)
    assert [(i.check, i.severity, i.page, i.section_id) for i in found] == [("completeness", "blocking", 2, "s1")]
    assert "under “Alpha” from page 1" in found[0].message
    # the same title again carries the topic on: nothing to decide
    pages[1]["title"] = "Alpha"
    assert v2build.review_items(_doc(secs, pages), None) == []


def test_verify_findings_become_review_items():
    report = {"per_page": [{"page": 1, "section_ids": ["s1"], "problems": [], "ids": {}, "title_ok": True},
                           {"page": 3, "section_ids": ["s1"], "problems": ["content under page 1's title"], "ids": {},
                            "title_ok": True},
                           {"page": 2, "section_ids": [], "problems": ["in no section", "3 word problem(s)"],
                            "ids": {"missing": 2, "doubled": 0}, "title_ok": False}],
              "per_table": [{"table": "s1b2", "pages": [1], "cells": 8, "untraced": ["p1-t9"]}],
              "per_chart": [{"chart": "s1b3", "page": 1, "mismatches": [
                  "s1b3 (page 1) A/B: value “1” but p1-t4 prints “2”; traced to p1-t5",
                  "s1b3 (page 1) A/B: value “3” but p1-t6 prints “4”"]}]}
    secs = [{"id": "s1", "pages": [1, 2, 3], "heading_ids": [], "heading_text": "One", "blocks": []}]
    found = v2build.review_items(_doc(secs, [{"page": 1}, {"page": 2}, {"page": 3}]),
                                 {"v2": {"verify": report, "failed_pages": [2]}})
    got = sorted((i.check, i.severity, i.page) for i in found)
    assert got == sorted([("completeness", "blocking", 2), ("completeness", "blocking", 2), ("completeness", "blocking", 2),
                          ("completeness", "warning", 2), ("traceability", "blocking", 1), ("traceability", "blocking", 1),
                          ("completeness", "blocking", 2), ("completeness", "blocking", 3)])
    assert any(i.page == 3 and "under “One” from page 1" in i.message for i in found)
    chart = next(i for i in found if i.message.startswith("Chart"))
    assert "1 value(s)" in chart.message        # the re-traced one is not a finding


def test_a_v2_document_renders_with_its_page_map():
    from pathlib import Path

    from app.render import theme as theming
    fix = Path(__file__).parent / "fixtures" / "v2"
    doc = json.loads((fix / "deck.json").read_text())
    images = {f"images/{p.name}": p.read_bytes() for p in (fix / "images").glob("*.png")}
    assert v2build.is_v2(doc) and not v2build.is_v2({"schema_version": "1.0"})
    files, pmap = v2build.render_v2(doc, theme=theming.validate({}), disclaimer=None, logo_src=None, images=images)
    assert any(k.endswith("index.html") for k in files) and any(k.endswith("report.md") for k in files)
    count = doc["metadata"]["source_pdf"]["page_count"]
    assert [e["page"] for e in pmap] == list(range(1, count + 1))
    assert {e["shown"] for e in pmap} <= {"text", "none", "cover"}
    # every picture the page shows is in the bundle
    assert all(any(k.endswith(key) for k in files) for key in v2build.picture_keys(doc) if key in images)


def test_provider_comes_from_the_settings(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "v2_provider", "")
    monkeypatch.setattr(cfg, "gmi_api_key", "k1")
    monkeypatch.setattr(cfg, "gmi_base_url", "https://example.invalid/v1/")
    monkeypatch.setattr(cfg, "gmi_model", "")
    p = v2build.provider_from_settings()
    assert (p.name, p.model, p.base, p.in_flight) == ("gmi", "google/" + lb.DEFAULT_MODEL, "https://example.invalid/v1",
                                                       lb.IN_FLIGHT["gmi"])
    assert "k1" not in repr(p)                          # the key never shows in a log line
    monkeypatch.setattr(cfg, "gmi_api_key", None)
    monkeypatch.setattr(cfg, "gemini_api_key", "k2")
    assert v2build.provider_from_settings().name == "gemini"
    monkeypatch.setattr(cfg, "gemini_api_key", None)
    assert v2build.provider_from_settings() is None
    from app.ai_usage import usd_for
    monkeypatch.setattr(cfg, "gmi_price_in_per_m", 1.0)
    monkeypatch.setattr(cfg, "gmi_price_out_per_m", 2.0)
    assert usd_for("gmi", 1_000_000, 1_000_000) == pytest.approx(3.0)


def test_v2_web_page_numbers_are_all_figures(admin_client, v2_on):  # noqa: F811
    """The web page check (no number on the page that isn't a figure, character for character)
    holds on the v2 edition too; its findings can't be waived, so they would block publishing."""
    client, t, _ = admin_client
    rid, vid = _create(client, t, _pdf())
    drain()
    issues = client.get(_base(t, rid, vid) + "/issues").json()["issues"]
    assert not [(i["message"], i["actual"]) for i in issues if i["check"] == "rendered_page"], \
        [(i["message"][-60:], i["actual"]) for i in issues if i["check"] == "rendered_page"][:12]


class Flaky(FakeModel):
    """GMI answers page 2 with something that isn't JSON; Google's API answers everything."""

    def __init__(self) -> None:
        super().__init__()
        self.google = 0

    def __call__(self, url: str, body: dict, headers: dict, timeout: float = 300) -> dict:
        if "chat/completions" not in url:
            assert headers.get("x-goog-api-key") == "g-key"
            self.google += 1
            ans = _fake_answer(body)
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(ans)}]}, "finishReason": "STOP"}],
                    "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5}}
        text_ = "\n".join(p.get("text", "") for p in body["messages"][0]["content"] if p.get("type") == "text")
        if "PAGE 2 of" in text_ and "page_title" in body["response_format"]["json_schema"]["schema"]["properties"]:
            self.requests.append(body)
            return {"model": body["model"], "choices": [{"message": {"content": "{not json"}, "finish_reason": "length"}],
                    "usage": {"prompt_tokens": 1000, "completion_tokens": 200}}
        return super().__call__(url, body, headers, timeout)


def test_a_page_the_model_cant_read_goes_to_the_fallback_provider(admin_client, v2_on, monkeypatch):  # noqa: F811
    client, t, _ = admin_client
    flaky = Flaky()
    monkeypatch.setattr(lb, "_http", flaky)
    monkeypatch.setattr(get_settings(), "gemini_api_key", "g-key")
    rid, vid = _create(client, t, _pdf())
    drain()
    art = json.loads(storage.get(worker_context(t.id), extraction_key(uuid.UUID(vid))))
    assert flaky.google >= 1, (art["v2"]["failed_pages"], [lp["meta"].get("error") for lp in art["v2"]["labelled"]],
                               len(flaky.requests))
    schema = client.get(_base(t, rid, vid) + "/schema").json()
    assert schema["schema_version"] == "2.0"
    assert [s["heading_text"] for s in schema["sections"]][:2] == list(TITLES[:2])
    art = json.loads(storage.get(worker_context(t.id), extraction_key(uuid.UUID(vid))))
    assert art["v2"]["failed_pages"] == []
    used = [r["provider"] for r in art["v2"]["usage"]["by_provider"]] + \
        [r["provider"] for r in (art["v2"].get("usage_fallback") or {}).get("by_provider") or []]
    assert "gemini" in used
    with db.session(system_context()) as s:
        providers = {r[0] for r in s.execute(text("SELECT provider FROM ai_usage WHERE version_id = :v"), {"v": vid})}
    assert providers == {"gmi", "gemini"}


def test_a_page_no_provider_can_read_is_flagged_never_lost(admin_client, v2_on, monkeypatch):  # noqa: F811
    client, t, _ = admin_client
    monkeypatch.setattr(lb, "_http", Flaky())
    monkeypatch.setattr(get_settings(), "gemini_api_key", None)
    rid, vid = _create(client, t, _pdf())
    drain()
    v = client.get(_base(t, rid, vid)).json()
    assert v["status"] == "validation_issues"
    issues = client.get(_base(t, rid, vid) + "/issues").json()["issues"]
    assert [i["page"] for i in issues if "couldn't read page" in i["message"]] == [2]
    page = client.get(_base(t, rid, vid) + "/preview/").text
    assert "812.40" in page or "segment-revenue" in page          # its text is still on the web page


def _scanned_pdf(pages: int) -> bytes:
    """`pages` pages that are only a picture (no text layer), after a normal first page when asked."""
    from reportlab.lib.pagesizes import landscape, A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (800, 450), "white")
    ImageDraw.Draw(img).text((40, 40), "Revenue 1,234", fill="black")
    b = io.BytesIO()
    img.save(b, "PNG")
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(A4))
    W, H = landscape(A4)
    for k in range(pages):
        c.drawImage(ImageReader(io.BytesIO(b.getvalue())), 0, 0, W, H)
        c.showPage()
    c.save()
    return buf.getvalue()


def _scanned_after_text() -> bytes:
    """A page of real text, then two scanned pages: built, its scanned pages flagged for review."""
    import pymupdf
    doc = pymupdf.open(stream=_scanned_pdf(2), filetype="pdf")
    page = doc.new_page(0)
    page.insert_text((72, 100), "Acme Industries Limited: quarterly results", fontsize=14)
    data = doc.tobytes()
    doc.close()
    return data


# (a scanned PDF is refused at upload, and stops the build should it get there: tests/test_v2_only.py)


def test_a_scanned_page_is_a_review_item():
    found = v2build.review_items(_doc([], [{"page": 1}, {"page": 2}]), {"v2": {"no_text_pages": [2]}})
    assert [(i.check, i.severity, i.page) for i in found] == [("completeness", "warning", 2)]
    assert "no text in the PDF" in found[0].message


def test_web_page_check_keeps_what_people_read_strict():
    figures = {"f1": {"id": "f1", "raw": "12.5", "status": "active", "source": {"page": 1, "bbox": [0, 0, 1, 1]}},
               "f2": {"id": "f2", "raw": "Sep-26", "status": "active", "source": {"page": 1, "bbox": [0, 0, 1, 1]}}}
    shown = {"metadata": {"company": "Acme", "fiscal_year": 2027}, "sections": [], "figures": figures}
    ok = ('<html><head><title>Acme 2027</title></head><body><p><span data-fig="f1">12.5</span></p>'
          '<svg><title>North: 12.5</title><desc>North 12.5, South Sep-26.</desc></svg>'
          '<img alt="Sep-26 chart" src="x.png">'
          '<script type="application/ld+json">{"name": "values 12.5"}</script></body></html>')
    ok = ok.replace('<img alt="Sep-26 chart"', '<img alt="Sep-26 chart, the company&#39;s own"')
    visible, machine = v2build.web_page_check(shown, {"a/index.html": ok.encode(),
                                                     "a/report.md": b'```chart {"value":"12.5","label":"Sep-26"}```'})
    assert visible == [] and machine == []
    # a number people read outside a figure's element is still a finding, as it is today
    loose = ok.replace("</body>", "<p>About 99 stores</p></body>")
    visible, machine = v2build.web_page_check(shown, {"a/index.html": loose.encode()})
    assert [i.actual for i in visible] == ["99"] and machine == []
    # a machine-readable copy with a number no figure prints is a finding of its own group
    bad = ok.replace("North 12.5", "North 13.5")
    visible, machine = v2build.web_page_check(shown, {"a/index.html": bad.encode()})
    assert visible == [] and [i.actual.strip(",.") for i in machine] == ["13.5"]
    assert "machine-readable copy" in machine[0].message
    # a printed value with thousands separators, followed by a comma, is one value
    figures["f3"] = {"id": "f3", "raw": "3,288", "status": "active", "source": {"page": 1, "bbox": [0, 0, 1, 1]}}
    sep = ok.replace("South Sep-26.", "South Sep-26, West 3,288, East 3,289.")
    visible, machine = v2build.web_page_check(shown, {"a/index.html": sep.encode()})
    assert visible == [] and [i.actual for i in machine] == ["3,289."]


def test_the_design_preview_shows_every_page_of_a_v2_report(admin_client, v2_on):  # noqa: F811
    client, t, _ = admin_client
    rid, vid = _create(client, t, _pdf())
    drain()
    r = client.post(f"/api/tenants/{t.id}/theme/preview", json={"theme": {}, "report_id": rid})
    assert r.status_code == 200, r.text
    html = r.text
    assert all(title in html for title in TITLES[:2])
    assert "<svg" in html or "cuts/" in html or "data-fig=" in html
    assert 'id="p3"' in html                   # the last page is there too (the old preview drew 3 pages of any report)


def test_values_both_reads_agree_on_are_checked_others_are_notes():
    fig = lambda fid, raw: {"id": fid, "raw": raw, "method": "picture", "status": "active",  # noqa: E731
                            "source": {"page": 4, "bbox": [0, 0, 10, 10]}}
    doc = _doc([{"id": "s1", "pages": [4], "heading_ids": [], "heading_text": "", "blocks": [
        {"id": "b1", "type": "chart", "source": {"page": 4, "bbox": [0, 0, 10, 10]},
         "categories": [{"name": "World"}, {"name": "US"}], "series": [{"name": "2025"}],
         "points": [{"category": 0, "series": 0, "value": "3.5", "figure": "f1", "source": "picture"},
                    {"category": 1, "series": 0, "value": "2.3", "figure": "f2", "source": "picture"}]}]}],
               [{"page": 4}], {"f1": fig("f1", "3.5"), "f2": fig("f2", "2.3")})
    art = {"v2": {"labelled": [{"page": 4, "blocks": [{"type": "chart", "points": [
        {"label": "World", "series": "2025", "value": "3.5", "value_id": None, "confirmed_by_second_read": True},
        {"label": "US", "series": "2025", "value": "2.3", "value_id": None, "review": True, "second_read": "2.8"}]}]}]}}
    assert v2build.second_reads(doc, art) == {"f1": "confirmed", "f2": ("review", "2.8")}
    notes = v2build.review_items(doc, art)
    assert [(i.fid, i.expected, i.actual) for i in notes] == [("f2", "2.8", "2.3")]
    assert "a second reading gave “2.8”" in notes[0].message
    # read once only (no second reading recorded): still a note
    assert [i.fid for i in v2build.review_items(doc, None)] == ["f1", "f2"]


def _masked_pdf() -> tuple[bytes, bytes]:
    """A titled page with a picture that has a soft mask (a red disc on a transparent ground); and
    the picture as a PNG."""
    from PIL import Image, ImageDraw
    from reportlab.lib.pagesizes import landscape, A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    img = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((20, 20, 180, 180), fill=(220, 30, 30, 255))
    png = io.BytesIO()
    img.save(png, "PNG")
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(A4))
    W, H = landscape(A4)
    c.setFont("Helvetica-Bold", 22)
    c.drawString(40, H - 60, TITLES[0])
    c.setFont("Helvetica", 11)
    c.drawString(40, H - 95, "Revenue grew 12.4% to Rs.1,234.56 crore in the quarter.")
    c.drawImage(ImageReader(io.BytesIO(png.getvalue())), 400, 150, 200, 200, mask="auto")
    c.showPage()
    c.save()
    return buf.getvalue(), png.getvalue()


def test_a_soft_masked_picture_is_stored_with_its_mask_never_black(admin_client, v2_on):  # noqa: F811
    from PIL import Image
    client, t, _ = admin_client
    data, _ = _masked_pdf()
    sha = __import__("hashlib").sha256(data).hexdigest()
    ctx = worker_context(t.id)
    # a picture an earlier build stored for this PDF (all black) is replaced by this build's reading
    from app.v2 import pieces as pc
    names = [im["name"] for pg in pc.pieces(data) for im in pg["images"] if im.get("name")]
    assert names
    black = io.BytesIO()
    Image.new("RGB", (200, 200), "black").save(black, "PNG")
    for name in names:
        storage.put(ctx, v2build.image_key(sha, name), black.getvalue(), "image/png")
    rid, vid = _create(client, t, data)
    drain()
    for name in names:
        im = Image.open(io.BytesIO(storage.get(ctx, v2build.image_key(sha, name))))
        assert im.mode in ("RGBA", "LA"), im.mode
        alpha = im.getchannel("A")
        assert alpha.getextrema() == (0, 255)                 # transparent ground, opaque disc
        r, g, b, _a = im.convert("RGBA").getpixel((100, 100))
        assert r > 150 and g < 100 and b < 100                # the disc is red, not black


def test_a_hidden_page_number_is_no_item_hidden_words_are():
    report = {"per_page": [{"page": 3, "section_ids": ["s1"], "ids": {}, "title_ok": True,
                            "problems": ["text hidden: p3-t1", "text hidden: p3-t2", "text hidden: p3-t3"]}]}
    labelled = [{"page": 3, "pieces": {"text": [{"id": "p3-t1", "text": "iii"}, {"id": "p3-t2", "text": "| 12 |"},
                                                {"id": "p3-t3", "text": "Climate Positive"}]}}]
    secs = [{"id": "s1", "pages": [3], "heading_ids": [], "heading_text": "", "blocks": []}]
    found = v2build.review_items(_doc(secs, [{"page": 1}, {"page": 2}, {"page": 3}]),
                                 {"v2": {"verify": report, "labelled": labelled}})
    assert [(i.severity, i.page) for i in found] == [("blocking", 3)] and "1 line(s)" in found[0].message


def test_page_title_and_description_are_data_copies_a_note_mark_against_a_word_is_a_figure():
    figures = {"f1": {"id": "f1", "raw": "1", "status": "active", "source": {"page": 1, "bbox": [0, 0, 1, 1]}},
               "f2": {"id": "f2", "raw": "9M", "status": "active", "source": {"page": 1, "bbox": [0, 0, 1, 1]}}}
    shown = {"metadata": {"company": "Acme", "fiscal_year": 2027}, "sections": [], "figures": figures}
    page = ('<html><head><title>9M Free Cash Flow1 · Acme</title>'
            '<meta name="description" content="Acme: 9M Free Cash Flow1 approaching the level">'
            '</head><body><h2><span data-fig="f2">9M</span> Free Cash Flow<sup data-fig="f1">1</sup></h2></body></html>')
    visible, machine = v2build.web_page_check(shown, {"a/x/index.html": page.encode()})
    assert visible == [] and machine == []
    bad = page.replace("Flow1 approaching", "Flow7 approaching")
    visible, machine = v2build.web_page_check(shown, {"a/x/index.html": bad.encode()})
    assert visible == [] and [i.actual for i in machine] == ["Flow7"]


def _once_doc() -> dict:
    para = lambda bid, pid, text: {"id": bid, "type": "paragraph", "runs": [{"t": text}], "ids": [pid],  # noqa: E731
                                   "source": {"page": int(pid[1:pid.index("-")]), "bbox": [0, 0, 1, 1]}}
    return {"schema_version": "2.0", "figures": {},
            "metadata": {"company": "Acme", "report_type": "quarterly_results", "fiscal_year": 2027, "period": "q2",
                         "source_pdf": {"page_count": 2}},
            "pages": [{"page": 1}, {"page": 2}],
            "sections": [{"id": "s1", "pages": [1, 2], "heading": [{"t": "Results"}], "heading_ids": ["p1-t1"],
                          "heading_text": "Results", "blocks": [
                              para("b1", "p1-t2", "Revenue grew strongly across every single segment this quarter"),
                              {"id": "b2", "type": "page_marker", "page": 2, "ids": [], "source": {"page": 2}},
                              para("b3", "p2-t1", "Margins held steady despite higher input costs overall"),
                              {"id": "b4", "type": "table", "source": {"page": 2, "bbox": [0, 0, 1, 1]},
                               "page_groups": [{"page": 2, "header_rows": [[{"runs": [{"t": "For the year ended"}],
                                                                             "ids": ["p2-t2"]}]],
                                                "rows": [{"cells": [{"runs": [{"t": "Sales"}], "ids": ["p2-t3"]}]}]}]}]}]}


def test_nothing_lost_nothing_doubled_on_the_built_page():
    doc = _once_doc()
    base = "fy2027/q2/results/index.html"
    page = ("<html><body><nav data-nocheck='nav'>Results</nav><article><h2>Results</h2>"
            "<p>Revenue grew strongly across every single segment this quarter</p>"
            "<p class='v2-pm' data-nocheck='page'>Page 2</p>"
            "<svg><g class='v2-text-layer'><text>Margins held steady despite higher</text><text>input costs overall</text></g></svg>"
            "<table><thead><tr><th>For the year ended</th></tr></thead><tbody><tr><th>For the year ended</th></tr>"
            "<tr><td>Sales</td></tr></tbody></table>"
            "<details class='chart-data'><p>Revenue grew strongly across every single segment this quarter</p></details>"
            "</article></body></html>")
    assert v2build.page_text_check(doc, {base: page.encode()}) == []
    # a page's words lost: one blocking item naming them
    lost = page.replace("<text>input costs overall</text>", "")
    found = v2build.page_text_check(doc, {base: lost.encode()})
    assert [(i.severity, i.page) for i in found] == [("blocking", 2)] and "3 of its" in found[0].message
    assert "overall" in found[0].message
    # header rows (repeated over each page's part, by design) and screen-reader-only text don't count;
    # words printed inside a longer element of the PDF aren't doubled by it
    reps = page.replace("<tr><td>Sales</td></tr>",
                        "<tr class='v2-rep-head'><th>For the year ended</th></tr><tr><td>Sales</td></tr>"
                        "<caption class='cap-sr'><span class='sr-only'>Results</span></caption>")
    assert v2build.page_text_check(doc, {base: reps.encode()}) == []
    # an element shown twice on its page: blocking
    twice = page.replace("</article>", "<p>Revenue grew strongly across every single segment this quarter</p></article>")
    found = v2build.page_text_check(doc, {base: twice.encode()})
    assert [(i.severity, i.page) for i in found] == [("blocking", 1)] and "2 times" in found[0].message


class NoCredit(FakeModel):
    """GMI answers every request with 402 Insufficient balance; Google's API is never reached."""

    def __call__(self, url: str, body: dict, headers: dict, timeout: float = 300) -> dict:
        import urllib.error
        self.requests.append(body)
        raise urllib.error.HTTPError(url, 402, "Payment Required", {}, io.BytesIO(
            b'{"error":{"message":"Insufficient balance","type":"insufficient_quota"}}'))


def test_no_credit_fails_fast_and_stops_the_build(admin_client, v2_on, monkeypatch):  # noqa: F811
    import time as _time
    client, t, _ = admin_client
    nc = NoCredit()
    monkeypatch.setattr(lb, "_http", nc)
    monkeypatch.setattr(get_settings(), "gemini_api_key", None)
    t0 = _time.monotonic()
    rid, vid = _create(client, t, _pdf())
    drain()
    assert _time.monotonic() - t0 < 120                  # no minutes of retries per page
    assert len(nc.requests) <= lb.IN_FLIGHT["gmi"]       # once refused, the provider isn't asked again
    # no page read: the build stops and Step 1 says to try again (never the old reader instead)
    v = client.get(_base(t, rid, vid)).json()
    assert v["status"] == "failed" and v["error"] == "We couldn't read this PDF right now. Please try again."
    with db.session(system_context()) as s:
        why = s.execute(text("SELECT after->>'reason' FROM audit_log WHERE action = 'pipeline.v2_stopped' "
                             "AND target_id = :v"), {"v": str(vid)}).scalar()
    assert "402" in why


def test_a_refusal_for_good_is_told_from_a_busy_moment():
    assert v2build._refused_for_good(402, '{"type":"insufficient_quota"}')
    assert v2build._refused_for_good(429, "You exceeded your current quota, please check your plan and billing")
    assert not v2build._refused_for_good(429, "Too many requests, retry in 17s")
    assert not v2build._refused_for_good(503, "overloaded")


def test_step_1_notes_are_plain_words_one_per_page_details_go_to_the_audit_log():
    rep = {"checks": [{"key": "figure_text", "warnings": [
        "diagram s6b27 (page 6): its text p6-t13 “Key” lies away from its area",
        "diagram s6b27 (page 6): shown as its pieces, not cut (its area holds other blocks)",
        "diagram s6b28 (page 6): shown as its pieces, not cut (its area holds other blocks)",
        "chart s11b80 (page 16): shown as its pieces, not cut (its area holds other blocks)"]}],
        "per_page": [{"page": 5, "section_ids": ["s1"], "ids": {}, "title_ok": True,
                      "problems": ["p5-t8 attached to a figure of page 4"]}]}
    art = {"v2": {"verify": rep}}
    found = v2build.review_items(_doc([{"id": "s1", "pages": [5, 6], "heading_ids": [], "heading_text": "", "blocks": []}],
                                      [{"page": 5}, {"page": 6}]), art)
    msgs = sorted(i.message for i in found)
    assert msgs == sorted([
        "Page 5: 1 line(s) of its text are shown with a chart, table or diagram of another page. Compare it with the PDF.",
        "Page 6: 2 diagrams are shown in parts instead of as one picture. Check it against the PDF.",
        "Page 16: a chart is shown in parts instead of as one picture. Check it against the PDF."])
    assert not any(re.search(r"\b(s\d+b\d+|p\d+-t\d+)\b", m) for m in msgs)
    assert v2build.layout_notes(art) == ["diagram s6b27 (page 6): its text p6-t13 “Key” lies away from its area"]


def test_cross_table_compares_only_tables_of_one_basis():
    def fig(fid, raw, table, row="EBITDA"):
        return {"id": fid, "kind": "number", "raw": raw, "value": raw, "role": "cell", "status": "active",
                "row_label": row, "col_label": "Q1 FY27", "table_id": table, "unit": "crore", "currency": "INR",
                "period": {"key": "quarter1:FY2027", "raw": "Q1 FY27"}, "section_id": "s1",
                "source": {"page": 1, "bbox": [0, 0, 1, 1]}}
    def table(tid, page, *more):
        rows = [{"label_text": n, "label": [{"t": n}], "cells": [{"runs": []}]} for n in ("EBITDA", *more)]
        return {"id": tid, "type": "table", "columns": [{"label": "Q1 FY27"}], "rows": rows,
                "source": {"page": page, "bbox": [0, 0, 1, 1]}}
    view = {"figures": {"a": fig("a", "4514", "t1"), "b": fig("b", "5181", "t2"), "c": fig("c", "4600", "t3")},
            "sections": [{"id": "s1", "blocks": [table("t1", 1)]}, {"id": "s2", "blocks": [table("t2", 2)]},
                         {"id": "s3", "blocks": [table("t3", 3, "Revenue", "PAT")]}]}
    doc = {"figures": {}, "sections": [
        {"id": "s1", "heading_text": "Key Financials – Standalone", "blocks": [{"id": "t1", "type": "table"}]},
        {"id": "s2", "heading_text": "Key Financials – Consolidated", "blocks": [{"id": "t2", "type": "table"}]},
        {"id": "s3", "heading_text": "Key Financials – Standalone", "blocks": [{"id": "t3", "type": "table"}]}]}
    found = v2build.same_basis_cross_tables(doc, view)
    # standalone vs consolidated: not compared; two standalone tables that disagree: one note
    assert [(i.fid, i.check) for i in found] == [("c", "cross_table")]


def test_two_reports_the_pdfs_name_alike_never_share_a_web_address(admin_client, v2_on):  # noqa: F811
    # two PDFs that print the same title and nothing to tell them apart (no year, period or date),
    # entered as two reports: the second is numbered "-2", never on the first's page; a third "-3"
    client, t, _ = admin_client
    rid1, vid1 = _create(client, t, _pdf())
    drain()
    rid2, vid2 = _create(client, t, _pdf() + b"\n% another copy\n", period="q3")
    drain()
    p1 = client.get(_base(t, rid1, vid1) + "/schema").json()["metadata"]["site_path"]
    p2 = client.get(_base(t, rid2, vid2) + "/schema").json()["metadata"]["site_path"]
    assert p2 == p1.rstrip("/") + "-2/"
    listed = {r["id"]: r["path"] for r in client.get(f"/api/tenants/{t.id}/reports").json()["reports"]}
    assert listed[rid1] == p1 and listed[rid2] == p2
    from app.reports import unique_site_path
    from app.models import Report
    with db.session(worker_context(t.id)) as s:
        # a new build of either keeps its own address; a third report takes the next number
        assert unique_site_path(s, s.get(Report, uuid.UUID(rid1)), p1) == p1
        assert unique_site_path(s, s.get(Report, uuid.UUID(rid2)), p1) == p2
    rid3, vid3 = _create(client, t, _pdf() + b"\n% a third copy\n", period="q4")
    drain()
    assert client.get(_base(t, rid3, vid3) + "/schema").json()["metadata"]["site_path"] == p1.rstrip("/") + "-3/"
    # the first report goes: the second keeps "-2" (an address once given doesn't move)
    assert client.delete(f"/api/tenants/{t.id}/reports/{rid1}").status_code in (200, 204)
    with db.session(worker_context(t.id)) as s:
        assert unique_site_path(s, s.get(Report, uuid.UUID(rid2)), p1) == p2


def test_a_heading_and_the_caption_after_it_are_no_doubled_element():
    # a note's title (the section's heading) with its table's unit caption, then the note's table
    # continued on the next page under its caption printed again: title and unit in one line
    para = lambda bid, pid, text: {"id": bid, "type": "paragraph", "runs": [{"t": text}], "ids": [pid],  # noqa: E731
                                   "source": {"page": int(pid[1:pid.index("-")]), "bbox": [0, 0, 1, 1]}}
    doc = {"schema_version": "2.0", "figures": {},
           "metadata": {"company": "Acme", "report_type": "quarterly_results", "fiscal_year": 2027, "period": "q2",
                        "source_pdf": {"page_count": 2}},
           "pages": [{"page": 1}, {"page": 2}],
           "sections": [{"id": "s1", "pages": [1, 2], "heading": [{"t": "3A. Property, Plant and Equipment 1"}],
                         "heading_ids": ["p1-t1"], "heading_text": "3A. Property, Plant and Equipment 1", "blocks": [
                             para("b1", "p1-t2", "(₹ in Crores)"),
                             {"id": "b2", "type": "page_marker", "page": 2, "ids": [], "source": {"page": 2}},
                             para("b3", "p2-t1", "3A. Property, Plant and Equipment 1 (₹ in Crores)")]}]}
    base = "fy2027/q2/results/index.html"
    page = ("<html><body><article><h1>3A. Property, Plant and Equipment <sup>1</sup></h1><p>(₹ in Crores)</p>"
            "<p class='v2-pm' data-nocheck='page'>Page 2</p>"
            "<p><strong>3A</strong>. Property, Plant and Equipment <sup>1</sup> (₹ in Crores)</p></article></body></html>")
    assert v2build.page_text_check(doc, {base: page.encode()}) == []
    twice = page.replace("</article>", "<p>3A. Property, Plant and Equipment 1 (₹ in Crores)</p></article>")
    found = v2build.page_text_check(doc, {base: twice.encode()})
    # (shown a second time, the line doubles it and the heading in it: both are found)
    assert found and all(i.severity == "blocking" for i in found)
    assert any("(₹ in Crores)" in i.message and "2 times" in i.message for i in found)


def test_a_title_a_picture_prints_again_in_its_text_layer_is_no_doubled_element():
    # (the Morgan deck's p24/p25: the section's title, then p25's picture printing "ITC: A Global
    # Exemplar in Sustainability" in its own text layer: printed twice, shown twice, no double)
    doc = {"schema_version": "2.0", "figures": {},
           "metadata": {"company": "Acme", "report_type": "quarterly_results", "fiscal_year": 2027, "period": "q2",
                        "source_pdf": {"page_count": 2}},
           "pages": [{"page": 24}, {"page": 25}],
           "sections": [{"id": "s1", "pages": [24, 25], "heading": [{"t": "ITC – a Global exemplar in Sustainability"}],
                         "heading_ids": ["p24-t1"], "heading_text": "ITC – a Global exemplar in Sustainability", "blocks": [
                             {"id": "b1", "type": "paragraph", "runs": [{"t": "Reduce, recycle, restore across the value chain"}],
                              "ids": ["p24-t2"], "source": {"page": 24, "bbox": [0, 0, 1, 1]}}]}]}
    base = "fy2027/q2/results/index.html"
    page = ("<html><body><article><h1>ITC – a Global exemplar in Sustainability</h1>"
            "<p>Reduce, recycle, restore across the value chain</p>"
            "<figure><svg><title>ITC – a Global exemplar in Sustainability</title><g class='v2-text-layer'>"
            "<text>ITC: A Global Exemplar in Sustainability</text></g></svg></figure></article></body></html>")
    assert v2build.page_text_check(doc, {base: page.encode()}) == []
    twice = page.replace("</article>", "<p>ITC – a Global exemplar in Sustainability</p></article>")
    found = v2build.page_text_check(doc, {base: twice.encode()})
    # (shown once more as text, it is doubled: 3 times on the page, 2 printed)
    assert any("Sustainability" in i.message and "3 times" in i.message and i.severity == "blocking" for i in found)


def test_a_lost_word_is_outlined_where_it_is_in_the_pdf():
    # (Step 1 shows the reviewer that spot of the PDF page, so "a word isn't on the web page" can
    # be checked by eye instead of hunting through the page)
    doc = {"schema_version": "2.0", "figures": {},
           "metadata": {"company": "Acme", "report_type": "quarterly_results", "fiscal_year": 2027, "period": "q2",
                        "source_pdf": {"page_count": 1}},
           "pages": [{"page": 3}],
           "sections": [{"id": "s1", "pages": [3], "heading": [{"t": "Our plants"}],
                         "heading_ids": ["p3-t1"], "heading_text": "Our plants", "blocks": [
                             {"id": "b1", "type": "paragraph", "runs": [{"t": "Quality first, always and everywhere"}],
                              "ids": ["p3-t2"], "source": {"page": 3, "bbox": [40, 100, 300, 120]}},
                             {"id": "b2", "type": "paragraph", "runs": [{"t": "Modern manufacturing across India"}],
                              "ids": ["p3-t3"], "source": {"page": 3, "bbox": [40, 200, 300, 230]}}]}]}
    base = "fy2027/q2/results/index.html"
    page = ("<html><body><article><h1>Our plants</h1><p>Quality first, always and everywhere</p>"
            "<p>Modern across India</p></article></body></html>")
    [lost] = v2build.page_text_check(doc, {base: page.encode()})
    assert "manufacturing" in lost.message and lost.page == 3
    assert lost.bbox == [40, 200, 300, 230]
    doubled = page.replace("<p>Modern across India</p>", "<p>Modern manufacturing across India</p>"
                           "<p>Quality first, always and everywhere</p>")
    [twice] = v2build.page_text_check(doc, {base: doubled.encode()})
    assert "2 times" in twice.message and twice.bbox == [40, 100, 300, 120]

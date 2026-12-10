"""The exact PDF look (app/render/site_exact.py) and the ask-first upload flow: the look and the
design are chosen before the build (so it runs once), the time it takes is said up front, and
confirming a figure never rebuilds the page (corrections wait for one Apply changes)."""

from __future__ import annotations



from app import estimates
from app.render import site_exact
from tests.test_pipeline_e2e import META, admin_client, drain  # noqa: F401 - admin_client is a fixture
from tests.test_v2_pipeline import _base, _pdf, v2_on  # noqa: F401 - v2_on is a fixture


# ------------------------------------------------------------------ chapters

def _doc(pages: int, titles: dict[int, str] | None = None) -> dict:
    return {"sections": [], "pages": [{"page": n, "title": (titles or {}).get(n, "")} for n in range(1, pages + 1)]}


def _outlined_pdf(pages: int, marks: list[tuple[int, str]]) -> bytes:
    import pymupdf
    doc = pymupdf.open()
    for n in range(pages):
        doc.new_page().insert_text((72, 72), f"Page {n + 1}")
    doc.set_toc([[1, title, page] for page, title in marks])
    out = doc.tobytes()
    doc.close()
    return out


def test_a_short_report_is_one_web_page():
    assert site_exact.chapters(_doc(6), None, [], 6) is None


def test_chapters_come_from_the_pdf_bookmarks_first():
    pdf = _outlined_pdf(20, [(3, "Chairman's message"), (9, "Financial statements"), (15, "Notes")])
    starts, source = site_exact.chapter_starts(_doc(20), pdf, [{"page": 5, "label": "Ignored"}], 20)
    assert source == "outline" and [p for p, _ in starts] == [3, 9, 15]
    chs = site_exact.chapters(_doc(20), pdf, [], 20)
    # a cover chapter holds the pages before the first bookmark; it is the home page
    assert [c["slug"] for c in chs] == ["", "chairman-s-message", "financial-statements", "notes"]
    assert chs[0]["title"] == site_exact.OPENING_TITLE and chs[0]["pages"] == [1, 2]
    assert chs[-1]["pages"] == list(range(15, 21))
    assert sum(len(c["pages"]) for c in chs) == 20          # every page, once


def test_without_any_chapter_source_pages_are_grouped():
    starts, source = site_exact.chapter_starts(_doc(25, {11: "Segment review"}), None, [], 25)
    assert source == "pages"
    assert starts == [(1, "Pages 1–10"), (11, "Segment review"), (21, "Pages 21–25")]


def test_chapter_names_never_take_a_reserved_address():
    pdf = _outlined_pdf(12, [(1, "Intro"), (4, "Data"), (8, "Data")])
    slugs = [c["slug"] for c in site_exact.chapters(_doc(12), pdf, [], 12)]
    assert slugs[0] == "" and "data" not in slugs and len(set(slugs)) == len(slugs)


# ------------------------------------------------------------------ estimates

def test_estimates_are_said_in_round_words():
    assert estimates.label(30) == "Under a minute"
    assert estimates.label(240) == "About 4 minutes"
    assert estimates.label(4200) == "About 1 hour 10 minutes"
    small, big = estimates.estimate(None, 5), estimates.estimate(None, 200)
    assert 0 < small["seconds"] < big["seconds"]
    assert estimates.estimate(None, 50, what="rebuild")["seconds"] < estimates.estimate(None, 50)["seconds"]


# ------------------------------------------------------------------ the upload flow, end to end

def _inspect(client, t, data: bytes) -> dict:
    ins = client.post(f"/api/tenants/{t.id}/reports/inspect", files={"file": ("deck.pdf", data, "application/pdf")})
    assert ins.status_code == 200, ins.text
    return ins.json()


def _create(client, t, body: dict, **extra) -> tuple[str, str]:
    credits = next(o["max_credits"] for o in body["build_options"]["options"] if o["mode"] == "layout")
    r = client.post(f"/api/tenants/{t.id}/reports/create", json={
        "source_file_id": body["source_file_id"], **META, "build_mode": "layout", "credits_shown": credits, **extra})
    assert r.status_code == 201, r.text
    return r.json()["report_id"], r.json()["version"]["id"]


def test_the_exact_look_is_built_once_with_every_page_as_printed(admin_client, v2_on):  # noqa: F811
    client, t, _ = admin_client
    body = _inspect(client, t, _pdf())
    # the time each look takes is known before anything is built
    assert set(body["estimates"]) == {"web", "exact"} and body["estimates"]["exact"]["seconds"] > 0
    assert [o["key"] for o in body["build_options"]["editions"]["options"]] == ["web", "exact"]
    rid, vid = _create(client, t, body, edition="exact")
    drain()
    v = client.get(_base(t, rid, vid)).json()
    assert v["edition"] == "exact" and v["status"] in ("needs_review", "validation_issues"), v
    assert [j["kind"] for j in v["jobs"]].count("pipeline.render") == 1          # built once
    import json
    import uuid as uuid_

    from app import storage
    from app.pipeline import bundle_prefix
    from app.tenancy import worker_context
    ctx, prefix = worker_context(t.id), bundle_prefix(uuid_.UUID(vid))
    names = json.loads(storage.get(ctx, prefix + "_hashes.json"))
    pages = [n for n in names if n.endswith(".html")]
    assert len(pages) == 1                                  # 3 pages: one web page, no chapters
    html = storage.get(ctx, prefix + pages[0]).decode()
    assert html.count('class="exact-page"') == 3            # each PDF page, whole
    assert 'class="part-bg"' in html and "data-fig" in html


def test_the_design_chosen_at_upload_is_the_reports_own(admin_client, v2_on):  # noqa: F811
    client, t, _ = admin_client
    body = _inspect(client, t, _pdf())
    designs = client.get(f"/api/tenants/{t.id}/reports/sources/{body['source_file_id']}/designs")
    assert designs.status_code == 200, designs.text
    pdf_look = designs.json()["pdf"]
    assert pdf_look and pdf_look["colors"].get("primary")
    chosen = {"colors": {**pdf_look["colors"], "primary": "#123456"}, "typography": pdf_look["typography"]}
    rid, _ = _create(client, t, body, design="website", theme_override=chosen)
    report = client.get(f"/api/tenants/{t.id}/reports/{rid}").json()
    assert report["theme_override"]["colors"]["primary"] == "#123456"
    # a website design needs the design read from the site first
    bad = client.post(f"/api/tenants/{t.id}/reports/create", json={
        "source_file_id": body["source_file_id"], **META, "build_mode": "layout", "credits_shown": 0, "design": "website"})
    assert bad.status_code in (400, 409, 422), bad.text


def test_confirming_a_figure_never_rebuilds_the_page(admin_client, v2_on):  # noqa: F811
    client, t, _ = admin_client
    rid, vid = _create(client, t, _inspect(client, t, _pdf()))
    drain()
    base = _base(t, rid, vid)
    issues = client.get(f"{base}/issues").json()["issues"]
    item = next((i for i in issues if i["fid"] and i["status"] == "open"), None)
    if item is None:
        raise AssertionError("no item to confirm")
    renders = [j["kind"] for j in client.get(base).json()["jobs"]].count("pipeline.render")
    r = client.post(f"{base}/issues/{item['id']}/resolve", json={"action": "confirm"})
    assert r.status_code == 200, r.text
    v = client.get(base).json()
    assert v["status"] != "processing" and v["changes_pending"] is False and v["validated_current"] is True
    assert [j["kind"] for j in v["jobs"]].count("pipeline.render") == renders     # no rebuild
    # nothing waits, so Apply changes has nothing to do
    applied = client.post(f"{base}/apply-changes")
    assert applied.status_code == 202 and applied.json()["job_id"] is None


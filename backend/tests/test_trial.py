"""The free trial (app.trial): days, PDFs a day, pages built, its credits, and the upgrade it asks for."""

from __future__ import annotations

import pymupdf
import pytest
from sqlalchemy import text

from app import db, plans, storage, trial
from app.config import get_settings
from app.render import site_v2
from app.tenancy import Role, system_context
from tests.conftest import add_member, make_tenant, make_user, sign_in


def _pdf(pages: int) -> bytes:
    doc = pymupdf.open()
    for n in range(pages):
        page = doc.new_page()
        page.insert_text((72, 100), f"Acme Industries Limited quarterly results page {n + 1}", fontsize=14)
        page.insert_text((72, 140), "Revenue from operations 1,234.5 crore", fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture
def on_trial(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "trial_enabled", True)
    monkeypatch.setattr(cfg, "trial_days", 7)
    monkeypatch.setattr(cfg, "trial_daily_pdfs", 3)
    monkeypatch.setattr(cfg, "trial_pages", 10)
    monkeypatch.setattr(cfg, "trial_credits", 150)
    return cfg


@pytest.fixture
def trial_client(client, on_trial):
    t = make_tenant("Acme Industries Limited")
    u = make_user()
    add_member(t, u, Role.client_admin)
    sign_in(client, u)
    return client, t


def _inspect(client, t, pdf: bytes):
    return client.post(f"/api/tenants/{t.id}/reports/inspect", files={"file": ("acme.pdf", pdf, "application/pdf")})


def _create(client, t, ins, period="q2"):
    shown = next(o["max_credits"] for o in ins["build_options"]["options"] if o["mode"] == "layout")
    return client.post(f"/api/tenants/{t.id}/reports/create", json={
        "source_file_id": ins["source_file_id"], "company_name": "Acme Industries Limited",
        "report_type": "quarterly_results", "fiscal_year": 2026, "period": period, "currency": "INR",
        "reporting_unit": "₹ crore", "build_mode": "layout", "credits_shown": shown})


def _set_trial_start(t, days_ago: int) -> None:
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET trial_started_at = now() - make_interval(days => :d) WHERE id = :t"),
                  {"d": days_ago, "t": t.id})


def test_cut_keeps_the_first_pages_and_blurs_the_rest():
    build, locked = trial.cut(_pdf(14), 10)
    b = pymupdf.open(stream=build, filetype="pdf")
    lk = pymupdf.open(stream=locked, filetype="pdf")
    try:
        assert b.page_count == 10 and lk.page_count == 14
        assert "page 10" in b[9].get_text()
        # a locked page is a blurred picture under the note: none of its own words are left
        assert "page 12" not in lk[11].get_text() and "locked on the free trial" in lk[11].get_text()
    finally:
        b.close()
        lk.close()
    assert trial.locked_pages(build) == {"from_page": 11, "page_count": 14}
    assert trial.locked_pages(_pdf(3)) is None


def _near(col, want, tol=0.02) -> bool:
    return col is not None and len(col) == len(want) and all(abs(a - b) <= tol for a, b in zip(col, want))


def test_a_locked_page_of_the_download_has_a_azure_padlock():
    _, locked = trial.cut(_pdf(12), 10)
    brand, soft, border = (trial._rgb(c) for c in (trial.LOCK_BRAND, trial.LOCK_SOFT, trial.LOCK_BORDER))
    lk = pymupdf.open(stream=locked, filetype="pdf")
    try:
        assert not lk[9].get_drawings()          # a built page is the PDF's own page: no note on it
        page = lk[10]
        ds = page.get_drawings()
        # the card: soft azure inside a azure border (no grey box left)
        assert any(_near(d.get("fill"), soft) and _near(d.get("color"), border) for d in ds)
        assert not any(_near(d.get(k), (0.86, 0.86, 0.9)) for d in ds for k in ("fill", "color"))
        # the padlock: a brand disc, a white shackle (stroked) and body (filled), a brand keyhole
        disc = max((d for d in ds if _near(d.get("fill"), brand)), key=lambda d: d["rect"].width)
        assert disc["rect"].width == pytest.approx(40, abs=1) and sum(_near(d.get("fill"), brand) for d in ds) >= 3
        assert any(_near(d.get("color"), (1, 1, 1)) and d.get("fill") is None for d in ds)
        assert any(_near(d.get("fill"), (1, 1, 1)) for d in ds)
        said = " ".join(page.get_text().split())
        assert "Page 11 is locked on the free trial" in said and "convert all 12 pages of this report" in said
        # it renders: the disc's left side is the brand colour, the card around it the soft azure
        pix = page.get_pixmap(dpi=72)
        r = disc["rect"]
        assert all(abs(a - b) <= 6 for a, b in zip(pix.pixel(int(r.x0 + 5), int((r.y0 + r.y1) / 2)), trial.LOCK_BRAND))
        assert all(abs(a - b) <= 6 for a, b in zip(pix.pixel(int(r.x0 - 12), int(r.y1 + 4)), trial.LOCK_SOFT))
        # above the note, the page itself stays a blurred picture
        assert page.get_images() and "page 11" not in page.get_text()
    finally:
        lk.close()


@pytest.mark.parametrize("size", [(200, 260), (842, 595), (960, 540), (150, 600), (90, 400), (600, 100), (400, 60)])
def test_the_note_fits_any_page_shape(size):
    # narrow, landscape, slide and short pages: the card is inside the page and its words inside
    # the card (a page too small for the full-size note gets it drawn smaller, never cut off or lost)
    doc = pymupdf.open()
    for n in range(3):
        doc.new_page(width=size[0], height=size[1]).insert_text((4, size[1] / 2), f"Small page {n + 1}", fontsize=5)
    data = doc.tobytes()
    doc.close()
    _, locked = trial.cut(data, 2)
    soft = trial._rgb(trial.LOCK_SOFT)
    lk = pymupdf.open(stream=locked, filetype="pdf")
    try:
        page = lk[2]
        said = " ".join(page.get_text().split())
        assert "Page 3 is locked on the free trial" in said and "convert all 3 pages of this report" in said
        card = next(d["rect"] for d in page.get_drawings() if _near(d.get("fill"), soft))
        assert card in page.rect and card.width > 0 and card.height > 0
        spans = [pymupdf.Rect(s["bbox"]) for b in page.get_text("dict")["blocks"] for ln in b.get("lines", [])
                 for s in ln["spans"]]
        assert spans and all(s in card + (-0.5, -0.5, 0.5, 0.5) for s in spans)
        # a page with room for it has the note at full size
        if size[0] >= 260 and size[1] >= 200:
            assert {round(s["size"], 1) for b in page.get_text("dict")["blocks"] for ln in b.get("lines", [])
                    for s in ln["spans"]} == {12.0, 10.5}
    finally:
        lk.close()


def test_the_free_plan_is_the_trial_while_it_is_on(on_trial):
    free = plans.get("free")
    assert free["name"] == "Free trial" and free["credits"] == 150
    assert plans.allowance_for("free") == 150


def test_the_free_plan_is_unchanged_with_the_trial_off():
    assert plans.get("free")["name"] == "Free" and plans.allowance_for("free") == 50


def test_plan_shows_the_trial(trial_client):
    client, t = trial_client
    st = client.get(f"/api/tenants/{t.id}/plan").json()
    assert st["trial"]["days_left"] == 7 and st["trial"]["pages"] == 10 and not st["trial"]["ended"]
    assert st["allowance"]["limit"] == 150 and st["limits"][0]["key"] == "trial_credits"


def test_a_long_pdf_on_the_trial_builds_its_first_pages(trial_client):
    client, t = trial_client
    r = _inspect(client, t, _pdf(14))
    assert r.status_code == 200, r.text
    ins = r.json()
    assert ins["page_count"] == 14 and ins["trial"]["pages"] == 10
    r = _create(client, t, ins)
    assert r.status_code == 201, r.text
    import uuid

    from app.models import ReportVersion, SourceFile
    from app.tenancy import tenant_context
    ctx = tenant_context(None, t.id, Role.client_admin)
    with db.session(ctx) as s:
        v = s.get(ReportVersion, uuid.UUID(r.json()["version"]["id"]))
        src = s.get(SourceFile, v.source_file_id)
        sha = v.source_sha256
        assert src.page_count == 10
    assert trial.download_key(ctx, sha) == trial.locked_key(sha)
    assert pymupdf.open(stream=storage.get(ctx, trial.locked_key(sha)), filetype="pdf").page_count == 14


def test_the_trial_allows_three_pdfs_a_day(trial_client):
    client, t = trial_client
    for i, period in enumerate(["q1", "q2", "q3"]):
        ins = _inspect(client, t, _pdf(2 + i)).json()
        assert _create(client, t, ins, period).status_code == 201
    r = client.post(f"/api/tenants/{t.id}/reports/upload-url", json={"filename": "a.pdf", "size_bytes": 1000})
    assert r.status_code == 402 and r.json()["field"] == "upgrade" and "3 PDFs a day" in r.json()["detail"]
    assert _inspect(client, t, _pdf(5)).status_code == 402


def test_an_ended_trial_asks_for_a_plan(trial_client):
    client, t = trial_client
    _set_trial_start(t, 8)
    r = _inspect(client, t, _pdf(2))
    assert r.status_code == 402 and r.json()["field"] == "upgrade" and r.json()["detail"].startswith("Your free period is over.")
    st = client.get(f"/api/tenants/{t.id}/plan").json()
    assert st["trial"]["ended"] and st["allowance"]["remaining"] == 0


def test_a_paid_plan_has_no_trial_rules(trial_client):
    client, t = trial_client
    _set_trial_start(t, 30)
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET plan = 'pro', ai_monthly_credit_limit = 2000 WHERE id = :t"), {"t": t.id})
    ins = _inspect(client, t, _pdf(14))
    assert ins.status_code == 200 and ins.json()["trial"] is None
    assert client.get(f"/api/tenants/{t.id}/plan").json()["trial"] is None


def _one_page_doc():
    from app.render import theme as theming
    from app.v2 import build as bd
    from app.v2 import pieces as pc
    from app.v2.assemble import assemble
    from app.v2.run_assemble import attach_words
    data = _pdf(1)
    shown = [bd._for_assemble(pg) for pg in pc.pieces(data)]
    attach_words(data, shown)
    labels = [{"page": 1, "page_title": "", "title_ids": [], "page_role": "content",
               "blocks": [{"type": "paragraph", "ids": [t["id"] for t in shown[0]["text"]]}]}]
    meta = {"company_name": "Acme", "report_type": "annual_report", "fiscal_year": 2026, "period": "fy",
            "currency": "INR", "reporting_unit": "crore"}
    return assemble(shown, labels, bd.metadata(meta, "0" * 64, 1)), theming.validate({})


def test_the_web_page_ends_with_the_locked_pages():
    doc, theme = _one_page_doc()
    plain = site_v2.render_report_v2(doc, theme=theme)["fy2026/annual-report/index.html"].decode()
    assert "v2-locked" not in plain
    html = site_v2.render_report_v2(doc, theme=theme, locked={"from_page": 11, "page_count": 40})[
        "fy2026/annual-report/index.html"].decode()
    assert "Pages 11–40 are locked" in html and 'data-nocheck="locked"' in html and ".v2-locked{" in html
    # (site chrome: the page check doesn't read its numbers as figures)
    from app import validation
    assert not [i for i in validation.check_rendered_html(doc, html, "index.html") if "40" in (i.actual or "")]

    def issues(h):
        return sorted((i.message, i.actual) for i in validation.check_rendered_html(doc, h, "index.html"))
    assert issues(html) == issues(plain)          # the padlock, its numbers and its script add none


def test_the_locked_pages_show_a_padlock_and_open_the_plans_once_reached():
    doc, theme = _one_page_doc()
    plain = site_v2.render_report_v2(doc, theme=theme)["fy2026/annual-report/index.html"].decode()
    html = site_v2.render_report_v2(doc, theme=theme, locked={"from_page": 11, "page_count": 40})[
        "fy2026/annual-report/index.html"].decode()
    notice = html.split('<section class="v2-locked"', 1)[1].split("</section>", 1)[0]
    # the padlock, drawn inline in PublishPDF's azure (no file, no emoji); the notice says where the lock starts
    assert '<span class="v2-lock" aria-hidden="true"><svg' in notice and 'data-from="11" data-total="40"' in notice
    assert "<img" not in notice and "Pages 11–40 are locked" in notice
    css = site_v2.LOCKED_CSS
    for col in ("#0F6BD0", "#E8F1FC", "#DCEAFC", "#0B0E10"):
        assert col in css
    assert "var(--c-" not in css                  # PublishPDF's colours, not the report theme's
    # its script, once, right after it: the first time the notice is in view (once a page load) the lock
    # pops in and a pop-up links the plans, in the dashboard's preview frame too (whose parent is also told)
    after = html.split(notice, 1)[1]
    assert after.startswith("</section>\n" + site_v2.LOCKED_JS) and html.count(site_v2.LOCKED_JS) == 1
    js = site_v2.LOCKED_JS
    assert "io.disconnect()" in js and "if(seen)return" in js
    assert "window.parent!==window" in js and "window.parent.postMessage({ppdf:'locked',from:from,total:total},'*')" in js
    assert "catch(e){}}\npop()}" in js            # the pop-up opens framed or not
    assert all(s in js for s in ("setAttribute('role','dialog')", "setAttribute('aria-modal','true')", "'Escape'",
                                 "aria-label','Close'", "box.focus()", "https://publishpdf.ai/pricing",
                                 "a.target='_blank'", "a.rel='noopener'", "'See plans'", "PublishPDF free trial"))
    # with no script the notice reads as it is: the script only hides the lock to pop it in when it can;
    # it runs once a page even were the notice there twice (the first one is the one watched)
    assert "Upgrade to convert all 40 pages." in notice
    assert "if(window.__v2Lock||!el||!el.classList||!('IntersectionObserver' in window))return;window.__v2Lock=1;" in js
    assert js.index("'IntersectionObserver' in window") < js.index("classList.add('v2-locked-wait')")
    for text in (notice, js, css):
        assert "—" not in text                  # no em dashes
    # not locked: no padlock, no script, no pop-up
    for s in ("v2-lock", "IntersectionObserver", "ppdf", "publishpdf.ai/pricing"):
        assert s not in plain


def test_a_long_report_has_the_locked_notice_once_on_its_home_and_last_pages():
    # a report of a page per section: the notice (and its script) ends the home page and the last
    # section page, once each; no other page has either
    import json
    from pathlib import Path

    from app.render import theme as theming
    deck = json.loads((Path(__file__).parent / "fixtures" / "v2" / "deck.json").read_text())
    files = site_v2.render_report_v2(deck, theme=theming.validate({}), locked={"from_page": 11, "page_count": 40})
    pages = {k: v.decode() for k, v in files.items() if k.endswith("index.html")}
    home = min(pages, key=len)
    assert len(pages) > 2
    with_notice = {k for k, h in pages.items() if 'class="v2-locked"' in h}
    assert home in with_notice and len(with_notice) == 2
    for k, h in pages.items():
        n = 1 if k in with_notice else 0
        assert h.count('<section class="v2-locked"') == n and h.count(site_v2.LOCKED_JS) == n, k
        assert h.count('<span class="v2-lock" aria-hidden="true">') == n, k
    last = (with_notice - {home}).pop()
    assert 'class="pn-next"' not in pages[last] and 'class="pn-prev"' in pages[last]     # (the last section page)


def test_the_exact_edition_locks_its_pages_the_same_way():
    # the exact look (site_exact) shares the notice's style, padlock and script with site_v2's
    import json
    from pathlib import Path

    from app.render import site_exact
    from app.render import theme as theming
    deck = json.loads((Path(__file__).parent / "fixtures" / "v2" / "deck.json").read_text())
    pdf = pymupdf.open()
    for n in range(12):
        pdf.new_page().insert_text((72, 72), f"Page {n + 1}")
    data = pdf.tobytes()
    pdf.close()
    files = site_exact.render_report_exact(deck, theme=theming.validate({}), pdf_bytes=data,
                                           locked={"from_page": 11, "page_count": 40})
    pages = {k: v.decode() for k, v in files.items() if k.endswith("index.html")}
    with_notice = [h for h in pages.values() if 'class="v2-locked"' in h]
    assert with_notice
    for h in with_notice:
        assert 'data-from="11" data-total="40"' in h and '<div class="v2-locked-card">' in h
        assert h.count('<span class="v2-lock" aria-hidden="true">') == 1 and h.count(site_v2.LOCKED_JS) == 1
        assert ".v2-locked-card{" in h                     # styled by the same LOCKED_CSS
    assert not any(site_v2.LOCKED_JS in h for h in pages.values() if 'class="v2-locked"' not in h)
    plain = site_exact.render_report_exact(deck, theme=theming.validate({}), pdf_bytes=data)
    assert not any("v2-locked" in v.decode() for k, v in plain.items() if k.endswith(".html"))

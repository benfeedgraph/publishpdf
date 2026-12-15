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
    assert r.status_code == 402 and r.json()["field"] == "upgrade" and "trial has ended" in r.json()["detail"]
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
    # the note leads to the plans: an Upgrade button to the platform's pricing page
    assert 'class="v2-upgrade" href="http://dashboard.example.com/pricing"' in html and ">Upgrade</a>" in html
    assert "v2-upgrade" not in plain
    # (site chrome: the page check doesn't read its numbers as figures)
    from app import validation
    assert not [i for i in validation.check_rendered_html(doc, html, "index.html") if "40" in (i.actual or "")]


def test_drafts_and_failed_builds_dont_use_up_the_days_pdfs(trial_client):
    """The banner once said "8 of 3 PDFs": every design change and edit made a draft, and every
    failed build, and each was counted as a PDF. Only PDFs uploaded and not failed count."""
    client, t = trial_client
    made = []
    for i, period in enumerate(["q1", "q2", "q3"]):
        ins = _inspect(client, t, _pdf(2 + i)).json()
        r = _create(client, t, ins, period)
        assert r.status_code == 201, r.text
        made.append(r.json()["version"]["id"])
    with db.session(system_context()) as s:
        for _ in range(4):      # drafts from a design change or an edit: not new PDFs
            s.execute(text("""INSERT INTO report_versions (tenant_id, report_id, version_no, source_file_id,
                                  source_sha256, status, created_from_version_id, created_by)
                              SELECT tenant_id, report_id, version_no + 10 + (SELECT count(*) FROM report_versions),
                                     source_file_id, source_sha256, 'processing', id, created_by
                              FROM report_versions WHERE id = :v"""), {"v": made[0]})
    st = client.get(f"/api/tenants/{t.id}/plan").json()["trial"]
    assert st["pdfs_today"] == 3 and st["daily_pdfs"] == 3        # never "7 of 3"
    assert _inspect(client, t, _pdf(2)).status_code == 402
    with db.session(system_context()) as s:
        s.execute(text("UPDATE report_versions SET status = 'failed' WHERE id = :v"), {"v": made[1]})
    assert client.get(f"/api/tenants/{t.id}/plan").json()["trial"]["pdfs_today"] == 2
    assert _inspect(client, t, _pdf(2)).status_code == 200        # the failed one's place is free again


def _spend(t, vid, credits: float) -> None:
    with db.session(system_context()) as s:
        s.execute(text("""INSERT INTO ai_usage (tenant_id, version_id, feature, provider, model, usd, credits)
                          VALUES (:t, :v, 'v2_read', 'gemini', 'm', 0.01, :c)"""),
                  {"t": t.id, "v": vid, "c": credits})


def test_a_failed_trial_build_gives_its_credits_back(trial_client):
    import uuid

    from app import pipeline
    from app.tenancy import tenant_context
    client, t = trial_client
    ins = _inspect(client, t, _pdf(2)).json()
    vid = uuid.UUID(_create(client, t, ins).json()["version"]["id"])
    ctx = tenant_context(None, t.id, Role.client_admin)
    _spend(t, vid, 12.5)
    assert client.get(f"/api/tenants/{t.id}/plan").json()["allowance"]["used"] == 13
    pipeline._fail(ctx, vid, "We couldn't read this PDF right now. Please try again.")
    assert client.get(f"/api/tenants/{t.id}/plan").json()["allowance"]["used"] == 0
    pipeline._fail(ctx, vid, "again")                              # nothing new spent: nothing more given back
    _spend(t, vid, 3)                                              # "Try again" spends, then fails again
    pipeline._fail(ctx, vid, "again")
    assert client.get(f"/api/tenants/{t.id}/plan").json()["allowance"]["used"] == 0
    with db.session(system_context()) as s:
        refunds = s.execute(text("SELECT credits FROM ai_usage WHERE version_id = :v AND feature = 'refund' "
                                 "ORDER BY id"), {"v": vid}).scalars().all()
    assert [float(c) for c in refunds] == [-12.5, -3.0]


def test_a_failed_build_on_a_paid_plan_is_still_charged(trial_client):
    import uuid

    from app import pipeline
    from app.tenancy import tenant_context
    client, t = trial_client
    ins = _inspect(client, t, _pdf(2)).json()
    vid = uuid.UUID(_create(client, t, ins).json()["version"]["id"])
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET plan = 'pro', ai_monthly_credit_limit = 2000 WHERE id = :t"), {"t": t.id})
    _spend(t, vid, 4)
    pipeline._fail(tenant_context(None, t.id, Role.client_admin), vid, "failed")
    with db.session(system_context()) as s:
        assert s.scalar(text("SELECT count(*) FROM ai_usage WHERE version_id = :v AND feature = 'refund'"),
                        {"v": vid}) == 0

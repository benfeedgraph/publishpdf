"""Deploying the v2 line over production's data and dashboard without breaking what is out there.

- a workspace renamed by migration 0017 (its slug was an id or a dashboard page name) keeps its
  old preview links: they answer with a 301 to the same page under the new name; downgrade gives
  the old slugs back;
- a published report rebuilt by v2 keeps its live web address (a v2 build otherwise names the
  page from the PDF's printed title);
- the report list reads each report's address without loading every report's whole document;
- the dashboard released before this (still served until the new one ships) keeps working:
  its "PDF or images" design upload and its plan cards."""

from __future__ import annotations

import os
import uuid

from sqlalchemy import create_engine, text

from app import db
from app.config import get_settings
from app.models import Report
from app.public import clear_caches
from app.tenancy import worker_context
from tests.conftest import make_tenant
from tests.test_pipeline_e2e import admin_client, drain  # noqa: F401
from tests.test_v2_pipeline import _base, _create, _pdf, v2_on  # noqa: F401


def _alembic():
    from alembic.config import Config
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "migrations"))
    return cfg


# ------------------------------------------------------------------ migration 0017


def test_renamed_workspaces_keep_their_old_slug_and_downgrade_gives_it_back():
    from alembic import command
    cfg = _alembic()
    owner = create_engine(os.environ["DATABASE_OWNER_URL"])
    command.downgrade(cfg, "0016")
    tag = uuid.uuid4().hex[:8]
    old_uuid = str(uuid.uuid4())
    try:
        with owner.begin() as c:
            c.execute(text("SELECT set_config('app.system', 'on', true)"))
            ids = {k: c.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :n) RETURNING id"),
                                {"s": s, "n": n}).scalar()
                   for k, s, n in (("uuid", old_uuid, f"Orbit {tag} Ltd"), ("page", "login", f"Login {tag} Co"),
                                   ("fine", f"fine-{tag}", f"Fine {tag}"))}
    finally:
        command.upgrade(cfg, "head")
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.system', 'on', true)"))
        slugs_ = dict(c.execute(text("SELECT id, slug FROM tenants WHERE id = ANY(:i)"), {"i": list(ids.values())}).all())
        assert slugs_[ids["uuid"]] == f"orbit-{tag}-ltd" and slugs_[ids["page"]] == f"login-{tag}-co"
        assert slugs_[ids["fine"]] == f"fine-{tag}"
        aliases = dict(c.execute(text("SELECT slug, tenant_id FROM tenant_slug_aliases WHERE tenant_id = ANY(:i)"),
                                 {"i": list(ids.values())}).all())
        assert aliases == {old_uuid: ids["uuid"], "login": ids["page"]}
    command.downgrade(cfg, "0016")
    try:
        with owner.begin() as c:
            c.execute(text("SELECT set_config('app.system', 'on', true)"))
            back = dict(c.execute(text("SELECT id, slug FROM tenants WHERE id = ANY(:i)"), {"i": list(ids.values())}).all())
            assert back == {ids["uuid"]: old_uuid, ids["page"]: "login", ids["fine"]: f"fine-{tag}"}
    finally:
        command.upgrade(cfg, "head")
        with owner.begin() as c:            # ("login" is a page name: no other test may meet it)
            c.execute(text("SELECT set_config('app.system', 'on', true)"))
            c.execute(text("DELETE FROM tenants WHERE id = ANY(:i)"), {"i": list(ids.values())})
    owner.dispose()


# ------------------------------------------------------------------ old preview links


def _alias(t, old: str) -> None:
    """(only migrations write aliases: the owner role here; the runtime role may only read them)"""
    owner = create_engine(os.environ["DATABASE_OWNER_URL"])
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.system', 'on', true)"))
        c.execute(text("INSERT INTO tenant_slug_aliases (slug, tenant_id) VALUES (:s, :t)"), {"s": old, "t": t.id})
    owner.dispose()
    clear_caches()


def test_an_old_preview_link_answers_with_a_301_to_the_same_page_under_the_new_name(client):
    t = make_tenant("Renamed Co")
    old = str(uuid.uuid4())
    _alias(t, old)
    r = client.get(f"/sites/{old}/fy2026/q2/results/?x=1", follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"] == get_settings().preview_origin(t.slug) + "/fy2026/q2/results/?x=1"
    # the preview host form too
    host = get_settings().preview_url_pattern.replace("{tenant_slug}", old)
    from fastapi.testclient import TestClient

    from app.public import app as public_app
    r = TestClient(public_app).get("/archive/", headers={"host": host}, follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"] == get_settings().preview_origin(t.slug) + "/archive/"


def test_an_unknown_slug_is_still_not_found_and_an_alias_never_beats_a_real_slug(client):
    assert client.get(f"/sites/{uuid.uuid4()}/", follow_redirects=False).status_code == 404
    a, b = make_tenant("Alpha Co"), make_tenant("Beta Co")
    _alias(b, a.slug)                    # (can't happen: an alias is never a slug a workspace can have)
    r = client.get(f"/sites/{a.slug}/", follow_redirects=False)
    assert r.status_code != 301          # a's own site answers, not a redirect to b's


# ------------------------------------------------------------------ a published report's address


def test_a_published_report_rebuilt_by_v2_keeps_its_live_address(admin_client, v2_on, monkeypatch):  # noqa: F811
    client, t, _ = admin_client
    cfg = get_settings()
    monkeypatch.setattr(cfg, "pipeline_v2", False)
    rid, vid1 = _create(client, t, _pdf())
    drain()
    old_path = client.get(f"/api/tenants/{t.id}/reports/{rid}").json()["path"]
    assert old_path == "/fy2026/q2/results/"
    with db.session(worker_context(t.id)) as s:          # published: its pages are live at old_path
        s.get(Report, uuid.UUID(rid)).live_version_id = uuid.UUID(vid1)
    monkeypatch.setattr(cfg, "pipeline_v2", True)
    # a corrected PDF, added as the report's next version (the person's choice in the form)
    rid2, vid2 = _create(client, t, _pdf() + b"\n% corrected\n", version_of=rid)
    assert rid2 == rid
    drain()
    schema = client.get(_base(t, rid, vid2) + "/schema").json()
    assert schema["schema_version"] == "2.0"
    assert schema["metadata"]["site_path"] == old_path    # not the printed title's address
    listed = {r["id"]: r["path"] for r in client.get(f"/api/tenants/{t.id}/reports").json()["reports"]}
    assert listed[rid] == old_path
    assert client.get(f"/api/tenants/{t.id}/reports/{rid}").json()["public_path"] == "/en-us" + old_path


def test_an_unpublished_report_takes_the_address_its_pdf_gives(admin_client, v2_on):  # noqa: F811
    client, t, _ = admin_client
    rid, vid = _create(client, t, _pdf())
    drain()
    path = client.get(_base(t, rid, vid) + "/schema").json()["metadata"]["site_path"]
    assert path and path != "/fy2026/q2/results/"
    listed = client.get(f"/api/tenants/{t.id}/reports").json()["reports"][0]
    assert listed["path"] == path and listed["public_path"] == "/en-us" + path


def test_the_report_list_never_loads_whole_documents(admin_client, v2_on):  # noqa: F811
    client, t, _ = admin_client
    _create(client, t, _pdf())
    drain()
    from sqlalchemy import event
    seen: list[str] = []

    def spy(conn, cursor, statement, params, context, executemany):
        seen.append(statement)
    engine = db.get_engine()
    event.listen(engine, "before_cursor_execute", spy)
    try:
        assert client.get(f"/api/tenants/{t.id}/reports").status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    assert seen
    loads = [q for q in seen if "report_versions.schema_json" in q and "->" not in q]
    assert not loads, loads


# ------------------------------------------------------------------ the dashboard released before


def test_the_old_dashboards_design_upload_reads_a_pdf_and_refuses_pictures_plainly(admin_client):  # noqa: F811
    client, t, _ = admin_client
    pdf = _pdf()
    r = client.post(f"/api/tenants/{t.id}/theme/analyze-references", files=[("images", ("brand.pdf", pdf, "application/pdf"))])
    assert r.status_code == 200, r.text
    assert r.json()["theme"]["colors"]
    r = client.post(f"/api/tenants/{t.id}/theme/analyze-references", files=[("images", ("shot.png", b"\x89PNG....", "image/png"))])
    assert r.status_code == 400 and "PDF" in r.json()["detail"]


def test_the_old_dashboards_plan_cards_never_show_a_wrong_price(admin_client):  # noqa: F811
    client, t, _ = admin_client
    plans = {p["key"]: p for p in client.get(f"/api/tenants/{t.id}/plan").json()["plans"]}
    assert plans["free"]["price_usd_month"] == 0
    assert all(plans[k]["price_usd_month"] is None for k in ("starter", "pro", "enterprise"))
    assert "price_inr_month" in plans["starter"]



# ------------------------------------------------------------------ settings left unset or blank


def test_every_new_setting_blank_or_unset_keeps_production_as_it_is(monkeypatch):
    from app.config import Settings
    from app.v2.build import provider_from_settings
    for k in ("GEMINI_API_KEY", "GEMINI_KEY", "GMI_API_KEY", "PIPELINE_V2", "RAZORPAY_ALLOW_LIVE"):
        monkeypatch.delenv(k, raising=False)
    for k in ("V2_PROVIDER", "GMI_BASE_URL", "GMI_MODEL", "GMI_PRICE_IN_PER_M", "GMI_PRICE_OUT_PER_M", "V2_CACHE_DIR",
              "RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET", "PLAN_PRICE_INR_STARTER",
              "PLAN_PRICE_INR_PRO", "CREDIT_PACKS"):
        monkeypatch.setenv(k, "")                 # a template's blank lines
    s = Settings()  # type: ignore[call-arg]
    # (v2 is on unless set off: production builds with v2 only; with no model key a build stops)
    assert s.pipeline_v2 is True and provider_from_settings(s) is None
    assert s.gmi_price_in_per_m is None and s.gmi_price_out_per_m is None
    assert s.razorpay_allow_live is False and not s.razorpay_webhook_secret
    assert s.plan_price_inr_starter is None and s.credit_pack_prices == []
    assert s.razorpay_api_url == "https://api.razorpay.com/v1" and s.razorpay_reconcile_after_minutes == 15


def test_downgrading_billing_with_credit_pack_payments_removes_them_and_keeps_plan_payments():
    # (0013's downgrade deleted the credit-pack rows without the system context: RLS hid them,
    # so the DELETE removed nothing and SET NOT NULL on payments.plan failed)
    from alembic import command
    cfg = _alembic()
    owner = create_engine(os.environ["DATABASE_OWNER_URL"])
    tag = uuid.uuid4().hex[:8]
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.system', 'on', true)"))
        t = c.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :s) RETURNING id"), {"s": f"pay-{tag}"}).scalar()
        for kind, plan, n in (("plan", "starter", 1), ("credits", None, 2)):
            c.execute(text("""INSERT INTO payments (tenant_id, kind, plan, amount_paise, credits, receipt, razorpay_order_id, status)
                              VALUES (:t, :k, :p, 100, 5, :r, :o, 'paid')"""),
                      {"t": t, "k": kind, "p": plan, "r": f"r-{tag}-{n}", "o": f"o-{tag}-{n}"})
    try:
        command.downgrade(cfg, "0012")
        with owner.begin() as c:
            c.execute(text("SELECT set_config('app.system', 'on', true)"))
            left = c.execute(text("SELECT plan FROM payments WHERE tenant_id = :t"), {"t": t}).scalars().all()
        assert left == ["starter"]
    finally:
        command.upgrade(cfg, "head")
    owner.dispose()

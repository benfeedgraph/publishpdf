"""Who may connect their own domain (app.plans.custom_domain_allowed): Starter, Pro and Enterprise,
platform admins and the shared demo workspace; not the Free plan or the free trial."""

from __future__ import annotations

from sqlalchemy import text

from app import db, plans
from app.tenancy import Role, system_context
from tests.conftest import add_member, make_tenant, make_user, sign_in, uniq


def on_plan(t, key: str, paid_through: str | None = None) -> None:
    """Put a workspace on a plan; `paid_through`: an SQL interval from now that its paid month ends
    (None: a plan with no end, as a platform admin assigns it)."""
    end = f"now() + interval '{paid_through}'" if paid_through else "NULL"
    with db.session(system_context()) as s:
        s.execute(text(f"UPDATE tenants SET plan = :p, ai_monthly_credit_limit = :lim, plan_paid_through = {end} "
                       "WHERE id = :t"), {"p": key, "lim": plans.allowance_for(key, 1000), "t": t.id})


def _admin_of(client, t):
    u = make_user()
    add_member(t, u, Role.client_admin)
    sign_in(client, u)
    return f"/api/tenants/{t.id}/domain"


def _domains(t) -> list[str]:
    with db.session(system_context()) as s:
        return s.execute(text("SELECT hostname FROM domains WHERE tenant_id = :t AND status <> 'removed'"),
                         {"t": t.id}).scalars().all()


def test_the_free_plan_cannot_connect_a_domain(client):
    t = make_tenant()
    url = _admin_of(client, t)
    assert client.get(url).json()["custom_domain_allowed"] is False
    r = client.post(url, json={"hostname": f"ir.{t.slug}.example.com"})
    assert r.status_code == 402 and "Starter, Pro and Enterprise" in r.json()["detail"]
    assert _domains(t) == []
    # A workspace made before plans existed (no plan) is on the Free plan too.
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET plan = NULL WHERE id = :t"), {"t": t.id})
    assert client.get(url).json()["custom_domain_allowed"] is False
    assert client.post(url, json={"hostname": f"ir.{t.slug}.example.com"}).status_code == 402


def test_the_free_trial_cannot_connect_a_domain(client, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "trial_enabled", True)
    t = make_tenant()
    on_plan(t, plans.DEFAULT_PLAN)
    url = _admin_of(client, t)
    assert client.get(url).json()["custom_domain_allowed"] is False
    assert client.post(url, json={"hostname": f"ir.{t.slug}.example.com"}).status_code == 402


def test_paid_plans_connect_a_domain(client):
    for key in sorted(plans.DOMAIN_PLANS):
        t = make_tenant()
        on_plan(t, key, "20 days" if plans.payable(key) else None)
        url = _admin_of(client, t)
        assert client.get(url).json()["custom_domain_allowed"] is True, key
        host = f"ir.{t.slug}.example.com"
        r = client.post(url, json={"hostname": host})
        assert r.status_code == 201, (key, r.text)
        assert r.json()["hostname"] == host and _domains(t) == [host]


def test_a_paid_month_that_has_ended_is_the_free_plan(client):
    """Before anything lapses the plan (app.plans.lapse_if_due), a Starter month that has ended
    already can't connect a domain."""
    t = make_tenant()
    on_plan(t, "starter", "-1 minute")
    url = _admin_of(client, t)
    assert client.get(url).json()["custom_domain_allowed"] is False
    assert client.post(url, json={"hostname": f"ir.{t.slug}.example.com"}).status_code == 402
    with db.session(system_context()) as s:
        assert s.execute(text("SELECT plan FROM tenants WHERE id = :t"), {"t": t.id}).scalar() == "starter"


def test_a_domain_connected_on_a_paid_plan_keeps_working_after_it_ends(client, monkeypatch):
    from app import domain_jobs, domains
    monkeypatch.setattr(domain_jobs, "RESOLVER", lambda h: domains.DnsView(None, "nxdomain", [], []))
    monkeypatch.setattr(domain_jobs, "TLS_PROBE", lambda h: (False, None, "no cert"))
    t = make_tenant()
    on_plan(t, "starter", "20 days")
    url = _admin_of(client, t)
    host = f"ir.{t.slug}.example.com"
    assert client.post(url, json={"hostname": host}).status_code == 201
    on_plan(t, plans.DEFAULT_PLAN)
    r = client.get(url).json()
    assert r["custom_domain_allowed"] is False and r["domain"]["hostname"] == host
    checked = client.post(url + "/check")
    assert checked.status_code == 200 and checked.json()["failure_code"] == "cname_missing"
    assert client.delete(url).status_code == 204
    assert client.post(url, json={"hostname": host}).status_code == 402


def test_the_demo_workspace_connects_a_domain(client):
    from app.security.auth import DEMO_SLUG
    assert client.post("/api/auth/demo").status_code == 200
    tenant = next(x for x in client.get("/api/auth/me").json()["tenants"] if x["slug"] == DEMO_SLUG)
    url = f"/api/tenants/{tenant['id']}/domain"
    client.delete(url)                              # one domain at a time: clear any an earlier test left
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET plan = :p WHERE id = :t"), {"p": plans.DEFAULT_PLAN, "t": tenant["id"]})
    assert client.get(url).json()["custom_domain_allowed"] is True
    host = f"{uniq('demo')}.example.com"
    assert client.post(url, json={"hostname": host}).status_code == 201
    assert client.delete(url).status_code == 204


def test_a_platform_admin_connects_a_domain_for_a_free_workspace(client):
    t = make_tenant()
    on_plan(t, plans.DEFAULT_PLAN)
    member = make_user()
    add_member(t, member, Role.client_admin)
    sign_in(client, make_user(platform_admin=True))
    url = f"/api/tenants/{t.id}/domain"
    assert client.get(url).json()["custom_domain_allowed"] is True
    host = f"ir.{t.slug}.example.com"
    assert client.post(url, json={"hostname": host}).status_code == 201
    assert _domains(t) == [host]
    # The workspace's own admin still sees it isn't on a plan that connects one.
    sign_in(client, member)
    r = client.get(url).json()
    assert r["custom_domain_allowed"] is False and r["domain"]["hostname"] == host

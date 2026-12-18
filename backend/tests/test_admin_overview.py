"""Platform admin overview and accounts (app.admin_overview): who is on which plan, trials, and
changing a plan from the accounts list."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app import db
from app.config import get_settings
from app.tenancy import Role, system_context
from tests.conftest import add_member, make_tenant, make_user, sign_in


@pytest.fixture
def on_trial(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "trial_enabled", True)
    monkeypatch.setattr(cfg, "trial_days", 7)
    monkeypatch.setattr(cfg, "trial_credits", 150)
    return cfg


def _trial_started(t, days_ago: int) -> None:
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET trial_started_at = now() - make_interval(days => :d) WHERE id = :t"),
                  {"d": days_ago, "t": t.id})


def _ws(body, t):
    return next(w for w in body["workspaces"] if w["id"] == str(t.id))


def test_only_platform_admins_see_the_overview_and_accounts(client):
    t, u = make_tenant(), make_user()
    add_member(t, u, Role.client_admin)
    sign_in(client, u)
    assert client.get("/api/admin/overview").status_code == 403
    assert client.get("/api/admin/accounts").status_code == 403


def test_accounts_list_people_with_their_workspace_plan_and_trial(client, on_trial):
    t, owner, reviewer = make_tenant("Trial Co"), make_user(), make_user()
    add_member(t, owner, Role.client_admin)
    add_member(t, reviewer, Role.client_reviewer)
    _trial_started(t, 2)
    loner = make_user()                         # signed up, no workspace yet
    sign_in(client, make_user(platform_admin=True))

    body = client.get("/api/admin/accounts").json()
    by_email = {a["email"]: a for a in body["accounts"]}
    assert by_email[owner.email]["workspaces"] == [{"id": str(t.id), "role": "client_admin"}]
    assert by_email[reviewer.email]["workspaces"] == [{"id": str(t.id), "role": "client_reviewer"}]
    assert by_email[loner.email]["workspaces"] == []
    assert by_email[owner.email]["last_sign_in"] is None

    w = _ws(body, t)
    assert w["state"] == "trial" and w["trial"]["days_left"] == 5 and not w["trial"]["ended"]
    assert w["credit_limit"] == 150 and w["credits_used"] == 0 and w["members"] == 2


def test_a_plan_changed_from_the_list_shows_as_paid_and_clears_the_request(client, on_trial):
    t, u = make_tenant("Upgrade Co"), make_user()
    add_member(t, u, Role.client_admin)
    _trial_started(t, 9)                        # the 7-day trial is over
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET plan_requested = 'pro', plan_requested_at = now() WHERE id = :t"), {"t": t.id})
    sign_in(client, make_user(platform_admin=True))

    ov = client.get("/api/admin/overview").json()
    assert str(t.id) in {w["id"] for w in ov["upgrade_requests"]}
    assert str(t.id) in {w["id"] for w in ov["trials_ended"]}
    req = next(w for w in ov["upgrade_requests"] if w["id"] == str(t.id))
    assert req["requested"] == "pro" and req["emails"] == [u.email]

    r = client.put(f"/api/admin/tenants/{t.id}/plan", json={"plan": "pro"})
    assert r.status_code == 200, r.text

    w = _ws(client.get("/api/admin/accounts").json(), t)
    assert w["plan"] == "pro" and w["state"] == "paid" and w["trial"] is None
    assert w["credit_limit"] == 2000 and w["paid_through"] is None and w["requested"] is None
    ov = client.get("/api/admin/overview").json()
    assert str(t.id) not in {w["id"] for w in ov["upgrade_requests"] + ov["trials_ended"]}
    assert ov["counts"]["paid"] >= 1


def test_overview_lists_trials_ending_soon_and_recent_signups(client, on_trial):
    t, u = make_tenant("Ending Co"), make_user()
    add_member(t, u, Role.client_admin)
    _trial_started(t, 6)                        # one day left
    sign_in(client, make_user(platform_admin=True))

    ov = client.get("/api/admin/overview").json()
    ending = next(w for w in ov["trials_ending"] if w["id"] == str(t.id))
    assert ending["trial"]["days_left"] == 1 and ending["emails"] == [u.email]
    assert {"accounts", "workspaces", "trial", "paid", "uploads_7d", "credits_month", "revenue_month_inr"} <= ov["counts"].keys()
    signup = next(a for a in ov["recent_signups"] if a["email"] == u.email)
    assert signup["workspace"]["id"] == str(t.id) and signup["workspace"]["state"] == "trial"

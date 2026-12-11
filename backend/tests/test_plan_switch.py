"""Changing plan while a paid month runs, and what each plan unlocks.

- Moving up (Starter to Pro) starts the new plan now and takes the unused part of the current
  month off its price; moving down (Pro to Starter) is paid now and starts when the paid month
  ends, so nothing already paid for is lost. Another month of the same plan follows the paid one.
- A workspace with no plan set, on the free trial, is shown as on the free trial.
- Your own domain needs Starter; Markdown/JSON/CSV copies and full AI on 100+ page PDFs need Pro.
Razorpay is the local stand-in from tests/test_plan_payments.py.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app import db, plans
from app.config import get_settings
from app.tenancy import system_context
from tests.test_plan_payments import PRO_INR, STARTER_INR, _admin, _pay, _tenant_row, razorpay, sign  # noqa: F401


def _paid(client, t, plan: str, n: int = 1) -> dict:
    o = _pay(client, t, plan)
    pid = "pay_Sw" + secrets.token_hex(6)
    r = client.post(f"/api/tenants/{t.id}/plan/checkout/verify",
                    json={"razorpay_order_id": o["order_id"], "razorpay_payment_id": pid,
                          "razorpay_signature": sign(o["order_id"], pid)})
    assert r.status_code == 200, r.text
    return {**o, **r.json()}


def _quote(client, t, plan: str) -> dict:
    st = client.get(f"/api/tenants/{t.id}/plan").json()
    return next(p for p in st["plans"] if p["key"] == plan)["quote"]


def _age_month(t, days: int) -> None:
    """Move the running paid month `days` into the past (as if paid that long ago)."""
    with db.session(system_context()) as s:
        s.execute(text("""UPDATE payments SET period_start = period_start - make_interval(days => :d),
                                              period_end = period_end - make_interval(days => :d)
                          WHERE tenant_id = :t AND kind = 'plan' AND status = 'paid'"""), {"d": days, "t": t.id})
        s.execute(text("UPDATE tenants SET plan_paid_through = plan_paid_through - make_interval(days => :d) WHERE id = :t"),
                  {"d": days, "t": t.id})


def test_with_no_paid_month_every_plan_is_a_new_month_at_its_price(client, razorpay):
    t = _admin(client)
    q = _quote(client, t, "pro")
    assert q["action"] == "new" and q["amount_inr"] == PRO_INR and q["credit_inr"] == 0 and q["blocked"] is None


def test_moving_up_starts_now_and_takes_the_unused_part_of_the_month_off(client, razorpay):
    t = _admin(client)
    _paid(client, t, "starter")
    _age_month(t, 10)                                     # about a third of the Starter month used
    q = _quote(client, t, "pro")
    assert q["action"] == "upgrade"
    assert 0.6 * STARTER_INR < q["credit_inr"] < 0.7 * STARTER_INR
    assert q["amount_inr"] == round(PRO_INR - q["credit_inr"], 2)
    o = _pay(client, t, "pro")
    assert o["amount"] == round(q["amount_inr"] * 100) and razorpay.calls[-1]["body"]["notes"]["switch"] == "upgrade"
    _paid(client, t, "pro", 2)
    row = _tenant_row(t)
    assert row.plan == "pro" and row.lim == 2000
    assert timedelta(days=27) < row.plan_paid_through - datetime.now(timezone.utc) < timedelta(days=32)


def test_moving_down_is_booked_for_the_end_of_the_paid_month(client, razorpay):
    t = _admin(client)
    _paid(client, t, "pro")
    pro_until = _tenant_row(t).plan_paid_through
    q = _quote(client, t, "starter")
    assert q["action"] == "downgrade" and q["amount_inr"] == STARTER_INR
    assert datetime.fromisoformat(q["starts_at"]) == pro_until
    _paid(client, t, "starter", 2)
    row = _tenant_row(t)
    assert row.plan == "pro" and row.lim == 2000 and row.plan_paid_through == pro_until     # Pro keeps running
    st = client.get(f"/api/tenants/{t.id}/plan").json()
    assert st["next"]["plan"] == "starter" and datetime.fromisoformat(st["next"]["starts_at"]) == pro_until
    # while it's booked, another change waits until it has started
    assert all(p["quote"]["blocked"] for p in st["plans"] if p["quote"])
    r = client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": "pro"})
    assert r.status_code == 409 and "already booked" in r.json()["detail"]
    # the Pro month ends: the workspace moves to Starter for its paid month, not to Free
    _age_month_tenant_only(t, 31)
    st = client.get(f"/api/tenants/{t.id}/plan").json()
    row = _tenant_row(t)
    assert st["plan"] == "starter" and row.lim == 500 and st["next"] is None
    assert row.plan_paid_through > datetime.now(timezone.utc)


def _age_month_tenant_only(t, days: int) -> None:
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET plan_paid_through = now() - interval '1 minute' WHERE id = :t"), {"t": t.id})


def test_another_month_of_the_same_plan_follows_the_paid_one(client, razorpay):
    t = _admin(client)
    _paid(client, t, "starter")
    until = _tenant_row(t).plan_paid_through
    q = _quote(client, t, "starter")
    assert q["action"] == "renew" and datetime.fromisoformat(q["starts_at"]) == until


def test_a_workspace_with_no_plan_on_the_trial_is_shown_on_the_free_trial(client, razorpay, monkeypatch):
    monkeypatch.setattr(get_settings(), "trial_enabled", True)
    t = _admin(client)
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET plan = NULL WHERE id = :t"), {"t": t.id})
    st = client.get(f"/api/tenants/{t.id}/plan").json()
    assert st["trial"] is not None and st["plan"] == "free" and st["plan_info"]["name"] == "Free trial"
    assert st["features"] == {"custom_domain": False, "data_exports": False, "long_ai": False}


def test_each_plan_unlocks_what_the_pricing_page_says():
    assert not plans.has("free", "custom_domain") and plans.has("starter", "custom_domain")
    assert not plans.has("starter", "data_exports") and plans.has("pro", "data_exports")
    assert not plans.has("starter", "long_ai") and plans.has("pro", "long_ai") and plans.has("enterprise", "long_ai")
    assert plans.lowest_plan("custom_domain") == "Starter" and plans.lowest_plan("data_exports") == "Pro"


def test_your_own_domain_needs_starter(client, razorpay):
    t = _admin(client)
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET plan = 'free' WHERE id = :t"), {"t": t.id})
    r = client.post(f"/api/tenants/{t.id}/domain", json={"hostname": "ir.example.com"})
    assert r.status_code == 402 and r.json()["field"] == "upgrade" and "Starter" in r.json()["detail"]
    _paid(client, t, "starter")
    r = client.post(f"/api/tenants/{t.id}/domain", json={"hostname": f"ir-{t.slug}.example.com"})
    assert r.status_code == 201, r.text

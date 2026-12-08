"""Paying for a plan with Razorpay: server-priced orders, signature checks, one count per
payment, failures, the webhook, admin-only access and the end of a paid month.

Razorpay itself is a local stand-in here: its Orders API is a fake behind httpx (it checks
the request the way Razorpay documents it), and signatures are made with a test secret.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import string
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import text

from app import db, payments, plans
from app.config import Settings, get_settings
from app.tenancy import Role, system_context
from tests.conftest import add_member, make_tenant, make_user, sign_in

KEY_ID, KEY_SECRET, HOOK_SECRET = "rzp_test_StandInKey01", "stand-in-secret-not-real", "stand-in-webhook-secret"
# Stand-in monthly prices (whole rupees), set the way a deploy sets PLAN_PRICE_INR_*.
STARTER_INR, PRO_INR = 1234, 5678
ORDERS_URL = "https://api.razorpay.com/v1/orders"


class FakeOrders:
    """Razorpay's Orders API as documented: basic auth key_id:key_secret, amount in paise
    (integer), currency INR, receipt of at most 40 characters, notes."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.fail_with: tuple[int, dict] | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        auth = base64.b64decode(request.headers["authorization"].split(" ", 1)[1]).decode()
        assert request.headers.get("user-agent") == "PublishPDF-backend/1.0"
        if request.method == "GET":
            # After a verified payment the server asks how it was paid (tests/test_billing.py covers it).
            return httpx.Response(404, json={"error": {"code": "BAD_REQUEST_ERROR", "description": "The id provided does not exist"}})
        body = json.loads(request.content)
        if str(request.url).endswith("/customers"):
            # Each order first makes the workspace's Razorpay customer (tests/test_billing.py covers it).
            return httpx.Response(200, json={"id": "cust_" + secrets.token_hex(7), "entity": "customer",
                                             "notes": body.get("notes") or {}})
        self.calls.append({"url": str(request.url), "auth": auth, "body": body})
        if self.fail_with:
            return httpx.Response(self.fail_with[0], json=self.fail_with[1])
        if auth != f"{KEY_ID}:{KEY_SECRET}":
            return httpx.Response(401, json={"error": {"code": "BAD_REQUEST_ERROR", "description": "Authentication failed"}})
        assert request.method == "POST" and str(request.url) == ORDERS_URL
        assert isinstance(body["amount"], int) and body["currency"] == "INR"
        assert 0 < len(body["receipt"]) <= 40 and isinstance(body["notes"], dict)
        oid = "order_" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(14))
        return httpx.Response(200, json={"id": oid, "entity": "order", "amount": body["amount"], "amount_paid": 0,
                                         "amount_due": body["amount"], "currency": "INR", "receipt": body["receipt"],
                                         "status": "created", "attempts": 0, "notes": body["notes"],
                                         "created_at": int(datetime.now(timezone.utc).timestamp())})


@pytest.fixture
def razorpay(monkeypatch):
    fake = FakeOrders()
    real_client = httpx.Client(transport=httpx.MockTransport(fake.handler))
    monkeypatch.setattr(httpx, "post", lambda url, **kw: real_client.post(url, **kw))
    monkeypatch.setattr(httpx, "get", lambda url, **kw: real_client.get(url, **kw))
    cfg = get_settings()
    monkeypatch.setattr(cfg, "razorpay_key_id", KEY_ID)
    monkeypatch.setattr(cfg, "razorpay_key_secret", KEY_SECRET)
    monkeypatch.setattr(cfg, "razorpay_webhook_secret", None)
    monkeypatch.setattr(cfg, "razorpay_api_url", "https://api.razorpay.com/v1")
    monkeypatch.setattr(cfg, "plan_price_inr_starter", STARTER_INR)
    monkeypatch.setattr(cfg, "plan_price_inr_pro", PRO_INR)
    yield fake
    real_client.close()


def sign(order_id: str, payment_id: str, secret: str = KEY_SECRET) -> str:
    return hmac.new(secret.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()


def _admin(client, role=Role.client_admin):
    t, u = make_tenant(), make_user()
    add_member(t, u, role)
    sign_in(client, u)
    return t


def _tenant_row(t):
    with db.session(system_context()) as s:
        return s.execute(text("SELECT plan, ai_monthly_credit_limit AS lim, plan_paid_through FROM tenants WHERE id = :t"),
                         {"t": t.id}).one()


def _audits(t, action):
    with db.session(system_context()) as s:
        return s.scalar(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = :a"), {"t": t.id, "a": action})


def _pay(client, t, plan="pro"):
    r = client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": plan})
    assert r.status_code == 200, r.text
    return r.json()


def test_the_plan_table_is_in_rupees_and_says_what_a_credit_buys(client, razorpay):
    t = _admin(client)
    st = client.get(f"/api/tenants/{t.id}/plan").json()
    by = {p["key"]: p for p in st["plans"]}
    assert [p["key"] for p in st["plans"]] == ["free", "starter", "pro", "enterprise"]
    assert by["starter"]["price_inr_month"] == STARTER_INR and by["pro"]["price_inr_month"] == PRO_INR
    assert by["free"]["price_inr_month"] == 0 and by["enterprise"]["price_inr_month"] is None
    assert [p["credits"] for p in st["plans"]] == [50, 500, 2000, None]
    assert by["starter"]["payable"] and by["pro"]["payable"] and not by["free"]["payable"] and not by["enterprise"]["payable"]
    assert by["pro"]["per_credit_inr"] == round(by["pro"]["price_inr_month"] / by["pro"]["credits"], 2)
    assert st["reference_pages"] == plans.REFERENCE_PAGES and st["build_credits"] > 0
    assert by["free"]["builds"] == by["free"]["credits"] // st["build_credits"]
    assert st["renews_on"] > st["month_start"] and st["paid_through"] is None
    assert plans.price_paise("pro") == by["pro"]["price_inr_month"] * 100


def test_without_keys_the_page_works_and_pay_says_payments_are_not_set_up(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "razorpay_key_id", None)
    monkeypatch.setattr(get_settings(), "razorpay_key_secret", None)
    t = _admin(client)
    st = client.get(f"/api/tenants/{t.id}/plan")
    assert st.status_code == 200 and st.json()["payments_ready"] is False
    assert client.get(f"/api/tenants/{t.id}/payments").json() == {"payments": []}
    r = client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": "pro"})
    assert r.status_code == 400 and r.json()["detail"] == "Payments aren't set up on this platform yet."
    r = client.post(f"/api/tenants/{t.id}/plan/checkout/verify", json={
        "razorpay_order_id": "order_abc", "razorpay_payment_id": "pay_abc", "razorpay_signature": "0" * 64})
    assert r.status_code == 400 and "set up" in r.json()["detail"]


def test_with_no_price_set_a_plan_shows_none_and_checkout_is_refused(client, razorpay, monkeypatch):
    """No PLAN_PRICE_INR_* (the default): the card has no price, no per-credit price and no
    builds-per-price line, and checkout is refused before Razorpay is asked, so nothing is charged."""
    cfg = get_settings()
    monkeypatch.setattr(cfg, "plan_price_inr_starter", None)
    monkeypatch.setattr(cfg, "plan_price_inr_pro", None)
    t = _admin(client)
    st = client.get(f"/api/tenants/{t.id}/plan").json()
    by = {p["key"]: p for p in st["plans"]}
    for k in ("starter", "pro"):
        assert by[k]["price_inr_month"] is None and by[k]["per_credit_inr"] is None and by[k]["builds"] is None
        assert by[k]["payable"] and by[k]["credits"] == plans.BY_KEY[k]["credits"]
    assert by["free"]["price_inr_month"] == 0 and by["free"]["builds"] is not None
    assert by["enterprise"]["price_inr_month"] is None and not by["enterprise"]["payable"]
    for k in ("starter", "pro"):
        r = client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": k})
        assert r.status_code == 400 and r.json()["detail"] == payments.NOT_SET_UP
        with pytest.raises(ValueError):
            plans.price_paise(k)
    assert razorpay.calls == []
    with db.session(system_context()) as s:
        assert s.scalar(text("SELECT count(*) FROM payments WHERE tenant_id = :t"), {"t": t.id}) == 0
    assert _tenant_row(t).plan is None
    # one plan priced, the other not: only the priced one opens an order
    monkeypatch.setattr(cfg, "plan_price_inr_pro", PRO_INR)
    assert client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": "starter"}).status_code == 400
    assert _pay(client, t, "pro")["amount"] == PRO_INR * 100 and len(razorpay.calls) == 1


def test_the_configured_price_is_the_order_amount_in_paise(client, razorpay, monkeypatch):
    t = _admin(client)
    monkeypatch.setattr(get_settings(), "plan_price_inr_starter", 2999)
    st = client.get(f"/api/tenants/{t.id}/plan").json()
    starter = next(p for p in st["plans"] if p["key"] == "starter")
    assert starter["price_inr_month"] == 2999 and starter["per_credit_inr"] == round(2999 / starter["credits"], 2)
    assert starter["builds"] == starter["credits"] // st["build_credits"]
    o = _pay(client, t, "starter")
    assert razorpay.calls[-1]["body"]["amount"] == o["amount"] == 299900 == plans.price_paise("starter")
    with db.session(system_context()) as s:
        assert s.scalar(text("SELECT amount_paise FROM payments WHERE razorpay_order_id = :o"), {"o": o["order_id"]}) == 299900


@pytest.mark.parametrize("bad", ["0", "-500", "12.50", "1,500", "₹1500", "1500 INR", "abc", "1e3", "١٥٠٠"])
def test_a_bad_price_setting_is_rejected_when_settings_load(monkeypatch, bad):
    monkeypatch.setenv("PLAN_PRICE_INR_STARTER", bad)
    with pytest.raises(ValidationError, match="PLAN_PRICE_INR_STARTER"):
        Settings()


def test_an_empty_price_setting_is_unset_and_a_whole_number_is_read(monkeypatch):
    monkeypatch.setenv("PLAN_PRICE_INR_STARTER", " ")
    monkeypatch.setenv("PLAN_PRICE_INR_PRO", " 4200 ")
    cfg = Settings()
    assert cfg.plan_price_inr_starter is None and cfg.plan_price_inr_pro == 4200


def test_the_order_is_priced_from_the_server_table_never_the_browser(client, razorpay):
    t = _admin(client)
    r = client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": "pro", "amount": 100, "price_inr_month": 1})
    assert r.status_code == 200, r.text
    o = r.json()
    call = razorpay.calls[-1]
    assert call["url"] == ORDERS_URL and call["auth"] == f"{KEY_ID}:{KEY_SECRET}"
    assert call["body"]["amount"] == plans.price_paise("pro") == o["amount"] and o["currency"] == "INR"
    assert call["body"]["notes"]["plan"] == "pro" and len(call["body"]["receipt"]) <= 40
    assert o["key_id"] == KEY_ID and o["order_id"].startswith("order_") and "secret" not in json.dumps(o).lower()
    assert o["description"] == "Pro · 1 month"
    for bad in ("free", "enterprise", "gold"):
        assert client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": bad}).status_code == 422
    # an order nobody paid isn't a payment yet
    assert client.get(f"/api/tenants/{t.id}/payments").json()["payments"] == []


def test_razorpay_refusing_the_order_is_a_plain_message_and_nothing_is_kept(client, razorpay):
    t = _admin(client)
    razorpay.fail_with = (401, {"error": {"code": "BAD_REQUEST_ERROR", "description": "Authentication failed"}})
    r = client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": "starter"})
    assert r.status_code == 502 and "Authentication failed" in r.json()["detail"] and KEY_SECRET not in r.text
    with db.session(system_context()) as s:
        assert s.scalar(text("SELECT count(*) FROM payments WHERE tenant_id = :t"), {"t": t.id}) == 0


def test_a_good_signature_starts_the_plan_with_its_credits_once(client, razorpay):
    t = _admin(client)
    o = _pay(client, t, "pro")
    done = {"razorpay_order_id": o["order_id"], "razorpay_payment_id": "pay_StandIn0000001",
            "razorpay_signature": sign(o["order_id"], "pay_StandIn0000001")}
    r = client.post(f"/api/tenants/{t.id}/plan/checkout/verify", json=done)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["counted"] is True and body["payment"]["status"] == "paid"
    assert body["payment"]["payment_id"] == "pay_StandIn0000001" and body["payment"]["amount_paise"] == plans.price_paise("pro")
    row = _tenant_row(t)
    assert row.plan == "pro" and row.lim == plans.BY_KEY["pro"]["credits"]
    month = row.plan_paid_through - datetime.now(timezone.utc)
    assert timedelta(days=27) < month < timedelta(days=32)
    assert body["plan_state"]["plan"] == "pro" and body["plan_state"]["allowance"]["limit"] == 2000
    assert body["plan_state"]["paid_through"] is not None
    # the same payment again (a double click, a replay): nothing more is given
    again = client.post(f"/api/tenants/{t.id}/plan/checkout/verify", json=done)
    assert again.status_code == 200 and again.json()["counted"] is False
    assert _tenant_row(t).plan_paid_through == row.plan_paid_through and _audits(t, "tenant.plan_paid") == 1
    pays = client.get(f"/api/tenants/{t.id}/payments").json()["payments"]
    assert len(pays) == 1 and pays[0]["status"] == "paid" and pays[0]["paid_through"]


def test_a_bad_or_borrowed_signature_changes_nothing(client, razorpay):
    t = _admin(client)
    o = _pay(client, t, "starter")
    for pid, sig in [("pay_StandIn0000002", "0" * 64),
                     ("pay_StandIn0000002", sign(o["order_id"], "pay_StandIn0000002", "another-secret")),
                     ("pay_StandIn0000003", sign(o["order_id"], "pay_StandIn0000002")),   # signed for another payment
                     ("pay_StandIn0000002", "not hex at all")]:
        r = client.post(f"/api/tenants/{t.id}/plan/checkout/verify",
                        json={"razorpay_order_id": o["order_id"], "razorpay_payment_id": pid, "razorpay_signature": sig})
        assert r.status_code == 400 and "couldn't be verified" in r.json()["detail"]
    row = _tenant_row(t)
    assert row.plan is None and row.plan_paid_through is None and _audits(t, "tenant.plan_paid") == 0
    # another workspace's order can't be claimed, even with its real signature
    other = _admin(client)
    r = client.post(f"/api/tenants/{other.id}/plan/checkout/verify", json={
        "razorpay_order_id": o["order_id"], "razorpay_payment_id": "pay_StandIn0000002",
        "razorpay_signature": sign(o["order_id"], "pay_StandIn0000002")})
    assert r.status_code == 404 and _tenant_row(other).plan is None


def test_signature_check_matches_razorpays_formula():
    order_id, payment_id = "order_IEIaMR65cu6nz3", "pay_IH4NVgf4Dreq1l"
    expected = hmac.new(KEY_SECRET.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()
    assert payments.signature_ok(order_id, payment_id, expected, KEY_SECRET)
    assert not payments.signature_ok(order_id, payment_id, expected.upper(), KEY_SECRET)
    assert not payments.signature_ok(order_id, payment_id, expected[:-1], KEY_SECRET)
    assert not payments.signature_ok(order_id, payment_id, None, KEY_SECRET)
    raw = b'{"event":"payment.captured"}'
    assert payments.webhook_signature_ok(raw, hmac.new(HOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest(), HOOK_SECRET)
    assert not payments.webhook_signature_ok(raw + b" ", hmac.new(HOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest(), HOOK_SECRET)


def test_a_failed_payment_is_kept_with_razorpays_reason_and_the_plan_stays(client, razorpay):
    t = _admin(client)
    o = _pay(client, t, "pro")
    r = client.post(f"/api/tenants/{t.id}/plan/checkout/failed", json={
        "razorpay_order_id": o["order_id"], "razorpay_payment_id": "pay_StandInFail01",
        "description": "Your bank declined this payment (test)."})
    assert r.status_code == 200 and r.json()["payment"]["status"] == "failed"
    assert r.json()["payment"]["reason"] == "Your bank declined this payment (test)."
    assert _tenant_row(t).plan is None and _audits(t, "tenant.payment_failed") == 1
    pays = client.get(f"/api/tenants/{t.id}/payments").json()["payments"]
    assert [p["status"] for p in pays] == ["failed"] and pays[0]["payment_id"] is None and pays[0]["order_id"] == o["order_id"]
    # Checkout lets the payer retry on the same order: a later success still counts
    pid = "pay_StandInRetry1"
    r = client.post(f"/api/tenants/{t.id}/plan/checkout/verify", json={
        "razorpay_order_id": o["order_id"], "razorpay_payment_id": pid, "razorpay_signature": sign(o["order_id"], pid)})
    assert r.json()["counted"] is True and _tenant_row(t).plan == "pro"
    # and a late failure never undoes a paid order
    client.post(f"/api/tenants/{t.id}/plan/checkout/failed", json={"razorpay_order_id": o["order_id"], "description": "late"})
    assert client.get(f"/api/tenants/{t.id}/payments").json()["payments"][0]["status"] == "paid"


def test_only_workspace_admins_can_pay_others_see_it_read_only(client, razorpay):
    t, admin, reviewer = make_tenant(), make_user(), make_user()
    add_member(t, admin, Role.client_admin)
    add_member(t, reviewer, Role.client_reviewer)
    sign_in(client, admin)
    o = _pay(client, t, "pro")
    sign_in(client, reviewer)
    assert client.get(f"/api/tenants/{t.id}/plan").status_code == 200
    assert client.get(f"/api/tenants/{t.id}/payments").status_code == 200
    assert client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": "pro"}).status_code == 403
    pid = "pay_StandIn0000009"
    done = {"razorpay_order_id": o["order_id"], "razorpay_payment_id": pid, "razorpay_signature": sign(o["order_id"], pid)}
    assert client.post(f"/api/tenants/{t.id}/plan/checkout/verify", json=done).status_code == 403
    assert client.post(f"/api/tenants/{t.id}/plan/checkout/failed", json={"razorpay_order_id": o["order_id"]}).status_code == 403
    assert _tenant_row(t).plan is None
    outsider = make_user()
    sign_in(client, outsider)
    assert client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": "pro"}).status_code == 404


def _hook(client, event: dict, secret: str | None = HOOK_SECRET):
    """Razorpay's delivery: the raw body and its signature, without the dashboard's CSRF header."""
    raw = json.dumps(event).encode()
    headers = {"content-type": "application/json", "x-ppdf-csrf": "0"}
    if secret:
        headers["x-razorpay-signature"] = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post("/api/payments/razorpay/webhook", content=raw, headers=headers)


def _event(kind, order_id, pid, amount, **extra):
    return {"entity": "event", "event": kind, "contains": ["payment"],
            "payload": {"payment": {"entity": {"id": pid, "entity": "payment", "amount": amount, "currency": "INR",
                                               "status": "captured" if kind == "payment.captured" else "failed",
                                               "order_id": order_id, **extra}}}}


def test_webhook_counts_a_captured_payment_once_and_checks_its_signature(client, razorpay, monkeypatch):
    t = _admin(client)
    o = _pay(client, t, "starter")
    ev = _event("payment.captured", o["order_id"], "pay_StandInHook01", o["amount"])
    assert _hook(client, ev).status_code == 404                       # no webhook secret set: not set up
    monkeypatch.setattr(get_settings(), "razorpay_webhook_secret", HOOK_SECRET)
    assert _hook(client, ev, secret="wrong-secret").status_code == 400
    assert _hook(client, ev, secret=None).status_code == 400
    assert _tenant_row(t).plan is None
    wrong_amount = _event("payment.captured", o["order_id"], "pay_StandInHook01", o["amount"] - 100)
    assert _hook(client, wrong_amount).json()["handled"] is False and _tenant_row(t).plan is None
    r = _hook(client, ev)                                              # no CSRF header, no cookie: signature only
    assert r.status_code == 200 and r.json()["handled"] is True
    first = _tenant_row(t)
    assert first.plan == "starter" and first.lim == plans.BY_KEY["starter"]["credits"]
    # Razorpay delivers again, and the browser's handler arrives too: still one month
    assert _hook(client, ev).status_code == 200
    pid = "pay_StandInHook01"
    r = client.post(f"/api/tenants/{t.id}/plan/checkout/verify", json={
        "razorpay_order_id": o["order_id"], "razorpay_payment_id": pid, "razorpay_signature": sign(o["order_id"], pid)})
    assert r.json()["counted"] is False
    assert _tenant_row(t).plan_paid_through == first.plan_paid_through and _audits(t, "tenant.plan_paid") == 1
    # a failure event after the capture doesn't undo it
    _hook(client, _event("payment.failed", o["order_id"], "pay_StandInHook02", o["amount"], error_description="x"))
    assert client.get(f"/api/tenants/{t.id}/payments").json()["payments"][0]["status"] == "paid"


def test_webhook_records_a_failed_payment_and_ignores_other_orders(client, razorpay, monkeypatch):
    monkeypatch.setattr(get_settings(), "razorpay_webhook_secret", HOOK_SECRET)
    t = _admin(client)
    o = _pay(client, t, "pro")
    r = _hook(client, _event("payment.failed", o["order_id"], "pay_StandInHook03", o["amount"],
                             error_description="Payment was unsuccessful as the card was declined."))
    assert r.json()["handled"] is True
    p = client.get(f"/api/tenants/{t.id}/payments").json()["payments"][0]
    assert p["status"] == "failed" and "declined" in p["reason"] and _tenant_row(t).plan is None
    assert _hook(client, _event("payment.captured", "order_NotOurs000001", "pay_X", 100)).json()["handled"] is False
    assert _hook(client, {"event": "order.paid", "payload": {}}).json()["handled"] is False


def test_another_month_of_the_same_plan_follows_the_paid_one(client, razorpay):
    t = _admin(client)
    for n in (1, 2):
        o = _pay(client, t, "pro")
        pid = f"pay_StandInMonth{n}"
        client.post(f"/api/tenants/{t.id}/plan/checkout/verify", json={
            "razorpay_order_id": o["order_id"], "razorpay_payment_id": pid, "razorpay_signature": sign(o["order_id"], pid)})
        if n == 1:
            first_end = _tenant_row(t).plan_paid_through
    end = _tenant_row(t).plan_paid_through
    assert timedelta(days=27) < end - first_end < timedelta(days=32)


def test_a_paid_month_that_ended_goes_back_to_the_free_plan(client, razorpay):
    t = _admin(client)
    o = _pay(client, t, "pro")
    pid = "pay_StandInLapse1"
    client.post(f"/api/tenants/{t.id}/plan/checkout/verify", json={
        "razorpay_order_id": o["order_id"], "razorpay_payment_id": pid, "razorpay_signature": sign(o["order_id"], pid)})
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET plan_paid_through = now() - interval '1 minute' WHERE id = :t"), {"t": t.id})
    st = client.get(f"/api/tenants/{t.id}/plan").json()
    assert st["plan"] == plans.DEFAULT_PLAN and st["allowance"]["limit"] == plans.allowance_for(plans.DEFAULT_PLAN)
    assert st["paid_through"] is None and _audits(t, "tenant.plan_lapsed") == 1
    client.get(f"/api/tenants/{t.id}/plan")
    assert _audits(t, "tenant.plan_lapsed") == 1
    # the receipt stays
    assert client.get(f"/api/tenants/{t.id}/payments").json()["payments"][0]["status"] == "paid"


def test_an_admin_assigned_plan_has_no_end(client, razorpay):
    t = _admin(client)
    o = _pay(client, t, "pro")
    pid = "pay_StandInAssign"
    client.post(f"/api/tenants/{t.id}/plan/checkout/verify", json={
        "razorpay_order_id": o["order_id"], "razorpay_payment_id": pid, "razorpay_signature": sign(o["order_id"], pid)})
    sign_in(client, make_user(platform_admin=True))
    assert client.put(f"/api/admin/tenants/{t.id}/plan", json={"plan": "starter"}).status_code == 200
    row = _tenant_row(t)
    assert row.plan == "starter" and row.plan_paid_through is None


def test_payments_are_private_to_their_workspace(client, razorpay):
    a = _admin(client)
    o = _pay(client, a, "pro")
    pid = "pay_StandInPriv01"
    client.post(f"/api/tenants/{a.id}/plan/checkout/verify", json={
        "razorpay_order_id": o["order_id"], "razorpay_payment_id": pid, "razorpay_signature": sign(o["order_id"], pid)})
    b = _admin(client)
    assert client.get(f"/api/tenants/{b.id}/payments").json()["payments"] == []
    assert client.get(f"/api/tenants/{a.id}/payments").status_code == 404
    # the app role can't write payment rows outside the payment code's system context
    from app.tenancy import tenant_context
    with pytest.raises(Exception):
        with db.session(tenant_context(None, b.id, None)) as s:
            s.execute(text("""INSERT INTO payments (tenant_id, plan, amount_paise, credits, receipt, razorpay_order_id)
                              VALUES (:t, 'pro', 100, 2000, 'r', 'order_Forged00000001')"""), {"t": b.id})

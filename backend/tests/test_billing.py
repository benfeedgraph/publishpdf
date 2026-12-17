"""Usage and Billing: credit packs bought through Razorpay (server-priced, counted once on a
checked signature or webhook), refunds and void orders, bought credits used after the monthly
allowance, transaction history, billing details, Razorpay's saved payment methods, automatic
reload (saved, never charged), cancelling a plan and the plan's limits.

Razorpay is a local stand-in: its Orders, Customers and Tokens APIs are a fake behind httpx
that checks requests the way Razorpay documents them; signatures use test secrets.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import text

from app import ai_usage, billing, db
from app.config import Settings, get_settings
from app.tenancy import Role, system_context, tenant_context
from tests.conftest import add_member, make_tenant, make_user, sign_in

KEY_ID, KEY_SECRET, HOOK_SECRET = "rzp_test_StandInKey02", "stand-in-secret-not-real-2", "stand-in-webhook-secret-2"
PACKS = "100:500,500:2000"          # stand-in packs: credits:rupees
PRO_INR = 4321
API = "https://api.razorpay.com/v1"


def _id(prefix: str) -> str:
    return prefix + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789") for _ in range(14))


class FakeRazorpay:
    """Orders (POST /orders, GET /orders/:id/payments), Payments (GET /payments/:id), Customers
    (POST /customers) and saved tokens (GET /customers/:id/tokens, DELETE
    /customers/:id/tokens/:token) as documented: basic auth key_id:key_secret, amounts in paise,
    currency INR. Every call must say who is calling (User-Agent PublishPDF-backend/1.0)."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.tokens: dict[str, list[dict]] = {}
        self.foreign_customer = False
        self.down = False
        self.customers = 0
        self.payments: dict[str, dict] = {}            # pay_id -> payment entity Razorpay holds
        self.agents: list[str | None] = []             # each call's User-Agent

    def pay(self, order: dict, pid: str, *, status: str = "captured", method: str = "upi", amount: int | None = None,
            error: str | None = None) -> dict:
        """A payment Razorpay holds for an order (as its Payments API would return it)."""
        p = {"id": pid, "entity": "payment", "order_id": order["order_id"], "amount": order["amount"] if amount is None else amount,
             "currency": "INR", "status": status, "method": method, "captured": status == "captured",
             "error_description": error, "created_at": len(self.payments) + 1}
        self.payments[pid] = p
        return p

    def handler(self, request: httpx.Request) -> httpx.Response:
        auth = base64.b64decode(request.headers["authorization"].split(" ", 1)[1]).decode()
        path = str(request.url).removeprefix(API)
        body = json.loads(request.content) if request.content else None
        self.calls.append({"method": request.method, "path": path, "body": body})
        self.agents.append(request.headers.get("user-agent"))
        assert request.headers.get("user-agent") == "PublishPDF-backend/1.0"
        if self.down:
            raise httpx.ConnectError("stand-in is down")
        if auth != f"{KEY_ID}:{KEY_SECRET}":
            return httpx.Response(401, json={"error": {"code": "BAD_REQUEST_ERROR", "description": "Authentication failed"}})
        if request.method == "POST" and path == "/orders":
            assert isinstance(body["amount"], int) and body["currency"] == "INR" and 0 < len(body["receipt"]) <= 40
            return httpx.Response(200, json={"id": _id("order_"), "entity": "order", "amount": body["amount"],
                                             "currency": "INR", "receipt": body["receipt"], "status": "created",
                                             "notes": body["notes"]})
        if request.method == "POST" and path == "/customers":
            self.customers += 1
            assert body["fail_existing"] == "0" and "workspace" in body["notes"]
            assert "name" not in body or re.fullmatch(r"[A-Za-z0-9 .'/@()-]{3,50}", body["name"])
            notes = {"workspace": "someone-else"} if self.foreign_customer else body["notes"]
            return httpx.Response(200, json={"id": _id("cust_"), "entity": "customer", "notes": notes,
                                             "email": body.get("email")})
        m = re.fullmatch(r"/payments/(pay_\w+)", path)
        if m and request.method == "GET":
            p = self.payments.get(m.group(1))
            return httpx.Response(200, json=p) if p else httpx.Response(
                404, json={"error": {"code": "BAD_REQUEST_ERROR", "description": "The id provided does not exist"}})
        m = re.fullmatch(r"/orders/(order_\w+)/payments", path)
        if m and request.method == "GET":
            items = sorted((p for p in self.payments.values() if p["order_id"] == m.group(1)), key=lambda p: -p["created_at"])
            return httpx.Response(200, json={"entity": "collection", "count": len(items), "items": items})
        m = re.fullmatch(r"/customers/(cust_\w+)/tokens(?:/(token_\w+))?", path)
        if m and request.method == "GET" and not m.group(2):
            items = self.tokens.get(m.group(1), [])
            return httpx.Response(200, json={"entity": "collection", "count": len(items), "items": items})
        if m and request.method == "DELETE" and m.group(2):
            items = self.tokens.get(m.group(1), [])
            if not any(t["id"] == m.group(2) for t in items):
                return httpx.Response(404, json={"error": {"code": "BAD_REQUEST_ERROR", "description": "The id provided does not exist"}})
            self.tokens[m.group(1)] = [t for t in items if t["id"] != m.group(2)]
            return httpx.Response(200, json={"deleted": True})
        raise AssertionError(f"unexpected Razorpay call {request.method} {path}")


@pytest.fixture
def rzp(monkeypatch):
    fake = FakeRazorpay()
    client = httpx.Client(transport=httpx.MockTransport(fake.handler))
    monkeypatch.setattr(httpx, "post", lambda url, **kw: client.post(url, **kw))
    monkeypatch.setattr(httpx, "get", lambda url, **kw: client.get(url, **kw))
    monkeypatch.setattr(httpx, "delete", lambda url, **kw: client.delete(url, **kw))
    cfg = get_settings()
    for k, v in {"razorpay_key_id": KEY_ID, "razorpay_key_secret": KEY_SECRET, "razorpay_webhook_secret": HOOK_SECRET,
                 "razorpay_api_url": API, "plan_price_inr_pro": PRO_INR, "credit_packs": PACKS}.items():
        monkeypatch.setattr(cfg, k, v)
    yield fake
    client.close()


def sign(order_id: str, payment_id: str, secret: str = KEY_SECRET) -> str:
    return hmac.new(secret.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()


def _admin(client, role=Role.client_admin, tenant=None):
    t, u = tenant or make_tenant("Demo Co Ltd (synthetic)"), make_user()
    add_member(t, u, role)
    sign_in(client, u)
    return t


def _q(sql, **p):
    with db.session(system_context()) as s:
        return s.execute(text(sql), p).first()


def _balance(t) -> float:
    return float(_q("SELECT credit_balance AS b FROM tenants WHERE id = :t", t=t.id).b)


def _audits(t, action) -> int:
    return _q("SELECT count(*) AS n FROM audit_log WHERE tenant_id = :t AND action = :a", t=t.id, a=action).n


def _buy(client, t, credits=500):
    r = client.post(f"/api/tenants/{t.id}/credits/checkout", json={"credits": credits})
    assert r.status_code == 200, r.text
    return r.json()


def _verify(client, t, o, pid, secret=KEY_SECRET):
    return client.post(f"/api/tenants/{t.id}/billing/checkout/verify", json={
        "razorpay_order_id": o["order_id"], "razorpay_payment_id": pid, "razorpay_signature": sign(o["order_id"], pid, secret)})


def _hook(client, event, *, secret=HOOK_SECRET, event_id=None):
    raw = json.dumps(event).encode()
    headers = {"content-type": "application/json", "x-ppdf-csrf": "0"}
    if secret:
        headers["x-razorpay-signature"] = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if event_id:
        headers["x-razorpay-event-id"] = event_id
    return client.post("/api/payments/razorpay/webhook", content=raw, headers=headers)


def _captured(o, pid):
    return {"entity": "event", "event": "payment.captured", "contains": ["payment"],
            "payload": {"payment": {"entity": {"id": pid, "entity": "payment", "amount": o["amount"], "currency": "INR",
                                               "status": "captured", "order_id": o["order_id"], "method": "upi"}}}}


def _refunded(o, pid, refunded):
    return {"entity": "event", "event": "refund.processed", "contains": ["refund", "payment"],
            "payload": {"refund": {"entity": {"id": _id("rfnd_"), "entity": "refund", "amount": refunded,
                                              "currency": "INR", "payment_id": pid, "status": "processed"}},
                        "payment": {"entity": {"id": pid, "entity": "payment", "amount": o["amount"], "currency": "INR",
                                               "order_id": o["order_id"], "amount_refunded": refunded,
                                               "refund_status": "full" if refunded == o["amount"] else "partial"}}}}


# ------------------------------------------------------------------ packs and their price


@pytest.mark.parametrize("bad", ["500", "500:", ":2000", "500:20.5", "0:100", "500:0", "500:2,000", "100:5,100:6", "₹500:2000"])
def test_a_bad_credit_pack_setting_is_rejected_when_settings_load(monkeypatch, bad):
    monkeypatch.setenv("CREDIT_PACKS", bad)
    with pytest.raises(ValidationError):
        Settings()


def test_credit_packs_are_read_from_the_setting_and_have_no_default(monkeypatch):
    monkeypatch.setenv("CREDIT_PACKS", " 2000:7000, 500:2000 ")
    assert Settings().credit_pack_prices == [(500, 2000), (2000, 7000)]
    monkeypatch.setenv("CREDIT_PACKS", "")
    assert Settings().credit_pack_prices == []


def test_a_pack_order_is_priced_by_the_server_and_only_packs_on_sale_can_be_bought(client, rzp, monkeypatch):
    t = _admin(client)
    st = client.get(f"/api/tenants/{t.id}/credits").json()
    assert st["packs"] == [{"credits": 100, "price_inr": 500, "per_credit_inr": 5.0},
                           {"credits": 500, "price_inr": 2000, "per_credit_inr": 4.0}]
    assert st["balance"] == 0 and st["payments_ready"] is True
    # The browser names a pack; a price it sends is ignored.
    r = client.post(f"/api/tenants/{t.id}/credits/checkout", json={"credits": 500, "amount": 1, "price_inr": 1})
    o = r.json()
    assert r.status_code == 200 and o["amount"] == 200_000 and o["kind"] == "credits" and o["credits"] == 500
    order_call = [c for c in rzp.calls if c["path"] == "/orders"][-1]
    assert order_call["body"]["amount"] == 200_000 and order_call["body"]["notes"]["credits"] == "500"
    assert order_call["body"]["notes"]["product"] == "publishpdf"   # splits the shared Razorpay account by product
    row = _q("SELECT kind, plan, credits, amount_paise, status FROM payments WHERE razorpay_order_id = :o", o=o["order_id"])
    assert (row.kind, row.plan, row.credits, row.amount_paise, row.status) == ("credits", None, 500, 200_000, "created")
    r = client.post(f"/api/tenants/{t.id}/credits/checkout", json={"credits": 300})
    assert r.status_code == 400 and r.json()["detail"] == "Those extra pages aren't on sale."
    monkeypatch.setattr(get_settings(), "credit_packs", "")
    r = client.post(f"/api/tenants/{t.id}/credits/checkout", json={"credits": 500})
    assert r.status_code == 400 and "aren't on sale" in r.json()["detail"]
    assert client.get(f"/api/tenants/{t.id}/credits").json()["packs"] == []


def test_without_keys_packs_show_but_buying_says_payments_are_not_set_up(client, rzp, monkeypatch):
    monkeypatch.setattr(get_settings(), "razorpay_key_id", None)
    t = _admin(client)
    assert client.get(f"/api/tenants/{t.id}/credits").json()["payments_ready"] is False
    r = client.post(f"/api/tenants/{t.id}/credits/checkout", json={"credits": 500})
    assert r.status_code == 400 and r.json()["detail"] == "Payments aren't set up on this platform yet."
    assert rzp.calls == []


# ------------------------------------------------------------------ counting a pack once


def test_a_verified_pack_adds_its_credits_exactly_once(client, rzp):
    t = _admin(client)
    o = _buy(client, t, 500)
    r = _verify(client, t, o, "pay_StandInPack0001")
    assert r.status_code == 200 and r.json()["counted"] is True
    assert r.json()["credits"]["balance"] == 500 and r.json()["payment"]["status"] == "paid"
    assert r.json()["payment"]["title"] == "About 450 extra pages"
    again = _verify(client, t, o, "pay_StandInPack0001")
    assert again.status_code == 200 and again.json()["counted"] is False
    assert _balance(t) == 500
    assert _q("SELECT count(*) AS n FROM credit_ledger WHERE tenant_id = :t AND kind = 'purchase'", t=t.id).n == 1
    assert _audits(t, "tenant.credits_bought") == 1
    # The plan is untouched by a pack.
    assert _q("SELECT plan, plan_paid_through FROM tenants WHERE id = :t", t=t.id).plan_paid_through is None


def test_a_bad_or_borrowed_signature_adds_nothing(client, rzp):
    t = _admin(client)
    o = _buy(client, t)
    other = _buy(client, t, 100)
    for body in ({"razorpay_signature": "0" * 64},
                 {"razorpay_signature": sign(other["order_id"], "pay_StandInPack0002")},      # another order's signature
                 {"razorpay_signature": sign(o["order_id"], "pay_StandInPack0002", "not-the-secret")}):
        r = client.post(f"/api/tenants/{t.id}/billing/checkout/verify",
                        json={"razorpay_order_id": o["order_id"], "razorpay_payment_id": "pay_StandInPack0002", **body})
        assert r.status_code == 400 and "couldn't be verified" in r.json()["detail"]
    assert _balance(t) == 0 and _audits(t, "tenant.credits_bought") == 0
    # Another workspace can't count this workspace's order, even with a good signature.
    t2 = _admin(client)
    assert _verify(client, t2, o, "pay_StandInPack0002").status_code == 404
    assert _balance(t) == 0 and _balance(t2) == 0


def test_the_webhook_counts_a_pack_once_however_often_it_arrives(client, rzp):
    t = _admin(client)
    o = _buy(client, t, 100)
    ev = _captured(o, "pay_StandInHookP001")
    assert _hook(client, ev, secret="wrong").status_code == 400
    assert _hook(client, ev, secret=None).status_code == 400
    assert _balance(t) == 0
    r = _hook(client, ev, event_id="evt_StandIn0001")
    assert r.status_code == 200 and r.json()["handled"] is True and _balance(t) == 100
    # The same delivery again (Razorpay retries with the same event id): nothing happens.
    r = _hook(client, ev, event_id="evt_StandIn0001")
    assert r.status_code == 200 and r.json().get("duplicate") is True and _balance(t) == 100
    # The same event about the same payment under a new event id, and the browser's handler
    # arriving late: still once.
    assert _hook(client, ev, event_id="evt_StandIn0002").json().get("duplicate") is True
    assert _verify(client, t, o, "pay_StandInHookP001").json()["counted"] is False
    assert _balance(t) == 100 and _audits(t, "tenant.credits_bought") == 1
    # A captured event whose amount differs from the order is not counted.
    o2 = _buy(client, t, 100)
    wrong = _captured(o2, "pay_StandInHookP002")
    wrong["payload"]["payment"]["entity"]["amount"] -= 100
    assert _hook(client, wrong).json()["handled"] is False and _balance(t) == 100


def test_a_full_refund_marks_the_pack_refunded_and_takes_its_credits_back_once(client, rzp):
    t = _admin(client)
    o = _buy(client, t, 500)
    _verify(client, t, o, "pay_StandInRefund01")
    part = _refunded(o, "pay_StandInRefund01", 10_000)
    assert _hook(client, part).json()["handled"] is True
    assert _q("SELECT status FROM payments WHERE razorpay_order_id = :o", o=o["order_id"]).status == "paid"
    assert _balance(t) == 500 and _audits(t, "tenant.payment_partly_refunded") == 1
    full = _refunded(o, "pay_StandInRefund01", o["amount"])
    assert _hook(client, full, event_id="evt_StandInR1").json()["handled"] is True
    assert _hook(client, full, event_id="evt_StandInR2").json()["handled"] is False      # already refunded
    assert _q("SELECT status FROM payments WHERE razorpay_order_id = :o", o=o["order_id"]).status == "refunded"
    assert _balance(t) == 0 and _audits(t, "tenant.payment_refunded") == 1
    led = _q("SELECT credits, balance_after FROM credit_ledger WHERE tenant_id = :t AND kind = 'refund'", t=t.id)
    assert float(led.credits) == -500 and float(led.balance_after) == 0
    # A refunded payment is never counted again, by the browser or a late capture event.
    assert _verify(client, t, o, "pay_StandInRefund01").json()["counted"] is False
    assert _hook(client, _captured(o, "pay_StandInRefund01")).status_code == 200 and _balance(t) == 0


def test_a_refund_takes_back_only_the_credits_still_there(client, rzp):
    t = _admin(client)
    o = _buy(client, t, 100)
    _verify(client, t, o, "pay_StandInRefund02")
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET credit_balance = 30 WHERE id = :t"), {"t": t.id})
    _hook(client, _refunded(o, "pay_StandInRefund02", o["amount"]))
    assert _balance(t) == 0
    assert float(_q("SELECT credits FROM credit_ledger WHERE tenant_id = :t AND kind = 'refund'", t=t.id).credits) == -30


def test_checkout_closed_is_void_failed_keeps_the_reason_and_a_late_capture_still_counts(client, rzp):
    t = _admin(client)
    o = _buy(client, t, 100)
    r = client.post(f"/api/tenants/{t.id}/billing/checkout/closed", json={"razorpay_order_id": o["order_id"]})
    assert r.status_code == 200 and r.json()["payment"]["status"] == "void"
    assert _hook(client, _captured(o, "pay_StandInLate0001")).json()["handled"] is True
    assert _q("SELECT status FROM payments WHERE razorpay_order_id = :o", o=o["order_id"]).status == "paid"
    assert _balance(t) == 100
    # Closing a paid order changes nothing.
    client.post(f"/api/tenants/{t.id}/billing/checkout/closed", json={"razorpay_order_id": o["order_id"]})
    assert _q("SELECT status FROM payments WHERE razorpay_order_id = :o", o=o["order_id"]).status == "paid"
    f = _buy(client, t, 100)
    r = client.post(f"/api/tenants/{t.id}/billing/checkout/failed",
                    json={"razorpay_order_id": f["order_id"], "description": "Your bank declined this payment (test)."})
    assert r.json()["payment"]["status"] == "failed" and r.json()["payment"]["reason"] == "Your bank declined this payment (test)."
    assert _balance(t) == 100


def test_transactions_list_plans_and_packs_with_their_status_newest_first(client, rzp):
    t = _admin(client)
    paid = _buy(client, t, 500)
    _verify(client, t, paid, "pay_StandInTx000001")
    plan = client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": "pro"}).json()
    _verify(client, t, plan, "pay_StandInTx000002")
    closed = _buy(client, t, 100)
    client.post(f"/api/tenants/{t.id}/billing/checkout/closed", json={"razorpay_order_id": closed["order_id"]})
    _buy(client, t, 100)                                                    # still open in Checkout: not shown
    r = client.get(f"/api/tenants/{t.id}/billing/transactions").json()
    assert r["total"] == 3
    got = [(x["kind"], x["title"], x["status"], x["amount_paise"]) for x in r["items"]]
    assert got == [("credits", "About 90 extra pages", "void", 50_000), ("plan", "Pro · 1 month", "paid", PRO_INR * 100),
                   ("credits", "About 450 extra pages", "paid", 200_000)]
    assert r["items"][1]["paid_through"] and r["items"][1]["payment_id"] == "pay_StandInTx000002"
    assert r["items"][0]["payment_id"] is None
    page2 = client.get(f"/api/tenants/{t.id}/billing/transactions?limit=2&offset=2").json()
    assert [x["title"] for x in page2["items"]] == ["About 450 extra pages"]
    # Asked for, the order still open in Checkout is listed as pending.
    r = client.get(f"/api/tenants/{t.id}/billing/transactions?pending=true").json()
    assert r["total"] == 4 and r["items"][0]["status"] == "pending" and r["items"][0]["payment_id"] is None
    # Private to the workspace.
    t2 = _admin(client)
    assert client.get(f"/api/tenants/{t2.id}/billing/transactions").json() == {"total": 0, "items": []}


# ------------------------------------------------------------------ bought credits in use


def _ctx_with_limit(lim):
    t = make_tenant()
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET ai_monthly_credit_limit = :l WHERE id = :t"), {"l": lim, "t": t.id})
    return t, tenant_context(None, t.id, Role.client_admin)


def _give(t, credits):
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET credit_balance = :c WHERE id = :t"), {"c": credits, "t": t.id})


def test_bought_credits_are_used_only_after_the_monthly_allowance(client):
    t, ctx = _ctx_with_limit(3)
    _give(t, 5)
    assert ai_usage.allowance(ctx) == {"limit": 3, "used": 0, "remaining": 3, "balance": 5, "available": 8}
    # 2 credits: inside the month's 3, nothing bought is used.
    ai_usage.record(ctx, feature="ai_check", provider="gemini", model="m", input_tokens=0, output_tokens=8_000)
    assert _balance(t) == 5
    # 2 more: 1 inside the allowance, 1 from the bought credits.
    ai_usage.record(ctx, feature="page_layout", provider="gemini", model="m", input_tokens=0, output_tokens=8_000)
    assert _balance(t) == 4
    assert ai_usage.allowance(ctx) == {"limit": 3, "used": 4, "remaining": 0, "balance": 4, "available": 4}
    ai_usage.check(ctx, 4)                                         # the bought credits cover it
    with pytest.raises(ai_usage.LimitReached, match="about 4 pages you added"):
        ai_usage.check(ctx, 5)
    assert ai_usage.can_run_automatic(ctx) is True
    h = billing.credit_history(ctx)
    assert h["total"] == 1 and h["items"][0]["credits"] == 1.0 and h["items"][0]["label"] == ai_usage.FEATURES["page_layout"]
    # Drawing again for the same request changes nothing.
    usage_id = _q("SELECT max(id) AS i FROM ai_usage WHERE tenant_id = :t", t=t.id).i
    assert ai_usage.draw_bought_credits(t.id, usage_id) == 0.0 and _balance(t) == 4
    # A request bigger than what is left empties the balance, never below zero.
    ai_usage.record(ctx, feature="page_layout", provider="gemini", model="m", input_tokens=0, output_tokens=40_000)
    assert _balance(t) == 0 and ai_usage.can_run_automatic(ctx) is False


def test_without_a_monthly_limit_bought_credits_are_left_alone():
    t, ctx = _ctx_with_limit(None)
    _give(t, 10)
    ai_usage.record(ctx, feature="ai_check", provider="gemini", model="m", input_tokens=0, output_tokens=40_000)
    assert _balance(t) == 10 and ai_usage.allowance(ctx)["available"] is None


def test_the_credit_history_is_empty_until_bought_credits_are_used(client, rzp):
    t = _admin(client)
    assert client.get(f"/api/tenants/{t.id}/credits/history").json() == {"total": 0, "items": []}


# ------------------------------------------------------------------ billing details


def test_billing_details_are_saved_by_admins_and_audited(client, rzp):
    t = _admin(client)
    url = f"/api/tenants/{t.id}/billing/profile"
    assert client.get(url).json()["email"] is None
    body = {"email": "accounts@example.com", "name": "Demo Co Ltd", "address_line1": "1 Test Road", "city": "Pune",
            "state": "Maharashtra", "postal_code": "411001", "country": "India"}
    r = client.put(url, json=body)
    assert r.status_code == 200 and {k: r.json()[k] for k in body} == body and r.json()["address_line2"] is None
    assert client.put(url, json={**body, "email": "not-an-email"}).status_code == 422
    assert client.put(url, json={**body, "postal_code": "9" * 30}).status_code == 422
    assert _audits(t, "billing.details_changed") == 1
    # The billing email and name prefill Checkout.
    o = _buy(client, t, 100)
    assert o["prefill"] == {"email": "accounts@example.com", "name": "Demo Co Ltd"}
    # A reviewer sees them but can't change them, buy, cancel or remove a method.
    t_rev = _admin(client, Role.client_reviewer, tenant=t)
    assert client.get(url).json()["email"] == "accounts@example.com"
    assert client.put(url, json=body).status_code == 403
    assert client.post(f"/api/tenants/{t_rev.id}/credits/checkout", json={"credits": 100}).status_code == 403
    assert client.post(f"/api/tenants/{t.id}/plan/cancel").status_code == 403
    assert client.delete(f"/api/tenants/{t.id}/billing/payment-methods/1").status_code == 403
    assert client.put(f"/api/tenants/{t.id}/credits/auto-reload", json={"enabled": False}).status_code == 403


# ------------------------------------------------------------------ Razorpay customer + saved methods


def test_the_workspace_gets_one_razorpay_customer_and_checkout_may_save_methods(client, rzp):
    t = _admin(client)
    o1 = _buy(client, t, 100)
    o2 = client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": "pro"}).json()
    assert rzp.customers == 1
    assert o1["customer_id"].startswith("cust_") and o1["customer_id"] == o2["customer_id"]
    assert o1["remember_customer"] is False          # nothing saved for next time: Razorpay's checkout each time
    made = [c for c in rzp.calls if c["path"] == "/customers"][0]["body"]
    assert made["notes"] == {"product": "publishpdf", "workspace": str(t.id)} and made["name"] == "Demo Co Ltd (synthetic)"


def test_a_customer_razorpay_says_belongs_to_someone_else_is_never_used(client, rzp):
    rzp.foreign_customer = True
    t = _admin(client)
    o = _buy(client, t, 100)
    assert "customer_id" not in o and "remember_customer" not in o
    assert _q("SELECT razorpay_customer_id AS c FROM billing_profiles WHERE tenant_id = :t", t=t.id) is None


def _card(last4="1111", network="Visa", **extra):
    return {"id": _id("token_"), "entity": "token", "token": "Stand1nTok3n", "method": "card",
            "card": {"entity": "card", "name": "Test Payer", "last4": last4, "network": network, "type": "credit",
                     "issuer": "HDFC", "expiry_month": "12", "expiry_year": "2030"},
            "recurring": False, "status": "active", **extra}


def _upi():
    return {"id": _id("token_"), "entity": "token", "method": "upi", "vpa": {"username": "payer", "handle": "okstandin"},
            "recurring": False, "status": "active"}


def test_saved_methods_come_from_razorpay_with_only_display_fields(client, rzp):
    t = _admin(client)
    o = _buy(client, t, 100)
    cust = o["customer_id"]
    card, upi, gone = _card(), _upi(), _card("4242", status="deleted")
    rzp.tokens[cust] = [card, upi, gone]
    r = client.get(f"/api/tenants/{t.id}/billing/payment-methods").json()
    assert r["synced"] is True
    shown = [(m["method"], m["brand"], m["last4"], m["vpa"], m["is_default"]) for m in r["methods"]]
    assert shown == [("card", "Visa", "1111", None, True), ("upi", None, None, "payer@okstandin", False)]
    # Only Razorpay's token id and the shown fields are stored: no card number, no Razorpay token value.
    cols = {r_.column_name for r_ in db_cols("payment_methods")}
    assert not cols & {"card_number", "number", "pan", "cvv", "token"}
    with db.session(system_context()) as s:
        stored = json.dumps([dict(x._mapping) for x in s.execute(text("SELECT * FROM payment_methods WHERE tenant_id = :t"),
                                                                 {"t": t.id}).all()], default=str)
    assert "Stand1nTok3n" not in stored and card["id"] in stored
    assert _q("SELECT count(*) AS n FROM payment_methods WHERE tenant_id = :t AND (expiry_month IS NOT NULL OR expiry_year IS NOT NULL)",
              t=t.id).n == 0, "no card expiry is kept"
    # Make the UPI ID the default, then remove the card: Razorpay's token is deleted first.
    upi_id = r["methods"][1]["id"]
    r = client.post(f"/api/tenants/{t.id}/billing/payment-methods/{upi_id}/default").json()
    assert [m["vpa"] for m in r["methods"] if m["is_default"]] == ["payer@okstandin"]
    card_id = next(m["id"] for m in r["methods"] if m["method"] == "card")
    r = client.delete(f"/api/tenants/{t.id}/billing/payment-methods/{card_id}")
    assert r.status_code == 200 and [m["method"] for m in r.json()["methods"]] == ["upi"]
    assert {"method": "DELETE", "path": f"/customers/{cust}/tokens/{card['id']}", "body": None} in rzp.calls
    assert all(x["id"] != card["id"] for x in rzp.tokens[cust])
    assert _audits(t, "billing.payment_method_removed") == 1 and _audits(t, "billing.payment_method_default") == 1
    # The default is never left empty while a method remains.
    r = client.delete(f"/api/tenants/{t.id}/billing/payment-methods/{upi_id}").json()
    assert r["methods"] == []


def test_methods_show_the_last_list_when_razorpay_is_down_and_other_workspaces_see_none(client, rzp):
    t = _admin(client)
    cust = _buy(client, t, 100)["customer_id"]
    rzp.tokens[cust] = [_card("5555", "MasterCard")]
    assert len(client.get(f"/api/tenants/{t.id}/billing/payment-methods").json()["methods"]) == 1
    rzp.down = True
    r = client.get(f"/api/tenants/{t.id}/billing/payment-methods").json()
    assert r["synced"] is False and r["methods"][0]["last4"] == "5555"
    mid = r["methods"][0]["id"]
    r = client.delete(f"/api/tenants/{t.id}/billing/payment-methods/{mid}")
    assert r.status_code == 502 and "Nothing changed" in r.json()["detail"]                # kept: Razorpay still has it
    rzp.down = False
    t2 = _admin(client)
    assert client.get(f"/api/tenants/{t2.id}/billing/payment-methods").json()["methods"] == []
    assert client.delete(f"/api/tenants/{t2.id}/billing/payment-methods/{mid}").status_code == 404
    assert client.post(f"/api/tenants/{t2.id}/billing/payment-methods/{mid}/default").status_code == 404


def test_a_method_razorpay_already_forgot_is_removed_here_too(client, rzp):
    t = _admin(client)
    cust = _buy(client, t, 100)["customer_id"]
    card = _card()
    rzp.tokens[cust] = [card]
    mid = client.get(f"/api/tenants/{t.id}/billing/payment-methods").json()["methods"][0]["id"]
    rzp.tokens[cust] = []                                       # removed on Razorpay's side meanwhile
    r = client.delete(f"/api/tenants/{t.id}/billing/payment-methods/{mid}")
    assert r.status_code == 200 and r.json()["methods"] == []


def db_cols(table):
    with db.session(system_context()) as s:
        return s.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"), {"t": table}).all()


# ------------------------------------------------------------------ automatic reload


def test_automatic_reload_is_saved_but_never_charges(client, rzp):
    t = _admin(client)
    url = f"/api/tenants/{t.id}/credits/auto-reload"
    assert client.put(url, json={"enabled": True}).status_code == 400                       # needs a minimum and a pack
    assert client.put(url, json={"enabled": True, "below": 50, "pack": 300}).status_code == 400   # not on sale
    before = len(rzp.calls)
    r = client.put(url, json={"enabled": True, "below": 50, "pack": 500})
    assert r.status_code == 200
    a = r.json()["auto_reload"]
    assert (a["enabled"], a["below"], a["pack"], a["charging"]) == (True, 50, 500, False)
    assert "recurring payments" in a["note"]
    assert len(rzp.calls) == before                                                          # nothing asked of Razorpay
    assert client.get(f"/api/tenants/{t.id}/credits").json()["auto_reload"]["enabled"] is True
    assert _audits(t, "billing.auto_reload_changed") == 1
    assert _q("SELECT count(*) AS n FROM payments WHERE tenant_id = :t", t=t.id).n == 0


# ------------------------------------------------------------------ cancelling a plan, limits


def test_cancel_stops_the_plan_at_the_end_of_its_paid_month(client, rzp):
    t = _admin(client)
    r = client.post(f"/api/tenants/{t.id}/plan/cancel")
    assert r.status_code == 409 and "no paid plan" in r.json()["detail"]
    o = client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": "pro"}).json()
    _verify(client, t, o, "pay_StandInPlan0001")
    st = client.post(f"/api/tenants/{t.id}/plan/cancel")
    assert st.status_code == 200
    st = st.json()
    assert st["plan"] == "pro" and st["cancelled_at"] and st["paid_through"]           # still Pro until then
    assert client.post(f"/api/tenants/{t.id}/plan/cancel").status_code == 409
    assert _audits(t, "tenant.plan_cancelled") == 1
    entry = _q("SELECT after FROM audit_log WHERE tenant_id = :t AND action = 'tenant.plan_cancelled'", t=t.id).after
    assert entry["ends_on"] == st["paid_through"] and entry["then"] == "free"
    # Paying for another month withdraws the cancellation.
    o2 = client.post(f"/api/tenants/{t.id}/plan/checkout", json={"plan": "pro"}).json()
    _verify(client, t, o2, "pay_StandInPlan0002")
    assert client.get(f"/api/tenants/{t.id}/plan").json()["cancelled_at"] is None
    # Cancelled again, then the paid month ends: back on Free, the cancellation cleared.
    client.post(f"/api/tenants/{t.id}/plan/cancel")
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET plan_paid_through = now() - interval '1 minute' WHERE id = :t"), {"t": t.id})
    st = client.get(f"/api/tenants/{t.id}/plan").json()
    assert st["plan"] == "free" and st["cancelled_at"] is None and st["paid_through"] is None


def test_the_plan_reports_its_limit_with_use_and_reset_time(client, rzp):
    t = _admin(client)
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET plan = 'free', ai_monthly_credit_limit = 50 WHERE id = :t"), {"t": t.id})
    ai_usage.record(tenant_context(None, t.id, Role.client_admin), feature="ai_check", provider="gemini", model="m",
                    input_tokens=0, output_tokens=40_000)                                    # 10 credits
    st = client.get(f"/api/tenants/{t.id}/plan").json()
    assert st["limits"] == [{"key": "monthly_credits", "name": "Monthly pages", "limit": 50, "used": 10,
                             "remaining": 40, "resets_at": st["renews_on"]}]
    reset = datetime.fromisoformat(st["renews_on"])
    now = datetime.now(timezone.utc)
    assert now < reset <= now + timedelta(days=31) and reset.day == 1 and reset.hour == 0
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET ai_monthly_credit_limit = NULL WHERE id = :t"), {"t": t.id})
    assert client.get(f"/api/tenants/{t.id}/plan").json()["limits"] == []

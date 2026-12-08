"""Razorpay end to end, one test per promise: server-made orders with unique receipts, the
Checkout signature checked before anything is given, the four webhook events with their
signature and two idempotency keys, the browser and the webhook racing (counted once),
reconciliation of an order whose webhook never came, failed / closed checkouts, refunds, the
transaction history (status, amount, method, date, receipt), the live-key guard, no keys in logs
or messages with an honest User-Agent, and the audit trail of all of it.

Razorpay is the stand-in in tests/test_billing.py (httpx MockTransport); nothing leaves the test.
"""

from __future__ import annotations

import json
import logging
import pathlib
import re
import threading

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app import db, payments
from app.config import Settings, get_settings
from app.tenancy import Role, system_context, tenant_context
from tests.conftest import add_member, make_tenant, make_user
from tests.test_billing import (  # noqa: F401 - rzp is a fixture
    HOOK_SECRET, KEY_SECRET, _admin, _audits, _balance, _buy, _captured, _hook, _id, _q, _refunded, _verify, rzp, sign,
)


def _status(o) -> str:
    return _q("SELECT status FROM payments WHERE razorpay_order_id = :o", o=o["order_id"]).status


def _event(kind: str, o: dict, pid: str, **entity) -> dict:
    ev = _captured(o, pid)
    ev["event"] = kind
    ev["payload"]["payment"]["entity"].update(entity)
    if kind == "order.paid":
        ev["contains"] = ["payment", "order"]
        ev["payload"]["order"] = {"entity": {"id": o["order_id"], "entity": "order", "amount": o["amount"],
                                             "amount_paid": o["amount"], "currency": "INR", "status": "paid"}}
    return ev


def _age(o, minutes: int) -> None:
    """The order was opened `minutes` ago."""
    with db.session(system_context()) as s:
        s.execute(text("UPDATE payments SET created_at = now() - make_interval(mins => :m) WHERE razorpay_order_id = :o"),
                  {"m": minutes, "o": o["order_id"]})


# ------------------------------------------------------------------ 1. the server makes the order


def test_1_orders_are_priced_by_the_server_with_a_unique_receipt_and_audited(client, rzp):
    t = _admin(client)
    a = client.post(f"/api/tenants/{t.id}/credits/checkout", json={"credits": 100, "amount": 1, "currency": "USD"}).json()
    b = _buy(client, t, 100)
    calls = [c["body"] for c in rzp.calls if c["path"] == "/orders"]
    assert [c["amount"] for c in calls] == [50_000, 50_000] and {c["currency"] for c in calls} == {"INR"}
    assert a["amount"] == 50_000 and a["currency"] == "INR"
    ra, rb = (_q("SELECT receipt FROM payments WHERE razorpay_order_id = :o", o=x["order_id"]).receipt for x in (a, b))
    assert ra != rb and re.fullmatch(r"ppdf-[0-9a-f]{24}", ra) and len(ra) <= 40
    assert calls[0]["receipt"] == ra
    # The database itself refuses a second order with the same receipt.
    with pytest.raises(IntegrityError), db.session(system_context()) as s:
        s.execute(text("""INSERT INTO payments (tenant_id, kind, amount_paise, credits, receipt, razorpay_order_id)
                          VALUES (:t, 'credits', 100, 1, :r, :o)"""), {"t": t.id, "r": ra, "o": _id("order_")})
    assert _audits(t, "tenant.payment_order_created") == 2
    entry = _q("SELECT after FROM audit_log WHERE tenant_id = :t AND action = 'tenant.payment_order_created' "
               "AND target_id = :o", t=t.id, o=a["order_id"]).after
    assert entry["amount_paise"] == 50_000 and entry["receipt"] == ra and entry["key_mode"] == "test"


# ------------------------------------------------------------------ 2. Checkout's result is verified first


def test_2_checkout_result_is_verified_with_hmac_before_anything_is_given(client, rzp):
    t = _admin(client)
    o = _buy(client, t, 100)
    rzp.pay(o, "pay_StandInVerify01", method="card")
    bad = client.post(f"/api/tenants/{t.id}/billing/checkout/verify", json={
        "razorpay_order_id": o["order_id"], "razorpay_payment_id": "pay_StandInVerify01",
        "razorpay_signature": sign(o["order_id"], "pay_StandInVerify01", "not-the-key-secret")})
    assert bad.status_code == 400 and _balance(t) == 0 and _status(o) == "created"
    assert _audits(t, "tenant.payment_verify_rejected") == 1
    good = _verify(client, t, o, "pay_StandInVerify01")
    assert good.status_code == 200 and good.json()["counted"] is True and _balance(t) == 100
    # How it was paid comes from Razorpay's own record of the payment.
    assert good.json()["payment"]["method"] == "card"
    assert any(c["path"] == "/payments/pay_StandInVerify01" for c in rzp.calls)
    assert payments.signature_ok(o["order_id"], "pay_StandInVerify01", sign(o["order_id"], "pay_StandInVerify01"), KEY_SECRET)


# ------------------------------------------------------------------ 3. the webhook


def test_3_webhook_checks_its_signature_and_handles_the_four_events_once(client, rzp):
    t = _admin(client)
    # order.paid counts the order.
    o = _buy(client, t, 100)
    r = _hook(client, _event("order.paid", o, "pay_StandInHook3a"), event_id="evt_StandIn3a")
    assert r.json()["outcome"] == "counted" and _balance(t) == 100 and _status(o) == "paid"
    # payment.captured for the same payment: already counted.
    r = _hook(client, _event("payment.captured", o, "pay_StandInHook3a", method="netbanking"), event_id="evt_StandIn3b")
    assert r.json()["outcome"] == "already counted" and _balance(t) == 100
    assert _q("SELECT method FROM payments WHERE razorpay_order_id = :o", o=o["order_id"]).method == "upi"   # the first one known
    # A second payment captured on the same order is never counted; it is flagged for a refund.
    r = _hook(client, _event("payment.captured", o, "pay_StandInHook3z"), event_id="evt_StandIn3z")
    assert r.json()["outcome"] == "already counted" and _balance(t) == 100
    assert _audits(t, "tenant.payment_extra_not_counted") == 1
    # The same event id again, or the same event about the same payment under a new id: nothing.
    assert _hook(client, _event("payment.captured", o, "pay_StandInHook3a"), event_id="evt_StandIn3b").json()["duplicate"]
    assert _hook(client, _event("payment.captured", o, "pay_StandInHook3a"), event_id="evt_StandIn3c").json()["duplicate"]
    assert _balance(t) == 100 and _audits(t, "tenant.credits_bought") == 1
    # payment.failed on a new order keeps the reason.
    f = _buy(client, t, 100)
    r = _hook(client, _event("payment.failed", f, "pay_StandInHook3f", status="failed",
                             error_description="Payment was declined by the bank (stand-in)."), event_id="evt_StandIn3f")
    assert r.json()["outcome"] == "failure recorded" and _status(f) == "failed"
    # refund.processed for the whole amount.
    r = _hook(client, _refunded(o, "pay_StandInHook3a", o["amount"]), event_id="evt_StandIn3r")
    assert r.json()["outcome"] == "refund recorded" and _status(o) == "refunded" and _balance(t) == 0
    # A bad or missing signature is refused and kept in the audit log; nothing changes.
    g = _buy(client, t, 100)
    for secret in ("wrong-secret", None):
        assert _hook(client, _captured(g, "pay_StandInHook3g"), secret=secret, event_id="evt_StandIn3g").status_code == 400
    assert _status(g) == "created"
    with db.session(system_context()) as s:
        keys = s.execute(text("SELECT event, object_id FROM razorpay_events WHERE event_id LIKE 'evt_StandIn3%' ORDER BY event_id")).all()
    assert [tuple(k) for k in keys][:2] == [("order.paid", "pay_StandInHook3a"), ("payment.captured", "pay_StandInHook3a")]
    assert _audits(t, "tenant.payment_webhook") == 7


# ------------------------------------------------------------------ 4. browser and webhook racing


def test_4_verify_and_webhook_racing_count_each_payment_exactly_once(client, rzp):
    t = make_tenant()
    u = make_user()
    add_member(t, u, Role.client_admin)
    ctx = tenant_context(u.id, t.id, Role.client_admin)
    rounds = 8
    for i in range(rounds):
        o = payments.create_pack_order(ctx, 100)
        pid = f"pay_StandInRace{i:04d}"
        rzp.pay(o, pid)
        raw = json.dumps(_captured(o, pid)).encode()
        sig = __import__("hmac").new(HOOK_SECRET.encode(), raw, "sha256").hexdigest()
        start = threading.Barrier(3)
        results: dict[str, object] = {}

        def browser():
            start.wait()
            results["verify"] = payments.verify(ctx, o["order_id"], pid, sign(o["order_id"], pid))["counted"]

        def webhook():
            start.wait()
            results["webhook"] = payments.handle_webhook(raw, sig, f"evt_StandInRace{i}")["outcome"]

        def webhook_again():
            start.wait()
            results["again"] = payments.handle_webhook(raw, sig, f"evt_StandInRace{i}")["outcome"]

        threads = [threading.Thread(target=f) for f in (browser, webhook, webhook_again)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        counted = [results["verify"] is True, results["webhook"] == "counted", results["again"] == "counted"]
        assert sum(counted) == 1, results
    assert _balance(t) == 100 * rounds
    assert _q("SELECT count(*) AS n FROM credit_ledger WHERE tenant_id = :t AND kind = 'purchase'", t=t.id).n == rounds
    assert _audits(t, "tenant.credits_bought") == rounds


# ------------------------------------------------------------------ 5. reconciliation


def test_5_reconciliation_settles_orders_whose_webhook_never_came(client, rzp, monkeypatch):
    monkeypatch.setattr(get_settings(), "razorpay_reconcile_after_minutes", 15)
    t = _admin(client)
    missed = _buy(client, t, 100)          # paid at Razorpay; the browser and the webhook both lost
    rzp.pay(missed, "pay_StandInRecon01", method="upi")
    failed = _buy(client, t, 100)          # every attempt failed
    rzp.pay(failed, "pay_StandInRecon02", status="failed", error="Payment failed (stand-in).")
    nobody = _buy(client, t, 100)          # nobody tried to pay
    paying = _buy(client, t, 100)          # a payment still in progress
    rzp.pay(paying, "pay_StandInRecon04", status="authorized")
    closed = _buy(client, t, 100)          # closed in Checkout, then paid after all (UPI approved late)
    client.post(f"/api/tenants/{t.id}/billing/checkout/closed", json={"razorpay_order_id": closed["order_id"]})
    rzp.pay(closed, "pay_StandInRecon05", method="upi")
    fresh = _buy(client, t, 100)           # opened just now: not asked yet
    rzp.pay(fresh, "pay_StandInRecon06")
    for o in (missed, failed, nobody, paying, closed):
        _age(o, 20)
    # The worker's run (reconcile_due -> reconcile()) covers every workspace's pending orders, so
    # orders other tests left behind are in it too: this test looks at its own orders only, and the
    # run is given room for all of them (no batch limit in the way).
    out = payments.reconcile(limit=10_000)
    mine = {o["order_id"] for o in (missed, failed, nobody, paying, closed, fresh)}
    assert {k: v for k, v in out["outcomes"].items() if k in mine} == {
        missed["order_id"]: "paid", failed["order_id"]: "failed", nobody["order_id"]: "void", closed["order_id"]: "paid"}
    assert [_status(o) for o in (missed, failed, nobody, paying, closed, fresh)] == \
        ["paid", "failed", "void", "created", "paid", "created"]
    assert _balance(t) == 200
    assert not any(c["path"] == f"/orders/{fresh['order_id']}/payments" for c in rzp.calls)
    assert _q("SELECT method FROM payments WHERE razorpay_order_id = :o", o=missed["order_id"]).method == "upi"
    assert _audits(t, "tenant.payment_reconciled") == 4
    # Asked again at once: nothing is due (each was just checked), so nothing is counted twice.
    assert payments.reconcile()["checked"] == 0
    # The webhook arriving late changes nothing; the browser's result neither.
    assert _hook(client, _captured(missed, "pay_StandInRecon01"), event_id="evt_StandInRecon").json()["outcome"] == "already counted"
    assert _verify(client, t, missed, "pay_StandInRecon01").json()["counted"] is False
    assert _balance(t) == 200 and _audits(t, "tenant.credits_bought") == 2
    # The in-progress one is captured later: the admin's on-demand check settles it.
    rzp.payments["pay_StandInRecon04"]["status"] = "captured"
    monkeypatch.setattr(get_settings(), "razorpay_reconcile_after_minutes", 0)
    r = client.post(f"/api/tenants/{t.id}/billing/reconcile").json()
    assert r["outcomes"] == {paying["order_id"]: "paid", fresh["order_id"]: "paid"} and r["credits"]["balance"] == 400
    # Razorpay unreachable: the run stops and nothing changes.
    late = _buy(client, t, 100)
    rzp.down = True
    assert payments.reconcile(tenant_id=t.id, after_minutes=0)["checked"] == 0 and _status(late) == "created"


def test_5b_reconciliation_needs_working_keys_and_counts_only_the_orders_amount(client, rzp, monkeypatch):
    t = _admin(client)
    o = _buy(client, t, 100)
    rzp.pay(o, "pay_StandInRecon10", amount=100)                          # not the order's amount
    assert payments.reconcile(tenant_id=t.id, after_minutes=0)["outcomes"] == {o["order_id"]: "amount differs from the order; not counted"}
    assert _status(o) == "created" and _balance(t) == 0
    monkeypatch.setattr(get_settings(), "razorpay_key_secret", None)
    assert payments.reconcile(tenant_id=t.id, after_minutes=0)["skipped"]


# ------------------------------------------------------------------ 6. failed, closed, retried


def test_6_failed_or_closed_checkout_leaves_no_credits_and_a_new_try_works(client, rzp):
    t = _admin(client)
    f = _buy(client, t, 100)
    r = client.post(f"/api/tenants/{t.id}/billing/checkout/failed", json={
        "razorpay_order_id": f["order_id"], "razorpay_payment_id": "pay_StandInFail001", "description": "Card declined (stand-in)."})
    assert r.json()["payment"]["status"] == "failed" and r.json()["payment"]["reason"] == "Card declined (stand-in)."
    c = _buy(client, t, 100)
    r = client.post(f"/api/tenants/{t.id}/billing/checkout/closed", json={"razorpay_order_id": c["order_id"]})
    assert r.json()["payment"]["status"] == "void"
    assert _balance(t) == 0 and _audits(t, "tenant.payment_failed") == 1 and _audits(t, "tenant.payment_closed") == 1
    # Trying again opens a new order, which counts normally.
    again = _buy(client, t, 100)
    assert again["order_id"] not in (f["order_id"], c["order_id"])
    assert _verify(client, t, again, "pay_StandInRetry01").json()["counted"] is True and _balance(t) == 100


# ------------------------------------------------------------------ 7. refunds


def test_7_a_refund_shows_as_refunded_takes_the_credits_back_and_is_audited(client, rzp):
    t = _admin(client)
    o = _buy(client, t, 500)
    _verify(client, t, o, "pay_StandInRefund7")
    other = _buy(client, t, 100)
    _verify(client, t, other, "pay_StandInRefund8")
    assert _balance(t) == 600
    r = _hook(client, _refunded(o, "pay_StandInRefund7", o["amount"]), event_id="evt_StandInRefund7")
    assert r.json()["outcome"] == "refund recorded"
    assert _balance(t) == 100                                             # only the refunded pack's credits
    tx = client.get(f"/api/tenants/{t.id}/billing/transactions").json()["items"]
    row = next(x for x in tx if x["order_id"] == o["order_id"])
    assert row["status"] == "refunded" and row["refunded_at"]
    entry = _q("SELECT after FROM audit_log WHERE tenant_id = :t AND action = 'tenant.payment_refunded'", t=t.id).after
    assert entry["credits_taken_back"] == 500 and entry["balance"] == 100 and entry["payment_id"] == "pay_StandInRefund7"
    led = _q("SELECT credits, balance_after FROM credit_ledger WHERE tenant_id = :t AND kind = 'refund'", t=t.id)
    assert float(led.credits) == -500 and float(led.balance_after) == 100


# ------------------------------------------------------------------ 8. transaction history


def test_8_history_shows_status_amount_method_date_and_receipt(client, rzp):
    t = _admin(client)
    paid = _buy(client, t, 100)
    _hook(client, _event("payment.captured", paid, "pay_StandInHist01", method="upi"), event_id="evt_StandInHist01")
    failed = _buy(client, t, 500)
    client.post(f"/api/tenants/{t.id}/billing/checkout/failed", json={"razorpay_order_id": failed["order_id"]})
    refunded = _buy(client, t, 100)
    rzp.pay(refunded, "pay_StandInHist03", method="card")
    _verify(client, t, refunded, "pay_StandInHist03")
    _hook(client, _refunded(refunded, "pay_StandInHist03", refunded["amount"]), event_id="evt_StandInHist03")
    pending = _buy(client, t, 100)
    items = {x["order_id"]: x for x in client.get(f"/api/tenants/{t.id}/billing/transactions?limit=10&pending=true").json()["items"]}
    assert {k: items[o["order_id"]]["status"] for k, o in
            {"paid": paid, "failed": failed, "refunded": refunded, "pending": pending}.items()} == \
        {"paid": "paid", "failed": "failed", "refunded": "refunded", "pending": "pending"}
    assert items[paid["order_id"]]["method"] == "upi" and items[refunded["order_id"]]["method"] == "card"
    assert items[failed["order_id"]]["amount_paise"] == 200_000
    for x in items.values():
        assert re.fullmatch(r"ppdf-[0-9a-f]{24}", x["receipt"]) and x["at"]


# ------------------------------------------------------------------ 9. test mode guard


def test_9_live_keys_are_refused_unless_explicitly_allowed(client, rzp, monkeypatch):
    assert Settings().razorpay_allow_live is False                                     # off by default
    monkeypatch.setattr(get_settings(), "razorpay_key_id", "rzp_live_StandInLive01")
    t = _admin(client)
    assert payments.ready() is False and payments.live_refused() is True
    assert client.get(f"/api/tenants/{t.id}/credits").json()["payments_ready"] is False
    r = client.post(f"/api/tenants/{t.id}/credits/checkout", json={"credits": 100})
    assert r.status_code == 400 and r.json()["detail"] == payments.NOT_SET_UP
    assert rzp.calls == [] and payments.reconcile()["skipped"]
    monkeypatch.setattr(get_settings(), "razorpay_allow_live", True)
    assert payments.ready() is True and payments.live_refused() is False
    monkeypatch.setenv("RAZORPAY_ALLOW_LIVE", "true")
    assert Settings().razorpay_allow_live is True


# ------------------------------------------------------------------ 10. keys stay secret; honest User-Agent


def test_10_no_keys_in_logs_or_messages_config_from_env_and_calls_say_who_calls(client, rzp, monkeypatch, caplog):
    t = _admin(client)
    o = _buy(client, t, 100)
    assert rzp.agents and all(ua == "PublishPDF-backend/1.0" for ua in rzp.agents)
    key_id = get_settings().razorpay_key_id
    # Razorpay echoing the key id in an error never reaches a log line or the page.
    real = rzp.handler

    def echo(request):
        if request.url.path.endswith("/orders"):
            import httpx
            return httpx.Response(400, json={"error": {"description": f"Key {key_id} with secret {KEY_SECRET} is bad"}})
        return real(request)

    rzp.handler = echo
    import httpx
    client2 = httpx.Client(transport=httpx.MockTransport(lambda r: rzp.handler(r)))
    monkeypatch.setattr(httpx, "post", lambda url, **kw: client2.post(url, **kw))
    with caplog.at_level(logging.INFO):
        r = client.post(f"/api/tenants/{t.id}/credits/checkout", json={"credits": 100})
        payments.log.warning("stand-in line with %s and %s", key_id, HOOK_SECRET)
    assert r.status_code == 502
    for secret in (key_id, KEY_SECRET, HOOK_SECRET):
        assert secret not in r.text and secret not in caplog.text
    assert "[redacted]" in caplog.text
    # Configuration is read from the environment.
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_StandInEnv01")
    monkeypatch.setenv("RAZORPAY_RECONCILE_AFTER_MINUTES", "7")
    cfg = Settings()
    assert cfg.razorpay_key_id == "rzp_test_StandInEnv01" and cfg.razorpay_reconcile_after_minutes == 7
    # No key id is written into the code.
    app_dir = pathlib.Path(payments.__file__).parent
    found = [str(p) for p in app_dir.rglob("*.py") if re.search(r"rzp_(?:test|live)_[A-Za-z0-9]{4,}", p.read_text())]
    assert found == []
    assert o["order_id"]


# ------------------------------------------------------------------ refused webhooks can't flood the audit log


def _rejected_rows():
    with db.session(system_context()) as s:
        return s.execute(text("SELECT after FROM audit_log WHERE action = 'payment.webhook_rejected' ORDER BY id")).all()


def test_10b_refused_webhooks_are_one_audit_row_per_reason_and_window_with_a_count(client, rzp, monkeypatch):
    from datetime import datetime, timezone
    payments.flush_webhook_rejections(datetime(2999, 1, 1, tzinfo=timezone.utc))      # earlier tests' windows
    already = len(_rejected_rows())
    t0 = 2_000_000_100.0                                                                # inside one 10-minute window
    monkeypatch.setattr(payments, "_clock", lambda: t0)
    raw = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": {"id": "pay_StandInSpam01"}}},
                      "secret_note": "never kept"}).encode()
    for _ in range(100):
        r = client.post("/api/payments/razorpay/webhook", content=raw,
                        headers={"content-type": "application/json", "x-razorpay-signature": "0" * 64,
                                 "x-razorpay-event-id": "evt_StandInSpam"})
        assert r.status_code == 400
    r = client.post("/api/payments/razorpay/webhook", content=raw, headers={"content-type": "application/json"})
    assert r.status_code == 400                                                         # no signature at all
    assert len(_rejected_rows()) == already                                             # the window is still open
    # The window closes (a later request or the worker): one row per reason, with its count.
    monkeypatch.setattr(payments, "_clock", lambda: t0 + 600)
    assert payments.flush_webhook_rejections() == 2
    rows = [r.after for r in _rejected_rows()[already:]]
    assert sorted((x["reason"], x["count"]) for x in rows) == [
        ("X-Razorpay-Signature did not match", 100), ("X-Razorpay-Signature missing", 1)]
    for x in rows:
        assert set(x) == {"reason", "count", "window_start", "window_end", "last_at"}        # nothing from the request
    assert "never kept" not in json.dumps(rows) and "evt_StandInSpam" not in json.dumps(rows)
    assert payments.flush_webhook_rejections() == 0 and len(_rejected_rows()) == already + 2   # never twice
    # A valid delivery is audited as before.
    o = _buy(client, t := _admin(client), 100)
    assert _hook(client, _captured(o, "pay_StandInSpam02"), event_id="evt_StandInSpam02").json()["outcome"] == "counted"
    assert _audits(t, "tenant.payment_webhook") == 1


# ------------------------------------------------------------------ 11. the audit log has all of it


def test_11_every_step_is_in_the_audit_log(client, rzp):
    t = _admin(client)
    paid = _buy(client, t, 100)
    _verify(client, t, paid, "pay_StandInAudit01")
    _hook(client, _captured(paid, "pay_StandInAudit01"), event_id="evt_StandInAudit01")
    client.post(f"/api/tenants/{t.id}/billing/checkout/verify", json={
        "razorpay_order_id": paid["order_id"], "razorpay_payment_id": "pay_StandInAudit09", "razorpay_signature": "0" * 64})
    failed = _buy(client, t, 100)
    client.post(f"/api/tenants/{t.id}/billing/checkout/failed", json={"razorpay_order_id": failed["order_id"]})
    closed = _buy(client, t, 100)
    client.post(f"/api/tenants/{t.id}/billing/checkout/closed", json={"razorpay_order_id": closed["order_id"]})
    missed = _buy(client, t, 100)
    rzp.pay(missed, "pay_StandInAudit04")
    payments.reconcile(tenant_id=t.id, after_minutes=0)
    _hook(client, _refunded(paid, "pay_StandInAudit01", paid["amount"]), event_id="evt_StandInAudit02")
    with db.session(system_context()) as s:
        actions = {r[0] for r in s.execute(text("SELECT DISTINCT action FROM audit_log WHERE tenant_id = :t"), {"t": t.id})}
    assert {"tenant.payment_order_created", "tenant.credits_bought", "tenant.payment_webhook", "tenant.payment_verify_rejected",
            "tenant.payment_failed", "tenant.payment_closed", "tenant.payment_reconciled",
            "tenant.payment_refunded"} <= actions
    vias = {r.after["via"] for r in _all(t, "tenant.credits_bought")}
    assert vias == {"checkout", "reconcile"}


def _all(t, action):
    with db.session(system_context()) as s:
        return s.execute(text("SELECT after FROM audit_log WHERE tenant_id = :t AND action = :a"), {"t": t.id, "a": action}).all()

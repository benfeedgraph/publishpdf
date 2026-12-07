"""Paying with Razorpay Standard Checkout: a month of a plan, or a credit pack.

1. create_order / create_pack_order: a workspace admin picks a plan or a pack. The server
   prices it from app.plans or the CREDIT_PACKS setting (never from the browser), opens a
   Razorpay Order (POST /v1/orders, amount in paise) and keeps a 'created' row. The browser
   opens Checkout.js with that order id, and with the workspace's Razorpay customer so the
   payer can save a card or UPI ID with Razorpay (app.billing lists those saved methods).
2. verify: Checkout's handler hands back razorpay_order_id, razorpay_payment_id and
   razorpay_signature. The signature must equal HMAC-SHA256(order_id + "|" + payment_id)
   keyed with the key secret, compared in constant time. Then, in one transaction, the row
   turns 'paid' and the workspace gets what it bought: the plan and its monthly credits for
   one month, or the pack's credits on its bought-credit balance. An order that was already
   counted is never counted again.
3. record_failure / record_closed: Checkout's payment.failed is kept as 'failed' with
   Razorpay's reason; Checkout closed without paying is 'void'. Neither undoes a paid order,
   and a payment Razorpay captures later still counts.
4. handle_webhook (optional, RAZORPAY_WEBHOOK_SECRET): Razorpay's payment.captured,
   payment.failed and refund.processed events, signed as X-Razorpay-Signature =
   HMAC-SHA256(raw body) keyed with the webhook secret. Captured and failed do the same as 2
   and 3, so a payment still counts when the browser closed before the handler ran; a full
   refund marks the payment 'refunded' and takes a pack's credits back (as many as are left).
   Each event id is handled once, and every handler only moves a row forward, so a repeated
   delivery changes nothing.

Keys come from the environment only and are never logged. Rows are written in the system
context (a workspace can only read its own payments); every write names the workspace.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from typing import Any

from sqlalchemy import text

from app import audit, db, plans
from app.config import get_settings
from app.tenancy import Context, system_context

log = logging.getLogger(__name__)

MERCHANT_NAME = "PublishPDF"
NOT_SET_UP = "Payments aren't set up on this platform yet."
NOT_VERIFIED = ("This payment couldn't be verified, so nothing on your workspace has changed. If money left your "
                "account, Razorpay refunds it automatically.")
UNREACHABLE = "We couldn't reach Razorpay. Nothing was charged; please try again in a moment."


class PaymentError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message, self.status = message, status


def ready() -> bool:
    cfg = get_settings()
    return bool(cfg.razorpay_key_id and cfg.razorpay_key_secret)


def _keys() -> tuple[str, str]:
    cfg = get_settings()
    if not (cfg.razorpay_key_id and cfg.razorpay_key_secret):
        raise PaymentError(NOT_SET_UP)
    return cfg.razorpay_key_id, cfg.razorpay_key_secret


def _api_url() -> str:
    cfg = get_settings()
    url = cfg.razorpay_api_url.rstrip("/")
    if cfg.is_production and not url.startswith("https://api.razorpay.com/"):
        log.error("RAZORPAY_API_URL must be Razorpay's own API in production")
        raise PaymentError(NOT_SET_UP)
    return url


def _hmac_hex(secret: str, message: bytes) -> str:
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def signature_ok(order_id: str, payment_id: str, signature: str | None, secret: str) -> bool:
    """Checkout's signature: HMAC-SHA256 of "order_id|payment_id", hex, constant-time compare."""
    expected = _hmac_hex(secret, f"{order_id}|{payment_id}".encode())
    return hmac.compare_digest(expected.encode(), (signature or "").encode())


def webhook_signature_ok(raw_body: bytes, signature: str | None, secret: str) -> bool:
    """A webhook's X-Razorpay-Signature: HMAC-SHA256 of the raw request body."""
    return hmac.compare_digest(_hmac_hex(secret, raw_body).encode(), (signature or "").encode())


# ------------------------------------------------------------------ talking to Razorpay


def _razorpay(method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """One call to Razorpay's API with the key pair (basic auth). An unreachable API or an error
    answer is a PaymentError carrying Razorpay's own description, never the keys."""
    import httpx

    key_id, secret = _keys()
    url = f"{_api_url()}{path}"
    call = {"get": httpx.get, "post": httpx.post, "delete": httpx.delete}[method]
    try:
        r = call(url, auth=(key_id, secret), timeout=20, **({"json": body} if body is not None else {}))
    except httpx.HTTPError as e:
        log.warning("Razorpay %s %s failed: %s", method.upper(), path.split("/")[1], type(e).__name__)
        raise PaymentError(UNREACHABLE, 502) from None
    try:
        out = r.json()
    except ValueError:
        out = {}
    if r.status_code >= 400:
        desc = str(((out or {}).get("error") or {}).get("description") or "")[:200] if isinstance(out, dict) else ""
        log.warning("Razorpay answered %s %s with HTTP %s %s", method.upper(), path.split("/")[1], r.status_code, desc)
        raise PaymentError(desc or f"HTTP {r.status_code}", 404 if r.status_code == 404 else 502)
    return out if isinstance(out, dict) else {}


# Razorpay accepts a customer name of 3 to 50 letters, digits, spaces and . ' / @ ( ) - characters.
_NAME_OK = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .'/@()-")


def _customer_name(name: str | None) -> str | None:
    cleaned = " ".join("".join(ch if ch in _NAME_OK else " " for ch in (name or "")).split())[:50].strip()
    return cleaned if len(cleaned) >= 3 else None


def ensure_customer(tid: uuid.UUID, *, name: str | None, email: str | None) -> str | None:
    """The workspace's Razorpay customer (Customers API), made on its first order, so Checkout
    can save the payer's card or UPI ID against it. A customer Razorpay hands back that this
    workspace didn't make (same details as someone else's) is never used: its saved methods
    aren't this workspace's. None when it can't be made; the payment then works without saving."""
    with db.session(system_context()) as s:
        prof = s.execute(text("SELECT email, name, razorpay_customer_id AS cid FROM billing_profiles WHERE tenant_id = :t"),
                         {"t": tid}).first()
    if prof and prof.cid:
        return prof.cid
    req: dict[str, Any] = {"fail_existing": "0", "notes": {"workspace": str(tid)}}
    if cust_name := _customer_name((prof.name if prof else None) or name):
        req["name"] = cust_name
    if (prof and prof.email) or email:
        req["email"] = (prof.email if prof and prof.email else email)
    try:
        cust = _razorpay("post", "/customers", body=req)
    except PaymentError:
        return None
    cid = str(cust.get("id") or "")
    if not cid.startswith("cust_") or str((cust.get("notes") or {}).get("workspace") or "") != str(tid):
        log.warning("Razorpay returned a customer this workspace didn't make; saved methods are off for this order")
        return None
    with db.session(system_context()) as s:
        s.execute(text("""INSERT INTO billing_profiles (tenant_id, razorpay_customer_id) VALUES (:t, :c)
                          ON CONFLICT (tenant_id) DO UPDATE SET razorpay_customer_id = coalesce(billing_profiles.razorpay_customer_id,
                                                                                               EXCLUDED.razorpay_customer_id)"""),
                  {"t": tid, "c": cid})
        return s.scalar(text("SELECT razorpay_customer_id FROM billing_profiles WHERE tenant_id = :t"), {"t": tid})


# ------------------------------------------------------------------ 1. open an order


def _prefill(tid: uuid.UUID, email: str | None) -> dict[str, str]:
    """Checkout's prefill: the billing email and name if set, else the payer's sign-in email."""
    with db.session(system_context()) as s:
        prof = s.execute(text("SELECT email, name FROM billing_profiles WHERE tenant_id = :t"), {"t": tid}).first()
    out = {"email": (prof.email if prof and prof.email else email) or ""}
    if prof and prof.name:
        out["name"] = prof.name
    return {k: v for k, v in out.items() if v}


def _open_order(ctx: Context, *, kind: str, plan_key: str | None, amount: int, credits: int,
                notes: dict[str, str], description: str, email: str | None) -> dict[str, Any]:
    key_id, _ = _keys()
    _api_url()
    tid = ctx.require_tenant()
    with db.session(ctx) as s:
        workspace = s.scalar(text("SELECT name FROM tenants WHERE id = :t"), {"t": tid})
    customer = ensure_customer(tid, name=workspace, email=email)
    receipt = f"ppdf-{uuid.uuid4().hex[:24]}"                    # Razorpay: at most 40 characters
    req = {"amount": amount, "currency": "INR", "receipt": receipt, "notes": {"workspace": str(tid), **notes}}
    try:
        order = _razorpay("post", "/orders", body=req)
    except PaymentError as e:
        if e.message == UNREACHABLE:
            raise
        raise PaymentError(f"Razorpay didn't open the payment ({e.message}). Nothing was charged.", 502) from None
    order_id = str(order.get("id") or "")
    if not order_id.startswith("order_") or order.get("amount") != amount or order.get("currency") != "INR":
        log.warning("Razorpay answered an order request with an unexpected order")
        raise PaymentError("Razorpay answered with a different order. Nothing was charged; please try again.", 502)
    with db.session(system_context()) as s:
        s.execute(text("""INSERT INTO payments (tenant_id, kind, plan, amount_paise, currency, credits, receipt,
                                                razorpay_order_id, created_by)
                          VALUES (:t, :kind, :plan, :amount, 'INR', :credits, :receipt, :order, :by)"""),
                  {"t": tid, "kind": kind, "plan": plan_key, "amount": amount, "credits": credits, "receipt": receipt,
                   "order": order_id, "by": ctx.user_id})
    out = {"key_id": key_id, "order_id": order_id, "amount": amount, "currency": "INR", "kind": kind,
           "name": MERCHANT_NAME, "description": description, "prefill": _prefill(tid, email)}
    if plan_key:
        out["plan"] = plan_key
    if kind == "credits":
        out["credits"] = credits
    if customer:
        # Checkout offers to save the card or UPI ID with Razorpay, against this customer.
        out.update(customer_id=customer, remember_customer=True)
    return out


def create_order(ctx: Context, plan_key: str, *, email: str | None = None) -> dict[str, Any]:
    """Open a Razorpay order for one month of a plan, priced by the server's settings."""
    if not plans.payable(plan_key):
        raise PaymentError("This plan can't be paid for here.")
    if not plans.price_inr(plan_key):            # its PLAN_PRICE_INR_* isn't set: nothing to charge
        raise PaymentError(NOT_SET_UP)
    _keys()
    plan = plans.BY_KEY[plan_key]
    return _open_order(ctx, kind="plan", plan_key=plan_key, amount=plans.price_paise(plan_key), credits=plan["credits"],
                       notes={"plan": plan_key, "months": "1"}, description=f"{plan['name']} · 1 month", email=email)


def packs() -> list[dict[str, Any]]:
    """The credit packs on sale (CREDIT_PACKS), fewest credits first, with the price per credit."""
    return [{"credits": c, "price_inr": r, "per_credit_inr": round(r / c, 2)} for c, r in get_settings().credit_pack_prices]


def create_pack_order(ctx: Context, credits: int, *, email: str | None = None) -> dict[str, Any]:
    """Open a Razorpay order for one credit pack. Only a pack in CREDIT_PACKS can be bought, at
    its price there; the browser only says which pack."""
    price = dict(get_settings().credit_pack_prices).get(credits)
    if price is None:
        raise PaymentError("That credit pack isn't on sale." if get_settings().credit_pack_prices
                           else "Credit packs aren't on sale on this platform yet.")
    _keys()
    return _open_order(ctx, kind="credits", plan_key=None, amount=price * 100, credits=credits,
                       notes={"credits": str(credits)}, description=f"{credits:,} AI credits", email=email)


# ------------------------------------------------------------------ 2. count a payment


_ROW = """SELECT id, tenant_id, kind, plan, amount_paise, currency, credits, status, razorpay_order_id,
                 razorpay_payment_id
          FROM payments WHERE razorpay_order_id = :o"""
_ROW_BY_PAYMENT = _ROW.replace("WHERE razorpay_order_id = :o", "WHERE razorpay_payment_id = :p")
# A payment that has been counted: paid, or paid and then refunded.
_COUNTED = ("paid", "refunded")


def _add_credits(s, row, actor: uuid.UUID | None) -> None:
    """A pack's credits go on the bought-credit balance, with one ledger row tied to the
    payment (a second one for the same payment is refused by the database)."""
    bal = s.execute(text("UPDATE tenants SET credit_balance = credit_balance + :c WHERE id = :t RETURNING credit_balance"),
                    {"c": row.credits, "t": row.tenant_id}).scalar_one()
    s.execute(text("""INSERT INTO credit_ledger (tenant_id, kind, credits, balance_after, payment_id)
                      VALUES (:t, 'purchase', :c, :b, :p)"""), {"t": row.tenant_id, "c": row.credits, "b": bal, "p": row.id})
    audit.record(s, system_context(), "tenant.credits_bought", tenant_id=row.tenant_id, actor_user_id=actor,
                 target_type="payment", target_id=row.razorpay_order_id,
                 after={"credits": row.credits, "amount_paise": row.amount_paise, "balance": float(bal)})


def _mark_paid(s, row, payment_id: str, actor: uuid.UUID | None) -> dict[str, Any]:
    """Turn a locked order row 'paid' and give the workspace what it bought. An order already
    counted is left exactly as it is (no second month, no second credits)."""
    if row.status in _COUNTED:
        return {"counted": False}
    if row.kind == "credits":
        s.execute(text("""UPDATE payments SET status = 'paid', razorpay_payment_id = :pid, error_description = NULL,
                                              paid_at = now(), updated_at = now() WHERE id = :id"""),
                  {"pid": payment_id, "id": row.id})
        _add_credits(s, row, actor)
        return {"counted": True}
    # Another month of the plan it is already on follows the paid month; any other plan starts now.
    paid = s.execute(text("""
        WITH t AS (SELECT plan, plan_paid_through FROM tenants WHERE id = :t FOR UPDATE),
             p AS (SELECT CASE WHEN t.plan = :plan AND t.plan_paid_through > now() THEN t.plan_paid_through
                               ELSE now() END AS start FROM t)
        UPDATE payments SET status = 'paid', razorpay_payment_id = :pid, error_description = NULL,
                            paid_at = now(), updated_at = now(),
                            period_start = p.start, period_end = p.start + interval '1 month'
        FROM p WHERE payments.id = :id
        RETURNING payments.period_end"""), {"t": row.tenant_id, "plan": row.plan, "pid": payment_id, "id": row.id}).one()
    before = s.execute(text("SELECT plan, ai_monthly_credit_limit AS lim, plan_cancelled_at FROM tenants WHERE id = :t"),
                       {"t": row.tenant_id}).one()
    # Paying again keeps the plan going: a cancellation made before this payment no longer applies.
    s.execute(text("""UPDATE tenants SET plan = :plan, ai_monthly_credit_limit = :lim, plan_paid_through = :end,
                                         plan_requested = NULL, plan_requested_at = NULL, plan_cancelled_at = NULL
                      WHERE id = :t"""),
              {"plan": row.plan, "lim": row.credits, "end": paid.period_end, "t": row.tenant_id})
    after = {"plan": row.plan, "monthly_credits": row.credits, "amount_paise": row.amount_paise,
             "payment_id": payment_id, "paid_through": paid.period_end.isoformat()}
    if before.plan_cancelled_at is not None:
        after["cancellation_withdrawn"] = True
    audit.record(s, system_context(), "tenant.plan_paid", tenant_id=row.tenant_id, actor_user_id=actor,
                 target_type="payment", target_id=row.razorpay_order_id,
                 before={"plan": before.plan, "monthly_credits": before.lim}, after=after)
    return {"counted": True}


def verify(ctx: Context, order_id: str, payment_id: str, signature: str) -> dict[str, Any]:
    """Checkout's success handler result: check the signature, then count the payment once."""
    _, secret = _keys()
    tid = ctx.require_tenant()
    with db.session(system_context()) as s:
        row = s.execute(text(_ROW + " AND tenant_id = :t FOR UPDATE"), {"o": order_id, "t": tid}).first()
        if row is None:
            raise PaymentError("We couldn't find that payment.", 404)
        if not signature_ok(order_id, payment_id, signature, secret):
            log.warning("Razorpay signature did not match for order %s", order_id)
            raise PaymentError(NOT_VERIFIED)
        out = _mark_paid(s, row, payment_id, ctx.user_id)
    return {**out, **payment(ctx, order_id)}


# ------------------------------------------------------------------ 3. a failed or closed payment


def _mark_failed(s, row, payment_id: str | None, description: str | None, actor: uuid.UUID | None) -> bool:
    if row.status in _COUNTED:
        return False
    desc = (description or "").strip()[:500] or "The payment didn't go through."
    s.execute(text("""UPDATE payments SET status = 'failed', error_description = :d, updated_at = now(),
                                          razorpay_payment_id = coalesce(:pid, razorpay_payment_id)
                      WHERE id = :id"""), {"d": desc, "pid": payment_id, "id": row.id})
    audit.record(s, system_context(), "tenant.payment_failed", tenant_id=row.tenant_id, actor_user_id=actor,
                 target_type="payment", target_id=row.razorpay_order_id,
                 after={"kind": row.kind, "plan": row.plan, "credits": row.credits, "amount_paise": row.amount_paise,
                        "reason": desc})
    return True


def record_failure(ctx: Context, order_id: str, payment_id: str | None, description: str | None) -> dict[str, Any]:
    """Checkout's payment.failed: keep Razorpay's reason. A paid order stays paid."""
    tid = ctx.require_tenant()
    with db.session(system_context()) as s:
        row = s.execute(text(_ROW + " AND tenant_id = :t FOR UPDATE"), {"o": order_id, "t": tid}).first()
        if row is None:
            raise PaymentError("We couldn't find that payment.", 404)
        _mark_failed(s, row, payment_id, description, ctx.user_id)
    return payment(ctx, order_id)


def record_closed(ctx: Context, order_id: str) -> dict[str, Any]:
    """Checkout closed before any payment: the order is 'void'. Only an order still waiting
    changes; if Razorpay captures a payment for it after all, it is counted then."""
    tid = ctx.require_tenant()
    with db.session(system_context()) as s:
        row = s.execute(text(_ROW + " AND tenant_id = :t FOR UPDATE"), {"o": order_id, "t": tid}).first()
        if row is None:
            raise PaymentError("We couldn't find that payment.", 404)
        if row.status == "created":
            s.execute(text("UPDATE payments SET status = 'void', updated_at = now() WHERE id = :id"), {"id": row.id})
    return payment(ctx, order_id)


# ------------------------------------------------------------------ 4. webhook


def _mark_refunded(s, row, refund: dict[str, Any], payment_entity: dict[str, Any]) -> bool:
    """refund.processed: once the whole amount is back with the payer the payment is 'refunded';
    a pack's credits come off the balance (as many as are still there). A part refund is only
    noted in the audit log. Each refund id counts once."""
    refund_id = str(refund.get("id") or "")
    if row.status != "paid" or not refund_id.startswith("rfnd_"):
        return False
    refunded = payment_entity.get("amount_refunded", refund.get("amount"))
    if not isinstance(refunded, int) or refunded < row.amount_paise:
        audit.record(s, system_context(), "tenant.payment_partly_refunded", tenant_id=row.tenant_id,
                     target_type="payment", target_id=row.razorpay_order_id,
                     after={"refund_id": refund_id, "refunded_paise": refunded, "amount_paise": row.amount_paise})
        return True
    s.execute(text("""UPDATE payments SET status = 'refunded', refund_id = :r, refunded_at = now(), updated_at = now()
                      WHERE id = :id"""), {"r": refund_id, "id": row.id})
    after: dict[str, Any] = {"kind": row.kind, "refund_id": refund_id, "amount_paise": row.amount_paise}
    if row.kind == "credits":
        took = s.execute(text("""WITH t AS (SELECT credit_balance AS bal FROM tenants WHERE id = :t FOR UPDATE)
                                 UPDATE tenants SET credit_balance = greatest(0, t.bal - :c) FROM t WHERE tenants.id = :t
                                 RETURNING t.bal - tenants.credit_balance AS took, tenants.credit_balance AS bal"""),
                         {"t": row.tenant_id, "c": row.credits}).one()
        s.execute(text("""INSERT INTO credit_ledger (tenant_id, kind, credits, balance_after, payment_id)
                          VALUES (:t, 'refund', :c, :b, :p)"""), {"t": row.tenant_id, "c": -took.took, "b": took.bal, "p": row.id})
        after.update(credits_taken_back=float(took.took), balance=float(took.bal))
    audit.record(s, system_context(), "tenant.payment_refunded", tenant_id=row.tenant_id,
                 target_type="payment", target_id=row.razorpay_order_id, after=after)
    return True


def handle_webhook(raw_body: bytes, signature: str | None, event_id: str | None = None) -> dict[str, Any]:
    """payment.captured counts the payment (once); payment.failed records the reason unless
    the order is already paid; refund.processed marks a fully refunded payment. Other events,
    and payments this platform didn't open, are acknowledged and ignored. A delivery whose
    X-Razorpay-Event-Id was already handled does nothing."""
    secret = get_settings().razorpay_webhook_secret
    if not secret:
        raise PaymentError("Payment webhooks aren't set up on this platform.", 404)
    if not webhook_signature_ok(raw_body, signature, secret):
        log.warning("Razorpay webhook signature did not match")
        raise PaymentError("Signature mismatch.")
    try:
        event = json.loads(raw_body)
        kind = event["event"]
        payload = event["payload"]
        entity = (payload.get("payment") or {}).get("entity") or {}
        refund = (payload.get("refund") or {}).get("entity") or {}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {"ok": True, "handled": False}
    if kind not in ("payment.captured", "payment.failed", "refund.processed"):
        return {"ok": True, "handled": False}
    with db.session(system_context()) as s:
        if event_id:
            # Kept in the same transaction as the change, so a delivery that fails is handled when Razorpay retries.
            first = s.execute(text("""INSERT INTO razorpay_events (event_id, event) VALUES (:e, :k)
                                      ON CONFLICT (event_id) DO NOTHING RETURNING event_id"""),
                              {"e": str(event_id)[:100], "k": kind}).first()
            if first is None:
                return {"ok": True, "handled": False, "duplicate": True}
        if kind == "refund.processed":
            pid = refund.get("payment_id") or entity.get("id")
            row = s.execute(text(_ROW_BY_PAYMENT + " FOR UPDATE"), {"p": pid}).first() if pid else None
            if row is None:
                return {"ok": True, "handled": False}
            return {"ok": True, "handled": _mark_refunded(s, row, refund, entity)}
        order_id, payment_id = entity.get("order_id"), entity.get("id")
        if not order_id:
            return {"ok": True, "handled": False}
        row = s.execute(text(_ROW + " FOR UPDATE"), {"o": order_id}).first()
        if row is None:
            return {"ok": True, "handled": False}
        if kind == "payment.captured":
            if entity.get("amount") != row.amount_paise or entity.get("currency") != row.currency:
                log.warning("Razorpay webhook amount differs from order %s; not counted", order_id)
                return {"ok": True, "handled": False}
            _mark_paid(s, row, payment_id, None)
        else:
            _mark_failed(s, row, payment_id, entity.get("error_description"), None)
    return {"ok": True, "handled": True}


# ------------------------------------------------------------------ the workspace's payments


_LIST = """
    SELECT kind, plan, amount_paise, currency, credits, status, error_description, razorpay_order_id,
           razorpay_payment_id, coalesce(paid_at, updated_at) AS at, period_end, refunded_at
    FROM payments WHERE tenant_id = :t
"""
# What the transaction history shows: every order that was paid, failed, refunded or closed unpaid
# (an order still open in Checkout isn't a transaction yet).
_SHOWN = ("paid", "failed", "refunded", "void")


def _out(r) -> dict[str, Any]:
    plan = plans.get(r.plan) if r.kind == "plan" else None
    title = (f"{plan['name'] if plan else r.plan} · 1 month" if r.kind == "plan" else f"{r.credits:,} AI credits")
    return {"at": r.at.isoformat(), "kind": r.kind, "title": title, "plan": r.plan,
            "plan_name": (plan["name"] if plan else r.plan) if r.kind == "plan" else None,
            "amount_paise": r.amount_paise, "currency": r.currency, "credits": r.credits, "status": r.status,
            "reason": r.error_description if r.status == "failed" else None,
            "order_id": r.razorpay_order_id,
            "payment_id": r.razorpay_payment_id if r.status in _COUNTED else None,
            "paid_through": r.period_end.isoformat() if r.status == "paid" and r.period_end else None,
            "refunded_at": r.refunded_at.isoformat() if r.refunded_at else None}


def listing(ctx: Context, limit: int = 50, offset: int = 0, statuses: tuple[str, ...] = ("paid", "failed")) -> list[dict[str, Any]]:
    """Payments in the given states, newest first (an order nobody finished isn't a payment)."""
    with db.session(ctx) as s:
        rows = s.execute(text(_LIST + " AND status = ANY(:st) ORDER BY coalesce(paid_at, updated_at) DESC, id DESC"
                                      " LIMIT :n OFFSET :o"),
                         {"t": ctx.require_tenant(), "n": limit, "o": offset, "st": list(statuses)}).all()
    return [_out(r) for r in rows]


def transactions(ctx: Context, limit: int = 5, offset: int = 0) -> dict[str, Any]:
    """Billing's transaction history: plan months and credit packs, paid, failed, refunded or
    void, newest first, with how many there are in all."""
    with db.session(ctx) as s:
        total = s.scalar(text("SELECT count(*) FROM payments WHERE tenant_id = :t AND status = ANY(:st)"),
                         {"t": ctx.require_tenant(), "st": list(_SHOWN)}) or 0
    return {"total": total, "items": listing(ctx, limit, offset, _SHOWN)}


def payment(ctx: Context, order_id: str) -> dict[str, Any]:
    with db.session(ctx) as s:
        r = s.execute(text(_LIST + " AND razorpay_order_id = :o"), {"t": ctx.require_tenant(), "o": order_id}).first()
    return {"payment": _out(r) if r else None}

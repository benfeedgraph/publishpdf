"""Paying for a month of a plan with Razorpay Standard Checkout.

1. create_order: a workspace admin picks a plan. The server prices it from app.plans (never
   from the browser), opens a Razorpay Order (POST /v1/orders, amount in paise) and keeps a
   'created' row. The browser opens Checkout.js with that order id.
2. verify: Checkout's handler hands back razorpay_order_id, razorpay_payment_id and
   razorpay_signature. The signature must equal HMAC-SHA256(order_id + "|" + payment_id)
   keyed with the key secret, compared in constant time. Then, in one transaction, the row
   turns 'paid' and the workspace gets the plan and its monthly credits for one month. An
   order that was already counted is never counted again.
3. record_failure: Checkout's payment.failed is kept as 'failed' with Razorpay's reason. It
   never undoes a paid order.
4. handle_webhook (optional, RAZORPAY_WEBHOOK_SECRET): Razorpay's payment.captured and
   payment.failed events, signed as X-Razorpay-Signature = HMAC-SHA256(raw body) keyed with
   the webhook secret. Does the same as 2 and 3, so a payment still counts when the browser
   closed before the handler ran.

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
NOT_VERIFIED = ("This payment couldn't be verified, so your plan hasn't changed. If money left your account, "
                "Razorpay refunds it automatically.")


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


# ------------------------------------------------------------------ 1. open an order


def create_order(ctx: Context, plan_key: str, *, email: str | None = None) -> dict[str, Any]:
    """Open a Razorpay order for one month of a plan, priced by the server's settings."""
    import httpx

    if not plans.payable(plan_key):
        raise PaymentError("This plan can't be paid for here.")
    if not plans.price_inr(plan_key):            # its PLAN_PRICE_INR_* isn't set: nothing to charge
        raise PaymentError(NOT_SET_UP)
    key_id, secret = _keys()
    url = _api_url()
    tid = ctx.require_tenant()
    plan = plans.BY_KEY[plan_key]
    amount = plans.price_paise(plan_key)
    receipt = f"ppdf-{uuid.uuid4().hex[:24]}"                    # Razorpay: at most 40 characters
    body = {"amount": amount, "currency": "INR", "receipt": receipt,
            "notes": {"workspace": str(tid), "plan": plan_key, "months": "1"}}
    try:
        r = httpx.post(f"{url}/orders", auth=(key_id, secret), json=body, timeout=20)
    except httpx.HTTPError as e:
        log.warning("Razorpay order request failed: %s", type(e).__name__)
        raise PaymentError("We couldn't reach Razorpay. Nothing was charged; please try again in a moment.", 502) from None
    if r.status_code >= 400:
        try:
            desc = str((r.json().get("error") or {}).get("description") or "")[:200]
        except ValueError:
            desc = ""
        log.warning("Razorpay did not open an order: HTTP %s %s", r.status_code, desc)
        raise PaymentError(f"Razorpay didn't open the payment ({desc or f'HTTP {r.status_code}'}). Nothing was charged.", 502)
    try:
        order = r.json()
    except ValueError:
        order = {}
    order_id = str(order.get("id") or "")
    if not order_id.startswith("order_") or order.get("amount") != amount or order.get("currency") != "INR":
        log.warning("Razorpay answered an order request with an unexpected order")
        raise PaymentError("Razorpay answered with a different order. Nothing was charged; please try again.", 502)
    with db.session(system_context()) as s:
        s.execute(text("""INSERT INTO payments (tenant_id, plan, amount_paise, currency, credits, receipt,
                                                razorpay_order_id, created_by)
                          VALUES (:t, :plan, :amount, 'INR', :credits, :receipt, :order, :by)"""),
                  {"t": tid, "plan": plan_key, "amount": amount, "credits": plan["credits"], "receipt": receipt,
                   "order": order_id, "by": ctx.user_id})
    return {"key_id": key_id, "order_id": order_id, "amount": amount, "currency": "INR", "plan": plan_key,
            "name": MERCHANT_NAME, "description": f"{plan['name']} · 1 month",
            "prefill": {"email": email} if email else {}}


# ------------------------------------------------------------------ 2. count a payment


_ROW = """SELECT id, tenant_id, plan, amount_paise, currency, credits, status, razorpay_order_id
          FROM payments WHERE razorpay_order_id = :o"""


def _mark_paid(s, row, payment_id: str, actor: uuid.UUID | None) -> dict[str, Any]:
    """Turn a locked order row 'paid' and give the workspace its plan for one month. An
    order already paid is left exactly as it is (no second month, no second credits)."""
    if row.status == "paid":
        return {"counted": False}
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
    before = s.execute(text("SELECT plan, ai_monthly_credit_limit AS lim FROM tenants WHERE id = :t"),
                       {"t": row.tenant_id}).one()
    s.execute(text("""UPDATE tenants SET plan = :plan, ai_monthly_credit_limit = :lim, plan_paid_through = :end,
                                         plan_requested = NULL, plan_requested_at = NULL WHERE id = :t"""),
              {"plan": row.plan, "lim": row.credits, "end": paid.period_end, "t": row.tenant_id})
    audit.record(s, system_context(), "tenant.plan_paid", tenant_id=row.tenant_id, actor_user_id=actor,
                 target_type="payment", target_id=row.razorpay_order_id,
                 before={"plan": before.plan, "monthly_credits": before.lim},
                 after={"plan": row.plan, "monthly_credits": row.credits, "amount_paise": row.amount_paise,
                        "payment_id": payment_id, "paid_through": paid.period_end.isoformat()})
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


# ------------------------------------------------------------------ 3. a failed payment


def _mark_failed(s, row, payment_id: str | None, description: str | None, actor: uuid.UUID | None) -> bool:
    if row.status == "paid":
        return False
    desc = (description or "").strip()[:500] or "The payment didn't go through."
    s.execute(text("""UPDATE payments SET status = 'failed', error_description = :d, updated_at = now(),
                                          razorpay_payment_id = coalesce(:pid, razorpay_payment_id)
                      WHERE id = :id"""), {"d": desc, "pid": payment_id, "id": row.id})
    audit.record(s, system_context(), "tenant.payment_failed", tenant_id=row.tenant_id, actor_user_id=actor,
                 target_type="payment", target_id=row.razorpay_order_id,
                 after={"plan": row.plan, "amount_paise": row.amount_paise, "reason": desc})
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


# ------------------------------------------------------------------ 4. webhook


def handle_webhook(raw_body: bytes, signature: str | None) -> dict[str, Any]:
    """payment.captured counts the payment (once); payment.failed records the reason unless
    the order is already paid. Other events, and orders this platform didn't open, are
    acknowledged and ignored."""
    secret = get_settings().razorpay_webhook_secret
    if not secret:
        raise PaymentError("Payment webhooks aren't set up on this platform.", 404)
    if not webhook_signature_ok(raw_body, signature, secret):
        log.warning("Razorpay webhook signature did not match")
        raise PaymentError("Signature mismatch.")
    try:
        event = json.loads(raw_body)
        kind = event["event"]
        entity = event["payload"]["payment"]["entity"]
        order_id, payment_id = entity.get("order_id"), entity.get("id")
    except (ValueError, KeyError, TypeError):
        return {"ok": True, "handled": False}
    if kind not in ("payment.captured", "payment.failed") or not order_id:
        return {"ok": True, "handled": False}
    with db.session(system_context()) as s:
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
    SELECT plan, amount_paise, currency, credits, status, error_description, razorpay_order_id,
           razorpay_payment_id, coalesce(paid_at, updated_at) AS at, period_end
    FROM payments WHERE tenant_id = :t AND status IN ('paid', 'failed')
"""


def _out(r) -> dict[str, Any]:
    plan = plans.get(r.plan)
    return {"at": r.at.isoformat(), "plan": r.plan, "plan_name": plan["name"] if plan else r.plan,
            "amount_paise": r.amount_paise, "currency": r.currency, "credits": r.credits, "status": r.status,
            "reason": r.error_description if r.status == "failed" else None,
            "order_id": r.razorpay_order_id, "payment_id": r.razorpay_payment_id if r.status == "paid" else None,
            "paid_through": r.period_end.isoformat() if r.status == "paid" and r.period_end else None}


def listing(ctx: Context, limit: int = 50) -> list[dict[str, Any]]:
    """Paid and failed payments, newest first (an order nobody finished isn't a payment)."""
    with db.session(ctx) as s:
        rows = s.execute(text(_LIST + " ORDER BY coalesce(paid_at, updated_at) DESC, id DESC LIMIT :n"),
                         {"t": ctx.require_tenant(), "n": limit}).all()
    return [_out(r) for r in rows]


def payment(ctx: Context, order_id: str) -> dict[str, Any]:
    with db.session(ctx) as s:
        r = s.execute(text(_LIST + " AND razorpay_order_id = :o"), {"t": ctx.require_tenant(), "o": order_id}).first()
    return {"payment": _out(r) if r else None}

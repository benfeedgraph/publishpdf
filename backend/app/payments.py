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
   order.paid, payment.failed and refund.processed events, signed as X-Razorpay-Signature =
   HMAC-SHA256(raw body) keyed with the webhook secret. Captured / order paid and failed do the
   same as 2 and 3, so a payment still counts when the browser closed before the handler ran; a
   full refund marks the payment 'refunded' and takes a pack's credits back (as many as are
   left). Each event id is handled once, and each kind of event once per payment (or refund),
   and every handler only moves a row forward under the order's row lock, so a repeated
   delivery, or the browser and the webhook arriving together, counts a payment once.
5. reconcile: an order still waiting RAZORPAY_RECONCILE_AFTER_MINUTES after it was opened (or
   closed / failed, checked once) is looked up with Razorpay's Orders API (GET
   /orders/:id/payments) and settled: a captured payment is counted as in 2, failed attempts
   make it 'failed', no attempt at all makes it 'void'. The worker runs it every few minutes;
   an admin can ask for it (POST .../billing/reconcile) and so can the CLI.

Keys come from the environment only and are never logged (log lines from here pass through
redact()). Live keys (rzp_live_) are refused unless RAZORPAY_ALLOW_LIVE is on. Every call to
Razorpay says who is calling (User-Agent PublishPDF-backend/1.0). Each step is in the audit
log. Rows are written in the system context (a workspace can only read its own payments); every
write names the workspace.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text

from app import audit, db, jobs, plans
from app.config import get_settings
from app.tenancy import Context, system_context

log = logging.getLogger(__name__)

# One Razorpay account takes payments for both PublishPDF and FeedGraph (same live keys, one
# settlement). Every order, customer and Checkout payment PublishPDF makes carries this note, so
# Razorpay's reports can be split by product. FeedGraph sends product: feedgraph.
PRODUCT_NOTE = {"product": "publishpdf"}

USER_AGENT = "PublishPDF-backend/1.0"

MERCHANT_NAME = "PublishPDF"
NOT_SET_UP = "Payments aren't set up on this platform yet."
NOT_VERIFIED = ("This payment couldn't be verified, so nothing on your workspace has changed. If money left your "
                "account, Razorpay refunds it automatically.")
UNREACHABLE = "We couldn't reach Razorpay. Nothing was charged; please try again in a moment."


class PaymentError(Exception):
    def __init__(self, message: str, status: int = 400, upstream: int | None = None) -> None:
        super().__init__(message)
        # upstream: Razorpay's HTTP status when it answered with an error (None: it wasn't reached).
        self.message, self.status, self.upstream = message, status, upstream


# ------------------------------------------------------------------ keys, test mode, redaction


_KEY_ID = re.compile(r"rzp_(?:live|test)_[A-Za-z0-9]+")


def redact(text_: str) -> str:
    """The Razorpay key id, key secret and webhook secret never appear in a log line or a
    message: each configured value, and anything shaped like a key id, becomes [redacted]."""
    cfg = get_settings()
    for secret in (cfg.razorpay_key_secret, cfg.razorpay_webhook_secret, cfg.razorpay_key_id):
        if secret and len(secret) >= 6:
            text_ = text_.replace(secret, "[redacted]")
    return _KEY_ID.sub("rzp_[redacted]", text_)


class RedactFilter(logging.Filter):
    """Runs every log record of the payment code through redact()."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001 - a broken format string is logged as it is
            return True
        clean = redact(msg)
        if clean != msg:
            record.msg, record.args = clean, None
        return True


log.addFilter(RedactFilter())


def live_refused() -> bool:
    """Live keys move real money: with RAZORPAY_ALLOW_LIVE off (the default) they are refused."""
    cfg = get_settings()
    return (cfg.razorpay_key_id or "").strip().startswith("rzp_live_") and not cfg.razorpay_allow_live


def ready() -> bool:
    cfg = get_settings()
    return bool(cfg.razorpay_key_id and cfg.razorpay_key_secret) and not live_refused()


def _keys() -> tuple[str, str]:
    cfg = get_settings()
    if not (cfg.razorpay_key_id and cfg.razorpay_key_secret):
        raise PaymentError(NOT_SET_UP)
    if live_refused():
        log.error("RAZORPAY_KEY_ID is a live key and RAZORPAY_ALLOW_LIVE is off: payments stay off")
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


def _razorpay(method: str, path: str, *, body: dict[str, Any] | None = None, timeout: float = 20) -> dict[str, Any]:
    """One call to Razorpay's API with the key pair (basic auth) and PublishPDF's User-Agent. An
    unreachable API or an error answer is a PaymentError carrying Razorpay's own description
    (redacted), never the keys."""
    import httpx

    key_id, secret = _keys()
    url = f"{_api_url()}{path}"
    call = {"get": httpx.get, "post": httpx.post, "delete": httpx.delete}[method]
    try:
        r = call(url, auth=(key_id, secret), headers={"User-Agent": USER_AGENT}, timeout=timeout,
                 **({"json": body} if body is not None else {}))
    except httpx.HTTPError as e:
        log.warning("Razorpay %s %s failed: %s", method.upper(), path.split("/")[1], type(e).__name__)
        raise PaymentError(UNREACHABLE, 502) from None
    try:
        out = r.json()
    except ValueError:
        out = {}
    if r.status_code >= 400:
        desc = redact(str(((out or {}).get("error") or {}).get("description") or "")[:200]) if isinstance(out, dict) else ""
        log.warning("Razorpay answered %s %s with HTTP %s %s", method.upper(), path.split("/")[1], r.status_code, desc)
        raise PaymentError(desc or f"HTTP {r.status_code}", 404 if r.status_code == 404 else 502, upstream=r.status_code)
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
    req: dict[str, Any] = {"fail_existing": "0", "notes": {**PRODUCT_NOTE, "workspace": str(tid)}}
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
    req = {"amount": amount, "currency": "INR", "receipt": receipt, "notes": {**notes, **PRODUCT_NOTE, "workspace": str(tid)}}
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
        audit.record(s, system_context(), "tenant.payment_order_created", tenant_id=tid, actor_user_id=ctx.user_id,
                     target_type="payment", target_id=order_id,
                     after={"kind": kind, "plan": plan_key, "credits": credits, "amount_paise": amount, "currency": "INR",
                            "receipt": receipt, "key_mode": "live" if key_id.startswith("rzp_live_") else "test"})
    out = {"key_id": key_id, "order_id": order_id, "amount": amount, "currency": "INR", "kind": kind,
           "name": MERCHANT_NAME, "description": description, "prefill": _prefill(tid, email)}
    if plan_key:
        out["plan"] = plan_key
    if kind == "credits":
        out["credits"] = credits
    if customer:
        # The payment is filed against the workspace's Razorpay customer. Checkout doesn't offer to
        # save how it was paid: every payment is made afresh in Razorpay's checkout.
        out.update(customer_id=customer, remember_customer=False)
    return out


# What choosing a plan does, as plan_quote says:
#   new        no paid month running: one month of the plan, starting now, at its price;
#   renew      the plan it is on: another month, after the paid one;
#   upgrade    a dearer plan while a paid month runs: starts now, and the unused part of the
#              current month (what was paid, pro rata by time left) comes off the price;
#   downgrade  a cheaper plan while a paid month runs: paid now, starts when that month ends.
MIN_ORDER_PAISE = 100                     # Razorpay's smallest INR order (₹1)


def _current_period(s, tid) -> Any:
    """The workspace's plan, its paid month (with what was paid for it) and any booked switch."""
    return s.execute(text("""
        SELECT t.plan, t.plan_paid_through, t.plan_next, t.plan_next_paid_through, now() AS now,
               p.amount_paise AS paid_paise, p.period_start
        FROM tenants t
        LEFT JOIN LATERAL (SELECT amount_paise, period_start FROM payments
                           WHERE tenant_id = t.id AND kind = 'plan' AND status = 'paid' AND plan = t.plan
                                 AND period_end = t.plan_paid_through
                           ORDER BY paid_at DESC LIMIT 1) p ON true
        WHERE t.id = :t"""), {"t": tid}).one()


def plan_quote(s, tid, plan_key: str) -> dict[str, Any] | None:
    """What paying for `plan_key` now would do and cost (see above), or None when the plan
    can't be bought here (not payable, or its price isn't set). `blocked` says why it can't be
    bought right now (a switch is already booked)."""
    if not plans.payable(plan_key) or not plans.price_inr(plan_key):
        return None
    price = plans.price_paise(plan_key)
    row = _current_period(s, tid)
    out: dict[str, Any] = {"action": "new", "amount_paise": price, "credit_paise": 0, "starts_at": row.now.isoformat(),
                           "blocked": None}
    if row.plan_next and row.plan_next_paid_through and row.plan_next_paid_through > row.now:
        name = plans.BY_KEY.get(row.plan_next, {}).get("name", row.plan_next)
        out["blocked"] = (f"Your move to {name} is already booked: it starts on "
                          f"{row.plan_paid_through:%d %b %Y}. You can change plan again after that.")
    running = row.plan_paid_through is not None and row.plan_paid_through > row.now
    if not running or not plans.payable(row.plan or ""):
        return out
    if row.plan == plan_key:
        return {**out, "action": "renew", "starts_at": row.plan_paid_through.isoformat()}
    current_price = plans.price_inr(row.plan) or 0
    if (plans.price_inr(plan_key) or 0) > current_price:
        credit = 0
        if row.paid_paise and row.period_start:
            total = (row.plan_paid_through - row.period_start).total_seconds()
            left = (row.plan_paid_through - row.now).total_seconds()
            credit = int(row.paid_paise * max(0.0, min(1.0, left / total))) if total > 0 else 0
        return {**out, "action": "upgrade", "credit_paise": credit, "amount_paise": max(MIN_ORDER_PAISE, price - credit)}
    return {**out, "action": "downgrade", "starts_at": row.plan_paid_through.isoformat()}


def create_order(ctx: Context, plan_key: str, *, email: str | None = None) -> dict[str, Any]:
    """Open a Razorpay order for one month of a plan, priced by the server's settings (less the
    unused part of the current month on an upgrade)."""
    if not plans.payable(plan_key):
        raise PaymentError("This plan can't be paid for here.")
    if not plans.price_inr(plan_key):            # its PLAN_PRICE_INR_* isn't set: nothing to charge
        raise PaymentError(NOT_SET_UP)
    _keys()
    with db.session(ctx) as s:
        quote = plan_quote(s, ctx.require_tenant(), plan_key)
    assert quote is not None
    if quote["blocked"]:
        raise PaymentError(quote["blocked"], 409)
    plan = plans.BY_KEY[plan_key]
    description = {"upgrade": f"Upgrade to {plan['name']} · 1 month", "downgrade": f"{plan['name']} · 1 month from your next renewal",
                   "renew": f"{plan['name']} · 1 more month"}.get(quote["action"], f"{plan['name']} · 1 month")
    return _open_order(ctx, kind="plan", plan_key=plan_key, amount=quote["amount_paise"], credits=plan["credits"],
                       notes={"plan": plan_key, "months": "1", "switch": quote["action"],
                              "credit_paise": str(quote["credit_paise"])},
                       description=description, email=email)


def packs() -> list[dict[str, Any]]:
    """The credit packs on sale (CREDIT_PACKS), fewest credits first, with the price per credit."""
    return [{"credits": c, "price_inr": r, "per_credit_inr": round(r / c, 2)} for c, r in get_settings().credit_pack_prices]


def create_pack_order(ctx: Context, credits: int, *, email: str | None = None) -> dict[str, Any]:
    """Open a Razorpay order for one credit pack. Only a pack in CREDIT_PACKS can be bought, at
    its price there; the browser only says which pack."""
    price = dict(get_settings().credit_pack_prices).get(credits)
    if price is None:
        raise PaymentError("Those extra pages aren't on sale." if get_settings().credit_pack_prices
                           else "Extra pages aren't on sale on this platform yet.")
    _keys()
    return _open_order(ctx, kind="credits", plan_key=None, amount=price * 100, credits=credits,
                       notes={"credits": str(credits)}, description=f"About {plans.pages_for(credits):,} extra pages", email=email)


# ------------------------------------------------------------------ 2. count a payment


_ROW = """SELECT id, tenant_id, kind, plan, amount_paise, currency, credits, status, razorpay_order_id,
                 razorpay_payment_id
          FROM payments WHERE razorpay_order_id = :o"""
_ROW_BY_PAYMENT = _ROW.replace("WHERE razorpay_order_id = :o", "WHERE razorpay_payment_id = :p")
# A payment that has been counted: paid, or paid and then refunded.
_COUNTED = ("paid", "refunded")


def _add_credits(s, row, actor: uuid.UUID | None, payment_id: str, via: str) -> None:
    """A pack's credits go on the bought-credit balance, with one ledger row tied to the
    payment (a second one for the same payment is refused by the database)."""
    bal = s.execute(text("UPDATE tenants SET credit_balance = credit_balance + :c WHERE id = :t RETURNING credit_balance"),
                    {"c": row.credits, "t": row.tenant_id}).scalar_one()
    s.execute(text("""INSERT INTO credit_ledger (tenant_id, kind, credits, balance_after, payment_id)
                      VALUES (:t, 'purchase', :c, :b, :p)"""), {"t": row.tenant_id, "c": row.credits, "b": bal, "p": row.id})
    audit.record(s, system_context(), "tenant.credits_bought", tenant_id=row.tenant_id, actor_user_id=actor,
                 target_type="payment", target_id=row.razorpay_order_id,
                 after={"credits": row.credits, "amount_paise": row.amount_paise, "balance": float(bal),
                        "payment_id": payment_id, "via": via})


def _method(value: object) -> str | None:
    """Razorpay's payment method (card, upi, netbanking, wallet, emi, ...), or None."""
    m = str(value or "").strip().lower()
    return m[:30] if m and re.fullmatch(r"[a-z_]+", m) else None


def _mark_paid(s, row, payment_id: str, actor: uuid.UUID | None, *, via: str,
               method: str | None = None) -> dict[str, Any]:
    """Turn a locked order row 'paid' and give the workspace what it bought. An order already
    counted is left exactly as it is (no second month, no second credits). `via` says which
    path counted it (checkout, webhook or reconcile) for the audit log."""
    if row.status in _COUNTED:
        if payment_id and row.razorpay_payment_id and payment_id != row.razorpay_payment_id:
            # A second payment on an order already counted (e.g. paid twice): never counted again;
            # flagged so it can be refunded from Razorpay's dashboard.
            log.warning("order %s has another payment %s besides the counted one; not counted", row.razorpay_order_id, payment_id)
            audit.record(s, system_context(), "tenant.payment_extra_not_counted", tenant_id=row.tenant_id, actor_user_id=actor,
                         target_type="payment", target_id=row.razorpay_order_id,
                         after={"payment_id": payment_id, "counted_payment_id": row.razorpay_payment_id,
                                "amount_paise": row.amount_paise, "via": via, "action": "refund it in Razorpay"})
        elif method:
            s.execute(text("UPDATE payments SET method = coalesce(method, :m) WHERE id = :id"), {"m": method, "id": row.id})
        return {"counted": False}
    if row.kind == "credits":
        s.execute(text("""UPDATE payments SET status = 'paid', razorpay_payment_id = :pid, error_description = NULL,
                                              method = coalesce(:m, method), paid_at = now(), updated_at = now()
                          WHERE id = :id"""),
                  {"pid": payment_id, "m": method, "id": row.id})
        _add_credits(s, row, actor, payment_id, via)
        return {"counted": True}
    # Another month of the plan it is already on follows the paid month, and so does a cheaper
    # plan bought while a paid month runs (booked as the next plan); any other plan starts now.
    cur = s.execute(text("SELECT plan, plan_paid_through, now() AS now FROM tenants WHERE id = :t FOR UPDATE"),
                    {"t": row.tenant_id}).one()
    running = cur.plan_paid_through is not None and cur.plan_paid_through > cur.now
    if (running and cur.plan != row.plan and plans.payable(cur.plan or "")
            and (plans.price_inr(row.plan) or 0) <= (plans.price_inr(cur.plan) or 0)):
        return _book_switch(s, row, payment_id, actor, via=via, method=method, starts=cur.plan_paid_through,
                            current=cur.plan)
    paid = s.execute(text("""
        WITH t AS (SELECT plan, plan_paid_through FROM tenants WHERE id = :t),
             p AS (SELECT CASE WHEN t.plan = :plan AND t.plan_paid_through > now() THEN t.plan_paid_through
                               ELSE now() END AS start FROM t)
        UPDATE payments SET status = 'paid', razorpay_payment_id = :pid, error_description = NULL,
                            method = coalesce(:m, payments.method), paid_at = now(), updated_at = now(),
                            period_start = p.start, period_end = p.start + interval '1 month'
        FROM p WHERE payments.id = :id
        RETURNING payments.period_end"""), {"t": row.tenant_id, "plan": row.plan, "pid": payment_id, "m": method,
                                            "id": row.id}).one()
    before = s.execute(text("SELECT plan, ai_monthly_credit_limit AS lim, plan_cancelled_at FROM tenants WHERE id = :t"),
                       {"t": row.tenant_id}).one()
    # Paying again keeps the plan going: a cancellation made before this payment no longer applies.
    s.execute(text("""UPDATE tenants SET plan = :plan, ai_monthly_credit_limit = :lim, plan_paid_through = :end,
                                         plan_requested = NULL, plan_requested_at = NULL, plan_cancelled_at = NULL,
                                         plan_next = NULL, plan_next_paid_through = NULL
                      WHERE id = :t"""),
              {"plan": row.plan, "lim": row.credits, "end": paid.period_end, "t": row.tenant_id})
    after = {"plan": row.plan, "monthly_credits": row.credits, "amount_paise": row.amount_paise,
             "payment_id": payment_id, "paid_through": paid.period_end.isoformat(), "via": via}
    if before.plan_cancelled_at is not None:
        after["cancellation_withdrawn"] = True
    audit.record(s, system_context(), "tenant.plan_paid", tenant_id=row.tenant_id, actor_user_id=actor,
                 target_type="payment", target_id=row.razorpay_order_id,
                 before={"plan": before.plan, "monthly_credits": before.lim}, after=after)
    return {"counted": True}


def _book_switch(s, row, payment_id: str, actor: uuid.UUID | None, *, via: str, method: str | None,
                 starts: datetime, current: str | None) -> dict[str, Any]:
    """A cheaper plan paid for while a paid month runs: its month starts when the current one
    ends (app.plans.lapse_if_due makes the move). The current plan and its credits stay as they are."""
    paid = s.execute(text("""UPDATE payments SET status = 'paid', razorpay_payment_id = :pid, error_description = NULL,
                                                method = coalesce(:m, method), paid_at = now(), updated_at = now(),
                                                period_start = :start, period_end = CAST(:start AS timestamptz) + interval '1 month'
                             WHERE id = :id RETURNING period_end"""),
                     {"pid": payment_id, "m": method, "start": starts, "id": row.id}).one()
    s.execute(text("""UPDATE tenants SET plan_next = :plan, plan_next_paid_through = :end, plan_cancelled_at = NULL,
                                         plan_requested = NULL, plan_requested_at = NULL WHERE id = :t"""),
              {"plan": row.plan, "end": paid.period_end, "t": row.tenant_id})
    audit.record(s, system_context(), "tenant.plan_switch_booked", tenant_id=row.tenant_id, actor_user_id=actor,
                 target_type="payment", target_id=row.razorpay_order_id,
                 before={"plan": current, "paid_through": starts.isoformat()},
                 after={"plan": row.plan, "starts_at": starts.isoformat(), "paid_through": paid.period_end.isoformat(),
                        "amount_paise": row.amount_paise, "payment_id": payment_id, "via": via})
    return {"counted": True}


def verify(ctx: Context, order_id: str, payment_id: str, signature: str) -> dict[str, Any]:
    """Checkout's success handler result: check the signature, then count the payment once.
    A signature that doesn't match changes nothing and is kept in the audit log."""
    _, secret = _keys()
    tid = ctx.require_tenant()
    with db.session(system_context()) as s:
        row = s.execute(text(_ROW + " AND tenant_id = :t FOR UPDATE"), {"o": order_id, "t": tid}).first()
        if row is None:
            raise PaymentError("We couldn't find that payment.", 404)
        ok = signature_ok(order_id, payment_id, signature, secret)
        out = _mark_paid(s, row, payment_id, ctx.user_id, via="checkout") if ok else {}
    if not ok:
        log.warning("Razorpay signature did not match for order %s", order_id)
        with db.session(system_context()) as s:
            audit.record(s, system_context(), "tenant.payment_verify_rejected", tenant_id=tid, actor_user_id=ctx.user_id,
                         target_type="payment", target_id=order_id,
                         after={"payment_id": payment_id, "reason": "Checkout's signature did not match"})
        raise PaymentError(NOT_VERIFIED)
    if out.get("counted"):
        _note_method(order_id, payment_id)
    return {**out, **payment(ctx, order_id)}


def _note_method(order_id: str, payment_id: str) -> None:
    """After Checkout's verified result: ask Razorpay how the payer paid (card, UPI, ...) so the
    transaction history can say. Best effort: the payment already counts without it."""
    try:
        p = _razorpay("get", f"/payments/{payment_id}", timeout=10)
    except PaymentError:
        return
    if p.get("order_id") != order_id or not _method(p.get("method")):
        return
    with db.session(system_context()) as s:
        s.execute(text("UPDATE payments SET method = coalesce(method, :m) WHERE razorpay_order_id = :o AND razorpay_payment_id = :p"),
                  {"m": _method(p.get("method")), "o": order_id, "p": payment_id})


# ------------------------------------------------------------------ 3. a failed or closed payment


def _mark_failed(s, row, payment_id: str | None, description: str | None, actor: uuid.UUID | None, *, via: str,
                 method: str | None = None) -> bool:
    if row.status in _COUNTED:
        return False
    desc = (description or "").strip()[:500] or "The payment didn't go through."
    s.execute(text("""UPDATE payments SET status = 'failed', error_description = :d, updated_at = now(),
                                          razorpay_payment_id = coalesce(:pid, razorpay_payment_id),
                                          method = coalesce(:m, method)
                      WHERE id = :id"""), {"d": desc, "pid": payment_id, "m": method, "id": row.id})
    audit.record(s, system_context(), "tenant.payment_failed", tenant_id=row.tenant_id, actor_user_id=actor,
                 target_type="payment", target_id=row.razorpay_order_id,
                 after={"kind": row.kind, "plan": row.plan, "credits": row.credits, "amount_paise": row.amount_paise,
                        "reason": desc, "payment_id": payment_id, "via": via})
    return True


def record_failure(ctx: Context, order_id: str, payment_id: str | None, description: str | None) -> dict[str, Any]:
    """Checkout's payment.failed: keep Razorpay's reason. A paid order stays paid."""
    tid = ctx.require_tenant()
    with db.session(system_context()) as s:
        row = s.execute(text(_ROW + " AND tenant_id = :t FOR UPDATE"), {"o": order_id, "t": tid}).first()
        if row is None:
            raise PaymentError("We couldn't find that payment.", 404)
        _mark_failed(s, row, payment_id, description, ctx.user_id, via="checkout")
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
            audit.record(s, system_context(), "tenant.payment_closed", tenant_id=tid, actor_user_id=ctx.user_id,
                         target_type="payment", target_id=order_id,
                         after={"kind": row.kind, "plan": row.plan, "credits": row.credits, "amount_paise": row.amount_paise,
                                "reason": "Checkout was closed before paying"})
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
    after: dict[str, Any] = {"kind": row.kind, "refund_id": refund_id, "amount_paise": row.amount_paise,
                             "payment_id": row.razorpay_payment_id}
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


WEBHOOK_EVENTS = ("payment.captured", "order.paid", "payment.failed", "refund.processed")


# Refused webhook deliveries are counted per reason in windows of this many seconds; each closed
# window becomes one audit row with its count (unsigned requests can't flood the audit log).
REJECT_WINDOW_SECONDS = 600


def _clock() -> float:
    return time.time()


def _note_rejection(reason: str) -> None:
    """Count one refused delivery under its reason in the current window. Nothing from the
    request is kept. Windows that have closed are written to the audit log right away."""
    now = _clock()
    start = datetime.fromtimestamp(int(now // REJECT_WINDOW_SECONDS) * REJECT_WINDOW_SECONDS, timezone.utc)
    with db.session(system_context()) as s:
        s.execute(text("""INSERT INTO razorpay_webhook_rejections (reason, window_start, count, last_at)
                          VALUES (:r, :w, 1, :at)
                          ON CONFLICT (reason, window_start) DO UPDATE
                              SET count = razorpay_webhook_rejections.count + 1, last_at = EXCLUDED.last_at"""),
                  {"r": reason, "w": start, "at": datetime.fromtimestamp(now, timezone.utc)})
    flush_webhook_rejections()


def flush_webhook_rejections(now: datetime | None = None) -> int:
    """Each closed window's count of refused deliveries becomes ONE audit row
    (payment.webhook_rejected: reason, count, window) and its counter row is removed, in one
    transaction, so a window is never audited twice. Returns the rows written."""
    now = now or datetime.fromtimestamp(_clock(), timezone.utc)
    with db.session(system_context()) as s:
        done = s.execute(text("""DELETE FROM razorpay_webhook_rejections
                                 WHERE window_start + make_interval(secs => :w) <= :now
                                 RETURNING reason, window_start, count, last_at"""),
                         {"w": REJECT_WINDOW_SECONDS, "now": now}).all()
        for r in sorted(done, key=lambda r: (r.window_start, r.reason)):
            audit.record(s, system_context(), "payment.webhook_rejected", target_type="webhook",
                         after={"reason": r.reason, "count": r.count, "window_start": r.window_start.isoformat(),
                                "window_end": (r.window_start + timedelta(seconds=REJECT_WINDOW_SECONDS)).isoformat(),
                                "last_at": r.last_at.isoformat()})
    if done:
        log.warning("Razorpay webhook: %s refused deliveries recorded in the audit log", sum(r.count for r in done))
    return len(done)


@jobs.periodic(300)
def flush_rejections_due() -> int:
    """The worker closes windows of refused webhooks even when no new request comes."""
    return flush_webhook_rejections()


def handle_webhook(raw_body: bytes, signature: str | None, event_id: str | None = None) -> dict[str, Any]:
    """payment.captured and order.paid count the payment (once); payment.failed records the
    reason unless the order is already paid; refund.processed marks a fully refunded payment.
    Other events, and payments this platform didn't open, are acknowledged and ignored.

    Idempotent twice over: a delivery whose X-Razorpay-Event-Id was already handled, or a second
    event of the same kind about the same payment (refund, for refund.processed) under a new
    event id, does nothing. Both keys are unique in razorpay_events, written in the same
    transaction as the change, so a delivery that fails is handled when Razorpay retries. (An
    event that couldn't be used, e.g. an amount that differs from the order, doesn't take the
    payment's key.) Every delivery about one of this platform's orders is in the audit log with
    what it did; refused (unsigned) deliveries are counted, one audit row per reason per
    10-minute window (_note_rejection)."""
    secret = get_settings().razorpay_webhook_secret
    if not secret:
        raise PaymentError("Payment webhooks aren't set up on this platform.", 404)
    if not webhook_signature_ok(raw_body, signature, secret):
        log.warning("Razorpay webhook signature did not match")
        _note_rejection("X-Razorpay-Signature missing" if not signature else "X-Razorpay-Signature did not match")
        raise PaymentError("Signature mismatch.")
    try:
        event = json.loads(raw_body)
        kind = event["event"]
        payload = event["payload"]
        entity = (payload.get("payment") or {}).get("entity") or {}
        refund = (payload.get("refund") or {}).get("entity") or {}
        order = (payload.get("order") or {}).get("entity") or {}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {"ok": True, "handled": False}
    if kind not in WEBHOOK_EVENTS:
        return {"ok": True, "handled": False}
    eid = str(event_id)[:100] if event_id else "body:" + hashlib.sha256(raw_body).hexdigest()[:40]
    if kind == "refund.processed":
        object_id = str(refund.get("id") or "") or None
        pid = refund.get("payment_id") or entity.get("id")
        order_id = entity.get("order_id")
    else:
        pid = entity.get("id")
        object_id = str(pid or "") or None
        order_id = entity.get("order_id") or order.get("id")
    object_id = object_id[:100] if object_id else None
    with db.session(system_context()) as s:
        first = s.execute(text("""INSERT INTO razorpay_events (event_id, event) VALUES (:e, :k)
                                  ON CONFLICT (event_id) DO NOTHING RETURNING event_id"""), {"e": eid, "k": kind}).first()
        # Every event about one order waits for the order's row lock, so deliveries about the same
        # payment are handled one after another and each sees what the one before it did.
        if kind == "refund.processed":
            row = s.execute(text(_ROW_BY_PAYMENT + " FOR UPDATE"), {"p": pid}).first() if pid else None
        else:
            row = s.execute(text(_ROW + " FOR UPDATE"), {"o": order_id}).first() if order_id else None
        if row is None:
            return {"ok": True, "handled": False, **({"duplicate": True} if first is None else {})}
        method = _method(entity.get("method"))
        seen = object_id and s.scalar(text("SELECT 1 FROM razorpay_events WHERE event = :k AND object_id = :o"),
                                      {"k": kind, "o": object_id})
        if first is None or seen:
            outcome = "duplicate"
        elif kind == "refund.processed":
            outcome = "refund recorded" if _mark_refunded(s, row, refund, entity) else "nothing to change"
        elif kind in ("payment.captured", "order.paid"):
            if not pid or entity.get("amount") != row.amount_paise or entity.get("currency") != row.currency:
                log.warning("Razorpay webhook amount differs from order %s; not counted", row.razorpay_order_id)
                outcome = "amount differs from the order; not counted"
            else:
                outcome = "counted" if _mark_paid(s, row, pid, None, via="webhook", method=method)["counted"] else "already counted"
        else:
            outcome = ("failure recorded" if _mark_failed(s, row, pid, entity.get("error_description"), None,
                                                          via="webhook", method=method) else "already counted")
        handled = outcome in ("counted", "already counted", "failure recorded", "refund recorded")
        if handled and object_id:
            # This kind of event about this payment (or refund) is done: one under another event id is a duplicate.
            s.execute(text("UPDATE razorpay_events SET object_id = :o WHERE event_id = :e"), {"o": object_id, "e": eid})
        audit.record(s, system_context(), "tenant.payment_webhook", tenant_id=row.tenant_id, target_type="payment",
                     target_id=row.razorpay_order_id,
                     after={"event": kind, "event_id": eid, "payment_id": pid, "outcome": outcome,
                            **({"refund_id": object_id} if kind == "refund.processed" else {})})
    return {"ok": True, "handled": handled, "outcome": outcome, **({"duplicate": True} if outcome == "duplicate" else {})}


# ------------------------------------------------------------------ 5. reconciliation


RECONCILE_WINDOW_HOURS = 72          # older orders are left as they are
RECONCILE_BATCH = 25


def _settle(order_id: str, items: list[dict[str, Any]]) -> str | None:
    """Settle one order from Razorpay's list of its payments. A captured payment of the order's
    amount counts it (once, as everywhere); with none, an order still waiting becomes 'failed'
    when every attempt failed, or 'void' when nobody tried to pay. A payment still in progress
    (created / authorized) leaves it waiting. Returns what changed, or None."""
    captured = [p for p in items if p.get("status") == "captured"]
    in_flight = any(p.get("status") in ("created", "authorized") for p in items)
    failed = sorted((p for p in items if p.get("status") == "failed"), key=lambda p: p.get("created_at") or 0)
    with db.session(system_context()) as s:
        row = s.execute(text(_ROW + " FOR UPDATE"), {"o": order_id}).first()
        if row is None or row.status in _COUNTED:
            return None
        before = row.status
        pid = None
        if captured:
            p = captured[0]
            pid = p.get("id")
            if p.get("amount") != row.amount_paise or p.get("currency") != row.currency:
                log.warning("Razorpay's captured payment differs from order %s; not counted", order_id)
                outcome = "amount differs from the order; not counted"
            else:
                _mark_paid(s, row, pid, None, via="reconcile", method=_method(p.get("method")))
                outcome = "paid"
        elif before != "created" or in_flight:
            return None
        elif failed:
            last = failed[-1]
            pid = last.get("id")
            _mark_failed(s, row, pid, last.get("error_description"), None, via="reconcile", method=_method(last.get("method")))
            outcome = "failed"
        else:
            s.execute(text("UPDATE payments SET status = 'void', updated_at = now() WHERE id = :id"), {"id": row.id})
            outcome = "void"
        audit.record(s, system_context(), "tenant.payment_reconciled", tenant_id=row.tenant_id, target_type="payment",
                     target_id=order_id,
                     after={"outcome": outcome, "was": before, "payment_id": pid, "payments_at_razorpay": len(items)})
    return outcome


def reconcile(*, tenant_id: uuid.UUID | None = None, after_minutes: int | None = None,
              limit: int = RECONCILE_BATCH) -> dict[str, Any]:
    """Ask Razorpay about orders nobody settled: still waiting after `after_minutes`
    (RAZORPAY_RECONCILE_AFTER_MINUTES by default) and not asked in that long, or closed /
    failed and never asked. Each is claimed (checked_at) before Razorpay is called, so worker
    slots running this at once never ask about the same order twice. Razorpay unreachable: the
    run stops and the rest wait for the next one."""
    if not ready():
        return {"checked": 0, "settled": 0, "outcomes": {}, "skipped": "payments aren't set up"}
    n = get_settings().razorpay_reconcile_after_minutes if after_minutes is None else max(0, after_minutes)
    with db.session(system_context()) as s:
        due = s.execute(text("""
            WITH due AS (
                SELECT id FROM payments
                WHERE created_at <= now() - make_interval(mins => :n)
                  AND created_at > now() - make_interval(hours => :w)
                  AND (CAST(:t AS uuid) IS NULL OR tenant_id = CAST(:t AS uuid))
                  AND ((status = 'created' AND (checked_at IS NULL OR checked_at <= now() - make_interval(mins => :n)))
                       OR (status IN ('void', 'failed') AND checked_at IS NULL))
                ORDER BY created_at LIMIT :lim FOR UPDATE SKIP LOCKED)
            UPDATE payments SET checked_at = clock_timestamp() FROM due WHERE payments.id = due.id
            RETURNING payments.razorpay_order_id AS order_id"""),
            {"n": n, "w": RECONCILE_WINDOW_HOURS, "t": str(tenant_id) if tenant_id else None, "lim": limit}).all()
    outcomes: dict[str, str] = {}
    checked = 0
    for r in due:
        try:
            listed = _razorpay("get", f"/orders/{r.order_id}/payments")
        except PaymentError as e:
            if e.upstream is not None and e.upstream < 500 and e.upstream not in (401, 403, 429):
                continue                  # Razorpay doesn't know this order: nothing to settle from it
            log.warning("reconciliation stopped: Razorpay didn't answer usably (%s)", e.message)
            break
        checked += 1
        items = [p for p in (listed.get("items") or []) if isinstance(p, dict) and p.get("order_id") in (None, r.order_id)]
        outcome = _settle(r.order_id, items)
        if outcome:
            outcomes[r.order_id] = outcome
    if due:
        log.info("reconciliation: %s order(s) checked with Razorpay, %s settled", checked, len(outcomes))
    return {"checked": checked, "settled": len(outcomes), "outcomes": outcomes}


@jobs.periodic(300)
def reconcile_due() -> dict[str, Any]:
    """The worker's every-5-minutes run of reconcile()."""
    return reconcile()


# ------------------------------------------------------------------ the workspace's payments


_LIST = """
    SELECT kind, plan, amount_paise, currency, credits, status, error_description, razorpay_order_id,
           razorpay_payment_id, receipt, method, coalesce(paid_at, updated_at) AS at, period_end, refunded_at
    FROM payments WHERE tenant_id = :t
"""
# What the transaction history shows: every order that was paid, failed, refunded or closed unpaid;
# with pending=True also one still waiting for its payment ('created', listed as "pending").
_SHOWN = ("paid", "failed", "refunded", "void")


def _out(r) -> dict[str, Any]:
    plan = plans.get(r.plan) if r.kind == "plan" else None
    title = (f"{plan['name'] if plan else r.plan} · 1 month" if r.kind == "plan" else f"About {plans.pages_for(r.credits):,} extra pages")
    return {"at": r.at.isoformat(), "kind": r.kind, "title": title, "plan": r.plan,
            "plan_name": (plan["name"] if plan else r.plan) if r.kind == "plan" else None,
            "amount_paise": r.amount_paise, "currency": r.currency, "credits": r.credits,
            "status": "pending" if r.status == "created" else r.status,
            "reason": r.error_description if r.status == "failed" else None,
            "order_id": r.razorpay_order_id, "receipt": r.receipt, "method": r.method,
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


def transactions(ctx: Context, limit: int = 5, offset: int = 0, *, pending: bool = False) -> dict[str, Any]:
    """Billing's transaction history: plan months and credit packs, paid, failed, refunded or
    void (and, with pending, still waiting), newest first, each with its amount, date, how it
    was paid and its receipt id, and how many there are in all."""
    shown = _SHOWN + (("created",) if pending else ())
    with db.session(ctx) as s:
        total = s.scalar(text("SELECT count(*) FROM payments WHERE tenant_id = :t AND status = ANY(:st)"),
                         {"t": ctx.require_tenant(), "st": list(shown)}) or 0
    return {"total": total, "items": listing(ctx, limit, offset, shown)}


def payment(ctx: Context, order_id: str) -> dict[str, Any]:
    with db.session(ctx) as s:
        r = s.execute(text(_LIST + " AND razorpay_order_id = :o"), {"t": ctx.require_tenant(), "o": order_id}).first()
    return {"payment": _out(r) if r else None}

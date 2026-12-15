"""Billing for one workspace: its billing details, the payment methods Razorpay saved for it,
bought credits and their history, automatic reload, and cancelling a plan.

- Billing details (billing_profiles): email, name and address, set by a workspace admin. The
  email and name prefill Razorpay Checkout.
- Payment methods: Razorpay keeps them. When a payer ticks "save" in Checkout, Razorpay stores a
  token for the workspace's Razorpay customer (app.payments.ensure_customer). The list is read
  from Razorpay's Tokens API (GET /customers/:id/tokens) and copied into payment_methods with
  only Razorpay's token id and what is shown: the method, the card network and last 4 digits,
  or the UPI ID. Removing one deletes Razorpay's token first. Razorpay has no "default", so that
  choice is kept here.
- Bought credits (tenants.credit_balance, credit_ledger): packs add to it (app.payments); the
  part of an AI request beyond the month's limit is taken from it (app.ai_usage).
- Automatic reload: the admin's choice (on/off, the balance to reload below, the pack) is saved.
  Charging a saved method without the payer present needs Razorpay's recurring payments (a
  card or UPI mandate registered with a token, then POST /payments/create/recurring), which
  must be switched on for the merchant's Razorpay account. Until that is in place nothing is
  ever charged automatically, and the page says so.
- Cancelling a plan: months are bought one at a time, so there is no renewal charge to stop.
  Cancelling records the admin's decision (audit log) and the plan ends at the end of its
  paid month as any paid month does; paying for another month withdraws it.

Rows are written in the system context for the caller's own workspace only (members can't
write these tables or their tenants row); reads go through the caller's own context.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import text

from app import ai_usage, audit, db, payments
from app.tenancy import Context, system_context

log = logging.getLogger(__name__)
log.addFilter(payments.RedactFilter())

PROFILE_FIELDS = ("email", "name", "address_line1", "address_line2", "city", "state", "postal_code", "country")
# The page says this while automatic reload can't charge anyone (see the module docstring).
RELOAD_WAITING = ("Automatic reload starts once recurring payments are switched on for PublishPDF's Razorpay "
                  "account. Until then nothing is charged automatically; your choice is saved.")


class BillingError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message, self.status = message, status


# ------------------------------------------------------------------ billing details


def profile(ctx: Context) -> dict[str, Any]:
    with db.session(ctx) as s:
        row = s.execute(text(f"SELECT {', '.join(PROFILE_FIELDS)}, updated_at FROM billing_profiles WHERE tenant_id = :t"),
                        {"t": ctx.require_tenant()}).first()
    out = {f: (getattr(row, f) if row else None) for f in PROFILE_FIELDS}
    out["updated_at"] = row.updated_at.isoformat() if row else None
    return out


def save_profile(ctx: Context, fields: dict[str, str | None]) -> dict[str, Any]:
    """Set the billing details (blank = not set), and record the change in the audit log."""
    tid = ctx.require_tenant()
    new = {f: ((fields.get(f) or "").strip() or None) for f in PROFILE_FIELDS}
    before = profile(ctx)
    with db.session(system_context()) as s:
        cols = ", ".join(PROFILE_FIELDS)
        vals = ", ".join(f":{f}" for f in PROFILE_FIELDS)
        sets = ", ".join(f"{f} = EXCLUDED.{f}" for f in PROFILE_FIELDS)
        s.execute(text(f"""INSERT INTO billing_profiles (tenant_id, {cols}, updated_by, updated_at)
                           VALUES (:t, {vals}, :by, now())
                           ON CONFLICT (tenant_id) DO UPDATE SET {sets}, updated_by = EXCLUDED.updated_by, updated_at = now()"""),
                  {"t": tid, "by": ctx.user_id, **new})
        audit.record(s, ctx, "billing.details_changed", tenant_id=tid, target_type="tenant", target_id=tid,
                     before={f: before[f] for f in PROFILE_FIELDS}, after=new)
    return profile(ctx)


# ------------------------------------------------------------------ payment methods


def _display(token: dict[str, Any]) -> dict[str, Any] | None:
    """What a Razorpay token shows: method, card network + last 4, UPI ID, bank or wallet.
    None for a token that can't be used (no id, or Razorpay marks it as not active)."""
    tid = str(token.get("id") or "")
    status = str(token.get("status") or "active").lower()
    if not tid.startswith("token_") or status not in ("active", "confirmed", "initiated"):
        return None
    method = str(token.get("method") or "card")
    card = token.get("card") or {}
    vpa = token.get("vpa") or {}
    last4 = str(card.get("last4") or "")
    upi = f"{vpa.get('username')}@{vpa.get('handle')}" if vpa.get("username") and vpa.get("handle") else None

    # Only what RBI's tokenisation rules let a merchant keep (the last four digits and the network
    # or issuer) and Razorpay's token id: never the expiry date (Razorpay Terms Part I §6.1(iii)-(iv)).
    return {"razorpay_token_id": tid, "method": method,
            "brand": card.get("network") or token.get("bank") or token.get("wallet") or None,
            "last4": last4 if len(last4) == 4 and last4.isdigit() else None, "vpa": upi,
            "expiry_month": None, "expiry_year": None,
            "recurring": bool(token.get("recurring"))}


def _customer(tid) -> str | None:
    with db.session(system_context()) as s:
        return s.scalar(text("SELECT razorpay_customer_id FROM billing_profiles WHERE tenant_id = :t"), {"t": tid})


def _sync(tid, customer: str) -> None:
    """Copy Razorpay's saved tokens for the customer into payment_methods: new ones added, the
    shown fields refreshed, ones Razorpay no longer lists removed. With no default left, the
    oldest becomes the default."""
    listed = payments._razorpay("get", f"/customers/{customer}/tokens")
    shown = [d for d in (_display(t) for t in (listed.get("items") or []) if isinstance(t, dict)) if d]
    with db.session(system_context()) as s:
        s.execute(text("SELECT id FROM tenants WHERE id = :t FOR UPDATE"), {"t": tid})
        s.execute(text("""DELETE FROM payment_methods WHERE tenant_id = :t
                          AND NOT (razorpay_token_id = ANY(CAST(:ids AS text[])))"""),
                  {"t": tid, "ids": [d["razorpay_token_id"] for d in shown]})
        for d in shown:
            s.execute(text("""INSERT INTO payment_methods (tenant_id, razorpay_customer_id, razorpay_token_id, method, brand,
                                                           last4, vpa, expiry_month, expiry_year, recurring)
                              VALUES (:t, :c, :razorpay_token_id, :method, :brand, :last4, :vpa, :expiry_month,
                                      :expiry_year, :recurring)
                              ON CONFLICT (razorpay_token_id) DO UPDATE SET method = EXCLUDED.method, brand = EXCLUDED.brand,
                                  last4 = EXCLUDED.last4, vpa = EXCLUDED.vpa, expiry_month = EXCLUDED.expiry_month,
                                  expiry_year = EXCLUDED.expiry_year, recurring = EXCLUDED.recurring, updated_at = now()
                              WHERE payment_methods.tenant_id = EXCLUDED.tenant_id"""), {"t": tid, "c": customer, **d})
        _default_if_none(s, tid)


def _default_if_none(s, tid) -> None:
    s.execute(text("""UPDATE payment_methods SET is_default = true, updated_at = now()
                      WHERE id = (SELECT id FROM payment_methods WHERE tenant_id = :t ORDER BY created_at, id LIMIT 1)
                        AND NOT EXISTS (SELECT 1 FROM payment_methods WHERE tenant_id = :t AND is_default)"""), {"t": tid})


def _method_out(r) -> dict[str, Any]:
    return {"id": r.id, "method": r.method, "brand": r.brand, "last4": r.last4, "vpa": r.vpa,
            "expiry_month": r.expiry_month, "expiry_year": r.expiry_year, "recurring": r.recurring,
            "is_default": r.is_default}


def methods(ctx: Context) -> dict[str, Any]:
    """The workspace's saved payment methods, read fresh from Razorpay when it can be reached
    (`synced` False: Razorpay didn't answer, so the last list it gave is shown)."""
    tid = ctx.require_tenant()
    customer = _customer(tid)
    synced = None
    if customer and payments.ready():
        try:
            _sync(tid, customer)
            synced = True
        except payments.PaymentError:
            synced = False
    with db.session(ctx) as s:
        rows = s.execute(text("""SELECT id, method, brand, last4, vpa, expiry_month, expiry_year, recurring, is_default
                                 FROM payment_methods WHERE tenant_id = :t ORDER BY is_default DESC, created_at, id"""),
                         {"t": tid}).all()
    return {"methods": [_method_out(r) for r in rows], "synced": synced, "payments_ready": payments.ready()}


def _method_row(s, tid, method_id: int):
    row = s.execute(text("""SELECT id, razorpay_customer_id, razorpay_token_id, method, brand, last4, vpa, is_default
                            FROM payment_methods WHERE tenant_id = :t AND id = :id FOR UPDATE"""),
                    {"t": tid, "id": method_id}).first()
    if row is None:
        raise BillingError("We couldn't find that payment method.", 404)
    return row


def remove_method(ctx: Context, method_id: int) -> dict[str, Any]:
    """Delete Razorpay's token first (so it can't be charged), then the copy here. A token
    Razorpay no longer has (404) is removed here too."""
    tid = ctx.require_tenant()
    with db.session(system_context()) as s:
        row = _method_row(s, tid, method_id)
    try:
        payments._razorpay("delete", f"/customers/{row.razorpay_customer_id}/tokens/{row.razorpay_token_id}")
    except payments.PaymentError as e:
        if e.status != 404:
            raise BillingError(f"Razorpay didn't remove it ({e.message}). Nothing changed; please try again.", 502) from None
    with db.session(system_context()) as s:
        s.execute(text("DELETE FROM payment_methods WHERE tenant_id = :t AND id = :id"), {"t": tid, "id": method_id})
        _default_if_none(s, tid)
        audit.record(s, ctx, "billing.payment_method_removed", tenant_id=tid, target_type="payment_method",
                     target_id=row.razorpay_token_id,
                     before={"method": row.method, "brand": row.brand, "last4": row.last4, "vpa": row.vpa})
    return methods(ctx)


def make_default(ctx: Context, method_id: int) -> dict[str, Any]:
    tid = ctx.require_tenant()
    with db.session(system_context()) as s:
        row = _method_row(s, tid, method_id)
        if not row.is_default:
            s.execute(text("UPDATE payment_methods SET is_default = false, updated_at = now() WHERE tenant_id = :t AND is_default"),
                      {"t": tid})
            s.execute(text("UPDATE payment_methods SET is_default = true, updated_at = now() WHERE id = :id"), {"id": row.id})
            audit.record(s, ctx, "billing.payment_method_default", tenant_id=tid, target_type="payment_method",
                         target_id=row.razorpay_token_id,
                         after={"method": row.method, "brand": row.brand, "last4": row.last4, "vpa": row.vpa})
    return methods(ctx)


# ------------------------------------------------------------------ bought credits


def _reload(row) -> dict[str, Any]:
    return {"enabled": bool(row.auto_reload_enabled) if row else False,
            "below": row.auto_reload_below if row else None,
            "pack": row.auto_reload_pack if row else None,
            # No code path charges a saved method today (see the module docstring).
            "charging": False, "note": RELOAD_WAITING}


def credits(ctx: Context) -> dict[str, Any]:
    """The bought-credit balance, the packs on sale and the automatic reload choice."""
    tid = ctx.require_tenant()
    with db.session(ctx) as s:
        bal = s.scalar(text("SELECT credit_balance FROM tenants WHERE id = :t"), {"t": tid})
        row = s.execute(text("""SELECT auto_reload_enabled, auto_reload_below, auto_reload_pack
                                FROM billing_profiles WHERE tenant_id = :t"""), {"t": tid}).first()
    return {"balance": ai_usage.balance_shown(bal), "packs": payments.packs(), "payments_ready": payments.ready(),
            "auto_reload": _reload(row)}


def save_auto_reload(ctx: Context, *, enabled: bool, below: int | None, pack: int | None) -> dict[str, Any]:
    """Save the automatic reload choice. Turning it on needs a minimum balance and a pack on sale."""
    tid = ctx.require_tenant()
    on_sale = {p["credits"] for p in payments.packs()}
    if enabled and (below is None or pack is None):
        raise BillingError("Pick the balance to reload below and the pack to buy.")
    if pack is not None and pack not in on_sale:
        raise BillingError("Those extra pages aren't on sale.")
    with db.session(system_context()) as s:
        before = s.execute(text("""SELECT auto_reload_enabled, auto_reload_below, auto_reload_pack
                                   FROM billing_profiles WHERE tenant_id = :t"""), {"t": tid}).first()
        s.execute(text("""INSERT INTO billing_profiles (tenant_id, auto_reload_enabled, auto_reload_below, auto_reload_pack,
                                                        updated_by, updated_at)
                          VALUES (:t, :on, :below, :pack, :by, now())
                          ON CONFLICT (tenant_id) DO UPDATE SET auto_reload_enabled = EXCLUDED.auto_reload_enabled,
                              auto_reload_below = EXCLUDED.auto_reload_below, auto_reload_pack = EXCLUDED.auto_reload_pack,
                              updated_by = EXCLUDED.updated_by, updated_at = now()"""),
                  {"t": tid, "on": enabled, "below": below, "pack": pack, "by": ctx.user_id})
        audit.record(s, ctx, "billing.auto_reload_changed", tenant_id=tid, target_type="tenant", target_id=tid,
                     before={"enabled": bool(before.auto_reload_enabled), "below": before.auto_reload_below,
                             "pack": before.auto_reload_pack} if before else None,
                     after={"enabled": enabled, "below": below, "pack": pack})
    return credits(ctx)


def credit_history(ctx: Context, *, limit: int = 20, offset: int = 0) -> dict[str, Any]:
    """Where bought credits went: each AI request that used some, newest first, with the
    feature and report. Packs bought are on Billing's transaction history."""
    tid = ctx.require_tenant()
    with db.session(ctx) as s:
        total = s.scalar(text("SELECT count(*) FROM credit_ledger WHERE tenant_id = :t AND kind = 'usage'"), {"t": tid}) or 0
        rows = s.execute(text("""
            SELECT l.created_at, -l.credits AS credits, l.balance_after, u.feature, u.model,
                   v.report_id, r.company_name, r.period, r.fiscal_year
            FROM credit_ledger l
            JOIN ai_usage u ON u.id = l.ai_usage_id
            LEFT JOIN report_versions v ON v.id = u.version_id
            LEFT JOIN reports r ON r.id = v.report_id
            WHERE l.tenant_id = :t AND l.kind = 'usage'
            ORDER BY l.created_at DESC, l.id DESC LIMIT :n OFFSET :o"""), {"t": tid, "n": limit, "o": offset}).all()
    return {"total": total, "items": [
        {"at": r.created_at.isoformat(), "credits": round(float(r.credits), 4),
         "balance_after": ai_usage.balance_shown(r.balance_after), "feature": r.feature,
         "label": ai_usage.FEATURES.get(r.feature, r.feature), "model": r.model,
         "report": ai_usage._report_label(r.company_name, r.period, r.fiscal_year),
         "report_id": str(r.report_id) if r.report_id else None} for r in rows]}


# ------------------------------------------------------------------ cancelling a plan


def cancel_plan(ctx: Context) -> dict[str, Any]:
    """Stop the plan at the end of its paid month. Only a paid month that is still running can
    be cancelled, once; the audit log keeps who did it and when the plan ends."""
    from app import plans
    tid = ctx.require_tenant()
    plans.lapse_if_due(tid)
    with db.session(system_context()) as s:
        row = s.execute(text("""UPDATE tenants SET plan_cancelled_at = now()
                                WHERE id = :t AND plan_paid_through > now() AND plan_cancelled_at IS NULL
                                RETURNING plan, plan_paid_through"""), {"t": tid}).first()
        if row is None:
            cur = s.execute(text("SELECT plan_paid_through, plan_cancelled_at FROM tenants WHERE id = :t"), {"t": tid}).one()
            if cur.plan_cancelled_at is not None:
                raise BillingError("This plan is already cancelled.", 409)
            raise BillingError("There's no paid plan to cancel. A plan your PublishPDF contact set up is changed by them.", 409)
        audit.record(s, ctx, "tenant.plan_cancelled", tenant_id=tid, target_type="tenant", target_id=tid,
                     before={"plan": row.plan, "paid_through": row.plan_paid_through.isoformat()},
                     after={"plan": row.plan, "ends_on": row.plan_paid_through.isoformat(),
                            "then": plans.DEFAULT_PLAN})
    return plans.state(ctx)

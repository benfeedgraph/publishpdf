"""Workspace plans: the one place their names, prices and monthly AI credit allowances live.

A plan sets the monthly credit allowance (copied into tenants.ai_monthly_credit_limit, still
the value every AI feature is checked against). A workspace admin pays for a month of a
plan through Razorpay (app.payments), which charges the plan's INR price from the server's
settings (PLAN_PRICE_INR_STARTER, PLAN_PRICE_INR_PRO), never one sent by the browser. They
have no default: until a plan's price is set, its card shows no price and it can't be paid
for. A platform admin can also assign a plan, and
Enterprise is still a request. Building pages without AI and all nine checks are free on
every plan. A paid month ends at tenants.plan_paid_through; the workspace then goes back
to the default plan. Months are bought one at a time, so nothing renews by itself: cancelling
(app.billing) records that the admin wants the plan to stop, and it ends at plan_paid_through
like any paid month; paying for another month withdraws the cancellation.
"""

from __future__ import annotations

from typing import Any

DEFAULT_PLAN = "free"          # new workspaces start here
DOMAIN_PLANS = frozenset({"starter", "pro", "enterprise"})   # the plans that connect their own domain

# Names, blurbs and features say what the public pricing page says (frontend/src/pricing.ts).
PLANS: list[dict[str, Any]] = [
    {"key": "free", "name": "Free", "price_inr_month": 0, "credits": 50,
     "blurb": "Try AI layout on a few reports a month.",
     "features": ["Unlimited reports built without AI", "All nine figure checks", "50 AI credits a month"]},
    {"key": "starter", "name": "Starter", "credits": 500,
     "blurb": "A company publishing its quarterly results.",
     "features": ["Every page of every PDF converted", "All nine figure checks", "Your own domain",
                  "Top up 250, 500 or 1,000 credits any time"]},
    {"key": "pro", "name": "Pro", "credits": 2000,
     "blurb": "Annual reports and investor decks, with AI on throughout.",
     "features": ["Everything in Starter", "Full AI on 100+ page annual reports",
                  "Markdown, JSON and CSV copies of every report", "The lowest price per credit"]},
    {"key": "enterprise", "name": "Enterprise", "price_inr_month": None, "credits": None,
     "blurb": "Many companies or brands, with an allowance set for you.",
     "features": ["Everything in Pro", "Custom monthly allowance", "A named PublishPDF contact",
                  "Onboarding and review support"]},
]
BY_KEY = {p["key"]: p for p in PLANS}
# The Free plan while the free trial is on (app.trial): its credits are for the whole trial.
_TRIAL_FEATURES = ["{days} days, {daily} PDFs a day",
                   "The first {pages} pages of each PDF converted; later pages shown blurred",
                   "All nine figure checks", "Publish to a preview site"]


def _plan(key: str) -> dict[str, Any] | None:
    """A plan as it stands today: the Free plan is the free trial while the trial is on."""
    plan = BY_KEY.get(key)
    if plan is None or key != DEFAULT_PLAN:
        return plan
    from app import trial
    if not trial.enabled():
        return plan
    from app.config import get_settings
    cfg = get_settings()
    words = {"days": cfg.trial_days, "daily": cfg.trial_daily_pdfs, "pages": cfg.trial_pages,
             "credits": cfg.trial_credits}
    return {**plan, "name": "Free trial", "credits": cfg.trial_credits, "trial": True,
            "blurb": f"Try PublishPDF on your own reports for {cfg.trial_days} days. No card needed.",
            "features": [f.format(**words) for f in _TRIAL_FEATURES]}
# The plans bought through Razorpay, and the setting that holds each one's monthly price.
_PRICE_SETTING = {"starter": "plan_price_inr_starter", "pro": "plan_price_inr_pro"}
# "What a credit buys" is told as AI layout builds of a report this many pages long.
REFERENCE_PAGES = 30


def payable(key: str) -> bool:
    """A plan a workspace buys a month of through Razorpay (Starter, Pro), price set or not."""
    plan = BY_KEY.get(key)
    return bool(plan and key in _PRICE_SETTING and plan["credits"])


def price_inr(key: str) -> int | None:
    """One month of a plan in whole rupees: Free is 0, Starter and Pro are their settings
    (None until set), Enterprise has none."""
    if key in _PRICE_SETTING:
        from app.config import get_settings
        return getattr(get_settings(), _PRICE_SETTING[key])
    plan = BY_KEY.get(key)
    return plan.get("price_inr_month") if plan else None


def price_paise(key: str) -> int:
    """What one month of a plan costs, in paise (Razorpay's unit for INR)."""
    price = price_inr(key) if payable(key) else None
    if not price:
        raise ValueError("This plan can't be bought.")
    return int(price) * 100


def rows() -> list[dict[str, Any]]:
    """The plan table with each plan's current price."""
    # price_usd_month: only for the dashboard released before INR prices, while it is still the one
    # served (the API is deployed before it; see DEPLOY.md). It never states a price: 0 for Free,
    # None ("Talk to us") for the rest. Remove once the new dashboard is live.
    return [{**_plan(p["key"]), "price_inr_month": price_inr(p["key"]),
             "price_usd_month": 0 if p["key"] == "free" else None} for p in PLANS]


def get(key: str | None) -> dict[str, Any] | None:
    return _plan(key or "")


def allowance_for(key: str, custom_credits: int | None = None) -> int | None:
    """The monthly limit a plan sets. Enterprise takes the admin's number (None = no limit)."""
    plan = _plan(key)
    if plan is None:
        raise KeyError(key)
    return custom_credits if plan["credits"] is None else plan["credits"]


# ------------------------------------------------------------------ a workspace's plan


def state(ctx) -> dict[str, Any]:
    """The workspace's plan, its allowance this month and any upgrade it asked for."""
    from sqlalchemy import text

    from app import ai_usage, build_modes, db, trial
    from app.config import get_settings
    a = ai_usage.allowance(ctx)                     # ends a paid month that is over first
    with db.session(ctx) as s:
        trial_state = trial.status(s, ctx.require_tenant())
        row = s.execute(text("""SELECT plan, plan_requested, plan_requested_at, plan_paid_through, plan_cancelled_at,
                                       date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' AS month_start
                                FROM tenants WHERE id = :t"""), {"t": ctx.require_tenant()}).one()
    cfg = get_settings()
    build = build_modes.layout_credits(REFERENCE_PAGES)
    month_start = row.month_start
    renews = month_start.replace(year=month_start.year + (month_start.month == 12),
                                 month=1 if month_start.month == 12 else month_start.month + 1)
    table = rows()
    return {"plan": row.plan, "plan_info": next((p for p in table if p["key"] == row.plan), None),
            "requested": row.plan_requested,
            "requested_at": row.plan_requested_at.isoformat() if row.plan_requested_at else None,
            "paid_through": row.plan_paid_through.isoformat() if row.plan_paid_through else None,
            "cancelled_at": row.plan_cancelled_at.isoformat() if row.plan_cancelled_at else None,
            "month_start": month_start.isoformat(), "renews_on": renews.isoformat(),
            "allowance": a, "credit_usd": cfg.ai_credit_usd,
            # Each limit the plan sets, with what is used of it and when it starts again.
            "limits": [] if a["limit"] is None else [
                {"key": "trial_credits", "name": "Free trial AI credits", "limit": a["limit"], "used": a["used"],
                 "remaining": a["remaining"], "resets_at": None} if trial_state else
                {"key": "monthly_credits", "name": "Monthly AI credits", "limit": a["limit"], "used": a["used"],
                 "remaining": a["remaining"], "resets_at": renews.isoformat()}],
            "trial": trial_state,
            "reference_pages": REFERENCE_PAGES, "build_credits": build,
            "payments_ready": bool(cfg.razorpay_key_id and cfg.razorpay_key_secret),
            "plans": [{**p, "payable": payable(p["key"]),
                       # Both come from the price, so a plan with no price set shows neither.
                       "per_credit_inr": round(p["price_inr_month"] / p["credits"], 2)
                       if p["price_inr_month"] and p["credits"] else None,
                       "builds": p["credits"] // build
                       if p["credits"] and build and p["price_inr_month"] is not None else None} for p in table]}


def lapse_if_due(tenant_id) -> None:
    """A paid month that has ended puts the workspace back on the default plan and its
    allowance. Runs in the system context (members can't write their tenants row), for one
    workspace only; does nothing when no paid month has ended."""
    from sqlalchemy import text

    from app import audit, db
    from app.tenancy import system_context
    lim = allowance_for(DEFAULT_PLAN)
    with db.session(system_context()) as s:
        # The locked read is re-checked after a concurrent lapse commits, so only one call
        # ends the month (and audits it).
        before = s.execute(text("""WITH old AS (SELECT id, plan, plan_paid_through FROM tenants
                                               WHERE id = :t AND plan_paid_through <= now() FOR UPDATE)
                                   UPDATE tenants t SET plan = :p, ai_monthly_credit_limit = :lim, plan_paid_through = NULL,
                                                        plan_cancelled_at = NULL
                                   FROM old WHERE t.id = old.id
                                   RETURNING old.plan, old.plan_paid_through"""),
                           {"p": DEFAULT_PLAN, "lim": lim, "t": tenant_id}).first()
        if before is not None:
            audit.record(s, system_context(), "tenant.plan_lapsed", tenant_id=tenant_id, target_type="tenant",
                         target_id=tenant_id, before={"plan": before.plan, "paid_through": before.plan_paid_through.isoformat()},
                         after={"plan": DEFAULT_PLAN, "monthly_credits": lim})


def request_upgrade(ctx, key: str) -> None:
    """Record the plan a workspace asked for; a platform admin sees it and assigns it.
    Members can't write their own tenants row (RLS), so this one column pair is set in
    the system context — for the caller's own workspace only."""
    from sqlalchemy import text

    from app import audit, db
    from app.tenancy import system_context
    if key not in BY_KEY:
        raise ValueError("Unknown plan.")
    tid = ctx.require_tenant()
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET plan_requested = :p, plan_requested_at = now() WHERE id = :t"),
                  {"p": key, "t": tid})
    with db.session(ctx) as s:
        audit.record(s, ctx, "tenant.plan_requested", target_type="tenant", target_id=tid, after={"plan": key})


def assign(s, ctx, tenant, key: str, custom_credits: int | None = None) -> dict[str, Any]:
    """Platform admin: put a workspace on a plan. Its allowance becomes the enforced monthly
    limit; an upgrade request it had is cleared, and so is the end of a paid month (an
    assigned plan runs until it is changed)."""
    from sqlalchemy import text

    from app import audit
    if key not in BY_KEY:
        raise ValueError("Unknown plan.")
    limit = allowance_for(key, custom_credits)
    before = s.execute(text("SELECT plan, ai_monthly_credit_limit AS lim FROM tenants WHERE id = :t"), {"t": tenant.id}).one()
    s.execute(text("""UPDATE tenants SET plan = :p, ai_monthly_credit_limit = :lim, plan_paid_through = NULL,
                      plan_cancelled_at = NULL, plan_requested = NULL, plan_requested_at = NULL WHERE id = :t"""),
              {"p": key, "lim": limit, "t": tenant.id})
    s.expire(tenant)
    audit.record(s, ctx, "tenant.plan_changed", tenant_id=tenant.id, target_type="tenant", target_id=tenant.id,
                 before={"plan": before.plan, "monthly_credits": before.lim},
                 after={"plan": key, "monthly_credits": limit})
    return {"plan": key, "ai_monthly_credit_limit": limit}


def custom_domain_allowed(s, ctx, tenant) -> bool:
    """Whether this workspace may connect its own domain: Starter, Pro and Enterprise may (a paid
    month that has ended counts as the Free plan, even before it lapses), the Free plan may not.
    Platform admins and the shared demo workspace (where PublishPDF is tested) always may. A domain
    already connected keeps working on any plan. `s`: a session in the workspace's context."""
    from sqlalchemy import text

    from app.security.auth import DEMO_SLUG
    if ctx.platform_admin or tenant.slug == DEMO_SLUG:
        return True
    row = s.execute(text("""SELECT plan, plan_paid_through IS NULL OR plan_paid_through > now() AS paid_up
                            FROM tenants WHERE id = :t"""), {"t": tenant.id}).one()
    return (row.plan or DEFAULT_PLAN) in DOMAIN_PLANS and row.paid_up

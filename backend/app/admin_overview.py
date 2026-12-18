"""Platform admin: every account and workspace at a glance, with plan, trial and usage.

Read only. Serves /api/admin/overview (headline numbers and what needs attention) and
/api/admin/accounts (every person, each with the workspaces they belong to). A plan is changed
through PUT /api/admin/tenants/{id}/plan (app.plans.assign), as on a workspace's own page."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text

from app import db
from app.ai_usage import balance_shown, shown
from app.config import get_settings
from app.tenancy import Context, system_context

PAID_PLANS = ("starter", "pro", "enterprise")
TRIAL_ENDING_DAYS = 3        # "trials ending soon": ending within this many days
RECENT = 10                  # how many recent sign-ups the overview lists

# One row per workspace: its plan, trial window, members and use. The credits used are counted as
# app.ai_usage counts them for the limit: from the trial's start while the trial applies, else
# from the start of the calendar month (UTC).
_WORKSPACES = text("""
    SELECT t.id, t.slug, t.name, t.status, t.created_at, t.plan, t.plan_requested, t.plan_requested_at,
           t.plan_paid_through, t.plan_cancelled_at, t.ai_monthly_credit_limit AS lim, t.credit_balance AS bal,
           t.trial_started_at, now() AS now,
           (SELECT count(*) FROM memberships m WHERE m.tenant_id = t.id) AS members,
           (SELECT coalesce(sum(u.credits), 0) FROM ai_usage u
             WHERE u.tenant_id = t.id
               AND u.created_at >= CASE WHEN :trial AND coalesce(t.plan, 'free') = 'free' THEN t.trial_started_at
                                        ELSE date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' END) AS used,
           (SELECT count(*) FROM report_versions v
             WHERE v.tenant_id = t.id AND v.created_from_version_id IS NULL) AS uploads,
           (SELECT max(v.created_at) FROM report_versions v
             WHERE v.tenant_id = t.id AND v.created_from_version_id IS NULL) AS last_upload
    FROM tenants t
    ORDER BY t.created_at DESC
""")

_ACCOUNTS = text("""
    SELECT u.id, u.email, u.name, u.created_at, u.is_platform_admin, u.disabled_at,
           u.totp_enabled_at IS NOT NULL AS mfa,
           coalesce(json_agg(json_build_object('tenant_id', m.tenant_id, 'role', m.role)
                             ORDER BY m.created_at) FILTER (WHERE m.id IS NOT NULL), '[]') AS memberships
    FROM users u LEFT JOIN memberships m ON m.user_id = u.id
    GROUP BY u.id
    ORDER BY u.created_at DESC
""")

# Sign-ins: the sessions table is readable only by its own user and the system (RLS), so the
# last sign-in of each account is read in the system context. Only this aggregate is read.
_LAST_SIGN_IN = text("SELECT user_id, max(created_at) AS at FROM sessions GROUP BY user_id")


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def _workspace(r: Any, trial_on: bool, trial_days: int, trial_credits: int) -> dict[str, Any]:
    """A workspace as the admin pages show it. `state` is one of: trial, trial_ended, paid,
    free (the Free plan with the trial switched off) or none (no plan set and no trial)."""
    plan = r.plan
    on_trial = trial_on and (plan or "free") == "free"
    trial = None
    if on_trial:
        ends = r.trial_started_at + timedelta(days=trial_days)
        trial = {"started_at": _iso(r.trial_started_at), "ends_at": _iso(ends), "ended": ends <= r.now,
                 "days_left": max(0, -(-int((ends - r.now).total_seconds()) // 86400))}
    if plan in PAID_PLANS:
        state = "paid"
    elif trial:
        state = "trial_ended" if trial["ended"] else "trial"
    else:
        state = "free" if plan == "free" else "none"
    limit = trial_credits if on_trial else r.lim
    return {
        "id": str(r.id), "slug": r.slug, "name": r.name, "status": r.status, "created_at": _iso(r.created_at),
        "plan": plan, "state": state, "trial": trial,
        # A plan bought through Razorpay runs to the end of its paid month; one an admin assigned
        # has no end (None).
        "paid_through": _iso(r.plan_paid_through), "cancelled_at": _iso(r.plan_cancelled_at),
        "requested": r.plan_requested if r.plan_requested and r.plan_requested != plan else None,
        "requested_at": _iso(r.plan_requested_at),
        "credits_used": shown(float(r.used)), "credit_limit": limit, "credit_balance": balance_shown(r.bal),
        "members": r.members, "uploads": r.uploads, "last_upload": _iso(r.last_upload),
    }


def _load(ctx: Context) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(workspaces, accounts). Each account lists its workspaces by id, with its role in each."""
    from app import trial
    cfg = get_settings()
    trial_on = trial.enabled()
    with db.session(ctx) as s:
        ws = [_workspace(r, trial_on, cfg.trial_days, cfg.trial_credits)
              for r in s.execute(_WORKSPACES, {"trial": trial_on}).all()]
        users = s.execute(_ACCOUNTS).all()
    with db.session(system_context()) as s:
        last = {r.user_id: r.at for r in s.execute(_LAST_SIGN_IN).all()}
    accounts = [{"id": str(u.id), "email": u.email, "name": u.name, "created_at": _iso(u.created_at),
                 "last_sign_in": _iso(last.get(u.id)), "platform_admin": u.is_platform_admin,
                 "disabled": u.disabled_at is not None, "mfa": u.mfa,
                 "workspaces": [{"id": str(m["tenant_id"]), "role": m["role"]} for m in u.memberships]}
                for u in users]
    return ws, accounts


def accounts(ctx: Context) -> dict[str, Any]:
    ws, accts = _load(ctx)
    return {"accounts": accts, "workspaces": ws}


def overview(ctx: Context) -> dict[str, Any]:
    """Headline numbers, plus the workspaces that need a look: upgrade requests, trials ending
    soon or ended without a plan, and the latest sign-ups."""
    ws, accts = _load(ctx)
    by_id = {w["id"]: w for w in ws}
    emails: dict[str, list[str]] = {}
    for a in accts:
        for m in a["workspaces"]:
            emails.setdefault(m["id"], []).append(a["email"])
    for w in ws:
        w["emails"] = emails.get(w["id"], [])

    with db.session(ctx) as s:
        act = s.execute(text("""
            SELECT
              (SELECT count(*) FROM report_versions WHERE created_from_version_id IS NULL
                 AND created_at >= now() - interval '7 days') AS uploads_7d,
              (SELECT count(*) FROM report_versions WHERE created_from_version_id IS NULL
                 AND created_at >= now() - interval '30 days') AS uploads_30d,
              (SELECT count(*) FROM jobs WHERE status = 'failed' AND created_at >= now() - interval '7 days') AS failed_jobs_7d,
              (SELECT coalesce(sum(credits), 0) FROM ai_usage
                WHERE created_at >= date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC') AS credits_month,
              (SELECT coalesce(sum(amount_paise), 0) FROM payments WHERE status = 'paid' AND currency = 'INR'
                 AND paid_at >= date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC') AS revenue_month_paise,
              (SELECT count(*) FROM payments WHERE status = 'paid'
                 AND paid_at >= date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC') AS payments_month
        """)).one()

    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    plans: dict[str, int] = {}
    for w in ws:                             # no plan set: the Free plan (app.plans.effective)
        plans[w["plan"] or "free"] = plans.get(w["plan"] or "free", 0) + 1
    count = lambda state: sum(1 for w in ws if w["state"] == state and w["status"] == "active")  # noqa: E731

    ending = sorted((w for w in ws if w["state"] == "trial" and w["status"] == "active"
                     and w["trial"]["days_left"] <= TRIAL_ENDING_DAYS),
                    key=lambda w: w["trial"]["ends_at"])
    ended = sorted((w for w in ws if w["state"] == "trial_ended" and w["status"] == "active"),
                   key=lambda w: w["trial"]["ends_at"], reverse=True)
    requests = sorted((w for w in ws if w["requested"]), key=lambda w: w["requested_at"] or "", reverse=True)
    recent = []
    for a in accts[:RECENT]:
        first = by_id.get(a["workspaces"][0]["id"]) if a["workspaces"] else None
        recent.append({**a, "workspace": first and {k: first[k] for k in ("id", "slug", "name", "plan", "state")}})

    return {
        "counts": {
            "accounts": len(accts),
            "accounts_7d": sum(1 for a in accts if a["created_at"] and datetime.fromisoformat(a["created_at"]) >= week_ago),
            "workspaces": len(ws),
            "trial": count("trial"), "trial_ended": count("trial_ended"), "paid": count("paid"),
            "suspended": sum(1 for w in ws if w["status"] == "suspended"),
            "upgrade_requests": len(requests),
            "uploads_7d": act.uploads_7d, "uploads_30d": act.uploads_30d, "failed_jobs_7d": act.failed_jobs_7d,
            "credits_month": shown(float(act.credits_month)),
            "revenue_month_inr": act.revenue_month_paise / 100, "payments_month": act.payments_month,
        },
        "plans": plans,
        "upgrade_requests": requests,
        "trials_ending": ending,
        "trials_ended": ended[:RECENT],
        "recent_signups": recent,
    }

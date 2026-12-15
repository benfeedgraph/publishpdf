"""AI usage ledger: what each workspace spent on model calls, and its optional monthly limit.

Every paid model request records one row as soon as it returns — the provider's own token
counts, priced at the configured rates — in its own transaction, so a run that fails
halfway still shows what it spent. Credits are kept exact per row and rounded UP only when
shown or compared with a limit, so nothing is ever under-counted.

A limit (tenants.ai_monthly_credit_limit, set by a platform admin; NULL = none) applies per
calendar month, UTC. Credits bought in packs (tenants.credit_balance, app.payments) come on
top: the part of a request beyond the month's limit is taken from them, one credit_ledger row
per request. User-started AI (double-check) is refused up front when its estimate would need
more than the month's credits left plus the bought ones; automatic AI (section labelling) is
simply skipped once both are used up.
"""

from __future__ import annotations

import logging
import math
import uuid
from typing import Any

from sqlalchemy import text

from app import db
from app.config import get_settings
from app.tenancy import Context

log = logging.getLogger(__name__)

FEATURES = {"ai_check": "AI double-check of flagged figures", "section_labels": "AI section labelling",
            "page_layout": "AI layout of design pages", "chapters": "AI chapter detection for the sidebar",
            "v2_read": "AI reading of the PDF's pages"}


class LimitReached(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def usd_for(provider: str, input_tokens: int, output_tokens: int) -> float:
    cfg = get_settings()
    if provider == "gemini":
        pin, pout = cfg.gemini_price_in_per_m, cfg.gemini_price_out_per_m
    elif provider == "anthropic":
        pin, pout = cfg.anthropic_price_in_per_m, cfg.anthropic_price_out_per_m
    elif provider == "gmi":
        pin = cfg.gmi_price_in_per_m if cfg.gmi_price_in_per_m is not None else cfg.gemini_price_in_per_m
        pout = cfg.gmi_price_out_per_m if cfg.gmi_price_out_per_m is not None else cfg.gemini_price_out_per_m
    else:
        raise ValueError(provider)
    return input_tokens * pin / 1e6 + output_tokens * pout / 1e6


def _credits_exact(usd: float) -> float:
    return usd / get_settings().ai_credit_usd if usd > 0 else 0.0


def shown(credits: float) -> int:
    """Credits as displayed and as compared with a limit: always rounded up."""
    return math.ceil(credits - 1e-9) if credits > 0 else 0


def record(ctx: Context, *, feature: str, provider: str, model: str, input_tokens: int,
           output_tokens: int, version_id: uuid.UUID | None = None, ok: bool = True,
           seconds: float | None = None) -> dict[str, Any]:
    """Write one ledger row now, in its own transaction. Never raises: a failed write is
    logged loudly, but must not turn a model call that already happened into a failed job.
    `seconds`: how long the AI work took, when the feature measures it."""
    usd = usd_for(provider, input_tokens, output_tokens)
    row = {"tenant_id": ctx.require_tenant(), "version_id": version_id, "feature": feature,
           "provider": provider, "model": model, "input_tokens": int(input_tokens),
           "output_tokens": int(output_tokens), "usd": round(usd, 6),
           "credits": round(_credits_exact(usd), 4), "ok": ok,
           "seconds": None if seconds is None else round(max(0.0, float(seconds)), 2)}
    try:
        with db.session(ctx) as s:
            usage_id = s.execute(text("""INSERT INTO ai_usage (tenant_id, version_id, feature, provider, model,
                                  input_tokens, output_tokens, usd, credits, ok, seconds)
                              VALUES (:tenant_id, :version_id, :feature, :provider, :model,
                                  :input_tokens, :output_tokens, :usd, :credits, :ok, :seconds)
                              RETURNING id"""), row).scalar_one()
    except Exception:  # noqa: BLE001
        log.exception("AI usage NOT recorded: %s", row)
        return row
    if row["credits"] > 0:
        try:
            draw_bought_credits(row["tenant_id"], usage_id)
        except Exception:  # noqa: BLE001
            log.exception("Bought credits NOT drawn for AI usage row %s", usage_id)
    return row


REFUND_FEATURE = "refund"
FEATURES[REFUND_FEATURE] = "Given back: a free-trial build that failed"


def refund_failed_build(ctx: Context, version_id: uuid.UUID) -> float:
    """On the free trial a build that fails doesn't use up the trial's credits: what it spent
    since its last refund (a "Try again" that fails again is refunded again, only for itself)
    is given back as one more ledger row with negative credits. The ledger stays append-only
    and the money (usd) stays as spent. Paid plans are charged for failed builds as before.
    Returns the credits given back. Never raises: a build that failed must still be marked so."""
    from app import trial
    try:
        with db.session(ctx) as s:
            plan = s.scalar(text("SELECT plan FROM tenants WHERE id = :t"), {"t": ctx.require_tenant()})
            if not trial.applies(plan):
                return 0.0
            s.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"refund:{version_id}"})
            spent = float(s.scalar(text("""
                SELECT coalesce(sum(credits), 0) FROM ai_usage
                WHERE version_id = :v AND feature <> :refund
                  AND id > coalesce((SELECT max(id) FROM ai_usage WHERE version_id = :v AND feature = :refund), 0)
            """), {"v": version_id, "refund": REFUND_FEATURE}))
            if spent <= 0:
                return 0.0
            s.execute(text("""INSERT INTO ai_usage (tenant_id, version_id, feature, provider, model,
                                  input_tokens, output_tokens, usd, credits, ok)
                              VALUES (:t, :v, :f, 'publishpdf', '-', 0, 0, 0, :c, true)"""),
                      {"t": ctx.require_tenant(), "v": version_id, "f": REFUND_FEATURE, "c": -round(spent, 4)})
            return round(spent, 4)
    except Exception:  # noqa: BLE001
        log.exception("Failed build's trial credits NOT given back (version %s)", version_id)
        return 0.0


def draw_bought_credits(tenant_id: uuid.UUID, usage_id: int) -> float:
    """Take the part of one recorded request that lies beyond its month's limit from the
    workspace's bought credits (as many as there are), once: the ledger row is unique to the
    request. The month's earlier requests (lower ids) decide where the limit was crossed.
    Runs in the system context (members can't write their tenants row), for this workspace only."""
    from app.tenancy import system_context
    q = "SELECT ai_monthly_credit_limit AS lim, credit_balance AS bal FROM tenants WHERE id = :t"
    with db.session(system_context()) as s:
        # Most workspaces have no bought credits: answer those without locking their row.
        t = s.execute(text(q), {"t": tenant_id}).one()
        if t.lim is None or t.bal <= 0:
            return 0.0
        t = s.execute(text(q + " FOR UPDATE"), {"t": tenant_id}).one()
        if t.lim is None or t.bal <= 0:
            return 0.0
        u = s.execute(text("""
            SELECT u.credits,
                   (SELECT coalesce(sum(e.credits), 0) FROM ai_usage e
                     WHERE e.tenant_id = u.tenant_id AND e.id < u.id
                       AND e.created_at >= date_trunc('month', u.created_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC') AS before
            FROM ai_usage u WHERE u.id = :u AND u.tenant_id = :t"""), {"u": usage_id, "t": tenant_id}).one()
        before, credits, lim = float(u.before), float(u.credits), float(t.lim)
        beyond = max(0.0, before + credits - lim) - max(0.0, before - lim)
        take = round(min(beyond, float(t.bal)), 4)
        if take <= 0:
            return 0.0
        left = round(max(0.0, float(t.bal) - take), 4)
        # The ledger row first: a request already drawn from inserts nothing and changes nothing.
        drawn = s.execute(text("""INSERT INTO credit_ledger (tenant_id, kind, credits, balance_after, ai_usage_id)
                                  VALUES (:t, 'usage', :c, :b, :u) ON CONFLICT DO NOTHING RETURNING id"""),
                          {"t": tenant_id, "c": -take, "b": left, "u": usage_id}).first()
        if drawn is None:
            return 0.0
        s.execute(text("UPDATE tenants SET credit_balance = :b WHERE id = :t"), {"b": left, "t": tenant_id})
        return take


# On the free trial (app.trial) the credits are counted from the trial's start, not the month's.
_ALLOWANCE = text("""
    SELECT t.ai_monthly_credit_limit AS lim, t.credit_balance AS bal, t.plan,
           t.trial_started_at + make_interval(days => :trial_days) <= now() AS trial_over,
           (SELECT coalesce(sum(credits), 0) FROM ai_usage u
             WHERE u.tenant_id = t.id
               AND u.created_at >= CASE WHEN :trial AND coalesce(t.plan, 'free') = 'free' THEN t.trial_started_at
                                        ELSE date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' END) AS used
    FROM tenants t WHERE t.id = :tid
""")


def balance_shown(credits) -> int:
    """Bought credits as displayed and as spendable: always rounded DOWN, so nobody is shown
    a credit they don't have."""
    return math.floor(float(credits) + 1e-9) if credits and float(credits) > 0 else 0


def allowance(ctx: Context) -> dict[str, Any]:
    return _allowance(ctx)[0]


def _allowance(ctx: Context) -> tuple[dict[str, Any], bool]:
    """This month's use against the limit. `remaining` (the month's credits left) and
    `available` (those plus the bought credits) are None when there is no limit.
    A paid plan month that has ended is closed first, so its allowance stops applying."""
    from app import plans, trial
    plans.lapse_if_due(ctx.require_tenant())
    cfg = get_settings()
    with db.session(ctx) as s:
        row = s.execute(_ALLOWANCE, {"tid": ctx.require_tenant(), "trial": trial.enabled(),
                                     "trial_days": cfg.trial_days}).one()
    on_trial = trial.applies(row.plan)
    # The trial's credits are its own allowance; once it has ended, there are none left.
    lim = cfg.trial_credits if on_trial else row.lim
    used = shown(float(row.used))
    remaining = None if lim is None else 0 if on_trial and row.trial_over else max(0, lim - used)
    balance = balance_shown(row.bal)
    return {"limit": lim, "used": used, "remaining": remaining, "balance": balance,
            "available": None if remaining is None else remaining + balance}, on_trial


def check(ctx: Context, credits_needed: int) -> None:
    a, on_trial = _allowance(ctx)
    if a["available"] is not None and credits_needed > a["available"]:
        # Said in pages (app.plans.pages_text); the check itself is in credits.
        from app.plans import pages_text
        bought = f" and {pages_text(a['balance'])} you added" if a["balance"] else ""
        if on_trial:
            raise LimitReached(
                f"This needs {pages_text(credits_needed)} of your allowance, but your free trial has "
                f"{pages_text(a['remaining'])} left{bought}. Choose a plan to keep using AI.")
        raise LimitReached(
            f"This needs {pages_text(credits_needed)} of your allowance, but your workspace has "
            f"{pages_text(a['remaining'])} left this month{bought}. Add pages on Usage, choose a bigger plan, "
            "or ask your PublishPDF contact to raise the limit.")


def can_run_automatic(ctx: Context) -> bool:
    """For automatic AI (no estimate step): allowed until the month's credits and the bought
    ones are used up."""
    a = allowance(ctx)
    return a["available"] is None or a["available"] > 0


_TOTALS = text("""
    SELECT feature, count(*) AS requests, coalesce(sum(input_tokens), 0) AS tin,
           coalesce(sum(output_tokens), 0) AS tout, coalesce(sum(usd), 0) AS usd,
           coalesce(sum(credits), 0) AS credits
    FROM ai_usage
    WHERE tenant_id = :tid AND created_at >= :since
    GROUP BY feature
""")


def summary(ctx: Context, *, recent: int = 20) -> dict[str, Any]:
    """This month (UTC) by feature, plus the latest requests. Counts and money only."""
    from app import plans
    tid = ctx.require_tenant()
    plans.lapse_if_due(tid)
    with db.session(ctx) as s:
        since = s.scalar(text("SELECT date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"))
        rows = s.execute(_TOTALS, {"tid": tid, "since": since}).all()
        last = s.execute(text("""
            SELECT u.created_at, u.feature, u.model, u.input_tokens, u.output_tokens, u.usd, u.credits, u.ok,
                   u.version_id, r.company_name, r.period, r.fiscal_year, v.report_id
            FROM ai_usage u
            LEFT JOIN report_versions v ON v.id = u.version_id
            LEFT JOIN reports r ON r.id = v.report_id
            WHERE u.tenant_id = :tid ORDER BY u.created_at DESC, u.id DESC LIMIT :n"""),
            {"tid": tid, "n": recent}).all()
        lim = s.scalar(text("SELECT ai_monthly_credit_limit FROM tenants WHERE id = :tid"), {"tid": tid})
    by_feature = [{"feature": r.feature, "label": FEATURES.get(r.feature, r.feature), "requests": r.requests,
                   "input_tokens": int(r.tin), "output_tokens": int(r.tout), "usd": round(float(r.usd), 4),
                   "credits": shown(float(r.credits))} for r in rows]
    used_exact = sum(float(r.credits) for r in rows)
    used = shown(used_exact)
    return {
        "month_start": since.isoformat(),
        "credit_usd": get_settings().ai_credit_usd,
        "month": {"credits": used, "usd": round(sum(float(r.usd) for r in rows), 4),
                  "requests": sum(r.requests for r in rows),
                  "input_tokens": sum(int(r.tin) for r in rows), "output_tokens": sum(int(r.tout) for r in rows)},
        "by_feature": by_feature,
        "limit": lim, "remaining": None if lim is None else max(0, lim - used),
        "recent": [{"at": r.created_at.isoformat(), "feature": r.feature, "label": FEATURES.get(r.feature, r.feature),
                    "model": r.model, "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
                    "usd": round(float(r.usd), 4), "credits": round(float(r.credits), 4), "ok": r.ok,
                    "report": _report_label(r.company_name, r.period, r.fiscal_year),
                    "report_id": str(r.report_id) if r.report_id else None} for r in last],
    }


def month_credits_by_tenant(admin_ctx: Context) -> dict[str, int]:
    """Platform admin: this month's credits per workspace (for the tenants list)."""
    with db.session(admin_ctx) as s:
        rows = s.execute(text("""
            SELECT tenant_id, sum(credits) AS c FROM ai_usage
            WHERE created_at >= date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'
            GROUP BY tenant_id""")).all()
    return {str(r.tenant_id): shown(float(r.c)) for r in rows}


# ------------------------------------------------------------------ credit history


def _month_start(month: str | None):
    """'YYYY-MM' → that month's first instant (UTC); None → the current month."""
    from datetime import datetime, timezone
    if month:
        y, m = (int(x) for x in month.split("-"))
        return datetime(y, m, 1, tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    return datetime(now.year, now.month, 1, tzinfo=timezone.utc)


def _next_month(d):
    return d.replace(year=d.year + (d.month == 12), month=1 if d.month == 12 else d.month + 1)


def _report_label(company, period, fy) -> str | None:
    if not company:
        return None
    return f"{company} · FY{fy}" if period == "fy" else f"{company} · {period.upper()} FY{fy}"


def history(ctx: Context, *, month: str | None = None, page: int = 1, page_size: int = 50) -> dict[str, Any]:
    """Credit history for one workspace: the last 12 months, and for one month every
    report's spend and every request (paged). Read straight from the ledger."""
    tid = ctx.require_tenant()
    start = _month_start(month)
    end = _next_month(start)
    page, page_size = max(1, page), min(200, max(1, page_size))
    with db.session(ctx) as s:
        months = s.execute(text("""
            SELECT to_char(date_trunc('month', created_at AT TIME ZONE 'UTC'), 'YYYY-MM') AS m,
                   count(*) AS requests, coalesce(sum(credits), 0) AS credits, coalesce(sum(usd), 0) AS usd
            FROM ai_usage WHERE tenant_id = :tid
              AND created_at >= (date_trunc('month', now() AT TIME ZONE 'UTC') - interval '11 months') AT TIME ZONE 'UTC'
            GROUP BY 1 ORDER BY 1 DESC"""), {"tid": tid}).all()
        reports = s.execute(text("""
            SELECT v.report_id, r.company_name, r.period, r.fiscal_year, u.feature,
                   count(*) AS requests, sum(u.credits) AS credits, sum(u.usd) AS usd,
                   array_agg(DISTINCT v.version_no) AS versions
            FROM ai_usage u
            LEFT JOIN report_versions v ON v.id = u.version_id
            LEFT JOIN reports r ON r.id = v.report_id
            WHERE u.tenant_id = :tid AND u.created_at >= :a AND u.created_at < :b
            GROUP BY 1, 2, 3, 4, 5"""), {"tid": tid, "a": start, "b": end}).all()
        total = s.scalar(text("SELECT count(*) FROM ai_usage WHERE tenant_id = :tid AND created_at >= :a AND created_at < :b"),
                         {"tid": tid, "a": start, "b": end}) or 0
        rows = s.execute(text("""
            SELECT u.created_at, u.feature, u.provider, u.model, u.input_tokens, u.output_tokens, u.usd, u.credits, u.ok,
                   v.version_no, v.report_id, r.company_name, r.period, r.fiscal_year
            FROM ai_usage u
            LEFT JOIN report_versions v ON v.id = u.version_id
            LEFT JOIN reports r ON r.id = v.report_id
            WHERE u.tenant_id = :tid AND u.created_at >= :a AND u.created_at < :b
            ORDER BY u.created_at DESC, u.id DESC LIMIT :n OFFSET :o"""),
            {"tid": tid, "a": start, "b": end, "n": page_size, "o": (page - 1) * page_size}).all()
    by_report: dict[str, dict[str, Any]] = {}
    for r in reports:
        key = str(r.report_id) if r.report_id else "-"
        e = by_report.setdefault(key, {"report_id": str(r.report_id) if r.report_id else None,
                                       "report": _report_label(r.company_name, r.period, r.fiscal_year),
                                       "requests": 0, "credits_exact": 0.0, "usd": 0.0, "features": {}, "versions": set()})
        e["requests"] += r.requests
        e["credits_exact"] += float(r.credits)
        e["usd"] += float(r.usd)
        e["features"][r.feature] = e["features"].get(r.feature, 0.0) + float(r.credits)
        e["versions"].update(x for x in (r.versions or []) if x is not None)
    report_list = sorted(by_report.values(), key=lambda e: -e["credits_exact"])
    for e in report_list:
        e["credits"] = shown(e.pop("credits_exact"))
        e["usd"] = round(e["usd"], 4)
        e["features"] = [{"feature": f, "label": FEATURES.get(f, f), "credits": shown(c)} for f, c in e["features"].items()]
        e["versions"] = sorted(e["versions"])
    return {
        "month": start.strftime("%Y-%m"),
        "credit_usd": get_settings().ai_credit_usd,
        "months": [{"month": m.m, "requests": m.requests, "credits": shown(float(m.credits)),
                    "usd": round(float(m.usd), 4)} for m in months],
        "reports": report_list,
        "total": total, "page": page, "page_size": page_size,
        "rows": [{"at": r.created_at.isoformat(), "feature": r.feature, "label": FEATURES.get(r.feature, r.feature),
                  "provider": r.provider, "model": r.model, "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
                  "usd": round(float(r.usd), 6), "credits": round(float(r.credits), 4), "ok": r.ok,
                  "report": _report_label(r.company_name, r.period, r.fiscal_year),
                  "report_id": str(r.report_id) if r.report_id else None, "version_no": r.version_no} for r in rows],
    }


def history_csv(ctx: Context, month: str | None = None) -> str:
    """Every request of one month, for a spreadsheet."""
    import csv
    import io
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["time_utc", "report", "version", "feature", "provider", "model", "input_tokens",
                "output_tokens", "usd", "credits", "succeeded"])
    page = 1
    while True:
        h = history(ctx, month=month, page=page, page_size=200)
        for r in h["rows"]:
            w.writerow([r["at"], r["report"] or "", r["version_no"] or "", r["label"], r["provider"], r["model"],
                        r["input_tokens"], r["output_tokens"], f'{r["usd"]:.6f}', f'{r["credits"]:.4f}', r["ok"]])
        if page * 200 >= h["total"]:
            return out.getvalue()
        page += 1


# ------------------------------------------------------------------ usage over a date range

GROUPS = ("feature", "report", "model")
TOP_GROUPS = 4                 # more than this many (reports, models) fold into "Other"
MAX_RANGE_DAYS = 366


class BadRange(ValueError):
    pass


def _range(start, end):
    """Inclusive UTC dates → [first instant, instant after the last day)."""
    from datetime import datetime, timedelta, timezone
    if end < start:
        raise BadRange("The range ends before it starts.")
    days = (end - start).days + 1
    if days > MAX_RANGE_DAYS:
        raise BadRange("Pick a range of a year or less.")
    a = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)
    return a, a + timedelta(days=days), days


_JOINS = """
    FROM ai_usage u
    LEFT JOIN report_versions v ON v.id = u.version_id
    LEFT JOIN reports r ON r.id = v.report_id
"""
_KEY = {"feature": "u.feature", "model": "u.model", "report": "v.report_id::text"}


def _totals(row) -> dict[str, Any]:
    exact = float(row.credits or 0)
    return {"credits": shown(exact), "credits_exact": round(exact, 4), "usd": round(float(row.usd or 0), 6),
            "requests": int(row.requests or 0), "input_tokens": int(row.tin or 0),
            "output_tokens": int(row.tout or 0), "tokens": int(row.tin or 0) + int(row.tout or 0),
            "failed": int(row.failed or 0)}


_SUMS = """count(*) AS requests, coalesce(sum(u.credits), 0) AS credits, coalesce(sum(u.usd), 0) AS usd,
           coalesce(sum(u.input_tokens), 0) AS tin, coalesce(sum(u.output_tokens), 0) AS tout,
           count(*) FILTER (WHERE NOT u.ok) AS failed"""


def usage_range(ctx: Context, *, start, end, group: str = "feature") -> dict[str, Any]:
    """One workspace's AI use between two UTC dates (inclusive): totals, the same-length
    period just before, each day split by feature, report or model, and each group's total."""
    from datetime import timedelta
    if group not in GROUPS:
        raise BadRange("Group by feature, report or model.")
    tid = ctx.require_tenant()
    a, b, days = _range(start, end)
    pa = a - timedelta(days=days)
    key = _KEY[group]
    with db.session(ctx) as s:
        cur = s.execute(text(f"SELECT {_SUMS} FROM ai_usage u WHERE u.tenant_id = :tid AND u.created_at >= :a AND u.created_at < :b"),
                        {"tid": tid, "a": a, "b": b}).one()
        prev = s.execute(text(f"SELECT {_SUMS} FROM ai_usage u WHERE u.tenant_id = :tid AND u.created_at >= :a AND u.created_at < :b"),
                         {"tid": tid, "a": pa, "b": a}).one()
        per_day = s.execute(text(f"""
            SELECT (u.created_at AT TIME ZONE 'UTC')::date AS d, {key} AS k, {_SUMS}
            {_JOINS}
            WHERE u.tenant_id = :tid AND u.created_at >= :a AND u.created_at < :b
            GROUP BY 1, 2"""), {"tid": tid, "a": a, "b": b}).all()
        labels: dict[str, str] = {}
        if group == "report":
            ids = sorted({r.k for r in per_day if r.k})
            if ids:
                for r in s.execute(text("SELECT id::text AS id, company_name, period, fiscal_year FROM reports WHERE id::text = ANY(:ids)"),
                                   {"ids": ids}).all():
                    labels[r.id] = _report_label(r.company_name, r.period, r.fiscal_year) or r.id
    # Each group's total; the biggest TOP_GROUPS keep their own colour, the rest fold into "other".
    totals_by: dict[str | None, float] = {}
    for r in per_day:
        totals_by[r.k] = totals_by.get(r.k, 0.0) + float(r.credits)
    named = sorted((k for k in totals_by if k is not None), key=lambda k: (-totals_by[k], k))
    keep = set(named[:TOP_GROUPS])

    def slot(k):
        return k if k in keep else ("none" if k is None else "other")

    def label(k):
        if k == "none":
            return "Not tied to a report" if group == "report" else "Unknown"
        if k == "other":
            return {"report": "Other reports", "model": "Other models"}.get(group, "Other")
        return FEATURES.get(k, k) if group == "feature" else labels.get(k, k) if group == "report" else k

    zero = {"credits_exact": 0.0, "usd": 0.0, "requests": 0, "tokens": 0}
    groups: dict[str, dict[str, Any]] = {}
    series: dict[str, dict[str, Any]] = {}
    for r in per_day:
        g = slot(r.k)
        e = groups.setdefault(g, {**zero})
        day = series.setdefault(r.d.isoformat(), {})
        c = day.setdefault(g, {**zero})
        for t in (e, c):
            t["credits_exact"] += float(r.credits)
            t["usd"] += float(r.usd)
            t["requests"] += int(r.requests)
            t["tokens"] += int(r.tin) + int(r.tout)
    order = [k for k in named[:TOP_GROUPS]] + [k for k in ("none", "other") if k in groups]

    def rounded(t):
        return {"credits": shown(t["credits_exact"]), "credits_exact": round(t["credits_exact"], 4),
                "usd": round(t["usd"], 6), "requests": t["requests"], "tokens": t["tokens"]}

    out_days = []
    for i in range(days):
        d = (a + timedelta(days=i)).date().isoformat()
        by = series.get(d, {})
        tot = {**zero}
        for t in by.values():
            for f in zero:
                tot[f] += t[f]
        out_days.append({"date": d, **rounded(tot), "by": {g: rounded(t) for g, t in by.items()}})
    return {
        "from": start.isoformat(), "to": end.isoformat(), "days": days, "group": group,
        "credit_usd": get_settings().ai_credit_usd,
        "totals": _totals(cur),
        "previous": {"from": pa.date().isoformat(), "to": (a - timedelta(days=1)).date().isoformat(), **_totals(prev)},
        "groups": [{"key": g, "label": label(g), "report_id": g if group == "report" and g not in ("none", "other") else None,
                    **rounded(groups[g])} for g in order],
        "series": out_days,
    }


def _request_filters(group_filters: dict[str, str | None]) -> tuple[str, dict[str, Any]]:
    sql, params = "", {}
    if group_filters.get("feature"):
        sql += " AND u.feature = :f_feature"
        params["f_feature"] = group_filters["feature"]
    if group_filters.get("model"):
        sql += " AND u.model = :f_model"
        params["f_model"] = group_filters["model"]
    rep = group_filters.get("report")
    if rep == "none":
        sql += " AND v.report_id IS NULL"
    elif rep:
        sql += " AND v.report_id::text = :f_report"
        params["f_report"] = rep
    status = group_filters.get("status")
    if status == "ok":
        sql += " AND u.ok"
    elif status == "failed":
        sql += " AND NOT u.ok"
    return sql, params


def _request_row(r) -> dict[str, Any]:
    return {"at": r.created_at.isoformat(), "feature": r.feature, "label": FEATURES.get(r.feature, r.feature),
            "provider": r.provider, "model": r.model, "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
            "usd": round(float(r.usd), 6), "credits": round(float(r.credits), 4), "ok": r.ok,
            "seconds": None if r.seconds is None else float(r.seconds),
            "report": _report_label(r.company_name, r.period, r.fiscal_year),
            "report_id": str(r.report_id) if r.report_id else None, "version_no": r.version_no}


_REQUEST_COLS = """u.id, u.created_at, u.feature, u.provider, u.model, u.input_tokens, u.output_tokens, u.usd,
                   u.credits, u.ok, u.seconds, v.version_no, v.report_id, r.company_name, r.period, r.fiscal_year"""


def request_log(ctx: Context, *, start, end, filters: dict[str, str | None], page: int = 1,
             page_size: int = 15) -> dict[str, Any]:
    """Every request in a UTC date range, newest first, filtered and paged, with the values
    each filter can take in that range."""
    tid = ctx.require_tenant()
    a, b, _ = _range(start, end)
    page, page_size = max(1, page), min(200, max(1, page_size))
    where, params = _request_filters(filters)
    base = {"tid": tid, "a": a, "b": b, **params}
    in_range = "WHERE u.tenant_id = :tid AND u.created_at >= :a AND u.created_at < :b"
    with db.session(ctx) as s:
        total = s.scalar(text(f"SELECT count(*) {_JOINS} {in_range}{where}"), base) or 0
        rows = s.execute(text(f"""SELECT {_REQUEST_COLS} {_JOINS} {in_range}{where}
                                  ORDER BY u.created_at DESC, u.id DESC LIMIT :n OFFSET :o"""),
                         {**base, "n": page_size, "o": (page - 1) * page_size}).all()
        opts = s.execute(text(f"""SELECT DISTINCT u.feature, u.model, v.report_id, r.company_name, r.period, r.fiscal_year
                                  {_JOINS} {in_range}"""), {"tid": tid, "a": a, "b": b}).all()
    features = sorted({o.feature for o in opts}, key=lambda f: FEATURES.get(f, f))
    reports = {str(o.report_id): _report_label(o.company_name, o.period, o.fiscal_year) for o in opts if o.report_id}
    return {
        "from": start.isoformat(), "to": end.isoformat(), "total": total, "page": page, "page_size": page_size,
        "rows": [_request_row(r) for r in rows],
        "options": {"features": [{"key": f, "label": FEATURES.get(f, f)} for f in features],
                    "reports": sorted(({"key": k, "label": v} for k, v in reports.items()), key=lambda x: x["label"] or "")
                    + ([{"key": "none", "label": "Not tied to a report"}] if any(not o.report_id for o in opts) else []),
                    "models": sorted({o.model for o in opts})},
    }


def request_log_csv(ctx: Context, *, start, end, filters: dict[str, str | None]) -> str:
    """The filtered requests of a range, for a spreadsheet."""
    import csv
    import io
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["time_utc", "report", "version", "feature", "provider", "model", "input_tokens",
                "output_tokens", "usd", "credits", "succeeded"])
    page = 1
    while True:
        h = request_log(ctx, start=start, end=end, filters=filters, page=page, page_size=200)
        for r in h["rows"]:
            w.writerow([r["at"], r["report"] or "", r["version_no"] or "", r["label"], r["provider"], r["model"],
                        r["input_tokens"], r["output_tokens"], f'{r["usd"]:.6f}', f'{r["credits"]:.4f}', r["ok"]])
        if page * 200 >= h["total"]:
            return out.getvalue()
        page += 1


def usage_range_csv(ctx: Context, *, start, end, group: str = "feature") -> str:
    """Each day of a range split by feature, report or model, for a spreadsheet."""
    import csv
    import io
    u = usage_range(ctx, start=start, end=end, group=group)
    names = {g["key"]: g["label"] for g in u["groups"]}
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["date_utc", group, "requests", "tokens", "usd", "credits"])
    for d in u["series"]:
        for k in names:
            t = d["by"].get(k)
            if t:
                w.writerow([d["date"], names[k], t["requests"], t["tokens"], f'{t["usd"]:.6f}', f'{t["credits_exact"]:.4f}'])
    return out.getvalue()

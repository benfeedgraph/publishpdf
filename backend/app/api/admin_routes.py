"""Platform-admin endpoints: /api/admin/..."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import undefer

from app import audit, db, jobs
from app.api.deps import admin_context, client_ip, platform_admin
from app.api.tenant_routes import job_json
from app.models import Job, Membership, Tenant
from app.security.auth import AuthError, AuthState, admin_reset_totp, create_invite
from app.tenancy import Context, Role, tenant_context

router = APIRouter(prefix="/api/admin", tags=["admin"])


class TenantIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(pattern=r"^[a-z0-9](?:[a-z0-9-]{0,48}[a-z0-9])?$")
    first_admin_email: EmailStr | None = None


class TenantPatch(BaseModel):
    status: str = Field(pattern="^(active|suspended)$")


@router.get("/tenants")
def list_tenants(ctx: Context = Depends(admin_context)) -> dict:
    with db.session(ctx) as s:
        members = (select(Membership.tenant_id, func.count().label("n"))
                   .group_by(Membership.tenant_id).subquery())
        rows = s.execute(select(Tenant, func.coalesce(members.c.n, 0))
                         .options(undefer(Tenant.ai_monthly_credit_limit), undefer(Tenant.plan),
                                  undefer(Tenant.plan_requested))
                         .outerjoin(members, members.c.tenant_id == Tenant.id)
                         .order_by(Tenant.created_at.desc())).all()
    from app import ai_usage
    credits = ai_usage.month_credits_by_tenant(ctx)
    return {"tenants": [{"id": str(t.id), "slug": t.slug, "name": t.name, "status": t.status,
                         "created_at": t.created_at.isoformat(), "member_count": n,
                         "ai_credits_month": credits.get(str(t.id), 0),
                         "ai_monthly_credit_limit": t.ai_monthly_credit_limit,
                         "plan": t.plan, "plan_requested": t.plan_requested}
                        for t, n in rows]}


@router.post("/tenants", status_code=201)
def create_tenant(body: TenantIn, ctx: Context = Depends(admin_context)) -> dict:
    from app import slugs
    if not slugs.workspace_slug_ok(body.slug):
        # the slug is the workspace's dashboard address: not one of the dashboard's own pages
        raise HTTPException(422, "That slug is reserved. Choose another.")
    try:
        with db.session(ctx) as s:
            t = Tenant(name=body.name.strip(), slug=body.slug)
            s.add(t)
            s.flush()
            audit.record(s, ctx, "tenant.created", tenant_id=t.id, target_type="tenant", target_id=t.id,
                         after={"name": t.name, "slug": t.slug})
            if body.first_admin_email:
                create_invite(s, tenant_context(ctx.user_id, t.id, None, platform_admin=True),
                              body.first_admin_email, Role.client_admin)
            return {"id": str(t.id), "slug": t.slug, "name": t.name, "status": t.status}
    except IntegrityError as e:
        raise HTTPException(409, "That slug is already taken.") from e


@router.patch("/tenants/{tenant_id}")
def update_tenant(tenant_id: uuid.UUID, body: TenantPatch, ctx: Context = Depends(admin_context)) -> dict:
    with db.session(ctx) as s:
        t = s.get(Tenant, tenant_id)
        if t is None:
            raise HTTPException(404, "Tenant not found.")
        before = t.status
        t.status = body.status
        audit.record(s, ctx, f"tenant.{'suspended' if body.status == 'suspended' else 'reactivated'}",
                     tenant_id=t.id, target_type="tenant", target_id=t.id,
                     before={"status": before}, after={"status": t.status})
        return {"id": str(t.id), "status": t.status}


class AiLimitIn(BaseModel):
    monthly_credits: int | None = Field(default=None, ge=0, le=10_000_000)   # None = no limit


@router.put("/tenants/{tenant_id}/ai-limit")
def set_ai_limit(tenant_id: uuid.UUID, body: AiLimitIn, ctx: Context = Depends(admin_context)) -> dict:
    with db.session(ctx) as s:
        t = s.get(Tenant, tenant_id)
        if t is None:
            raise HTTPException(404, "Tenant not found.")
        before = t.ai_monthly_credit_limit
        t.ai_monthly_credit_limit = body.monthly_credits
        audit.record(s, ctx, "tenant.ai_limit_changed", tenant_id=t.id, target_type="tenant", target_id=t.id,
                     before={"monthly_credits": before}, after={"monthly_credits": body.monthly_credits})
        return {"id": str(t.id), "ai_monthly_credit_limit": t.ai_monthly_credit_limit}


class PlanIn(BaseModel):
    plan: str = Field(pattern="^(free|starter|pro|enterprise)$")
    # Enterprise only: the custom monthly allowance (None = no limit).
    monthly_credits: int | None = Field(default=None, ge=0, le=10_000_000)


@router.put("/tenants/{tenant_id}/plan")
def set_plan(tenant_id: uuid.UUID, body: PlanIn, ctx: Context = Depends(admin_context)) -> dict:
    """Put a workspace on a plan: its allowance becomes the monthly AI credit limit."""
    from app import plans
    with db.session(ctx) as s:
        t = s.get(Tenant, tenant_id)
        if t is None:
            raise HTTPException(404, "Tenant not found.")
        out = plans.assign(s, ctx, t, body.plan, body.monthly_credits)
        return {"id": str(t.id), **out}


@router.get("/overview")
def admin_overview(ctx: Context = Depends(admin_context)) -> dict:
    """Headline numbers and the workspaces that need a look (app.admin_overview)."""
    from app import admin_overview as ov
    return ov.overview(ctx)


@router.get("/accounts")
def list_accounts(ctx: Context = Depends(admin_context)) -> dict:
    """Every account with its workspaces, and each workspace's plan, trial and use."""
    from app import admin_overview as ov
    return ov.accounts(ctx)


@router.get("/plans")
def list_plans(ctx: Context = Depends(admin_context)) -> dict:
    from app import plans
    return {"plans": plans.rows()}


@router.get("/jobs")
def list_jobs(ctx: Context = Depends(admin_context), status: str | None = Query(None),
              limit: int = Query(100, le=500)) -> dict:
    with db.session(ctx) as s:
        q = select(Job).order_by(Job.created_at.desc()).limit(limit)
        if status:
            q = q.where(Job.status == status)
        return {"jobs": [job_json(j, include_internal=True) for j in s.scalars(q)]}


@router.post("/jobs/{job_id}/rerun")
def rerun_job(job_id: uuid.UUID, ctx: Context = Depends(admin_context)) -> dict:
    with db.session(ctx) as s:
        j = s.get(Job, job_id)
        if j is None:
            raise HTTPException(404, "Job not found.")
        if j.status in ("queued", "running"):
            raise HTTPException(409, "Job is already queued or running.")
        jobs.requeue(s, j)
        audit.record(s, ctx, "job.rerun", tenant_id=j.tenant_id, target_type="job", target_id=j.id)
        return job_json(j, include_internal=True)


@router.get("/tenants/{tenant_id}")
def tenant_detail(tenant_id: uuid.UUID, ctx: Context = Depends(admin_context)) -> dict:
    from app.api.report_routes import report_json
    from app.models import Domain, Report, User

    tctx = tenant_context(ctx.user_id, tenant_id, None, platform_admin=True)
    with db.session(tctx) as s:
        t = s.get(Tenant, tenant_id)
        if t is None:
            raise HTTPException(404, "Tenant not found.")
        from app.reports import fiscal_year_labels, latest_versions, report_slugs, site_paths
        latest = latest_versions(s)
        rows = s.scalars(select(Report).where(Report.tenant_id == tenant_id, Report.deleted_at.is_(None))
                         .order_by(Report.created_at.desc())).all()
        labels = fiscal_year_labels(s, [r.id for r in rows])
        names = report_slugs(s, [r.id for r in rows])
        paths = site_paths(s, [r.id for r in rows])
        reports = []
        for r in rows:
            v = latest.get(r.id)
            reports.append(report_json(r, [v] if v else [], labels.get(r.id), names.get(r.id), paths.get(r.id)))
        members = s.execute(select(Membership, User).join(User, User.id == Membership.user_id)
                            .where(Membership.tenant_id == tenant_id)).all()
        jobs_ = s.scalars(select(Job).where(Job.tenant_id == tenant_id).order_by(Job.created_at.desc()).limit(50)).all()
        d = s.scalars(select(Domain).where(Domain.tenant_id == tenant_id, Domain.status != "removed")).first()
        tenant_json = {"id": str(t.id), "slug": t.slug, "name": t.name, "status": t.status,
                       "created_at": t.created_at.isoformat(), "ai_monthly_credit_limit": t.ai_monthly_credit_limit,
                       "plan": t.plan, "plan_requested": t.plan_requested,
                       "plan_requested_at": t.plan_requested_at.isoformat() if t.plan_requested_at else None}
        out = {
            "tenant": tenant_json,
            "reports": reports,
            "members": [{"user_id": str(u.id), "email": u.email, "role": m.role,
                         "mfa_enrolled": u.totp_enabled_at is not None} for m, u in members],
            "jobs": [job_json(j, include_internal=True) for j in jobs_],
            "domain": {"hostname": d.hostname, "status": d.status, "failure_reason": d.failure_reason,
                       "last_checked_at": d.last_checked_at.isoformat() if d.last_checked_at else None} if d else None,
        }
    from app import ai_usage
    out["ai_usage"] = ai_usage.summary(tctx)
    return out


@router.get("/issues")
def issues_overview(ctx: Context = Depends(admin_context)) -> dict:
    """Validation quality across tenants: open issues on each version's latest run."""
    from sqlalchemy import and_

    from app.models import Report, ReportVersion, ValidationIssue

    with db.session(ctx) as s:
        latest = (select(ValidationIssue.version_id, func.max(ValidationIssue.run_no).label("run"))
                  .group_by(ValidationIssue.version_id).subquery())
        rows = s.execute(
            select(Tenant.name, Tenant.id, Tenant.slug, ReportVersion.id, ReportVersion.version_no, Report.fiscal_year, Report.period,
                   Report.report_type, ReportVersion.status, ValidationIssue.check_name, ValidationIssue.severity,
                   func.count())
            .join(latest, latest.c.version_id == ValidationIssue.version_id)
            .join(ReportVersion, ReportVersion.id == ValidationIssue.version_id)
            .join(Report, Report.id == ReportVersion.report_id)
            .join(Tenant, Tenant.id == ValidationIssue.tenant_id)
            .where(and_(ValidationIssue.run_no == latest.c.run, ValidationIssue.status == "open"))
            .group_by(Tenant.name, Tenant.id, Tenant.slug, ReportVersion.id, ReportVersion.version_no, Report.fiscal_year,
                      Report.period, Report.report_type, ReportVersion.status, ValidationIssue.check_name,
                      ValidationIssue.severity)).all()
        by_check: dict[str, dict] = {}
        versions: dict[str, dict] = {}
        for tname, tid, tslug, vid, vno, fy, period, rtype, vstatus, check, sev, n in rows:
            c = by_check.setdefault(check, {"check": check, "blocking": 0, "warning": 0})
            c[sev] += n
            v = versions.setdefault(str(vid), {"tenant": tname, "tenant_id": str(tid), "tenant_slug": tslug,
                                               "version_id": str(vid),
                                               "version_no": vno, "report": f"FY{fy} {period.upper()} {rtype}",
                                               "status": vstatus, "blocking": 0, "warning": 0})
            v[sev] += n
        return {"by_check": sorted(by_check.values(), key=lambda c: -c["blocking"]),
                "versions": sorted(versions.values(), key=lambda v: -v["blocking"])}


@router.post("/users/{user_id}/mfa/reset")
def reset_user_mfa(user_id: uuid.UUID, request: Request, state: AuthState = Depends(platform_admin)) -> dict:
    """Turn two-factor off for someone locked out (lost phone, no recovery codes)."""
    try:
        email = admin_reset_totp(state, user_id, client_ip(request))
    except AuthError as e:
        raise HTTPException(404 if str(e) == "No such user." else 400, str(e)) from e
    return {"status": "mfa_reset", "email": email}


# ------------------------------------------------------------------ TEMPORARY: test payments
# Small live Razorpay charges (₹1, a fraction of a dollar) to check the account takes them. No
# razorpay_orders row is written, so nothing is granted and the webhook ignores these orders.
# Remove with frontend/src/pages/AdminPaymentTest.tsx once testing is done.


class TestOrderIn(BaseModel):
    currency: str = Field(pattern="^(INR|USD)$")
    amount_minor: int = Field(ge=1, le=500)  # paise / cents; capped low on purpose


@router.post("/payment-test/order")
def payment_test_order(body: TestOrderIn, state: AuthState = Depends(platform_admin)) -> dict:
    from app import payments

    try:
        key_id, _ = payments._keys()
        order = payments._razorpay("post", "/orders", body={
            "amount": body.amount_minor, "currency": body.currency, "receipt": f"test-{uuid.uuid4().hex[:20]}",
            "notes": {**payments.PRODUCT_NOTE, "purpose": "platform admin payment test", "by": str(state.user.id)},
        })
    except payments.PaymentError as e:
        # Razorpay's own reason, e.g. "The amount must be at least USD 1.00".
        raise HTTPException(400, e.message) from None
    return {"key_id": key_id, "order_id": order["id"], "amount": body.amount_minor, "currency": body.currency,
            "prefill": {"email": state.user.email}}


class TestVerifyIn(BaseModel):
    razorpay_order_id: str = Field(pattern=r"^order_[A-Za-z0-9]{1,40}$")
    razorpay_payment_id: str = Field(pattern=r"^pay_[A-Za-z0-9]{1,40}$")
    razorpay_signature: str = Field(max_length=200)


@router.post("/payment-test/verify")
def payment_test_verify(body: TestVerifyIn, state: AuthState = Depends(platform_admin)) -> dict:
    from app import payments

    try:
        _, secret = payments._keys()
        if not payments.signature_ok(body.razorpay_order_id, body.razorpay_payment_id, body.razorpay_signature, secret):
            raise HTTPException(400, "Signature check failed.")
        p = payments._razorpay("get", f"/payments/{body.razorpay_payment_id}")
        if p.get("status") == "authorized":
            p = payments._razorpay("post", f"/payments/{body.razorpay_payment_id}/capture",
                                   body={"amount": p["amount"], "currency": p["currency"]})
    except payments.PaymentError as e:
        raise HTTPException(400, e.message) from None
    return {"payment_id": p.get("id"), "order_id": p.get("order_id"), "status": p.get("status"),
            "amount": p.get("amount"), "currency": p.get("currency"), "method": p.get("method"),
            "international": p.get("international")}

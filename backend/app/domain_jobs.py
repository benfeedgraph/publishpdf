"""Domain verification/monitoring jobs and the periodic scheduler."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from app.config import get_settings
from app import audit, db, domains, emailer, jobs
from app.models import Domain, Membership, Tenant, User
from app.reports import rebuild_site
from app.tenancy import Context, system_context, worker_context

log = logging.getLogger(__name__)

# Hooks for tests.
RESOLVER: domains.Resolver = domains.live_resolver
TLS_PROBE: domains.TlsProbe | None = None
SSL_GRACE = timedelta(hours=2)


class DomainUnavailable(ValueError):
    """The domain was removed before its queued or manual check could run."""


def run_check(ctx: Context, domain_id: uuid.UUID, *, actor: uuid.UUID | None = None) -> Domain:
    now = datetime.now(timezone.utc)
    with db.session(ctx) as s:
        d = s.get(Domain, domain_id)
        if d is None or d.status == "removed":
            raise DomainUnavailable("domain not found")
        hostname, token, before, checked = d.hostname, d.verify_token, d.status, d.last_checked_at
    view = RESOLVER(hostname)
    res = domains.evaluate(hostname, token, before, view, TLS_PROBE, now=now)
    with db.session(ctx) as s:
        d = s.scalar(select(Domain).where(Domain.id == domain_id).with_for_update())
        if d is None:
            raise DomainUnavailable("domain not found")
        # A removal or a newer completed check wins while this job was waiting for DNS/TLS.
        if d.hostname != hostname or d.status != before or d.last_checked_at != checked:
            s.expunge(d)
            return d
        d.last_checked_at = now
        prev = d.status
        if (res.status == "ssl_issuing" and prev == "ssl_issuing" and res.failure_code is None
                and d.verified_at and now - d.verified_at > SSL_GRACE):
            res = domains.CheckResult("failed", "cert_failed", domains.FAILURES["cert_failed"].format(
                detail="no valid certificate after two hours"))
        # A recovery starts a new certificate issuance window even for a previously live domain.
        if res.status in ("verified", "ssl_issuing", "live") and (d.verified_at is None or prev == "failed"):
            d.verified_at = now
        d.status = res.status
        d.failure_code, d.failure_reason = res.failure_code, res.failure_reason
        if res.cert_expires_at:
            d.cert_expires_at = res.cert_expires_at
        went_live = res.status == "live" and prev != "live"
        if went_live:
            d.live_at = now
        if prev != d.status:
            audit.record(s, ctx, "domain.status_changed", target_type="domain", target_id=d.id,
                         actor_user_id=actor, before={"status": prev},
                         after={"status": d.status, "reason": d.failure_reason})
        broke = prev == "live" and d.status == "failed"
        # A certificate that missed its renewal is told once: no alert since its renewal became
        # overdue. It doesn't wait for (or repeat with) the six-hour limit on "site broke" alerts.
        renewal_missed = (res.failure_code == "cert_expiring" and res.warn_from is not None
                          and (d.last_alert_at is None or d.last_alert_at < res.warn_from))
        if renewal_missed or (broke and (d.last_alert_at is None or now - d.last_alert_at > timedelta(hours=6))):
            d.last_alert_at = now
            _alert(s, ctx, d)
        if went_live or broke:
            rebuild_site(s, ctx)          # canonical origin / sitemap switch to (or away from) the subdomain
        s.flush()
        s.expunge(d)
        return d


def _alert(s, ctx: Context, d: Domain) -> None:
    tenant = s.get(Tenant, ctx.tenant_id)
    admins = s.scalars(select(User.email).join(Membership, Membership.user_id == User.id)
                       .where(Membership.tenant_id == ctx.tenant_id, Membership.role == "client_admin")).all()
    with db.session(system_context()) as ss:
        platform = ss.scalars(select(User.email).where(User.is_platform_admin.is_(True))).all()
    company = tenant.name if tenant else ""
    if d.failure_code == "cert_expiring":
        until = f" It is valid until {d.cert_expires_at:%d %b %Y, %H:%M} UTC." if d.cert_expires_at else ""
        subject = f"Certificate not renewed yet: {d.hostname} ({company})"
        body = (f"The SSL certificate for your report site {d.hostname} hasn't renewed yet. The site is still up.{until}\n\n"
                "If your domain has CAA records, they must allow certificates from one of: "
                f"{get_settings().acme_ca_domains}. The PublishPDF team has been sent this message as well.")
    else:
        subject = f"Action needed: {d.hostname} ({company})"
        body = (f"Your report site {d.hostname} has a problem and may not be reachable:\n\n{d.failure_reason}\n\n"
                "Fix the DNS record(s) shown in Domain settings, then press “Check now”.")
    for to in sorted(set(admins) | set(platform)):
        try:
            emailer.send(to, subject, body)
        except Exception:  # noqa: BLE001 - an alert failure must not break monitoring
            log.exception("failed to send domain alert")


@jobs.handler("domain.check")
def domain_check_job(ctx: Context, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        d = run_check(ctx, uuid.UUID(payload["domain_id"]))
    except DomainUnavailable:
        return {"status": "removed", "reason": None}
    return {"status": d.status, "reason": d.failure_reason}


@jobs.periodic(60)
def schedule_due_checks(now: datetime | None = None) -> int:
    """Called by the worker loop: enqueue checks for domains that are due."""
    now = now or datetime.now(timezone.utc)
    with db.session(system_context()) as s:
        rows = s.scalars(select(Domain).where(Domain.status != "removed")).all()
        due = [(d.id, d.tenant_id) for d in rows
               if d.last_checked_at is None or now - d.last_checked_at >= domains.check_interval(d.status, d.created_at, now)]
    n = 0
    bucket = now.strftime("%Y%m%d%H%M")
    for did, tid in due:
        ctx = worker_context(tid)
        with db.session(ctx) as s:
            jobs.enqueue(s, ctx, "domain.check", {"domain_id": str(did)}, idempotency_key=f"domain:{did}:{bucket}",
                         max_attempts=1)
        n += 1
    return n


@jobs.periodic(240)
def keep_api_warm() -> None:
    """Request the API's /healthz so serverless hosts keep instances warm. A serverless
    Python instance answers one request at a time, and the dashboard fires several at
    once right after sign-in (reports, domain, ...): with one warm instance the second
    request waited ~9 s for a cold one. KEEP_WARM_INSTANCES requests are sent at the same
    moment, so that many instances stay warm."""
    cfg = get_settings()
    url = cfg.keep_warm_url
    if not url:
        return
    import httpx
    from concurrent.futures import ThreadPoolExecutor

    def ping(_: int) -> None:
        try:
            httpx.get(url, timeout=15)
        except httpx.HTTPError:
            pass                  # best effort; the next tick tries again

    n = max(1, cfg.keep_warm_instances)
    with ThreadPoolExecutor(max_workers=n) as pool:
        list(pool.map(ping, range(n)))

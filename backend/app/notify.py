"""Telling the person who uploaded a report that its build is done, so they can leave while it runs.

One email when a version's first build and checks finish (with what needs them next: figures to
confirm, or nothing but publishing), and one if that build fails. Later builds (Apply changes, a
new design) are short and the dashboard says when they finish (and shows a browser notification).
"""

from __future__ import annotations

import logging
import uuid

log = logging.getLogger(__name__)


def _recipient(s, v) -> str | None:
    from app.models import User
    if not v.created_by:
        return None
    u = s.get(User, v.created_by)
    return getattr(u, "email", None) if u is not None else None


def _link(s, ctx, v, step: str) -> str:
    from app.config import get_settings
    from app.models import Tenant
    from app.reports import report_slugs
    tenant = s.get(Tenant, ctx.tenant_id)
    ref = report_slugs(s, [v.report_id]).get(v.report_id) or str(v.report_id)
    ws = tenant.slug if tenant is not None and getattr(tenant, "slug", None) else f"t/{ctx.tenant_id}"
    return f"{get_settings().dashboard_url}/{ws}/reports/{ref}/{step}"


def build_finished(s, ctx, v, *, run: int, blocking: int) -> None:
    """After a version's checks: the first run only (the build the person waited for)."""
    if run != 1:
        return
    to = _recipient(s, v)
    if not to:
        return
    from app.models import Report
    report = s.get(Report, v.report_id)
    name = report.company_name if report is not None else "Your PDF"
    from app import emails
    _send(to, emails.build_ready(name, _link(s, ctx, v, "verify" if blocking else "publish"), blocking))


def build_failed(s, ctx, v, message: str) -> None:
    """When a version's first build fails (a later one keeps the page it had)."""
    if v.validation_summary:
        return
    to = _recipient(s, v)
    if not to:
        return
    from app import emails
    from app.models import Report
    report = s.get(Report, v.report_id)
    _send(to, emails.build_failed(message, _link(s, ctx, v, "verify"), report.company_name if report is not None else None))


def _send(to: str, mail) -> None:
    from app import emailer
    try:
        emailer.send_mail(to, mail)
    except Exception:  # noqa: BLE001 - a missed email never fails a build
        log.exception("build email not sent")


def failed(ctx, vid: uuid.UUID, message: str) -> None:
    from app import db
    from app.models import ReportVersion
    try:
        with db.session(ctx) as s:
            v = s.get(ReportVersion, vid)
            if v is not None:
                build_failed(s, ctx, v, message)
    except Exception:  # noqa: BLE001
        log.exception("build failure email not sent")

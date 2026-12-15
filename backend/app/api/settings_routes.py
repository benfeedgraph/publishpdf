"""Tenant settings: theme (3 modes), logo, disclaimer, robots policy, LLM opt-in,
analytics (GA4 + consent + stats) and the custom domain flow."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import audit, db, domain_jobs, domains, plans, storage
from app.api.deps import require
from app.config import get_settings as get_platform_settings
from app.models import Domain, EdgeHit, Report, ReportVersion, Tenant
from app.render import analyze, site
from app.render import theme as theming
from app.reports import (
    effective_disclaimer,
    effective_theme,
    new_draft_from,
    preview_archive,
    public_origin,
    rebuild_drafts_for_disclaimer,
    rebuild_site,
    settings_for,
    site_nav,
    unfinished_disclaimer,
)
from app.tenancy import Context

router = APIRouter(prefix="/api/tenants/{tenant_id}", tags=["settings"])
# Called by Razorpay, not a signed-in browser: checked by its signature instead.
webhook_router = APIRouter(prefix="/api/payments", tags=["payments"])
WEBHOOK_PATH = "/api/payments/razorpay/webhook"


@webhook_router.post("/razorpay/webhook", include_in_schema=False)
async def razorpay_webhook(request: Request) -> dict:
    """Razorpay's payment.captured / order.paid / payment.failed / refund.processed, signed with
    RAZORPAY_WEBHOOK_SECRET; X-Razorpay-Event-Id (and the payment or refund it is about) makes a
    repeated delivery do nothing."""
    from app import payments
    raw = await request.body()
    try:
        return await run_in_threadpool(payments.handle_webhook, raw, request.headers.get("x-razorpay-signature"),
                                       request.headers.get("x-razorpay-event-id"))
    except payments.PaymentError as e:
        raise _payment_failed(e) from None


# ------------------------------------------------------------------ general settings


@router.get("/settings")
def get_settings_(ctx: Context = Depends(require("report.view"))) -> dict:
    with db.session(ctx) as s:
        st = settings_for(s, ctx)
        theme, adjustments = effective_theme(st)
        origin, custom = public_origin(s, ctx)
        return {"theme": theme, "theme_mode": st.theme_mode, "contrast": theming.contrast_report(theming.validate(st.theme or {})),
                "contrast_adjustments": adjustments, "disclaimer": st.disclaimer,
                "effective_disclaimer": effective_disclaimer(st), "robots_policy": st.robots_policy,
                "ga4_measurement_id": st.ga4_measurement_id, "consent_banner_enabled": st.consent_banner_enabled,
                "llm_assist_enabled": st.llm_assist_enabled, "site_origin": origin, "custom_domain_live": custom,
                "fonts": {"system": list(theming.SYSTEM_FONTS), "google": sorted(theming.GOOGLE_FONTS)},
                "ai_costs": _ai_costs()}


def _ai_costs() -> dict:
    """What a report may spend on AI, shown before upload: the built-in page layout and
    every check are free; the AI double-check of figures read from images is capped."""
    from app.config import get_settings as cfg_
    c = cfg_()
    on = bool(c.gemini_api_key)
    return {"ai_available": on, "auto_check_cap_credits": c.ai_auto_check_max_credits if on else 0,
            "layout_cap_credits": c.ai_layout_max_credits if on else 0, "credit_usd": c.ai_credit_usd}


class SettingsIn(BaseModel):
    disclaimer: str | None = Field(default=None, max_length=5000)
    robots_policy: str | None = Field(default=None, pattern="^(allow_all|search_and_answer|block_ai)$")
    llm_assist_enabled: bool | None = None


@router.put("/settings")
def put_settings(body: SettingsIn, ctx: Context = Depends(require("theme.manage"))) -> dict:
    with db.session(ctx) as s:
        st = settings_for(s, ctx)
        before = {"disclaimer": st.disclaimer, "robots_policy": st.robots_policy, "llm_assist_enabled": st.llm_assist_enabled}
        if body.disclaimer is not None:
            if bad := unfinished_disclaimer(body.disclaimer):
                raise HTTPException(400, f"This disclaimer isn't finished yet: it says \u201c{bad}\u201d. "
                                         "Write the final wording, or leave it empty.")
            st.disclaimer = body.disclaimer.strip() or None
        if body.robots_policy is not None:
            st.robots_policy = body.robots_policy
        if body.llm_assist_enabled is not None:
            st.llm_assist_enabled = body.llm_assist_enabled
        st.updated_at = func.now()
        after = {"disclaimer": st.disclaimer, "robots_policy": st.robots_policy, "llm_assist_enabled": st.llm_assist_enabled}
        audit.record(s, ctx, "settings.changed", target_type="tenant_settings", target_id=ctx.tenant_id,
                     before=before, after=after)
        # Drafts already built carry the old disclaimer in their footer: rebuild them with this one.
        rebuild_drafts_for_disclaimer(s, ctx)
        rebuild_site(s, ctx)
        return after


# ------------------------------------------------------------------ AI usage


@router.get("/ai-usage")
def get_ai_usage(ctx: Context = Depends(require("report.view"))) -> dict:
    """This month's AI spend for the workspace, by feature, with the latest requests."""
    from app import ai_usage
    cfg = get_platform_settings()
    out = ai_usage.summary(ctx)
    out["available"] = {"ai_check": bool(cfg.gemini_api_key), "section_labels": bool(cfg.anthropic_api_key)}
    return out


@router.get("/ai-usage/history")
def get_ai_history(month: str | None = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), page: int = Query(1, ge=1),
                   ctx: Context = Depends(require("report.view"))) -> dict:
    """Credit history: 12 months of totals, then one month by report and request by request."""
    from app import ai_usage
    return ai_usage.history(ctx, month=month, page=page)


@router.get("/ai-usage/history.csv")
def get_ai_history_csv(month: str | None = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
                       ctx: Context = Depends(require("report.view"))) -> Response:
    from app import ai_usage
    body = ai_usage.history_csv(ctx, month)
    name = f"publishpdf-ai-usage-{month or 'this-month'}.csv"
    return Response(body, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _usage_dates(start: date | None, end: date | None) -> tuple[date, date]:
    """A UTC date range; unset = the last 30 days up to today."""
    today = datetime.now(timezone.utc).date()
    end = end or today
    return start or end - timedelta(days=29), end


def _bad_range(e: Exception) -> HTTPException:
    return HTTPException(400, str(e))


@router.get("/ai-usage/range")
def get_ai_usage_range(start: date | None = Query(None, alias="from"), end: date | None = Query(None, alias="to"),
                       group: str = Query("feature", pattern="^(feature|report|model)$"),
                       ctx: Context = Depends(require("report.view"))) -> dict:
    """Usage between two UTC dates: totals, the period before, and each day by feature, report or model."""
    from app import ai_usage
    start, end = _usage_dates(start, end)
    try:
        return ai_usage.usage_range(ctx, start=start, end=end, group=group)
    except ai_usage.BadRange as e:
        raise _bad_range(e) from None


@router.get("/ai-usage/range.csv")
def get_ai_usage_range_csv(start: date | None = Query(None, alias="from"), end: date | None = Query(None, alias="to"),
                           group: str = Query("feature", pattern="^(feature|report|model)$"),
                           ctx: Context = Depends(require("report.view"))) -> Response:
    from app import ai_usage
    start, end = _usage_dates(start, end)
    try:
        body = ai_usage.usage_range_csv(ctx, start=start, end=end, group=group)
    except ai_usage.BadRange as e:
        raise _bad_range(e) from None
    name = f"publishpdf-ai-usage-{start}-to-{end}-by-{group}.csv"
    return Response(body, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


_ID = r"^[0-9a-f-]{36}$|^none$"


def _activity_filters(feature: str | None, report: str | None, model: str | None, status: str | None) -> dict:
    return {"feature": feature, "report": report, "model": model, "status": status}


@router.get("/ai-usage/requests")
def get_ai_usage_requests(start: date | None = Query(None, alias="from"), end: date | None = Query(None, alias="to"),
                          feature: str | None = Query(None, max_length=60), report: str | None = Query(None, pattern=_ID),
                          model: str | None = Query(None, max_length=120), status: str | None = Query(None, pattern="^(ok|failed)$"),
                          page: int = Query(1, ge=1), page_size: int = Query(15, ge=1, le=200),
                          ctx: Context = Depends(require("report.view"))) -> dict:
    """Every request in a range, newest first, filtered by feature, report, model and status, paged."""
    from app import ai_usage
    start, end = _usage_dates(start, end)
    try:
        return ai_usage.request_log(ctx, start=start, end=end, filters=_activity_filters(feature, report, model, status),
                                    page=page, page_size=page_size)
    except ai_usage.BadRange as e:
        raise _bad_range(e) from None


@router.get("/ai-usage/requests.csv")
def get_ai_usage_requests_csv(start: date | None = Query(None, alias="from"), end: date | None = Query(None, alias="to"),
                              feature: str | None = Query(None, max_length=60), report: str | None = Query(None, pattern=_ID),
                              model: str | None = Query(None, max_length=120), status: str | None = Query(None, pattern="^(ok|failed)$"),
                              ctx: Context = Depends(require("report.view"))) -> Response:
    from app import ai_usage
    start, end = _usage_dates(start, end)
    try:
        body = ai_usage.request_log_csv(ctx, start=start, end=end, filters=_activity_filters(feature, report, model, status))
    except ai_usage.BadRange as e:
        raise _bad_range(e) from None
    name = f"publishpdf-ai-requests-{start}-to-{end}.csv"
    return Response(body, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ------------------------------------------------------------------ plan


@router.get("/plan")
def get_plan(ctx: Context = Depends(require("report.view"))) -> dict:
    return plans.state(ctx)


# ------------------------------------------------------------------ paying for a plan (Razorpay)


def _payment_failed(e) -> HTTPException:
    return HTTPException(e.status, e.message)


@router.get("/payments")
def get_payments(ctx: Context = Depends(require("report.view"))) -> dict:
    """The workspace's paid and failed plan payments, newest first."""
    from app import payments
    return {"payments": payments.listing(ctx)}


class CheckoutIn(BaseModel):
    # Only plans sold through Razorpay can be bought (not Free, not Enterprise); one whose price
    # isn't set yet is refused by payments.create_order.
    plan: str = Field(pattern="^(" + "|".join(p["key"] for p in plans.PLANS if plans.payable(p["key"])) + ")$")


@router.post("/plan/checkout")
def start_checkout(body: CheckoutIn, request: Request, ctx: Context = Depends(require("team.manage"))) -> dict:
    """Open a Razorpay order for one month of a plan. The price comes from the server's settings."""
    from app import payments
    auth = getattr(request.state, "auth", None)
    try:
        return payments.create_order(ctx, body.plan, email=auth.user.email if auth else None)
    except payments.PaymentError as e:
        raise _payment_failed(e) from None


class CheckoutDoneIn(BaseModel):
    razorpay_order_id: str = Field(pattern=r"^order_[A-Za-z0-9]{1,40}$")
    razorpay_payment_id: str = Field(pattern=r"^pay_[A-Za-z0-9]{1,40}$")
    razorpay_signature: str = Field(max_length=200)


@router.post("/plan/checkout/verify")
def verify_checkout(body: CheckoutDoneIn, ctx: Context = Depends(require("team.manage"))) -> dict:
    """Checkout's success result: the signature is checked, then the plan starts (once)."""
    from app import payments
    try:
        out = payments.verify(ctx, body.razorpay_order_id, body.razorpay_payment_id, body.razorpay_signature)
    except payments.PaymentError as e:
        raise _payment_failed(e) from None
    return {**out, "plan_state": plans.state(ctx)}


class CheckoutFailedIn(BaseModel):
    razorpay_order_id: str = Field(pattern=r"^order_[A-Za-z0-9]{1,40}$")
    razorpay_payment_id: str | None = Field(default=None, pattern=r"^pay_[A-Za-z0-9]{1,40}$")
    description: str | None = Field(default=None, max_length=2000)


@router.post("/plan/checkout/failed")
def checkout_failed(body: CheckoutFailedIn, ctx: Context = Depends(require("team.manage"))) -> dict:
    """Checkout's payment.failed: kept with Razorpay's reason; the plan doesn't change."""
    from app import payments
    try:
        return payments.record_failure(ctx, body.razorpay_order_id, body.razorpay_payment_id, body.description)
    except payments.PaymentError as e:
        raise _payment_failed(e) from None


class PlanRequestIn(BaseModel):
    plan: str = Field(pattern="^(free|starter|pro|enterprise)$")


@router.post("/plan/request")
def request_plan(body: PlanRequestIn, ctx: Context = Depends(require("team.manage"))) -> dict:
    """Ask for a plan a PublishPDF admin sets up (Enterprise: "Contact us"); they assign it."""
    plans.request_upgrade(ctx, body.plan)
    return plans.state(ctx)


# ------------------------------------------------------------------ theme


class ThemeIn(BaseModel):
    mode: str = Field(pattern="^(match_website|custom|reference)$")
    theme: dict


@router.put("/theme")
def put_theme(body: ThemeIn, ctx: Context = Depends(require("theme.manage"))) -> dict:
    try:
        t = theming.validate(body.theme)
    except theming.ThemeError as e:
        raise HTTPException(400, str(e)) from e
    with db.session(ctx) as s:
        st = settings_for(s, ctx)
        if st.theme and st.theme.get("logo") and not t.get("logo"):
            t["logo"] = st.theme["logo"]          # logo is managed by its own endpoint
        before = {"theme": st.theme, "mode": st.theme_mode}
        st.theme, st.theme_mode = t, body.mode
        audit.record(s, ctx, "theme.changed", target_type="tenant_settings", target_id=ctx.tenant_id,
                     before=before, after={"theme": t, "mode": body.mode})
        rebuild_site(s, ctx)
        used, adjustments = theming.enforce(t)
        return {"theme": t, "contrast": theming.contrast_report(t), "applied": used, "contrast_adjustments": adjustments}


@router.post("/theme/contrast")
def theme_contrast(body: dict, ctx: Context = Depends(require("report.view"))) -> dict:
    try:
        t = theming.validate(body.get("theme", {}))
    except theming.ThemeError as e:
        raise HTTPException(400, str(e)) from e
    return {"contrast": theming.contrast_report(t), "applied": theming.enforce(t)[0]}


class UrlIn(BaseModel):
    url: str = Field(min_length=4, max_length=500)


@router.post("/theme/analyze-website")
def analyze_website(body: UrlIn, ctx: Context = Depends(require("theme.manage"))) -> dict:
    url = body.url if re.match(r"^https?://", body.url) else "https://" + body.url
    try:
        return analyze.analyze_website(url)
    except analyze.FetchError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/theme/analyze-references", include_in_schema=False)
async def analyze_references_legacy(images: list[UploadFile] = File(default=[]),
                                    ctx: Context = Depends(require("theme.manage"))) -> dict:
    """Only for the dashboard released before the design step's "PDF or images" choice was taken
    out, while it is still the one served (the API is deployed before it; see DEPLOY.md): a PDF
    is read as design/from-pdf reads one, anything else is refused with what to use instead.
    Remove once the new dashboard is live."""
    first = await images[0].read(20 * 1024 * 1024) if images else b""
    if not first.startswith(b"%PDF-"):
        raise HTTPException(400, "Choose a PDF, or take the design from a website or a colour palette.")
    try:
        return await run_in_threadpool(analyze.analyze_pdf, first)
    except analyze.FetchError as e:
        raise HTTPException(400, str(e)) from e


class PaletteIn(BaseModel):
    colors: list[str] = Field(min_length=1, max_length=8)


@router.post("/theme/from-palette")
def theme_from_palette(body: PaletteIn, ctx: Context = Depends(require("report.view"))) -> dict:
    try:
        return analyze.palette_proposal(body.colors)
    except analyze.FetchError as e:
        raise HTTPException(400, str(e)) from e


def _store_logo(s, ctx: Context, png: bytes, alt: str | None) -> dict:
    sha = hashlib.sha256(png).hexdigest()
    key = f"assets/logo-{sha[:16]}.png"
    storage.put(ctx, key, png, "image/png")
    st = settings_for(s, ctx)
    t = theming.validate(st.theme or {})
    before = t.get("logo")
    t["logo"] = {"key": key, "alt": (alt or "")[:120], "sha": sha}
    st.theme = t
    audit.record(s, ctx, "theme.logo_changed", target_type="tenant_settings", target_id=ctx.tenant_id,
                 before={"logo": before}, after={"logo": t["logo"]})
    rebuild_site(s, ctx)
    return t["logo"]


@router.post("/theme/logo")
async def upload_logo(file: UploadFile = File(...), ctx: Context = Depends(require("theme.manage"))) -> dict:
    data = await file.read(2 * 1024 * 1024)
    try:
        png, _ = analyze.validate_logo(data)
    except analyze.FetchError as e:
        raise HTTPException(400, str(e)) from e
    with db.session(ctx) as s:
        return {"logo": _store_logo(s, ctx, png, None)}


@router.post("/theme/logo-from-url")
def logo_from_url(body: UrlIn, ctx: Context = Depends(require("theme.manage"))) -> dict:
    try:
        png, _ = analyze.fetch_logo(body.url)
    except analyze.FetchError as e:
        raise HTTPException(400, str(e)) from e
    with db.session(ctx) as s:
        return {"logo": _store_logo(s, ctx, png, None)}


@router.delete("/theme/logo")
def delete_logo(ctx: Context = Depends(require("theme.manage"))) -> dict:
    with db.session(ctx) as s:
        st = settings_for(s, ctx)
        t = theming.validate(st.theme or {})
        t["logo"] = None
        st.theme = t
        audit.record(s, ctx, "theme.logo_removed", target_type="tenant_settings", target_id=ctx.tenant_id)
        rebuild_site(s, ctx)
        return {"logo": None}


@router.get("/theme/logo")
def get_logo(ctx: Context = Depends(require("report.view"))):
    from fastapi.responses import Response
    with db.session(ctx) as s:
        t = settings_for(s, ctx).theme or {}
    logo = t.get("logo")
    if not logo:
        raise HTTPException(404, "No logo.")
    return Response(storage.get(ctx, logo["key"]), media_type="image/png")


PREVIEW_PAGES = 3
# The dashboard swaps this for its own origin: the preview document's base is about:srcdoc
# (so its links can't navigate the frame), and only absolute URLs load from there.
APP_ORIGIN = "__PPDF_APP_ORIGIN__"

# The preview draws the report's first pages, and the design plays no part in that: the drawing
# is kept in this process for the last few reports previewed (at most PREVIEW_KEEP_REPORTS, with
# up to PREVIEW_KEEP_BYTES of pictures), so each further change to the design only fills the
# templates again.
PREVIEW_KEEP_REPORTS = 16
PREVIEW_KEEP_BYTES = 64 * 2 ** 20
_preview_memos: OrderedDict[tuple, dict] = OrderedDict()
_preview_lock = threading.Lock()


def _preview_memo(key: tuple) -> dict:
    with _preview_lock:
        memo = _preview_memos.pop(key, None) or {}
        _preview_memos[key] = memo                  # most recently used last

        def size(m: dict) -> int:
            drawing = (m.get("artwork") or (None, {}))[1]
            pdf = (m.get("inputs") or {}).get("pdf") or b""
            return len(pdf) + sum(len(b) for part in ("art", "web_crops") for b in (drawing.get(part) or {}).values())
        while len(_preview_memos) > 1 and (len(_preview_memos) > PREVIEW_KEEP_REPORTS
                                           or sum(size(m) for m in _preview_memos.values()) > PREVIEW_KEEP_BYTES):
            _preview_memos.popitem(last=False)
        return memo


# Each change in the design editor asks for a new preview, and a quick run of changes used to
# queue several full renders in this process until the proxy in front gave up on them. Only a
# person's newest request is worth drawing: one render runs at a time per workspace, and a
# request that the same person's newer one overtook while it waited answers at once, unrendered.
_preview_turns: dict[str, threading.Lock] = {}
_preview_latest: dict[tuple[str, str], int] = {}


def _preview_turn(ctx: Context) -> tuple[threading.Lock, tuple[str, str], int]:
    who = (str(ctx.tenant_id), str(ctx.user_id))
    with _preview_lock:
        turn = _preview_turns.setdefault(who[0], threading.Lock())
        _preview_latest[who] = ticket = _preview_latest.get(who, 0) + 1
    return turn, who, ticket


def _preview_overtaken(who: tuple[str, str], ticket: int) -> bool:
    with _preview_lock:
        return _preview_latest.get(who, 0) != ticket


def _preview_inputs(ctx: Context, memo: dict | None, sha: str | None, ext_key: str | None,
                    bundle_key: str | None, stored_base: str | None) -> tuple[bytes | None, list | None, set[str]]:
    """(the source PDF, the extract's stored pieces, the stored page's file names) of the report
    previewed: the same in every design, so read from storage once per report version and kept
    with its drawing (`memo`), not again on every change in the editor."""
    if memo is not None and "inputs" in memo:
        got = memo["inputs"]
        return got["pdf"], got["pieces"], got["stored"]
    pdf = None
    if sha:
        from app.reports import source_key
        try:
            pdf = storage.get(ctx, source_key(sha))
        except Exception:  # noqa: BLE001 - no stored PDF: preview the text layout instead
            pdf = None
    pieces = None
    if ext_key:
        from app.v2 import build as v2build
        try:
            pieces = v2build.stored_pieces(json.loads(storage.get(ctx, ext_key)))
        except Exception:  # noqa: BLE001 - charts drawn from their data instead
            pieces = None
    stored: set[str] = set()
    if stored_base and bundle_key:
        try:
            stored = set(json.loads(storage.get(ctx, bundle_key + "_files.json")))
        except Exception:  # noqa: BLE001 - inline everything instead
            stored = set()
    if memo is not None:
        memo["inputs"] = {"pdf": pdf, "pieces": pieces, "stored": stored}
    return pdf, pieces, stored


def _site_home_to_first_page(html: str, page: str) -> str:
    """The site's home link (the logo, the breadcrumb's first step) opens the latest report — in a
    report's design preview, the report itself: it brings back the report's first page (an in-page
    link when that page is the one shown), so a visitor who opened a chapter can always go back."""
    home = 'href="#"' if not page else 'href="#" data-preview-page=""'
    return re.sub(r'href="' + re.escape(site.ORIGIN_PLACEHOLDER) + r'/"', home, html)


@router.post("/theme/preview")
def theme_preview(body: dict, ctx: Context = Depends(require("report.view"))):
    """Live preview for the theme editor: renders the tenant's latest report (or a
    sample) with the given tokens. Identical HTML structure; only CSS differs."""
    try:
        theming.validate(body.get("theme", {}))
    except theming.ThemeError as e:
        raise HTTPException(400, str(e)) from e
    turn, who, ticket = _preview_turn(ctx)
    with turn:
        if _preview_overtaken(who, ticket):
            # a newer preview of this workspace is on its way: the editor shows that one
            return Response(status_code=204, headers={"X-Preview-Superseded": "1"})
        return _draw_theme_preview(body, ctx)


def _draw_theme_preview(body: dict, ctx: Context):
    from fastapi.responses import HTMLResponse
    t = theming.validate(body.get("theme", {}))
    used, _ = theming.enforce(t)
    # Which of the report's web pages to show ("" = the first): its Contents entries open them.
    page = body.get("page") or ""
    if not isinstance(page, str) or not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,200})?", page):
        raise HTTPException(400, "Unknown page.")
    with db.session(ctx) as s:
        # (a deleted report's PDF is never previewed: the newest of the reports still listed is)
        q = (select(ReportVersion).join(Report, Report.id == ReportVersion.report_id)
             .where(ReportVersion.schema_json.is_not(None), Report.deleted_at.is_(None)))
        if body.get("report_id"):
            q = q.where(ReportVersion.report_id == body["report_id"])
        v = s.scalars(q.order_by(ReportVersion.created_at.desc())).first()
        schema = v.schema_json if v else _sample_schema(s.get(Tenant, ctx.tenant_id).name)
        sha = v.source_sha256 if v else None
        # The report's stored page artwork and fonts are the same in every design: link to
        # them instead of inlining megabytes of base64 (which the hosting proxy can refuse).
        stored_base = (f"{APP_ORIGIN}/api/tenants/{ctx.tenant_id}/reports/{v.report_id}/versions/{v.id}/preview/"
                       if v is not None and v.bundle_key else None)
        bundle_key = v.bundle_key if v is not None else None
        ext_key = v.extraction_key if v is not None else None
        memo_key = (ctx.tenant_id, v.id) if v is not None else None
        report = s.get(Report, v.report_id) if v is not None else None
        nav = site_nav(s, ctx, report, v) if report is not None and v.schema_json else None
        from app.editions import edition_of
        edition = edition_of(s, v.id) if v is not None else "web"
        st = settings_for(s, ctx)
        disclaimer = effective_disclaimer(st)
    memo = _preview_memo(memo_key) if memo_key else None
    pdf, stored_pieces, stored = _preview_inputs(ctx, memo, sha, ext_key, bundle_key, stored_base)
    from app.v2 import build as v2build
    logo = f"{APP_ORIGIN}/api/tenants/{ctx.tenant_id}/theme/logo" if used.get("logo") else None
    v2 = v2build.is_v2(schema)
    if v2 and edition == "exact" and pdf:
        # the exact edition: its first pages are enough to judge a design (the pages themselves
        # look the same in every design; only the site around them changes)
        from app.render import site_exact
        files = site_exact.render_report_exact(schema, theme=used, disclaimer=disclaimer, logo_src=logo, pdf_bytes=pdf,
                                               max_pages=PREVIEW_PAGES)
    elif v2:
        # v2: drawing the document is quick, so the preview shows every page; the PDF's own pictures
        # are linked from the stored page (below)
        files, _ = v2build.render_v2(schema, theme=used, disclaimer=disclaimer, logo_src=logo, pdf_bytes=pdf,
                                     pieces=stored_pieces)
    else:
        # The first few pages are enough to judge a design, and keep the preview instant.
        files = site.render_report(schema, theme=used, disclaimer=disclaimer, pdf_bytes=pdf, max_pages=PREVIEW_PAGES,
                                   logo_src=logo, memo=memo if pdf else None)
    base = site.report_base_path(schema["metadata"]).lstrip("/")
    # A long report is one web page per chapter: <base><slug>/index.html after the first.
    pages = {k[len(base):-len("/index.html")] for k in files if k.startswith(base) and k.endswith("/index.html")}
    page = page if page in pages else ""
    html = files[base + (page + "/" if page else "") + "index.html"].decode()
    import base64
    pictures = (".webp", ".woff2") + ((".png", ".jpg", ".jpeg", ".gif", ".svg") if v2 else ())
    for name, data in files.items():
        if name.endswith(pictures):
            target = f"{site.ORIGIN_PLACEHOLDER}/{name}"
            if name in stored and data:
                html = html.replace(target, stored_base + name)
            else:
                uri = f"data:{site.content_type(name)};base64,{base64.b64encode(data).decode()}"
                html = html.replace(target, uri)
    if v2 and stored_base:
        # the PDF's own picture files, as the stored page has them
        for name in sorted(stored):
            if name.endswith(pictures) and name not in files:
                html = html.replace(f"{site.ORIGIN_PLACEHOLDER}/{name}", stored_base + name)
    # The site's own navigation works in the preview as it will for visitors: "Latest results"
    # is this report, "Archive" opens the archive over it (as it will read once this report is
    # published) and the PDF opens in a new tab. Every other link would load the dashboard
    # inside the preview frame: those stay visible but inert; in-page anchors still scroll.
    # Links to the report's own pages (the Contents sidebar, "previous / next") show that page in
    # the preview: the frame runs no scripts, so the dashboard reads data-preview-page on a click
    # and draws that page. A link to the page shown is an in-page link.
    def own_page(m: re.Match) -> str:
        slug, frag = m.group(1).rstrip("/"), m.group(2) or ""
        if slug and slug not in pages:
            return m.group(0)
        return f'href="{frag or "#"}"' if slug == page else f'href="{frag or "#"}" data-preview-page="{slug}"'
    html = re.sub(r'href="' + re.escape(site.ORIGIN_PLACEHOLDER + "/" + base) + r'((?:[a-z0-9][a-z0-9-]*/)?)(#[^"]*)?"', own_page, html)
    html = _site_home_to_first_page(html, page)
    if nav is not None:
        origin = re.escape(site.ORIGIN_PLACEHOLDER)
        html = re.sub(rf'href="{origin}/latest/"', 'href="#"' if not page else 'href="#" data-preview-page=""', html)
        html = re.sub(rf'href="{origin}/archive/"', 'href="#ppdf-archive"', html)
        if stored_base:
            pdf_link = f'href="{stored_base}source.pdf" target="_blank" rel="noopener"'
            html = re.sub(rf'href="{origin}[^"]*/source\.pdf"', lambda _m: pdf_link, html)
        overlay = site.preview_archive_overlay(preview_archive(nav, "#"), theme=used)
        footer = '<footer class="site-footer">'
        html = html.replace(footer, overlay + footer, 1) if footer in html else html.replace("</body>", overlay + "</body>", 1)
    html = re.sub(r'href="' + re.escape(site.ORIGIN_PLACEHOLDER) + r'[^"]*"',
                  'href="#" aria-disabled="true" data-preview-inert="1" title="Links are off in the design preview"', html)
    html = html.replace(site.ORIGIN_PLACEHOLDER, "")
    html = html.replace("</head>", "<base href=\"about:srcdoc\"><style>a[data-preview-inert]{cursor:default}</style></head>", 1)
    return HTMLResponse(html, headers={"X-Frame-Options": "SAMEORIGIN", "X-Robots-Tag": "noindex"})


def _sample_schema(company: str) -> dict:
    fig = lambda fid, raw, value, kind="number", **kw: {  # noqa: E731
        "id": fid, "kind": kind, "raw": raw, "value": value, "iso": None, "unit": "crore", "currency": "INR",
        "period": None, "row_label": kw.get("row"), "col_label": kw.get("col"), "table_id": "b2", "section_id": "s1",
        "role": kw.get("role", "cell"), "source": {"page": 1, "bbox": [0, 0, 1, 1]}, "method": "text_layer",
        "confidence": 1.0, "status": "active", "review": None}
    figures = {"p1f1": fig("p1f1", "Q2 FY26", None, "period", role="header"),
               "p1f2": fig("p1f2", "Q2 FY25", None, "period", role="header"),
               "p1f3": fig("p1f3", "1,234.56", "1234.56", row="Revenue", col="Q2 FY26"),
               "p1f4": fig("p1f4", "1,098.30", "1098.30", row="Revenue", col="Q2 FY25"),
               "p1f5": fig("p1f5", "12.4%", "12.4", "percent", role="text")}
    return {"schema_version": "1.0", "metadata": {
        "company": company, "report_type": "quarterly_results", "fiscal_year": 2026, "period": "q2",
        "period_label": "Sample", "fiscal_year_label": "Sample", "currency": "INR", "reporting_unit": "₹ crore",
        "reporting_unit_canonical": "crore", "source_pdf": {"sha256": "0" * 64, "page_count": 1},
        "extraction": {"timestamp": "", "pipeline_version": "", "methods": {}}, "version": 1},
        "pages": [], "figures": figures, "sections": [{
            "id": "s1", "type": "highlights", "heading": [{"t": "Sample section"}], "heading_text": "Sample section",
            "order": 1, "slug": "sample", "blocks": [
                {"id": "b1", "type": "paragraph", "runs": [{"t": "Revenue grew "}, {"f": "p1f5"}, {"t": " (sample text)."}],
                 "source": {"page": 1, "bbox": [0, 0, 1, 1]}},
                {"id": "b2", "type": "table", "caption": [{"t": "(₹ in crore)"}], "unit": "crore", "currency": "INR",
                 "columns": [{"label": "Q2 FY26"}, {"label": "Q2 FY25"}],
                 "header_rows": [[{"colspan": 1, "runs": [{"f": "p1f1"}]}, {"colspan": 1, "runs": [{"f": "p1f2"}]}]],
                 "rows": [{"label": [{"t": "Revenue"}], "label_text": "Revenue",
                           "cells": [{"runs": [{"f": "p1f3"}]}, {"runs": [{"f": "p1f4"}]}]}],
                 "source": {"page": 1, "bbox": [0, 0, 1, 1]}}]}]}


@router.post("/theme/apply-to-live")
def apply_theme_to_live(ctx: Context = Depends(require("theme.manage"))) -> dict:
    """Published versions are immutable, so a new theme reaches live reports as new
    drafts (same figures, new styling) that go through validation and approval."""
    created = []
    with db.session(ctx) as s:
        for r in s.scalars(select(Report).where(Report.live_version_id.is_not(None))).all():
            v = s.get(ReportVersion, r.live_version_id)
            if v is not None:
                created.append(str(new_draft_from(s, ctx, v).id))
    return {"drafts_created": created}


# ------------------------------------------------------------------ analytics


class AnalyticsIn(BaseModel):
    ga4_measurement_id: str | None = Field(default=None, max_length=20)
    consent_banner_enabled: bool = True
    consent_banner_off_ack: str | None = Field(default=None, max_length=500)


# A GA4 web stream's Measurement ID is "G-" and exactly 10 letters or digits.
GA4_RE = re.compile(r"^G-[A-Z0-9]{10}$")


@router.put("/analytics")
def put_analytics(body: AnalyticsIn, ctx: Context = Depends(require("analytics.manage"))) -> dict:
    gid = (body.ga4_measurement_id or "").strip().upper() or None
    if gid and not GA4_RE.match(gid):
        raise HTTPException(400, "A GA4 Measurement ID is G- followed by 10 letters or digits, like G-XXXXXXXXXX "
                                 "(from GA4 Admin → Data streams).")
    if not body.consent_banner_enabled and not (body.consent_banner_off_ack or "").strip():
        raise HTTPException(400, "To turn off the consent banner, confirm you have another lawful basis for "
                                 "analytics cookies in your markets.")
    with db.session(ctx) as s:
        st = settings_for(s, ctx)
        before = {"ga4_measurement_id": st.ga4_measurement_id, "consent_banner_enabled": st.consent_banner_enabled}
        st.ga4_measurement_id = gid
        st.consent_banner_enabled = body.consent_banner_enabled
        st.consent_banner_off_ack = None if body.consent_banner_enabled else body.consent_banner_off_ack
        after = {"ga4_measurement_id": gid, "consent_banner_enabled": st.consent_banner_enabled,
                 "consent_banner_off_ack": st.consent_banner_off_ack}
        audit.record(s, ctx, "analytics.changed", target_type="tenant_settings", target_id=ctx.tenant_id,
                     before=before, after=after)
        # The tag is injected when pages are served, so the change is live on the next request
        # for every published page (no content re-render needed; approved bundles stay byte-identical).
        return after


@router.get("/analytics/stats")
def analytics_stats(days: int = 30, ctx: Context = Depends(require("report.view"))) -> dict:
    days = max(1, min(days, 365))
    since = datetime.now(timezone.utc) - timedelta(days=days)
    with db.session(ctx) as s:
        rows = s.execute(select(EdgeHit.report_id, EdgeHit.agent_class, func.count())
                         .where(EdgeHit.at >= since, EdgeHit.status < 400)
                         .group_by(EdgeHit.report_id, EdgeHit.agent_class)).all()
        daily = s.execute(select(func.date_trunc("day", EdgeHit.at).label("d"), EdgeHit.agent_class, func.count())
                          .where(EdgeHit.at >= since, EdgeHit.status < 400)
                          .group_by("d", EdgeHit.agent_class).order_by("d")).all()
        reports = {str(r.id): r for r in s.scalars(select(Report)).all()}
    per: dict[str, dict] = {}
    for rid, cls, n in rows:
        key = str(rid) if rid else "site"
        e = per.setdefault(key, {"report_id": key, "views": 0, "crawlers": {}})
        if cls == "human":
            e["views"] += n
        else:
            e["crawlers"][cls.removeprefix("bot:")] = e["crawlers"].get(cls.removeprefix("bot:"), 0) + n
    from app.extraction.schema_builder import period_label
    for k, e in per.items():
        r = reports.get(k)
        e["label"] = f"{period_label(r.period, r.fiscal_year)} {site.REPORT_TYPE_LABEL[r.report_type]}" if r else "Site pages"
    series: dict[str, dict] = {}
    for d, cls, n in daily:
        day = d.date().isoformat()
        e = series.setdefault(day, {"day": day, "views": 0, "crawler_visits": 0})
        e["views" if cls == "human" else "crawler_visits"] += n
    return {"days": days, "reports": sorted(per.values(), key=lambda e: -e["views"]), "daily": list(series.values())}


# ------------------------------------------------------------------ custom domain


def _domain_json(d: Domain | None, company: str) -> dict | None:
    if d is None:
        return None
    return {"id": str(d.id), "hostname": d.hostname, "status": d.status, "failure_code": d.failure_code,
            "failure_reason": d.failure_reason, "last_checked_at": d.last_checked_at.isoformat() if d.last_checked_at else None,
            "verified_at": d.verified_at.isoformat() if d.verified_at else None,
            "live_at": d.live_at.isoformat() if d.live_at else None,
            "cert_expires_at": d.cert_expires_at.isoformat() if d.cert_expires_at else None,
            "records": domains.records(d.hostname, d.verify_token),
            "providers": domains.PROVIDER_NOTES, "it_email": domains.it_email(company, d.hostname, d.verify_token)}


def _locked(feature: str) -> None:
    """A plan feature the workspace's plan doesn't include: 402, with the field the dashboard
    answers by offering the plans."""
    from app.api.report_routes import FieldError
    raise FieldError(402, plans.locked_message(feature), "upgrade")


@router.get("/domain")
def get_domain(ctx: Context = Depends(require("report.view"))) -> dict:
    with db.session(ctx) as s:
        d = s.scalars(select(Domain).where(Domain.status != "removed")).first()
        tenant = s.get(Tenant, ctx.tenant_id)
        origin, custom = public_origin(s, ctx)
        from app.config import get_settings
        cfg = get_settings()
        preview = cfg.preview_origin(tenant.slug)
        return {"domain": _domain_json(d, tenant.name), "preview_origin": preview, "site_origin": origin,
                "custom_domain_live": custom}


class DomainIn(BaseModel):
    # A pasted address (with its path) is cut down to the host, which is then checked for length:
    # a limit here would answer with a generic error instead of saying what is wrong.
    hostname: str = Field(max_length=2000)


@router.post("/domain", status_code=201)
def add_domain(body: DomainIn, ctx: Context = Depends(require("domain.manage"))) -> dict:
    try:
        host = domains.normalize_hostname(body.hostname)
    except domains.DomainError as e:
        raise HTTPException(400, str(e)) from e
    try:
        with db.session(ctx) as s:
            if not plans.tenant_has(s, ctx.tenant_id, "custom_domain"):
                _locked("custom_domain")
            if s.scalars(select(Domain).where(Domain.status != "removed")).first():
                raise HTTPException(409, "Remove the current domain before adding another.")
            d = Domain(tenant_id=ctx.tenant_id, hostname=host, verify_token=domains.new_token())
            s.add(d)
            s.flush()
            audit.record(s, ctx, "domain.added", target_type="domain", target_id=d.id, after={"hostname": host})
            return _domain_json(d, s.get(Tenant, ctx.tenant_id).name)
    except IntegrityError as e:
        raise HTTPException(409, f"{host} is already connected to another PublishPDF workspace. If it is yours, ask that "
                                 "workspace to disconnect it, or contact support.") from e


@router.post("/domain/check")
def check_domain(ctx: Context = Depends(require("domain.manage"))) -> dict:
    with db.session(ctx) as s:
        d = s.scalars(select(Domain).where(Domain.status != "removed")).first()
        if d is None:
            raise HTTPException(404, "No domain to check.")
        # A domain already live keeps being checked (its site stays up); a new one needs the plan.
        if d.status != "live" and not plans.tenant_has(s, ctx.tenant_id, "custom_domain"):
            _locked("custom_domain")
        did = d.id
    try:
        domain_jobs.run_check(ctx, did, actor=ctx.user_id)
    except domain_jobs.DomainUnavailable as exc:
        raise HTTPException(404, "No domain to check.") from exc
    with db.session(ctx) as s:
        current = s.get(Domain, did)
        if current is None or current.status == "removed":
            raise HTTPException(404, "No domain to check.")
        return _domain_json(current, s.get(Tenant, ctx.tenant_id).name)


@router.delete("/domain", status_code=204)
def remove_domain(ctx: Context = Depends(require("domain.manage"))) -> None:
    with db.session(ctx) as s:
        d = s.scalars(select(Domain).where(Domain.status != "removed").with_for_update()).first()
        if d is None:
            raise HTTPException(404, "No domain connected.")
        was_live = d.status == "live"
        # free the hostname for reuse; keep the row for history
        d.hostname = f"{d.hostname}.removed-{d.id.hex[:8]}"
        d.status = "removed"
        audit.record(s, ctx, "domain.removed", target_type="domain", target_id=d.id)
        if was_live:
            rebuild_site(s, ctx)

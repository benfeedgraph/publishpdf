"""Report endpoints: /api/tenants/{tenant_id}/reports/..."""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import defer

from app import audit, db, storage, trial
from app.api.deps import require
from app.api.tenant_routes import job_json
from app.config import get_settings
from app.extraction.dates import FiscalYearError, parse_fiscal_year
from app.extraction.schema_builder import period_label, render_page_png
from app.models import Comment, FigureReview, Job, Report, ReportVersion, SourceFile, User, ValidationIssue
from app.editions import edition_of
from app.render.public_urls import report_path
from app.render.site import ORIGIN_PLACEHOLDER, preview_archive_page, report_base_path
from app.reports import (
    ReportError,
    acknowledge_issue,
    apply_bulk_review,
    apply_review_batch,
    apply_changes,
    changes_pending,
    apply_design,
    apply_figure_action,
    build_mode_of,
    built_design,
    create_upload,
    create_version,
    delete_report,
    design_for,
    design_source,
    design_state,
    disclaimer_problem,
    effective_theme,
    fiscal_year_labels,
    item_numbers,
    landing_of,
    logo_src,
    store_source,
    enqueue_stage,
    flag_figure,
    latest_run_no,
    latest_versions,
    new_draft_from,
    pdf_design_proposal,
    figure_states,
    open_blocking,
    preview_archive,
    publish,
    report_slugs,
    report_status,
    site_paths,
    rollback,
    settings_for,
    site_nav,
    source_key,
    step_states,
    version_jobs,
    versions_for,
)
from app.tenancy import Context

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/tenants/{tenant_id}/reports", tags=["reports"])


class FieldError(HTTPException):
    """A problem with one form field: answered as {"detail": ..., "field": ...} so the
    dashboard shows it under that field (see main.py)."""

    def __init__(self, status: int, detail: str, field: str):
        super().__init__(status, detail)
        self.field = field


def _err(e: ReportError) -> HTTPException:
    return FieldError(e.status, e.message, e.field) if e.field else HTTPException(e.status, e.message)


def _iso(d) -> str | None:
    return d.isoformat() if d else None


def _get_report(s, report_id: uuid.UUID) -> Report:
    r = s.get(Report, report_id)
    if r is None or r.deleted_at is not None:
        raise HTTPException(404, "Report not found.")
    return r


def _get_version(s, report_id: uuid.UUID, version_id: uuid.UUID) -> ReportVersion:
    # schema_json is the full extraction. Load it only when a handler reads it.
    v = s.scalars(select(ReportVersion).options(defer(ReportVersion.schema_json))
                  .where(ReportVersion.id == version_id, ReportVersion.report_id == report_id)).first()
    if v is None:
        raise HTTPException(404, "Version not found.")
    return v


def public_summary(summary: dict | None) -> dict | None:
    """The validation summary as the API shows it: without the run's list of figure ids that
    no check confirmed (the version's headline says how many of them are still unconfirmed)."""
    return None if summary is None else {k: val for k, val in summary.items() if k != "unconfirmed_fids"}


def version_json(v: ReportVersion, *, live_id: uuid.UUID | None = None) -> dict:
    return {"id": str(v.id), "version_no": v.version_no, "status": v.status, "stage": v.stage,
            "error": v.error_plain, "created_at": _iso(v.created_at), "published_at": _iso(v.published_at),
            "is_live": live_id == v.id, "source_sha256": v.source_sha256,
            "schema_sha256": v.schema_sha256, "bundle_sha256": v.bundle_sha256,
            "validation": public_summary(v.validation_summary), "created_from_version_id": str(v.created_from_version_id) if v.created_from_version_id else None,
            "theme_adjustments": (v.theme_snapshot or {}).get("contrast_adjustments"),
            "validated_current": bool(v.schema_sha256 and v.validated_schema_sha256 == v.schema_sha256
                                      and v.validated_bundle_sha256 == v.bundle_sha256),
            # edited values / Not a figure saved but not on the page yet (Apply changes builds them in)
            "changes_pending": changes_pending(v)}


def report_json(r: Report, versions: list[ReportVersion], fy_label: str | None = None, slug: str | None = None,
                site_path: str | None = None) -> dict:
    """`fy_label`: how the company writes the year (reports.fiscal_year_labels), if known.
    `slug`: its dashboard address name (reports.report_slugs), if it has one yet.
    `site_path`: the web address its live (else newest) version's document keeps (reports.site_paths)."""
    latest = versions[0] if versions else None
    base = report_base_path({"site_path": site_path} if site_path else {
        "fiscal_year": r.fiscal_year, "period": r.period, "report_type": r.report_type,
    })
    return {"id": str(r.id), "slug": slug, "company_name": r.company_name, "report_type": r.report_type,
            "fiscal_year": r.fiscal_year, "fiscal_year_label": fy_label,
            "period": r.period, "period_label": period_label(r.period, r.fiscal_year, fy_label),
            "currency": r.currency, "reporting_unit": r.reporting_unit, "status": report_status(r, latest),
            "live_version_id": str(r.live_version_id) if r.live_version_id else None,
            "latest_version": version_json(latest, live_id=r.live_version_id) if latest else None,
            "path": base, "public_path": report_path(base),
            "theme_override": r.theme_override, "created_at": _iso(r.created_at),
            "updated_at": _iso(latest.created_at if latest else r.created_at)}


# ------------------------------------------------------------------ upload & list


@router.post("", status_code=201)
async def upload(file: UploadFile = File(...), company_name: str = Form(...), report_type: str = Form(...),
                 fiscal_year: str = Form(...), period: str = Form(...), currency: str = Form(...),
                 reporting_unit: str = Form(...), period_start: str | None = Form(None),
                 period_end: str | None = Form(None), ctx: Context = Depends(require("report.upload"))) -> dict:
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    try:
        with db.session(ctx) as s:
            trial.check_upload(s, ctx)          # the free trial's days and daily PDFs
        # create_upload checks the file (store_source): an empty file, a renamed text file, a
        # damaged or locked PDF each get their own message from there.
        with db.session(ctx) as s:
            v = create_upload(s, ctx, data, file.filename or "report.pdf", {
                "company_name": company_name, "report_type": report_type, "fiscal_year": fiscal_year,
                "period": period, "currency": currency, "reporting_unit": reporting_unit,
                "period_start": period_start, "period_end": period_end},
                limit_source=lambda src: trial.limit_source(s, ctx, src))
            return {"report_id": str(v.report_id), "report_slug": report_slugs(s, [v.report_id]).get(v.report_id),
                    "version": version_json(v)}
    except ReportError as e:
        raise _err(e) from e


class UploadUrlIn(BaseModel):
    filename: str
    size_bytes: int


@router.post("/upload-url")
def upload_url(body: UploadUrlIn, ctx: Context = Depends(require("report.upload"))) -> dict:
    """Where the browser should send the PDF: straight to storage (a Vercel Blob token, or a
    presigned URL for S3 / Cloudflare R2) so no function size cap applies; otherwise as a
    normal form upload to /inspect."""
    limit = get_settings().max_upload_mb * 1024 * 1024
    if body.size_bytes > limit:
        raise HTTPException(413, f"The file is larger than the {get_settings().max_upload_mb} MB limit.")
    try:
        with db.session(ctx) as s:
            trial.check_upload(s, ctx)          # asked to upgrade before the file is even sent
    except ReportError as e:
        raise _err(e) from e
    key = f"incoming/{uuid.uuid4().hex}.pdf"
    dest = storage.direct_upload(ctx, key, limit)
    if dest is None:
        return {"mode": "form"}
    return {**dest, "key": key}


_INCOMING = re.compile(r"^incoming/[0-9a-f]{32}\.pdf$")


async def _pdf_from_request(file: UploadFile | None, incoming: str | None) -> tuple[bytes, str, str | None]:
    """The uploaded PDF: sent in this request, or already uploaded straight to storage."""
    limit = get_settings().max_upload_mb * 1024 * 1024
    if file is not None:
        return await file.read(limit + 1), file.filename or "report.pdf", None
    if not incoming or not _INCOMING.match(incoming):
        raise HTTPException(400, "Choose a PDF to upload.")
    return b"", "report.pdf", incoming


def _read_incoming(ctx: Context, key: str) -> bytes:
    try:
        data = storage.get(ctx, key)
    except storage.StorageError as e:
        raise HTTPException(400, "The upload didn't finish. Please choose the file again.") from e
    # A presigned PUT can't cap the size up front (R2 has no POST policies): check it here.
    limit = get_settings().max_upload_mb * 1024 * 1024
    if len(data) > limit:
        storage.delete(ctx, key)
        raise HTTPException(413, f"The file is larger than the {get_settings().max_upload_mb} MB limit.")
    return data


SCANNED_PDF = ("This PDF is a scan: its pages are pictures with no text in them, so it can't be turned into a "
               "web page yet. If you have the original file (exported from Word, InDesign, Canva or similar), "
               "upload that PDF instead.")


def _refuse_a_scan(data: bytes) -> None:
    """A PDF whose every page is a picture is refused at once (ReportError, field "file"), not
    after the person has filled in its details, picked a look and a design and started the build,
    which then stopped with "This PDF is a scan". A PDF with some scanned pages is built: those
    pages show their pictures and are flagged for review. (Only for the v2 reader, which every
    production build uses; the old reader, in development, reads scans with OCR.)"""
    from app.v2.pieces import has_text
    if not get_settings().pipeline_v2:
        return
    try:
        text_found = has_text(data)
    except Exception:  # noqa: BLE001 - not a readable PDF: store_source says why, in its own words
        return
    if not text_found:
        raise ReportError(SCANNED_PDF, 422, field="file")


@router.post("/inspect")
async def inspect(file: UploadFile | None = File(None), incoming: str | None = Form(None),
                  filename: str | None = Form(None), ctx: Context = Depends(require("report.upload"))) -> dict:
    """Step 1 of upload: store the PDF and suggest its metadata for the user to confirm."""
    from app.extraction.detect import detect_metadata
    data, name, key = await _pdf_from_request(file, incoming)
    if key:
        data, name = _read_incoming(ctx, key), filename or name
    try:
        _refuse_a_scan(data)
        with db.session(ctx) as s:
            trial_state = trial.check_upload(s, ctx)
            src = store_source(s, ctx, data, name)      # says why a file isn't a usable PDF
            out = {"source_file_id": str(src.id), "filename": src.original_filename, "page_count": src.page_count,
                   "size_bytes": src.size_bytes, "trial": trial_state}
            # how long reading, building and checking it will take, in each look (said before Start)
            from app import estimates
            pages = min(src.page_count or 1, trial_state["pages"]) if trial_state else (src.page_count or 1)
            out["estimates"] = {e: estimates.estimate(s, pages, edition=e) for e in ("web", "exact")}
    except ReportError as e:
        raise _err(e) from e
    finally:
        if key:                                 # kept under its content hash now (or rejected)
            try:
                storage.delete(ctx, key)
            except storage.StorageError:
                pass
    try:
        detected = detect_metadata(data, filename=name)
    except Exception:  # noqa: BLE001 - suggestions are best-effort
        log.exception("metadata detection failed")
        from app.extraction.detect import company_from_filename
        guess = company_from_filename(name)
        detected = {"company_name": guess, "confidence": {"company_name": "low"}} if guess else {}
    # (a trial converts only its first pages: the estimates are for those)
    built = min(out["page_count"], trial_state["pages"]) if trial_state else out["page_count"]
    return {**out, "detected": detected, "build_options": _build_options(ctx, built, _checks_for_pdf(data))}


@router.get("/sources/{source_file_id}/designs")
def upload_designs(source_file_id: uuid.UUID, ctx: Context = Depends(require("report.upload"))) -> dict:
    """The designs an upload can be built in, for the design pop-up's swatches: the PDF's own
    colours and fonts (read once per PDF and kept) and the workspace's saved Brand & design."""
    from app.models import SourceFile
    from app.reports import pdf_design_proposal
    with db.session(ctx) as s:
        src = s.get(SourceFile, source_file_id)
        if src is None:
            raise HTTPException(404, "That upload wasn't found. Upload the PDF again.")
        saved = (settings_for(s, ctx).theme or {}) or None
        sha = src.sha256
    try:
        p = pdf_design_proposal(ctx, sha)
        pdf = {"colors": p["theme"]["colors"], "typography": p["theme"]["typography"]}
    except Exception:  # noqa: BLE001 - the pop-up just shows no swatches for it
        log.exception("couldn't read the PDF's design for the upload pop-up")
        pdf = None
    return {"pdf": pdf, "saved": {"colors": saved.get("colors"), "typography": saved.get("typography")} if saved else None}


def _checks_for_pdf(data: bytes) -> dict | None:
    """How many checks can run on this PDF's figures (a scanned PDF has no text layer for the
    second parser), so the upload screen promises no more than Step 1 will show."""
    import pymupdf

    from app import validation
    from app.extraction.pdf import page_kinds
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
        try:
            return validation.checks_for(*page_kinds(doc))
        finally:
            doc.close()
    except Exception:  # noqa: BLE001 - the screen falls back to wording that holds for any PDF
        log.exception("page kind detection failed")
        return None


def _build_options(ctx: Context, page_count: int, checks: dict | None = None) -> dict:
    """The three ways to build the page, each with the most it can spend, and what this
    workspace has left this month — shown before anything is processed. `checks`: how many
    of the nine checks can run on this PDF's figures (None: not known)."""
    from app import ai_usage, build_modes, editions
    try:
        allowance = ai_usage.allowance(ctx)
    except Exception:  # noqa: BLE001 - the options still show without the allowance
        allowance = None
    from app import plans
    with db.session(ctx) as s:
        long_ok = page_count <= plans.LONG_REPORT_PAGES or plans.tenant_has(s, ctx.require_tenant(), "long_ai")
    options = build_modes.options(page_count)
    if not long_ok:
        # (shown on the option: full AI on this many pages needs Pro)
        options = [{**o, "available": False, "locked": True, "unavailable_reason": plans.locked_message("long_ai")}
                   if o["mode"] == "full" else o for o in options]
    return {"default": build_modes.DEFAULT_MODE if long_ok else "layout", "options": options,
            "allowance": allowance, "credit_usd": get_settings().ai_credit_usd,
            "landing": build_modes.landing_option(page_count), "checks": checks,
            "editions": editions.options()}


class CreateIn(BaseModel):
    source_file_id: uuid.UUID
    company_name: str
    report_type: str
    # As typed: "FY2025-26", "FY26", "2025-26", 2026 ... (read by validate_metadata, which
    # answers with a message for the field instead of a schema error)
    fiscal_year: int | str | None = None
    period: str
    currency: str
    reporting_unit: str
    build_mode: str = Field(default="full", pattern="^(layout|full)$")
    # How the page looks (app.editions): rebuilt as a web page, or every page as printed.
    edition: str = Field(default="web", pattern="^(web|exact)$")
    # The report's design, chosen before the build so the page is built once, in it:
    # pdf (its own PDF's colours and fonts, the default), website (theme_override: the design read
    # from a website, /theme/analyze-website) or saved (the workspace's Brand & design).
    design: str = Field(default="pdf", pattern="^(pdf|website|saved)$")
    theme_override: dict | None = None
    # Opt-in extractive landing page (only for reports with >= 20 pages; ignored otherwise).
    landing: bool = False
    # The most the chosen option could spend, as the person saw it (checked again here).
    credits_shown: int | None = Field(default=None, ge=0)
    # Add the PDF as the next version of this report (a corrected PDF of the same period), as
    # the person chose in the form. None (the default): a report of its own.
    version_of: uuid.UUID | None = None


@router.post("/create", status_code=201)
def create_from_source(body: CreateIn, ctx: Context = Depends(require("report.upload"))) -> dict:
    """Step 2 of upload: file the stored PDF under the confirmed metadata and start processing."""
    from app.models import SourceFile
    try:
        with db.session(ctx) as s:
            src = s.get(SourceFile, body.source_file_id)
            if src is None:
                raise HTTPException(404, "Upload not found. Upload the PDF again.")
            trial.check_upload(s, ctx)
            src = trial.limit_source(s, ctx, src)      # a trial builds the first pages only
            _check_build_estimate(body.build_mode, src.page_count, body.credits_shown)
            _check_long_ai(s, ctx, body.build_mode, src.page_count)
            from app import build_modes
            landing = body.landing and build_modes.landing_available(src.page_count)
            v = create_version(s, ctx, src,
                               body.model_dump(exclude={"source_file_id", "build_mode", "credits_shown", "landing",
                                                        "edition", "design", "theme_override", "version_of"}),
                               build_mode=body.build_mode, landing=landing, edition=body.edition,
                               version_of=body.version_of)
            _set_upload_design(s, ctx, v, body.design, body.theme_override)
            return {"report_id": str(v.report_id), "report_slug": report_slugs(s, [v.report_id]).get(v.report_id),
                    "version": version_json(v)}
    except ReportError as e:
        raise _err(e) from e


def _set_upload_design(s, ctx: Context, v: ReportVersion, design: str, theme_override: dict | None) -> None:
    """The design chosen at upload, saved as the report's own before its first build (which then
    builds the page in it: no second build). "pdf" leaves it to the build (its PDF's design)."""
    from app.render import theme as theming
    report = s.get(Report, v.report_id)
    if report is None or design == "pdf":
        return
    if design == "website":
        if not theme_override:
            raise ReportError("Read a website's design first, or choose another design.")
        try:
            theming.validate(theme_override)
        except theming.ThemeError as e:
            raise ReportError(f"That design can't be used: {e}") from e
        override = theme_override
    else:
        override = deepcopy(settings_for(s, ctx).theme or {}) or None
    before = report.theme_override
    report.theme_override = override
    audit.record(s, ctx, "theme.report_override_changed", target_type="report", target_id=report.id,
                 before={"theme_override": before}, after={"theme_override": override, "source": f"upload:{design}"})


def _check_long_ai(s, ctx: Context, mode: str, page_count: int) -> None:
    """Full AI on a PDF longer than plans.LONG_REPORT_PAGES is a Pro plan feature; AI layout
    works on any length on every plan."""
    from app import plans
    if mode == "full" and page_count > plans.LONG_REPORT_PAGES and not plans.tenant_has(s, ctx.require_tenant(), "long_ai"):
        raise FieldError(402, f"This PDF has {page_count} pages. {plans.locked_message('long_ai')} "
                              "Or build it with AI layout, which works on any length.", "upgrade")


def _check_build_estimate(mode: str, page_count: int, credits_shown: int | None) -> None:
    """Nobody is held to a credit figure they didn't see: an AI option needs the estimate
    the screen showed, and it must still be the current one."""
    from app import build_modes
    current = build_modes.max_credits(mode, page_count)
    if credits_shown != current:
        from app.plans import pages_text
        raise HTTPException(409, f"The estimate for this option is now up to {pages_text(current)} of your allowance. "
                                 "Check it and start again.")


@router.get("")
def list_reports(ctx: Context = Depends(require("report.view"))) -> dict:
    with db.session(ctx) as s:
        reports = s.scalars(select(Report).where(Report.deleted_at.is_(None))
                            .order_by(Report.fiscal_year.desc(), Report.created_at.desc())).all()
        latest = latest_versions(s)
        labels = fiscal_year_labels(s, [r.id for r in reports])
        names = report_slugs(s, [r.id for r in reports])
        paths = site_paths(s, [r.id for r in reports])
        return {"reports": [report_json(r, [latest[r.id]] if r.id in latest else [], labels.get(r.id), names.get(r.id),
                                        paths.get(r.id)) for r in reports]}


@router.get("/fiscal-year")
def check_fiscal_year(value: str = "", period: str | None = None,
                      ctx: Context = Depends(require("report.upload"))) -> dict:
    """What the upload form's Year box will mean, as the person types: the year it ends and
    how the page will write it ("FY2025-26" -> 2026, "Q2 FY26"), or why it can't be read."""
    try:
        fy = parse_fiscal_year(value)
    except FiscalYearError as e:
        raise FieldError(400, str(e), "fiscal_year") from None
    p = (period or "").lower()
    from app.extraction.schema_builder import PERIOD_LABELS
    return {"fiscal_year": fy.year, "fiscal_year_label": fy.label,
            "shown": period_label(p, fy.year, fy.label) if p in PERIOD_LABELS else fy.label}


@router.get("/{report_id}/archive")
def report_archive(report_id: uuid.UUID, ctx: Context = Depends(require("report.view"))) -> dict:
    """The site's own navigation, for this report's previews: "latest" is this report and
    "archive" the company's other published reports, newest first (empty when there are none)."""
    with db.session(ctx) as s:
        return site_nav(s, ctx, _get_report(s, report_id))


_SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,78}[a-z0-9])?")


@router.get("/by-slug/{slug}")
def get_report_by_slug(slug: str, ctx: Context = Depends(require("report.view"))) -> dict:
    """The report at /{workspace}/reports/{slug} in the dashboard: the same answer as
    GET /{report_id}. Only this workspace's reports are looked at (the membership check and
    RLS, as for every report route); one that isn't here is "Report not found." whether or not
    another workspace has that slug. A report with no slug yet (made before migration 0016)
    is addressed by its id."""
    with db.session(ctx) as s:
        rid = None
        if _SLUG.fullmatch(slug):
            try:
                with s.begin_nested():
                    rid = s.scalar(text("SELECT id FROM reports WHERE tenant_id = :t AND slug = :slug AND deleted_at IS NULL"),
                                   {"t": ctx.require_tenant(), "slug": slug})
            except DBAPIError:                  # (migration 0016 not applied yet)
                rid = None
        if rid is None:
            try:
                rid = uuid.UUID(slug)
            except ValueError:
                raise HTTPException(404, "Report not found.") from None
            if report_slugs(s, [rid]):            # it has a slug: that is its address
                raise HTTPException(404, "Report not found.")
        return _report_detail(s, ctx, _get_report(s, rid))


@router.get("/{report_id}")
def get_report(report_id: uuid.UUID, ctx: Context = Depends(require("report.view"))) -> dict:
    with db.session(ctx) as s:
        return _report_detail(s, ctx, _get_report(s, report_id))


def _report_detail(s, ctx: Context, r: Report) -> dict:
    versions = versions_for(s, r.id)
    out = report_json(r, versions, fiscal_year_labels(s, [r.id]).get(r.id), report_slugs(s, [r.id]).get(r.id),
                      site_paths(s, [r.id]).get(r.id))
    out["versions"] = [version_json(v, live_id=r.live_version_id) for v in versions]
    out["design_source"] = design_source(ctx, r, versions[0].source_sha256 if versions else None)
    return out


@router.delete("/{report_id}", status_code=204)
def remove_report(report_id: uuid.UUID, ctx: Context = Depends(require("report.delete"))) -> None:
    with db.session(ctx) as s:
        r = _get_report(s, report_id)
        try:
            delete_report(s, ctx, r)
        except ReportError as e:
            raise _err(e) from e


class ThemeOverrideIn(BaseModel):
    theme_override: dict | None = None


def _apply(report_id: uuid.UUID, body: ThemeOverrideIn, ctx: Context) -> dict:
    from app.render import theme as theming
    with db.session(ctx) as s:
        r = _get_report(s, report_id)
        try:
            done = apply_design(s, ctx, r, body.theme_override)
        except theming.ThemeError as e:
            raise HTTPException(400, str(e)) from e
        out = {"theme_override": r.theme_override, **done}
        if done["version_id"]:
            v = s.get(ReportVersion, uuid.UUID(done["version_id"]))
            out["design"] = design_state(settings_for(s, ctx), r, v, version_jobs(s, v.id))
        return out


@router.post("/{report_id}/design/apply")
def apply_report_design(report_id: uuid.UUID, body: ThemeOverrideIn, ctx: Context = Depends(require("theme.manage"))) -> dict:
    """Apply this design to the report's page — and nothing else: no step changes. The page is
    built in it only when that changes the page (job_id: that build, which the version's
    `design` and `steps` follow); applying the design the page already has does nothing."""
    return _apply(report_id, body, ctx)


@router.put("/{report_id}/theme")
def set_report_theme(report_id: uuid.UUID, body: ThemeOverrideIn, ctx: Context = Depends(require("theme.manage"))) -> dict:
    """The same as POST .../design/apply (kept for older dashboards)."""
    return _apply(report_id, body, ctx)


@router.post("/{report_id}/design/check")
def check_report_design(report_id: uuid.UUID, body: ThemeOverrideIn, ctx: Context = Depends(require("report.view"))) -> dict:
    """What applying these settings would do, without applying them: their design fingerprint,
    whether the report's page is already in it (applied: nothing to apply) and which colours the
    contrast fixes change on the page. Cheap — nothing is drawn — so it can follow every edit."""
    from app.render import theme as theming
    with db.session(ctx) as s:
        r = _get_report(s, report_id)
        try:
            if body.theme_override:
                theming.validate(body.theme_override)
            key, _, adjustments = design_for(settings_for(s, ctx), body.theme_override)
        except theming.ThemeError as e:
            raise HTTPException(400, str(e)) from e
        latest = s.scalars(select(ReportVersion).options(defer(ReportVersion.schema_json))
                           .where(ReportVersion.report_id == r.id).order_by(ReportVersion.version_no.desc())).first()
        page = built_design(latest) if latest is not None else None
        saved = design_for(settings_for(s, ctx), r.theme_override)[0]
        return {"design": key, "page_design": page, "applied": key == page, "saved": key == saved,
                "adjustments": adjustments}


@router.post("/{report_id}/versions/{version_id}/design/from-pdf")
def design_from_pdf(report_id: uuid.UUID, version_id: uuid.UUID, ctx: Context = Depends(require("theme.manage"))) -> dict:
    """A design read from this version's own PDF — its colours and fonts — without uploading
    anything. Nothing is applied (design/apply does that). Kept per PDF, so asking again is quick."""
    from app.render import analyze
    with db.session(ctx) as s:
        _get_report(s, report_id)
        sha = _get_version(s, report_id, version_id).source_sha256
    try:
        return pdf_design_proposal(ctx, sha)
    except analyze.FetchError as e:
        raise HTTPException(400, str(e)) from e


# ------------------------------------------------------------------ version detail


_SCHEMA_BITS = text("""
    SELECT
      (schema_json #>> '{metadata,source_pdf,page_count}')::int AS page_count,
      (
        SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'page', p->'page', 'width', p->'width', 'height', p->'height',
          'method', p->'method', 'method_reason', p->'method_reason'
        ) ORDER BY ord), '[]'::jsonb)
        FROM jsonb_array_elements(COALESCE(schema_json->'pages', '[]'::jsonb)) WITH ORDINALITY AS t(p, ord)
      ) AS pages,
      (
        SELECT COALESCE(jsonb_agg(jsonb_build_object(
          'id', sec->>'id', 'slug', sec->>'slug', 'type', sec->>'type',
          'heading_text', sec->>'heading_text',
          'page', COALESCE((sec->'source'->>'page')::int, (sec->'blocks'->0->'source'->>'page')::int)
        ) ORDER BY ord), '[]'::jsonb)
        FROM jsonb_array_elements(COALESCE(schema_json->'sections', '[]'::jsonb)) WITH ORDINALITY AS t(sec, ord)
      ) AS sections
    FROM report_versions
    WHERE id = :id
""")


def _as_list(value) -> list:
    if not value:
        return []
    if isinstance(value, str):
        return json.loads(value)
    return list(value)


def _schema_bits(s, version_id: uuid.UUID) -> tuple[int | None, list, list]:
    """Page and section summaries without loading figures or section bodies."""
    row = s.execute(_SCHEMA_BITS, {"id": version_id}).one()
    return row.page_count, _as_list(row.pages), _as_list(row.sections)


def _bundle_has_overview(ctx: Context, bundle_key: str | None) -> bool:
    """Whether this version's built bundle actually includes the extractive overview page.
    Read from the bundle's file list (not just the landing flag), so the dashboard only
    offers the overview link when the page is really there (e.g. not on an older build)."""
    if not bundle_key:
        return False
    try:
        files = json.loads(storage.get(ctx, bundle_key + "_files.json"))
        return any(f.endswith("overview/index.html") for f in files)
    except Exception:  # noqa: BLE001 - absence just hides the link
        return False


@router.get("/{report_id}/versions/{version_id}")
def get_version(report_id: uuid.UUID, version_id: uuid.UUID, ctx: Context = Depends(require("report.view"))) -> dict:
    from app import validation
    with db.session(ctx) as s:
        r = _get_report(s, report_id)
        v = _get_version(s, report_id, version_id)
        jobs = version_jobs(s, v.id)
        page_count, pages, sections = _schema_bits(s, v.id)
        out = version_json(v, live_id=r.live_version_id)
        out["jobs"] = [job_json(j, include_internal=False) for j in jobs]
        out["open_blocking"] = open_blocking(s, v.id)
        # The design the page is in against the one saved, and where each wizard step really is
        # (a design build never makes "Extract & verify" look unfinished).
        out["design"] = design_state(settings_for(s, ctx), r, v, jobs)
        out["steps"] = step_states(v, jobs, out["open_blocking"], out["design"])
        # Step 1's numbers, all worked out together from the items open now: one status per
        # figure, the items not about one figure, and each check card's open results.
        states = figure_states(s, v)
        if states is not None:
            by_check = states.pop("by_check")
            out["headline"] = states
            out["validation"] = {**out["validation"],
                                 "agents": validation.with_open_counts(out["validation"].get("agents"), by_check)}
        out["page_count"] = page_count
        out["build_mode"] = build_mode_of(s, v.id)
        out["landing"] = landing_of(s, v.id)
        out["edition"] = edition_of(s, v.id)
        if out.get("changes_pending"):
            # how long Apply changes takes (said on the button's bar, before the click)
            from app import estimates
            out["rebuild_estimate"] = estimates.estimate(s, page_count or 1, edition=out["edition"], what="rebuild")
        out["has_overview"] = _bundle_has_overview(ctx, v.bundle_key)
        # What the footer disclaimer stops (Approve & publish shows it before the click).
        out["disclaimer_problem"] = disclaimer_problem(v, settings_for(s, ctx)) if v.published_at is None else None
        if v.status != "processing" and v.published_at is None:      # for "Rebuild with…"; not on every poll
            methods = {p.get("method") for p in pages or []} - {None}
            checks = validation.checks_for("text_layer" in methods, "ocr" in methods) if methods else None
            out["build_options"] = _build_options(ctx, page_count or 0, checks)
        out["pages"] = pages
        out["sections"] = sections
    out["queue"] = _queue_for(jobs) if v.status == "processing" else None
    # How long this version has actually been processing (server clock, so the browser's
    # clock never matters), for the progress screen's time-remaining estimate.
    out["elapsed_seconds"] = _processing_elapsed(jobs) if v.status == "processing" else None
    return out


_RUN_STAGES = ("pipeline.extract", "pipeline.render", "pipeline.validate")


def _processing_elapsed(version_jobs: list[Job]) -> int | None:
    """Seconds since the CURRENT run's first step began (None until one has started — while
    it only sits queued, there is no processing time to estimate from). A run is the chain
    of stages each queued as the previous one finished; a reviewer's decision or a new design
    starts a new chain, so a re-check isn't timed from the original upload hours earlier."""
    chain = [j for j in version_jobs if j.kind in _RUN_STAGES]
    chain.sort(key=lambda j: j.created_at)
    start = len(chain) - 1
    while start > 0:
        prev, cur = chain[start - 1], chain[start]
        ended = prev.finished_at
        if ended is None or abs((cur.created_at - ended).total_seconds()) > 15:
            break
        start -= 1
    starts = [j.started_at for j in chain[max(0, start):] if j.started_at]
    if not starts:
        return None
    return max(0, int((datetime.now(timezone.utc) - min(starts)).total_seconds()))


def _queue_for(version_jobs: list[Job]) -> dict | None:
    """Whether this version's next step is waiting for a worker, and whether any worker is
    running at all, so the progress screen never says "Reading the PDF" while nothing is."""
    from app import jobs as jobq

    waiting = next((j for j in reversed(version_jobs) if j.status == "queued"), None)
    if waiting is None:
        return None
    try:
        health = jobq.queue_health(waiting_since=waiting.run_after)
    except Exception:  # noqa: BLE001 - progress info is best-effort
        return None
    return {"waiting": True, "waiting_seconds": health["waiting_seconds"],
            "workers_alive": health["workers_alive"], "stalled": health["stalled"]}


@router.get("/{report_id}/versions/{version_id}/schema")
def get_schema(report_id: uuid.UUID, version_id: uuid.UUID, download: bool = False,
               ctx: Context = Depends(require("report.view"))) -> Response:
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        if not v.schema_json:
            raise HTTPException(409, "The schema isn't ready yet.")
        body = json.dumps(v.schema_json, ensure_ascii=False, indent=2 if download else None)
        headers = {"Content-Disposition": f'attachment; filename="report-v{v.version_no}.schema.json"'} if download else {}
        return Response(body, media_type="application/json", headers=headers)


@router.get("/{report_id}/versions/{version_id}/page-map")
def get_page_map(report_id: uuid.UUID, version_id: uuid.UUID, ctx: Context = Depends(require("report.view"))) -> dict:
    """Where each PDF page is on the web page, as the page build recorded it (see
    app.render.site.page_map). ``pages`` is empty for a page built before this was recorded."""
    from app.pipeline import stored_page_map
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        bundle_key = v.bundle_key
    return {"pages": stored_page_map(ctx, bundle_key) or []}


@router.get("/{report_id}/versions/{version_id}/source.pdf")
def get_source(report_id: uuid.UUID, version_id: uuid.UUID, ctx: Context = Depends(require("report.view"))) -> Response:
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        sha = v.source_sha256
        src = s.get(SourceFile, v.source_file_id) if v.source_file_id else None
    return _pdf_response(ctx, sha, src.original_filename if src else "report.pdf")


def _pdf_response(ctx: Context, sha: str, filename: str) -> Response:
    """The original PDF: a redirect to a short-lived storage link when the store can sign
    one (a large PDF through the API would hit the host's response-size limit), else the
    bytes themselves."""
    from fastapi.responses import RedirectResponse
    key = trial.download_key(ctx, sha)     # a trial build hands out its locked copy
    url = storage.direct_download_url(ctx, key, filename=filename or "report.pdf")
    if url:
        return RedirectResponse(url, status_code=302, headers={"Cache-Control": "private, no-store"})
    try:
        data = storage.get(ctx, key)
    except storage.StorageError as e:
        raise HTTPException(404, "The original PDF isn't available.") from e
    safe = re.sub(r'[^A-Za-z0-9 ._()-]+', "_", filename or "report.pdf")[:150]
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{safe}"', "Cache-Control": "private, max-age=300"})


_PNG_CACHE: OrderedDict[tuple[str, int, float], bytes] = OrderedDict()
_PNG_CACHE_MAX = 96


def _cached_png(ctx, sha: str, page: int, zoom: float) -> bytes:
    key = (sha, page, round(float(zoom), 2))
    hit = _PNG_CACHE.get(key)
    if hit is not None:
        _PNG_CACHE.move_to_end(key)
        return hit
    png = render_page_png(storage.get(ctx, source_key(sha)), page, key[2])
    _PNG_CACHE[key] = png
    while len(_PNG_CACHE) > _PNG_CACHE_MAX:
        _PNG_CACHE.popitem(last=False)
    return png


@router.get("/{report_id}/versions/{version_id}/thumb.webp")
def thumb(report_id: uuid.UUID, version_id: uuid.UUID, ctx: Context = Depends(require("report.view"))) -> Response:
    """The report's small cover for lists. Never renders from the PDF here (that meant
    downloading the whole file per card): stored thumbnail, else the stored first page,
    else 404 and the list shows a placeholder."""
    from app.reports import pdf_page_key, thumb_key
    with db.session(ctx) as s:
        sha = s.scalar(select(ReportVersion.source_sha256).where(ReportVersion.id == version_id,
                                                                 ReportVersion.report_id == report_id))
    if not sha:
        raise HTTPException(404, "Not found.")
    for key in (thumb_key(sha), pdf_page_key(sha, 1)):
        try:
            data = storage.get(ctx, key)
        except Exception:  # noqa: BLE001 - not stored (or storage unavailable)
            continue
        # Keyed by the PDF's hash: the image for a version never changes.
        return Response(data, media_type="image/webp", headers={"Cache-Control": "private, max-age=31536000, immutable"})
    raise HTTPException(404, "No thumbnail yet.")


@router.get("/{report_id}/versions/{version_id}/pages/{page}.png")
def page_image(report_id: uuid.UUID, version_id: uuid.UUID, page: int, zoom: float = Query(1.5, ge=0.5, le=3),
               ctx: Context = Depends(require("report.view"))) -> Response:
    with db.session(ctx) as s:
        row = s.execute(
            select(ReportVersion.source_sha256, SourceFile.page_count)
            .join(SourceFile, SourceFile.id == ReportVersion.source_file_id)
            .where(ReportVersion.id == version_id, ReportVersion.report_id == report_id)
        ).one_or_none()
    if row is None:
        raise HTTPException(404, "Version not found.")
    sha, count = row
    if not 1 <= page <= count:
        raise HTTPException(404, "No such page.")
    # Normally the page was drawn once when the web page was built: serve that (fast, and
    # light on serverless hosts). Older versions fall back to drawing it now.
    from app.reports import pdf_page_key
    try:
        data = storage.get(ctx, pdf_page_key(sha, page))
        return Response(data, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})
    except Exception:  # noqa: BLE001 - not stored yet
        pass
    return Response(_cached_png(ctx, sha, page, zoom), media_type="image/png",
                    headers={"Cache-Control": "private, max-age=86400"})


# ------------------------------------------------------------------ AI double-check


def _ai_state(s, v: ReportVersion) -> tuple[list[str], dict | None]:
    from app import ai_check
    run = latest_run_no(s, v.id)
    issues = s.scalars(select(ValidationIssue).where(ValidationIssue.version_id == v.id,
                                                      ValidationIssue.run_no == run)).all()
    fids = ai_check.eligible(issues, v.schema_json or {"figures": {}})
    last = s.scalars(select(Job).where(Job.version_id == v.id, Job.kind == "pipeline.ai_check")
                     .order_by(Job.created_at.desc())).first()
    last_json = {"status": last.status, "result": last.result, "error": last.error_plain,
                 "at": _iso(last.finished_at or last.created_at)} if last else None
    return fids, last_json


@router.get("/{report_id}/versions/{version_id}/ai-check")
def ai_check_estimate(report_id: uuid.UUID, version_id: uuid.UUID, ctx: Context = Depends(require("report.view"))) -> dict:
    """What an AI double-check would cost for this report, before anything runs."""
    from app import ai_check
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        fids, last = _ai_state(s, v)
    from app import ai_usage
    return {"available": bool(get_settings().gemini_api_key), "estimate": ai_check.estimate(len(fids)), "last": last,
            "auto_cap_credits": get_settings().ai_auto_check_max_credits if get_settings().gemini_api_key else 0,
            "allowance": ai_usage.allowance(ctx)}


class AiCheckIn(BaseModel):
    credits_shown: int = Field(ge=0)


@router.post("/{report_id}/versions/{version_id}/ai-check", status_code=202)
def ai_check_start(report_id: uuid.UUID, version_id: uuid.UUID, body: AiCheckIn,
                   ctx: Context = Depends(require("report.edit_figure"))) -> dict:
    """Start the AI double-check the user just saw the estimate for. Refused if the
    estimate has changed since (so nobody is charged for something they didn't see)."""
    from app import ai_check, ai_usage, jobs
    if not get_settings().gemini_api_key:
        raise HTTPException(400, "AI double-check isn't set up on this platform.")
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        if v.published_at is not None or v.status == "processing":
            raise HTTPException(409, "Wait until the checks have finished, then try again.")
        fids, _ = _ai_state(s, v)
        est = ai_check.estimate(len(fids))
        if not fids:
            raise HTTPException(409, "There are no flagged figures for the AI to check.")
        if est["credits"] != body.credits_shown:
            from app.plans import pages_text
            raise HTTPException(409, f"The estimate has changed to {pages_text(est['credits'])} of your allowance. "
                                     "Review it and confirm again.")
        try:
            ai_usage.check(ctx, est["credits"])
        except ai_usage.LimitReached as e:
            raise HTTPException(409, e.message) from e
        # One attempt only: a retry would pay for every request again.
        job = jobs.enqueue(s, ctx, "pipeline.ai_check", {"version_id": str(v.id)},
                           idempotency_key=f"ai_check:{v.id}:{v.schema_sha256}", max_attempts=1)
        job.version_id = v.id     # the report itself stays as it is; the AI run has its own status
        audit.record(s, ctx, "report.ai_check_requested", target_type="report_version", target_id=v.id, after=est)
        return {"estimate": est, "job_id": str(job.id)}


@router.post("/{report_id}/versions/{version_id}/apply-changes", status_code=202)
def apply_version_changes(report_id: uuid.UUID, version_id: uuid.UUID,
                          ctx: Context = Depends(require("report.edit_figure"))) -> dict:
    """Build the page once with every waiting review decision (edited values, Not a figure)."""
    from app import estimates
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        page_count, _, _ = _schema_bits(s, v.id)
        try:
            job = apply_changes(s, ctx, v)
        except ReportError as e:
            raise _err(e) from e
        out = version_json(v)
        out["job_id"] = str(job.id) if job else None
        out["estimate"] = estimates.estimate(s, page_count or 1, edition=edition_of(s, v.id), what="rebuild")
        return out


@router.post("/{report_id}/versions/{version_id}/rerun")
def rerun(report_id: uuid.UUID, version_id: uuid.UUID, ctx: Context = Depends(require("report.upload"))) -> dict:
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        if v.published_at is not None:
            raise HTTPException(409, "Published versions can't be re-processed. Create a new draft.")
        # Full re-run from the PDF. Human reviews on the old schema don't carry over, so
        # only offer it before anyone has reviewed figures on this version.
        from app.models import FigureReview
        if s.scalar(select(func.count()).select_from(FigureReview).where(FigureReview.version_id == v.id)):
            enqueue_stage(s, ctx, v, "render", force=True)
        else:
            enqueue_stage(s, ctx, v, "extract", force=True)
        audit.record(s, ctx, "pipeline.rerun_requested", target_type="report_version", target_id=v.id)
        return version_json(v)


class BuildModeIn(BaseModel):
    build_mode: str = Field(pattern="^(layout|full)$")
    landing: bool | None = None
    # None: keep the version's edition (app.editions)
    edition: str | None = Field(default=None, pattern="^(web|exact)$")
    credits_shown: int | None = Field(default=None, ge=0)


@router.post("/{report_id}/versions/{version_id}/build-mode")
def change_build_mode(report_id: uuid.UUID, version_id: uuid.UUID, body: BuildModeIn,
                      ctx: Context = Depends(require("report.upload"))) -> dict:
    """Rebuild an unpublished version's page with another build option. Reviews are kept:
    only the page is built again (and re-checked). A layout the AI already made for this
    PDF is reused for free."""
    from sqlalchemy import text as sql_text
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        if v.published_at is not None:
            raise HTTPException(409, "A published version never changes. Use Edit a copy, then rebuild the copy.")
        if v.status == "processing":
            raise HTTPException(409, "This version is still being processed. Try again when it has finished.")
        page_count, _, _ = _schema_bits(s, v.id)
        _check_build_estimate(body.build_mode, page_count or 0, body.credits_shown)
        _check_long_ai(s, ctx, body.build_mode, page_count or 0)
        from app import build_modes
        before = build_mode_of(s, v.id)
        before_landing = landing_of(s, v.id)
        before_edition = edition_of(s, v.id)
        landing = before_landing if body.landing is None else (body.landing and build_modes.landing_available(page_count))
        edition = body.edition or before_edition
        s.execute(sql_text("UPDATE report_versions SET build_mode = :m, landing = :l WHERE id = :id"),
                  {"m": body.build_mode, "l": landing, "id": v.id})
        if edition != before_edition:
            s.execute(sql_text("UPDATE report_versions SET edition = :e WHERE id = :id"), {"e": edition, "id": v.id})
        enqueue_stage(s, ctx, v, "render", force=True)
        audit.record(s, ctx, "report.build_mode_changed", target_type="report_version", target_id=v.id,
                     before={"build_mode": before, "landing": before_landing, "edition": before_edition},
                     after={"build_mode": body.build_mode, "landing": landing, "edition": edition,
                            "credits_shown": body.credits_shown})
        out = version_json(v)
        out["build_mode"] = body.build_mode
        out["landing"] = landing
        out["edition"] = edition
        return out


# ------------------------------------------------------------------ validation issues


def issue_json(i: ValidationIssue, figures: dict, no: int | None = None) -> dict:
    """`no`: the item's number in its version (reports.item_numbers), the dashboard's ?item=."""
    f = figures.get(i.fid) if i.fid else None
    return {"id": str(i.id), "no": no, "check": i.check_name, "severity": i.severity, "fid": i.fid, "page": i.page,
            "section_id": i.section_id, "bbox": i.bbox, "message": i.message, "expected": i.expected,
            "actual": i.actual, "status": i.status, "resolution": i.resolution,
            "resolved_at": _iso(i.resolved_at),
            "figure": {k: f.get(k) for k in ("raw", "value", "kind", "row_label", "col_label", "unit", "method",
                                              "confidence", "status", "edited", "review")} if f else None}


@router.get("/{report_id}/versions/{version_id}/issues")
def list_issues(report_id: uuid.UUID, version_id: uuid.UUID, page: int | None = None, section_id: str | None = None,
                severity: str | None = None, status: str | None = None, check: str | None = None,
                ctx: Context = Depends(require("report.view"))) -> dict:
    """The latest run's items under these filters, with the filters' options (each value that
    has at least one item under the other filters, and how many) and the totals, all from the
    one set of rows loaded here, so the list and its filters can't disagree."""
    from app import issue_filters
    from app.validation import AGENTS, fids_in_document
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        run = latest_run_no(s, v.id)
        q = select(ValidationIssue).where(ValidationIssue.version_id == v.id, ValidationIssue.run_no == run)
        issues = s.scalars(q.order_by(ValidationIssue.severity, ValidationIssue.page, ValidationIssue.check_name)).all()
        schema = v.schema_json or {}
        figures = schema.get("figures", {})
        numbers = item_numbers(s, list(issues))
        out = issue_filters.build(
            [issue_json(i, figures, numbers.get(i.id)) for i in issues],
            {"severity": severity, "status": status, "check": check, "page": str(page) if page is not None else None,
             "section": section_id},
            figure_ids=fids_in_document(schema), sections=schema.get("sections", []), pages=schema.get("pages", []),
            check_labels={key: name for key, name, _ in AGENTS})
        return {"run": run, "summary": public_summary(v.validation_summary), "validated_current": version_json(v)["validated_current"],
                "status": v.status, "issues": out["items"], "options": out["options"], "totals": out["totals"]}


class ResolveIn(BaseModel):
    action: str = Field(pattern="^(confirm|edit|not_a_figure)$")
    value: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=2000)


_WEB_TEXTS: OrderedDict[str, dict[str, str]] = OrderedDict()     # bundle key -> {file: its text}, a few kept


def _web_texts(ctx: Context, bundle: str) -> dict[str, str]:
    """Each built web page's text as a reader gets it (app.v2.build.site_text), per bundle."""
    if bundle in _WEB_TEXTS:
        _WEB_TEXTS.move_to_end(bundle)
        return _WEB_TEXTS[bundle]
    from app.v2.build import site_text
    names = [n for n in json.loads(storage.get(ctx, bundle + "_files.json")) if n.endswith(".html")]
    got = storage.get_many(ctx, [bundle + n for n in names])
    texts = {}
    for n in names:
        raw = got.get(bundle + n) or b""
        # (the exact edition's page marker is kept apart: it says which web page shows a PDF page)
        marks = " ".join(re.findall(r'<figure class="exact-page" id="(p\d+)"', raw.decode("utf-8", "replace")))
        texts[n] = marks + "\n" + site_text({n: raw})
    _WEB_TEXTS[bundle] = texts
    while len(_WEB_TEXTS) > 4:
        _WEB_TEXTS.popitem(last=False)
    return texts


@router.get("/{report_id}/versions/{version_id}/issues/{issue_id}/evidence")
def issue_evidence(report_id: uuid.UUID, version_id: uuid.UUID, issue_id: uuid.UUID,
                   ctx: Context = Depends(require("report.view"))) -> dict:
    """What a text check's item is about, to show beside its picture: the words it names, where the
    PDF page prints them (to outline), the sentence they are in, and what the web page says there."""
    from app import text_evidence
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        i = s.get(ValidationIssue, issue_id)
        if i is None or i.version_id != v.id:
            raise HTTPException(404, "Issue not found.")
        page, message, near, bundle, sha = i.page, i.message, i.bbox, v.bundle_key, v.source_sha256
    if i.check_name != "completeness" or not page or not text_evidence.quoted(message):
        return {"words": [], "missing": False, "pdf": None, "web": None}
    pdf = storage.get(ctx, source_key(sha))
    web = None
    if bundle:
        try:
            texts = _web_texts(ctx, bundle)
            mine = [t for t in texts.values() if f"p{page} " in t.split("\n", 1)[0] + " "]
            web = "\n".join(t.split("\n", 1)[1] for t in (mine or list(texts.values())))
        except Exception:  # noqa: BLE001 - the PDF side is still shown
            log.exception("web text not read for version %s", version_id)
    return text_evidence.evidence(pdf, page, message, web, near)


@router.post("/{report_id}/versions/{version_id}/issues/{issue_id}/resolve")
def resolve_issue(report_id: uuid.UUID, version_id: uuid.UUID, issue_id: uuid.UUID, body: ResolveIn,
                  ctx: Context = Depends(require("report.edit_figure"))) -> dict:
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        i = s.get(ValidationIssue, issue_id)
        if i is None or i.version_id != v.id:
            raise HTTPException(404, "Issue not found.")
        if i.status != "open":
            raise HTTPException(409, "This issue is already resolved.")
        if i.check_name in ("rendered_page", "schema"):
            raise HTTPException(409, "This is a platform problem, not a figure to review. Our team has been alerted; "
                                     "re-run processing or contact support.")
        try:
            if i.fid:
                apply_figure_action(s, ctx, v, i.fid, body.action, body.value, body.note)
            elif body.action == "confirm":
                acknowledge_issue(s, ctx, v, i, body.note)
            else:
                raise HTTPException(400, "Only 'Confirm correct' applies to this issue.")
        except ReportError as e:
            raise _err(e) from e
        i.status, i.resolution, i.resolved_by = "resolved", body.action, ctx.user_id
        i.resolved_at = func.now()
        if i.fid and i.check_name != "reviewer_flag":
            # The same figure flagged by other checks in this run is the same decision (the
            # re-check would resolve them from the review anyway): don't leave them open meanwhile.
            for other in s.scalars(select(ValidationIssue).where(
                    ValidationIssue.version_id == v.id, ValidationIssue.run_no == i.run_no,
                    ValidationIssue.fid == i.fid, ValidationIssue.status == "open",
                    ValidationIssue.id != i.id,
                    ValidationIssue.check_name.not_in(("rendered_page", "schema", "reviewer_flag")))):
                other.status, other.resolution, other.resolved_by = "resolved", body.action, ctx.user_id
                other.resolved_at = func.now()
        if i.check_name == "reviewer_flag":
            # flags are carried across runs; mark every copy resolved
            for other in s.scalars(select(ValidationIssue).where(ValidationIssue.version_id == v.id,
                                                                  ValidationIssue.check_name == "reviewer_flag",
                                                                  ValidationIssue.fid == i.fid,
                                                                  ValidationIssue.status == "open")):
                other.status, other.resolution, other.resolved_by = "resolved", body.action, ctx.user_id
        return {"status": "resolved", "revalidating": True, "version": version_json(v)}


class BulkResolveIn(BaseModel):
    issue_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    action: str = Field(pattern="^(confirm|not_a_figure)$")
    note: str | None = Field(default=None, max_length=2000)


# Never decided in bulk: platform faults can't be waived at all, and a colleague's flag
# deserves its own answer.
NOT_BULK = ("rendered_page", "schema", "reviewer_flag")


@router.post("/{report_id}/versions/{version_id}/issues/resolve-bulk")
def resolve_issues_bulk(report_id: uuid.UUID, version_id: uuid.UUID, body: BulkResolveIn,
                        ctx: Context = Depends(require("report.edit_figure"))) -> dict:
    """Confirm (or mark as not a figure) several reviewed items in one go — e.g. every
    flagged value on a page after checking them side by side. One rebuild and re-check."""
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        wanted = set(body.issue_ids)
        issues = [i for i in s.scalars(select(ValidationIssue).where(ValidationIssue.version_id == v.id,
                                                                      ValidationIssue.id.in_(wanted)))]
        if len(issues) != len(wanted):
            raise HTTPException(404, "Some of these issues aren't part of this version.")
        if any(i.status != "open" for i in issues):
            raise HTTPException(409, "Some of these issues are already resolved. Refresh and try again.")
        if any(i.check_name in NOT_BULK for i in issues):
            raise HTTPException(409, "Page-build problems and colleagues' flags can't be resolved in bulk.")
        try:
            n = apply_bulk_review(s, ctx, v, issues, body.action, body.note)
        except ReportError as e:
            raise _err(e) from e
        for i in issues:
            i.status, i.resolution, i.resolved_by = "resolved", body.action, ctx.user_id
            i.resolved_at = func.now()
        # As for one item: other checks' items on the same figures are the same decision, so
        # they don't stay open (and counted) until the re-check resolves them.
        fids = {i.fid for i in issues if i.fid}
        runs = {i.run_no for i in issues}
        if fids:
            for other in s.scalars(select(ValidationIssue).where(
                    ValidationIssue.version_id == v.id, ValidationIssue.run_no.in_(runs),
                    ValidationIssue.fid.in_(fids), ValidationIssue.status == "open",
                    ValidationIssue.id.not_in(wanted), ValidationIssue.check_name.not_in(NOT_BULK))):
                other.status, other.resolution, other.resolved_by = "resolved", body.action, ctx.user_id
                other.resolved_at = func.now()
        return {"resolved": n, "revalidating": True, "version": version_json(v)}


class ReviewItemIn(BaseModel):
    issue_id: uuid.UUID
    action: str = Field(pattern="^(confirm|edit|not_a_figure)$")
    value: str | None = Field(default=None, max_length=100)


class ReviewBatchIn(BaseModel):
    items: list[ReviewItemIn] = Field(min_length=1, max_length=500)
    note: str | None = Field(default=None, max_length=2000)


@router.post("/{report_id}/versions/{version_id}/issues/review")
def review_issues(report_id: uuid.UUID, version_id: uuid.UUID, body: ReviewBatchIn,
                  ctx: Context = Depends(require("report.edit_figure"))) -> dict:
    """Step 1's whole review in one click: every item on the list confirmed, corrected or
    marked as not a figure, saved together (all or nothing). Confirmations need no rebuild;
    if anything changes the page, it is rebuilt and re-checked once, straight away."""
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        wanted = {d.issue_id: d for d in body.items}
        if len(wanted) != len(body.items):
            raise HTTPException(400, "Each item can be decided only once.")
        issues = list(s.scalars(select(ValidationIssue).where(ValidationIssue.version_id == v.id,
                                                              ValidationIssue.id.in_(wanted))))
        if len(issues) != len(wanted):
            raise HTTPException(404, "Some of these items aren't part of this version. Refresh and try again.")
        if any(i.status != "open" for i in issues):
            raise HTTPException(409, "Some of these items were already decided. Refresh and try again.")
        # (a colleague's flag is answered here too, each on its own card; a page-build fault can't
        # be waived by anyone)
        if any(i.check_name in ("rendered_page", "schema") for i in issues):
            raise HTTPException(409, "A page-build problem can't be approved. Re-read the PDF to fix it.")
        # the same figure flagged by several checks is one decision: its first item's answer
        order = {d.issue_id: n for n, d in enumerate(body.items)}
        issues.sort(key=lambda i: order[i.id])
        try:
            rebuild = apply_review_batch(s, ctx, v, [(i, wanted[i.id].action, wanted[i.id].value) for i in issues],
                                         body.note)
            for i in issues:
                i.status, i.resolution, i.resolved_by = "resolved", wanted[i.id].action, ctx.user_id
                i.resolved_at = func.now()
            fids = {i.fid for i in issues if i.fid}
            if fids:
                action_of = {}
                for i in issues:
                    if i.fid:
                        action_of.setdefault(i.fid, wanted[i.id].action)
                for other in s.scalars(select(ValidationIssue).where(
                        ValidationIssue.version_id == v.id, ValidationIssue.run_no.in_({i.run_no for i in issues}),
                        ValidationIssue.fid.in_(fids), ValidationIssue.status == "open",
                        ValidationIssue.id.not_in(set(wanted)), ValidationIssue.check_name.not_in(NOT_BULK))):
                    other.status, other.resolution, other.resolved_by = "resolved", action_of[other.fid], ctx.user_id
                    other.resolved_at = func.now()
            flagged = {i.fid for i in issues if i.check_name == "reviewer_flag"}
            if flagged:
                # flags are carried across runs: every copy is answered
                for other in s.scalars(select(ValidationIssue).where(
                        ValidationIssue.version_id == v.id, ValidationIssue.check_name == "reviewer_flag",
                        ValidationIssue.status == "open", ValidationIssue.id.not_in(set(wanted)))):
                    if other.fid in flagged:
                        other.status, other.resolution, other.resolved_by = "resolved", "confirm", ctx.user_id
                        other.resolved_at = func.now()
            job = apply_changes(s, ctx, v) if rebuild else None
        except ReportError as e:
            raise _err(e) from e
        return {"decided": len(issues), "rebuilding": job is not None, "version": version_json(v)}


class FigureActionIn(BaseModel):
    action: str = Field(pattern="^(confirm|edit|not_a_figure)$")
    value: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=2000)


@router.post("/{report_id}/versions/{version_id}/figures/{fid}")
def figure_action(report_id: uuid.UUID, version_id: uuid.UUID, fid: str, body: FigureActionIn,
                  ctx: Context = Depends(require("report.edit_figure"))) -> dict:
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        try:
            f = apply_figure_action(s, ctx, v, fid, body.action, body.value, body.note)
        except ReportError as e:
            raise _err(e) from e
        return {"figure": f, "version": version_json(v)}


class FlagIn(BaseModel):
    fid: str | None = None
    section_id: str | None = None
    note: str = Field(min_length=3, max_length=2000)


@router.post("/{report_id}/versions/{version_id}/flags", status_code=201)
def flag(report_id: uuid.UUID, version_id: uuid.UUID, body: FlagIn,
         ctx: Context = Depends(require("report.flag_issue"))) -> dict:
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        try:
            i = flag_figure(s, ctx, v, body.fid, body.section_id, body.note)
        except ReportError as e:
            raise _err(e) from e
        return issue_json(i, (v.schema_json or {}).get("figures", {}), item_numbers(s, [i]).get(i.id))


@router.get("/{report_id}/versions/{version_id}/reviews")
def reviews(report_id: uuid.UUID, version_id: uuid.UUID, ctx: Context = Depends(require("report.view"))) -> dict:
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        rows = s.execute(select(FigureReview, User.email).join(User, User.id == FigureReview.user_id)
                         .where(FigureReview.version_id == v.id).order_by(FigureReview.at.desc())).all()
        return {"reviews": [{"id": str(r.id), "fid": r.fid, "action": r.action, "old": r.old_value, "new": r.new_value,
                             "note": r.note, "by": email, "at": _iso(r.at)} for r, email in rows]}


# ------------------------------------------------------------------ comments


class CommentIn(BaseModel):
    section_id: str = Field(min_length=1, max_length=20)
    body: str = Field(min_length=1, max_length=5000)


@router.get("/{report_id}/versions/{version_id}/comments")
def list_comments(report_id: uuid.UUID, version_id: uuid.UUID, ctx: Context = Depends(require("report.view"))) -> dict:
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        rows = s.execute(select(Comment, User.email).join(User, User.id == Comment.user_id)
                         .where(Comment.version_id == v.id).order_by(Comment.created_at)).all()
        return {"comments": [{"id": str(c.id), "section_id": c.section_id, "body": c.body, "by": email,
                              "at": _iso(c.created_at), "resolved": c.resolved_at is not None} for c, email in rows]}


@router.post("/{report_id}/versions/{version_id}/comments", status_code=201)
def add_comment(report_id: uuid.UUID, version_id: uuid.UUID, body: CommentIn,
                ctx: Context = Depends(require("report.comment"))) -> dict:
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        if not any(sec["id"] == body.section_id for sec in (v.schema_json or {}).get("sections", [])):
            raise HTTPException(400, "Unknown section.")
        c = Comment(tenant_id=ctx.tenant_id, version_id=v.id, section_id=body.section_id, user_id=ctx.user_id,
                    body=body.body.strip())
        s.add(c)
        s.flush()
        audit.record(s, ctx, "comment.added", target_type="comment", target_id=c.id,
                     after={"section_id": body.section_id, "version": v.version_no})
        return {"id": str(c.id)}


@router.post("/{report_id}/versions/{version_id}/comments/{comment_id}/resolve")
def resolve_comment(report_id: uuid.UUID, version_id: uuid.UUID, comment_id: uuid.UUID,
                    ctx: Context = Depends(require("report.comment"))) -> dict:
    with db.session(ctx) as s:
        _get_version(s, report_id, version_id)
        c = s.get(Comment, comment_id)
        if c is None or c.version_id != version_id:
            raise HTTPException(404, "Comment not found.")
        c.resolved_at, c.resolved_by = func.now(), ctx.user_id
        return {"status": "resolved"}


# ------------------------------------------------------------------ preview


PREVIEW_SYNC = """<script>(function(){var s=[].slice.call(document.querySelectorAll('[data-section]'));
var P=[].slice.call(document.querySelectorAll('.leaf[id^="p"]'));
function num(e){return +e.id.slice(1)}
function cur(L){var b=null;L.forEach(function(e){if(e.getBoundingClientRect().top<120)b=e});return b||L[0]}
var last=null;function tick(){var L=s.length?s:P,e=cur(L);if(!e||e===last)return;last=e;
parent.postMessage(s.length?{ppdf:'section',id:e.getAttribute('data-section')}:{ppdf:'page',page:num(e)},'*')}
addEventListener('scroll',tick,{passive:true});
addEventListener('load',function(){if(P.length&&!s.length){var menu=[].slice.call(document.querySelectorAll('.edition-rail a')).map(function(a){return{label:a.textContent.trim(),page:+a.getAttribute('href').slice(2)}});
parent.postMessage({ppdf:'edition',menu:menu,parts:P.map(num)},'*')}tick()});
addEventListener('message',function(m){var d=m.data||{};if(d.ppdf==='goto'){var e=document.querySelector('[data-section="'+d.id+'"]');if(e)e.scrollIntoView()}
if(d.ppdf==='gotoPage'){var t=P.filter(function(e){return num(e)>=d.page})[0]||P[P.length-1];if(t)t.scrollIntoView()}});
document.addEventListener('click',function(ev){var a=ev.target.closest('[data-fig]');if(a)parent.postMessage({ppdf:'figure',id:a.getAttribute('data-fig')},'*')});
})();</script>"""


@router.get("/{report_id}/versions/{version_id}/preview")
def preview_root(report_id: uuid.UUID, version_id: uuid.UUID, ctx: Context = Depends(require("report.view"))) -> Response:
    """The preview's landing page without a trailing slash: some hosts' /api forwarding
    drops paths that end in "/", so the dashboard links here."""
    return preview(report_id, version_id, "", ctx)


@router.get("/{report_id}/versions/{version_id}/preview/{path:path}")
def preview(report_id: uuid.UUID, version_id: uuid.UUID, path: str, ctx: Context = Depends(require("report.view"))) -> Response:
    """Serves the stored bundle exactly as it will publish; only the origin is set to
    this preview URL and a small scroll-sync script is added (dashboard only). The site's own
    navigation works as for visitors: latest/ is this report, archive/ the site's archive as it
    will read once this report is published."""
    root = f"/api/tenants/{ctx.tenant_id}/reports/{report_id}/versions/{version_id}/preview"
    rel = path.strip("/")
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        if not v.bundle_key:
            raise HTTPException(409, "The page hasn't been generated yet.")
        bundle, sha = v.bundle_key, v.source_sha256
        src = s.get(SourceFile, v.source_file_id) if v.source_file_id else None
        pdf_name = src.original_filename if src else "report.pdf"
        files = json.loads(storage.get(ctx, bundle + "_files.json"))
        base = min((f for f in files if f.endswith("/index.html")), key=len, default=files[0])   # the landing page
        archive_page = None
        if rel.split("/")[0] == "archive":
            # The site's archive as it will read once this report is published, in this version's
            # design ("Latest results" is this report: its landing page, below).
            report = s.get(Report, report_id)
            snap = v.theme_snapshot or {}
            theme = snap.get("theme") or effective_theme(settings_for(s, ctx), report)[0]
            archive_page = preview_archive_page(preview_archive(site_nav(s, ctx, report, v), root + "/"), theme=theme,
                                                disclaimer=snap.get("disclaimer"), logo_src=logo_src(theme),
                                                back_href=root + "/")
    if rel.endswith("source.pdf"):
        return _pdf_response(ctx, sha, pdf_name)
    candidates = [rel, rel + "/index.html"] if rel else [base]
    if rel.startswith("latest") or rel == "":
        candidates = [base]
    name = "archive/index.html" if archive_page else next((c for c in candidates if c in files), None)
    if name is None:
        return Response("<!doctype html><title>Not in this report</title><p>That page isn't part of this report "
                        "preview.</p>", status_code=404, media_type="text/html")
    data = (archive_page.encode() if archive_page else storage.get(ctx, bundle + name)).replace(
        ORIGIN_PLACEHOLDER.encode(), root.encode())
    if name.endswith(".html"):
        html = data.decode()
        html = html.replace("<head>", '<head><meta name="robots" content="noindex">', 1)
        html = html.replace("</body>", PREVIEW_SYNC + "</body>", 1)
        # The PDF opens in its own tab: inside the preview frame it would replace the page.
        html = re.sub(r'(<a\b[^>]*href="[^"]*source\.pdf")', r'\1 target="_blank" rel="noopener"', html)
        return Response(html, media_type="text/html", headers={"X-Robots-Tag": "noindex",
                                                                "Content-Security-Policy": "frame-ancestors 'self'",
                                                                "X-Frame-Options": "SAMEORIGIN"})
    from app.render.site import content_type
    return Response(data, media_type=content_type(name))


# ------------------------------------------------------------------ publish / rollback / drafts


class PublishIn(BaseModel):
    confirm_reviewed: bool = False


@router.post("/{report_id}/versions/{version_id}/publish")
def publish_version(report_id: uuid.UUID, version_id: uuid.UUID, body: PublishIn,
                    ctx: Context = Depends(require("report.publish"))) -> dict:
    with db.session(ctx) as s:
        r = _get_report(s, report_id)
        v = _get_version(s, report_id, version_id)
        try:
            publish(s, ctx, v, confirm_reviewed=body.confirm_reviewed)
        except ReportError as e:
            raise _err(e) from e
        return version_json(v, live_id=r.live_version_id)


class RollbackIn(BaseModel):
    version_id: uuid.UUID


@router.post("/{report_id}/rollback")
def rollback_report(report_id: uuid.UUID, body: RollbackIn, ctx: Context = Depends(require("report.publish"))) -> dict:
    with db.session(ctx) as s:
        r = _get_report(s, report_id)
        v = _get_version(s, report_id, body.version_id)
        try:
            rollback(s, ctx, r, v)
        except ReportError as e:
            raise _err(e) from e
        return {"live_version_id": str(r.live_version_id)}


@router.post("/{report_id}/versions/{version_id}/draft", status_code=201)
def new_draft(report_id: uuid.UUID, version_id: uuid.UUID, ctx: Context = Depends(require("report.upload"))) -> dict:
    with db.session(ctx) as s:
        v = _get_version(s, report_id, version_id)
        try:
            nv = new_draft_from(s, ctx, v)
        except ReportError as e:
            raise _err(e) from e
        return version_json(nv)

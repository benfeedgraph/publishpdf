"""Report lifecycle: upload -> versions -> review actions -> publish / rollback, and the
tenant site build (manifest + index pages) that the public server reads.

All functions take a tenancy Context and a Session opened with it, so RLS scopes
every read and write to the tenant.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, defer

from app import audit, jobs, storage
from app.config import get_settings
from app.extraction.dates import FiscalYearError, parse_date, parse_fiscal_year
from app.extraction.numbers import try_parse_number
from app.extraction.schema_builder import PIPELINE_VERSION, period_label, schema_sha256
from app.extraction.tokens import ISO_CURRENCIES, parse_reporting_unit
from app.models import (
    Domain,
    FigureReview,
    Job,
    Report,
    ReportVersion,
    SourceFile,
    Tenant,
    TenantSettings,
    ValidationIssue,
)
from app.render import site
from app.render import theme as theming
from app.render.public_urls import report_path
from app.v2 import docmeta
from app.validation import issue_key
from app.tenancy import Context

log = logging.getLogger(__name__)

REPORT_TYPES = ("quarterly_results", "investor_presentation", "annual_report", "other")
PERIODS = ("q1", "q2", "q3", "q4", "h1", "h2", "9m", "fy")


class ReportError(Exception):
    """Plain-language problem to show the client (HTTP 4xx). `field` names the form field
    it is about, so the dashboard can show it there."""

    def __init__(self, message: str, status: int = 400, field: str | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.field = field


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ storage keys


def source_key(sha: str) -> str:
    return f"sources/{sha}.pdf"


def thumb_key(sha: str) -> str:
    """A small cover image for report lists: one per PDF, made when it's first built."""
    return f"sources/{sha}/thumb.webp"


def make_thumb(pdf: bytes) -> bytes:
    """Page 1 at list size (about 240 px wide): a few KB, never the whole page."""
    import io

    import pymupdf
    from PIL import Image
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        page = doc[0]
        zoom = THUMB_WIDTH / max(1.0, page.rect.width)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    finally:
        doc.close()
    buf = io.BytesIO()
    Image.frombytes("RGB", (pix.width, pix.height), pix.samples).save(buf, "WEBP", quality=72, method=4)
    return buf.getvalue()


THUMB_WIDTH = 240


def pdf_page_key(sha: str, page: int) -> str:
    """The page as printed, rendered once when the web page is built (review screen)."""
    return f"sources/{sha}/pages/p{page:04d}.webp"


def extraction_key(vid: uuid.UUID) -> str:
    return f"versions/{vid}/extraction.json"


def bundle_prefix(vid: uuid.UUID) -> str:
    return f"versions/{vid}/bundle/"


SITE_MANIFEST = "site/manifest.json"
SITE_INDEX_PREFIX = "site/index/"


# ------------------------------------------------------------------ settings & theme


def settings_for(s: Session, ctx: Context) -> TenantSettings:
    st = s.get(TenantSettings, ctx.require_tenant())
    if st is None:
        st = TenantSettings(tenant_id=ctx.tenant_id)
        s.add(st)
        s.flush()
    return st


def effective_theme(st: TenantSettings, report: Report | None = None) -> tuple[dict, list[dict]]:
    t = theming.merge(st.theme or {}, (report.theme_override if report else None) or {})
    t = theming.validate(t)
    return theming.enforce(t)


def effective_disclaimer(st: TenantSettings) -> str | None:
    """The footer disclaimer: only the text the workspace saved itself. With none, the footer
    carries just the page's own line ("The PDF filing is the official document. Download the
    original PDF."), which is safe to publish. The platform-wide DISCLAIMER_DEFAULT_TEXT is no
    longer printed on pages: it went out as "DEVELOPMENT PLACEHOLDER. …" (issue #7)."""
    return (st.disclaimer or "").strip() or None


# ------------------------------------------------------------------ design: on the page vs saved


def design_key(theme: dict, disclaimer: str | None) -> str:
    """One fingerprint of everything the design puts on a page: every theme token as the page
    uses it (after the contrast fixes), the logo and the footer disclaimer. Any design setting,
    today's or a future one, changes it; nothing else does."""
    blob = json.dumps({"theme": theme, "disclaimer": (disclaimer or "").strip() or None}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def built_design(v: ReportVersion) -> str | None:
    """The design this version's page was built in (None: no page built yet)."""
    snap = v.theme_snapshot or {}
    return design_key(snap["theme"], snap.get("disclaimer")) if snap.get("theme") else None


def design_for(st: TenantSettings, override: dict | None) -> tuple[str, dict, list[dict]]:
    """(fingerprint, theme as the page would use it, colours the contrast fixes changed) for a
    report whose own design is `override`, as a build would make it now."""
    theme, adjustments = theming.enforce(theming.validate(theming.merge(st.theme or {}, override or {})))
    return design_key(theme, effective_disclaimer(st)), theme, adjustments


PDF_DESIGN_VERSION = 2      # bump when analyze.analyze_pdf changes what it proposes


def pdf_design_key(sha: str) -> str:
    return f"sources/{sha}/design-proposal-v{PDF_DESIGN_VERSION}.json"


def pdf_design_proposal(ctx: Context, sha: str, pdf: bytes | None = None) -> dict:
    """The design read from a source PDF itself (analyze.analyze_pdf). Kept beside the PDF (by
    its SHA-256), so asking again is a storage read. Raises analyze.FetchError for a PDF that can't be read."""
    from app.render import analyze
    key = pdf_design_key(sha)
    try:
        if storage.exists(ctx, key):
            return json.loads(storage.get(ctx, key))
    except Exception:  # noqa: BLE001 - a missing or unreadable cache is just worked out again
        pass
    proposal = analyze.analyze_pdf(pdf if pdf is not None else storage.get(ctx, source_key(sha)))
    try:
        storage.put(ctx, key, json.dumps(proposal).encode(), "application/json")
    except Exception:  # noqa: BLE001 - not caching only costs time next time
        log.warning("couldn't keep the PDF design proposal for %s", sha[:12])
    return proposal


_PDF_KEYS = ("primary", "secondary", "text", "background")


def pdf_design_override(proposal: dict) -> dict:
    """A report's own design made from its PDF's proposal: the colours and fonts only (the
    logo, header and footer choices stay the workspace's)."""
    return {"colors": dict(proposal["theme"]["colors"]), "typography": dict(proposal["theme"]["typography"])}


def design_source(ctx: Context, report: Report, sha: str | None) -> str:
    """Where the report's design comes from: "pdf" (its colours and fonts are the ones read from
    its PDF, or it has no design of its own yet: its next build takes its PDF's) or "custom"
    (anything else). A report never takes the workspace's colours and fonts."""
    o = report.theme_override
    if not o:
        return "pdf"
    if not sha:
        return "custom"
    try:
        key = pdf_design_key(sha)
        if not storage.exists(ctx, key):
            return "custom"
        p = pdf_design_override(json.loads(storage.get(ctx, key)))
    except Exception:  # noqa: BLE001
        return "custom"
    oc, ot = o.get("colors") or {}, o.get("typography") or {}
    same = all((oc.get(k) or "").upper() == p["colors"][k].upper() for k in _PDF_KEYS) \
        and all(ot.get(k) == p["typography"][k] for k in ("heading_font", "body_font"))
    return "pdf" if same else "custom"


def pdf_or_default_design(ctx: Context, sha: str, pdf: bytes | None = None) -> tuple[dict, str]:
    """(design, "pdf") read from the PDF: its colours and fonts; (the plain default colours and
    fonts, "default") when the PDF can't be read, never a palette nobody chose."""
    try:
        override = pdf_design_override(pdf_design_proposal(ctx, sha, pdf))
        theming.validate(override)
        return override, "pdf"
    except Exception:  # noqa: BLE001 - the plain default design is always a safe page
        log.warning("couldn't read a design from the PDF %s", sha[:12], exc_info=True)
        d = theming.DEFAULT_THEME
        return {"colors": dict(d["colors"]), "typography": dict(d["typography"])}, "default"


def design_from_pdf(s: Session, ctx: Context, report: Report, sha: str, pdf: bytes | None = None) -> bool:
    """A report with no design of its own is built in its own PDF's colours and fonts: a new
    report before its first page build (so no second build is needed), and an older report saved
    without one (it used to follow the workspace's Brand & design) at its next build. The
    workspace's colours and fonts never reach a report: another look reaches it only when someone
    picks it in that report's Design step and applies it. A report that has a design keeps it."""
    if report.theme_override:
        return False
    override, source = pdf_or_default_design(ctx, sha, pdf)
    report.theme_override = override
    audit.record(s, ctx, "theme.report_override_changed", target_type="report", target_id=report.id,
                 before={"theme_override": None}, after={"theme_override": override, "source": source})
    return True


def _pending(jobs_: list[Job], *kinds: str) -> list[Job]:
    return [j for j in jobs_ if j.kind in kinds and j.status in ("queued", "running")]


def version_jobs(s: Session, vid: uuid.UUID) -> list[Job]:
    return list(s.scalars(select(Job).where(Job.version_id == vid).order_by(Job.created_at)))


def design_state(st: TenantSettings, report: Report, v: ReportVersion, jobs_: list[Job]) -> dict:
    """Whether the page on screen is in the design that's saved for the report:
    applied — it is (the checks may still be running); applying — a build in the saved design is
    queued or running; not_applied — the page is in another design and nothing is building it
    (e.g. the workspace design changed since); failed — the build in the saved design failed;
    not_built — the PDF is still being read. Read from the page itself, so it holds for every
    design setting, and so leaving the Design step never needs a rebuild to be sure."""
    saved, _, adjustments = design_for(st, report.theme_override)
    page = built_design(v)
    building = _pending(jobs_, "pipeline.render") if v.published_at is None else []
    renders = [j for j in jobs_ if j.kind == "pipeline.render"]
    if building and (page != saved or any((j.payload or {}).get("design_only") for j in building)):
        state = "applying"
    elif page is None:
        state = "failed" if v.status == "failed" and renders else "not_built"
    elif _design_build_failed(v, jobs_):          # its page may be built, but not checked
        state = "failed"
    elif page == saved:
        state = "applied"
    else:
        state = "not_applied"
    job = building[-1] if building else None
    return {"state": state, "page_design": page, "saved_design": saved, "adjustments": adjustments,
            "page_adjustments": (v.theme_snapshot or {}).get("contrast_adjustments"),
            "job": {"id": str(job.id), "status": job.status} if job else None}


RUN_STAGES = ("pipeline.extract", "pipeline.render", "pipeline.validate")


def _design_build_failed(v: ReportVersion, jobs_: list[Job]) -> bool:
    """The version failed in a build for a new design (building or checking its page), not while
    its PDF was read or its figures were re-checked."""
    finished = [j for j in jobs_ if j.kind in RUN_STAGES and j.status in ("succeeded", "failed")]
    last = max(finished, key=lambda j: j.finished_at or j.created_at, default=None)
    return v.status == "failed" and last is not None and last.status == "failed" \
        and bool((last.payload or {}).get("design_only"))


def step_states(v: ReportVersion, jobs_: list[Job], blocking_open: int, design: dict) -> dict:
    """Where each step of the report wizard really is, from what has run on this version. A
    rebuild for a new design is the Design step's work: "Extract & verify" keeps the result its
    checks gave (the figures and their checks didn't change), and only the page is being built.
    Keyed like the wizard's steps:
      verify: running | done | blocked | failed
      design: as design_state
      review (the page Review shows): building | checking | ready | failed | not_built"""
    active = _pending(jobs_, *RUN_STAGES)
    content = [j for j in active if not (j.payload or {}).get("design_only")]   # reading the PDF, re-checking figures
    design_failed = _design_build_failed(v, jobs_)
    # A draft made to re-design a live page has that page's figures, checked and with nothing
    # blocking (it was published); its first build is a design build.
    carried = bool(v.created_from_version_id) and not content
    if v.status == "failed" and not design_failed:
        verify = "failed"
    elif content or (v.status == "processing" and not active):
        verify = "running"
    elif v.validation_summary or carried:
        verify = "blocked" if blocking_open > 0 else "done"
    else:
        verify = "running" if v.status == "processing" else "failed"
    if v.status == "failed":
        review = "failed"
    elif _pending(jobs_, "pipeline.extract", "pipeline.render"):
        review = "building"
    elif v.status == "processing":
        review = "checking" if v.bundle_key else "building"
    else:
        review = "ready" if v.bundle_key else "not_built"
    return {"verify": verify, "design": design["state"], "review": review}


def apply_design(s: Session, ctx: Context, report: Report, override: dict | None) -> dict:
    """Save the report's own design and build its page in it, when that changes the page.

    The latest draft is rebuilt in place (the design alone: the drawn pages, the AI layouts and
    the figure checks' findings are reused); a live version is never changed — a new draft gets
    the design. When the page is already in this design (nothing changed, or only to a colour the
    contrast fix turns into the same one) nothing is rebuilt: going on to Review is instant.
    Returns {version_id, job_id, rebuilt}."""
    if override:
        theming.validate(override)                  # ThemeError: the caller says what's wrong
    latest = s.scalars(select(ReportVersion).where(ReportVersion.report_id == report.id)
                       .order_by(ReportVersion.version_no.desc())).first()
    before = report.theme_override
    if not override and latest is not None:
        # No design given (an older dashboard's "Use your Brand & design"): the report's own PDF's,
        # never the workspace's colours and fonts.
        override, _ = pdf_or_default_design(ctx, latest.source_sha256)
    report.theme_override = override or None
    if before != report.theme_override:
        audit.record(s, ctx, "theme.report_override_changed", target_type="report", target_id=report.id,
                     before={"theme_override": before}, after={"theme_override": report.theme_override})
    if latest is None or not latest.schema_json:
        return {"version_id": None, "job_id": None, "rebuilt": False}
    # (Only a fresh read of the PDF has to finish first — it builds the page in the saved design.)
    if latest.status == "processing" and (latest.stage or "").split(":")[0] in ("extract", "queued"):
        return {"version_id": None, "job_id": None, "rebuilt": False}
    saved = design_for(settings_for(s, ctx), report.theme_override)[0]
    if latest.published_at is not None:
        if built_design(latest) == saved:
            return {"version_id": None, "job_id": None, "rebuilt": False}
        nv = new_draft_from(s, ctx, latest, design_only=True)
        job = _pending(version_jobs(s, nv.id), "pipeline.render")[-1]
        return {"version_id": str(nv.id), "job_id": str(job.id), "rebuilt": True}
    building = _pending(version_jobs(s, latest.id), "pipeline.render")
    # (A version whose last build failed is always built again: applying is how a design build is retried.)
    if not building and built_design(latest) == saved and latest.status != "failed":
        return {"version_id": str(latest.id), "job_id": None, "rebuilt": False}
    # A build still waiting to start reads the design when it starts: it builds this one. A
    # running one may have read an older design, so this design gets its own build after it.
    # (A draft still being re-checked after review decisions is rebuilt too: the new build
    # supersedes the running one, so the design is never silently dropped.)
    waiting = [j for j in building if j.status == "queued"]
    job = waiting[-1] if waiting else enqueue_stage(s, ctx, latest, "render", force=True, design_only=True)
    return {"version_id": str(latest.id), "job_id": str(job.id), "rebuilt": True}


def designs_for_older_reports() -> int:
    """Reports saved before every report had a design of its own followed the workspace's Brand
    & design colours and fonts. Each one now gets its own PDF's (the plain default when the PDF
    can't be read); its latest draft is rebuilt in it (the design alone). A live version is never
    changed in place: its next draft is built in the PDF's design. Run once as the worker starts;
    once every report has a design, it finds nothing to do. Returns how many reports it set."""
    from app import db
    from app.tenancy import system_context, worker_context

    with db.session(system_context()) as s:
        # (read, then picked here: "no design" is a SQL NULL or a JSON null, as it was saved)
        rows = [(rid, tid) for rid, tid, o in s.execute(select(Report.id, Report.tenant_id, Report.theme_override)
                                                         .where(Report.deleted_at.is_(None))) if not o]
    done = 0
    for rid, tid in rows:
        ctx = worker_context(tid)
        try:
            with db.session(ctx) as s:
                report = s.get(Report, rid)
                if report is None or report.theme_override:
                    continue
                latest = s.scalars(select(ReportVersion).where(ReportVersion.report_id == rid)
                                   .order_by(ReportVersion.version_no.desc())).first()
                if latest is None or not latest.schema_json:
                    continue                        # (its first build reads its PDF's design)
                if latest.published_at is not None:
                    design_from_pdf(s, ctx, report, latest.source_sha256)
                else:
                    apply_design(s, ctx, report, None)
                done += 1
        except Exception:  # noqa: BLE001 - one report that can't be read leaves the others to go on
            log.exception("couldn't give report %s its PDF's design", rid)
    if done:
        log.info("%d older report(s) now use their own PDF's design", done)
    return done


# Text that says it isn't finished. A small fixed list, agreed for this purpose only.
_UNFINISHED = re.compile(r"\b(?:placeholder|lorem\s+ipsum|todo|tbd|replace\s+this)\b"
                         r"|\[[A-Za-z][^\]\n]{0,60}\]|\{\{[^}\n]{0,60}\}\}", re.I)


def unfinished_disclaimer(text: str | None) -> str | None:
    """The part of a disclaimer that shows it isn't the final wording ("PLACEHOLDER",
    "[Company name]", "{{year}}"), or None."""
    m = _UNFINISHED.search(text or "")
    return m.group(0) if m else None


def disclaimer_problem(v: ReportVersion, st: TenantSettings) -> str | None:
    """Why this version's footer disclaimer can't be published, or None. Read from what the page
    was built with, so a draft made before the disclaimer was fixed is caught too."""
    snap = v.theme_snapshot or {}
    if "disclaimer" not in snap:              # not built yet: nothing on a page to check
        return None
    built, now = (snap.get("disclaimer") or "").strip() or None, effective_disclaimer(st)
    if unfinished_disclaimer(built):
        return (f"The footer disclaimer isn't finished: it says \u201c{_excerpt(built)}\u201d. Save your disclaimer in "
                "Settings (you can leave it empty) and the page is rebuilt with it.")
    if built != now:
        return ("The footer still has an earlier disclaimer, not the one in Settings. Save your disclaimer in "
                "Settings again and the page is rebuilt with it.")
    return None


def _excerpt(text: str, n: int = 60) -> str:
    t = " ".join(text.split())
    return t if len(t) <= n else t[:n - 1].rstrip() + "\u2026"


def rebuild_drafts_for_disclaimer(s: Session, ctx: Context) -> int:
    """Re-render every unpublished draft whose footer has a different disclaimer than the
    workspace's current one. Drafts still reading their PDF pick it up when they render."""
    now = effective_disclaimer(settings_for(s, ctx))
    n = 0
    for v in s.scalars(select(ReportVersion).join(Report, Report.id == ReportVersion.report_id)
                       .where(ReportVersion.published_at.is_(None), ReportVersion.bundle_key.is_not(None),
                              Report.deleted_at.is_(None))):
        snap = v.theme_snapshot or {}
        if "disclaimer" not in snap or ((snap.get("disclaimer") or "").strip() or None) == now:
            continue
        if v.status == "processing" and (v.stage or "").split(":")[0] in ("extract", "queued"):
            continue
        enqueue_stage(s, ctx, v, "render", force=True, design_only=True)      # the footer is design
        n += 1
    return n


def logo_src(theme: dict) -> str | None:
    logo = theme.get("logo")
    if not logo or not logo.get("key"):
        return None
    return f"{site.ORIGIN_PLACEHOLDER}/assets/{logo['key'].split('/')[-1]}"


# ------------------------------------------------------------------ upload


def validate_metadata(meta: dict[str, Any]) -> dict[str, Any]:
    out = {}
    out["company_name"] = str(meta.get("company_name", "")).strip()[:200]
    if not out["company_name"]:
        raise ReportError("Enter the company name.")
    if meta.get("report_type") not in REPORT_TYPES:
        raise ReportError("Choose a report type.")
    out["report_type"] = meta["report_type"]
    try:                       # "FY2025-26", "FY26", "2025-26", 2026 ... -> 2026, as written
        fy = parse_fiscal_year(meta.get("fiscal_year"))
    except FiscalYearError as e:
        raise ReportError(str(e), field="fiscal_year") from None
    out["fiscal_year"], out["fiscal_year_label"] = fy.year, fy.label
    period = str(meta.get("period", "")).lower()
    if period not in PERIODS:
        raise ReportError("Choose the quarter or period.")
    out["period"] = period
    cur = str(meta.get("currency", "")).upper().strip()
    if len(cur) != 3 or not cur.isalpha():
        raise ReportError("Currency must be a 3-letter code like INR or USD.", field="currency")
    if cur not in ISO_CURRENCIES:
        raise ReportError(f"{cur} isn't a currency code. Use one like INR, USD or EUR.", field="currency")
    out["currency"] = cur
    unit = str(meta.get("reporting_unit", "")).strip()[:40]
    if not unit:
        raise ReportError("Enter the reporting unit, e.g. ₹ crore.", field="reporting_unit")
    parsed = parse_reporting_unit(unit)
    if parsed is None:
        raise ReportError("Enter the reporting unit as a currency and a scale, e.g. ₹ crore, ₹ lakh or USD million.",
                          field="reporting_unit")
    if parsed[1] and parsed[1] != cur:
        raise ReportError(f"The reporting unit is in {parsed[1]}, but the currency is {cur}. Make them match.",
                          field="reporting_unit")
    out["reporting_unit"] = unit
    for k in ("period_start", "period_end"):
        v = meta.get(k)
        if v:
            d = parse_date(str(v))
            if not d or d.precision != "day":
                raise ReportError(f"{k.replace('_', ' ').capitalize()} must be a date.")
            out[k] = d.iso
    return out


def store_source(s: Session, ctx: Context, data: bytes, filename: str) -> SourceFile:
    """Validate and store an uploaded PDF (deduplicated by SHA-256 within the tenant)."""
    settings = get_settings()
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise ReportError(f"The file is larger than the {settings.max_upload_mb} MB limit.", 413)
    from app.extraction.pdf import PdfError, open_pdf
    try:
        doc = open_pdf(data)
    except PdfError as e:
        raise ReportError(str(e)) from e
    if doc.page_count > settings.max_pages:
        raise ReportError(f"This PDF has {doc.page_count} pages; the limit is {settings.max_pages}.")
    sha = hashlib.sha256(data).hexdigest()
    src = s.scalars(select(SourceFile).where(SourceFile.sha256 == sha)).first()
    if src is None:
        storage.put(ctx, source_key(sha), data, "application/pdf")
        src = SourceFile(tenant_id=ctx.require_tenant(), sha256=sha, storage_key=source_key(sha),
                         original_filename=(filename or "report.pdf")[:200], size_bytes=len(data),
                         page_count=doc.page_count, uploaded_by=ctx.user_id)
        s.add(src)
        s.flush()
        return src
    # The same bytes uploaded again, perhaps under another name: show (and file the report
    # under) the name the person just chose, not the one from the first upload.
    if filename and filename != src.original_filename:
        src.original_filename = filename[:200]
    if not storage.exists(ctx, source_key(sha)):
        # The row says we already have this PDF, but the object is gone — a lifecycle
        # expiry, a storage backend/bucket switch, or a manual cleanup can orphan a row
        # whose blob no longer exists. Without this, every re-upload of that PDF would
        # create a version that fails extraction with "not found", and "Try again" could
        # never recover it (extract only reads the missing object). We hold the bytes
        # right here, so re-store them and let processing proceed.
        storage.put(ctx, source_key(sha), data, "application/pdf")
    return src


def build_mode_of(s: Session, version_id: uuid.UUID) -> str | None:
    """A version's build option (app.build_modes), or None for one made before options
    existed — also None, not a failure, while migration 0008 hasn't been applied yet."""
    from sqlalchemy import text as sql_text
    from sqlalchemy.exc import DBAPIError
    try:
        with s.begin_nested():
            return s.scalar(sql_text("SELECT build_mode FROM report_versions WHERE id = :id"), {"id": version_id})
    except DBAPIError:
        return None


def fiscal_year_labels(s: Session, report_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """How each report's company writes its fiscal year ("FY2025-26", "Q2 FY26" -> "FY26").
    Missing for reports made before migration 0010 (and while it hasn't been applied):
    their pages say FY<year>, as they always have."""
    from sqlalchemy import bindparam
    from sqlalchemy import text as sql_text
    from sqlalchemy.exc import DBAPIError
    if not report_ids:
        return {}
    try:
        with s.begin_nested():
            rows = s.execute(sql_text("SELECT id, fiscal_year_label FROM reports WHERE id IN :ids")
                             .bindparams(bindparam("ids", expanding=True)), {"ids": list(report_ids)}).all()
    except DBAPIError:
        return {}
    return {r[0]: r[1] for r in rows if r[1]}


def set_fiscal_year_label(s: Session, report_id: uuid.UUID, label: str | None) -> None:
    """Keep the label beside the year (the newest upload's, like the company name). Skipped,
    not a failure, while migration 0010 hasn't been applied yet."""
    from sqlalchemy import text as sql_text
    from sqlalchemy.exc import DBAPIError
    try:
        with s.begin_nested():
            s.execute(sql_text("UPDATE reports SET fiscal_year_label = :label WHERE id = :id"),
                      {"label": label, "id": report_id})
    except DBAPIError:
        pass


def landing_of(s: Session, version_id: uuid.UUID) -> bool:
    """Whether this version asks for the extractive landing page (app.build_modes). False,
    not a failure, while migration 0009 hasn't been applied yet."""
    from sqlalchemy import text as sql_text
    from sqlalchemy.exc import DBAPIError
    try:
        with s.begin_nested():
            return bool(s.scalar(sql_text("SELECT landing FROM report_versions WHERE id = :id"), {"id": version_id}))
    except DBAPIError:
        return False


def report_slugs(s: Session, report_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Each report's dashboard address slug (/{workspace}/reports/{slug}). Empty while
    migration 0016 hasn't been applied yet."""
    from sqlalchemy import bindparam
    from sqlalchemy.exc import DBAPIError
    if not report_ids:
        return {}
    try:
        with s.begin_nested():
            rows = s.execute(text("SELECT id, slug FROM reports WHERE id IN :ids")
                             .bindparams(bindparam("ids", expanding=True)), {"ids": list(report_ids)}).all()
    except DBAPIError:
        return {}
    return {r[0]: r[1] for r in rows if r[1]}


def site_paths(s: Session, report_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """The web address each report's live version (else its newest) keeps in its document
    (metadata.site_path: a v2 build's, from what the PDF prints), for the reports that have one.
    One query reading only that field, never the documents themselves (a list of reports must
    not load every report's whole document)."""
    from sqlalchemy import bindparam
    if not report_ids:
        return {}
    rows = s.execute(text("""
        SELECT DISTINCT ON (v.report_id) v.report_id, v.schema_json -> 'metadata' ->> 'site_path'
        FROM report_versions v JOIN reports r ON r.id = v.report_id
        WHERE v.report_id IN :ids AND v.schema_json IS NOT NULL
        ORDER BY v.report_id, (v.id = r.live_version_id) IS TRUE DESC, v.version_no DESC
    """).bindparams(bindparam("ids", expanding=True)), {"ids": list(report_ids)}).all()
    return {r[0]: r[1] for r in rows if r[1]}


def assign_report_slug(s: Session, report: Report, fy_label: str | None) -> None:
    """Give a new report its slug, from its title, unique among the workspace's reports ('-2'
    on a clash). Kept from then on, whatever the title becomes. Skipped, not a failure, while
    migration 0016 hasn't been applied yet."""
    from sqlalchemy.exc import DBAPIError

    from app import slugs
    title = slugs.report_title(period_label(report.period, report.fiscal_year, fy_label), report.report_type)
    try:
        with s.begin_nested():
            # one new report at a time per workspace picks a slug (the lock lasts until commit)
            s.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"report_slug:{report.tenant_id}"})
            taken = set(s.scalars(text("SELECT slug FROM reports WHERE tenant_id = :t AND deleted_at IS NULL "
                                       "AND slug IS NOT NULL AND id <> :id"),
                                  {"t": report.tenant_id, "id": report.id}).all())
            slug = slugs.report_slug(title, taken.__contains__)
            s.execute(text("UPDATE reports SET slug = :slug WHERE id = :id AND slug IS NULL"),
                      {"slug": slug, "id": report.id})
    except DBAPIError:
        log.warning("report slug not set (migration 0016 not applied?)", exc_info=True)


# Item numbers (?item=12): an item keeps its number from run to run — the same check on the same
# figure (or page and section) takes the number it had in the run before; anything new gets a
# number no item of the version has had. Reviewer flags carry their own number between runs.
_NUMBER_ITEMS = text("""
    WITH prev AS (
      SELECT check_name, fid, page, section_id, item_no,
             row_number() OVER (PARTITION BY check_name, fid, page, section_id ORDER BY item_no) AS k
      FROM validation_issues
      WHERE version_id = :v AND item_no IS NOT NULL AND :carry
        AND run_no = (SELECT max(run_no) FROM validation_issues WHERE version_id = :v AND run_no < :run)
    ), cur AS (
      SELECT id, check_name, fid, page, section_id, severity, message,
             row_number() OVER (PARTITION BY check_name, fid, page, section_id ORDER BY severity, message, id) AS k
      FROM validation_issues
      WHERE version_id = :v AND run_no = :run AND item_no IS NULL
    ), carried AS (
      SELECT cur.id, prev.item_no
      FROM cur JOIN prev ON prev.check_name = cur.check_name AND prev.k = cur.k
        AND prev.fid IS NOT DISTINCT FROM cur.fid AND prev.page IS NOT DISTINCT FROM cur.page
        AND prev.section_id IS NOT DISTINCT FROM cur.section_id
      WHERE prev.item_no NOT IN (SELECT item_no FROM validation_issues
                                 WHERE version_id = :v AND run_no = :run AND item_no IS NOT NULL)
    ), fresh AS (
      SELECT cur.id, (SELECT coalesce(max(item_no), 0) FROM validation_issues WHERE version_id = :v)
             + row_number() OVER (ORDER BY cur.severity, cur.page NULLS LAST, cur.check_name, cur.fid, cur.section_id,
                                       cur.message, cur.id) AS item_no
      FROM cur WHERE cur.id NOT IN (SELECT id FROM carried)
    )
    UPDATE validation_issues vi SET item_no = x.item_no
    FROM (SELECT id, item_no FROM carried UNION ALL SELECT id, item_no FROM fresh) AS x
    WHERE vi.id = x.id
""")


def number_items(s: Session, version_id: uuid.UUID, run_no: int, *, carry: bool = True) -> None:
    """Number the run's items that have no number yet (see _NUMBER_ITEMS). `carry=False`: a
    new item (a reviewer's flag) is never given an earlier item's number. Skipped, not a
    failure, while migration 0016 hasn't been applied yet (the list then numbers them in order)."""
    from sqlalchemy.exc import DBAPIError
    s.flush()
    try:
        with s.begin_nested():
            s.execute(_NUMBER_ITEMS, {"v": version_id, "run": run_no, "carry": carry})
    except DBAPIError:
        log.warning("items not numbered (migration 0016 not applied?)", exc_info=True)


def item_numbers(s: Session, issues: list[ValidationIssue]) -> dict[uuid.UUID, int]:
    """Each item's number in its version. While migration 0016 hasn't been applied (or for a
    row it didn't number), the items are numbered in the order the list shows them."""
    from sqlalchemy.exc import DBAPIError
    if not issues:
        return {}
    found: dict[uuid.UUID, int] = {}
    try:
        with s.begin_nested():
            found = {r[0]: r[1] for r in s.execute(
                text("SELECT id, item_no FROM validation_issues WHERE id = ANY(:ids) AND item_no IS NOT NULL"),
                {"ids": [i.id for i in issues]}).all()}
    except DBAPIError:
        pass
    n = max(found.values(), default=0)
    for i in issues:
        if i.id not in found:
            n += 1
            found[i.id] = n
    return found


def create_version(s: Session, ctx: Context, src: SourceFile, raw_meta: dict[str, Any], *,
                   build_mode: str | None = None, landing: bool = False, edition: str | None = None,
                   version_of: uuid.UUID | None = None, match_existing: bool = False) -> ReportVersion:
    """File an uploaded PDF as a report. A new report, unless the person chose to add it as the
    next version of one (`version_of`: a corrected PDF of the same period). Two different PDFs
    of the same year and period (two brochures, say) used to become versions of one report
    without anyone choosing it: the list then showed only the newest, and deleting it deleted
    them all. `match_existing`: the one-step upload API's old rule, kept for its callers: the
    report of the same year, period and type, if there is one."""
    meta = validate_metadata(raw_meta)
    tenant_id = ctx.require_tenant()
    report = None
    if version_of is not None:
        report = s.get(Report, version_of)
        if report is None or report.deleted_at is not None:
            raise ReportError("That report has been deleted. Upload this PDF as a new report instead.", 404,
                              field="version_of")
        if (report.fiscal_year, report.period, report.report_type) != \
                (meta["fiscal_year"], meta["period"], meta["report_type"]):
            raise ReportError("A new version must be for the same year, period and report type as the report. "
                              "Upload this PDF as a new report instead.", 409, field="version_of")
    elif match_existing:
        report = s.scalars(select(Report).where(Report.fiscal_year == meta["fiscal_year"],
                                                Report.period == meta["period"],
                                                Report.report_type == meta["report_type"],
                                                Report.deleted_at.is_(None))).first()
    if report is None:
        report = Report(tenant_id=tenant_id, created_by=ctx.user_id, **{k: meta[k] for k in (
            "company_name", "report_type", "fiscal_year", "period", "currency", "reporting_unit")})
        s.add(report)
        s.flush()
        assign_report_slug(s, report, meta["fiscal_year_label"])
    else:
        for k in ("company_name", "currency", "reporting_unit"):
            setattr(report, k, meta[k])
    set_fiscal_year_label(s, report.id, meta["fiscal_year_label"])
    version_no = (s.scalar(select(func.max(ReportVersion.version_no)).where(ReportVersion.report_id == report.id)) or 0) + 1
    v = ReportVersion(tenant_id=tenant_id, report_id=report.id, version_no=version_no, source_file_id=src.id,
                      source_sha256=src.sha256, status="processing", stage="queued", created_by=ctx.user_id,
                      build_mode=build_mode, landing=landing, edition=edition)
    s.add(v)
    s.flush()
    audit.record(s, ctx, "report.uploaded", target_type="report_version", target_id=v.id,
                 after={"report_id": str(report.id), "version": version_no, "sha256": src.sha256, "build_mode": build_mode,
                        "landing": landing, "edition": edition or "web", "filename": src.original_filename, **{k: meta[k] for k in meta}})
    enqueue_stage(s, ctx, v, "extract")
    return v


def create_upload(s: Session, ctx: Context, data: bytes, filename: str, raw_meta: dict[str, Any], *,
                  build_mode: str | None = None, landing: bool = False, limit_source=None,
                  edition: str | None = None) -> ReportVersion:
    """`limit_source(src)`: the source to build instead (the free trial's first pages, app.trial)."""
    validate_metadata(raw_meta)                     # fail fast before storing
    src = store_source(s, ctx, data, filename)
    if limit_source is not None:
        src = limit_source(src)
    landing = landing and page_count_of(src) >= build_modes_landing_min()
    return create_version(s, ctx, src, raw_meta, build_mode=build_mode, landing=landing, edition=edition,
                          match_existing=True)


def page_count_of(src: SourceFile) -> int:
    return src.page_count or 0


def build_modes_landing_min() -> int:
    from app import build_modes
    return build_modes.LANDING_MIN_PAGES


# ------------------------------------------------------------------ pipeline chaining


def stage_key(v: ReportVersion, stage: str) -> str:
    if stage == "extract":
        return f"extract:{v.id}:{v.source_sha256}:{PIPELINE_VERSION}"
    if stage == "render":
        return f"render:{v.id}:{v.schema_sha256}:{_settings_fingerprint(v)}"
    if stage == "validate":
        return f"validate:{v.id}:{v.schema_sha256}:{v.bundle_sha256}"
    raise ValueError(stage)


def _settings_fingerprint(v: ReportVersion) -> str:
    return hashlib.sha256(json.dumps(v.theme_snapshot or {}, sort_keys=True).encode()).hexdigest()[:16]


def enqueue_stage(s: Session, ctx: Context, v: ReportVersion, stage: str, *, force: bool = False,
                  design_only: bool = False) -> Job:
    """`design_only`: only the design changed (render, then validate): the drawn pages and the
    findings of the checks that don't read the web page can be reused. It is part of the job's
    key, since a job seen before is re-run as it was first queued."""
    key = stage_key(v, stage) + (":design" if design_only else "") + (f":rerun:{uuid.uuid4().hex[:8]}" if force else "")
    v.status, v.stage, v.error_plain = "processing", stage, None
    payload: dict[str, Any] = {"version_id": str(v.id)}
    if stage == "render" and v.schema_sha256:
        payload["schema_sha256"] = v.schema_sha256      # a newer edit makes this job a no-op
    if design_only:
        payload["design_only"] = True
    job = jobs.enqueue(s, ctx, f"pipeline.{stage}", payload, idempotency_key=key)
    if job.version_id is None:
        job.version_id = v.id
    if job.status in ("succeeded", "failed", "cancelled"):
        # Same inputs seen before (e.g. an edit was undone). Stages are idempotent,
        # so run it again rather than leave the version waiting on a finished job.
        jobs.requeue(s, job)
    return job


# ------------------------------------------------------------------ issues & reviews


def latest_run_no(s: Session, vid: uuid.UUID) -> int:
    return s.scalar(select(func.max(ValidationIssue.run_no)).where(ValidationIssue.version_id == vid)) or 0


# The ids of the figures still in a version's document, and of those a person confirmed at their
# current value (validation.reviewer_confirmed), without loading the document.
_ACTIVE_FIDS = text("""
    SELECT coalesce(array_agg(f.key), '{}') AS fids,
           coalesce(array_agg(f.key) FILTER (WHERE f.value -> 'review' ->> 'action' = 'confirm'
                                             AND f.value -> 'review' ->> 'raw' = f.value ->> 'raw'), '{}') AS confirmed
    FROM report_versions v, jsonb_each(coalesce(v.schema_json -> 'figures', '{}'::jsonb)) AS f(key, value)
    WHERE v.id = :id AND coalesce(f.value ->> 'status', 'active') = 'active'
""")


def figure_states(s: Session, v: ReportVersion) -> dict | None:
    """Step 1's numbers for a version as it is now (see `validation.figure_states`): one status
    per figure that adds up to the figures in the document, the items not about one figure,
    how many figures nobody (no check, no person) confirmed, and each check card's open
    results. None until the first check has finished."""
    from app import validation
    summary = v.validation_summary or {}
    if "figures_checked" not in summary:
        return None
    run = latest_run_no(s, v.id)
    rows = s.execute(select(ValidationIssue.fid, ValidationIssue.check_name, ValidationIssue.severity).where(
        ValidationIssue.version_id == v.id, ValidationIssue.run_no == run, ValidationIssue.status == "open")).all()
    figs = s.execute(_ACTIVE_FIDS, {"id": v.id}).one()
    return validation.figure_states(set(figs.fids), [(r.fid, r.check_name, r.severity) for r in rows],
                                    summary.get("unconfirmed_fids"), set(figs.confirmed))


def open_blocking(s: Session, vid: uuid.UUID) -> int:
    run = latest_run_no(s, vid)
    return s.scalar(select(func.count()).select_from(ValidationIssue).where(
        ValidationIssue.version_id == vid, ValidationIssue.run_no == run,
        ValidationIssue.severity == "blocking", ValidationIssue.status == "open")) or 0


def _require_draft(v: ReportVersion) -> None:
    if v.published_at is not None:
        raise ReportError("This version is published and can't be changed. Create a new draft to make changes.", 409)
    # Decisions may keep coming while the page is rebuilt after an earlier one: the newest
    # decision supersedes the in-flight rebuild (render/validate skip stale inputs), so a
    # reviewer never waits minutes between clicks. Only a fresh read of the PDF (extract)
    # would overwrite the decisions, so that one still has to finish first.
    if v.status == "processing" and not (v.schema_json and (v.stage or "").split(":")[0] in ("render", "validate")):
        raise ReportError("This version is still processing. Try again in a moment.", 409)


def _fig_snapshot(f: dict) -> dict:
    return {k: f.get(k) for k in ("raw", "value", "iso", "kind", "status")}


def apply_figure_action(s: Session, ctx: Context, v: ReportVersion, fid: str, action: str,
                        new_raw: str | None = None, note: str | None = None) -> dict:
    """confirm | edit | not_a_figure — the three actions on a validation issue."""
    _require_draft(v)
    schema = deepcopy(v.schema_json)
    f = _figure_action_on(s, ctx, v, schema, fid, action, new_raw, note)
    _save_schema(s, ctx, v, schema)
    return f


def apply_bulk_review(s: Session, ctx: Context, v: ReportVersion, issues: list[ValidationIssue], action: str,
                      note: str | None = None) -> int:
    """One reviewer decision applied to many issues at once (confirm, or not a figure).
    Each figure is recorded and audited individually, exactly as if clicked one by one,
    but the page is rebuilt and re-checked once, not once per figure."""
    if action not in ("confirm", "not_a_figure"):
        raise ReportError("Only 'Confirm correct' and 'Not a figure' can be applied to several items at once.")
    _require_draft(v)
    schema = deepcopy(v.schema_json)
    done: set[str] = set()
    for i in issues:
        if i.fid:
            if i.fid not in done:
                _figure_action_on(s, ctx, v, schema, i.fid, action, None, note)
                done.add(i.fid)
        elif action == "confirm":
            _acknowledge_on(s, ctx, schema, i, note)
        else:
            raise ReportError("'Not a figure' only applies to issues about a figure.")
    _save_schema(s, ctx, v, schema)
    return len(issues)


def apply_review_batch(s: Session, ctx: Context, v: ReportVersion,
                       decisions: list[tuple[ValidationIssue, str, str | None]], note: str | None = None) -> bool:
    """One pass through the review list, saved together: each item confirmed, corrected
    (`edit` with the value as printed) or marked as not a figure. All or nothing: a correction
    that isn't a valid value refuses the whole batch, naming it, so nothing is half-saved.
    Each figure is recorded and audited as if decided on its own. Returns whether the page
    needs a rebuild (a correction or "not a figure"); the caller then applies it, once."""
    _require_draft(v)
    schema = deepcopy(v.schema_json)
    done: set[str] = set()
    changes = False
    for i, action, value in decisions:
        if i.fid:
            if i.fid in done:
                continue
            try:
                _figure_action_on(s, ctx, v, schema, i.fid, action, value, note)
            except ReportError as e:
                where = f"page {i.page}, " if i.page else ""
                raise ReportError(f"{where}“{value or ''}”: {e}", e.status, field=f"issue:{i.id}") from e
            done.add(i.fid)
            changes = changes or action != "confirm"
        elif action == "confirm":
            _acknowledge_on(s, ctx, schema, i, note)
        else:
            raise ReportError("Only 'Confirm correct' applies to an item that isn't one figure.")
    _save_schema(s, ctx, v, schema)
    return changes


def _figure_action_on(s: Session, ctx: Context, v: ReportVersion, schema: dict, fid: str, action: str,
                      new_raw: str | None, note: str | None) -> dict:
    f = schema["figures"].get(fid)
    if f is None:
        raise ReportError("That figure doesn't exist in this version.", 404)
    before = _fig_snapshot(f)
    who = {"by": str(ctx.user_id), "at": _now().isoformat()}
    if action == "confirm":
        f["review"] = {"action": "confirm", "raw": f["raw"], **who}
    elif action == "not_a_figure":
        f["status"] = "not_a_figure"
        f["review"] = {"action": "not_a_figure", **who}
    elif action == "edit":
        new_raw = (new_raw or "").strip()
        if not new_raw:
            raise ReportError("Enter the corrected value exactly as it appears in the PDF.")
        _apply_edit(f, new_raw)
        f["edited"] = {"original_raw": before["raw"], **who}
        f["review"] = {"action": "confirm", "raw": f["raw"], **who}
    else:
        raise ReportError("Unknown action.")
    s.add(FigureReview(tenant_id=ctx.tenant_id, version_id=v.id, fid=fid, action=action, old_value=before,
                       new_value=_fig_snapshot(f), note=(note or "")[:2000] or None, user_id=ctx.user_id))
    audit.record(s, ctx, f"figure.{action}", target_type="figure", target_id=f"{v.id}:{fid}",
                 before=before, after=_fig_snapshot(f) | ({"note": note} if note else {}))
    return f


def _apply_edit(f: dict, new_raw: str) -> None:
    kind = f["kind"]
    if kind in ("number", "percent", "bps", "multiple", "nil"):
        p = try_parse_number(new_raw)
        if p is None:
            raise ReportError("That isn't a valid number. Use the format shown in the PDF, e.g. 1,23,456.78 or (1,234).")
        f["kind"], f["raw"], f["value"], f["negative"] = p.kind, new_raw, p.value_str, p.negative
        f.pop("unparsed_numeric", None)
    elif kind == "identifier" and f.get("unparsed_numeric"):
        p = try_parse_number(new_raw)
        if p is None:
            raise ReportError("That isn't a valid number. Use the format shown in the PDF.")
        f["kind"], f["raw"], f["value"], f["negative"] = p.kind, new_raw, p.value_str, p.negative
        f.pop("unparsed_numeric", None)
        if p.kind == "percent":
            f["unit"] = "percent"
    elif kind == "date":
        d = parse_date(new_raw)
        if d is None:
            raise ReportError("That isn't a valid date.")
        f["raw"], f["iso"], f["precision"], f["ambiguous"] = new_raw, d.iso, d.precision, False
    else:
        f["raw"] = new_raw


def acknowledge_issue(s: Session, ctx: Context, v: ReportVersion, issue: ValidationIssue, note: str | None) -> None:
    """Confirm an issue that isn't about one figure (e.g. a table's unit)."""
    _require_draft(v)
    schema = deepcopy(v.schema_json)
    _acknowledge_on(s, ctx, schema, issue, note)
    _save_schema(s, ctx, v, schema)


def _acknowledge_on(s: Session, ctx: Context, schema: dict, issue: ValidationIssue, note: str | None) -> None:
    schema.setdefault("acknowledged", {})[issue_key(issue.check_name, issue.page, issue.bbox, issue.message)] = {
        "by": str(ctx.user_id), "at": _now().isoformat(), "note": note}
    audit.record(s, ctx, "issue.acknowledged", target_type="validation_issue", target_id=issue.id,
                 after={"check": issue.check_name, "message": issue.message, "note": note})


def flag_figure(s: Session, ctx: Context, v: ReportVersion, fid: str | None, section_id: str | None, note: str) -> ValidationIssue:
    """A reviewer flags something; it blocks publishing until an admin resolves it."""
    if v.published_at is not None:
        raise ReportError("This version is published. Flag issues on a new draft.", 409)
    schema = v.schema_json or {}
    f = schema.get("figures", {}).get(fid) if fid else None
    if fid and f is None:
        raise ReportError("That figure doesn't exist in this version.", 404)
    issue = ValidationIssue(tenant_id=ctx.tenant_id, version_id=v.id, run_no=latest_run_no(s, v.id),
                            check_name="reviewer_flag", severity="blocking", fid=fid,
                            page=f["source"]["page"] if f else None, section_id=(f or {}).get("section_id") or section_id,
                            bbox=f["source"]["bbox"] if f else None,
                            message=f"Flagged by a reviewer: {note.strip()[:500]}", actual=f["raw"] if f else None)
    s.add(issue)
    s.add(FigureReview(tenant_id=ctx.tenant_id, version_id=v.id, fid=fid or f"section:{section_id}", action="flag",
                       note=note[:2000], user_id=ctx.user_id))
    audit.record(s, ctx, "figure.flagged", target_type="figure", target_id=f"{v.id}:{fid or section_id}",
                 after={"note": note[:500]})
    if v.status == "needs_review":
        v.status = "validation_issues"
    s.flush()
    number_items(s, v.id, issue.run_no, carry=False)
    return issue


def _save_schema(s: Session, ctx: Context, v: ReportVersion, schema: dict) -> None:
    """Save a person's review decisions without making them wait for a build after each one.

    A decision that changes nothing the page or the checks read (Confirm correct, an acknowledged
    note) is applied to the last run's findings at once: no rebuild. One that does (an edited
    value, Not a figure) is kept as a change waiting to be applied: the person goes on through
    the list, then applies every change together with one build (apply_changes)."""
    from app import validation
    from app.pipeline import _review_only_change
    before = v.schema_json
    v.schema_json = schema
    v.schema_sha256 = schema_sha256(schema)
    if before and v.bundle_sha256 and v.status != "processing" \
            and validation.checked_content_sha(before) == validation.checked_content_sha(schema) \
            and not changes_pending(v, before_sha=schema_sha256(before)) \
            and _review_only_change(s, ctx, v, v.bundle_sha256):
        return
    if v.status == "processing" or not v.bundle_sha256:
        # a build is running (or none made yet): the next build reads the new decisions
        enqueue_stage(s, ctx, v, "render")


def changes_pending(v: ReportVersion, *, before_sha: str | None = None) -> bool:
    """Whether review decisions are saved that the page and its checks don't have yet (an edited
    value, Not a figure), waiting for Apply changes."""
    if v.status == "processing" or v.published_at is not None or not v.validated_schema_sha256:
        return False
    return (before_sha or v.schema_sha256) != v.validated_schema_sha256


def apply_changes(s: Session, ctx: Context, v: ReportVersion) -> Job | None:
    """Build the page and run its checks once, with every waiting review decision in it."""
    _require_draft(v)
    if not changes_pending(v):
        return None
    job = enqueue_stage(s, ctx, v, "render")
    audit.record(s, ctx, "report.changes_applied", target_type="report_version", target_id=v.id,
                 after={"schema_sha256": v.schema_sha256})
    return job


# ------------------------------------------------------------------ publish / rollback


def publish(s: Session, ctx: Context, v: ReportVersion, *, confirm_reviewed: bool) -> ReportVersion:
    if not confirm_reviewed:
        raise ReportError("Tick the box to confirm you have reviewed the figures.")
    if v.published_at is not None:
        raise ReportError("This version is already published.", 409)
    if v.status == "processing":
        raise ReportError("This version is still processing.", 409)
    if v.status == "failed":
        raise ReportError("Processing failed for this version; it can't be published.", 409)
    if changes_pending(v):
        raise ReportError("Your changes to figures aren't on the page yet. Use Apply changes first.", 409)
    blocking = open_blocking(s, v.id)
    if blocking:
        raise ReportError(f"Publishing is blocked: {blocking} blocking validation issue(s) are open.", 409)
    if not (v.validated_schema_sha256 == v.schema_sha256 and v.validated_bundle_sha256 == v.bundle_sha256
            and v.schema_sha256 and v.bundle_sha256):
        raise ReportError("This version changed after it was validated. Wait for validation to finish.", 409)
    st = settings_for(s, ctx)
    # (The page itself always says the PDF filing is the official document.)
    if problem := disclaimer_problem(v, st):
        raise ReportError(problem, 409)
    report = s.get(Report, v.report_id)
    assert report is not None
    previous = report.live_version_id
    if previous:
        prev = s.get(ReportVersion, previous)
        if prev is not None:
            prev.status = "superseded"
    v.status, v.published_at, v.published_by, v.review_confirmed_by = "published", _now(), ctx.user_id, ctx.user_id
    report.live_version_id = v.id
    s.flush()
    audit.record(s, ctx, "report.published", target_type="report_version", target_id=v.id,
                 before={"live_version_id": str(previous) if previous else None},
                 after={"live_version_id": str(v.id), "version": v.version_no, "schema_sha256": v.schema_sha256,
                        "bundle_sha256": v.bundle_sha256, "source_sha256": v.source_sha256,
                        "review_confirmed": True})
    rebuild_site(s, ctx)
    return v


def delete_report(s: Session, ctx: Context, report: Report) -> None:
    """Hide a report from the workspace and, if it was live, from the public site.

    Published versions are immutable, so the rows stay. The audit log records who
    removed the report. The same period can be uploaded again afterwards.
    """
    was_live = report.live_version_id is not None
    audit.record(s, ctx, "report.deleted", target_type="report", target_id=report.id,
                 before={"company_name": report.company_name, "report_type": report.report_type,
                         "fiscal_year": report.fiscal_year, "period": report.period,
                         "live_version_id": str(report.live_version_id) if report.live_version_id else None})
    report.live_version_id = None
    report.deleted_at = _now()
    s.flush()
    if was_live:
        rebuild_site(s, ctx)


def rollback(s: Session, ctx: Context, report: Report, target: ReportVersion) -> None:
    if target.report_id != report.id or target.published_at is None:
        raise ReportError("You can only roll back to a version that was published before.", 409)
    if report.live_version_id == target.id:
        raise ReportError("That version is already live.", 409)
    cur = s.get(ReportVersion, report.live_version_id) if report.live_version_id else None
    if cur is not None:
        cur.status = "superseded"
    target.status = "published"
    before = str(report.live_version_id) if report.live_version_id else None
    report.live_version_id = target.id
    s.flush()
    audit.record(s, ctx, "report.rolled_back", target_type="report", target_id=report.id,
                 before={"live_version_id": before}, after={"live_version_id": str(target.id), "version": target.version_no})
    rebuild_site(s, ctx)


def new_draft_from(s: Session, ctx: Context, v: ReportVersion, *, design_only: bool = False) -> ReportVersion:
    """Copy a version's schema into a new draft (to edit figures or re-theme after publishing).
    `design_only`: it is made for a new design, so its checks can start from `v`'s findings."""
    if not v.schema_json:
        raise ReportError("This version has no schema to copy.", 409)
    no = (s.scalar(select(func.max(ReportVersion.version_no)).where(ReportVersion.report_id == v.report_id)) or 0) + 1
    schema = deepcopy(v.schema_json)
    schema["metadata"]["version"] = no
    nv = ReportVersion(tenant_id=ctx.tenant_id, report_id=v.report_id, version_no=no, source_file_id=v.source_file_id,
                       source_sha256=v.source_sha256, status="processing", stage="render",
                       created_from_version_id=v.id, extraction_key=v.extraction_key, schema_json=schema,
                       schema_sha256=schema_sha256(schema), created_by=ctx.user_id, build_mode=v.build_mode,
                       landing=v.landing, edition=v.edition)
    s.add(nv)
    s.flush()
    audit.record(s, ctx, "report.draft_created", target_type="report_version", target_id=nv.id,
                 after={"from_version": v.version_no, "version": no})
    enqueue_stage(s, ctx, nv, "render", design_only=design_only)
    return nv


# ------------------------------------------------------------------ public site build


def public_origin(s: Session, ctx: Context) -> tuple[str, bool]:
    """(origin, is_custom_domain). Custom domain once live, else the noindex preview host."""
    cfg = get_settings()
    d = s.scalars(select(Domain).where(Domain.status == "live")).first()
    if d is not None:
        return f"https://{d.hostname}", True
    tenant = s.get(Tenant, ctx.require_tenant())
    assert tenant is not None
    return cfg.preview_origin(tenant.slug), False


def _live_reports(s: Session) -> list[tuple[Report, ReportVersion]]:
    """The workspace's published reports with their live version, newest first: the order the
    public site lists them in (/archive/) and takes "Latest results" from."""
    live = []
    for r in s.scalars(select(Report).where(Report.deleted_at.is_(None), Report.live_version_id.is_not(None))).all():
        v = s.get(ReportVersion, r.live_version_id)
        if v is not None and v.bundle_key and v.schema_json:
            live.append((r, v))
    live.sort(key=lambda rv: _archive_order(rv[1].schema_json["metadata"], rv[1].published_at), reverse=True)
    return live


def unique_site_path(s: Session, report: Report, path: str) -> str:
    """A web address no other report of the workspace is shown or served at: `path`, or, when
    another report's live or newest version already has it (two PDFs that print nothing to tell
    them apart, both "/report/", or two of one title), the first of `path` numbered "-2", "-3", …
    ("/report-2/") that no other report has. A report keeps the address it was given on every
    later build while no other report has it (a "-2" stays "-2" when the first report goes).
    A published report keeps its live address whatever the new build reads (a report published
    before v2 at "/fy2026/q2/results/", or a corrected PDF printing another title): its public
    page, links to it and search engines' copies stay where they are.
    One build at a time per workspace decides (the lock lasts until the version is stored)."""
    s.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"site_path:{report.tenant_id}"})
    rows = s.execute(
        select(ReportVersion.report_id, ReportVersion.id, ReportVersion.version_no,
               ReportVersion.schema_json["metadata"], Report.live_version_id)
        .join(Report, Report.id == ReportVersion.report_id)
        .where(Report.deleted_at.is_(None), ReportVersion.schema_json.is_not(None))).all()
    newest: dict[uuid.UUID, int] = {}
    for rid, _vid, no, _m, _live in rows:
        newest[rid] = max(newest.get(rid, 0), no)
    taken: set[str] = set()
    mine: list[tuple[bool, str]] = []                # (this report's own addresses: its live one first)
    for rid, vid, no, m, live in rows:
        if m and (vid == live or no == newest[rid]):
            try:
                a = site.report_base_path(m)
            except (KeyError, TypeError):           # (a document without the fields an address needs)
                continue
            if rid == report.id:
                mine.append((vid != live, a))
            else:
                taken.add(a)
    live_address = next((a for draft, a in mine if not draft), None)
    if live_address and live_address not in taken:
        return live_address
    stem = path.rstrip("/")
    numbered = re.compile(re.escape(stem) + r"-([2-9]|[1-9]\d+)/")
    kept = [a for _, a in sorted(mine) if (a == path or numbered.fullmatch(a)) and a not in taken]
    if kept:
        return kept[0]
    if path not in taken:
        return path
    n = 2
    while f"{stem}-{n}/" in taken:
        n += 1
    return f"{stem}-{n}/"


def _archive_order(m: dict, published_at: datetime | None) -> tuple:
    return (m["fiscal_year"], _period_order(m["period"]), published_at.isoformat() if published_at else "")


def site_nav(s: Session, ctx: Context, report: Report, v: ReportVersion | None = None) -> dict:
    """What a report's previews show for the site's own navigation: "Latest results" is the
    report itself (the version `v` being previewed, else its newest), "Archive" lists the
    company's other published reports, newest first as on the live site (an empty list when
    there are none)."""
    origin, _ = public_origin(s, ctx)
    if v is None:
        v = s.scalars(select(ReportVersion).where(ReportVersion.report_id == report.id)
                      .order_by(ReportVersion.version_no.desc())).first()
    m = (v.schema_json or {}).get("metadata") if v else None
    named = docmeta.listing_labels(m) if m else (None, None)     # (as the PDF names it: docmeta)
    latest = {"report_id": str(report.id), "period_label": named[0], "type_label": named[1],
              "fiscal_year": m["fiscal_year"] if m else None, "period": m["period"] if m else None,
              "published": bool(v and v.published_at and report.live_version_id == v.id)}
    archive = []
    for r, lv in _live_reports(s):
        if r.id == report.id:
            continue
        lm = lv.schema_json["metadata"]
        lp, lt = docmeta.listing_labels(lm)
        archive.append({"report_id": str(r.id), "period_label": lp, "type_label": lt,
                        "fiscal_year": lm["fiscal_year"], "period": lm["period"],
                        "url": origin + report_path(site.report_base_path(lm)),
                        "published_at": lv.published_at.isoformat() if lv.published_at else None})
    return {"company": report.company_name, "latest": latest, "archive": archive}


def preview_archive(nav: dict, this_href: str) -> dict:
    """The archive page as it will read once this report is published, for a preview: the
    company's published reports (opening in a new tab) with this report in its place, marked."""
    me = nav["latest"]
    mine = {"path": this_href, "period_label": me["period_label"], "type_label": me["type_label"],
            "note": "This report" if me["published"] else "This report \u00b7 not published yet",
            "order": (me["fiscal_year"], _period_order(me["period"]), "~")}      # "~": after any date
    others = [{"path": a["url"], "period_label": a["period_label"], "type_label": a["type_label"], "new_tab": True,
               "order": (a["fiscal_year"], _period_order(a["period"]), a["published_at"] or "")} for a in nav["archive"]]
    reports = sorted(others + [mine], key=lambda e: e["order"], reverse=True)
    return {"company": nav["company"], "reports": reports,
            "more_note": None if others else "No earlier reports published yet."}


def manifest_missing_live(s: Session, manifest: dict | None) -> bool:
    """Whether a published report's page is missing from the site's manifest (so its address
    would answer "Not found" though the dashboard shows it live)."""
    paths = (manifest or {}).get("paths", {})
    return any(site.report_base_path(v.schema_json["metadata"]) not in paths for _, v in _live_reports(s))


def rebuild_site(s: Session, ctx: Context) -> dict:
    """Write site/manifest.json (path -> storage key) and the tenant index pages.

    One rebuild at a time per workspace (the lock lasts until the caller commits): two that
    overlapped — a publish and a settings save, say — could each read the live reports before
    the other committed, and the one written last dropped the other's report from the manifest.
    The report then read "Live" in the dashboard while its address answered "Not found"."""
    s.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"site_manifest:{ctx.require_tenant()}"})
    tenant = s.get(Tenant, ctx.require_tenant())
    assert tenant is not None
    st = settings_for(s, ctx)
    theme, _ = effective_theme(st)
    reports = s.scalars(select(Report).where(Report.deleted_at.is_(None),
                                             Report.live_version_id.is_not(None))).all()
    entries = []
    paths: dict[str, dict] = {}
    for r, v in _live_reports(s):
        m = v.schema_json["metadata"]
        base = site.report_base_path(m)
        files = json.loads(storage.get(ctx, v.bundle_key + "_files.json"))
        for rel in files:
            paths["/" + rel] = {"key": v.bundle_key + rel, "report_id": str(r.id), "version_id": str(v.id)}
            if rel.endswith("/index.html"):
                paths["/" + rel[: -len("index.html")]] = paths["/" + rel]
        from app import trial
        paths[base + "source.pdf"] = {"key": trial.download_key(ctx, v.source_sha256), "report_id": str(r.id),
                                      "version_id": str(v.id), "content_type": "application/pdf"}
        prefix = base.lstrip("/")
        # A long report is split into one page per section (<base><slug>/index.html); list those
        # real pages so the sitemap and other consumers point at what actually exists.
        section_pages = sorted("/" + rel[: -len("index.html")] for rel in files
                               if rel.startswith(prefix) and rel.endswith("/index.html")
                               and rel not in (prefix + "index.html", prefix + "overview/index.html"))
        lp, lt = docmeta.listing_labels(m)
        entries.append({"base": base, "period_label": lp, "type_label": lt,
                        "has_landing": (base.lstrip("/") + "overview/index.html") in files,
                        "sections": [sec["slug"] for sec in v.schema_json["sections"]],
                        "section_pages": section_pages,
                        "lastmod": v.published_at.date().isoformat() if v.published_at else None,
                        "sort": _archive_order(m, v.published_at),
                        "report_id": str(r.id)})
    company = reports[0].company_name if reports else tenant.name
    index_files = site.render_site_index(company, [dict(e) for e in entries], theme=theme,
                                         disclaimer=effective_disclaimer(st), robots_policy=st.robots_policy,
                                         logo_src=logo_src(theme))
    storage.put_many(ctx, [(SITE_INDEX_PREFIX + rel, data, "application/octet-stream") for rel, data in index_files.items()])
    for rel in index_files:
        paths["/" + rel] = {"key": SITE_INDEX_PREFIX + rel}
        if rel.endswith("index.html"):
            paths["/" + rel[: -len("index.html")]] = paths["/" + rel]
    if theme.get("logo") and theme["logo"].get("key"):
        paths["/assets/" + theme["logo"]["key"].split("/")[-1]] = {"key": theme["logo"]["key"]}
    manifest = {"generated_at": _now().isoformat(), "paths": paths,
                "latest": entries[0]["base"] if entries else None,
                "reports": [{k: e[k] for k in ("base", "period_label", "type_label", "report_id")} for e in entries]}
    storage.put(ctx, SITE_MANIFEST, json.dumps(manifest).encode(), "application/json")
    from app import search
    search.queue_indexnow(s, ctx, manifest["generated_at"])    # search engines hear what changed
    return manifest


def _period_order(p: str) -> int:
    return {"q1": 1, "h1": 2, "q2": 2, "q3": 3, "9m": 3, "q4": 4, "h2": 4, "fy": 5}[p]


# ------------------------------------------------------------------ listing helpers


STATUS_LABEL = {"processing": "Processing", "failed": "Failed", "needs_review": "Needs review",
                "validation_issues": "Validation issues", "published": "Live", "superseded": "Superseded"}


def report_status(report: Report, latest: ReportVersion | None) -> str:
    if latest is None:
        return "Processing"
    live_id = report.live_version_id
    if live_id is not None and latest.id != live_id and latest.status not in ("superseded",):
        return "Draft changes"
    if live_id is not None and latest.id == live_id:
        return "Live"
    return STATUS_LABEL.get(latest.status, latest.status)


def versions_for(s: Session, report_id: uuid.UUID) -> list[ReportVersion]:
    """Every version of one report, newest first, without the extracted document."""
    return list(s.scalars(
        select(ReportVersion).where(ReportVersion.report_id == report_id)
        .options(defer(ReportVersion.schema_json))
        .order_by(ReportVersion.version_no.desc())))


def latest_versions(s: Session) -> dict[uuid.UUID, ReportVersion]:
    """The newest version of each report in this tenant, without the extracted document.

    The home page only needs status and a summary. `schema_json` is the whole
    extraction (every figure and section) and is what made the list slow.
    """
    rows = s.scalars(
        select(ReportVersion)
        .options(defer(ReportVersion.schema_json))
        .distinct(ReportVersion.report_id)
        .order_by(ReportVersion.report_id, ReportVersion.version_no.desc())
    ).all()
    return {v.report_id: v for v in rows}


def decimal_str(v: Decimal) -> str:
    return format(v, "f")


def default_title(meta: dict) -> str:
    return (f"{period_label(meta['period'], meta['fiscal_year'], meta.get('fiscal_year_label'))} "
            f"{site.REPORT_TYPE_LABEL[meta['report_type']]}")

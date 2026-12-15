"""Pipeline stage handlers.

    extract  ->  render  ->  validate
    (text layer + OCR, schema)   (static bundle)   (all checks incl. rendered page)

Each stage reads its inputs from the version row + storage, writes its outputs, and
enqueues the next stage with an idempotency key derived from its inputs. Re-running
a stage with the same inputs produces the same outputs.
"""

from __future__ import annotations

import hashlib
import logging
import json
import uuid
from copy import deepcopy
from typing import Any, NoReturn

from sqlalchemy import insert, select, update

from app import audit, db, jobs, storage
from app.config import get_settings
from app.extraction import classify
from app.extraction.pdf import PdfError
from app.extraction.schema_builder import extract, schema_sha256
from app.jobs import UserFacingError, handler
from app.models import Report, ReportVersion, ValidationIssue
from app.render import site
from app.reports import (
    bundle_prefix,
    design_from_pdf,
    effective_disclaimer,
    effective_theme,
    enqueue_stage,
    extraction_key,
    fiscal_year_labels,
    latest_run_no,
    number_items,
    logo_src,
    settings_for,
    source_key,
    unique_site_path,
)
from app.tenancy import Context
from app import ai_check, ai_usage, validation
from app.code_version import code_version

log = logging.getLogger(__name__)


@handler("system.ping")
def ping(ctx: Context, payload: dict[str, Any]) -> dict[str, Any]:
    return {"tenant_id": str(ctx.tenant_id), "echo": payload.get("echo")}


def _version(s, payload) -> ReportVersion:
    v = s.get(ReportVersion, uuid.UUID(payload["version_id"]))
    if v is None:
        raise UserFacingError("This report version no longer exists.")
    return v


def _set_stage(ctx: Context, vid: uuid.UUID, stage: str) -> None:
    # Progress ticks every couple of seconds. Update only the stage columns so a
    # long report doesn't reload its whole extraction over the database link.
    with db.session(ctx) as s:
        s.execute(update(ReportVersion).where(ReportVersion.id == vid, ReportVersion.published_at.is_(None))
                  .values(status="processing", stage=stage))


def _fail(ctx: Context, vid: uuid.UUID, message: str) -> None:
    with db.session(ctx) as s:
        failed = s.execute(update(ReportVersion).where(ReportVersion.id == vid, ReportVersion.published_at.is_(None))
                           .values(status="failed", error_plain=message)).rowcount
    from app import ai_usage, notify
    if failed:
        ai_usage.refund_failed_build(ctx, vid)  # (free trial only: a failed build costs it nothing)
    notify.failed(ctx, vid, message)


def _llm_for(ctx: Context, version_id: uuid.UUID | None = None) -> classify.LlmCall | None:
    """Only when the tenant opted in AND a key is configured (PLAN D4), and the workspace
    hasn't used up its monthly AI credits. Every call is recorded in the AI usage ledger."""
    from app import ai_usage

    from app.reports import build_mode_of
    cfg = get_settings()
    if not cfg.anthropic_api_key:
        return None
    with db.session(ctx) as s:
        mode = build_mode_of(s, version_id) if version_id else None
        # The report's build option decides; a version from before options keeps the
        # workspace's old "LLM assist" setting.
        if mode in ("none", "layout") or (mode is None and not settings_for(s, ctx).llm_assist_enabled):
            return None
    if not ai_usage.can_run_automatic(ctx):
        return None

    def call(prompt: str, system: str | None = None, feature: str | None = None) -> str:
        import httpx

        r = httpx.post("https://api.anthropic.com/v1/messages", timeout=60, headers={
            "x-api-key": cfg.anthropic_api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": cfg.llm_model, "max_tokens": 1024, "system": system or
                  "You label the sections of a company's financial report so a web page can present each one "
                  "correctly (a results table, a highlights strip, a commentary block, and so on). For every "
                  "section you are given, pick the SINGLE best-fitting type from allowed_types based on its "
                  "heading and sample text; when nothing fits well, use \"other\". Reply with JSON only, exactly "
                  "{\"<id>\": \"<type>\"} for the ids provided — no commentary, no extra fields. Never output "
                  "numbers or dates, and never change, add to or quote the section's words.",
                  "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        body = r.json()
        usage = body.get("usage") or {}
        ai_usage.record(ctx, feature=feature or "section_labels", provider="anthropic", model=body.get("model") or cfg.llm_model,
                        input_tokens=int(usage.get("input_tokens") or 0),
                        output_tokens=int(usage.get("output_tokens") or 0), version_id=version_id)
        return "".join(b.get("text", "") for b in body.get("content", []))
    return call


# ------------------------------------------------------------------ extract


@handler("pipeline.extract")
def stage_extract(ctx: Context, payload: dict[str, Any]) -> dict[str, Any]:
    with db.session(ctx) as s:
        v = _version(s, payload)
        report = s.get(Report, v.report_id)
        assert report is not None
        vid, sha, version_no = v.id, v.source_sha256, v.version_no
        meta = {"company_name": report.company_name, "report_type": report.report_type,
                "fiscal_year": report.fiscal_year, "period": report.period, "currency": report.currency,
                "reporting_unit": report.reporting_unit, "version": version_no,
                "fiscal_year_label": fiscal_year_labels(s, [report.id]).get(report.id)}
        from app.models import SourceFile
        src = s.get(SourceFile, v.source_file_id)
        meta["filename"] = src.original_filename if src else None
    _set_stage(ctx, vid, "extract")
    pdf = storage.get(ctx, source_key(sha))
    v2: dict[str, Any] | None = None
    try:
        last = {"t": 0.0}

        def on_page(done: int, total: int) -> None:
            import time
            if done == total or time.monotonic() - last["t"] > 1.5:
                last["t"] = time.monotonic()
                _set_stage(ctx, vid, f"extract: reading page {done} of {total}")

        if get_settings().pipeline_v2:
            # v2 only: when it can't read the PDF the build stops with a plain message (never the
            # old reader instead)
            schema, artifact, v2 = _extract_v2(ctx, vid, sha, pdf, meta, on_page)
        else:
            # PIPELINE_V2 off: tests and development only (production never turns it off)
            schema, artifact = extract(pdf, meta, llm=_llm_for(ctx, vid), max_pages=get_settings().max_pages,
                                       progress=on_page)
    except PdfError as e:
        _fail(ctx, vid, str(e))
        raise UserFacingError(str(e)) from e
    storage.put(ctx, extraction_key(vid), json.dumps(artifact).encode(), "application/json")
    methods = sorted(set(schema["metadata"]["extraction"]["methods"].values()))
    with db.session(ctx) as s:
        v = s.get(ReportVersion, vid)
        assert v is not None
        m = schema.get("metadata") or {}
        own = s.get(Report, v.report_id)
        if m.get("site_path") and own is not None:
            # (an address another report of the workspace has would put two reports on one page)
            m["site_path"] = unique_site_path(s, own, m["site_path"])
        v.extraction_key = extraction_key(vid)
        v.schema_json = schema
        v.schema_sha256 = schema_sha256(schema)
        audit.record(s, ctx, "pipeline.extracted", target_type="report_version", target_id=vid,
                     after={"figures": len(schema["figures"]), "sections": len(schema["sections"]),
                            "methods": methods, "schema_sha256": v.schema_sha256, **({"v2": v2} if v2 else {})})
        report = s.get(Report, v.report_id)
        if report is not None:
            design_from_pdf(s, ctx, report, v.source_sha256, pdf)
        enqueue_stage(s, ctx, v, "render")
    return {"figures": len(schema["figures"]), "sections": len(schema["sections"]), "methods": methods,
            **({"pipeline": "v2", "v2": v2} if v2 else {})}


# What the person sees when v2 can't build a PDF (Step 1's "We couldn't process this PDF." box).
STOP_SCANNED = ("This PDF is a scan: its pages are images with no text. Only PDFs with real text can be "
                "turned into a web page for now.")
STOP_NO_CREDITS = "This month's pages are used up. Add pages in Usage or choose a bigger plan, then build again."
STOP_NOT_SET_UP = "AI reading isn't set up on this server yet."
STOP_RETRY = "We couldn't read this PDF right now. Please try again."


def _extract_v2(ctx: Context, vid: uuid.UUID, sha: str, pdf: bytes, meta: dict,
                on_page) -> tuple[dict, dict, dict]:
    """The v2 reading of the PDF (PIPELINE_V2): (schema, artifact, a short record). When v2 can't
    read it here the build stops with a plain message (UserFacingError, the version failed): a
    scanned PDF, the workspace's AI credits used up, no model key on the server, no page answered
    or a crash (those two: try again). No other reader builds it. The model's use goes in the AI
    usage ledger."""
    from app import ai_usage
    from app.v2 import build as v2build

    if not ai_usage.can_run_automatic(ctx):
        _v2_stop(ctx, vid, STOP_NO_CREDITS, "credits", "this month's AI credits are used up")
    images: list[tuple[str, bytes, str]] = []

    def put_image(name: str, data: bytes) -> None:
        key = v2build.image_key(sha, name)
        ext = name.rsplit(".", 1)[-1].lower()
        images.append((key, data, "image/png" if ext == "png" else "image/jpeg" if ext in ("jpg", "jpeg") else
                       "application/octet-stream"))

    def on_usage(u: dict) -> None:
        if u.get("calls") or u.get("errors"):
            ai_usage.record(ctx, feature=v2build.FEATURE, provider=u["provider"], model=u["model"],
                            input_tokens=u["tokens_in"], output_tokens=u["tokens_out"] + u["tokens_thinking"],
                            version_id=vid, ok=not u.get("errors"), seconds=u.get("seconds"))

    try:
        schema, artifact = v2build.extract_v2(pdf, meta, on_page, cache_dir=v2build.cache_dir_from_settings(),
                                              max_pages=get_settings().max_pages, put_image=put_image,
                                              on_usage=on_usage)
    except v2build.V2Scanned as e:
        _v2_stop(ctx, vid, STOP_SCANNED, "scanned", str(e))
    except v2build.V2NoProvider as e:
        log.error("v2 can't run: no model key is set on this server (GEMINI_API_KEY or GMI_API_KEY)")
        _v2_stop(ctx, vid, STOP_NOT_SET_UP, "no_key", str(e))
    except v2build.V2Unavailable as e:
        _v2_stop(ctx, vid, STOP_RETRY, "failed", str(e))
    except PdfError:
        raise
    except Exception as e:  # noqa: BLE001 - the person is told to try again; the log and audit have why
        log.exception("v2 reading failed for version %s", vid)
        import traceback
        _v2_stop(ctx, vid, STOP_RETRY, "crashed", f"{type(e).__name__}: {str(e)[:200]}",
                 trace="".join(traceback.format_exception(e))[-3000:])
    _set_stage(ctx, vid, "extract: saving pictures")
    # (always written: a file stored by an earlier build of the same PDF may be an older reading of it)
    storage.put_many(ctx, images)
    rec = artifact["v2"]
    record = {"timing": rec["timing"], "usage": rec["usage"], "failed_pages": rec["failed_pages"],
              "checks": {c["key"]: c["failed"] for c in rec["verify"].get("checks") or []},
              "images": len(images)}
    return schema, artifact, record


def _v2_stop(ctx: Context, vid: uuid.UUID, message: str, kind: str, reason: str, *,
             trace: str | None = None) -> NoReturn:
    """Stop the build: the version failed with `message` (shown in Step 1, where Try again starts
    it over), the job not retried by itself (each attempt would pay for the model again). The
    audit log keeps what happened."""
    log.warning("v2 build stopped for version %s (%s): %s", vid, kind, reason)
    with db.session(ctx) as s:
        audit.record(s, ctx, "pipeline.v2_stopped", target_type="report_version", target_id=vid,
                     after={"kind": kind, "reason": reason[:300], **({"traceback": trace} if trace else {})})
    _fail(ctx, vid, message)
    raise UserFacingError(message)


# ------------------------------------------------------------------ render


@handler("pipeline.render")
def stage_render(ctx: Context, payload: dict[str, Any]) -> dict[str, Any]:
    with db.session(ctx) as s:
        v = _version(s, payload)
        if v.published_at is not None:
            return {"skipped": "published"}
        if payload.get("schema_sha256") and payload["schema_sha256"] != v.schema_sha256:
            # A reviewer decided something else since this was queued; that newer job builds the page.
            return {"skipped": "superseded by a newer edit"}
        rendered_sha = v.schema_sha256
        report = s.get(Report, v.report_id)
        from app.reports import build_mode_of, landing_of
        build_mode = build_mode_of(s, v.id)
        landing = landing_of(s, v.id)
        from app.editions import edition_of
        edition = edition_of(s, v.id)
        st = settings_for(s, ctx)
        if report is not None:
            # (an older report saved with no design of its own: its PDF's, not the workspace's)
            design_from_pdf(s, ctx, report, v.source_sha256)
        theme, adjustments = effective_theme(st, report)
        disclaimer = effective_disclaimer(st)
        schema, vid, v_sha = v.schema_json, v.id, v.source_sha256
    snapshot = {"theme": theme, "contrast_adjustments": adjustments, "disclaimer": disclaimer}
    _set_stage(ctx, vid, "render")
    schema, rendered_sha = _with_chapter_names(ctx, vid, schema, v_sha, rendered_sha)
    pdf = storage.get(ctx, source_key(v_sha))
    last = {"t": 0.0}

    def on_page(done: int, total: int) -> None:
        import time
        if done == total or time.monotonic() - last["t"] > 1.5:
            last["t"] = time.monotonic()
            _set_stage(ctx, vid, f"render: building page {done} of {total}")

    from app.reports import pdf_page_key

    # The cover thumbnail for report lists: once per PDF (a re-render finds it stored).
    from app.reports import make_thumb, thumb_key
    try:
        if not storage.exists(ctx, thumb_key(v_sha)):
            storage.put(ctx, thumb_key(v_sha), make_thumb(pdf), "image/webp")
    except Exception:  # noqa: BLE001 - a missing thumbnail only shows a placeholder
        log.exception("thumbnail not stored")
    from app.v2 import build as v2build
    if v2build.is_v2(schema) and edition == "exact":
        # the exact edition: every PDF page as printed, its words as text over it (app.editions)
        try:
            files, page_map, how, rendered_sha = _render_exact(ctx, vid, schema, v_sha, pdf, theme=theme,
                                                               disclaimer=disclaimer, progress=on_page,
                                                               design_only=bool(payload.get("design_only")),
                                                               rendered_sha=rendered_sha)
        except Exception as e:  # noqa: BLE001 - said plainly, not retried: the same data fails the same way
            log.exception("exact render failed for version %s", vid)
            raise UserFacingError(f"The web page couldn't be drawn from this PDF ({type(e).__name__}). "
                                  "Use Try again, or contact support with this report.") from e
        return _store_bundle(ctx, vid, v_sha, rendered_sha, files, page_map, payload, snapshot=snapshot,
                             artwork=how, ai_note={"status": "exact"})
    if v2build.is_v2(schema):
        # v2: the document's typed blocks drawn by our templates; no AI layout, nothing kept to reuse
        try:
            files, page_map = _render_v2(ctx, vid, schema, v_sha, pdf, theme=theme, disclaimer=disclaimer)
        except Exception as e:  # noqa: BLE001 - said plainly, not retried: the same data fails the same way
            log.exception("v2 render failed for version %s", vid)
            raise UserFacingError(f"The web page couldn't be drawn from this PDF ({type(e).__name__}). "
                                  "Use Try again, or contact support with this report.") from e
        return _store_bundle(ctx, vid, v_sha, rendered_sha, files, page_map, payload, snapshot=snapshot,
                             artwork="v2", ai_note={"status": "v2"})
    # Design-led pages as web sections: AI layouts (cached per PDF, capped, metered). One model
    # call per page — the slowest render phase — so it reports progress to keep the bar moving.
    from app import page_layouts
    last_l = {"t": 0.0}

    def on_layout(done: int, total: int) -> None:
        import time
        if done == total or time.monotonic() - last_l["t"] > 1.5:
            last_l["t"] = time.monotonic()
            _set_stage(ctx, vid, f"render: laying out page {done} of {total}")

    # Drawing the pages is nearly all of a build, and the design plays no part in it: the pages
    # drawn last time from exactly this data, PDF and layouts are kept with the page files and
    # reused, so a change to the design only fills the templates again. Nor does a change to the
    # design ask the AI for layouts again: the ones the kept drawing was made with still fit it.
    from app import artwork_store
    prefix = bundle_prefix(vid)
    kept = artwork_store.read(ctx, prefix)
    layouts, key = None, None
    # how the AI layout went this time (page_layouts.layouts_for), kept with the build's job result
    ai_note: dict[str, Any] = {}
    if payload.get("design_only") and kept:
        theirs = artwork_store.layouts_of(kept)
        if site.artwork_key(schema, pdf, None, theirs) == kept.get("key"):
            layouts, key = theirs, kept["key"]
            ai_note = {"status": "kept", "ai_pages": sorted(theirs)}
    if layouts is None:
        # Without a kept drawing (a page built before drawings were kept), a design change still
        # asks the AI for nothing: the layouts already made for this PDF are the ones the page has.
        try:
            layouts = page_layouts.layouts_for(ctx, vid, v_sha, schema, pdf, mode=build_mode, progress=on_layout,
                                               cached_only=bool(payload.get("design_only")), outcome=ai_note)
        except Exception:  # noqa: BLE001 - layout help is optional: those pages keep their designed look
            log.exception("AI layouts unavailable")
            layouts = {}
            ai_note = {"status": "error", "ai_pages": []}
    if ai_note.get("status") in ("over_budget", "quota", "rejected", "busy"):
        # the whole report fell back to the built-in layout on purpose: said where it can be found
        with db.session(ctx) as s:
            audit.record(s, ctx, "pipeline.ai_layout_skipped", target_type="report_version", target_id=vid,
                         after={k: ai_note.get(k) for k in ("status", "reason", "reset_at", "need_credits",
                                                            "budget_credits", "asked")})
    memo = artwork_store.memo(ctx, prefix, kept, key or site.artwork_key(schema, pdf, None, layouts))
    reused = bool(memo)
    page_map: list[dict] = []
    files = site.render_report(schema, theme=theme, disclaimer=disclaimer, logo_src=logo_src(theme), pdf_bytes=pdf,
                               progress=on_page, layouts=layouts, landing=landing, memo=memo, page_map_sink=page_map,
                               exports=_exports(ctx))

    def keep_drawing() -> None:
        if not reused and memo.get("artwork"):
            try:
                artwork_store.save(ctx, prefix, memo, files, layouts)
            except Exception:  # noqa: BLE001 - without it the next design change only draws the pages again
                log.exception("drawn pages not kept")
    return _store_bundle(ctx, vid, v_sha, rendered_sha, files, page_map, payload, snapshot=snapshot,
                         artwork="reused" if reused else "drawn", ai_note=ai_note, after_files=keep_drawing)


def _with_chapter_names(ctx: Context, vid: uuid.UUID, schema: dict, v_sha: str,
                        rendered_sha: str | None) -> tuple[dict, str | None]:
    """(the document, its sha) with names for the chapters whose heading names nothing ("001"):
    written once by the model (v2build.name_chapters) and kept in the document, so the contents,
    the web pages' titles and addresses, and the checks of those pages all read the same names.
    Asked at most once per document (an empty answer is kept too); not asked once the workspace's
    AI credits are used up, or with no model set up (the contents then use the chapter's first
    heading that names something)."""
    from app.v2 import build as v2build
    if not v2build.is_v2(schema) or "chapter_names" in schema:
        return schema, rendered_sha
    names: dict[str, str] = {}
    if v2build.chapters_to_name(schema) and ai_usage.can_run_automatic(ctx):
        _set_stage(ctx, vid, "render: naming the chapters")
        try:
            names, u = v2build.name_chapters(schema, v_sha)
            if u.get("calls"):
                ai_usage.record(ctx, feature="chapters", provider=u["provider"], model=u["model"],
                                input_tokens=u["in"], output_tokens=u["out"], version_id=vid)
        except Exception:  # noqa: BLE001 - names are a nicety: the page is built without them
            log.exception("chapter names not written for version %s", vid)
    # (kept even when empty: the document has been through naming once, so it isn't asked again
    # and refresh_chapter_names doesn't rebuild it again; the contents then fall back to the
    # chapter's first heading that names something)
    named = {**schema, "chapter_names": names}
    with db.session(ctx) as s:
        cur = s.get(ReportVersion, vid)
        if cur is None or cur.schema_sha256 != rendered_sha:
            return schema, rendered_sha      # an edit arrived meanwhile: its own build names them
        cur.schema_json = named
        cur.schema_sha256 = schema_sha256(named)
        return named, cur.schema_sha256


def _render_v2(ctx: Context, vid: uuid.UUID, schema: dict, v_sha: str, pdf: bytes, *, theme: dict,
               disclaimer: str | None) -> tuple[dict[str, bytes], list[dict]]:
    """The v2 web edition, with the PDF's own picture files (stored once per PDF by extract)."""
    from app.v2 import build as v2build
    _set_stage(ctx, vid, "render: drawing the sections")
    images: dict[str, bytes] = {}
    for k in v2build.picture_keys(schema):
        try:
            images[k] = storage.get(ctx, v2build.image_key(v_sha, k.rsplit("/", 1)[-1]))
        except Exception:  # noqa: BLE001 - a picture not stored: the page shows its caption only
            log.warning("v2 picture %s not stored for version %s", k, vid)
    from app import trial
    return v2build.render_v2(schema, theme=theme, disclaimer=disclaimer, logo_src=logo_src(theme), images=images,
                             pdf_bytes=pdf, pieces=_stored_pieces(ctx, vid), locked=trial.locked_pages(pdf),
                             exports=_exports(ctx))


def _exports(ctx: Context) -> bool:
    """The workspace's plan includes the Markdown, JSON and CSV copies of its reports (app.plans)."""
    from app import plans
    with db.session(ctx) as s:
        return plans.tenant_has(s, ctx.require_tenant(), "data_exports")


EXACT_DRAWING = "_exact.json"     # the drawn pages, kept with the bundle (never published) for reuse


def _render_exact(ctx: Context, vid: uuid.UUID, schema: dict, v_sha: str, pdf: bytes, *, theme: dict,
                  disclaimer: str | None, progress=None, design_only: bool = False, rendered_sha: str | None = None
                  ) -> tuple[dict[str, bytes], list[dict], str, str | None]:
    """(files, page map, "reused" | "drawn", the document's sha) of the exact edition (the sha changes
    when its chapters are named: _with_exact_chapter_names). Drawing the pages is nearly all
    of the work and the design plays no part in it: the pages drawn last time from the same PDF and
    figures are kept with the bundle, so a design change only fills the template again."""
    from app import trial
    from app.render import site_exact
    prefix = bundle_prefix(vid)
    key = site_exact.drawing_key(schema, v_sha)
    base = site.report_base_path(schema["metadata"]).lstrip("/")
    drawn = None
    try:
        kept = json.loads(storage.get(ctx, prefix + EXACT_DRAWING))
        if kept.get("key") == key:
            got = storage.get_many(ctx, [prefix + base + n for n in kept["art"]])
            drawn = (kept["parts"], {n: got[prefix + base + n] for n in kept["art"]}, kept["menu"])
    except Exception:  # noqa: BLE001 - nothing kept (a first build), or not readable: draw the pages
        drawn = None
    how = "reused" if drawn is not None else "drawn"
    if drawn is None:
        _set_stage(ctx, vid, "render: drawing the pages")
        drawn = site_exact.draw_pages(schema, pdf, progress=progress, max_pages=get_settings().max_pages)
    schema, rendered_sha = _with_exact_chapter_names(ctx, vid, schema, v_sha, rendered_sha, pdf, drawn[2])
    files = site_exact.render_report_exact(schema, theme=theme, disclaimer=disclaimer, logo_src=logo_src(theme),
                                           pdf_bytes=pdf, locked=trial.locked_pages(pdf), drawn=drawn)
    if how == "drawn":
        parts, art, menu = drawn
        art = {n: d for n, d in art.items() if not n.endswith("-print.webp")}
        try:
            # (the art itself is stored with the bundle's files: only its names are kept here)
            storage.put(ctx, prefix + EXACT_DRAWING, json.dumps({"key": key, "parts": parts, "menu": menu,
                                                                 "art": sorted(art)}).encode(), "application/json")
        except Exception:  # noqa: BLE001 - without it the next design change draws the pages again
            log.exception("exact drawing not kept for version %s", vid)
    return files, site_exact.page_map(schema), how, rendered_sha


def _with_exact_chapter_names(ctx: Context, vid: uuid.UUID, schema: dict, v_sha: str, rendered_sha: str | None,
                              pdf: bytes, menu: list[dict]) -> tuple[dict, str | None]:
    """The exact edition's chapters come from the PDF itself (its bookmarks, else its contents
    page), whose titles are often only numbers ("001"): each such chapter is named by the model
    from what its first pages print, once per document, and kept in chapter_names (keyed by
    site_exact.chapter_key; NAMED_MARK says it was done, even when nothing came back)."""
    from app.render import site_exact
    from app.v2 import build as v2build
    have = schema.get("chapter_names") or {}
    if site_exact.NAMED_MARK in have:
        return schema, rendered_sha
    names: dict[str, str] = {}
    try:
        todo = [c for c in site_exact.chapters_to_name(schema, pdf, menu) if c["id"] not in have]
        if todo and ai_usage.can_run_automatic(ctx):
            _set_stage(ctx, vid, "render: naming the chapters")
            names, u = v2build.name_chapters(schema, v_sha, todo=todo)
            if u.get("calls"):
                ai_usage.record(ctx, feature="chapters", provider=u["provider"], model=u["model"],
                                input_tokens=u["in"], output_tokens=u["out"], version_id=vid)
    except Exception:  # noqa: BLE001 - names are a nicety: the page is built with the PDF's own titles
        log.exception("exact chapter names not written for version %s", vid)
    named = {**schema, "chapter_names": {**have, **names, site_exact.NAMED_MARK: ""}}
    with db.session(ctx) as s:
        cur = s.get(ReportVersion, vid)
        if cur is None or cur.schema_sha256 != rendered_sha:
            return schema, rendered_sha      # an edit arrived meanwhile: its own build names them
        cur.schema_json = named
        cur.schema_sha256 = schema_sha256(named)
        return named, cur.schema_sha256


def _stored_pieces(ctx: Context, vid: uuid.UUID) -> list[dict] | None:
    """The labelled pages with their pieces, from the version's extraction artifact (charts and
    diagrams are cut from their pages with them)."""
    from app.v2 import build as v2build
    with db.session(ctx) as s:
        v = s.get(ReportVersion, vid)
        key = v.extraction_key if v is not None else None
    if not key:
        return None
    try:
        return v2build.stored_pieces(json.loads(storage.get(ctx, key)))
    except Exception:  # noqa: BLE001 - without them charts are drawn from their data
        log.exception("v2 pieces not read for version %s", vid)
        return None


def _store_bundle(ctx: Context, vid: uuid.UUID, v_sha: str, rendered_sha: str | None, files: dict[str, bytes],
                  page_map: list[dict], payload: dict[str, Any], *, snapshot: dict, artwork: str, ai_note: dict,
                  after_files=None) -> dict[str, Any]:
    """Store a rendered bundle (only the files that changed), then queue the checks.
    `after_files()` runs once every file is stored, before the checks are queued."""
    prefix = bundle_prefix(vid)
    with db.session(ctx) as s:
        cur = s.get(ReportVersion, vid)
        if cur is not None and cur.schema_sha256 != rendered_sha:
            # An edit arrived while this ran: its own render (queued) supersedes this one.
            return {"skipped": "superseded by a newer edit"}
    # A re-render (a confirmed figure, a new theme) changes few files: upload only those.
    # _hashes.json records what is stored; anything missing from it is uploaded.
    hashes = {rel: hashlib.sha256(data).hexdigest() for rel, data in files.items()}
    try:
        stored = json.loads(storage.get(ctx, prefix + "_hashes.json"))
    except Exception:  # noqa: BLE001 - first render of this version
        stored = {}
    todo = [(prefix + rel, data, site.content_type(rel)) for rel, data in files.items() if stored.get(rel) != hashes[rel]]
    done = {"n": 0, "t": 0.0}

    def saved(_key: str) -> None:
        import time
        done["n"] += 1
        if done["n"] == len(todo) or time.monotonic() - done["t"] > 1.5:
            done["t"] = time.monotonic()
            _set_stage(ctx, vid, f"render: saving file {done['n']} of {len(todo)}")
    storage.put_many(ctx, todo, on_done=saved)
    # Where each PDF page went (for the page check and the Extracted data tab): kept with the
    # bundle, but not one of its files, so it is never published.
    storage.put(ctx, prefix + "_pages.json", json.dumps(page_map).encode(), "application/json")
    # The file list goes last: its presence means the whole bundle is stored.
    storage.put(ctx, prefix + "_hashes.json", json.dumps(hashes).encode(), "application/json")
    storage.put(ctx, prefix + "_files.json", json.dumps(sorted(files)).encode(), "application/json")
    if after_files:
        after_files()
    bsha = site.bundle_sha256(files)
    with db.session(ctx) as s:
        v = s.get(ReportVersion, vid)
        assert v is not None
        if v.schema_sha256 != rendered_sha:
            return {"skipped": "superseded by a newer edit"}
        v.bundle_key, v.bundle_sha256 = prefix, bsha
        v.theme_snapshot = snapshot
        if _review_only_change(s, ctx, v, bsha):
            return {"files": len(files), "bundle_sha256": bsha, "artwork": artwork, "checks": "reused",
                    "ai_layout": ai_note}
        enqueue_stage(s, ctx, v, "validate", design_only=bool(payload.get("design_only")))
        # The review screen's as-printed page images: off the critical path (it renders a
        # page on demand until they're stored).
        jobs.enqueue(s, ctx, "pipeline.page_images", {"version_id": str(vid)},
                     idempotency_key=f"page_images:{v_sha}", max_attempts=2)
    return {"files": len(files), "bundle_sha256": bsha, "artwork": artwork, "ai_layout": ai_note}


@handler("pipeline.page_images")
def stage_page_images(ctx: Context, payload: dict[str, Any]) -> dict[str, Any]:
    """Each PDF page as printed, for side-by-side review. Keyed by the PDF's hash, so a
    re-run or a new version of the same PDF reuses them."""
    from app.render.pages import BG_SCALE, webp
    from app.reports import pdf_page_key
    import pymupdf
    from PIL import Image

    with db.session(ctx) as s:
        v = _version(s, payload)
        sha = v.source_sha256
    pdf = storage.get(ctx, source_key(sha))
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    count = doc.page_count
    up = storage.Uploader(ctx)
    try:
        for n in range(1, count + 1):
            pix = doc[n - 1].get_pixmap(matrix=pymupdf.Matrix(BG_SCALE, BG_SCALE), alpha=False)
            up.put(pdf_page_key(sha, n), webp(Image.frombytes("RGB", (pix.width, pix.height), pix.samples)), "image/webp")
    finally:
        doc.close()
        up.finish()
    return {"pages": count}


def _review_only_change(s, ctx: Context, v: ReportVersion, bsha: str) -> bool:
    """After a person confirms figures, the checks would find exactly what they found last
    time when neither what they read (the schema minus review decisions) nor the rendered
    page changed. Then: apply the decisions to the last run's findings and finish — no
    minutes-long re-run of every check on a 400-page report."""
    prev = v.validation_summary or {}
    if not (prev.get("checked_content_sha") and prev.get("bundle_sha") == bsha and v.schema_json
            and prev["checked_content_sha"] == validation.checked_content_sha(v.schema_json)):
        return False
    run = latest_run_no(s, v.id)
    rows = s.scalars(select(ValidationIssue).where(ValidationIssue.version_id == v.id,
                                                    ValidationIssue.run_no == run)).all()
    found = [validation.Issue(r.check_name, r.severity, r.message, r.fid, r.page, r.section_id, r.bbox,
                              r.expected, r.actual, r.status, r.resolution) for r in rows]
    # Exactly what a full run applies after its checks: people's decisions, then the AI's.
    validation.apply_reviews(found, v.schema_json)
    # (stored findings may already carry the AI's note from an earlier pass: never add it twice)
    ai_check.apply_confirmations([i for i in found if "AI reading" not in i.message], v.schema_json)
    for r, i in zip(rows, found):
        if r.status == "open" and i.status != "open":
            r.status, r.resolution = i.status, i.resolution
        if (r.severity, r.message) != (i.severity, i.message):
            r.severity, r.message = i.severity, i.message
    # The checks' own results (what each confirmed, the agent bar) are unchanged; what is still
    # open on each check card is not, after the decisions just applied.
    summary = {**validation.summarize(v.schema_json, found),
               "agents": validation.with_open_counts(prev.get("agents"), validation.figure_states_of(v.schema_json, found)["by_check"]),
               "consensus": prev.get("consensus"), "unconfirmed_fids": prev.get("unconfirmed_fids"),
               "checked_content_sha": prev["checked_content_sha"], "bundle_sha": bsha,
               "checks_code": prev.get("checks_code"),
               **{k: prev[k] for k in ("web_page", "second_read") if k in prev}}
    v.validation_summary = summary
    v.validated_schema_sha256, v.validated_bundle_sha256 = v.schema_sha256, bsha
    v.status = "validation_issues" if summary["blocking"] else "needs_review"
    v.stage = "done"
    audit.record(s, ctx, "pipeline.validated", target_type="report_version", target_id=v.id,
                 after={"run": run, "reused_checks": True,
                        **{k: summary[k] for k in ("figures_checked", "passed", "warnings", "blocking")}})
    return True


# ------------------------------------------------------------------ validate


def stored_page_map(ctx: Context, bundle_key: str | None) -> list[dict] | None:
    """Where each PDF page went on the web page, as the page build recorded it; None for a
    page built before it was recorded."""
    if not bundle_key:
        return None
    try:
        return json.loads(storage.get(ctx, bundle_key + "_pages.json"))
    except Exception:  # noqa: BLE001 - not recorded for this build
        return None


@handler("pipeline.validate")
def stage_validate(ctx: Context, payload: dict[str, Any]) -> dict[str, Any]:
    with db.session(ctx) as s:
        v = _version(s, payload)
        if v.published_at is not None:
            return {"skipped": "published"}
        vid, schema, sha, bundle_key, bsha, sch_sha = v.id, v.schema_json, v.source_sha256, v.bundle_key, v.bundle_sha256, v.schema_sha256
        ext_key = v.extraction_key
        kept = _kept_findings(s, v) if payload.get("design_only") else None
        from app.editions import edition_of
        edition = edition_of(s, v.id)
    _set_stage(ctx, vid, "validate")
    first = storage.get_many(ctx, [source_key(sha), ext_key, bundle_key + "_files.json"])
    pdf, artifact = first[source_key(sha)], json.loads(first[ext_key])
    names = json.loads(first[bundle_key + "_files.json"])
    got = storage.get_many(ctx, [bundle_key + n for n in names])
    files = {n: got[bundle_key + n] for n in names}
    page_map = stored_page_map(ctx, bundle_key)
    from app.v2 import build as v2build
    layout_notes: list = []
    if v2build.is_v2(schema):
        # v2: today's checks on the document's text-layer figures, the web page check on every figure
        # it shows, and the v2 checks' findings as review items (every check runs: they are quick)
        try:
            issues, summary = v2build.validate_v2(
                schema, pdf, artifact, files, threshold=get_settings().ocr_confidence_threshold, edition=edition,
                progress=lambda name, n: _set_stage(ctx, vid, f"validate: {name} ({n} of {len(validation.AGENTS) - 1})"))
        except Exception as e:  # noqa: BLE001 - said plainly, not retried: the same data fails the same way
            log.exception("v2 checks failed for version %s", vid)
            raise UserFacingError(f"The checks couldn't run on this PDF's web page ({type(e).__name__}). "
                                  "Use Try again, or contact support with this report.") from e
        layout_notes = summary.pop("layout_notes", [])
        validation.apply_reviews(issues, schema)
        ai_check.apply_confirmations(issues, schema)
        kept = None
    elif kept:
        found, prior = kept
        issues, summary = validation.run_page_checks(
            schema, pdf, artifact, files, kept=found, agents=prior["agents"],
            page_map=page_map,
            progress=lambda name, n: _set_stage(ctx, vid, f"validate: {name} ({n} of {len(validation.PAGE_CHECKS)})"))
        summary["consensus"] = prior["consensus"]
        # The checks that confirm figures didn't run again, and their data didn't change: the
        # figures none of them confirmed are the same ones.
        summary["unconfirmed_fids"] = prior["unconfirmed_fids"]
        validation.apply_reviews(issues, schema)
        # (kept findings may already carry the AI's note: never add it twice)
        ai_check.apply_confirmations([i for i in issues if "AI reading" not in i.message], schema)
    else:
        issues, summary = validation.run_all(
            schema, pdf, artifact, files, threshold=get_settings().ocr_confidence_threshold,
            progress=lambda name, n: _set_stage(ctx, vid, f"validate: {name} ({n} of {len(validation.AGENTS) - 1})"),
            page_map=page_map)
        validation.apply_reviews(issues, schema)
        ai_check.apply_confirmations(issues, schema)
    summary = {**validation.summarize(schema, issues),
               "agents": validation.with_open_counts(summary["agents"], validation.figure_states_of(schema, issues)["by_check"]),
               "consensus": summary["consensus"], "unconfirmed_fids": summary["unconfirmed_fids"],
               "checked_content_sha": validation.checked_content_sha(schema), "bundle_sha": bsha, "checks_code": code_version(),
               **{k: summary[k] for k in ("web_page", "second_read") if k in summary}}
    with db.session(ctx) as s:
        v = s.get(ReportVersion, vid)
        assert v is not None
        if v.schema_sha256 != sch_sha or v.bundle_sha256 != bsha:
            return {"skipped": "stale: a newer edit is being processed"}
        run = latest_run_no(s, vid) + 1
        # Reviewer flags stay open across runs until an admin resolves them.
        flags = s.scalars(select(ValidationIssue).where(ValidationIssue.version_id == vid,
                                                        ValidationIssue.check_name == "reviewer_flag",
                                                        ValidationIssue.status == "open")).all()
        # One multi-row INSERT per ~1000 issues, not one round trip each: a 400-page report
        # has ~2,000 issues, and a far-away database turned row-by-row into minutes.
        if issues:
            s.execute(insert(ValidationIssue), [dict(
                tenant_id=ctx.tenant_id, version_id=vid, run_no=run, check_name=i.check, severity=i.severity,
                fid=i.fid, page=i.page, section_id=i.section_id, bbox=i.bbox, message=i.message,
                expected=i.expected, actual=i.actual, status=i.status, resolution=i.resolution) for i in issues])
        for fl in flags:
            fl.run_no = run
        number_items(s, vid, run)
        for fl in flags:
            summary["blocking"] += 1
            summary.setdefault("by_check", {})["reviewer_flag"] = summary["by_check"].get("reviewer_flag", 0) + 1
        v.validation_summary = summary
        v.validated_schema_sha256, v.validated_bundle_sha256 = sch_sha, bsha
        v.status = "validation_issues" if summary["blocking"] else "needs_review"
        v.stage = "done"
        if v2build.is_v2(schema) and layout_notes:
            # where figures' text lies against their areas: details for whoever looks into a page
            audit.record(s, ctx, "pipeline.v2_layout_notes", target_type="report_version", target_id=vid,
                         after={"notes": layout_notes[:200]})
        audit.record(s, ctx, "pipeline.validated", target_type="report_version", target_id=vid,
                     after={"run": run, **({"page_checks_only": True} if kept else {}),
                            **{k: summary[k] for k in ("figures_checked", "passed", "warnings", "blocking")}})
        if summary["blocking"]:
            _maybe_auto_ai_check(s, ctx, v, issues, schema)
        from app import notify
        notify.build_finished(s, ctx, v, run=run, blocking=summary["blocking"])
    return {**summary, "checks": "page checks only"} if kept else summary


def _kept_findings(s, v: ReportVersion) -> tuple[list, dict] | None:
    """After a change to the design alone, the findings of the checks that don't read the web
    page still hold when nothing they read has changed since they ran: the same data (minus
    review decisions, which are applied afresh), checked by the same build of the app. They come
    from this version's last run or, for a new draft made to re-design a live page, from the
    version it was copied from. None: run every check."""
    content = validation.checked_content_sha(v.schema_json)
    source = v
    if not v.validation_summary and v.created_from_version_id:
        source = s.get(ReportVersion, v.created_from_version_id)
        if source is None or not source.schema_json:
            return None
        theirs = deepcopy(source.schema_json)      # a copy differs only in its version number
        theirs["metadata"]["version"] = v.schema_json["metadata"]["version"]
        if validation.checked_content_sha(theirs) != content:
            return None
        content = validation.checked_content_sha(source.schema_json)
    prior = source.validation_summary or {}
    if not (prior.get("checks_code") == code_version() and prior.get("checked_content_sha") == content
            and prior.get("agents") and prior.get("consensus") is not None and "unconfirmed_fids" in prior):
        return None
    rows = s.scalars(select(ValidationIssue).where(ValidationIssue.version_id == source.id,
                                                    ValidationIssue.run_no == latest_run_no(s, source.id))).all()
    # Open again, as a fresh run finds them; people's decisions are then applied as in any run.
    # Reviewer flags aren't findings of a check: they carry over on their own.
    found = [validation.Issue(r.check_name, r.severity, r.message, r.fid, r.page, r.section_id, r.bbox,
                              r.expected, r.actual, "open", None)
             for r in rows if r.check_name not in validation.PAGE_CHECKS and r.check_name != "reviewer_flag"]
    return found, prior


def _maybe_auto_ai_check(s, ctx: Context, v: ReportVersion, issues: list, schema: dict) -> None:
    """When OCR isn't sure (numbers read from images), let the AI take a look —
    automatically, once per version, on as many flagged figures as fit in
    AI_AUTO_CHECK_MAX_CREDITS (figures read from images first), within the workspace's
    monthly AI limit. The rest stay a button press with its estimate."""
    from app import ai_usage
    cfg = get_settings()
    from app import build_modes
    from app.reports import build_mode_of
    cap = build_modes.caps(build_mode_of(s, v.id), 0)["check"]      # only "Use AI to build the page"
    if cap <= 0 or not cfg.gemini_api_key or v.published_at is not None:
        return
    fids = ai_check.eligible([{"fid": i.fid, "check": i.check, "severity": i.severity, "status": i.status}
                              for i in issues], schema)
    if not fids:
        return
    try:
        allowance = ai_usage.allowance(ctx)
        if allowance["available"] is not None:          # the month's credits left plus bought ones
            cap = min(cap, allowance["available"])
    except Exception:  # noqa: BLE001 - the stage re-checks the limit anyway
        pass
    n = ai_check.items_within(cap, len(fids))
    if n <= 0:
        return
    est = ai_check.estimate(n)
    try:
        ai_usage.check(ctx, est["credits"])
    except ai_usage.LimitReached:
        return
    job = jobs.enqueue(s, ctx, "pipeline.ai_check", {"version_id": str(v.id), "max_items": n, "automatic": True},
                       idempotency_key=f"ai_check_auto:{v.id}", max_attempts=1)
    if job.version_id is None:
        job.version_id = v.id
        audit.record(s, ctx, "report.ai_check_requested", target_type="report_version", target_id=v.id,
                     after={**est, "automatic": True, "cap_credits": cap, "flagged": len(fids)})


def mark_failed_versions() -> None:  # pragma: no cover - hook for operators
    pass


# ------------------------------------------------------------------ AI double-check (opt-in)


@handler("pipeline.ai_check")
def stage_ai_check(ctx: Context, payload: dict[str, Any]) -> dict[str, Any]:
    """Runs only when an admin asked for it after seeing the estimate. Reads the flagged
    figures' crops, records each outcome on the figure, then re-renders and re-checks."""
    from app.reports import _save_schema

    if not get_settings().gemini_api_key:
        raise UserFacingError("AI double-check isn't set up on this platform (no Gemini key).")
    with db.session(ctx) as s:
        v = _version(s, payload)
        if v.published_at is not None:
            return {"skipped": "published"}
        run = latest_run_no(s, v.id)
        issues = s.scalars(select(ValidationIssue).where(ValidationIssue.version_id == v.id,
                                                          ValidationIssue.run_no == run)).all()
        schema = json.loads(json.dumps(v.schema_json))
        fids = ai_check.eligible(issues, schema)
        if payload.get("max_items"):
            fids = fids[:int(payload["max_items"])]
        sha, vid, read_sha = v.source_sha256, v.id, v.schema_sha256
    if not fids:
        return {"items": 0}
    from app import ai_usage
    try:                                   # re-checked here: others may have spent since the click
        ai_usage.check(ctx, ai_check.estimate(len(fids))["credits"])
    except ai_usage.LimitReached as e:
        raise UserFacingError(e.message) from e
    pdf = storage.get(ctx, source_key(sha))
    model = get_settings().gemini_model

    def spent(tin: int, tout: int) -> None:
        ai_usage.record(ctx, feature="ai_check", provider="gemini", model=model,
                        input_tokens=tin, output_tokens=tout, version_id=vid)

    page_before = json.loads(json.dumps(ai_check.without_readings(schema)))    # a copy the run can't touch
    try:
        out = ai_check.run(schema, pdf, fids, ai_check.transport(), on_usage=spent)
    except ai_check.ProviderRejected as e:
        raise UserFacingError(str(e)) from e
    page_changed = ai_check.without_readings(schema) != page_before
    with db.session(ctx) as s:
        v = s.get(ReportVersion, vid)
        assert v is not None
        rebuilt = page_changed or not _ai_readings_only(s, ctx, v, schema, read_sha)
        if rebuilt:
            _save_schema(s, ctx, v, schema)
        result = {"items": len(fids), "confirmed": out.confirmed, "disagreed": out.disagreed,
                  "input_tokens": out.input_tokens, "output_tokens": out.output_tokens,
                  "usd": out.usd, "credits": out.credits, "model": get_settings().gemini_model,
                  "page_rebuilt": rebuilt}
        audit.record(s, ctx, "report.ai_check", target_type="report_version", target_id=vid, after=result)
    return result


def _ai_readings_only(s, ctx: Context, v: ReportVersion, schema: dict, read_sha: str | None) -> bool:
    """Records AI readings that left the web page as it was, without building the page again
    (minutes on a long report): the page already built is the page of this schema, and the
    last run's findings get the AI's confirmations exactly as after a rebuild with unchanged
    files (_review_only_change). Only when the version is settled — not processing, and still
    the schema the readings were made on, checked against the page now stored. Otherwise
    nothing is changed and the caller rebuilds as before."""
    if (v.published_at is not None or v.status == "processing" or v.schema_sha256 != read_sha
            or not v.bundle_sha256 or v.validated_schema_sha256 != read_sha
            or v.validated_bundle_sha256 != v.bundle_sha256):
        return False
    old_json, old_sha = v.schema_json, v.schema_sha256
    v.schema_json, v.schema_sha256 = schema, schema_sha256(schema)
    if _review_only_change(s, ctx, v, v.bundle_sha256):
        return True
    v.schema_json, v.schema_sha256 = old_json, old_sha
    return False


# ------------------------------------------------------------------ chapter names for earlier builds

NAMES_REFRESH_PER_TICK = 3


@jobs.periodic(300)
def refresh_chapter_names() -> int:
    """A draft whose web page was built before chapters were named (its contents may say "001";
    an exact edition's, before its own chapters were named) is built again once, so its contents, web page titles and addresses get real names
    (_with_chapter_names). Only unpublished versions that are done processing; a few per tick.
    Reviews are kept: the page is rebuilt and re-checked, as after Apply changes."""
    from sqlalchemy import and_, or_
    from sqlalchemy import text as sql_text

    from app.editions import edition_of
    from app.render.site_exact import NAMED_MARK
    from app.reports import enqueue_stage
    from app.tenancy import system_context, worker_context
    from app.v2 import build as v2build
    with db.session(system_context()) as s:
        rows = s.execute(select(ReportVersion.id, ReportVersion.tenant_id).where(
            ReportVersion.published_at.is_(None), ReportVersion.bundle_sha256.is_not(None),
            ReportVersion.status.in_(("needs_review", "validation_issues")),
            ReportVersion.schema_json["schema_version"].astext == "2.0",
            or_(~ReportVersion.schema_json.has_key("chapter_names"),   # noqa: W601 - JSONB ?, not dict.has_key
                and_(sql_text("coalesce(report_versions.edition, 'web') = 'exact'"),
                     ~ReportVersion.schema_json["chapter_names"].has_key(NAMED_MARK))),   # noqa: W601
        ).order_by(ReportVersion.created_at.desc()).limit(NAMES_REFRESH_PER_TICK)).all()
    n = 0
    for vid, tid in rows:
        ctx = worker_context(tid)
        try:
            with db.session(ctx) as s:
                v = s.scalars(select(ReportVersion).where(ReportVersion.id == vid)
                              .with_for_update(skip_locked=True)).first()
                names = (v.schema_json or {}).get("chapter_names") if v is not None else None
                if v is None or v.status not in ("needs_review", "validation_issues") or v.published_at is not None \
                        or not v2build.is_v2(v.schema_json) \
                        or (names is not None and (NAMED_MARK in names or edition_of(s, vid) != "exact")):
                    continue
                enqueue_stage(s, ctx, v, "render", force=True)
                audit.record(s, ctx, "pipeline.chapter_names_refresh", target_type="report_version", target_id=vid,
                             after={"reason": "built before chapters were named"})
                n += 1
        except Exception:  # noqa: BLE001 - tried again next tick
            log.exception("chapter names refresh not queued for version %s", vid)
    return n

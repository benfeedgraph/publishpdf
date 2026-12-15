"""The free trial: what a workspace on the Free plan may do, and when it is asked to upgrade.

A workspace's trial starts when it is made (tenants.trial_started_at). While it is on the Free
plan (settings TRIAL_*):

- it may upload for TRIAL_DAYS days; after that, new uploads need a plan (published sites stay up);
- at most TRIAL_DAILY_PDFS PDFs in any 24 hours;
- only the first TRIAL_PAGES pages of a PDF are built. The version's source is a PDF of those
  pages (so every stage reads, checks and charges for those pages only), and the PDF people
  download is those pages followed by the rest blurred, each with a note to upgrade
  (locked_key). The web page ends with a blurred "locked pages" notice (site_v2);
- its AI credits are TRIAL_CREDITS for the whole trial (app.ai_usage counts them from the
  trial's start instead of the calendar month).

Every refusal is a ReportError with field="upgrade": the dashboard answers it with its plans.
TRIAL_ENABLED=false turns all of this off; the Free plan is then 50 AI credits a month.
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text

from app.config import get_settings

UPGRADE_FIELD = "upgrade"
# Written into a trial build PDF's keywords: "publishpdf-trial:<pages built>/<pages in the PDF>".
_MARK = "publishpdf-trial:"


def enabled() -> bool:
    return bool(get_settings().trial_enabled)


def applies(plan: str | None) -> bool:
    """The trial rules apply to a workspace on this plan."""
    from app import plans
    return enabled() and (plan or plans.DEFAULT_PLAN) == plans.DEFAULT_PLAN


def status(s, tenant_id) -> dict[str, Any] | None:
    """The workspace's trial as the dashboard shows it, or None when the trial rules don't apply
    (a paid plan, or the trial switched off). `s`: a session in the workspace's context."""
    cfg = get_settings()
    row = s.execute(text("SELECT plan, trial_started_at, now() AS now FROM tenants WHERE id = :t"),
                    {"t": tenant_id}).one()
    if not applies(row.plan):
        return None
    # PDFs uploaded: a draft made from another version (a design change, an edit after
    # publishing) is not a new PDF, and a build that failed doesn't use up a PDF.
    recent = s.execute(text("""SELECT created_at FROM report_versions
                               WHERE tenant_id = :t AND created_at > now() - interval '24 hours'
                                 AND created_from_version_id IS NULL AND status <> 'failed'
                               ORDER BY created_at"""), {"t": tenant_id}).scalars().all()
    ends = row.trial_started_at + timedelta(days=cfg.trial_days)
    ended = row.now >= ends
    full = len(recent) >= cfg.trial_daily_pdfs
    next_upload = recent[len(recent) - cfg.trial_daily_pdfs] + timedelta(hours=24) if full else None
    left = max(0.0, (ends - row.now).total_seconds())
    return {"started_at": row.trial_started_at.isoformat(), "ends_at": ends.isoformat(), "ended": ended,
            "days": cfg.trial_days, "days_left": 0 if ended else max(1, int(-(-left // 86400))),
            "daily_pdfs": cfg.trial_daily_pdfs, "pdfs_today": min(len(recent), cfg.trial_daily_pdfs),
            "next_upload_at": next_upload.isoformat() if next_upload else None,
            "pages": cfg.trial_pages, "credits": cfg.trial_credits}


def check_upload(s, ctx) -> dict[str, Any] | None:
    """Refuse a new upload the trial doesn't allow (ReportError, field "upgrade"); else the
    trial's status (None: no trial rules apply)."""
    from app.reports import ReportError
    st = status(s, ctx.require_tenant())
    if st is None:
        return None
    if st["ended"]:
        raise ReportError(f"Your {st['days']}-day free trial has ended. Choose a plan to upload and convert "
                          "more PDFs. Your published pages stay online.", 402, field=UPGRADE_FIELD)
    if st["pdfs_today"] >= st["daily_pdfs"]:
        when = datetime.fromisoformat(st["next_upload_at"]).strftime("%d %b, %H:%M UTC")
        raise ReportError(f"The free trial converts up to {st['daily_pdfs']} PDFs a day. You can upload again "
                          f"after {when}, or choose a plan to convert more now.", 402, field=UPGRADE_FIELD)
    return st


# ------------------------------------------------------------------ the trial's PDFs


def locked_key(sha: str) -> str:
    """Where the PDF people download for a trial build is kept: the pages built, then the rest
    blurred. Beside the build PDF's own source key (app.reports.source_key)."""
    return f"sources/{sha}.locked.pdf"


def locked_pages(pdf_bytes: bytes | None) -> dict[str, int] | None:
    """{"from_page", "page_count"} for a trial build PDF (pages from_page..page_count of the
    original are locked), else None."""
    if not pdf_bytes:
        return None
    import pymupdf
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            kw = (doc.metadata or {}).get("keywords") or ""
        finally:
            doc.close()
    except Exception:  # noqa: BLE001 - not a trial PDF as far as anyone can tell
        return None
    if _MARK not in kw:
        return None
    try:
        built, total = (int(x) for x in kw.split(_MARK, 1)[1].split()[0].split("/"))
    except ValueError:
        return None
    return {"from_page": built + 1, "page_count": total} if total > built else None


def cut(data: bytes, pages: int) -> tuple[bytes, bytes]:
    """(the build PDF: the first `pages` pages, marked as a trial build; the PDF to download:
    those pages, then every later page blurred under a note to upgrade)."""
    import pymupdf
    from PIL import Image, ImageFilter

    src = pymupdf.open(stream=data, filetype="pdf")
    try:
        total = src.page_count
        build = pymupdf.open()
        build.insert_pdf(src, from_page=0, to_page=pages - 1)
        meta = {k: v for k, v in (src.metadata or {}).items() if k in ("title", "author", "subject", "creator")}
        build.set_metadata({**meta, "keywords": f"{_MARK}{pages}/{total}"})
        build_bytes = build.tobytes(garbage=3, deflate=True)

        locked = pymupdf.open(stream=build_bytes, filetype="pdf")
        for n in range(pages, total):
            page = src[n]
            rect = page.rect
            pix = page.get_pixmap(dpi=40)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            img = img.filter(ImageFilter.GaussianBlur(radius=4))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=55)
            out = locked.new_page(width=rect.width, height=rect.height)
            out.insert_image(out.rect, stream=buf.getvalue())
            w = min(rect.width - 40, 380)
            box = pymupdf.Rect((rect.width - w) / 2, rect.height / 2 - 52, (rect.width + w) / 2, rect.height / 2 + 52)
            out.draw_rect(box, color=(0.86, 0.86, 0.9), fill=(1, 1, 1), radius=0.08, width=0.8)
            out.insert_textbox(box + (16, 18, -16, -10),
                               f"Page {n + 1} is locked on the free trial\n\nUpgrade PublishPDF to convert all "
                               f"{total} pages of this report.",
                               fontsize=11, fontname="helv", align=pymupdf.TEXT_ALIGN_CENTER, color=(0.15, 0.15, 0.2))
        locked.set_metadata(meta)
        locked_bytes = locked.tobytes(garbage=3, deflate=True)
        build.close()
        locked.close()
    finally:
        src.close()
    return build_bytes, locked_bytes


def limit_source(s, ctx, src):
    """The source a trial upload is built from: the PDF itself when it is short enough, else a
    PDF of its first TRIAL_PAGES pages (its locked download stored beside it). A paid plan, or no
    trial: the PDF itself."""
    from app import storage
    from app.reports import source_key, store_source
    row = s.execute(text("SELECT plan FROM tenants WHERE id = :t"), {"t": ctx.require_tenant()}).one()
    pages = get_settings().trial_pages
    if not applies(row.plan) or not src.page_count or src.page_count <= pages:
        return src
    build, locked = cut(storage.get(ctx, source_key(src.sha256)), pages)
    out = store_source(s, ctx, build, src.original_filename)
    storage.put(ctx, locked_key(out.sha256), locked, "application/pdf")
    return out


def download_key(ctx, sha: str) -> str:
    """The PDF to hand out for a version's source: its locked copy for a trial build, else the
    source itself."""
    from app import storage
    from app.reports import source_key
    key = locked_key(sha)
    try:
        return key if storage.exists(ctx, key) else source_key(sha)
    except Exception:  # noqa: BLE001 - the source is always there to fall back on
        return source_key(sha)

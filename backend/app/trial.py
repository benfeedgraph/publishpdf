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
    recent = s.execute(text("""SELECT created_at FROM report_versions
                               WHERE tenant_id = :t AND created_at > now() - interval '24 hours'
                               ORDER BY created_at"""), {"t": tenant_id}).scalars().all()
    ends = row.trial_started_at + timedelta(days=cfg.trial_days)
    ended = row.now >= ends
    full = len(recent) >= cfg.trial_daily_pdfs
    next_upload = recent[len(recent) - cfg.trial_daily_pdfs] + timedelta(hours=24) if full else None
    left = max(0.0, (ends - row.now).total_seconds())
    return {"started_at": row.trial_started_at.isoformat(), "ends_at": ends.isoformat(), "ended": ended,
            "days": cfg.trial_days, "days_left": 0 if ended else max(1, int(-(-left // 86400))),
            "daily_pdfs": cfg.trial_daily_pdfs, "pdfs_today": len(recent),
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
        raise ReportError(f"Your free period is over. Your {st['days']}-day free trial has ended. Choose a plan "
                          "to upload and convert more PDFs. Your published pages stay online.", 402,
                          field=UPGRADE_FIELD)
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


# The locked pages' note, in PublishPDF's own colours (as the web page's: site_v2.LOCKED_CSS).
LOCK_BRAND, LOCK_SOFT, LOCK_BORDER, LOCK_INK = ((98, 70, 234), (238, 234, 254), (224, 217, 253), (23, 19, 46))


def _rgb(c: tuple[int, int, int], over: tuple[int, int, int] | None = None, alpha: float = 1.0) -> tuple[float, ...]:
    """A colour as PDF drawing takes it (0..1), optionally `alpha` of it over another."""
    under = over or c
    return tuple((alpha * a + (1 - alpha) * b) / 255 for a, b in zip(c, under))


def _text_height(page, text: str, font: str, size: float, width: float) -> float:
    """The height `text` takes at `size` in a box `width` wide, wrapped as insert_textbox wraps it
    (set on a shape that is never committed: nothing is drawn)."""
    import pymupdf
    tall = 10_000.0
    return tall - page.new_shape().insert_textbox(pymupdf.Rect(0, 0, width, tall), text, fontname=font, fontsize=size)


def _lock_note(page, number: int, total: int) -> None:
    """The note on a locked page: a lavender card centred on the blurred page, a padlock on a
    brand-coloured disc at its top, then which page is locked and what converts it. The card is
    at most 380pt wide (narrower on a narrow page, its words wrapped) and as tall as its words; on
    a page too small for it (under 260pt wide, or short) the whole note is drawn smaller to fit."""
    import pymupdf

    rect = page.rect
    title = f"Page {number} is locked on the free trial"
    note = f"Upgrade PublishPDF to convert all {total} pages of this report."
    # the card at full size, in points: padding, the padlock's disc, the title, the note
    pad, side, disc, gap = 18, 16, 40, 12
    w = max(220.0, min(rect.width - 40, 380.0))
    head_h = _text_height(page, title, "hebo", 12, w - 2 * side - 1)
    note_h = _text_height(page, note, "helv", 10.5, w - 2 * side - 1)
    h = pad + disc + gap + head_h + 4 + note_h + pad
    margin = min(20.0, rect.width / 20, rect.height / 20)
    k = min(1.0, (rect.width - 2 * margin) / w, (rect.height - 2 * margin) / h)
    if k <= 0:
        return
    x0, y0 = rect.x0 + (rect.width - w * k) / 2, rect.y0 + (rect.height - h * k) / 2
    box = pymupdf.Rect(x0, y0, x0 + w * k, y0 + h * k)
    page.draw_rect(box, color=_rgb(LOCK_BORDER), fill=_rgb(LOCK_SOFT), radius=0.08, width=k)

    brand, white = _rgb(LOCK_BRAND), (1, 1, 1)
    cx, cy = box.x0 + box.width / 2, box.y0 + (pad + disc / 2) * k

    def at(dx: float, dy: float) -> tuple[float, float]:
        return cx + dx * k, cy + dy * k

    lock = page.new_shape()
    lock.draw_circle((cx, cy), disc / 2 * k)
    lock.finish(color=None, fill=brand)
    # the shackle: an arch whose legs stand on the body
    lock.draw_line(at(-5.5, -1), at(-5.5, -7.5))
    lock.draw_curve(at(-5.5, -7.5), at(-5.5, -13), at(0, -13))
    lock.draw_curve(at(0, -13), at(5.5, -13), at(5.5, -7.5))
    lock.draw_line(at(5.5, -7.5), at(5.5, -1))
    lock.finish(color=white, width=2.6 * k, lineCap=1, closePath=False)
    lock.draw_rect(pymupdf.Rect(at(-9, -2), at(9, 12)), radius=0.22)
    lock.finish(color=None, fill=white)
    # the keyhole
    lock.draw_circle(at(0, 3.8), 2.1 * k)
    lock.finish(color=None, fill=brand)
    lock.draw_rect(pymupdf.Rect(at(-0.9, 4.5), at(0.9, 8.6)))
    lock.finish(color=None, fill=brand)
    lock.commit()

    def put(y: float, height: float, text: str, font: str, size: float, color) -> None:
        area = pymupdf.Rect(box.x0 + side * k, y, box.x1 - side * k, y + height * k)
        size *= k
        # (measured to fit at this size; should rounding still say no, a little smaller)
        while page.insert_textbox(area, text, fontsize=size, fontname=font, color=color,
                                  align=pymupdf.TEXT_ALIGN_CENTER) < 0 and size > 1:
            size *= 0.9

    y = box.y0 + (pad + disc + gap) * k
    put(y, head_h + 2, title, "hebo", 12, _rgb(LOCK_INK))
    put(y + (head_h + 4) * k, note_h + 2, note, "helv", 10.5, _rgb(LOCK_INK, LOCK_SOFT, 0.75))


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
            _lock_note(out, n + 1, total)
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

"""How long a build will take, said before it starts ("about 6 minutes: you can close this page").

A build is three stages, each roughly a fixed start-up plus time per PDF page: reading the PDF
(one model call per page, a few at once), drawing the web page, and the checks. The time per
page is this workspace's own recent builds when there are enough of them (the median, so one
slow build doesn't skew it), else the defaults below. Queue waits aren't counted: the live
progress screen takes over once the build starts.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timedelta, timezone
from typing import Any

# seconds: (start-up, per page) for each stage, when the workspace has no history yet
DEFAULTS: dict[str, tuple[float, float]] = {
    "extract": (20.0, 6.0),
    "render": (10.0, 0.6),
    "render_exact": (10.0, 0.4),
    "validate": (15.0, 1.5),
}
HISTORY_DAYS = 30
MIN_SAMPLES = 3
STAGES = {"read": ("extract", "render", "validate"), "rebuild": ("render", "validate")}


def _per_page_history(s, kind: str) -> float | None:
    """The median seconds per page of this workspace's recent finished jobs of one kind."""
    from sqlalchemy import select
    from app.models import Job, ReportVersion
    since = datetime.now(timezone.utc) - timedelta(days=HISTORY_DAYS)
    try:
        with s.begin_nested():
            rows = s.execute(select(Job.started_at, Job.finished_at, ReportVersion.schema_json["metadata"]["source_pdf"]["page_count"])
                             .join(ReportVersion, ReportVersion.id == Job.version_id)
                             .where(Job.kind == f"pipeline.{kind}", Job.status == "succeeded",
                                    Job.started_at.is_not(None), Job.finished_at.is_not(None), Job.created_at >= since)
                             .order_by(Job.created_at.desc()).limit(40)).all()
    except Exception:  # noqa: BLE001 - no history to go by: the defaults
        return None
    per = []
    for started, finished, pages in rows:
        try:
            n = int(pages or 0)
        except (TypeError, ValueError):
            continue
        secs = (finished - started).total_seconds()
        if n > 0 and secs > 0:
            per.append(secs / n)
    return statistics.median(per) if len(per) >= MIN_SAMPLES else None


def estimate(s, page_count: int, *, edition: str = "web", what: str = "read") -> dict[str, Any]:
    """{"seconds", "minutes", "label"}: about how long reading, building and checking a PDF of
    `page_count` pages takes (`what` "read"), or building and checking it again ("rebuild")."""
    total = 0.0
    for stage in STAGES[what]:
        key = "render_exact" if stage == "render" and edition == "exact" else stage
        start, per_page = DEFAULTS[key]
        seen = _per_page_history(s, stage) if s is not None else None
        total += start + (seen if seen is not None else per_page) * max(1, page_count)
    seconds = int(round(total))
    return {"seconds": seconds, "minutes": max(1, round(seconds / 60)), "label": label(seconds)}


def label(seconds: float) -> str:
    """"Under a minute", "About 4 minutes", "About 1 hour 10 minutes": never an exact countdown."""
    if seconds < 60:
        return "Under a minute"
    mins = round(seconds / 60)
    if mins < 60:
        return f"About {mins} minute{'s' if mins != 1 else ''}"
    h, m = divmod(mins, 60)
    return f"About {h} hour{'s' if h != 1 else ''}" + (f" {m} minutes" if m >= 5 else "")

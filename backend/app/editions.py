"""How a report's web page looks — chosen per report at upload, alongside its build option.

  web    The page rebuilt as web content: headings, text, tables and charts drawn by the site's
         templates, in the PDF's order (render/site_v2.py). The default.
  exact  Exact PDF look: every PDF page shown as printed, its words laid over it as real text
         you can select, search and copy (render/site_exact.py). A long report is split into a
         web page per chapter with a sidebar.

Both are read from the same extraction and pass the same checks; only the drawing differs, so
switching an unpublished version from one to the other only builds its page again.
"""

from __future__ import annotations

import uuid
from typing import Any

EDITIONS = ("web", "exact")
DEFAULT = "web"

OPTIONS: tuple[dict[str, str], ...] = (
    {"key": "web", "title": "Web page",
     "description": "Rebuilt as a web page: text, tables and charts that fit any screen."},
    {"key": "exact", "title": "Exact PDF look",
     "description": "Every page looks exactly like the PDF, with real text you can select and search. "
                    "Long reports get a page per chapter with a sidebar."},
)


def validate(edition: str | None) -> str:
    if edition is None:
        return DEFAULT
    if edition not in EDITIONS:
        raise ValueError(f"unknown edition {edition!r}")
    return edition


def options() -> dict[str, Any]:
    return {"default": DEFAULT, "options": [dict(o) for o in OPTIONS]}


def edition_of(s, version_id: uuid.UUID) -> str:
    """A version's edition: 'web' for one made before editions existed — also 'web', not a
    failure, while migration 0019 hasn't been applied yet."""
    from sqlalchemy import text as sql_text
    from sqlalchemy.exc import DBAPIError
    try:
        with s.begin_nested():
            got = s.scalar(sql_text("SELECT edition FROM report_versions WHERE id = :id"), {"id": version_id})
    except DBAPIError:
        return DEFAULT
    return got if got in EDITIONS else DEFAULT

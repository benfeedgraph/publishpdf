"""Readable names for dashboard addresses: /{workspace}/reports/{report}/{step}.

A workspace's slug (tenants.slug) is the first part of every dashboard address (and of its
preview site); a report's slug (reports.slug) is unique among the workspace's reports. Both
are made from a name once and kept: a later change of name never changes an address.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

# The first part of a dashboard address that is a page of the app, not a workspace (the routes
# in frontend/src/App.tsx, the API and preview sites the dashboard's domain forwards, and the
# dashboard's own static folders). A workspace is never given one of these. "demo" is the shared
# demo account's own workspace (made directly by auth.sign_in_demo, not through these rules): a
# customer's workspace never gets it, or the demo would join it and its plan rules would apply.
RESERVED_WORKSPACE_SLUGS = frozenset({
    "admin", "api", "app", "assets", "auth", "brand", "demo", "en-us", "healthz", "invite", "login", "logout",
    "mfa", "pricing", "signup", "sites", "static", "t",
})

_UUID = re.compile(r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}")
WORKSPACE_SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,48}[a-z0-9])?")
REPORT_SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,78}[a-z0-9])?")


def slugify(text: str | None, max_len: int = 40) -> str:
    """'Hindustan Unilever Ltd.' -> 'hindustan-unilever-ltd'; accents dropped, '' if nothing is left."""
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:max_len].strip("-")


def looks_like_uuid(slug: str | None) -> bool:
    return bool(slug) and bool(_UUID.fullmatch(slug.lower()))


def workspace_slug_ok(slug: str | None) -> bool:
    """A workspace slug that reads as a name: the right shape, not an app page, not an id."""
    return (bool(slug) and bool(WORKSPACE_SLUG.fullmatch(slug)) and slug not in RESERVED_WORKSPACE_SLUGS
            and not looks_like_uuid(slug))


def unique(base: str, taken: Callable[[str], bool], max_len: int) -> str:
    """`base`, or `base-2`, `base-3`... : the first that `taken` says is free."""
    slug, n = base, 1
    while taken(slug):
        n += 1
        tail = f"-{n}"
        slug = base[:max_len - len(tail)].rstrip("-") + tail
    return slug


def workspace_slug(name: str | None, taken: Callable[[str], bool]) -> str:
    """A free workspace slug made from its name ('workspace' when the name has no letters)."""
    base = slugify(name, 40) or "workspace"
    if not workspace_slug_ok(base):
        base = f"{base}-workspace"[:40].strip("-") if base in RESERVED_WORKSPACE_SLUGS else "workspace"
    return unique(base, lambda s: s in RESERVED_WORKSPACE_SLUGS or taken(s), 40)


def report_title(period_label: str, report_type: str) -> str:
    """The report's name as the dashboard heads it: 'Q2 FY2026' + 'quarterly results'."""
    return f"{period_label} {report_type.replace('_', ' ')}"


def report_slug(title: str, taken: Callable[[str], bool]) -> str:
    """A slug unique among the workspace's reports: 'q2-fy2026-quarterly-results', '-2' on a clash."""
    return unique(slugify(title, 80) or "report", taken, 80)

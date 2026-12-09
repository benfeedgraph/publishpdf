"""Search visibility: which workspace sites search engines may index, the platform's own
robots.txt and sitemap.xml, and telling search engines (IndexNow) when a site's pages change.

A workspace's site is indexable on
  - its own domain, once that domain is live (the owner proved the domain is theirs), or
  - the platform address (<platform>/sites/<slug>/) while it has no live domain, when the
    workspace is on a paid plan and isn't the shared demo workspace. A free or demo workspace's
    site there stays out of search (noindex): anyone can sign up for free and publish any PDF.
Drafts are never served on a site, so only published reports are ever indexed.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import text

from app import db, jobs, storage
from app.config import get_settings
from app.tenancy import Context, system_context

log = logging.getLogger(__name__)

PAID_PLANS = ("starter", "pro", "enterprise")
INDEXNOW_SENT = "site/indexnow-sent.json"     # what IndexNow was last told, per workspace
INDEXNOW_MAX_URLS = 10_000                    # IndexNow's limit for one request


# ------------------------------------------------------------------ who is indexable


def _demo_email() -> str:
    from app.security.auth import DEMO_EMAIL
    return DEMO_EMAIL


def searchable_on_platform(s, tenant_id) -> bool:
    """A workspace's site may be indexed at the platform address: an active workspace on a paid
    plan (a paid month not yet ended, or a plan a platform admin assigned), not the demo one."""
    row = s.execute(text(
        "SELECT t.status, t.plan, t.plan_paid_through, "
        "EXISTS (SELECT 1 FROM memberships m JOIN users u ON u.id = m.user_id "
        "        WHERE m.tenant_id = t.id AND lower(u.email) = :demo) AS demo "
        "FROM tenants t WHERE t.id = :t"), {"t": tenant_id, "demo": _demo_email()}).first()
    if row is None or row.status != "active" or row.demo or row.plan not in PAID_PLANS:
        return False
    return row.plan_paid_through is None or row.plan_paid_through > datetime.now(timezone.utc)


def public_origin(s, tenant_id, slug: str) -> tuple[str, bool]:
    """(the site's canonical origin, whether search engines may index it)."""
    live = s.execute(text("SELECT hostname FROM domains WHERE tenant_id = :t AND status = 'live' LIMIT 1"),
                     {"t": tenant_id}).scalar()
    if live:
        return f"https://{live}", True
    return get_settings().preview_origin(slug), searchable_on_platform(s, tenant_id)


def _platform_sites(s) -> list[dict[str, Any]]:
    """The workspaces indexable at the platform address that have something published:
    slug, robots policy and when a report was last published there."""
    rows = s.execute(text(
        "SELECT t.id, t.slug, coalesce(st.robots_policy, 'allow_all') AS policy, max(v.published_at) AS lastmod "
        "FROM tenants t "
        "JOIN reports r ON r.tenant_id = t.id AND r.deleted_at IS NULL AND r.live_version_id IS NOT NULL "
        "JOIN report_versions v ON v.id = r.live_version_id "
        "LEFT JOIN tenant_settings st ON st.tenant_id = t.id "
        "WHERE t.status = 'active' "
        "AND NOT EXISTS (SELECT 1 FROM domains d WHERE d.tenant_id = t.id AND d.status = 'live') "
        "GROUP BY t.id, t.slug, st.robots_policy ORDER BY t.slug")).all()
    cfg = get_settings()
    return [{"slug": r.slug, "policy": r.policy, "lastmod": r.lastmod} for r in rows
            if _on_platform_host(cfg.preview_origin(r.slug)) and searchable_on_platform(s, r.id)]


def _on_platform_host(origin: str) -> bool:
    """A site served on the platform's own domain (/sites/<slug>/): only those can be named in its
    robots.txt and sitemap index (a preview host of its own, in local development, can't)."""
    return urlsplit(origin).netloc == urlsplit(get_settings().dashboard_url).netloc


# ------------------------------------------------------------------ the platform's own files


def platform_robots_txt() -> str:
    """robots.txt for the platform domain: the home page and the indexable workspace sites are
    open, the API is not, and each workspace's AI-crawler choice holds on its own site. A crawler
    follows only the most specific group naming it, so each of those groups repeats the rules
    for everyone."""
    from app.render.site import AI_ANSWER_BOTS, AI_TRAINING_BOTS
    cfg = get_settings()
    with db.session(system_context()) as s:
        sites = _platform_sites(s)
    base = "Allow: /\nDisallow: /api/\n"
    blocked: dict[str, list[str]] = {}
    for site in sites:
        bots = AI_TRAINING_BOTS if site["policy"] == "search_and_answer" else \
            AI_TRAINING_BOTS + AI_ANSWER_BOTS if site["policy"] == "block_ai" else []
        path = urlsplit(cfg.preview_origin(site["slug"])).path.rstrip("/") + "/"
        for bot in bots:
            blocked.setdefault(bot, []).append(path)
    groups = [f"User-agent: *\n{base}"]
    groups += [f"User-agent: {bot}\n{base}" + "".join(f"Disallow: {p}\n" for p in paths)
               for bot, paths in blocked.items()]
    return "\n".join(groups) + f"\nSitemap: {cfg.dashboard_url}/sitemap.xml\n"


def platform_sitemap_xml() -> str:
    """The platform's sitemap index: its own pages, then each indexable workspace site's sitemap."""
    cfg = get_settings()
    with db.session(system_context()) as s:
        sites = _platform_sites(s)
    items = [f"<sitemap><loc>{html.escape(cfg.dashboard_url)}/sitemap-pages.xml</loc></sitemap>"]
    for site in sites:
        lm = f"<lastmod>{site['lastmod'].date().isoformat()}</lastmod>" if site["lastmod"] else ""
        items.append(f"<sitemap><loc>{html.escape(cfg.preview_origin(site['slug']))}/sitemap.xml</loc>{lm}</sitemap>")
    return ('<?xml version="1.0" encoding="UTF-8"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + "".join(items) + "</sitemapindex>\n")


# ------------------------------------------------------------------ IndexNow


def indexnow_key(origin: str) -> str:
    """The site's IndexNow key, derived from the server's secret (nothing to store): served at
    <origin>/<key>.txt, which proves to the search engine that the site sent the list."""
    return hmac.new(get_settings().app_secret_key.encode(), f"indexnow:{origin}".encode(),
                    hashlib.sha256).hexdigest()[:32]


_RESERVED_SUFFIXES = (".localhost", ".test", ".local", ".invalid", ".example", ".internal")


def _public_address(origin: str) -> bool:
    """Only real https addresses are sent to search engines (never a laptop's or a test host)."""
    parts = urlsplit(origin)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or "." not in host or host == "localhost" or host.endswith(_RESERVED_SUFFIXES):
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        return True


def queue_indexnow(s, ctx: Context, generated_at: str) -> None:
    """After a site rebuild: tell search engines what changed, in the background."""
    if get_settings().indexnow_on:
        jobs.enqueue(s, ctx, "site.indexnow", {"generated_at": generated_at},
                     idempotency_key=f"indexnow:{generated_at}", max_attempts=3)


def _sitemap_urls(xml: str) -> dict[str, str]:
    return {html.unescape(loc): lm for loc, lm in
            re.findall(r"<url><loc>([^<]+)</loc>(?:<lastmod>([^<]+)</lastmod>)?</url>", xml)}


def _post(url: str, body: dict) -> int:
    import httpx
    return httpx.post(url, json=body, timeout=20, headers={"Content-Type": "application/json; charset=utf-8"}).status_code


@jobs.handler("site.indexnow")
def indexnow_job(ctx: Context, payload: dict[str, Any]) -> dict[str, Any]:
    """Send IndexNow (Bing, Yandex, Seznam, Naver and others) the site's pages that are new,
    changed or gone since it was last told. Google reads the sitemap that robots.txt names."""
    from app.render.site import ORIGIN_PLACEHOLDER
    from app.reports import SITE_INDEX_PREFIX
    cfg = get_settings()
    if not cfg.indexnow_on:
        return {"skipped": "IndexNow is off"}
    tid = ctx.require_tenant()
    with db.session(system_context()) as s:
        slug = s.execute(text("SELECT slug FROM tenants WHERE id = :t"), {"t": tid}).scalar()
        origin, searchable = public_origin(s, tid, slug)
    if not searchable:
        return {"skipped": "the site isn't open to search engines"}
    if not _public_address(origin):
        return {"skipped": "not a public address"}
    try:
        xml = storage.get(ctx, SITE_INDEX_PREFIX + "sitemap.xml").decode().replace(ORIGIN_PLACEHOLDER, origin)
    except storage.StorageError:
        return {"skipped": "no sitemap yet"}
    now = _sitemap_urls(xml)
    try:
        sent = json.loads(storage.get(ctx, INDEXNOW_SENT))
    except (storage.StorageError, ValueError):
        sent = {}
    before = sent.get("urls", {}) if sent.get("origin") == origin else {}
    changed = [u for u, lm in now.items() if before.get(u) != lm] + [u for u in before if u not in now]
    if not changed:
        return {"sent": 0}
    key = indexnow_key(origin)
    body = {"host": urlsplit(origin).hostname, "key": key, "keyLocation": f"{origin}/{key}.txt",
            "urlList": changed[:INDEXNOW_MAX_URLS]}
    status = _post(cfg.indexnow_endpoint, body)
    if status == 429 or status >= 500:
        raise RuntimeError(f"IndexNow answered {status}; it will be tried again")
    if status not in (200, 202):
        log.warning("IndexNow refused the list for %s: %s", origin, status)
        return {"sent": 0, "status": status}
    storage.put(ctx, INDEXNOW_SENT, json.dumps({"origin": origin, "urls": now}).encode(), "application/json")
    return {"sent": len(body["urlList"]), "status": status}

"""Public tenant sites, routed by Host header (brief §6 step 7).

    uv run uvicorn app.public:app --port 8080

Hosts:
  <custom subdomain>              live custom domain  -> canonical origin https://<host>
  PREVIEW_URL_PATTERN (per slug)  platform preview    -> noindex unless the workspace may be indexed
                                                         there (app.search); 301 to the custom domain once live
  anything else                   404

Published bundles are immutable; this server only (a) fills in the origin, (b) adds
the tenant's GA4 tag/consent banner to HTML, (c) sets headers, and (d) logs visits.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from starlette.middleware.gzip import GZipMiddleware
from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from sqlalchemy import select

from app import db, search, storage
from app.config import get_settings
from app.models import Domain, EdgeHit, Tenant, TenantSettings
from app.render import public_urls
from app.render.site import robots_txt
from app.reports import SITE_MANIFEST
from app.storage import StorageError
from app.tenancy import system_context, worker_context

log = logging.getLogger(__name__)
app = FastAPI(title="PublishPDF public sites", docs_url=None, redoc_url=None, openapi_url=None)
# A 400-page report is ~7 MB of HTML and ~1 MB compressed: always compress text responses.
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)


@dataclass
class Site:
    tenant_id: object
    slug: str
    origin: str
    preview: bool
    redirect_to: str | None
    # A preview (platform) site search engines may index (app.search.searchable_on_platform).
    searchable: bool = False


_HOST_CACHE: dict[str, tuple[float, Site | None]] = {}
_MANIFEST_CACHE: dict[object, tuple[float, dict]] = {}
TTL = 5.0


def _preview_regex() -> re.Pattern[str]:
    pat = re.escape(get_settings().preview_url_pattern.lower()).replace(re.escape("{tenant_slug}"), r"([a-z0-9-]+)")
    return re.compile(f"^{pat}$")


def resolve_host(host: str, *, for_tls: bool = False) -> Site | None:
    host = host.split(":")[0].lower().rstrip(".")
    key = "tls:" + host if for_tls else host
    hit = _HOST_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < TTL:
        return hit[1]
    cfg = get_settings()
    site = None
    with db.session(system_context()) as s:
        m = _preview_regex().match(host)
        if m:
            t = s.scalars(select(Tenant).where(Tenant.slug == m.group(1))).first()
            if t is not None and t.status == "active":
                live = s.scalars(select(Domain).where(Domain.tenant_id == t.id, Domain.status == "live")).first()
                origin = f"{cfg.public_scheme}://{host}{cfg.public_port_suffix}"
                site = Site(t.id, t.slug, origin, True, f"https://{live.hostname}" if live else None,
                            searchable=live is None and search.searchable_on_platform(s, t.id))
            elif t is None:
                site = _renamed_site(s, m.group(1))
        else:
            # The edge may request a certificate before the site becomes publicly available.
            statuses = ("verified", "ssl_issuing", "live") if for_tls else ("live",)
            d = s.scalars(select(Domain).where(Domain.hostname == host, Domain.status.in_(statuses))).first()
            if d is not None:
                t = s.get(Tenant, d.tenant_id)
                if t is not None and t.status == "active":
                    site = Site(t.id, t.slug, f"https://{host}", False, None)
    _HOST_CACHE[key] = (time.monotonic(), site)
    return site


def load_manifest(site: Site) -> dict | None:
    hit = _MANIFEST_CACHE.get(site.tenant_id)
    if hit and time.monotonic() - hit[0] < TTL:
        return hit[1]
    ctx = worker_context(site.tenant_id)  # type: ignore[arg-type]
    try:
        manifest = json.loads(storage.get(ctx, SITE_MANIFEST))
    except StorageError:
        manifest = None
    _MANIFEST_CACHE[site.tenant_id] = (time.monotonic(), manifest)  # type: ignore[assignment]
    return manifest


def clear_caches() -> None:
    _HOST_CACHE.clear()
    _MANIFEST_CACHE.clear()
    _LAST_REPAIR.clear()


# ------------------------------------------------------------------ crawler classification

BOTS = [("GPTBot", "GPTBot"), ("OAI-SearchBot", "OAI-SearchBot"), ("ChatGPT-User", "ChatGPT-User"),
        ("ClaudeBot", "ClaudeBot"), ("Claude-User", "Claude-User"), ("Claude-SearchBot", "Claude-SearchBot"),
        ("anthropic-ai", "anthropic-ai"), ("PerplexityBot", "PerplexityBot"), ("Perplexity-User", "Perplexity-User"),
        ("Google-Extended", "Google-Extended"), ("Googlebot", "Googlebot"), ("bingbot", "Bingbot"),
        ("CCBot", "CCBot"), ("Applebot", "Applebot"), ("Bytespider", "Bytespider"), ("Amazonbot", "Amazonbot"),
        ("meta-externalagent", "Meta"), ("FacebookBot", "Meta"), ("DuckAssistBot", "DuckAssistBot"),
        ("DuckDuckBot", "DuckDuckBot"), ("YandexBot", "YandexBot"), ("Baiduspider", "Baiduspider"),
        ("cohere-ai", "Cohere"), ("MistralAI-User", "MistralAI-User"), ("YouBot", "YouBot")]
_GENERIC = re.compile(r"bot|crawler|spider|slurp|fetch|python-requests|curl|wget|httpx", re.I)


def classify_agent(ua: str) -> str:
    for needle, name in BOTS:
        if needle.lower() in ua.lower():
            return f"bot:{name}"
    if _GENERIC.search(ua):
        return "bot:Other"
    return "human"


# ------------------------------------------------------------------ analytics injection


GA4_ID = re.compile(r"^G-[A-Z0-9]{4,12}$")


def platform_ga4_id() -> str | None:
    """PublishPDF's own GA4 tag for every published page (PLATFORM_GA4_ID), when it's a real one."""
    gid = (get_settings().platform_ga4_id or "").strip().upper()
    if gid and not GA4_ID.match(gid):
        log.warning("PLATFORM_GA4_ID %r isn't a GA4 Measurement ID (G-XXXXXXXXXX): no platform tag", gid)
        return None
    return gid or None


def analytics_tags(workspace_id: str | None, workspace_banner: bool, platform_id: str | None) -> tuple[list[str], list[str]]:
    """(tags loaded at once, tags loaded only after the visitor accepts the cookie banner). The
    workspace's own tag follows its banner choice (turned off only with a recorded reason);
    PublishPDF's tag always waits for the visitor's consent. One ID is never configured twice."""
    now: list[str] = []
    after: list[str] = []
    if workspace_id and workspace_id != platform_id:
        (after if workspace_banner else now).append(workspace_id)
    if platform_id:
        after.append(platform_id)
    return now, after


def ga_snippet(now: list[str] | str, after: list[str] | bool | None = None, *, consent_key: str = "ppdf-consent") -> str:
    """The GA4 tags of a published page: `now` load at once, `after` once the visitor accepts the
    cookie banner (shown only when there is one). One gtag.js, each ID configured once.
    (Older form ga_snippet(id, consent_banner) still works.)"""
    if isinstance(now, str):                        # ga_snippet(id, consent_banner)
        now, after = ([], [now]) if after else ([now], [])
    after = list(after or [])
    if not now and not after:
        return ""
    loader = ("function ppdfGA(ids){window.dataLayer=window.dataLayer||[];"
              "if(!window.gtag){window.gtag=function(){dataLayer.push(arguments)};gtag('js',new Date());}"
              "window.__ppdfGA=window.__ppdfGA||{};"
              "ids.forEach(function(id){if(window.__ppdfGA[id])return;window.__ppdfGA[id]=1;"
              "if(!window.__ppdfGAsrc){window.__ppdfGAsrc=1;var s=document.createElement('script');s.async=1;"
              "s.src='https://www.googletagmanager.com/gtag/js?id='+encodeURIComponent(id);document.head.appendChild(s);}"
              "gtag('config',id,{anonymize_ip:true});});}")
    start = f"ppdfGA({json.dumps(now)});" if now else ""
    if not after:
        return f"<script>{loader}{start}</script>"
    ids = json.dumps(after)
    return (
        '<div id="ppdf-consent" role="dialog" aria-live="polite" aria-label="Cookie consent" hidden '
        'style="position:fixed;left:16px;right:16px;bottom:16px;max-width:560px;margin:0 auto;background:#fff;color:#14151F;'
        'border:1px solid #E4E6EC;border-radius:14px;padding:16px 18px;box-shadow:0 1px 2px rgba(20,21,31,.06),0 8px 24px rgba(20,21,31,.12);z-index:50;'
        'font:15px/1.5 \'IBM Plex Sans\',system-ui,sans-serif">'
        '<p style="margin:0 0 10px">We use analytics cookies to understand how this page is used. You can accept or decline; '
        'the report is available either way.</p>'
        '<button type="button" id="ppdf-accept" style="background:#3B37C8;color:#fff;border:0;border-radius:10px;min-height:44px;padding:0 18px;font:inherit;font-weight:600;margin-right:8px;cursor:pointer">Accept</button>'
        '<button type="button" id="ppdf-decline" style="background:#fff;color:#14151F;border:1px solid #C9CCD6;border-radius:10px;min-height:44px;padding:0 18px;font:inherit;font-weight:600;cursor:pointer">Decline</button>'
        '</div>'
        "<script>(function(){" + loader + start +
        "var k=" + json.dumps(consent_key) + ",v=null,ids=" + ids + ";try{v=localStorage.getItem(k)}catch(e){}"
        "var b=document.getElementById('ppdf-consent');"
        "if(v==='granted'){ppdfGA(ids);return}if(v==='denied')return;b.hidden=false;"
        "document.getElementById('ppdf-accept').onclick=function(){try{localStorage.setItem(k,'granted')}catch(e){}b.hidden=true;ppdfGA(ids)};"
        "document.getElementById('ppdf-decline').onclick=function(){try{localStorage.setItem(k,'denied')}catch(e){}b.hidden=true};"
        "})();</script>")


_MARK_SVG = (Path(__file__).parent / "render" / "assets" / "publishpdf-mark-color.svg").read_text()
_NOT_FOUND_FONTS = ("https://fonts.googleapis.com/css2?family=Manrope:wght@800&family=IBM+Plex+Sans:wght@400"
                    "&display=swap")

CSP = ("default-src 'self'; img-src 'self' data: https://www.google-analytics.com https://www.googletagmanager.com; "
       "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
       "script-src 'self' 'unsafe-inline' https://www.googletagmanager.com; "
       "connect-src 'self' https://*.google-analytics.com https://*.analytics.google.com https://www.googletagmanager.com; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


# A report's address that isn't in the manifest, while the report is live, means the manifest
# lost a race with another rebuild (or couldn't be read): rebuild it, at most once a minute per
# workspace so stray addresses can't turn every "Not found" into a rebuild.
REPAIR_EVERY = 60.0
_LAST_REPAIR: dict = {}


def _repair_manifest(site: Site) -> bool:
    """Rebuild the site's manifest when a live report is missing from it. True when it was
    rebuilt (the request can be answered again from the new one)."""
    now = time.monotonic()
    if now - _LAST_REPAIR.get(site.tenant_id, -REPAIR_EVERY) < REPAIR_EVERY:
        return False
    _LAST_REPAIR[site.tenant_id] = now
    from app.reports import manifest_missing_live, rebuild_site
    try:
        with db.session(worker_context(site.tenant_id)) as s:  # type: ignore[arg-type]
            if not manifest_missing_live(s, load_manifest(site)):
                return False
            log.warning("site manifest for tenant %s was missing a live report: rebuilding it", site.tenant_id)
            rebuild_site(s, worker_context(site.tenant_id))  # type: ignore[arg-type]
    except Exception:  # noqa: BLE001 - a repair must never break serving
        log.exception("site manifest repair failed")
        return False
    _MANIFEST_CACHE.pop(site.tenant_id, None)
    return True


def _settings(tenant_id) -> TenantSettings | None:
    with db.session(worker_context(tenant_id)) as s:
        st = s.get(TenantSettings, tenant_id)
        if st is not None:
            s.expunge(st)
        return st


def _log_hit(site: Site, host: str, path: str, report_id: str | None, status: int, ua: str) -> None:
    try:
        with db.session(worker_context(site.tenant_id)) as s:  # type: ignore[arg-type]
            s.add(EdgeHit(tenant_id=site.tenant_id, host=host[:253], path=path[:500], report_id=report_id,
                          status=status, agent_class=classify_agent(ua)[:60]))
    except Exception:  # noqa: BLE001 - logging must never break serving
        log.exception("edge hit logging failed")


# ------------------------------------------------------------------ routes


@app.get("/internal/tls-ask")
def tls_ask(domain: str, token: str = "") -> Response:
    """Caddy on-demand TLS 'ask' hook: allow a certificate only for hosts we serve."""
    cfg = get_settings()
    if cfg.internal_api_token and token != cfg.internal_api_token:
        return PlainTextResponse("forbidden", status_code=403)
    clear_caches()
    return PlainTextResponse("ok") if resolve_host(domain, for_tls=True) else PlainTextResponse("no", status_code=404)


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


def site_by_slug(slug: str) -> Site | None:
    """A workspace's preview site served by path (<platform>/sites/<slug>/...)."""
    key = "slug:" + slug.lower()
    hit = _HOST_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < TTL:
        return hit[1]
    site = None
    with db.session(system_context()) as s:
        t = s.scalars(select(Tenant).where(Tenant.slug == slug.lower())).first()
        if t is not None and t.status == "active":
            live = s.scalars(select(Domain).where(Domain.tenant_id == t.id, Domain.status == "live")).first()
            site = Site(t.id, t.slug, get_settings().preview_origin(t.slug), True,
                        f"https://{live.hostname}" if live else None,
                        searchable=live is None and search.searchable_on_platform(s, t.id))
        elif t is None:
            site = _renamed_site(s, slug.lower())
    _HOST_CACHE[key] = (time.monotonic(), site)
    return site


def _renamed_site(s, old_slug: str) -> Site | None:
    """The site of a workspace that had `old_slug` before it was renamed (migration 0017 gave a
    workspace named by an id or a dashboard page name a readable one): every page answers with a
    301 to the same page of its site now (its custom domain once live, else its preview under the
    new name), so a preview link shared before the rename still opens. None: no such workspace.
    The target is made from the workspace's own slug or domain only, never from the request."""
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    try:
        with s.begin_nested():
            tid = s.scalar(text("SELECT tenant_id FROM tenant_slug_aliases WHERE slug = :s"), {"s": old_slug})
    except DBAPIError:                            # (migration 0017 not applied yet)
        return None
    t = s.get(Tenant, tid) if tid else None
    if t is None or t.status != "active":
        return None
    live = s.scalars(select(Domain).where(Domain.tenant_id == t.id, Domain.status == "live")).first()
    to = f"https://{live.hostname}" if live else get_settings().preview_origin(t.slug)
    return Site(t.id, t.slug, to, True, to)


def serve_by_path(slug: str, path: str, request: Request) -> Response:
    """The same site as its preview host would serve, under /sites/<slug>/ (used where
    preview hosts don't exist: the hosted platform)."""
    site = site_by_slug(slug) if re.fullmatch(r"[a-z0-9-]{1,63}", slug.lower()) else None
    if site is None:
        return PlainTextResponse("This site isn't set up.", status_code=404, headers={"X-Robots-Tag": "noindex, nofollow"})
    return _serve(site, request.headers.get("host", ""), "/" + unquote(path), request, mount=f"/sites/{slug}")


@app.api_route("/{path:path}", methods=["GET", "HEAD"])
def serve(path: str, request: Request) -> Response:
    host = request.headers.get("host", "")
    site = resolve_host(host)
    if site is None:
        return PlainTextResponse("This site isn't set up.", status_code=404, headers={"X-Robots-Tag": "noindex, nofollow"})
    return _serve(site, host, "/" + unquote(path), request)


def _serve(site: Site, host: str, req_path: str, request: Request, mount: str = "") -> Response:
    ua = request.headers.get("user-agent", "")
    headers = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin",
               "Content-Security-Policy": CSP, "Cache-Control": "public, max-age=300"}
    # A platform site stays out of search unless its workspace may be indexed there (app.search).
    hidden = site.preview and not site.searchable
    if site.preview:
        headers["Cache-Control"] = "no-cache"          # reviewers must always see the latest publish
    if hidden:
        headers["X-Robots-Tag"] = "noindex, nofollow"
    if ".." in req_path.split("/") or "\\" in req_path:
        return PlainTextResponse("Not found", status_code=404, headers=headers)

    manifest = load_manifest(site)
    paths = (manifest or {}).get("paths", {})
    def entry_path(path: str) -> str:
        if path + "/" in paths:
            return path + "/"
        if path.endswith("/index.html"):
            # a report's or a workspace page's index.html is that page, at its directory address
            directory = path[:-len("index.html")]
            if directory in paths and (paths.get(path, {}).get("report_id") or directory in public_urls.WORKSPACE_PAGES):
                return directory
        return path

    def report_entry(path: str) -> dict | None:
        entry = paths.get(path)
        if entry and entry.get("report_id"):
            return entry
        if path in public_urls.WORKSPACE_PAGES:
            # A workspace page can shadow a report's landing key in an existing manifest.
            # Every published report lists its Markdown file in the same immutable bundle.
            md = paths.get(path + "report.md", {})
            if md.get("report_id") and md["key"].endswith("/report.md") and any(
                r.get("report_id") == md["report_id"] and r.get("base") == path for r in (manifest or {}).get("reports", ())
            ):
                return {**md, "key": md["key"].removesuffix("report.md") + "index.html", "content_type": "text/html"}
        return None

    latest = req_path in ("/latest", "/latest/") and (manifest or {}).get("latest")
    localized = req_path.startswith(public_urls.PREFIX)
    target = entry_path(req_path)
    entry = paths.get(target)
    if localized:
        raw = req_path.removeprefix("/" + public_urls.LOCALE)
        candidate = entry_path(raw.removesuffix("index.html") if raw.endswith("/index.html") else raw)
        if located := report_entry(candidate):
            target, entry = candidate, located
        # Otherwise an exact raw path can still name a report whose printed title starts with "en-us".
    if latest:
        target, entry = latest, report_entry(latest)
    is_report = bool(entry and entry.get("report_id"))
    canonical = public_urls.report_path(target) if is_report else req_path
    qs = "?" + request.url.query if request.url.query else ""
    if site.redirect_to:
        # Keep bookmarks to the current release live after a workspace or domain move.
        destination = "/latest/" if req_path in ("/latest", "/latest/") else canonical
        return RedirectResponse(site.redirect_to + destination + qs, status_code=301)
    if is_report and canonical != req_path:
        if latest:
            headers["Cache-Control"] = "no-cache"
        return RedirectResponse(mount + canonical + qs, status_code=302 if latest else 301, headers=headers)
    if (localized or req_path == "/" + public_urls.LOCALE) and not is_report:
        # (the language prefix typed before a workspace page — /en-us/, /en-us/archive/ — leads to
        # that page, whose address has no prefix; any other address under it is not a page)
        page = req_path.removeprefix("/" + public_urls.LOCALE).rstrip("/") + "/"
        if page in public_urls.WORKSPACE_PAGES:
            return RedirectResponse(mount + page + qs, status_code=301, headers=headers)
        if localized and _repair_manifest(site):
            # a published report was missing from the manifest: it's back, so serve it now
            return _serve(site, host, req_path, request, mount)
        if manifest is None:
            _log_hit(site, host, req_path, None, 404, ua)
            return _not_found(headers, "Nothing has been published here yet.", mount)
        return _not_found(headers, "That page doesn't exist.", mount)
    if req_path == "/robots.txt" and hidden:
        return PlainTextResponse(robots_txt("allow_all", preview=True), headers=headers)
    if not hidden and req_path == f"/{search.indexnow_key(site.origin)}.txt":
        # IndexNow's proof that the list of changed pages came from this site
        return PlainTextResponse(search.indexnow_key(site.origin), headers=headers)
    if manifest is None:
        _log_hit(site, host, req_path, None, 404, ua)
        return _not_found(headers, "Nothing has been published here yet.", mount)

    if entry and target != req_path and not localized:
        return RedirectResponse(mount + target + qs, status_code=301, headers=headers)
    if entry is None:
        _log_hit(site, host, req_path, None, 404, ua)
        return _not_found(headers, "That page doesn't exist.", mount)
    ctx = worker_context(site.tenant_id)  # type: ignore[arg-type]
    try:
        data = storage.get(ctx, entry["key"])
    except StorageError:
        return _not_found(headers, "That page is temporarily unavailable.", mount)
    key = entry["key"]
    ctype = entry.get("content_type") or _ctype(key)
    _log_hit(site, host, req_path, entry.get("report_id"), 200, ua)
    if ctype.startswith(("text/", "application/json", "application/xml")):
        text = data.decode("utf-8")
        text = (public_urls.sitemap(text, site.origin) if req_path == "/sitemap.xml"
                else public_urls.site_text(text, site.origin, manifest, workspace_path=None if is_report else target))
        if ctype.startswith("text/html"):
            text = public_urls.html_language(text)
            headers["Content-Language"] = "en-US"
            if hidden:
                text = text.replace("<head>", '<head><meta name="robots" content="noindex, nofollow">', 1)
            st = _settings(site.tenant_id)
            platform_id = platform_ga4_id()
            now, after = analytics_tags(st.ga4_measurement_id if st else None,
                                        st.consent_banner_enabled if st else True, platform_id)
            if now or after:
                # A previous workspace-only opt-in did not include the platform destination.
                consent_key = ("ppdf-consent:" + str(site.tenant_id) + ":" + ",".join(sorted(after))
                               if platform_id else "ppdf-consent")
                text = text.replace("</body>", ga_snippet(now, after, consent_key=consent_key) + "</body>", 1)
        if target.endswith("/report.md") and target[: -len("report.md")] in paths:
            # The Markdown copy is for AI tools; search engines are pointed at its web page.
            headers["Content-Language"] = "en-US"
            headers["Link"] = f'<{site.origin}{public_urls.report_path(target[: -len("report.md")])}>; rel="canonical"'
        return Response(text, media_type=ctype, headers=headers)
    if ctype == "application/pdf":
        headers["Content-Disposition"] = "inline"
    return Response(data, media_type=ctype, headers=headers)


def _ctype(key: str) -> str:
    from app.render.site import content_type
    return content_type(key)


_NOT_FOUND_CSS = (
    "body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px 16px;background:#F8F8FA;color:#3D4152;"
    "font:17px/1.6 'IBM Plex Sans',system-ui,sans-serif}"
    ".card{max-width:480px;width:100%;background:#fff;border:1px solid #E4E6EC;border-radius:14px;padding:32px;"
    "box-shadow:0 1px 2px rgba(20,21,31,.06),0 8px 24px rgba(20,21,31,.05)}"
    "h1{font:800 2rem/1.1 Manrope,system-ui,sans-serif;letter-spacing:-.025em;color:#14151F;margin:0 0 .4em}p{margin:0 0 1em}"
    ".home{display:inline-flex;align-items:center;min-height:44px;padding:0 20px;border-radius:10px;background:#3B37C8;color:#fff;"
    "font:700 15px Manrope,system-ui,sans-serif;text-decoration:none}.home:hover{background:#2E2AA3}"
    ".home:focus-visible{outline:3px solid #DDE3FF;outline-offset:2px}"
    ".host{display:flex;align-items:center;gap:6px;margin:24px 0 0;font-size:14px;color:#5F6477}")


def _not_found(headers: dict, msg: str, mount: str = "") -> Response:
    mark = _MARK_SVG.replace('width="32" height="32"', 'width="18" height="18" aria-hidden="true"')
    return Response(f"<!doctype html><html lang=\"en\"><meta charset=\"utf-8\">"
                    f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>Not found</title>"
                    f"<link rel=\"stylesheet\" href=\"{_NOT_FOUND_FONTS}\"><style>{_NOT_FOUND_CSS}</style>"
                    f"<body><main class=\"card\"><h1>Not found</h1><p>{msg}</p><a class=\"home\" href=\"{mount}/\">Go to the home page</a>"
                    f"<p class=\"host\">{mark}Hosted on PublishPDF</p></main></body></html>",
                    status_code=404, media_type="text/html", headers=headers)

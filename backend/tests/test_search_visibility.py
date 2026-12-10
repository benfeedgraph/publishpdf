"""Search visibility (app.search): a paid workspace's published reports are open to search engines
on the platform address, a free or demo one's stay noindex; the platform's own robots.txt and
sitemap index name only the open sites; a report's Markdown copy points at its page; and after a
publish, IndexNow is told exactly the pages that are new, changed or gone."""

from __future__ import annotations

import re

import pytest
from sqlalchemy import select, text

from app import db, search
from app.config import get_settings
from app.models import Membership, User
from app.public import clear_caches
from app.security.auth import DEMO_EMAIL
from app.tenancy import system_context
from tests.test_pipeline_e2e import admin_client, drain, upload  # noqa: F401

pytestmark = pytest.mark.usefixtures("old_reader")

PLATFORM = "https://dashboard.example.com"
BASE = "/en-us/fy2026/q2/results/"


@pytest.fixture
def platform(monkeypatch):
    """Sites served by path on the platform domain, as on publishpdf.ai."""
    cfg = get_settings()
    monkeypatch.setattr(cfg, "public_sites_base_url", f"{PLATFORM}/sites")
    monkeypatch.setattr(cfg, "dashboard_base_url", PLATFORM)
    clear_caches()
    yield cfg
    clear_caches()


def _plan(t, plan: str | None, paid_through: str | None = None) -> None:
    with db.session(system_context()) as s:
        s.execute(text(f"UPDATE tenants SET plan = :p, plan_paid_through = {paid_through or 'NULL'} WHERE id = :t"),
                  {"p": plan, "t": t.id})
    clear_caches()


def _published(client, t, name="acme_q2fy26_results.pdf", **meta) -> tuple[str, str]:
    up = upload(client, t, name, **meta)
    rid, vid = up["report_id"], up["version"]["id"]
    drain()
    r = client.post(f"/api/tenants/{t.id}/reports/{rid}/versions/{vid}/publish", json={"confirm_reviewed": True})
    assert r.status_code == 200, r.text
    drain()
    return rid, vid


def test_a_paid_workspace_is_open_to_search_engines_on_the_platform_address(admin_client, platform):
    client, t, _ = admin_client
    _published(client, t)
    site = f"/sites/{t.slug}"
    page = client.get(site + BASE)
    # free (the default plan): out of search, as before
    assert page.status_code == 200 and page.headers["x-robots-tag"].startswith("noindex")
    assert '<meta name="robots" content="noindex' in page.text
    assert t.slug not in client.get("/platform/robots.txt").text
    assert t.slug not in client.get("/platform/sitemap.xml").text
    # on a paid plan (a plan an admin assigned, or a paid month not yet ended): open
    for paid_through in (None, "now() + interval '20 days'"):
        _plan(t, "starter", paid_through)
        page = client.get(site + BASE)
        assert "x-robots-tag" not in page.headers and 'content="noindex' not in page.text
        assert f'<link rel="canonical" href="{PLATFORM}{site}{BASE}">' in page.text
        own = client.get(site + "/robots.txt").text
        assert "Disallow: /\n" not in own and f"Sitemap: {PLATFORM}{site}/sitemap.xml" in own
        index = client.get("/platform/sitemap.xml")
        assert index.headers["content-type"].startswith("application/xml")
        assert f"<loc>{PLATFORM}/sitemap-pages.xml</loc>" in index.text
        assert re.search(rf"<sitemap><loc>{re.escape(PLATFORM + site)}/sitemap.xml</loc><lastmod>\d{{4}}-\d\d-\d\d</lastmod>",
                         index.text)
        robots = client.get("/platform/robots.txt").text
        assert robots.startswith("User-agent: *\nAllow: /\nDisallow: /api/\n")
        assert robots.rstrip().endswith(f"Sitemap: {PLATFORM}/sitemap.xml")
    # a paid month that has ended: out again
    _plan(t, "starter", "now() - interval '1 day'")
    assert client.get(site + BASE).headers["x-robots-tag"].startswith("noindex")
    assert t.slug not in client.get("/platform/sitemap.xml").text


def test_each_workspaces_ai_crawler_choice_holds_on_its_own_path(admin_client, platform):
    client, t, _ = admin_client
    _published(client, t)
    _plan(t, "pro")
    assert client.put(f"/api/tenants/{t.id}/settings", json={"robots_policy": "block_ai"}).status_code == 200
    robots = client.get("/platform/robots.txt").text
    groups = {g.split("\n", 1)[0]: g for g in robots.split("\n\n")}
    for bot in ("GPTBot", "ClaudeBot", "PerplexityBot"):
        g = groups[f"User-agent: {bot}"]
        # a crawler reads only its own group: it repeats the rules for everyone
        assert "Allow: /\nDisallow: /api/\n" in g and f"Disallow: /sites/{t.slug}/" in g
    assert f"/sites/{t.slug}/" not in groups["User-agent: *"]


def test_the_shared_demo_workspace_stays_out_of_search(admin_client, platform):
    client, t, _ = admin_client
    _published(client, t)
    _plan(t, "enterprise")
    assert "x-robots-tag" not in client.get(f"/sites/{t.slug}{BASE}").headers
    with db.session(system_context()) as s:
        demo = s.scalars(select(User).where(User.email == DEMO_EMAIL)).first()
        if demo is None:
            demo = User(email=DEMO_EMAIL, name="Demo")
            s.add(demo)
            s.flush()
        s.add(Membership(tenant_id=t.id, user_id=demo.id, role="client_admin"))
    clear_caches()
    assert client.get(f"/sites/{t.slug}{BASE}").headers["x-robots-tag"].startswith("noindex")
    assert t.slug not in client.get("/platform/sitemap.xml").text


def test_the_markdown_copy_points_search_engines_at_the_page(admin_client, platform):
    client, t, _ = admin_client
    _published(client, t)
    site = f"/sites/{t.slug}"
    md = client.get(site + BASE + "report.md")
    assert md.status_code == 200 and md.headers["link"] == f'<{PLATFORM}{site}{BASE}>; rel="canonical"'
    sm = client.get(site + "/sitemap.xml").text
    assert "report.md" not in sm and f"<loc>{PLATFORM}{site}{BASE}</loc>" in sm
    # the pages that change with every publish carry its date; /latest/ only redirects, so it isn't listed
    for p in ("/", "/archive/"):
        assert re.search(rf"<loc>{re.escape(PLATFORM + site + p)}</loc><lastmod>\d{{4}}-\d\d-\d\d</lastmod>", sm), p
    assert f"<loc>{PLATFORM}{site}/latest/</loc>" not in sm
    assert "report.md" in client.get(site + "/llms.txt").text       # still there for AI tools


def test_indexnow_hears_what_changed_and_only_for_open_sites(admin_client, platform, monkeypatch):
    client, t, _ = admin_client
    monkeypatch.setattr(platform, "indexnow", True)
    sent: list[dict] = []
    answer = {"status": 200}

    def fake_post(url, body):
        assert url == platform.indexnow_endpoint
        sent.append(body)
        return answer["status"]
    monkeypatch.setattr(search, "_post", fake_post)
    rid, _ = _published(client, t)
    assert sent == []                                   # free: nothing is sent
    _plan(t, "starter")
    # any rebuild of the site (here: a settings change) sends the open site's pages
    assert client.put(f"/api/tenants/{t.id}/settings", json={"robots_policy": "search_and_answer"}).status_code == 200
    drain()
    assert len(sent) == 1
    origin = f"{PLATFORM}/sites/{t.slug}"
    key = search.indexnow_key(origin)
    assert sent[0]["host"] == "dashboard.example.com" and sent[0]["key"] == key
    assert sent[0]["keyLocation"] == f"{origin}/{key}.txt"
    urls = set(sent[0]["urlList"])
    assert {f"{origin}/", f"{origin}{BASE}"} <= urls and not any(u.endswith("report.md") for u in urls)
    # the key file proves the list came from this site
    proof = client.get(f"/sites/{t.slug}/{key}.txt")
    assert proof.status_code == 200 and proof.text == key
    # nothing changed: nothing more is sent
    assert client.put(f"/api/tenants/{t.id}/settings", json={"robots_policy": "allow_all"}).status_code == 200
    drain()
    assert len(sent) == 1
    # a report taken down: its pages are sent as gone
    assert client.delete(f"/api/tenants/{t.id}/reports/{rid}").status_code in (200, 204)
    drain()
    assert len(sent) == 2 and f"{origin}{BASE}" in sent[1]["urlList"]
    # a refusal (e.g. 403) is not remembered as sent, so the next change sends it again
    answer["status"] = 403
    _published(client, t, period="q3")
    assert len(sent) == 3
    answer["status"] = 200
    assert client.put(f"/api/tenants/{t.id}/settings", json={"robots_policy": "search_and_answer"}).status_code == 200
    drain()
    assert len(sent) == 4 and set(sent[3]["urlList"]) == set(sent[2]["urlList"])


def test_indexnow_never_sends_a_test_or_laptop_address():
    for origin in ("http://acme.example.org", "https://localhost/sites/a", "https://acme.preview.localhost",
                   "https://x.test/sites/a", "https://127.0.0.1/sites/a", "https://reports.acme.local"):
        assert not search._public_address(origin), origin
    for origin in ("https://publishpdf.ai/sites/acme", "https://ir.acme.com"):
        assert search._public_address(origin), origin

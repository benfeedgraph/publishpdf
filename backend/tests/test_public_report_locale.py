"""Canonical English report URLs operate on existing manifest and bundle storage keys."""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app import public
from app.render import public_urls
from app.render.site import ORIGIN_PLACEHOLDER as ORIGIN

BASE = "/company-update/"
CHAPTER = BASE + "financial-highlights/"
QUERY = "?source=mail&campaign=cash%2Bflow&source=archive"


@pytest.fixture
def published(monkeypatch):
    origin = "https://ir.example.test"
    key = str(uuid.uuid4())
    page = (f'<!doctype html><html lang="en"><head><link rel="canonical" href="{ORIGIN}{CHAPTER}">'
            f'<meta property="og:url" content="{ORIGIN}{CHAPTER}">'
            f'<link rel="alternate" type="text/markdown" href="{ORIGIN}{BASE}report.md">'
            f'<script type="application/ld+json">{{"inLanguage": "en", "url": "{ORIGIN}{CHAPTER}"}}</script>'
            f'</head><body><a href="{ORIGIN}{BASE}">Report</a><a href="{ORIGIN}/archive/">Archive</a>'
            f'<img src="{ORIGIN}{BASE}images/chart.png"><img src="{ORIGIN}/assets/logo.png"></body></html>')
    blobs = {"cover.html": page.encode(), "chapter/index.html": page.encode(), "chart.png": b"chart",
             "download": b"%PDF-1.7", "report.md": f'[Original]({ORIGIN}{BASE}source.pdf)'.encode(),
             "index.html": f'<a href="{ORIGIN}{BASE}">Company update</a>'.encode(),
             "llms.txt": f'[Report]({ORIGIN}{BASE}report.md)'.encode(),
             "sitemap.xml": (f'<urlset><url><loc>{ORIGIN}/archive/</loc></url>'
                             f'<url><loc>{ORIGIN}{CHAPTER}</loc></url></urlset>').encode()}
    report_keys = {BASE: "cover.html", BASE+"index.html": "cover.html", CHAPTER: "chapter/index.html", CHAPTER+"index.html": "chapter/index.html",
                   BASE+"report.md": "report.md", BASE+"source.pdf": "download", BASE+"images/chart.png": "chart.png"}
    paths = {p: {"key": k, "report_id": "r1"} for p, k in report_keys.items()}
    paths[BASE+"source.pdf"]["content_type"] = "application/pdf"
    paths.update({"/": {"key": "index.html"}, "/llms.txt": {"key": "llms.txt"}, "/sitemap.xml": {"key": "sitemap.xml"}})
    manifest = {"paths": paths, "latest": BASE, "reports": [{"base": BASE, "report_id": "r1"}]}
    site = public.Site(key, "sample", origin, False, None)
    monkeypatch.setattr(public, "resolve_host", lambda host: site)
    monkeypatch.setattr(public, "site_by_slug", lambda slug: public.Site(key, slug, "https://platform.test/sites/"+slug,
                                                                        True, None, searchable=True))
    monkeypatch.setattr(public, "load_manifest", lambda _: manifest)
    monkeypatch.setattr(public, "_settings", lambda _: None)
    monkeypatch.setattr(public, "_log_hit", lambda *args: None)
    monkeypatch.setattr(public, "platform_ga4_id", lambda: None)
    monkeypatch.setattr(public.search, "indexnow_key", lambda _: "key")
    monkeypatch.setattr(public.storage, "get", lambda ctx, name: blobs[name])
    return site, manifest, blobs


@pytest.mark.parametrize("transport", ["domain", "platform"])
def test_old_report_section_and_download_addresses_reach_localized_public_content(published, transport):
    from app.main import app as api
    if transport == "platform":
        mount = "/sites/sample"
        origin = "https://platform.test" + mount
        client = TestClient(api, base_url="https://platform.test")
    else:
        mount = ""
        origin = published[0].origin
        client = TestClient(public.app, base_url=origin)
    localized = mount + public_urls.report_path(CHAPTER)
    for old in (CHAPTER, CHAPTER.rstrip("/"), CHAPTER+"index.html", public_urls.report_path(CHAPTER.rstrip("/"))):
        r = client.get(mount+old+QUERY, follow_redirects=False)
        assert r.status_code == 301 and r.headers["location"] == localized+QUERY
    for alias in (BASE+"index.html", public_urls.report_path(BASE+"index.html"), public_urls.report_path(CHAPTER+"index.html")):
        moved = client.get(mount+alias+QUERY, follow_redirects=False)
        expected = CHAPTER if "financial-highlights" in alias else BASE
        assert moved.status_code == 301 and moved.headers["location"] == mount+public_urls.report_path(expected)+QUERY
    latest = client.get(mount+"/latest/"+QUERY, follow_redirects=False)
    assert latest.status_code == 302 and latest.headers["location"] == mount+public_urls.report_path(BASE)+QUERY
    page = client.get(localized)
    assert page.status_code == 200 and page.headers["content-language"] == "en-US"
    canonical = origin + public_urls.report_path(CHAPTER)
    for expected in ('<html lang="en-US">', f'<link rel="canonical" href="{canonical}">',
                     f'property="og:url" content="{canonical}"', 'property="og:locale" content="en_US"',
                     f'hreflang="en-US" href="{canonical}"', '"inLanguage": "en-US"',
                     origin+public_urls.report_path(BASE+"report.md"), origin+public_urls.report_path(BASE+"images/chart.png"),
                     origin+"/archive/", origin+"/assets/logo.png"):
        assert expected in page.text
    assert client.head(localized).status_code == 200
    for file, data in (("source.pdf", b"%PDF-1.7"), ("images/chart.png", b"chart")):
        assert client.get(mount+BASE+file).content == data
        assert client.get(mount+public_urls.report_path(BASE+file)).content == data
    md = client.get(mount+public_urls.report_path(BASE+"report.md"))
    assert md.headers["link"] == f'<{origin}{public_urls.report_path(BASE)}>; rel="canonical"'
    assert origin+public_urls.report_path(BASE+"source.pdf") in md.text
    assert origin+public_urls.report_path(BASE) in client.get(mount+"/").text
    assert origin+public_urls.report_path(BASE+"report.md") in client.get(mount+"/llms.txt").text
    sitemap = client.get(mount+"/sitemap.xml").text
    assert f"<loc>{canonical}</loc>" in sitemap and f"<loc>{origin}/archive/</loc>" in sitemap
    for missing in ("/fr-fr"+CHAPTER, "/en-us/unknown/", "/en-us/llms.txt"):
        response = client.get(mount+missing)
        assert response.status_code == 404 and f'class="home" href="{mount}/"' in response.text
    # the language prefix typed before a workspace page leads to that page
    for typed, page in (("/en-us", "/"), ("/en-us/", "/"), ("/en-us/archive", "/archive/"), ("/en-us/archive/", "/archive/"),
                        ("/en-us/latest/", "/latest/")):
        moved = client.get(mount+typed+QUERY, follow_redirects=False)
        assert moved.status_code == 301 and moved.headers["location"] == mount+page+QUERY, typed


def test_custom_domain_redirect_and_archived_manifest_without_report_listing(published):
    site, manifest, blobs = published
    site.redirect_to = "https://new.ir.test"
    client = TestClient(public.app)
    r = client.get(CHAPTER+QUERY, follow_redirects=False)
    assert r.headers["location"] == site.redirect_to + public_urls.report_path(CHAPTER) + QUERY
    del manifest["reports"]
    old = blobs["chapter/index.html"].decode()
    assert site.origin + public_urls.report_path(CHAPTER) in public_urls.site_text(old, site.origin, manifest)
    assert json.loads(public_urls.site_text('{"url":"'+ORIGIN+BASE+'"}', site.origin, manifest))["url"] == site.origin+"/en-us/company-update/"


@pytest.mark.parametrize("address", ["https://old.ir.test/latest", "https://platform.test/sites/old/latest/"])
def test_latest_bookmark_follows_new_publications_after_an_origin_move(published, monkeypatch, address):
    from app.main import app as api

    target, manifest, _ = published
    old = public.Site(target.tenant_id, "old", "https://old.ir.test", True, target.origin)
    monkeypatch.setattr(public, "resolve_host", lambda host: target if host == "ir.example.test" else old)
    monkeypatch.setattr(public, "site_by_slug", lambda slug: old)
    source = TestClient(api if "/sites/" in address else public.app)
    moved = source.get(address+QUERY, follow_redirects=False)
    assert moved.status_code == 301 and moved.headers["location"] == target.origin+"/latest/"+QUERY
    landing = TestClient(public.app, base_url=target.origin)
    newer = "/later-release/"
    for latest in (BASE, newer):
        manifest["paths"][latest] = {"key": "cover.html", "report_id": "release"}
        manifest["latest"] = latest
        current = landing.get(moved.headers["location"], follow_redirects=False)
        assert current.status_code == 302 and current.headers["cache-control"] == "no-cache"
        assert current.headers["location"] == public_urls.report_path(latest)+QUERY
        assert landing.get(current.headers["location"]).status_code == 200


def test_report_whose_printed_title_is_the_locale_keeps_its_own_canonical_url(published):
    site, manifest, blobs = published
    raw = "/en-us/"
    manifest["paths"][raw] = {"key": "named/index.html", "report_id": "r2"}
    manifest["reports"].append({"base": raw, "report_id": "r2"})
    blobs["named/index.html"] = f'<html lang="en"><head><link rel="canonical" href="{ORIGIN}{raw}"></head></html>'.encode()
    expected = "/en-us/en-us/"
    assert public_urls.report_path(raw) == expected
    client = TestClient(public.app, base_url=site.origin)
    legacy = client.get(raw+QUERY, follow_redirects=False)
    assert legacy.status_code == 301 and legacy.headers["location"] == expected+QUERY
    page = client.get(expected)
    assert page.status_code == 200 and f'href="{site.origin}{expected}"' in page.text


def test_reports_named_archive_or_latest_leave_workspace_navigation_and_sitemap_working(published):
    site, manifest, blobs = published
    client = TestClient(public.app, base_url=site.origin)
    nav = (f'<nav aria-label="Site"><a href="{ORIGIN}/latest/">Latest results</a>'
           f'<a href="{ORIGIN}/archive/">Archive</a></nav>')
    archive_head = f'<html lang="en"><head><link rel="canonical" href="{ORIGIN}/archive/"></head>'
    blobs['workspace/archive.html'] = (archive_head + nav + f'<main><a href="{ORIGIN}/archive/">The report</a></main>').encode()
    blobs['llms.txt'] = f'- [Archive report]({ORIGIN}/archive/)\n- [Archive]({ORIGIN}/archive/)'.encode()
    manifest['paths']['/archive/'] = {'key': 'workspace/archive.html'}
    for title in ('archive', 'latest'):
        base = f"/{title}/"
        idx = {"key": f"version-{title}/{title}/index.html", "report_id": title}
        md = {"key": f"version-{title}/{title}/report.md", "report_id": title, "content_type": "text/markdown"}
        if title == "latest":
            manifest["paths"][base] = idx
        manifest['paths'][base+'report.md'] = md
        manifest['reports'].append({'base': base, 'report_id': title})
        blobs[idx['key']] = (f'<html lang="en"><head><link rel="canonical" href="{ORIGIN}{base}"></head>'
                             + nav + f'<main>Report titled {title}</main>').encode()
        page = client.get('/en-us'+base)
        assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
        assert f'<main>Report titled {title}</main>' in page.text and f'href="{site.origin}/en-us{base}"' in page.text
        assert f'<a href="{site.origin}/archive/">Archive</a>' in page.text
        assert f'<a href="{site.origin}/latest/">Latest results</a>' in page.text

    workspace = client.get('/archive/').text
    assert f'rel="canonical" href="{site.origin}/archive/"' in workspace
    # the workspace page's index.html is the same page: one address, kept by a redirect
    manifest['paths']['/archive/index.html'] = manifest['paths']['/archive/']
    moved = client.get('/archive/index.html?x=1', follow_redirects=False)
    assert moved.status_code == 301 and moved.headers['location'] == '/archive/?x=1'
    assert f'<a href="{site.origin}/en-us/archive/">The report</a>' in workspace
    assert client.get('/latest/', follow_redirects=False).headers['location'] == public_urls.report_path(BASE)
    md = client.get('/llms.txt').text
    assert f'- [Archive report]({site.origin}/en-us/archive/)' in md and f'- [Archive]({site.origin}/archive/)' in md
    locs = ["/", "/latest/", "/archive/", "/archive/", "/latest/"]
    blobs["sitemap.xml"] = ("<urlset>" + "".join(f"<url><loc>{ORIGIN}{p}</loc></url>" for p in locs) + "</urlset>").encode()
    sitemap = client.get("/sitemap.xml").text
    for expected in ("/", "/archive/", "/en-us/archive/", "/en-us/latest/"):
        assert sitemap.count(f"<loc>{site.origin}{expected}</loc>") == 1
    # the workspace /latest/ only redirects to the newest report, so it isn't listed as a page
    assert f"<loc>{site.origin}/latest/</loc>" not in sitemap and sitemap.count("<url>") == 4


def test_declared_workspace_assets_under_a_report_prefix_keep_their_workspace_address():
    manifest = {"reports": [{"base": "/assets/"}], "paths": {
        "/assets/brand.png": {"key": "tenant-logo"}, "/assets/images/chart.png": {"report_id": "r3"}}}
    text = f'<img src="{ORIGIN}/assets/brand.png"><img src="{ORIGIN}/assets/images/chart.png">'
    assert public_urls.site_text(text, "https://tenant.test", manifest) == (
        '<img src="https://tenant.test/assets/brand.png"><img src="https://tenant.test/en-us/assets/images/chart.png">')


def test_report_pictures_are_served_as_images():
    from app.render.site import content_type
    for name in ("photo.jpg", "photo.jpeg", "chart.png", "cover.webp"):
        assert content_type("assets/images/" + name).startswith("image/"), name

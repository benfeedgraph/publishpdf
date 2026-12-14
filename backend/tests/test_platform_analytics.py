"""PublishPDF's own Google Analytics tag (PLATFORM_GA4_ID) on every workspace's published report
pages, beside the workspace's own tag: it always waits for the visitor's consent (one banner for
both), one ID is never configured twice, and it never reaches the dashboard's preview."""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.public import analytics_tags, ga_snippet, platform_ga4_id
from app.tenancy import Role
from tests.conftest import add_member, make_tenant
from tests.test_pipeline_e2e import admin_client, drain, upload  # noqa: F401

pytestmark = pytest.mark.usefixtures("old_reader")


def test_the_platform_tag_always_waits_for_consent_and_is_never_doubled():
    assert analytics_tags(None, True, None) == ([], [])
    assert analytics_tags("G-WORK123456", True, None) == ([], ["G-WORK123456"])
    assert analytics_tags(None, True, "G-PLAT1234") == ([], ["G-PLAT1234"])
    assert analytics_tags("G-WORK123456", True, "G-PLAT1234") == ([], ["G-WORK123456", "G-PLAT1234"])
    # a workspace that turned its banner off (with a recorded reason) loads its own tag at once;
    # PublishPDF's still waits for the visitor to accept
    assert analytics_tags("G-WORK123456", False, "G-PLAT1234") == (["G-WORK123456"], ["G-PLAT1234"])
    # the same ID in both places is configured once
    assert analytics_tags("G-PLAT1234", True, "G-PLAT1234") == ([], ["G-PLAT1234"])
    assert analytics_tags("G-PLAT1234", False, "G-PLAT1234") == ([], ["G-PLAT1234"])


def _configured(html: str) -> list[str]:
    """The IDs the snippet hands to ppdfGA, in order (now, then after consent)."""
    return [i for m in re.findall(r"ppdfGA\((\[[^\]]*\])\)", html) + re.findall(r"ids=(\[[^\]]*\]);", html)
            for i in json.loads(m)]


def test_one_banner_for_both_tags_and_one_loader():
    both = ga_snippet([], ["G-WORK123456", "G-PLAT1234"])
    assert both.count('id="ppdf-consent"') == 1 and both.count("gtag/js?id=") == 1
    assert _configured(both) == ["G-WORK123456", "G-PLAT1234"]
    mixed = ga_snippet(["G-WORK123456"], ["G-PLAT1234"])
    assert 'id="ppdf-consent"' in mixed and _configured(mixed) == ["G-WORK123456", "G-PLAT1234"]
    assert 'id="ppdf-consent"' not in ga_snippet(["G-WORK123456"], [])
    assert ga_snippet([], []) == ""
    # the older call form still means the same
    assert 'id="ppdf-consent"' in ga_snippet("G-WORK123456", True)
    assert 'id="ppdf-consent"' not in ga_snippet("G-WORK123456", False)


def test_a_setting_that_isnt_a_ga4_id_adds_no_tag(monkeypatch):
    monkeypatch.setattr(get_settings(), "platform_ga4_id", "GTM-THL8WLR5")
    assert platform_ga4_id() is None
    monkeypatch.setattr(get_settings(), "platform_ga4_id", " g-plat1234 ")
    assert platform_ga4_id() == "G-PLAT1234"
    monkeypatch.setattr(get_settings(), "platform_ga4_id", "")
    assert platform_ga4_id() is None


def test_the_platform_tag_is_on_every_workspaces_published_pages(admin_client, monkeypatch):  # noqa: F811
    admin, t, user = admin_client
    up = upload(admin, t, "acme_q2fy26_results.pdf", period="q4")
    rid, vid = up["report_id"], up["version"]["id"]
    drain()
    published = admin.post(f"/api/tenants/{t.id}/reports/{rid}/versions/{vid}/publish", json={"confirm_reviewed": True})
    assert published.status_code == 200, published.text
    monkeypatch.setattr(get_settings(), "platform_ga4_id", "G-PLAT1234")

    from app.public import app as public_app, clear_caches
    clear_caches()
    pub = TestClient(public_app)
    host = {"host": f"{t.slug}.preview.platform.example.com", "user-agent": "Mozilla/5.0"}
    # a workspace with no tag of its own: PublishPDF's, behind the banner
    page = pub.get("/fy2026/q4/results/", headers=host).text
    assert 'id="ppdf-consent"' in page and _configured(page) == ["G-PLAT1234"]
    # with its own tag too: both behind one banner
    assert admin.put(f"/api/tenants/{t.id}/analytics", json={"ga4_measurement_id": "G-WORK123456"}).status_code == 200
    clear_caches()
    page = pub.get("/fy2026/q4/results/", headers=host).text
    assert page.count('id="ppdf-consent"') == 1 and _configured(page) == ["G-WORK123456", "G-PLAT1234"]
    # banner turned off by the workspace: its own tag at once, PublishPDF's still after consent
    assert admin.put(f"/api/tenants/{t.id}/analytics", json={"ga4_measurement_id": "G-WORK123456", "consent_banner_enabled": False,
                                                             "consent_banner_off_ack": "Legal confirmed"}).status_code == 200
    clear_caches()
    page = pub.get("/fy2026/q4/results/", headers=host).text
    assert 'id="ppdf-consent"' in page and _configured(page) == ["G-WORK123456", "G-PLAT1234"]
    assert re.search(r'ppdfGA\(\["G-WORK123456"\]\)', page)
    # never in the dashboard's preview
    assert "G-PLAT1234" not in admin.get(f"/api/tenants/{t.id}/reports/{rid}/versions/{vid}/preview/").text
    # Another published workspace on the same platform origin has its own consent and destinations.
    other = make_tenant()
    add_member(other, user, Role.client_admin)
    second = upload(admin, other, "acme_q2fy26_results.pdf", period="q4")
    drain()
    version = f"/api/tenants/{other.id}/reports/{second['report_id']}/versions/{second['version']['id']}"
    assert admin.post(version + "/publish", json={"confirm_reviewed": True}).status_code == 200
    second_page = admin.get(f"/sites/{other.slug}/en-us/fy2026/q4/results/")
    assert second_page.status_code == 200
    assert _configured(second_page.text) == ["G-PLAT1234"]
    assert f"ppdf-consent:{other.id}:G-PLAT1234" in second_page.text
    assert f"ppdf-consent:{t.id}:G-PLAT1234" in page

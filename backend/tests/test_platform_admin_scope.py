"""A platform admin acting inside a workspace is scoped to that workspace, as its own admins are.

Before: tenant routes ran with app.platform_admin = on, so row-level security showed every
workspace's rows to a platform admin on a workspace page. Publishing then rebuilt the site from
every workspace's live reports (500 StorageError: another workspace's bundle isn't under this
one's storage), an upload could become a new version of another workspace's report of the same
year, period and type, and the report list listed other workspaces' reports. Platform-wide views
(/api/admin/...) still see every workspace."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text

from app import db, storage
from app.reports import SITE_MANIFEST
from app.tenancy import Role, system_context, worker_context
from tests.conftest import add_member, make_tenant, make_user, sign_in
from tests.test_pipeline_e2e import drain, upload

# These tests build reports with the old reader (or features on the schema it builds): PIPELINE_V2 off
# for them. Production builds only with v2 (tests/test_v2_only.py).
pytestmark = pytest.mark.usefixtures("old_reader")


def _two_workspaces(client):
    """B has a published Q2 FY2026 results report (made by B's own admin); A is empty."""
    a, b = make_tenant("Alpha Ltd"), make_tenant("Beta Ltd")
    owner_b = make_user()
    add_member(b, owner_b, Role.client_admin)
    sign_in(client, owner_b)
    up = upload(client, b, "acme_q2fy26_results.pdf")
    drain()
    r = client.post(f"/api/tenants/{b.id}/reports/{up['report_id']}/versions/{up['version']['id']}/publish",
                    json={"confirm_reviewed": True})
    assert r.status_code == 200, r.text
    return a, b, up["report_id"]


def test_a_platform_admins_upload_and_publish_stay_in_their_workspace(client):
    a, b, b_report = _two_workspaces(client)
    admin = make_user(platform_admin=True)
    add_member(a, admin, Role.client_admin)
    sign_in(client, admin)
    # the same year, period and type as B's report: a new report of A, never a version of B's
    up = upload(client, a, "acme_q2fy26_results.pdf")
    assert up["report_id"] != b_report
    with db.session(system_context()) as s:
        rows = s.execute(text("SELECT r.tenant_id AS rt, v.tenant_id AS vt FROM report_versions v "
                              "JOIN reports r ON r.id = v.report_id WHERE v.id = :v"), {"v": up["version"]["id"]}).one()
        assert rows.rt == rows.vt == a.id
        assert s.execute(text("SELECT count(*) FROM report_versions WHERE report_id = :r"), {"r": b_report}).scalar() == 1
    drain()
    # the workspace's list shows its own reports only
    listed = [r["id"] for r in client.get(f"/api/tenants/{a.id}/reports").json()["reports"]]
    assert listed == [up["report_id"]]
    # publishing rebuilds this workspace's site from its own live reports only
    r = client.post(f"/api/tenants/{a.id}/reports/{up['report_id']}/versions/{up['version']['id']}/publish",
                    json={"confirm_reviewed": True})
    assert r.status_code == 200, r.text
    manifest = json.loads(storage.get(worker_context(a.id), SITE_MANIFEST))
    assert {e["report_id"] for e in manifest["paths"].values() if e.get("report_id")} == {up["report_id"]}
    other = json.loads(storage.get(worker_context(b.id), SITE_MANIFEST))
    assert {e["report_id"] for e in other["paths"].values() if e.get("report_id")} == {b_report}


def test_a_platform_admin_not_a_member_works_in_a_workspace_and_sees_only_it(client):
    a, b, b_report = _two_workspaces(client)
    admin = make_user(platform_admin=True)
    sign_in(client, admin)
    assert client.get(f"/api/tenants/{a.id}/reports").json()["reports"] == []
    assert [r["id"] for r in client.get(f"/api/tenants/{b.id}/reports").json()["reports"]] == [b_report]
    assert client.get(f"/api/tenants/{a.id}/reports/{b_report}").status_code == 404
    assert client.get(f"/api/tenants/{a.id}/settings").status_code == 200
    # platform-wide views still see every workspace
    ids = {t["id"] for t in client.get("/api/admin/tenants").json()["tenants"]}
    assert {str(a.id), str(b.id)} <= ids
    detail = client.get(f"/api/admin/tenants/{b.id}").json()
    assert [r["id"] for r in detail["reports"]] == [b_report]
    assert uuid.UUID(b_report)

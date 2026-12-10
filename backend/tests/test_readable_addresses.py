"""Readable dashboard addresses: /{workspace}/reports/{report}/{step}?version=3&item=12.

The names they are made of (workspace and report slugs), the report lookup by name and its
tenancy (another workspace's name answers exactly as a name that doesn't exist), the item
numbers that stay with an item through re-checks, and migration 0016's backfill."""

from __future__ import annotations

import os
import uuid
from collections import Counter

import pytest
from sqlalchemy import create_engine, text

from app import db, slugs
from app.models import ValidationIssue
from app.reports import number_items
from app.tenancy import Role, system_context
from tests.conftest import add_member, make_tenant, make_user, sign_in, uniq
from tests.test_pipeline_e2e import admin_client, drain, upload  # noqa: F401

# These tests build reports with the old reader (or features on the schema it builds): PIPELINE_V2 off
# for them. Production builds only with v2 (tests/test_v2_only.py).
pytestmark = pytest.mark.usefixtures("old_reader")

UUID_TEXT = "af2ef6cc-f15a-417f-b0af-36e4c755642a"


# ------------------------------------------------------------------ names


def test_names_read_as_words():
    assert slugs.slugify("Hindustan Unilever Ltd.") == "hindustan-unilever-ltd"
    assert slugs.slugify("Société Générale & Cie") == "societe-generale-cie"
    assert slugs.slugify("") == "" and slugs.slugify(None) == ""
    free = set().__contains__
    assert slugs.workspace_slug("Acme Industries Limited", free) == "acme-industries-limited"
    assert slugs.workspace_slug("Acme", {"acme", "acme-2"}.__contains__) == "acme-3"
    # a dashboard page's name, an id or a name without letters never becomes a workspace's name
    assert slugs.workspace_slug("Admin", free) == "admin-workspace"
    assert slugs.workspace_slug("Login", free) == "login-workspace"
    # The demo account's workspace is "demo": a company called Demo gets its own.
    assert slugs.workspace_slug("Demo", free) == "demo-workspace"
    assert not slugs.workspace_slug_ok("demo")
    assert slugs.workspace_slug(UUID_TEXT, free) == "workspace"
    assert slugs.workspace_slug("株式会社", free) == "workspace"
    for bad in (UUID_TEXT, "admin", "t", "login", "", None, "-x", "UPPER"):
        assert not slugs.workspace_slug_ok(bad), bad
    assert slugs.workspace_slug_ok("acme-2")
    title = slugs.report_title("Q2 FY2026", "quarterly_results")
    assert title == "Q2 FY2026 quarterly results"
    assert slugs.report_slug(title, free) == "q2-fy2026-quarterly-results"
    assert slugs.report_slug(title, {"q2-fy2026-quarterly-results"}.__contains__) == "q2-fy2026-quarterly-results-2"
    long = slugs.report_slug("x" * 200, {"x" * 80}.__contains__)
    assert long == "x" * 78 + "-2" and len(long) == 80


def test_signup_and_admin_never_give_a_workspace_a_page_name(client):
    admin = make_user(platform_admin=True)
    sign_in(client, admin)
    for slug in ("admin", "login", "t", UUID_TEXT):
        r = client.post("/api/admin/tenants", json={"name": "X", "slug": slug})
        assert r.status_code == 422, (slug, r.text)
    ok = uniq("ws")
    assert client.post("/api/admin/tenants", json={"name": "X", "slug": ok}).status_code == 201


# ------------------------------------------------------------------ reports by name


def _slug_of(rid: str) -> str | None:
    with db.session(system_context()) as s:
        return s.scalar(text("SELECT slug FROM reports WHERE id = :id"), {"id": rid})


def test_a_report_is_named_from_its_title_once_and_keeps_the_name(admin_client):
    client, t, _ = admin_client
    up = upload(client, t, "acme_q2fy26_results.pdf")
    assert up["report_slug"] == "q2-fy2026-quarterly-results" == _slug_of(up["report_id"])
    got = client.get(f"/api/tenants/{t.id}/reports/by-slug/q2-fy2026-quarterly-results")
    assert got.status_code == 200 and got.json()["id"] == up["report_id"]
    assert got.json() == client.get(f"/api/tenants/{t.id}/reports/{up['report_id']}").json()
    listed = client.get(f"/api/tenants/{t.id}/reports").json()["reports"]
    assert [r["slug"] for r in listed] == ["q2-fy2026-quarterly-results"]

    # the title changes (the company writes its year "FY26" now): the address doesn't
    again = upload(client, t, "acme_q2fy26_results.pdf", fiscal_year="FY26")
    assert again["report_id"] == up["report_id"] and again["report_slug"] == "q2-fy2026-quarterly-results"
    assert client.get(f"/api/tenants/{t.id}/reports/{up['report_id']}").json()["period_label"] == "Q2 FY26"

    # another report whose title gives a name already used gets "-2"
    with db.session(system_context()) as s:
        s.execute(text("UPDATE reports SET slug = 'q3-fy2026-quarterly-results' WHERE id = :id"), {"id": up["report_id"]})
    q3 = upload(client, t, "acme_q2fy26_results.pdf", period="q3")
    assert q3["report_slug"] == "q3-fy2026-quarterly-results-2"

    # a deleted report gives its name up: the same title uploaded again takes it
    assert client.delete(f"/api/tenants/{t.id}/reports/{q3['report_id']}").status_code == 204
    assert client.get(f"/api/tenants/{t.id}/reports/by-slug/q3-fy2026-quarterly-results-2").status_code == 404
    q3b = upload(client, t, "acme_q2fy26_results.pdf", period="q3")
    assert q3b["report_id"] != q3["report_id"] and q3b["report_slug"] == "q3-fy2026-quarterly-results-2"


def test_another_workspaces_names_answer_as_names_that_dont_exist(client):
    a, b = make_tenant("Alpha Ltd"), make_tenant("Beta Ltd")
    ua, ub = make_user(), make_user()
    add_member(a, ua, Role.client_admin)
    add_member(b, ub, Role.client_admin)
    sign_in(client, ub)
    theirs = upload(client, b, "acme_q2fy26_results.pdf")
    client.cookies.clear()
    sign_in(client, ua)
    mine = upload(client, a, "acme_q2fy26_results.pdf", period="q1")

    def get(tenant_id, slug):
        r = client.get(f"/api/tenants/{tenant_id}/reports/by-slug/{slug}")
        return r.status_code, r.json()

    # under my workspace: their report's name, their report's id and a made-up name look the same
    missing = get(a.id, "no-such-report")
    assert missing == (404, {"detail": "Report not found."})
    assert get(a.id, theirs["report_slug"]) == missing
    assert get(a.id, theirs["report_id"]) == missing
    # under their workspace: refused as a workspace that doesn't exist, whatever the name
    nowhere = get(uuid.uuid4(), "no-such-report")
    assert nowhere == (404, {"detail": "Not found."})
    assert get(b.id, theirs["report_slug"]) == nowhere
    assert get(b.id, "no-such-report") == nowhere
    # my own report: by its name, never by its id once it has a name
    assert get(a.id, mine["report_slug"])[0] == 200
    assert get(a.id, mine["report_id"]) == missing
    # names that aren't address-shaped are just not found
    for odd in ("A B", "x" * 200, "%00", "-x-"):
        assert client.get(f"/api/tenants/{a.id}/reports/by-slug/{odd}").status_code == 404


def test_a_report_made_before_names_is_found_by_its_id(admin_client):
    client, t, _ = admin_client
    up = upload(client, t, "acme_q2fy26_results.pdf")
    with db.session(system_context()) as s:
        s.execute(text("UPDATE reports SET slug = NULL WHERE id = :id"), {"id": up["report_id"]})
    r = client.get(f"/api/tenants/{t.id}/reports/by-slug/{up['report_id']}")
    assert r.status_code == 200 and r.json()["id"] == up["report_id"] and r.json()["slug"] is None


# ------------------------------------------------------------------ item numbers


def test_items_keep_their_numbers_through_a_recheck(admin_client):
    """?item=12 names the same item after a re-check: the edit of one value re-runs the checks,
    and every item found again keeps its number."""
    client, t, _ = admin_client
    up = upload(client, t, "acme_q2fy26_broken_text_layer.pdf", period="q1")
    rid, vid = up["report_id"], up["version"]["id"]
    drain()
    base = f"/api/tenants/{t.id}/reports/{rid}/versions/{vid}"
    before = client.get(f"{base}/issues", params={"status": ""}).json()["issues"]
    nos = [i["no"] for i in before]
    assert before and all(isinstance(n, int) and n > 0 for n in nos) and len(set(nos)) == len(nos)
    key = lambda i: (i["check"], i["fid"], i["page"], i["section_id"], i["message"])  # noqa: E731
    seeded = next(i for i in before if i["expected"] == "46.20")
    r = client.post(f"{base}/issues/{seeded['id']}/resolve", json={"action": "edit", "value": "48.20", "note": "as printed"})
    assert r.status_code == 200, r.text
    # an edit waits for Apply changes (no build after each decision); applying builds it once
    assert client.get(base).json()["changes_pending"] is True
    applied = client.post(f"{base}/apply-changes")
    assert applied.status_code == 202, applied.text
    assert applied.json()["job_id"] and applied.json()["estimate"]["seconds"] > 0
    drain()
    assert client.get(base).json()["changes_pending"] is False
    after = client.get(f"{base}/issues", params={"status": ""}).json()["issues"]
    assert {i["id"] for i in after}.isdisjoint({i["id"] for i in before})       # a new run's rows
    nos_after = [i["no"] for i in after]
    assert len(set(nos_after)) == len(nos_after)
    once = lambda items: {k: n for k, n in Counter(map(key, items)).items() if n == 1}  # noqa: E731
    both = once(before).keys() & once(after).keys()
    was = {key(i): i["no"] for i in before}
    kept = [(i["no"], was[key(i)]) for i in after if key(i) in both]
    assert kept and all(a == b for a, b in kept)
    # a reviewer's flag is a new item: a number no item of the version has had
    fid = next(i["fid"] for i in after if i["fid"])
    flag = client.post(f"{base}/flags", json={"fid": fid, "note": "please look again"})
    assert flag.status_code == 201, flag.text
    assert flag.json()["no"] > max(nos + nos_after)


def test_numbering_carries_numbers_and_gives_new_items_new_ones(admin_client):
    client, t, _ = admin_client
    up = upload(client, t, "acme_q2fy26_results.pdf", period="h1")
    vid = uuid.UUID(up["version"]["id"])
    ctx = system_context()

    def add(run, rows):
        with db.session(ctx) as s:
            for check, fid, page in rows:
                s.add(ValidationIssue(tenant_id=t.id, version_id=vid, run_no=run, check_name=check, severity="warning",
                                      fid=fid, page=page, message=f"{check} {fid}"))
            s.flush()
            number_items(s, vid, run)

    def numbers(run):
        with db.session(ctx) as s:
            return {(r.check_name, r.fid): r.item_no for r in s.execute(text(
                "SELECT check_name, fid, item_no FROM validation_issues WHERE version_id = :v AND run_no = :r"),
                {"v": vid, "r": run})}

    add(1, [("arithmetic", "f1", 1), ("arithmetic", "f2", 1), ("cross_table", "f1", 2)])
    one = numbers(1)
    assert sorted(one.values()) == [1, 2, 3]
    add(2, [("cross_table", "f1", 2), ("arithmetic", "f9", 3), ("arithmetic", "f1", 1)])
    two = numbers(2)
    assert two[("cross_table", "f1")] == one[("cross_table", "f1")]
    assert two[("arithmetic", "f1")] == one[("arithmetic", "f1")]
    assert two[("arithmetic", "f9")] == 4                     # never an earlier item's number


# ------------------------------------------------------------------ migration 0016


def test_migration_names_workspaces_reports_and_numbers_items():
    from alembic import command
    from alembic.config import Config

    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "migrations"))
    owner = create_engine(os.environ["DATABASE_OWNER_URL"])
    command.downgrade(cfg, "0015")
    try:
        tag = uuid.uuid4().hex[:8]
        with owner.begin() as c:
            c.execute(text("SELECT set_config('app.system', 'on', true)"))
            ids = {}
            for key, slug, name in (("uuid", str(uuid.uuid4()), f"Zephyr {tag} Holdings"),
                                    ("page", "admin", f"Quill {tag}"),
                                    ("fine", f"kept-{tag}", f"Kept {tag}")):
                ids[key] = c.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :n) RETURNING id"),
                                     {"s": slug, "n": name}).scalar()
            t = ids["uuid"]

            made = iter(range(10, 0, -1))      # minutes ago: the reports below are made in this order

            def report(fy, period, label, deleted=False):
                return c.execute(text("""INSERT INTO reports (tenant_id, company_name, report_type, fiscal_year, period,
                                         currency, reporting_unit, fiscal_year_label, deleted_at, created_at)
                                         VALUES (:t, 'X', 'quarterly_results', :fy, :p, 'INR', 'crore', :l,
                                                 CASE WHEN :d THEN now() END, now() - make_interval(mins => :ago))
                                         RETURNING id"""),
                                 {"t": t, "fy": fy, "p": period, "l": label, "d": deleted, "ago": next(made)}).scalar()
            r1 = report(2026, "q2", None)                    # Q2 FY2026 (the oldest keeps the plain name)
            r2 = report(2025, "q2", "FY2026")                # also reads "Q2 FY2026": -2
            r3 = report(2026, "fy", "FY2025-26")             # FY2025-26
            gone = report(2024, "q2", "FY2026", deleted=True)
            src = c.execute(text("""INSERT INTO source_files (tenant_id, sha256, storage_key, original_filename, size_bytes, page_count)
                                    VALUES (:t, :sha, 'k', 'a.pdf', 1, 1) RETURNING id"""), {"t": t, "sha": tag * 8}).scalar()
            v = c.execute(text("""INSERT INTO report_versions (tenant_id, report_id, version_no, source_file_id, source_sha256)
                                  VALUES (:t, :r, 1, :src, :sha) RETURNING id"""), {"t": t, "r": r1, "src": src, "sha": tag * 8}).scalar()
            for run, page in ((1, 3), (1, 1), (2, 2), (2, 1)):
                c.execute(text("""INSERT INTO validation_issues (tenant_id, version_id, run_no, check_name, severity, page, message)
                                  VALUES (:t, :v, :run, 'arithmetic', 'warning', :p, 'm')"""), {"t": t, "v": v, "run": run, "p": page})
    finally:
        command.upgrade(cfg, "head")
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.system', 'on', true)"))
        names = dict(c.execute(text("SELECT id, slug FROM tenants WHERE id = ANY(:ids)"), {"ids": list(ids.values())}).all())
        assert names[ids["uuid"]] == f"zephyr-{tag}-holdings"
        assert names[ids["page"]] == f"quill-{tag}"
        assert names[ids["fine"]] == f"kept-{tag}"
        rs = dict(c.execute(text("SELECT id, slug FROM reports WHERE tenant_id = :t"), {"t": t}).all())
        assert rs[r1] == "q2-fy2026-quarterly-results"
        assert rs[r2] == "q2-fy2026-quarterly-results-2"
        assert rs[r3] == "fy2025-26-quarterly-results"
        assert rs[gone] == "q2-fy2026-quarterly-results-3"   # never clashes with a report in use
        items = c.execute(text("SELECT run_no, page, item_no FROM validation_issues WHERE version_id = :v ORDER BY run_no, item_no"),
                          {"v": v}).all()
        assert [(r.run_no, r.page, r.item_no) for r in items] == [(1, 1, 1), (1, 3, 2), (2, 1, 1), (2, 2, 2)]
    owner.dispose()

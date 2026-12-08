"""Usage over a date range: per-day totals split by feature, report or model, the period
before, failed requests, the request log's filters and pages, and both CSV downloads."""

from __future__ import annotations

import csv
import hashlib
import io
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app import db
from app.tenancy import Role, system_context
from tests.conftest import add_member, make_tenant, make_user, sign_in

TODAY = datetime.now(timezone.utc).date()


class _Clock(datetime):
    """The routes' clock in these tests: today is TODAY (worked out once, when the tests are
    loaded), whatever the real clock says by the time a test runs, so a run that crosses midnight
    UTC can't put the test's dates and the route's "today" on two sides of it."""
    @classmethod
    def now(cls, tz=None):
        noon = datetime(TODAY.year, TODAY.month, TODAY.day, 12, tzinfo=timezone.utc)
        return noon if tz is None else noon.astimezone(tz)


@pytest.fixture(autouse=True)
def _pinned_today(monkeypatch):
    from app.api import settings_routes
    monkeypatch.setattr(settings_routes, "datetime", _Clock)


def _at(d: date, hour: int = 10) -> datetime:
    return datetime(d.year, d.month, d.day, hour, tzinfo=timezone.utc)


def _report(t, company: str, period: str, report_type: str) -> uuid.UUID:
    """A report with one version, straight into the tables (no PDF needed for usage)."""
    with db.session(system_context()) as s:
        sha = hashlib.sha256(uuid.uuid4().bytes).hexdigest()
        sf = s.scalar(text("""INSERT INTO source_files (tenant_id, sha256, storage_key, original_filename, size_bytes, page_count)
                              VALUES (:t, :sha, 'k', 'x.pdf', 1, 30) RETURNING id"""), {"t": t.id, "sha": sha})
        rid = s.scalar(text("""INSERT INTO reports (tenant_id, company_name, report_type, fiscal_year, period, currency, reporting_unit)
                               VALUES (:t, :c, :rt, 2026, :p, 'INR', 'crore') RETURNING id"""),
                       {"t": t.id, "c": company, "rt": report_type, "p": period})
        vid = s.scalar(text("""INSERT INTO report_versions (tenant_id, report_id, version_no, source_file_id, source_sha256)
                               VALUES (:t, :r, 1, :sf, :sha) RETURNING id"""), {"t": t.id, "r": rid, "sf": sf, "sha": sha})
    return vid


def _use(t, when: datetime, *, feature="page_layout", model="gemini-2.5-flash", version=None, usd=0.05,
         tin=1000, tout=100, ok=True):
    with db.session(system_context()) as s:
        s.execute(text("""INSERT INTO ai_usage (tenant_id, version_id, feature, provider, model, input_tokens, output_tokens,
                                                usd, credits, ok, created_at)
                          VALUES (:t, :v, :f, 'gemini', :m, :tin, :tout, :usd, :c, :ok, :at)"""),
                  {"t": t.id, "v": version, "f": feature, "m": model, "tin": tin, "tout": tout, "usd": usd,
                   "c": usd / 0.01, "ok": ok, "at": when})


@pytest.fixture
def workspace(client):
    t, u = make_tenant(), make_user()
    add_member(t, u, Role.client_reviewer)            # reading usage needs no admin role
    sign_in(client, u)
    return client, t


def _q(**kw) -> str:
    return "&".join(f"{k}={v}" for k, v in kw.items() if v is not None)


def test_range_totals_compare_with_the_period_before_and_count_failures(workspace):
    client, t = workspace
    start = TODAY - timedelta(days=29)
    _use(t, _at(start), usd=0.10)                                         # 10 credits
    _use(t, _at(TODAY), feature="ai_check", usd=0.0333, ok=False)         # 3.33 credits, failed
    _use(t, _at(TODAY, 11), feature="ai_check", usd=0.0101)               # 1.01
    _use(t, _at(start - timedelta(days=1)), usd=0.05)                     # previous period
    _use(t, _at(start - timedelta(days=30)), usd=0.07)                    # previous period, first day
    _use(t, _at(start - timedelta(days=31)), usd=0.99)                    # before both
    r = client.get(f"/api/tenants/{t.id}/ai-usage/range?{_q(**{'from': start, 'to': TODAY})}")
    assert r.status_code == 200, r.text
    u = r.json()
    assert u["days"] == 30 and len(u["series"]) == 30 and u["series"][0]["date"] == start.isoformat()
    tot = u["totals"]
    assert tot["requests"] == 3 and tot["failed"] == 1 and tot["credits"] == 15          # 14.34 rounds up
    assert tot["credits_exact"] == pytest.approx(14.34) and tot["usd"] == pytest.approx(0.1434)
    assert tot["tokens"] == 3 * 1100
    prev = u["previous"]
    assert prev["from"] == (start - timedelta(days=30)).isoformat() and prev["to"] == (start - timedelta(days=1)).isoformat()
    assert prev["requests"] == 2 and prev["credits"] == 12
    last = u["series"][-1]
    assert last["credits_exact"] == pytest.approx(4.34) and last["by"]["ai_check"]["requests"] == 2
    assert sum(d["requests"] for d in u["series"]) == 3
    assert [g["key"] for g in u["groups"]] == ["page_layout", "ai_check"]
    assert u["groups"][0]["label"] == "AI layout of design pages"
    # unset range = the last 30 days
    assert client.get(f"/api/tenants/{t.id}/ai-usage/range").json()["from"] == start.isoformat()


def test_group_by_report_keeps_four_folds_the_rest_and_untied_use(workspace):
    client, t = workspace
    names = [("Alpha Ltd", "q1", "quarterly_results"), ("Beta Ltd", "q2", "quarterly_results"),
             ("Gamma Ltd", "q3", "quarterly_results"), ("Delta Ltd", "q4", "quarterly_results"),
             ("Epsilon Ltd", "h1", "quarterly_results")]
    versions = [_report(t, *n) for n in names]
    for i, v in enumerate(versions):
        _use(t, _at(TODAY), version=v, usd=0.01 * (10 - i))
    _use(t, _at(TODAY), version=None, usd=0.02)
    u = client.get(f"/api/tenants/{t.id}/ai-usage/range?group=report").json()
    keys = [g["key"] for g in u["groups"]]
    assert len(keys) == 6 and keys[-2:] == ["none", "other"]
    assert [g["label"] for g in u["groups"][:4]] == ["Alpha Ltd · Q1 FY2026", "Beta Ltd · Q2 FY2026",
                                                     "Gamma Ltd · Q3 FY2026", "Delta Ltd · Q4 FY2026"]
    assert u["groups"][0]["report_id"] and u["groups"][4]["label"] == "Not tied to a report"
    assert u["groups"][5]["label"] == "Other reports" and u["groups"][5]["credits_exact"] == pytest.approx(6.0)
    by_model = client.get(f"/api/tenants/{t.id}/ai-usage/range?group=model").json()
    assert [g["key"] for g in by_model["groups"]] == ["gemini-2.5-flash"]
    assert client.get(f"/api/tenants/{t.id}/ai-usage/range?group=colour").status_code == 422


def test_ranges_must_make_sense(workspace):
    client, t = workspace
    r = client.get(f"/api/tenants/{t.id}/ai-usage/range?from=2026-03-02&to=2026-03-01")
    assert r.status_code == 400 and "ends before it starts" in r.json()["detail"]
    r = client.get(f"/api/tenants/{t.id}/ai-usage/range?from=2024-01-01&to=2026-01-01")
    assert r.status_code == 400 and "year or less" in r.json()["detail"]
    assert client.get(f"/api/tenants/{t.id}/ai-usage/range?from=nope").status_code == 422


def test_request_log_filters_and_pages(workspace):
    client, t = workspace
    v = _report(t, "Acme Ltd", "q2", "quarterly_results")
    for i in range(20):
        _use(t, _at(TODAY, 0) + timedelta(minutes=i), feature="ai_check" if i % 2 else "page_layout",
             model="claude-sonnet-4.5" if i % 5 == 0 else "gemini-2.5-flash", version=v if i < 12 else None, ok=i != 7)
    base = f"/api/tenants/{t.id}/ai-usage/requests"
    p1 = client.get(base).json()
    assert p1["total"] == 20 and p1["page_size"] == 15 and len(p1["rows"]) == 15
    assert p1["rows"][0]["at"] > p1["rows"][-1]["at"]                                   # newest first
    p2 = client.get(base + "?page=2").json()
    assert len(p2["rows"]) == 5 and not {r["at"] for r in p2["rows"]} & {r["at"] for r in p1["rows"]}
    opts = p1["options"]
    assert {f["key"] for f in opts["features"]} == {"ai_check", "page_layout"}
    assert opts["models"] == ["claude-sonnet-4.5", "gemini-2.5-flash"]
    assert opts["reports"][0]["label"] == "Acme Ltd · Q2 FY2026" and opts["reports"][-1]["key"] == "none"
    assert client.get(base + "?feature=ai_check").json()["total"] == 10
    assert client.get(base + "?model=claude-sonnet-4.5").json()["total"] == 4
    assert client.get(base + f"?report={opts['reports'][0]['key']}").json()["total"] == 12
    assert client.get(base + "?report=none").json()["total"] == 8
    failed = client.get(base + "?status=failed").json()
    assert failed["total"] == 1 and failed["rows"][0]["ok"] is False
    assert client.get(base + "?status=ok&feature=ai_check").json()["total"] == 9
    assert client.get(base + "?report=drop table").status_code == 422
    assert client.get(base + "?status=maybe").status_code == 422
    out = client.get(base + f"?from={TODAY - timedelta(days=60)}&to={TODAY - timedelta(days=31)}").json()
    assert out["total"] == 0 and out["options"]["features"] == []


def test_both_csv_downloads(workspace):
    client, t = workspace
    for i in range(3):
        _use(t, _at(TODAY - timedelta(days=i)), feature="ai_check" if i else "page_layout")
    r = client.get(f"/api/tenants/{t.id}/ai-usage/requests.csv?feature=ai_check")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0][:4] == ["time_utc", "report", "version", "feature"] and len(rows) == 3
    assert all(row[3] == "AI double-check of flagged figures" for row in rows[1:])
    r = client.get(f"/api/tenants/{t.id}/ai-usage/range.csv?group=feature")
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == ["date_utc", "feature", "requests", "tokens", "usd", "credits"] and len(rows) == 4


def test_usage_is_per_workspace(client):
    a, b, ua = make_tenant(), make_tenant(), make_user()
    add_member(a, ua, Role.client_admin)
    _use(b, _at(TODAY))
    sign_in(client, ua)
    assert client.get(f"/api/tenants/{a.id}/ai-usage/range").json()["totals"]["requests"] == 0
    assert client.get(f"/api/tenants/{a.id}/ai-usage/requests").json()["total"] == 0
    for path in ("range", "requests", "range.csv", "requests.csv"):
        assert client.get(f"/api/tenants/{b.id}/ai-usage/{path}").status_code == 404

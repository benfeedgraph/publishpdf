"""Validation checks against seeded errors, the LLM-never-touches-figures rule, the
rendered-page check, the DNS state machine, theme contrast, and RLS on report tables."""

from __future__ import annotations

import json
import ssl
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import ProgrammingError

from app import db, domains, validation
from app.extraction import classify
from app.extraction.schema_builder import extract
from app.render import site
from app.render import theme as theming

# These tests build reports with the old reader (or features on the schema it builds): PIPELINE_V2 off
# for them. Production builds only with v2 (tests/test_v2_only.py).
pytestmark = pytest.mark.usefixtures("old_reader")

CORPUS = Path(__file__).resolve().parents[2] / "corpus" / "synthetic"
META = {"company_name": "Acme Industries Limited", "report_type": "quarterly_results", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore"}


@lru_cache
def _clean():
    data = (CORPUS / "acme_q2fy26_results.pdf").read_bytes()
    schema, artifact = extract(data, META)
    return data, schema, artifact


def clean():
    data, schema, artifact = _clean()
    return data, deepcopy(schema), artifact


def fig_by_raw(schema, raw, role="cell"):
    return next(f for f in schema["figures"].values() if f["raw"] == raw and f.get("role") == role)


def checks(schema, data, artifact, bundle=None, reextract=True):
    issues, _ = validation.run_all(schema, data, artifact, bundle, threshold=0.95, reextract=reextract)
    return issues


# ------------------------------------------------------------------ seeded errors


def test_clean_document_has_no_blocking_issues():
    data, schema, artifact = clean()
    bundle = site.render_report(schema, theme=theming.validate({}), disclaimer="d")
    issues = checks(schema, data, artifact, bundle)
    assert [i for i in issues if i.severity == "blocking"] == []


def test_seeded_wrong_digit_is_caught_by_traceability_and_reextraction():
    data, schema, artifact = clean()
    f = fig_by_raw(schema, "1,180.40")
    f["raw"], f["value"] = "1,186.40", "1186.40"            # one digit wrong
    issues = checks(schema, data, artifact)
    mine = [i for i in issues if i.fid == f["id"] and i.severity == "blocking"
            and i.check in ("traceability", "re_extraction", "low_confidence")]
    # Both checks catch it; the reviewer sees it once, noting the other check agreed.
    assert len(mine) == 1 and mine[0].check == "re_extraction"
    assert "source trace" in mine[0].message


def test_seeded_sign_flip_is_caught():
    data, schema, artifact = clean()
    f = fig_by_raw(schema, "(12.30)")
    f["raw"], f["value"], f["negative"] = "12.30", "12.30", False
    issues = checks(schema, data, artifact)
    assert any(i.fid == f["id"] and i.check == "re_extraction" for i in issues)


def test_seeded_total_error_is_caught_by_arithmetic():
    data, schema, artifact = clean()
    # "Total income" for Q1 FY26 is 1,222.15 in the PDF; change the component instead so
    # the total no longer adds up in exactly one column.
    f = fig_by_raw(schema, "41.75")
    f["value"] = "44.75"
    issues = validation.check_arithmetic(schema)
    hit = [i for i in issues if i.check == "arithmetic" and i.severity == "blocking"]
    assert hit and hit[0].actual == "1,222.15" and hit[0].expected == "1225.15"


def test_balance_sheet_imbalance_is_blocking():
    _, schema, _ = clean()
    f = fig_by_raw(schema, "3,781.00")          # total assets, current period
    f["value"] = "3781.50"
    issues = validation.check_arithmetic(schema)
    assert any("Total assets don't equal" in i.message and i.severity == "blocking" for i in issues)


def test_stated_percentage_change_is_checked():
    _, schema, _ = clean()
    f = fig_by_raw(schema, "12.4%")
    f["value"] = "14.4"
    issues = validation.check_arithmetic(schema)
    assert any(i.fid == f["id"] and "Stated change" in i.message for i in issues)


def test_mixed_crore_and_lakh_without_label_is_blocking():
    _, schema, _ = clean()
    schema["units_mentioned"] = ["crore", "lakh"]
    tbl = next(b for s in schema["sections"] for b in s["blocks"] if b["type"] == "table")
    tbl["unit_source"] = "report_metadata"
    issues = validation.check_period_unit(schema)
    assert any(i.severity == "blocking" and "crore and lakh" in i.message for i in issues)


def test_period_mismatch_with_column_is_blocking():
    _, schema, _ = clean()
    f = fig_by_raw(schema, "1,180.40")
    f["period"] = {"raw": "Q2 FY25", "key": "quarter2:FY2025"}
    issues = validation.check_period_unit(schema)
    assert any(i.fid == f["id"] and i.severity == "blocking" for i in issues)


def test_low_confidence_ocr_value_needs_a_person():
    _, schema, _ = clean()
    f = fig_by_raw(schema, "48.20")
    f["method"], f["confidence"] = "ocr", 0.6
    issues = validation.check_low_confidence(schema, 0.95)
    assert any(i.fid == f["id"] and i.severity == "blocking" for i in issues)


def test_completeness_flags_uncaptured_numbers():
    data, schema, artifact = clean()
    victim = fig_by_raw(schema, "89.95")
    del schema["figures"][victim["id"]]
    issues = validation.check_completeness(schema, __import__("pymupdf").open(stream=data, filetype="pdf"), artifact)
    assert any(i.page == 2 and i.check == "completeness" for i in issues)


def test_confirmation_resolves_only_at_the_confirmed_value():
    data, schema, artifact = clean()
    f = fig_by_raw(schema, "1,180.40")
    f["raw"] = "1,186.40"
    f["review"] = {"action": "confirm", "raw": "1,180.40"}   # confirmed a *different* value earlier
    issues = checks(schema, data, artifact, reextract=False)
    validation.apply_reviews(issues, schema)
    assert any(i.fid == f["id"] and i.status == "open" for i in issues)
    f["review"] = {"action": "confirm", "raw": "1,186.40"}
    issues = checks(schema, data, artifact, reextract=False)
    validation.apply_reviews(issues, schema)
    assert all(i.status == "resolved" for i in issues if i.fid == f["id"])


# ------------------------------------------------------------------ rendered page check


def _bundle(schema):
    return site.render_report(schema, theme=theming.validate({}), disclaimer="Filed under Rule 33 of 2015.")


def test_rendered_page_check_passes_on_generated_pages_and_ignores_disclaimer_digits():
    _, schema, _ = clean()
    assert validation.check_bundle(schema, _bundle(schema)) == []


def test_rendered_page_check_catches_a_number_not_in_the_schema():
    _, schema, _ = clean()
    b = _bundle(schema)
    key = "fy2026/q2/results/index.html"
    b[key] = b[key].replace(b"</main>", b"<p>Revenue up 99.9%</p></main>")
    issues = validation.check_bundle(schema, b)
    assert any(i.actual == "99.9%" and i.severity == "blocking" for i in issues)


def test_rendered_page_check_catches_an_altered_figure():
    _, schema, _ = clean()
    f = fig_by_raw(schema, "1,234.56")
    b = _bundle(schema)
    key = "fy2026/q2/results/index.html"
    b[key] = b[key].replace(f'data-fig="{f["id"]}">1,234.56<'.encode(), f'data-fig="{f["id"]}">1,243.56<'.encode())
    issues = validation.check_bundle(schema, b)
    assert any(i.fid == f["id"] and i.actual == "1,243.56" for i in issues)


def test_rendered_page_check_catches_numbers_in_title_and_jsonld():
    _, schema, _ = clean()
    b = _bundle(schema)
    key = "fy2026/q2/results/index.html"
    b[key] = b[key].replace(b"<title>", b"<title>Up 42% \xc2\xb7 ", 1)
    b[key] = b[key].replace(b'"inLanguage": "en"', b'"inLanguage": "en", "revenue": 1234.5', 1)
    issues = validation.check_bundle(schema, b)
    assert {"42%", "1234.5"} <= {i.actual for i in issues}


def test_markdown_numbers_must_come_from_the_schema():
    _, schema, _ = clean()
    b = _bundle(schema)
    b["fy2026/q2/results/report.md"] += b"\nRevenue 7,777.77\n"
    assert any(i.actual == "7,777.77" for i in validation.check_bundle(schema, b))


def test_text_runs_never_contain_digits():
    _, schema, _ = clean()
    def walk(o):
        if isinstance(o, dict):
            if "t" in o and isinstance(o["t"], str):
                assert not any(ch.isdigit() for ch in o["t"]), o
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(schema["sections"])


# ------------------------------------------------------------------ LLM never alters figures


def test_llm_output_can_only_be_section_types_for_known_ids():
    ids = {"s1", "s2"}
    assert classify.parse_llm_classification('{"s1": "profit_and_loss", "s2": "outlook"}', ids) == \
        {"s1": "profit_and_loss", "s2": "outlook"}
    assert classify.parse_llm_classification('{"s1": "revenue 1,234.56", "s9": "outlook", "s2": "profit"}', ids) == {}
    assert classify.parse_llm_classification('not json', ids) == {}
    assert classify.parse_llm_classification('[{"id": "s1", "type": "notes", "value": "12.4"}]', ids) == {}


def test_llm_request_never_contains_digits():
    req = classify.build_llm_request([{"id": "s1", "heading_text": "Q2 FY26 revenue ₹1,234.56 crore",
                                        "sample_text": "grew 12.4% to 30.09.2025"}])
    body = json.loads(req)
    assert not any(ch.isdigit() for ch in body["sections"][0]["heading"] + body["sections"][0]["sample"])


def test_adversarial_llm_cannot_change_any_figure():
    data = (CORPUS / "acme_q2fy26_results.pdf").read_bytes()
    baseline, _ = extract(data, META)

    def evil_llm(prompt: str) -> str:
        req = json.loads(prompt)
        out = {s["id"]: "notes" for s in req["sections"]}
        out["figures"] = {"p2f6": {"raw": "9,999.99"}}         # tries to inject a number
        out["s1"] = "revenue 9,999.99"                          # tries to smuggle digits in a type
        return json.dumps(out)

    attacked, _ = extract(data, META, llm=evil_llm)
    snap = lambda s: sorted((f["id"], f["raw"], f["value"], f["iso"]) for f in s["figures"].values())  # noqa: E731
    assert snap(attacked) == snap(baseline)
    assert all(sec["type"] in classify.SECTION_TYPES for sec in attacked["sections"])
    assert attacked["metadata"]["extraction"]["llm_assist"] is True


# ------------------------------------------------------------------ DNS state machine


def view(cname="edge.platform.example.com", txt=None, caa=None, err=None, token="tok"):
    return domains.DnsView(cname, err, txt if txt is not None else [f"ppdftest-verify={token}"], caa or [])


def ev(v, status="pending", tls=None):
    return domains.evaluate("investors.client.com", "tok", status, v, tls or (lambda h: (False, None, "handshake")))


def test_apex_and_platform_domains_are_rejected():
    for bad, msg in [("client.com", "root"), ("client.co.in", "root"), ("x.platform.example.com", "platform"),
                     ("bad_host.client.com", "valid"), ("com", "register")]:
        with pytest.raises(domains.DomainError, match=msg):
            domains.normalize_hostname(bad)
    assert domains.normalize_hostname("https://Investors.Client.com/") == "investors.client.com"
    assert domains.normalize_hostname("ir.client.co.in") == "ir.client.co.in"


@pytest.mark.parametrize("typed,stored", [
    ("  HTTPS://Investors.Client.com:8443/reports/q2?x=1#top ", "investors.client.com"),
    ("ftp://ir.client.com", "ir.client.com"),
    ("ir.client.com.", "ir.client.com"),
    ("investoren.münchen.de", "investoren.xn--mnchen-3ya.de"),       # stored as DNS and TLS see it
    ("IR.MÜNCHEN.DE", "ir.xn--mnchen-3ya.de"),
    ("ir.xn--mnchen-3ya.de", "ir.xn--mnchen-3ya.de"),
    ("１２３.client.com", "123.client.com"),
    ("a" * 63 + ".client.com", "a" * 63 + ".client.com"),
])
def test_hostname_is_reduced_to_the_name_dns_uses(typed, stored):
    assert domains.normalize_hostname(typed) == stored


@pytest.mark.parametrize("bad,msg", [
    ("192.168.1.10", "IP address"), ("[2001:db8::1]", "IP address"), ("10.1.2.3:80", "IP address"),
    ("investors .client.com", "spaces"), ("me@ir.client.com", "email"),
    ("ir..client.com", "empty part"), (".ir.client.com", "empty part"),
    ("a" * 64 + ".client.com", "63 characters"), (("a" * 60 + ".") * 5 + "client.com", "too long"),
    ("invest_ors.client.com", "letters, digits and hyphens"), ("-ir.client.com", "hyphen"),
    ("xn--ab.client.com", "valid domain"), ("*.client.com", "valid domain"),
    ("ir.client.invalidtld", "domain ending"),
    # every address the platform itself answers on comes from its configuration
    ("platform.example.com", "platform"), ("edge.platform.example.com", "platform"),
    ("acme.preview.platform.example.com", "platform"), ("preview.platform.example.com", "platform"),
    ("münchen.de", "root"),
])
def test_bad_hostnames_say_what_is_wrong(bad, msg):
    with pytest.raises(domains.DomainError, match=msg):
        domains.normalize_hostname(bad)


def test_records_and_it_email():
    rs = domains.records("investors.client.com", "abc")
    assert rs[0] == {"type": "CNAME", "name": "investors.client.com", "host_label": "investors",
                     "value": "edge.platform.example.com", "ttl": 3600}
    assert rs[1]["name"] == "_ppdftest.investors.client.com" and rs[1]["value"] == "ppdftest-verify=abc"
    assert rs[1]["host_label"] == "_ppdftest.investors"
    nested = domains.records("ir.annual.client.co.uk", "abc")
    assert [r["host_label"] for r in nested] == ["ir.annual", "_ppdftest.ir.annual"]
    email = domains.it_email("Acme", "investors.client.com", "abc")
    assert "DNS only" in email and "ppdftest-verify=abc" in email


@pytest.mark.parametrize("v,code", [
    (view(cname=None), "cname_missing"),
    (view(cname="acme.herokudns.com"), "cname_elsewhere"),
    (view(cname="investors.client.com.cdn.cloudflare.net"), "cname_proxied"),
    (view(txt=[]), "txt_missing"),
    (view(txt=["ppdftest-verify=wrong"]), "txt_mismatch"),
    (view(caa=[("issue", "digicert.com")]), "caa_blocks"),
])
def test_dns_failures_have_specific_reasons(v, code):
    r = ev(v)
    assert r.status == "failed" and r.failure_code == code and r.failure_reason


def test_caa_allowing_our_ca_passes():
    assert ev(view(caa=[("issue", "letsencrypt.org")])).status == "ssl_issuing"
    assert ev(view(caa=[("issuewild", "wildcard-only.example")])).status == "ssl_issuing"
    assert ev(view(caa=[("issue", "other.example"), ("issuewild", "letsencrypt.org")])).failure_code == "caa_blocks"


def test_happy_path_pending_to_ssl_issuing_to_live():
    assert ev(view(), "pending").status == "ssl_issuing"
    exp = datetime.now(timezone.utc) + timedelta(days=80)
    r = ev(view(), "ssl_issuing", tls=lambda h: (True, exp, None))
    assert r.status == "live" and r.cert_expires_at == exp


def test_live_domain_breaks_when_cname_removed_or_cert_expiring():
    exp = datetime.now(timezone.utc) + timedelta(days=80)
    assert ev(view(cname=None), "live", tls=lambda h: (True, exp, None)).failure_code == "cname_missing"
    soon = datetime.now(timezone.utc) + timedelta(days=2)
    late = ev(view(), "live", tls=lambda h: (True, soon, None))
    # still valid: a warning, and the site stays up so the edge can still renew it
    assert (late.status, late.failure_code, late.cert_expires_at) == ("live", "cert_expiring", soon)
    assert ev(view(), "live", tls=lambda h: (False, None, "expired")).failure_code == "cert_failed"


@pytest.mark.parametrize("lifetime,left,code", [
    (timedelta(hours=12), timedelta(hours=11, minutes=59), None),     # short-lived certificate, just issued
    (timedelta(hours=12), timedelta(hours=1), "cert_expiring"),       # ... past its renewal point
    (timedelta(days=6), timedelta(days=3), None),
    (timedelta(days=90), timedelta(days=8), None),
    (timedelta(days=90), timedelta(days=6), "cert_expiring"),
])
def test_certificate_expiry_is_judged_by_its_own_lifetime(lifetime, left, code):
    now = datetime.now(timezone.utc)
    cert = (True, now + left, None, now + left - lifetime)
    for current in ("ssl_issuing", "live"):
        r = domains.evaluate("investors.client.com", "tok", current, view(), lambda h: cert, now=now)
        assert (r.status, r.failure_code) == ("live", code)


def test_an_edge_that_does_not_answer_leaves_a_live_site_up():
    silent = lambda h: (None, None, "timed out")
    r = ev(view(), "live", tls=silent)
    assert (r.status, r.failure_code) == ("live", "edge_unreachable") and r.failure_reason
    # before it is live, no answer is treated like no certificate yet
    assert ev(view(), "pending", tls=silent).status == "ssl_issuing"
    assert ev(view(), "ssl_issuing", tls=silent).status == "ssl_issuing"
    # a certificate the edge does present but that doesn't validate still fails the domain
    assert ev(view(), "live", tls=lambda h: (False, None, "certificate verify failed")).failure_code == "cert_failed"


@pytest.mark.parametrize("error,valid", [(TimeoutError("timed out"), None), (ConnectionRefusedError(), None),
                                         (ssl.SSLCertVerificationError(1, "certificate verify failed"), False)])
def test_the_certificate_probe_tells_no_answer_from_a_bad_certificate(monkeypatch, error, valid):
    def connect(*a, **k):
        raise error
    monkeypatch.setattr(domains.socket, "create_connection", connect)
    assert domains.live_tls_probe("investors.client.com")[0] is valid


def test_a_missed_renewal_says_when_it_became_overdue():
    now = datetime.now(timezone.utc)
    cert = (True, now + timedelta(days=2), None, now - timedelta(days=88))
    r = ev(view(), "live", tls=lambda h: cert)
    assert r.failure_code == "cert_expiring" and r.warn_from == cert[1] - timedelta(days=7)


def test_dns_timeout_keeps_state():
    r = ev(view(cname=None, err="timeout"), "live")
    assert r.status == "live" and r.failure_code == "dns_timeout"


@pytest.mark.parametrize("unavailable", ["TXT", "CAA"])
def test_temporary_record_lookup_failure_retries_without_withdrawing_a_live_domain(monkeypatch, unavailable):
    from app import domains
    import dns.resolver
    from types import SimpleNamespace

    def query(_name, kind):
        if kind == unavailable:
            raise dns.resolver.NoNameservers()
        if kind == "CNAME":
            return SimpleNamespace(rrset=[SimpleNamespace(target="edge.platform.example.com.")])
        return SimpleNamespace(rrset=[SimpleNamespace(strings=[b"ppdftest-verify=tok"])])

    monkeypatch.setattr(domains, "_q", query)
    observed = domains.live_resolver("reports.example.com")
    result = ev(observed, "live")
    assert (result.status, result.failure_code) == ("live", "dns_timeout")
    # An outage further down the chain cannot hide a DNS error already established.
    observed.cname = None
    assert ev(observed, "live").failure_code == "cname_missing"
    if unavailable == "CAA":
        observed.cname = "edge.platform.example.com"
        observed.txt = []
        assert ev(observed, "live").failure_code == "txt_missing"


def test_domain_flow_through_api_to_live_https(client, monkeypatch):
    """Subdomain entry -> records -> check (pending) -> fix DNS -> ssl_issuing -> live;
    canonical + sitemap switch to the custom domain and preview 301s to it."""
    from app import domain_jobs
    from app.public import app as public_app, clear_caches
    from fastapi.testclient import TestClient
    from tests.conftest import add_member, make_tenant, make_user, sign_in
    from tests.test_domain_plans import on_plan
    from tests.test_pipeline_e2e import drain, upload
    from app.tenancy import Role

    t, u = make_tenant("Acme"), make_user()
    on_plan(t, "starter")                          # the Free plan can't connect a domain
    add_member(t, u, Role.client_admin)
    sign_in(client, u)
    up = upload(client, t, "acme_q2fy26_results.pdf")
    drain()
    client.post(f"/api/tenants/{t.id}/reports/{up['report_id']}/versions/{up['version']['id']}/publish",
                json={"confirm_reviewed": True})

    assert client.post(f"/api/tenants/{t.id}/domain", json={"hostname": "acme.com"}).status_code == 400
    host = f"ir-{t.slug}.client-example.com"
    d = client.post(f"/api/tenants/{t.id}/domain", json={"hostname": host}).json()
    token = d["records"][1]["value"].split("=", 1)[1]
    state = {"view": domains.DnsView(None, "nxdomain", [], [])}
    exp = datetime.now(timezone.utc) + timedelta(days=89)
    certs = {"ok": False}
    monkeypatch.setattr(domain_jobs, "RESOLVER", lambda h: state["view"])
    monkeypatch.setattr(domain_jobs, "TLS_PROBE", lambda h: (certs["ok"], exp if certs["ok"] else None, "no cert"))

    r = client.post(f"/api/tenants/{t.id}/domain/check").json()
    assert r["status"] == "failed" and r["failure_code"] == "cname_missing"
    state["view"] = domains.DnsView("edge.platform.example.com", None, [f"ppdftest-verify={token}"], [])
    assert client.post(f"/api/tenants/{t.id}/domain/check").json()["status"] == "ssl_issuing"
    clear_caches()
    pub = TestClient(public_app)
    waiting = pub.get("/", headers={"host": host})
    assert waiting.status_code == 404 and waiting.headers["x-robots-tag"] == "noindex, nofollow"
    assert pub.get("/internal/tls-ask", params={"domain": host, "token": "test-internal-token"}).status_code == 200
    assert pub.get("/internal/tls-ask", params={"domain": "evil.example.org", "token": "test-internal-token"}).status_code == 404
    assert pub.get("/internal/tls-ask", params={"domain": host, "token": "wrong"}).status_code == 403
    # The positive certificate permission does not make this a publicly available site yet.
    assert pub.get("/", headers={"host": host}).status_code == 404
    certs["ok"] = True
    assert client.post(f"/api/tenants/{t.id}/domain/check").json()["status"] == "live"

    clear_caches()
    path = "/en-us/fy2026/q2/results/"
    page = pub.get(path, headers={"host": host}).text
    assert f'<link rel="canonical" href="https://{host}{path}">' in page
    assert f"https://{host}{path}" in pub.get("/sitemap.xml", headers={"host": host}).text
    assert "Allow: /" in pub.get("/robots.txt", headers={"host": host}).text
    moved = pub.get("/fy2026/q2/results/?x=1", headers={"host": f"{t.slug}.preview.platform.example.com"},
                    follow_redirects=False)
    assert moved.status_code == 301 and moved.headers["location"] == f"https://{host}{path}?x=1"
    root = client.get(f"/sites/{t.slug}?a=1&a=2&label=x%2By", follow_redirects=False)
    assert root.headers["location"] == f"/sites/{t.slug}/?a=1&a=2&label=x%2By"

    # monitoring: CNAME removed -> failed + alert email to client admins
    from app import emailer
    before = len(emailer.OUTBOX)
    state["view"] = domains.DnsView(None, "nxdomain", [], [])
    assert client.post(f"/api/tenants/{t.id}/domain/check").json()["status"] == "failed"
    assert any(m.to == u.email and "Action needed" in m.subject for m in emailer.OUTBOX[before:])

    # A prior, expired issuance window cannot consume the grace period for this fresh attempt.
    from app.models import Domain
    from app.tenancy import worker_context
    with db.session(worker_context(t.id)) as s:
        s.scalars(select(Domain).where(Domain.hostname == host)).one().verified_at = exp - timedelta(days=100)
    state["view"] = view(token=token)
    certs["ok"] = False
    for _ in range(2):
        assert client.post(f"/api/tenants/{t.id}/domain/check").json()["status"] == "ssl_issuing"
    with db.session(worker_context(t.id)) as s:
        s.scalars(select(Domain).where(Domain.hostname == host)).one().verified_at = exp - timedelta(days=100)
    state["view"].unavailable_record = "CAA"
    delayed = client.post(f"/api/tenants/{t.id}/domain/check").json()
    assert (delayed["status"], delayed["failure_code"]) == ("ssl_issuing", "dns_timeout")
    state["view"].unavailable_record = None
    certs["ok"] = True
    assert client.post(f"/api/tenants/{t.id}/domain/check").json()["status"] == "live"

    # A certificate that missed its renewal: admins are told once, the site keeps serving and the
    # edge is still allowed to renew it.
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(domain_jobs, "TLS_PROBE", lambda h: (True, now + timedelta(days=2), None, now - timedelta(days=88)))
    with db.session(worker_context(t.id)) as s:
        s.scalars(select(Domain).where(Domain.hostname == host)).one().last_alert_at = None
    before = len(emailer.OUTBOX)
    for _ in range(2):
        r = client.post(f"/api/tenants/{t.id}/domain/check").json()
        assert (r["status"], r["failure_code"]) == ("live", "cert_expiring") and r["failure_reason"]
    # DNS that doesn't answer in between doesn't send the same news again
    state["view"].unavailable_record = "TXT"
    assert client.post(f"/api/tenants/{t.id}/domain/check").json()["failure_code"] == "dns_timeout"
    state["view"].unavailable_record = None
    assert client.post(f"/api/tenants/{t.id}/domain/check").json()["failure_code"] == "cert_expiring"
    told = [m for m in emailer.OUTBOX[before:] if m.to == u.email]
    assert len(told) == 1 and "Certificate not renewed yet" in told[0].subject and "still up" in told[0].body
    assert "DNS" not in told[0].body
    clear_caches()
    assert pub.get(path, headers={"host": host}).status_code == 200
    assert pub.get("/internal/tls-ask", params={"domain": host, "token": "test-internal-token"}).status_code == 200


@pytest.mark.parametrize("change", ["remove", "check_again"])
def test_a_slow_domain_check_cannot_overwrite_a_completed_change(client, monkeypatch, change):
    from app import domain_jobs
    from app.tenancy import Role
    from tests.conftest import add_member, make_tenant, make_user, sign_in
    from tests.test_domain_plans import on_plan

    tenant, user = make_tenant(), make_user()
    on_plan(tenant, "pro")                         # the Free plan can't connect a domain
    add_member(tenant, user, Role.client_admin)
    sign_in(client, user)
    url = f"/api/tenants/{tenant.id}/domain"
    entry = client.post(url, json={"hostname": f"reports.{tenant.slug}.example.com"}).json()
    txt = entry["records"][1]["value"]
    monkeypatch.setattr(domain_jobs, "TLS_PROBE", lambda _: (False, None, "certificate pending"))

    def lookup(_):
        if change == "remove":
            assert client.delete(url).status_code == 204
        else:
            monkeypatch.setattr(domain_jobs, "RESOLVER", lambda _: view(txt=[txt]))
            assert client.post(url + "/check").json()["status"] == "ssl_issuing"
        return view(cname=None)

    monkeypatch.setattr(domain_jobs, "RESOLVER", lookup)
    response = client.post(url + "/check")
    current = client.get(url).json()["domain"]
    if change == "remove":
        assert response.status_code == 404 and current is None
    else:
        assert response.status_code == 200 and current["status"] == "ssl_issuing"


# ------------------------------------------------------------------ theme


def test_contrast_is_enforced_and_suggestions_are_given():
    t = theming.validate({"colors": {"primary": "#FFFF66", "text": "#BBBBBB"}})
    report = theming.contrast_report(t)
    bad = [r for r in report if not r["ok"]]
    assert bad and all("suggestion" in r for r in bad)
    used, changes = theming.enforce(t)
    # the text colours are fixed in place; the primary stays the accent and links get a readable shade
    assert all(r["ok"] for r in theming.contrast_report(used) if r["pair"][0] != "primary") and changes
    assert used["colors"]["primary"] == "#FFFF66" and any(c["token"] == "link" for c in changes)
    assert all(p["ok"] for p in theming.page_contrast(used))


def test_theme_rejects_css_injection():
    for bad in ({"colors": {"primary": "red;} body{display:none"}}, {"typography": {"body_font": "x'; }"}},
                {"header": {"style": "evil"}}, {"script": "x"}):
        with pytest.raises(theming.ThemeError):
            theming.validate(bad)


def test_disclaimer_is_sanitised():
    html = site.disclaimer_html('<script>alert(1)</script> **Bold** [link](https://ok.example/x) [bad](javascript:x)')
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "<strong>Bold</strong>" in html and 'href="https://ok.example/x"' in html
    assert 'href="javascript' not in html


def test_ssrf_guard_blocks_private_addresses():
    from app.render import analyze
    for url in ("http://127.0.0.1/", "http://localhost/", "http://10.0.0.5/", "http://169.254.169.254/latest",
                "file:///etc/passwd", "http://example.com:2375/"):
        with pytest.raises(analyze.FetchError):
            analyze.safe_get(url)


# ------------------------------------------------------------------ RLS on report tables


@pytest.mark.parametrize("table", ["reports", "report_versions", "source_files", "validation_issues",
                                   "figure_reviews", "comments", "tenant_settings", "domains", "edge_hits"])
def test_report_tables_are_rls_protected(table):
    with db.get_engine().connect() as c:
        row = c.execute(text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t "
                               "AND relnamespace = 'public'::regnamespace"),
                        {"t": table}).one()
    assert row == (True, True)


def test_cannot_write_report_into_another_tenant():
    from app.models import Report
    from app.tenancy import Role, tenant_context
    from tests.conftest import make_tenant, make_user
    a, b, u = make_tenant(), make_tenant(), make_user()
    with pytest.raises(ProgrammingError, match="row-level security"):
        with db.session(tenant_context(u.id, a.id, Role.client_admin)) as s:
            s.add(Report(tenant_id=b.id, company_name="x", report_type="other", fiscal_year=2026, period="q1",
                         currency="INR", reporting_unit="crore"))
    with db.session(tenant_context(u.id, a.id, Role.client_admin)) as s:
        assert s.scalars(select(Report).where(Report.tenant_id == b.id)).all() == []


def test_figure_review_trail_is_append_only():
    with db.get_engine().connect() as c:
        privs = c.execute(text("SELECT has_table_privilege(current_user, 'figure_reviews', 'UPDATE'), "
                               "has_table_privilege(current_user, 'figure_reviews', 'DELETE')")).one()
    assert privs == (False, False)


def test_a_neighbours_edge_is_not_read_as_part_of_the_figure():
    """"Madhya Pradesh 480 001": the cut-out for 001 must not pick up the edge of 480's last
    zero (OCR then reads "1001" and a correct value blocks the report)."""
    import pymupdf

    from app import validation

    doc = pymupdf.open()
    page = doc.new_page()
    figs = {}
    y = 120
    for i, (a, b) in enumerate((("480", "001"), ("249", "403"), ("456", "335"), ("431", "401"))):
        # set tight, as on the scanned page: 1.5 pt between the numbers
        w = pymupdf.get_text_length(a, fontname="helv", fontsize=9)
        page.insert_text((72, y), a, fontname="helv", fontsize=9)
        page.insert_text((72 + w + 1.5, y), b, fontname="helv", fontsize=9)
        for k, raw in enumerate((a, b)):
            r = [h for h in page.search_for(raw) if abs(h.y1 - y) < 6][0]
            figs[f"f{i}{k}"] = {"id": f"f{i}{k}", "raw": raw, "kind": "number", "status": "active",
                                "method": "text_layer", "source": {"page": 1, "bbox": [r.x0, r.y0, r.x1, r.y1]}}
        y += 20
    issues = validation.check_reextraction({"figures": figs}, doc, verified=set(), text_confirmed=set())
    assert [i for i in issues if i.severity == "blocking"] == []


def test_image_note_only_when_the_web_page_leaves_the_picture_out():
    """The web edition shows pictures as crops of the printed page: an image there isn't
    missing, so it mustn't be reported as one (it was 53 of 55 warnings on a real report)."""
    data, schema, artifact = clean()
    page = schema["sections"][0]["blocks"][0]["source"]["page"]
    schema["sections"][0]["blocks"].append({"id": "img1", "type": "chart", "extracted": False,
                                            "source": {"page": page, "bbox": [10, 10, 90, 90]}})
    doc = __import__("pymupdf").open(stream=data, filetype="pdf")
    note = lambda issues: [i for i in issues if i.section_id and i.bbox == [10, 10, 90, 90]]  # noqa: E731
    assert note(validation.check_completeness(schema, doc, artifact))
    shown = {"r/index.html": f'<img src="__PPDF_ORIGIN__/r/pages/p{page:04d}-print.webp" alt="">'.encode()}
    assert validation.pages_shown_as_printed(shown) == {page}
    assert not note(validation.check_completeness(schema, doc, artifact, shown))
    other = {"r/index.html": f'<img src="/r/pages/p{page + 1:04d}.webp">'.encode()}
    assert note(validation.check_completeness(schema, doc, artifact, other))
    # a page shown as web sections with its pictures as per-element crops still counts as shown
    crops = {"r/index.html": f'<img src="__PPDF_ORIGIN__/r/pages/p{page:04d}-xp1.webp"><img src="/r/pages/p{page:04d}-xt3.webp">'.encode()}
    assert validation.pages_shown_as_printed(crops) == {page}
    assert not note(validation.check_completeness(schema, doc, artifact, crops))


def test_a_logo_sized_picture_is_kept_and_a_speck_is_not():
    import pymupdf
    from app.render import elements
    doc = pymupdf.open()
    pg = doc.new_page(width=595, height=842)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 8, 8), False)
    pix.clear_with(120)
    pg.insert_image(pymupdf.Rect(60, 100, 106, 146), pixmap=pix)      # 46×46pt brand logo (0.42%)
    pg.insert_image(pymupdf.Rect(60, 300, 70, 310), pixmap=pix)       # 10×10pt bullet dot
    pg.insert_text((130, 125), "Enhancing the snacking portfolio", fontsize=11)
    pics = [e for e in elements.page_elements(pg, {"figures": {}}, 1) if e.kind == "picture"]
    assert len(pics) == 1 and abs(pics[0].bbox[1] - 100) < 1


def test_a_note_number_in_brackets_is_re_read_without_its_brackets():
    # "(1)" opening a note: its figure is the number 1 (note_number), printed with its brackets; the
    # re-read matches it without them, never as a negative amount; any other figure keeps its brackets
    import pymupdf
    assert validation._unbracketed("(1)") == "1" and validation._unbracketed(" [12] ") == "12"
    assert validation._unbracketed("(12.30)") == "12.30" and validation._unbracketed("1)") == "1)"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 120), "(1)", fontname="helv", fontsize=11)
    page.insert_text((110, 120), "The Group's corporate strategy", fontname="helv", fontsize=11)
    r = page.search_for("(1)")[0]
    fig = {"id": "f1", "raw": "1", "kind": "number", "status": "active", "method": "text_layer", "note_number": True,
           "source": {"page": 1, "bbox": [r.x0, r.y0, r.x1, r.y1]}}
    issues = validation.check_reextraction({"figures": {"f1": fig}}, doc, verified=set(), text_confirmed={"f1"})
    assert issues == []

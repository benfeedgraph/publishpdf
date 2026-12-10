"""Email-code sign-in & sign-up, two-step upload with metadata detection, palette/PDF
theming, the second-parser and cross-table agents, consensus, and the story page."""

from __future__ import annotations

import re
import uuid
from copy import deepcopy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import db, emailer, validation
from app.config import get_settings
from app.models import EmailCode
from app.render import analyze, site, story
from app.render import theme as theming
from app.tenancy import system_context
from tests.conftest import make_user
from tests.test_checks import clean, fig_by_raw
from tests.test_pipeline_e2e import drain

# These tests build reports with the old reader (or features on the schema it builds): PIPELINE_V2 off
# for them. Production builds only with v2 (tests/test_v2_only.py).
pytestmark = pytest.mark.usefixtures("old_reader")

CORPUS = Path(__file__).resolve().parents[2] / "corpus" / "synthetic"


def _last_code(email: str) -> str:
    for m in reversed(emailer.OUTBOX):
        if m.to == email:
            return re.search(r"\b(\d{6})\b", m.body).group(1)
    raise AssertionError("no code email")


def _client(app):
    c = TestClient(app)
    c.headers["x-ppdf-csrf"] = "1"
    return c


# ------------------------------------------------------------------ email codes


def test_existing_user_signs_in_with_a_code(client):
    u = make_user()
    r = client.post("/api/auth/code", json={"email": u.email})
    assert r.status_code == 202 and "dev_code" not in r.json()        # only in development
    r = client.post("/api/auth/code/verify", json={"email": u.email, "code": _last_code(u.email)})
    assert r.json()["status"] == "signed_in"
    assert r.json()["me"]["user"]["email"] == u.email               # no second round trip needed
    assert client.get("/api/auth/me").json() == r.json()["me"]


def test_new_email_signs_up_and_owns_a_workspace(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "mfa_required_for_admins", False)     # the product default
    email = "founder-" + make_user().email      # unique, no account for this exact address
    client.post("/api/auth/code", json={"email": email})
    r = client.post("/api/auth/code/verify", json={"email": email, "code": _last_code(email)})
    assert r.json()["status"] == "needs_profile"
    r = client.post("/api/auth/signup", json={"signup_token": r.json()["signup_token"], "name": "Asha", "company": "Zenith Power Ltd"})
    assert r.status_code == 200
    me = client.get("/api/auth/me").json()
    assert me["fully_authenticated"] and me["tenants"][0]["name"] == "Zenith Power Ltd"
    assert me["tenants"][0]["role"] == "client_admin"
    # they can upload straight away
    t = me["tenants"][0]["id"]
    data = (CORPUS / "acme_q2fy26_results.pdf").read_bytes()
    r = client.post(f"/api/tenants/{t}/reports/inspect", files={"file": ("r.pdf", data, "application/pdf")})
    assert r.status_code == 200, r.text


def test_wrong_codes_are_limited_and_codes_are_single_use(client):
    u = make_user()
    client.post("/api/auth/code", json={"email": u.email})
    code = _last_code(u.email)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert client.post("/api/auth/code/verify", json={"email": u.email, "code": wrong}).status_code == 400
    r = client.post("/api/auth/code/verify", json={"email": u.email, "code": code})
    assert r.status_code == 400 and "Too many" in r.json()["detail"]
    client.post("/api/auth/code", json={"email": u.email})
    code = _last_code(u.email)
    assert client.post("/api/auth/code/verify", json={"email": u.email, "code": code}).status_code == 200
    other = _client(client.app)
    assert other.post("/api/auth/code/verify", json={"email": u.email, "code": code}).status_code == 400


def test_only_the_code_hash_is_stored(client):
    u = make_user()
    client.post("/api/auth/code", json={"email": u.email})
    code = _last_code(u.email)
    with db.session(system_context()) as s:
        rows = s.scalars(select(EmailCode.code_hash).where(EmailCode.email == u.email)).all()
    assert rows and all(code not in h for h in rows)


def test_code_requests_are_rate_limited(client):
    u = make_user()
    for _ in range(5):
        assert client.post("/api/auth/code", json={"email": u.email}).status_code == 202
    assert client.post("/api/auth/code", json={"email": u.email}).status_code == 429


def test_sign_in_says_when_an_email_has_no_account(client):
    email = f"nobody-{uuid.uuid4().hex}@example.com"
    r = client.post("/api/auth/code", json={"email": email, "intent": "signin"})
    assert r.status_code == 404 and "no PublishPDF account" in r.json()["detail"]
    assert not [m for m in emailer.OUTBOX if m.to == email]                    # no code was sent
    # creating an account with that email works as before, and a code is sent
    assert client.post("/api/auth/code", json={"email": email, "intent": "signup"}).status_code == 202
    r = client.post("/api/auth/code/verify", json={"email": email, "code": _last_code(email)})
    assert r.json()["status"] == "needs_profile"
    # an existing account signs in as before
    u = make_user()
    assert client.post("/api/auth/code", json={"email": u.email, "intent": "signin"}).status_code == 202
    r = client.post("/api/auth/code/verify", json={"email": u.email, "code": _last_code(u.email)})
    assert r.json()["status"] == "signed_in"


def test_no_account_answers_are_limited_per_email_and_per_address(client):
    email = f"nobody-{uuid.uuid4().hex}@example.com"
    for _ in range(5):
        assert client.post("/api/auth/code", json={"email": email, "intent": "signin"}).status_code == 404
    assert client.post("/api/auth/code", json={"email": email, "intent": "signin"}).status_code == 429
    # many different emails from one address: stopped after a few answers, and stays stopped
    got = [client.post("/api/auth/code", json={"email": f"probe-{uuid.uuid4().hex}@example.com", "intent": "signin"}).status_code
           for _ in range(12)]
    first = got.index(429)
    assert set(got[:first]) <= {404} and set(got[first:]) == {429}
    # people with an account still get their code from that address
    u = make_user()
    assert client.post("/api/auth/code", json={"email": u.email, "intent": "signin"}).status_code == 202


def test_two_factor_is_optional_by_default(client, monkeypatch):
    from tests.conftest import add_member, make_tenant
    from app.tenancy import Role
    monkeypatch.setattr(get_settings(), "mfa_required_for_admins", False)
    t, u = make_tenant(), make_user()
    add_member(t, u, Role.client_admin)
    client.post("/api/auth/code", json={"email": u.email})
    client.post("/api/auth/code/verify", json={"email": u.email, "code": _last_code(u.email)})
    assert client.get(f"/api/tenants/{t.id}").status_code == 200        # no 2FA wall


def test_signup_can_be_disabled(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_self_signup", False)
    email = "nobody-" + make_user().email
    client.post("/api/auth/code", json={"email": email})
    r = client.post("/api/auth/code/verify", json={"email": email, "code": _last_code(email)})
    assert r.status_code == 400 and "invitation" in r.json()["detail"]


# ------------------------------------------------------------------ two-step upload


def test_inspect_detects_metadata_then_create_processes(client):
    from tests.conftest import add_member, make_tenant, sign_in
    from app.tenancy import Role
    t, u = make_tenant(), make_user()
    add_member(t, u, Role.client_admin)
    sign_in(client, u)
    data = (CORPUS / "acme_q2fy26_results.pdf").read_bytes()
    ins = client.post(f"/api/tenants/{t.id}/reports/inspect", files={"file": ("acme.pdf", data, "application/pdf")}).json()
    d = ins["detected"]
    assert d["company_name"] == "Acme Industries Limited" and d["fiscal_year"] == 2026 and d["period"] == "q2"
    assert d["currency"] == "INR" and d["reporting_unit"] == "₹ crore" and d["report_type"] == "quarterly_results"
    layout = next(o for o in ins["build_options"]["options"] if o["mode"] == "layout")
    r = client.post(f"/api/tenants/{t.id}/reports/create", json={
        "source_file_id": ins["source_file_id"], "company_name": d["company_name"], "report_type": d["report_type"],
        "fiscal_year": d["fiscal_year"], "period": d["period"], "currency": d["currency"], "reporting_unit": d["reporting_unit"],
        "build_mode": "layout", "credits_shown": layout["max_credits"]})
    assert r.status_code == 201, r.text
    drain()
    v = client.get(f"/api/tenants/{t.id}/reports/{r.json()['report_id']}/versions/{r.json()['version']['id']}").json()
    assert v["status"] == "needs_review"
    assert v["validation"]["consensus"]["3+"] > 100
    assert {a["key"] for a in v["validation"]["agents"]} >= {"traceability", "second_parser", "re_extraction", "cross_table"}


def test_inspect_rejects_other_tenants_source(client):
    from tests.conftest import add_member, make_tenant, sign_in
    from app.tenancy import Role
    a, b, ua, ub = make_tenant(), make_tenant(), make_user(), make_user()
    add_member(a, ua, Role.client_admin)
    add_member(b, ub, Role.client_admin)
    sign_in(client, ua)
    r = client.post(f"/api/tenants/{a.id}/reports/inspect", files={"file": ("x.pdf", (CORPUS / "borealis_annual_usd.pdf").read_bytes(), "application/pdf")})
    src = r.json()["source_file_id"]
    other = _client(client.app)
    sign_in(other, ub)
    r = other.post(f"/api/tenants/{b.id}/reports/create", json={"source_file_id": src, "company_name": "X", "report_type": "other",
                                                                "fiscal_year": 2026, "period": "q1", "currency": "USD", "reporting_unit": "USD million"})
    assert r.status_code == 404


# ------------------------------------------------------------------ design sources


def test_palette_keeps_brand_order_and_assigns_background_and_text():
    t = analyze.palette_proposal(["#0B3D91", "#F2A900", "#FFFFFF", "#111111"])["theme"]["colors"]
    assert (t["primary"], t["secondary"], t["background"], t["text"]) == ("#0B3D91", "#F2A900", "#FFFFFF", "#111111")
    with pytest.raises(analyze.FetchError):
        analyze.palette_proposal(["red"])


def test_theme_from_a_brand_pdf():
    p = analyze.analyze_pdf((CORPUS / "acme_q2fy26_presentation.pdf").read_bytes())
    assert theming.validate(p["theme"]) and p["source"] == "your PDF"


def test_pdf_background_detection_uses_the_dominant_light_colour():
    from collections import Counter

    # A cream page with a little brand colour: the page's own background is kept, not forced white.
    assert analyze._background_from_counts(Counter({"#F7F3E8": 1000, "#0B3D91": 60})) == "#F7F3E8"
    # A dark dominant is risky to treat as a background, so it falls back to white.
    assert analyze._background_from_counts(Counter({"#101020": 1000, "#0B3D91": 60})) == "#FFFFFF"
    assert analyze._background_from_counts(Counter()) == "#FFFFFF"


def test_pdf_pages_are_sampled_across_the_whole_report():
    assert analyze._sample_pages(3, 8) == [0, 1, 2]                 # short report: every page
    spread = analyze._sample_pages(120, 8)
    assert spread[0] == 0 and spread[-1] == 119 and len(spread) == 8   # cover, last page, spread


# ------------------------------------------------------------------ new agents


def test_second_parser_flags_a_value_it_reads_differently():
    data, schema, artifact = clean()
    f = fig_by_raw(schema, "1,180.40")
    f["raw"] = "1,180.46"
    issues = validation.check_second_parser(schema, data, artifact)
    assert any(i.fid == f["id"] and i.severity == "blocking" for i in issues)


def test_cross_table_inconsistency_is_reported():
    _, schema, _ = clean()
    f = fig_by_raw(schema, "1,234.56")
    twin = deepcopy(f)
    twin.update(id="p9f1", table_id="bX", raw="1,243.56", value="1243.56")
    schema["figures"]["p9f1"] = twin
    issues = validation.check_cross_tables(schema)
    assert any(i.check == "cross_table" and i.actual == "1,243.56" for i in issues)


def _twins(schema, f, *values):
    """Copies of figure `f` in other tables ("bX0", "bX1" …), one per (raw, value)."""
    for k, (raw, value) in enumerate(values):
        twin = deepcopy(f)
        twin.update(id=f"p9f{k}", table_id=f"bX{k}", raw=raw, value=value)
        schema["figures"][twin["id"]] = twin


def test_an_amount_shown_as_a_deduction_in_another_table_is_the_same_amount():
    """A cash flow's "Share of (profit) / loss of associates" (182.87) is the results' 182.87."""
    _, schema, _ = clean()
    f = fig_by_raw(schema, "1,234.56")
    f["row_label"] = "Share of (profit) / loss of associates"       # (a name of its own: just these figures)
    _twins(schema, f, ("(1,234.56)", "-1234.56"))
    assert not [i for i in validation.check_cross_tables(schema) if i.fid == "p9f0"]
    _twins(schema, f, ("(1,243.56)", "-1243.56"))
    assert any(i.fid == "p9f0" and i.actual == "(1,243.56)" for i in validation.check_cross_tables(schema))


def test_a_row_name_that_recurs_with_a_different_amount_in_every_table_is_not_one_line_item():
    """A running total carried from page to page ("Carried over") holds a new amount on every page:
    with no two tables agreeing there is no one value to hold them to. When two agree, the odd one
    out is still reported."""
    _, schema, _ = clean()
    f = fig_by_raw(schema, "1,234.56")
    f["row_label"] = "Carried over"
    _twins(schema, f, ("2,000.00", "2000.00"), ("3,000.00", "3000.00"))
    assert not [i for i in validation.check_cross_tables(schema) if i.fid in (f["id"], "p9f0", "p9f1")]
    _twins(schema, f, ("1,234.56", "1234.56"), ("3,000.00", "3000.00"))
    assert [i.fid for i in validation.check_cross_tables(schema) if i.fid in (f["id"], "p9f0", "p9f1")] == ["p9f1"]


def _table(schema, bid, cols, rows):
    """Add a table to the document: its column names and row names (a name, or its words and a
    note mark set raised: ("3C. Investment Property ", "3"))."""
    out = []
    for r in rows:
        if isinstance(r, tuple):
            words, mark = r
            fid = f"{bid}-sup{len(out)}"
            schema["figures"][fid] = {"id": fid, "kind": "identifier", "raw": mark, "role": "row_label", "sup": True,
                                      "status": "active", "source": {"page": 1, "bbox": [0, 0, 1, 1]}}
            out.append({"label_text": f"{words}{mark}", "label": [{"t": words}, {"f": fid}], "cells": []})
        else:
            out.append({"label_text": r, "cells": []})
    schema["sections"][0]["blocks"].append({"id": bid, "type": "table", "columns": [{"label": c} for c in cols],
                                            "rows": out})


def _put(schema, f, fid, name, raw, bid):
    """A copy of figure `f` named `name`, reading `raw`, in table `bid`."""
    twin = deepcopy(f)
    twin.update(id=fid, table_id=bid, raw=raw, value=raw.replace(",", ""), row_label=name, status="active")
    schema["figures"][fid] = twin
    return twin


HOLDINGS = ["Face Value ₹", "As at 31st March, 2026 Number", "As at 31st March, 2026 (₹ in Crores)"]
SUMMARY = ["Q1 FY27", "Q1 FY26", "GOLY"]


def _only(schema, *fids):
    """The document's figures cut down to these (the rest set aside)."""
    for f in schema["figures"].values():
        if f["id"] not in fids:
            f["status"] = "not_a_figure"


def _flagged(schema):
    return sorted(i.fid for i in validation.check_cross_tables(schema))


def test_an_item_of_a_list_continued_in_another_table_is_not_a_line_item_stated_twice():
    """Holdings listed in two tables with the same columns, mostly different items (a bond held as
    a non-current and as a current investment): each has its own amount. Two summaries with the
    same columns and mostly the same rows (standalone and consolidated) are still compared."""
    _, schema, _ = clean()
    f = fig_by_raw(schema, "1,234.56")
    _table(schema, "bNonCurrent", HOLDINGS, ["7.34% - Series 86A - 19-Feb-2028", "Bond B", "Bond C"])
    _table(schema, "bCurrent", HOLDINGS, ["7.34% - Series 86A - 19-Feb-2028", "Bond D", "Bond E"])
    _put(schema, f, "p9a", "7.34% - Series 86A - 19-Feb-2028", "70.07", "bNonCurrent")
    _put(schema, f, "p9b", "7.34% - Series 86A - 19-Feb-2028", "10.26", "bCurrent")
    _only(schema, "p9a", "p9b")
    assert _flagged(schema) == []
    _table(schema, "bStandalone", SUMMARY, ["Gross Revenue", "EBITDA", "PAT"])
    _table(schema, "bConsolidated", SUMMARY, ["Gross Revenue", "EBITDA", "PBT", "PAT"])
    _put(schema, f, "p9c", "EBITDA", "6,212.40", "bStandalone")
    _put(schema, f, "p9d", "EBITDA", "6,437.75", "bConsolidated")
    _only(schema, "p9a", "p9b", "p9c", "p9d")
    assert _flagged(schema) == ["p9d"]


def test_a_tables_columns_carried_over_to_the_next_page_are_not_compared_with_it():
    """A fixed-asset note's gross block on one page and its net book value on the next: the same
    rows, other columns, both "As at 31st March, 2026"."""
    _, schema, _ = clean()
    f = fig_by_raw(schema, "1,234.56")
    rows = ["Land", "Buildings", "TOTAL"]
    _table(schema, "bGross", ["Gross Block As at 31st March, 2026"], rows)
    _table(schema, "bNet", ["Net Book Value As at 31st March, 2026"], rows)
    _put(schema, f, "p9a", "Land", "334.32", "bGross")
    _put(schema, f, "p9b", "Land", "303.97", "bNet")
    _only(schema, "p9a", "p9b")
    assert _flagged(schema) == []


def test_a_name_on_several_rows_of_one_table_is_not_one_line_item():
    """A fund house over each of its schemes: "DSP Mutual Fund" twice in one table names two
    holdings, neither of them the "DSP Mutual Fund" of another table."""
    _, schema, _ = clean()
    f = fig_by_raw(schema, "1,234.56")
    _table(schema, "bFunds", ["Units", "Amount"], ["DSP Mutual Fund", "DSP Mutual Fund", "Total"])
    _table(schema, "bOther", ["Q2 FY26"], ["DSP Mutual Fund", "Others"])
    _put(schema, f, "p9a", "DSP Mutual Fund", "355.48", "bFunds")
    _put(schema, f, "p9b", "DSP Mutual Fund", "501.95", "bFunds")
    _put(schema, f, "p9c", "DSP Mutual Fund", "32.45", "bOther")
    _only(schema, "p9a", "p9b", "p9c")
    assert _flagged(schema) == []


def test_a_note_table_is_held_to_the_statement_line_it_details():
    """The balance sheet's "(c) Investment Property" 378.03 is the note's "3C. Investment Property"
    (a raised note mark "3") net book value 378.03: both confirmed. The note's gross block 496.64,
    the same rows on the page before (a part of the same note table), is another column of it,
    not a mismatch with the balance sheet."""
    _, schema, _ = clean()
    f = fig_by_raw(schema, "1,234.56")
    note = [("3C. Investment Property ", "3"), ("3D. Goodwill ", "4")]
    _table(schema, "bSheet", ["As at 31st March, 2026"], ["(c) Investment Property", "(d) Goodwill", "Total"])
    _table(schema, "bGross", ["Gross Block As at 31st March, 2026"], note)
    _table(schema, "bNet", ["Net Book Value As at 31st March, 2026"], note)
    _put(schema, f, "p9a", "(c) Investment Property", "378.03", "bSheet")
    _put(schema, f, "p9b", "3C. Investment Property 3", "496.64", "bGross")
    _put(schema, f, "p9c", "3C. Investment Property 3", "378.03", "bNet")
    _only(schema, "p9a", "p9b", "p9c")
    confirmed: set[str] = set()
    assert validation.check_cross_tables(schema, confirmed) == []
    assert confirmed == {"p9a", "p9c"}


def test_digits_are_part_of_a_row_name_but_a_bracket_of_sums_is_not():
    """"Zero Coupon Government Stock - 15-Jun-2027" and "… 22-Aug-2027" are two stocks; "Total
    income (1+2)" is the "Total income" of another table."""
    _, schema, _ = clean()
    f = fig_by_raw(schema, "1,234.56")
    _table(schema, "bA", ["As at 31st March, 2026"], ["Zero Coupon Government Stock - 15-Jun-2027", "TOTAL INCOME (1+2)"])
    _table(schema, "bB", ["Q2 FY26 (₹ crore)"], ["Zero Coupon Government Stock - 22-Aug-2027", "Total income"])
    _put(schema, f, "p9a", "Zero Coupon Government Stock - 15-Jun-2027", "9.47", "bA")
    _put(schema, f, "p9b", "Zero Coupon Government Stock - 22-Aug-2027", "27.01", "bB")
    _only(schema, "p9a", "p9b")
    assert _flagged(schema) == []
    _put(schema, f, "p9c", "TOTAL INCOME (1+2)", "31,085.76", "bA")
    _put(schema, f, "p9d", "Total income", "31,058.76", "bB")
    _only(schema, "p9a", "p9b", "p9c", "p9d")
    assert _flagged(schema) == ["p9d"]


def test_consensus_counts_independent_confirmations():
    data, schema, artifact = clean()
    _, summary = validation.run_all(schema, data, artifact, None, threshold=0.95)
    assert summary["consensus"]["0"] == 0 and summary["consensus"]["3+"] > 100


def test_agent_bar_counts_every_extracted_figure_not_just_numbers():
    """Periods ("Q2 FY26"), dates and labels are figures too: the bar's buckets add up to the
    figures extracted, and each card says how many figures it actually looked at."""
    data, schema, artifact = clean()
    _, summary = validation.run_all(schema, data, artifact, None, threshold=0.95)
    active = [f for f in schema["figures"].values() if f.get("status", "active") == "active"]
    assert {f["kind"] for f in active} - validation.NUMERIC_KINDS, "fixture needs non-numeric figures"
    assert sum(summary["consensus"].values()) == summary["figures_checked"] == len(active)
    assert set(summary["consensus"]) == {"3+", "2", "1", "0"}          # the four buckets Step 1 draws
    agents = {a["key"]: a for a in summary["agents"]}
    assert agents["traceability"]["checked"] == len(active) and agents["traceability"]["unit"] == "figures"
    assert agents["re_extraction"]["checked"] == sum(1 for f in active if f["kind"] in validation.REEXTRACT_KINDS) < len(active)
    assert agents["second_parser"]["checked"] == len(active)                  # every page has a text layer
    assert agents["low_confidence"]["checked"] == len(active)
    assert 0 < agents["arithmetic"]["checked"] < len(active)                  # only totals and % changes
    assert agents["arithmetic"]["confirmed"] <= agents["arithmetic"]["checked"]
    assert agents["completeness"] == {**agents["completeness"], "unit": "pdf_pages", "checked": len(artifact["pages"])}
    assert agents["rendered_page"]["ran"] is False and agents["rendered_page"]["checked"] == 0
    # The card's description (what Step 1 shows under the name) says how far each one reached.
    n_reread = agents["re_extraction"]["checked"]
    assert agents["re_extraction"]["description"].endswith(f"Looked at {n_reread:,} of {len(active):,} figures in this PDF.")
    assert agents["completeness"]["description"].endswith(f"Counted the numbers on {len(artifact['pages'])} PDF page"
                                                          f"{'' if len(artifact['pages']) == 1 else 's'}.")
    assert agents["rendered_page"]["description"] == dict((k, d) for k, _, d in validation.AGENTS)["rendered_page"]


def test_a_figure_no_agent_can_check_is_counted_as_not_confirmed():
    """A reviewer-typed period is skipped by the source trace and the second parser (it isn't
    in the PDF as typed) and the visual re-read only reads numbers and dates: no agent confirmed
    it, so it is in "not confirmed", not hidden from the bar."""
    data, schema, artifact = clean()
    f = next(f for f in schema["figures"].values() if f["kind"] not in validation.REEXTRACT_KINDS)
    f["edited"] = True
    _, summary = validation.run_all(schema, data, artifact, None, threshold=0.95)
    assert summary["consensus"]["0"] == 1
    assert sum(summary["consensus"].values()) == summary["figures_checked"]


def test_a_check_with_nothing_to_look_at_says_so():
    data, schema, artifact = clean()
    for f in schema["figures"].values():
        f.pop("period", None)                     # nothing for cross-table to line up
    _, summary = validation.run_all(schema, data, artifact, None, threshold=0.95)
    cross = next(a for a in summary["agents"] if a["key"] == "cross_table")
    assert cross["checked"] == 0
    assert cross["description"].endswith("No figure in this PDF appears in more than one table.")


def test_scanned_pdf_runs_eight_checks_and_still_counts_every_figure():
    from tests.test_checks import META
    from app.extraction.pdf import page_kinds
    from app.extraction.schema_builder import extract
    import pymupdf
    data = (CORPUS / "acme_q2fy26_results_scanned.pdf").read_bytes()
    assert page_kinds(pymupdf.open(stream=data, filetype="pdf")) == (False, True)
    assert validation.checks_for(False, True) == {"total": 9, "max_per_figure": 8, "scanned": "all"}
    assert validation.checks_for(True, True)["max_per_figure"] == 9
    schema, artifact = extract(data, META)
    _, summary = validation.run_all(schema, data, artifact, None, threshold=0.95)
    agents = {a["key"]: a for a in summary["agents"]}
    assert agents["second_parser"]["ran"] is False and agents["second_parser"]["checked"] == 0
    assert sum(summary["consensus"].values()) == summary["figures_checked"]


# ------------------------------------------------------------------ report page


def test_results_report_is_one_page_with_every_table_and_passes_the_web_page_check():
    _, schema, _ = clean()
    files = site.render_report(schema, theme=theming.validate({}), disclaimer="Filed under Rule 33.")
    assert [k for k in files if k.endswith(".html")] == ["fy2026/q2/results/index.html"]
    html = files["fy2026/q2/results/index.html"].decode()
    assert validation.check_bundle(schema, files) == []
    # every table cell figure is on the page, with its exact raw string
    cells = [f for f in schema["figures"].values() if f.get("role") == "cell" and f.get("status") == "active"]
    assert cells and all(re.search(rf'data-fig="{f["id"]}"[^>]*>{re.escape(f["raw"])}<', html) for f in cells)


def test_long_tables_show_every_row_without_javascript():
    # a table is shown whole, as in the PDF: no row is folded away behind a "Show all rows" switch
    _, schema, _ = clean()
    files = site.render_report(schema, theme=theming.validate({}), disclaimer="d")
    pages = [d.decode() for k, d in files.items() if k.endswith("index.html")]
    html = " ".join(pages)
    assert 'class="rows-toggle"' not in html and 'class="extra"' not in html
    assert all("<script" not in p.split("</head>")[1].replace('<script type="application/ld+json">', "") for p in pages)
    rows = sum(len(b.get("rows") or []) for s in schema["sections"] for b in s["blocks"] if b["type"] == "table")
    assert rows and html.count("<tr") >= rows


# ------------------------------------------------------------------ real-report edge cases (regression)


def test_index_page_numbers_microtext_currency_and_wrapped_dates_all_verify():
    """From a real report: short page numbers in a dotted-rule index table, a hidden
    0.66pt text layer behind a chart image, 'Rs.' prefixes, 'x' multiples and a date
    that wraps across lines must all verify (or be excluded) without false blocks."""
    from app.extraction.schema_builder import extract
    data = (CORPUS / "edge_cases_index_microtext.pdf").read_bytes()
    schema, artifact = extract(data, {"company_name": "Edge", "report_type": "other", "fiscal_year": 2027, "period": "q1",
                                      "currency": "INR", "reporting_unit": "₹ crore"})
    raws = [f["raw"] for f in schema["figures"].values()]
    assert "15,000" not in raws                                  # hidden microtext excluded
    assert {"16", "17", "Rs.8.0", "2.1x"} <= set(raws)
    issues, summary = validation.run_all(schema, data, artifact, None, threshold=0.95)
    blocking = [(i.check, i.expected, i.actual) for i in issues if i.severity == "blocking"]
    assert blocking == [], blocking
    assert any("too small to read" in i.message for i in issues)
    # ...and a wrong digit in the same places is still caught
    f = next(f for f in schema["figures"].values() if f["raw"] == "16")
    f["raw"], f["value"] = "18", "18"
    issues, _ = validation.run_all(schema, data, artifact, None, threshold=0.95)
    assert any(i.fid == f["id"] and i.check == "re_extraction" for i in issues)

"""AI layout over a whole report: a busy provider is asked again, one page's failure never stops
the others, and a report is never AI-laid for its first pages and plain for the rest because a
quota or the credits ran out part-way. No network: Gemini is a fake transport (ai_check._OVERRIDE)
answering with the bodies Google sends."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app import ai_check, ai_usage, db, page_layouts, storage
from app.config import get_settings
from app.tenancy import Role, system_context, tenant_context
from tests.conftest import add_member, make_tenant, make_user

DESIGN_PAGES = (2, 3, 4, 5)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def boom(_body):
        raise AssertionError("the real Gemini API must never be called in tests")
    monkeypatch.setattr(ai_check, "gemini_transport", boom)
    cfg = get_settings()
    for k, v in {"gemini_price_in_per_m": 0.30, "gemini_price_out_per_m": 2.50, "ai_credit_usd": 0.01,
                 "gemini_api_key": "test-key-not-real", "ai_layout_max_credits": 50}.items():
        monkeypatch.setattr(cfg, k, v)
    waits: list[float] = []
    monkeypatch.setattr(ai_check, "_sleep", waits.append)       # a retry never really waits here
    page_layouts._REJECTED_UNTIL[0] = 0.0
    yield waits
    ai_check._OVERRIDE.clear()


def _deck() -> bytes:
    """A prose page, then four picture spreads (design-led pages), each with its own words."""
    import pymupdf
    doc = pymupdf.open()
    prose = doc.new_page()
    prose.insert_textbox(pymupdf.Rect(72, 90, 520, 700), ("The Company continued to invest behind its brands. " * 20),
                         fontname="helv", fontsize=11)
    for p in range(4):
        spread = doc.new_page()
        spread.insert_text((60, 80), f"Brand spread {p + 1}", fontname="hebo", fontsize=22)
        for i, (x, y) in enumerate(((60, 120), (320, 120), (60, 420), (320, 420))):
            spread.draw_rect(pymupdf.Rect(x, y, x + 220, y + 220), color=None, fill=(0.2 + 0.15 * i, 0.4, 0.7))
            spread.insert_text((x, y + 240), f"Caption {p + 1} for brand range {chr(65 + i)}", fontname="helv", fontsize=9)
    return doc.tobytes()


@pytest.fixture(scope="module")
def deck():
    from app.extraction.schema_builder import extract
    from tests.test_faq_story import META
    pdf = _deck()
    schema, _ = extract(pdf, META)
    return schema, pdf


def _ctx():
    t, u = make_tenant(), make_user()
    add_member(t, u, Role.client_admin)
    return t, tenant_context(u.id, t.id, Role.client_admin)


def _answer(body: dict) -> dict:
    """A usable layout: the page's first text as its title, the rest left to validation."""
    prompt = body["contents"][0]["parts"][0]["text"]
    ids = [line.split()[0] for line in prompt.split("Elements:\n", 1)[1].splitlines()]
    layout = {"sections": [{"type": "heading", "level": 1, "ids": [i for i in ids if i.startswith("t")][:1]}]}
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(layout)}]}}],
            "usageMetadata": {"promptTokenCount": 900, "candidatesTokenCount": 60}}


def _page_of(body: dict) -> str:
    return body["contents"][0]["parts"][0]["text"].split("Brand spread ", 1)[1][:1]


def google_429(quota_id: str, delay: str) -> ai_check.ProviderBusy:
    """What Google's own 429 body says, read the way the real transport reads it."""
    payload = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "You exceeded your current quota.",
                         "details": [
                             {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{
                                 "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                                 "quotaId": quota_id, "quotaValue": "20"}]},
                             {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}]}}
    return ai_check.busy(429, payload, None, "Google is busy (HTTP 429, RESOURCE_EXHAUSTED).")


PER_MINUTE = "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"
PER_DAY = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"


# ------------------------------------------------------------------ reading the provider's answer


def test_a_429_body_says_which_quota_ran_out_and_how_long_to_wait():
    m = google_429(PER_MINUTE, "31s")
    assert m.retry_after == 31 and m.quotas == (PER_MINUTE,) and not m.exhausted       # wait, then ask again
    d = google_429(PER_DAY, "56197s")
    assert d.retry_after == 56197 and d.exhausted                                        # stop for the report
    # a daily quota with no delay named, or a long delay with no quota named: exhausted too
    assert ai_check.busy(429, {"error": {"details": [{"@type": "x.QuotaFailure",
                                                      "violations": [{"quotaId": PER_DAY}]}]}}, None, "m").exhausted
    assert ai_check.busy(429, None, "7200", "m").exhausted
    # another provider's Retry-After header; a server error with no body
    h = ai_check.busy(503, None, "12", "m")
    assert h.retry_after == 12 and not h.exhausted and h.status == 503
    assert ai_check.busy(500, "not json", None, "m").retry_after is None


def test_patience_waits_as_asked_doubles_its_own_waits_and_is_bounded(no_network):
    waits = no_network
    tries = []

    def flaky(_body):
        tries.append(1)
        if len(tries) == 1:
            raise google_429(PER_MINUTE, "31s")
        if len(tries) == 2:
            raise TimeoutError("no answer")
        return {"ok": True}
    assert ai_check.Patience(300).ask(flaky, {}) == {"ok": True}
    assert waits == [31.0, 4.0]                     # the provider's 31 s, then our own (doubled) wait
    # never more tries than RETRY_TRIES, never more waiting than the patience allows
    waits.clear()
    tries.clear()

    def down(_body):
        tries.append(1)
        raise ai_check.ProviderBusy("503", status=503)
    p = ai_check.Patience(10)
    with pytest.raises(ai_check.ProviderBusy):
        p.ask(down, {})
    assert sum(waits) <= 10 and len(tries) <= ai_check.RETRY_TRIES
    # an exhausted quota is never waited for
    waits.clear()
    with pytest.raises(ai_check.ProviderBusy):
        ai_check.Patience(300).ask(lambda _b: (_ for _ in ()).throw(google_429(PER_DAY, "56197s")), {})
    assert waits == []


# ------------------------------------------------------------------ a whole report


def test_a_per_minute_limit_is_waited_out_and_every_page_is_laid_out(deck, no_network):
    schema, pdf = deck
    _, ctx = _ctx()
    calls = []

    def limited(body):
        calls.append(_page_of(body))
        if len(calls) == 2:                          # the second call hits the per-minute limit once
            raise google_429(PER_MINUTE, "30s")
        return _answer(body)
    ai_check._OVERRIDE.append(limited)
    note: dict = {}
    try:
        lays = page_layouts.layouts_for(ctx, None, "sha-minute", schema, pdf, outcome=note)
    finally:
        storage.delete(ctx, page_layouts.cache_key("sha-minute"))
    assert sorted(lays) == list(DESIGN_PAGES) and note["status"] == "all"
    assert calls == ["1", "2", "2", "3", "4"] and no_network == [30.0]


def test_one_pages_failure_never_stops_the_pages_after_it_and_is_not_remembered(deck, no_network):
    """The old code stopped at the first failed call and kept every later page plain, and
    remembered the failure for six hours."""
    schema, pdf = deck
    _, ctx = _ctx()
    calls = []

    def page2_times_out(body):
        calls.append(_page_of(body))
        if _page_of(body) == "1":
            raise TimeoutError("model took too long")
        return _answer(body)
    ai_check._OVERRIDE.append(page2_times_out)
    note: dict = {}
    try:
        lays = page_layouts.layouts_for(ctx, None, "sha-busy", schema, pdf, outcome=note)
        assert sorted(lays) == [3, 4, 5] and note["status"] == "some" and note["built_in"] == [2]
        # asked again at the end of the run, and again on the next render (nothing remembered)
        assert calls.count("1") == 2 * ai_check.RETRY_TRIES
        calls.clear()
        again = page_layouts.layouts_for(ctx, None, "sha-busy", schema, pdf)
        assert calls and set(calls) == {"1"} and sorted(again) == [3, 4, 5]
    finally:
        storage.delete(ctx, page_layouts.cache_key("sha-busy"))


def test_a_daily_quota_running_out_part_way_leaves_the_whole_report_on_the_built_in_layout(deck, no_network):
    """Twenty calls a day, a report needing more: the old code laid out the first pages with
    the AI and left the rest plain. Now no page uses an AI layout this time; the layouts made are
    kept, and a render after the reset completes the report and makes only the missing calls."""
    schema, pdf = deck
    _, ctx = _ctx()
    calls = []

    def quota_of_two(body):
        calls.append(_page_of(body))
        if len(calls) > 2:
            raise google_429(PER_DAY, "56197s")
        return _answer(body)
    ai_check._OVERRIDE.append(quota_of_two)
    note: dict = {}
    try:
        assert page_layouts.layouts_for(ctx, None, "sha-day", schema, pdf, outcome=note) == {}
        assert calls == ["1", "2", "3"] and no_network == []              # stopped at once, no waiting
        assert note["status"] == "quota" and note["ai_pages"] == [] and note["kept_for_later"] == [2, 3]
        assert PER_DAY in note["reason"] and note["reset_at"]
        # a change to the design alone (no calls) doesn't show the two kept layouts either
        assert page_layouts.layouts_for(ctx, None, "sha-day", schema, pdf, cached_only=True) == {}
        # the next day: the two made are reused, only the missing two are asked
        ai_check._OVERRIDE[-1] = lambda body: (calls.append(_page_of(body)), _answer(body))[1]
        calls.clear()
        lays = page_layouts.layouts_for(ctx, None, "sha-day", schema, pdf, outcome=note)
        assert sorted(lays) == list(DESIGN_PAGES) and calls == ["3", "4"] and note["status"] == "all"
    finally:
        storage.delete(ctx, page_layouts.cache_key("sha-day"))


def test_a_provider_busy_past_the_runs_patience_leaves_the_whole_report_plain(deck, no_network, monkeypatch):
    schema, pdf = deck
    _, ctx = _ctx()
    monkeypatch.setattr(page_layouts, "PATIENCE_SECONDS", 5)
    calls = []

    def first_ok_then_down(body):
        calls.append(_page_of(body))
        if len(calls) == 1:
            return _answer(body)
        raise ai_check.ProviderBusy("Google is busy (HTTP 503).", status=503)
    ai_check._OVERRIDE.append(first_ok_then_down)
    note: dict = {}
    try:
        assert page_layouts.layouts_for(ctx, None, "sha-down", schema, pdf, outcome=note) == {}
        assert note["status"] == "busy" and note["kept_for_later"] == [2] and sum(no_network) <= 5
    finally:
        storage.delete(ctx, page_layouts.cache_key("sha-down"))


def test_an_unusable_answer_is_asked_twice_then_remembered(deck, no_network):
    schema, pdf = deck
    _, ctx = _ctx()
    calls = []

    def empty_for_page_3(body):
        calls.append(_page_of(body))
        if _page_of(body) == "2":
            return {"candidates": [{"content": {"parts": [{"text": '{"sections": []}'}]}}],
                    "usageMetadata": {"promptTokenCount": 900, "candidatesTokenCount": 5}}
        return _answer(body)
    ai_check._OVERRIDE.append(empty_for_page_3)
    note: dict = {}
    try:
        lays = page_layouts.layouts_for(ctx, None, "sha-empty", schema, pdf, outcome=note)
        assert sorted(lays) == [2, 4, 5] and calls.count("2") == 2 and note["unusable"] == [3]
        calls.clear()
        assert sorted(page_layouts.layouts_for(ctx, None, "sha-empty", schema, pdf)) == [2, 4, 5] and calls == []
    finally:
        storage.delete(ctx, page_layouts.cache_key("sha-empty"))


def test_credits_that_cannot_cover_every_page_lay_out_none(deck, no_network):
    """Checked before the first call: the workspace's remaining credits can't pay for all the
    pages still to lay out, so none is asked and no page (not even one laid out before) uses an
    AI layout — never AI for some pages and plain for the rest."""
    schema, pdf = deck
    t, ctx = _ctx()
    calls = []
    ai_check._OVERRIDE.append(lambda body: (calls.append(_page_of(body)), _answer(body))[1])
    try:
        # two pages laid out earlier (cached)...
        with db.session(system_context()) as s:
            s.execute(text("UPDATE tenants SET ai_monthly_credit_limit = 1000 WHERE id = :t"), {"t": t.id})
        first = page_layouts.layouts_for(ctx, None, "sha-budget", schema, pdf)
        cache = json.loads(storage.get(ctx, page_layouts.cache_key("sha-budget")))
        storage.put(ctx, page_layouts.cache_key("sha-budget"),
                    json.dumps({k: v for k, v in cache.items() if k in ("2", "3")}).encode(), "application/json")
        assert sorted(first) == list(DESIGN_PAGES)
        # ...then a monthly limit with less left than the other two need
        used = ai_usage.allowance(ctx)["used"]
        with db.session(system_context()) as s:
            s.execute(text("UPDATE tenants SET ai_monthly_credit_limit = :l WHERE id = :t"), {"l": used, "t": t.id})
        calls.clear()
        note: dict = {}
        assert page_layouts.layouts_for(ctx, None, "sha-budget", schema, pdf, outcome=note) == {}
        assert calls == [] and note["status"] == "over_budget" and note["need_credits"] > note["budget_credits"]
    finally:
        storage.delete(ctx, page_layouts.cache_key("sha-budget"))

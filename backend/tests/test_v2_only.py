"""Production builds with v2 only. PIPELINE_V2 is on by default; when v2 can't read a PDF the build
stops with a plain message in Step 1 (a scan, the AI credits used up, no model key on the server, no
page answered, a crash) and the old reader never builds it instead. Try again starts it over.
No network: the model is the fake of test_v2_pipeline."""

from __future__ import annotations

import logging

import pytest
from sqlalchemy import text

from app import db, pipeline
from app.config import get_settings
from app.tenancy import system_context
from app.v2 import build as v2build
from tests.test_pipeline_e2e import admin_client, drain  # noqa: F401 - admin_client is a fixture
from tests.test_v2_pipeline import _base, _create, _pdf, _scanned_pdf, v2_on  # noqa: F401 - v2_on is a fixture


@pytest.fixture
def old_reader_calls(monkeypatch):
    """Every call of the old extractor, which must never run while v2 is on."""
    calls: list = []

    def spy(*a, **kw):
        calls.append(a)
        raise AssertionError("the old reader ran while v2 is on")
    monkeypatch.setattr(pipeline, "extract", spy)
    return calls


def _stopped(client, t, rid, vid) -> tuple[dict, dict]:
    """The version (failed, with its message) and what the audit log says about the stop."""
    v = client.get(_base(t, rid, vid)).json()
    with db.session(system_context()) as s:
        rows = s.execute(text("SELECT after FROM audit_log WHERE action = 'pipeline.v2_stopped' AND target_id = :v"),
                         {"v": str(vid)}).scalars().all()
        job = s.execute(text("SELECT status, attempts FROM jobs WHERE version_id = :v AND kind = 'pipeline.extract' "
                             "ORDER BY created_at DESC LIMIT 1"), {"v": vid}).one()
    assert len(rows) == 1, rows
    # not retried by itself: each attempt would pay for the model again (Try again is the person's)
    assert tuple(job) == ("failed", 1)
    return v, rows[0]


def test_v2_is_on_by_default_and_only_an_explicit_false_turns_it_off(monkeypatch):
    from app.config import Settings
    monkeypatch.delenv("PIPELINE_V2", raising=False)
    assert Settings().pipeline_v2 is True  # type: ignore[call-arg]
    monkeypatch.setenv("PIPELINE_V2", "")                 # a template's blank line
    assert Settings().pipeline_v2 is True  # type: ignore[call-arg]
    monkeypatch.setenv("PIPELINE_V2", "false")
    assert Settings().pipeline_v2 is False  # type: ignore[call-arg]
    # ...on a development machine or in the tests only: a server builds with v2 whatever its env says
    monkeypatch.setenv("APP_ENV", "development")
    assert Settings().pipeline_v2 is False  # type: ignore[call-arg]
    monkeypatch.setenv("APP_ENV", "production")
    assert Settings().pipeline_v2 is True  # type: ignore[call-arg]


def test_production_builds_with_v2_even_when_its_env_says_pipeline_v2_0(admin_client, v2_on,  # noqa: F811
                                                                         old_reader_calls, monkeypatch, request,
                                                                         caplog):
    """Nobody has to change a server's settings: APP_ENV=production with PIPELINE_V2=0 left in its
    env file still builds with v2, and says once in the log that the setting is ignored."""
    from app.config import get_settings as settings_now
    keep = {k: getattr(settings_now(), k) for k in ("v2_provider", "gmi_api_key", "gmi_model", "v2_cache_dir")}
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PIPELINE_V2", "0")
    settings_now.cache_clear()
    request.addfinalizer(settings_now.cache_clear)        # (the next test reads the test settings again)
    caplog.set_level(logging.WARNING, logger="app.config")
    prod = settings_now()
    for k, v in keep.items():                             # (the fake model of v2_on)
        monkeypatch.setattr(prod, k, v)
    assert prod.is_production and prod.pipeline_v2 is True
    said = [r.getMessage() for r in caplog.records if r.name == "app.config"]
    assert len(said) == 1 and "PIPELINE_V2" in said[0] and "ignored" in said[0]
    client, t, _ = admin_client
    rid, vid = _create(client, t, _pdf())
    drain()
    assert client.get(_base(t, rid, vid)).json()["status"] in ("needs_review", "validation_issues")
    assert client.get(_base(t, rid, vid) + "/schema").json()["schema_version"] == "2.0"
    with db.session(system_context()) as s:
        feature = s.execute(text("SELECT DISTINCT feature FROM ai_usage WHERE version_id = :v"), {"v": vid}).scalars().all()
    assert feature == ["v2_read"] and v2_on.requests and old_reader_calls == []


def test_a_full_build_reads_with_v2_and_publishes(admin_client, v2_on, old_reader_calls):  # noqa: F811
    client, t, _ = admin_client
    rid, vid = _create(client, t, _pdf())
    drain()
    v = client.get(_base(t, rid, vid)).json()
    assert v["status"] == "needs_review", v
    assert client.get(_base(t, rid, vid) + "/schema").json()["schema_version"] == "2.0"
    with db.session(system_context()) as s:
        after = s.execute(text("SELECT after FROM audit_log WHERE action = 'pipeline.extracted' AND target_id = :v"),
                          {"v": str(vid)}).scalar_one()
        feature = s.execute(text("SELECT DISTINCT feature FROM ai_usage WHERE version_id = :v"), {"v": vid}).scalars().all()
    assert after["v2"]["usage"]["calls"] == len(v2_on.requests) > 0 and feature == ["v2_read"]
    r = client.post(_base(t, rid, vid) + "/publish", json={"confirm_reviewed": True})
    assert r.status_code == 200, r.text
    from fastapi.testclient import TestClient

    from app.public import app as public_app, clear_caches
    clear_caches()
    path = client.get(f"/api/tenants/{t.id}/reports/{rid}").json()["path"]
    page = TestClient(public_app).get(path, headers={"host": f"{t.slug}.preview.platform.example.com"})
    assert page.status_code == 200 and "Quarterly Highlights" in page.text
    assert old_reader_calls == []


def test_a_scanned_pdf_is_refused_as_soon_as_it_is_dropped(admin_client, v2_on, old_reader_calls):  # noqa: F811
    """Not after the person has filled in its details, chosen a look and a design and started the
    build, as it used to be; nothing is stored and no trial PDF is used."""
    client, t, _ = admin_client
    r = client.post(f"/api/tenants/{t.id}/reports/inspect",
                    files={"file": ("scan.pdf", _scanned_pdf(2), "application/pdf")})
    assert r.status_code == 422 and r.json()["field"] == "file"
    assert r.json()["detail"].startswith("This PDF is a scan: its pages are pictures with no text in them")
    with db.session(system_context()) as s:
        assert s.scalar(text("SELECT count(*) FROM source_files WHERE tenant_id = :t"), {"t": t.id}) == 0
    # a PDF with real text on one page and scans on the rest is built (its scanned pages flagged)
    from tests.test_v2_pipeline import _scanned_after_text
    ok = client.post(f"/api/tenants/{t.id}/reports/inspect",
                     files={"file": ("mixed.pdf", _scanned_after_text(), "application/pdf")})
    assert ok.status_code == 200, ok.text
    assert v2_on.requests == [] and old_reader_calls == []


def test_a_scanned_pdf_stops_with_the_scan_message(admin_client, v2_on, old_reader_calls):  # noqa: F811
    """Should one reach the build all the same (the one-step upload API), it still stops there."""
    from tests.test_v2_pipeline import META
    client, t, _ = admin_client
    r = client.post(f"/api/tenants/{t.id}/reports", files={"file": ("scan.pdf", _scanned_pdf(2), "application/pdf")},
                    data=META)
    assert r.status_code == 201, r.text
    rid, vid = r.json()["report_id"], r.json()["version"]["id"]
    drain()
    v, why = _stopped(client, t, rid, vid)
    assert v["status"] == "failed" and v["error"] == (
        "This PDF is a scan: its pages are images with no text. Only PDFs with real text can be turned into a "
        "web page for now.")
    assert why["kind"] == "scanned" and "no text layer" in why["reason"]
    assert v2_on.requests == [] and old_reader_calls == []      # no model call is paid for a scan


def test_ai_credits_used_up_stop_with_the_credits_message(admin_client, v2_on, old_reader_calls):  # noqa: F811
    client, t, _ = admin_client
    with db.session(system_context()) as s:
        s.execute(text("UPDATE tenants SET ai_monthly_credit_limit = 0 WHERE id = :t"), {"t": t.id})
    rid, vid = _create(client, t, _pdf())
    drain()
    v, why = _stopped(client, t, rid, vid)
    assert v["status"] == "failed"
    assert v["error"] == "This month's pages are used up. Add pages in Usage or choose a bigger plan, then build again."
    assert why["kind"] == "credits"
    assert v2_on.requests == [] and old_reader_calls == []


def test_no_model_key_stops_with_the_setup_message_and_logs_it(admin_client, v2_on, old_reader_calls,  # noqa: F811
                                                                monkeypatch, caplog):
    client, t, _ = admin_client
    cfg = get_settings()
    monkeypatch.setattr(cfg, "v2_provider", "")
    monkeypatch.setattr(cfg, "gmi_api_key", None)
    monkeypatch.setattr(cfg, "gemini_api_key", None)
    caplog.set_level(logging.ERROR, logger="app.pipeline")
    rid, vid = _create(client, t, _pdf())
    drain()
    v, why = _stopped(client, t, rid, vid)
    assert v["status"] == "failed" and v["error"] == "AI reading isn't set up on this server yet."
    assert why["kind"] == "no_key"
    assert any(r.levelno == logging.ERROR and "no model key" in r.getMessage() for r in caplog.records)
    assert v2_on.requests == [] and old_reader_calls == []


def test_no_page_answered_stops_with_the_retry_message(admin_client, v2_on, old_reader_calls, monkeypatch):  # noqa: F811
    import io
    import urllib.error

    from app.v2 import label as lb
    client, t, _ = admin_client
    monkeypatch.setattr(get_settings(), "gemini_api_key", None)    # (no second provider to ask)

    def down(url, body, headers, timeout=300):      # (an answer no retry changes: no minutes of waits)
        raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(b'{"error":"bad request"}'))
    monkeypatch.setattr(lb, "_http", down)
    rid, vid = _create(client, t, _pdf())
    drain()
    v, why = _stopped(client, t, rid, vid)
    assert v["status"] == "failed" and v["error"] == "We couldn't read this PDF right now. Please try again."
    assert why["kind"] == "failed" and "read none of the" in why["reason"]
    assert old_reader_calls == []


def test_a_v2_crash_stops_with_the_retry_message_and_try_again_builds_it(admin_client, v2_on,  # noqa: F811
                                                                         old_reader_calls, monkeypatch):
    client, t, _ = admin_client
    real = v2build.extract_v2

    def crash(*a, **kw):
        raise RuntimeError("something broke inside v2")
    monkeypatch.setattr(v2build, "extract_v2", crash)
    rid, vid = _create(client, t, _pdf())
    drain()
    v, why = _stopped(client, t, rid, vid)
    assert v["status"] == "failed" and v["error"] == "We couldn't read this PDF right now. Please try again."
    assert why["kind"] == "crashed" and "RuntimeError" in why["reason"] and why["traceback"]
    assert old_reader_calls == []

    # Step 1's Try again (the rerun the dashboard sends) builds it once v2 reads again
    monkeypatch.setattr(v2build, "extract_v2", real)
    r = client.post(_base(t, rid, vid) + "/rerun")
    assert r.status_code == 200, r.text
    drain()
    v = client.get(_base(t, rid, vid)).json()
    assert v["status"] in ("needs_review", "validation_issues") and v["error"] is None, v
    assert client.get(_base(t, rid, vid) + "/schema").json()["schema_version"] == "2.0"
    assert old_reader_calls == []


# ------------------------------------------------------------------ one Gemini model for every call


def test_every_gemini_call_uses_v2s_model_whatever_gemini_model_says(monkeypatch):
    from app.config import Settings
    from app.v2 import label as lb
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")      # a server left with an older model
    monkeypatch.setenv("GMI_API_KEY", "")
    monkeypatch.delenv("V2_PROVIDER", raising=False)
    monkeypatch.delenv("V2_GEMINI_MODEL", raising=False)
    s = Settings()  # type: ignore[call-arg]
    p = v2build.provider_from_settings(s)
    assert (p.name, p.model) == ("gemini", "gemini-3.5-flash-lite")
    assert s.gemini_model == "gemini-3.5-flash-lite"            # (the AI double-check and page layouts too)
    monkeypatch.setenv("V2_GEMINI_MODEL", "")                   # a template's blank line
    assert v2build.provider_from_settings(Settings()).model == "gemini-3.5-flash-lite"  # type: ignore[call-arg]
    assert Settings().gemini_model == "gemini-3.5-flash-lite"  # type: ignore[call-arg]
    assert lb.provider_from_env("gemini").model == "gemini-3.5-flash-lite"
    monkeypatch.setenv("V2_GEMINI_MODEL", "gemini-next")        # set on purpose: taken
    assert v2build.provider_from_settings(Settings()).model == "gemini-next"  # type: ignore[call-arg]
    assert Settings().gemini_model == "gemini-next"  # type: ignore[call-arg]
    assert lb.provider_from_env("gemini").model == "gemini-next"


class FakeGoogle:
    """Stands in for Google's Gemini API: records where each request went."""

    def __init__(self) -> None:
        self.urls: list[str] = []

    def __call__(self, url: str, body: dict, headers: dict, timeout: float = 300) -> dict:
        import json

        from tests.test_v2_pipeline import _fake_answer
        assert "chat/completions" not in url and headers.get("x-goog-api-key") == "g-key"
        self.urls.append(url)
        return {"candidates": [{"content": {"parts": [{"text": json.dumps(_fake_answer(body))}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5}}


def test_a_build_on_google_calls_gemini_3_5_flash_lite(admin_client, v2_on, old_reader_calls,  # noqa: F811
                                                       monkeypatch):
    from app.v2 import label as lb
    client, t, _ = admin_client
    cfg = get_settings()
    monkeypatch.setattr(cfg, "v2_provider", "")
    monkeypatch.setattr(cfg, "gmi_api_key", None)
    monkeypatch.setattr(cfg, "gemini_api_key", "g-key")
    google = FakeGoogle()
    monkeypatch.setattr(lb, "_http", google)
    rid, vid = _create(client, t, _pdf())
    drain()
    assert client.get(_base(t, rid, vid)).json()["status"] in ("needs_review", "validation_issues")
    assert google.urls and all(u.endswith("/models/gemini-3.5-flash-lite:generateContent") for u in google.urls)
    with db.session(system_context()) as s:
        rows = s.execute(text("SELECT provider, model FROM ai_usage WHERE version_id = :v"), {"v": vid}).all()
    assert [tuple(r) for r in rows] == [("gemini", "gemini-3.5-flash-lite")]
    assert old_reader_calls == []

"""Storage and email behaviour that only shows up on real hosts."""

import errno

import pytest

from app import emailer, storage


def test_read_only_disk_says_what_to_configure(tmp_path, monkeypatch):
    backend = storage.LocalBackend(str(tmp_path))

    def ro(*a, **k):
        raise OSError(errno.EROFS, "Read-only file system")
    monkeypatch.setattr(storage.Path, "mkdir", ro)
    with pytest.raises(storage.StorageError, match="BLOB_READ_WRITE_TOKEN"):
        backend.put("t/x.pdf", b"x", "application/pdf")


def _s3_env(monkeypatch, **env):
    """Settings from these variables only: the developer's .env file must not leak in."""
    from app.config import Settings
    for k in ("S3_SSE", "S3_ENDPOINT_URL", "S3_REGION", "S3_BUCKET", "BUCKET", "ENDPOINT", "REGION"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(storage, "get_settings", lambda: Settings(_env_file=None))
    storage._backend.cache_clear()


@pytest.fixture
def fake_boto(monkeypatch):
    calls = {}

    class Client:
        def put_object(self, **kw):
            calls["put"] = kw

    import boto3
    monkeypatch.setattr(boto3, "client", lambda *a, **kw: calls.update(client=kw) or Client())
    yield calls
    storage._backend.cache_clear()


def test_s3_compatible_bucket_without_sse_header(monkeypatch, fake_boto):
    """Railway's bucket variable names work, and no SSE header goes to a non-AWS endpoint."""
    _s3_env(monkeypatch, BUCKET="b", ENDPOINT="https://storage.example", ACCESS_KEY_ID="k", SECRET_ACCESS_KEY="s")
    storage._backend().put("a/b", b"x", "text/plain")
    assert fake_boto["client"]["endpoint_url"] == "https://storage.example"
    assert fake_boto["client"]["aws_access_key_id"] == "k" and fake_boto["client"]["region_name"] == "auto"
    assert "ServerSideEncryption" not in fake_boto["put"] and fake_boto["put"]["Bucket"] == "b"


def test_aws_s3_keeps_server_side_encryption(monkeypatch, fake_boto):
    _s3_env(monkeypatch, S3_BUCKET="b", S3_REGION="us-east-1")
    storage._backend().put("a/b", b"x", "text/plain")
    assert fake_boto["put"]["ServerSideEncryption"] == "AES256"


def test_sign_in_email_does_not_wait_for_smtp(monkeypatch):
    sent, started = [], []
    monkeypatch.setattr(emailer, "send", lambda *a: sent.append(a))
    monkeypatch.setattr(emailer.threading, "Thread", lambda target, **k: type("T", (), {"start": lambda self: started.append(target)})())
    monkeypatch.setattr(emailer, "get_settings", lambda: type("S", (), {"email_backend": "smtp"})())
    monkeypatch.delenv("VERCEL", raising=False)
    emailer.send_soon("a@b.c", "s", "b")
    assert started and not sent                          # handed to a thread, request not blocked
    monkeypatch.setenv("VERCEL", "1")
    emailer.send_soon("a@b.c", "s", "b")
    assert sent                                          # serverless: sent before the response


def test_a_refused_sign_in_code_is_said_not_hidden(monkeypatch):
    import time

    import pytest
    monkeypatch.setattr(emailer, "get_settings", lambda: type("S", (), {"email_backend": "smtp"})())
    monkeypatch.delenv("VERCEL", raising=False)

    def refused(*a):
        raise RuntimeError("Resend refused the email (403): The feedgraph.ai domain is not verified")
    monkeypatch.setattr(emailer, "send", refused)
    with pytest.raises(emailer.EmailNotSent, match="not verified"):
        emailer.send_checked("a@b.c", "s", "b")
    # a slow mail service: the person isn't kept waiting past `wait`, the send carries on
    monkeypatch.setattr(emailer, "send", lambda *a: time.sleep(0.5))
    t0 = time.monotonic()
    emailer.send_checked("a@b.c", "s", "b", wait=0.05)
    assert time.monotonic() - t0 < 0.4


# ------------------------------------------------------------------ Vercel Blob

def _fake_blob_store():
    """Vercel Blob's HTTP API, in memory: the same endpoints the SDK uses."""
    import httpx
    from urllib.parse import unquote, urlparse
    files: dict[str, tuple[bytes, str]] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        host, path = req.url.host, req.url.path
        if host == "vercel.com":
            assert req.headers["authorization"].startswith("Bearer vercel_blob_rw_")
            assert req.headers["x-api-version"] == "12"
            if req.method == "PUT":
                assert req.headers["x-vercel-blob-access"] == "private"
                files[req.url.params["pathname"]] = (req.content, req.headers["x-content-type"])
                return httpx.Response(200, json={"pathname": req.url.params["pathname"]})
            if path.endswith("/delete"):
                import json
                for u in json.loads(req.content)["urls"]:
                    files.pop(unquote(urlparse(u).path.lstrip("/")), None)
                return httpx.Response(200, json={})
            key = unquote(urlparse(req.url.params["url"]).path.lstrip("/"))
            return httpx.Response(200, json={}) if key in files else httpx.Response(404, json={"error": {"code": "not_found"}})
        assert host == "store1.private.blob.vercel-storage.com" and req.url.params["cache"] == "0"
        key = unquote(path.lstrip("/"))
        return httpx.Response(200, content=files[key][0]) if key in files else httpx.Response(404)

    backend = storage.VercelBlobBackend("vercel_blob_rw_STORE1_" + "s" * 30)
    backend.http = httpx.Client(transport=httpx.MockTransport(handler))
    return backend, files


def test_vercel_blob_round_trip():
    backend, files = _fake_blob_store()
    backend.put("tenants/t/a b.webp", b"img", "image/webp")
    assert files["tenants/t/a b.webp"] == (b"img", "image/webp")
    assert backend.get("tenants/t/a b.webp") == b"img" and backend.exists("tenants/t/a b.webp")
    backend.delete("tenants/t/a b.webp")
    assert not backend.exists("tenants/t/a b.webp")
    with pytest.raises(storage.StorageError):
        backend.get("tenants/t/a b.webp")


def test_blob_is_picked_when_a_store_is_connected(monkeypatch):
    from app.config import Settings
    monkeypatch.delenv("STORAGE_BACKEND", raising=False)
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_STORE1_" + "s" * 30)
    monkeypatch.setattr(storage, "get_settings", lambda: Settings(_env_file=None))
    storage._backend.cache_clear()
    try:
        assert isinstance(storage._backend(), storage.VercelBlobBackend)
    finally:
        storage._backend.cache_clear()


def test_large_pdf_goes_straight_to_blob_then_inspect(client, monkeypatch):
    """The browser gets a token for one key in its own tenant, uploads there directly,
    and /inspect picks the file up from storage (it never passes through the API)."""
    import base64
    import json
    from pathlib import Path

    from app.tenancy import Role
    from tests.conftest import add_member, make_tenant, make_user, sign_in
    backend, files = _fake_blob_store()
    monkeypatch.setattr(storage, "_backend", lambda: backend)
    t, u = make_tenant(), make_user()
    add_member(t, u, Role.client_admin)
    sign_in(client, u)
    r = client.post(f"/api/tenants/{t.id}/reports/upload-url", json={"filename": "acme.pdf", "size_bytes": 1000})
    dest = r.json()
    assert dest["mode"] == "direct" and dest["pathname"] == f"tenants/{t.id}/{dest['key']}"
    sig_payload = base64.b64decode(dest["token"].split("_", 4)[4]).decode()
    claims = json.loads(base64.b64decode(sig_payload.split(".", 1)[1]))
    assert claims["pathname"] == dest["pathname"] and claims["allowedContentTypes"] == ["application/pdf"]

    pdf = (Path(__file__).resolve().parents[2] / "corpus" / "synthetic" / "acme_q2fy26_results.pdf").read_bytes()
    files[dest["pathname"]] = (pdf, "application/pdf")           # what the browser's upload did
    r = client.post(f"/api/tenants/{t.id}/reports/inspect", data={"incoming": dest["key"], "filename": "acme.pdf"})
    assert r.status_code == 200, r.text
    assert r.json()["filename"] == "acme.pdf" and r.json()["detected"]["company_name"] == "Acme Industries Limited"
    assert dest["pathname"] not in files                             # the incoming copy is cleaned up
    assert any(k.startswith(f"tenants/{t.id}/sources/") for k in files)

    # A key outside the incoming/ shape (e.g. another tenant's path) is refused outright.
    r = client.post(f"/api/tenants/{t.id}/reports/inspect", data={"incoming": "../x/sources/a.pdf"})
    assert r.status_code == 400
    too_big = client.post(f"/api/tenants/{t.id}/reports/upload-url", json={"filename": "x.pdf", "size_bytes": 10 ** 12})
    assert too_big.status_code == 413


def test_form_upload_when_storage_takes_no_direct_uploads(client):
    from app.tenancy import Role
    from tests.conftest import add_member, make_tenant, make_user, sign_in
    t, u = make_tenant(), make_user()
    add_member(t, u, Role.client_admin)
    sign_in(client, u)
    assert client.post(f"/api/tenants/{t.id}/reports/upload-url", json={"filename": "a.pdf", "size_bytes": 10}).json() == {"mode": "form"}


def test_copied_dev_env_local_still_uses_blob_on_vercel(monkeypatch):
    from app.config import Settings
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_STORE1_" + "s" * 30)
    monkeypatch.setattr(storage, "get_settings", lambda: Settings(_env_file=None))
    monkeypatch.setenv("VERCEL", "1")
    assert storage.backend_kind() == "vercel_blob"
    monkeypatch.delenv("VERCEL")
    assert storage.backend_kind() == "local"          # a real disk: an explicit choice is kept


def test_blob_token_found_under_a_custom_prefix(monkeypatch):
    from app.config import Settings
    monkeypatch.delenv("BLOB_READ_WRITE_TOKEN", raising=False)
    monkeypatch.setenv("REPORTS_READ_WRITE_TOKEN", "vercel_blob_rw_STORE9_" + "s" * 30)
    assert Settings(_env_file=None).blob_read_write_token.startswith("vercel_blob_rw_STORE9_")


def test_remote_batches_run_in_parallel_and_report_failures(monkeypatch):
    """A remote store is ~1 s per object from far away; a report is ~50 objects."""
    import threading
    import time
    import uuid as _uuid

    import pytest as _pytest

    from app import storage
    from app.tenancy import tenant_context

    class SlowRemote:
        def __init__(self):
            self.data, self.lock, self.live, self.peak = {}, threading.Lock(), 0, 0

        def _enter(self):
            with self.lock:
                self.live += 1
                self.peak = max(self.peak, self.live)

        def _leave(self):
            with self.lock:
                self.live -= 1

        def put(self, k, d, c):
            self._enter(); time.sleep(0.05); self.data[k] = d; self._leave()
            if d == b"boom":
                raise storage.StorageError("upload failed")

        def get(self, k):
            self._enter(); time.sleep(0.05); self._leave()
            return self.data[k]

    fake = SlowRemote()
    monkeypatch.setattr(storage, "_backend", lambda: fake)
    ctx = tenant_context(None, _uuid.uuid4(), None)
    items = [(f"k{i}", f"v{i}".encode(), "text/plain") for i in range(16)]
    t = time.perf_counter()
    storage.put_many(ctx, items)
    assert time.perf_counter() - t < 16 * 0.05 / 2 and fake.peak > 1
    got = storage.get_many(ctx, [k for k, _, _ in items])
    assert got == {k: d for k, d, _ in items}
    up = storage.Uploader(ctx)
    up.put("p1", b"x", "image/webp")
    up.put("p2", b"boom", "image/webp")
    with _pytest.raises(storage.StorageError):
        up.finish()                                   # a failed page upload fails the render


def test_a_busy_blob_store_is_retried_not_fatal(monkeypatch):
    """Vercel Blob answers 503 "Blob service is currently unavailable" under load: one such
    answer must not fail a whole render."""
    import httpx

    backend, files = _fake_blob_store()
    real = backend.http._transport.handler
    seen = {"n": 0}

    def flaky(req):
        if req.method == "PUT":
            seen["n"] += 1
            if seen["n"] <= 2:
                return httpx.Response(503, json={"error": {"message": "Blob service is currently unavailable."}})
        return real(req)
    backend.http = httpx.Client(transport=httpx.MockTransport(flaky))
    monkeypatch.setattr(storage.VercelBlobBackend, "RETRY_DELAYS", (0, 0, 0, 0, 0))
    backend.put("t/a.webp", b"img", "image/webp")
    assert seen["n"] == 3 and files["t/a.webp"][0] == b"img"
    # a store that stays down still fails, with the store's own message
    backend.http = httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(503, json={"error": {"message": "down"}})))
    with pytest.raises(storage.StorageError, match="503"):
        backend.put("t/b.webp", b"img", "image/webp")


def test_large_pdf_goes_straight_to_r2_with_a_presigned_url(client, monkeypatch):
    """Cloudflare R2 / S3: the browser gets a presigned PUT for one key in its own tenant,
    uploads there, and /inspect picks it up. R2 can't cap size up front, so /inspect does."""
    from pathlib import Path
    from urllib.parse import parse_qs, urlparse

    from app.config import get_settings
    from app.tenancy import Role
    from tests.conftest import add_member, make_tenant, make_user, sign_in

    class MemoryR2(storage.S3Backend):            # real boto3 signing, objects kept in memory
        def __init__(self):
            super().__init__("reports", "auto", "https://acct123.r2.cloudflarestorage.com",
                             access_key="AKIDEXAMPLE", secret_key="secret-example")
            self.files = {}

        def put(self, k, d, c):
            self.files[k] = d

        def get(self, k):
            if k not in self.files:
                raise storage.StorageError("not found")
            return self.files[k]

        def exists(self, k):
            return k in self.files

        def delete(self, k):
            self.files.pop(k, None)

    backend = MemoryR2()
    monkeypatch.setattr(storage, "_backend", lambda: backend)
    t, u = make_tenant(), make_user()
    add_member(t, u, Role.client_admin)
    sign_in(client, u)
    dest = client.post(f"/api/tenants/{t.id}/reports/upload-url", json={"filename": "a.pdf", "size_bytes": 1000}).json()
    assert dest["mode"] == "presigned" and dest["headers"] == {"Content-Type": "application/pdf"}
    url = urlparse(dest["url"])
    assert url.hostname.endswith("r2.cloudflarestorage.com") and url.path.endswith(f"tenants/{t.id}/{dest['key']}")
    q = parse_qs(url.query)
    assert q["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"] and int(q["X-Amz-Expires"][0]) <= 900
    assert "secret-example" not in dest["url"]

    pdf = (Path(__file__).resolve().parents[2] / "corpus" / "synthetic" / "acme_q2fy26_results.pdf").read_bytes()
    backend.files[f"tenants/{t.id}/{dest['key']}"] = pdf            # what the browser's PUT did
    r = client.post(f"/api/tenants/{t.id}/reports/inspect", data={"incoming": dest["key"], "filename": "acme.pdf"})
    assert r.status_code == 200, r.text
    assert f"tenants/{t.id}/{dest['key']}" not in backend.files      # incoming copy cleaned up

    # Too big after the fact: refused and deleted.
    big = client.post(f"/api/tenants/{t.id}/reports/upload-url", json={"filename": "b.pdf", "size_bytes": 1000}).json()
    monkeypatch.setattr(get_settings(), "max_upload_mb", 0)
    backend.files[f"tenants/{t.id}/{big['key']}"] = pdf
    r = client.post(f"/api/tenants/{t.id}/reports/inspect", data={"incoming": big["key"], "filename": "b.pdf"})
    assert r.status_code == 413 and f"tenants/{t.id}/{big['key']}" not in backend.files


def test_resend_smtp_settings_send_through_its_https_api(monkeypatch):
    """smtp.resend.com + its API key: one HTTPS request instead of an SMTP conversation."""
    from app import emailer
    from app.config import get_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg, "email_backend", "smtp")
    monkeypatch.setattr(cfg, "smtp_host", "smtp.resend.com")
    monkeypatch.setattr(cfg, "smtp_password", "re_test_key")
    sent = {}

    class R:
        status_code = 200
        text = "{}"

    def fake_post(url, **kw):
        sent.update(url=url, **kw)
        return R()

    import httpx
    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(emailer.smtplib, "SMTP", lambda *a, **k: (_ for _ in ()).throw(AssertionError("SMTP used")))
    emailer.send("a@example.com", "123456 is your code", "body")
    assert sent["url"] == "https://api.resend.com/emails"
    assert sent["headers"]["Authorization"] == "Bearer re_test_key"
    assert sent["json"]["to"] == ["a@example.com"] and sent["json"]["subject"] == "123456 is your code"

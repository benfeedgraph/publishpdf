"""v2 model answers kept in the app's object storage when that is S3 (app/v2/label.py), so a
redeploy (a new container, an empty cache folder) doesn't pay for them again:

  - an answer kept in storage is used when the cache folder is empty, with no model call, and is
    copied into the folder;
  - a new answer is kept in the folder and in storage, at v2-cache/<its name in the folder>, after
    one GET per key (no listing);
  - an answer the same model gave through the other provider counts, as on disk;
  - a storage error is a cache miss (logged without secrets), never a failed build;
  - with local storage (development, tests) nothing changes: storage is never touched.
"""

from __future__ import annotations

import json
import logging

import pytest

from app import storage
from app.v2 import label as lb

PROVIDER = lb.Provider("gmi", "test-model", "secret-key", "https://example.invalid/v1", 2)
SHA = "ab" * 32


def _page() -> dict:
    t = lambda k, text, y: {"id": f"p1-t{k}", "text": text, "bbox": [40, y, 300, y + 12], "size": 10,  # noqa: E731
                            "bold": False, "italic": False, "colour": "#000000", "font": "Helvetica"}
    return {"page": 1, "width": 600, "height": 400,
            "text": [t(1, "Results", 20), t(2, "Sales grew", 60), t(3, "in every market", 74), t(4, "Page 1", 380)],
            "images": [{"id": "p1-i1", "bbox": [320, 100, 560, 300], "xref": 5, "pixels": [100, 80],
                        "format": "png", "name": "x5.png"}],
            "drawings": [{"id": "p1-d1", "bbox": [0, 0, 600, 400], "fill": "#ffffff", "stroke": None, "paths": 1}]}


GOOD = {"page_title": "Results", "title_ids": ["p1-t1"], "page_role": "content", "continues_previous": False, "blocks": [
    {"type": "heading", "level": 1, "ids": ["p1-t1"]},
    {"type": "paragraph", "ids": ["p1-t2", "p1-t3"]},
    {"type": "image", "image_kind": "photo", "description": "", "ids": ["p1-i1"], "caption_ids": []},
    {"type": "header_footer", "ids": ["p1-t4"]},
    {"type": "decoration", "ids": ["p1-d1"]}]}


def _resp(answer: dict) -> dict:
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}],
            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20, "thoughtsTokenCount": 0}}


class FakeS3:
    """Speaks storage's backend interface the way S3Backend does: a missing key is StorageError("not found")."""

    def __init__(self, fail: Exception | None = None) -> None:
        self.objects: dict[str, bytes] = {}
        self.gets: list[str] = []
        self.puts: list[str] = []
        self.fail = fail

    def get(self, full_key: str) -> bytes:
        self.gets.append(full_key)
        if self.fail:
            raise self.fail
        if full_key not in self.objects:
            raise storage.StorageError("not found")
        return self.objects[full_key]

    def put(self, full_key: str, data: bytes, content_type: str) -> None:
        self.puts.append(full_key)
        if self.fail:
            raise self.fail
        assert content_type == "application/json"
        self.objects[full_key] = data

    def exists(self, full_key: str) -> bool:          # (never used: a lookup is one GET)
        raise AssertionError("exists() called")


@pytest.fixture
def s3(monkeypatch):
    fake = FakeS3()
    monkeypatch.setattr(storage, "backend_kind", lambda: "s3")
    monkeypatch.setattr(storage, "_backend", lambda: fake)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    return fake


def _counting(calls: list):
    def call(parts, schema, *, provider):
        calls.append(provider.name)
        return _resp(GOOD)
    return call


def _no_call(parts, schema, *, provider):
    raise AssertionError(f"a model call to {provider.name}")


def _files(d) -> set[str]:
    return {p.relative_to(d).as_posix() for p in d.rglob("*.json")}


def test_a_miss_is_kept_in_the_folder_and_in_storage_under_the_same_name(tmp_path, s3):
    calls = []
    out = lb.label_page(_page(), 3, b"jpeg", sha=SHA, provider=PROVIDER, cache_dir=str(tmp_path / "disk"),
                        call=_counting(calls))
    assert calls and not out["meta"]["cached"]
    on_disk = _files(tmp_path / "disk")
    assert len(on_disk) == len(calls)
    assert set(s3.objects) == {f"v2-cache/{name}" for name in on_disk}            # every answer, in both layers
    assert len(s3.puts) == len(calls) and len(s3.gets) == len(calls)             # one GET per miss, then one PUT
    for name in on_disk:
        assert json.loads(s3.objects[f"v2-cache/{name}"]) == json.loads((tmp_path / "disk" / name).read_text())
        assert name.startswith(SHA[:16] + "/gmi-test-model/" + lb.PROMPT_VERSION + "/p001-")


def test_an_answer_in_storage_is_used_with_an_empty_folder_and_no_model_call(tmp_path, s3):
    first = lb.label_page(_page(), 3, b"jpeg", sha=SHA, provider=PROVIDER, cache_dir=str(tmp_path / "old"),
                          call=_counting([]))
    s3.gets.clear(), s3.puts.clear()
    # a redeploy: a new container, its cache folder empty
    again = lb.label_page(_page(), 3, b"jpeg", sha=SHA, provider=PROVIDER, cache_dir=str(tmp_path / "new"), call=_no_call)
    assert again["blocks"] == first["blocks"] and again["meta"]["cached"] and again["meta"]["provider"] == "gmi"
    assert s3.puts == [] and len(s3.gets) == len(s3.objects)                     # one GET per answer, nothing written back
    assert _files(tmp_path / "new") == _files(tmp_path / "old")                  # copied into the folder
    s3.gets.clear()
    lb.label_page(_page(), 3, b"jpeg", sha=SHA, provider=PROVIDER, cache_dir=str(tmp_path / "new"), call=_no_call)
    assert s3.gets == []                                                         # now the folder answers first


def test_an_answer_the_other_provider_gave_for_the_same_model_counts_in_storage_too(tmp_path, s3, monkeypatch):
    # GMI ran out of credit and Google's API (the same model) read the page; then a redeploy, and GMI is back.
    gmi = lb.Provider("gmi", "google/gemini-x", "secret-key", "https://example.invalid/v1", 2)
    monkeypatch.setenv("GEMINI_API_KEY", "k2")
    monkeypatch.setenv("V2_GEMINI_MODEL", "gemini-x")
    tried = []

    def call(parts, schema, *, provider):
        tried.append(provider.name)
        if provider.name == "gmi":
            raise lb.LabelError("HTTP 402: no credit")
        return _resp(GOOD)
    first = lb.label_page(_page(), 3, b"jpeg", sha=SHA, provider=gmi, cache_dir=str(tmp_path / "old"), call=call)
    assert first["meta"]["provider"] == "gemini" and all("/gemini-gemini-x/" in k for k in s3.objects)
    s3.gets.clear()
    again = lb.label_page(_page(), 3, b"jpeg", sha=SHA, provider=gmi, cache_dir=str(tmp_path / "new"), call=_no_call)
    assert again["blocks"] == first["blocks"] and again["meta"]["provider"] == "gemini"
    # (each request: GMI's key, then Google's: one GET per key, never a listing)
    assert len(s3.gets) == 2 * len(s3.objects) and len(set(s3.gets)) == len(s3.gets)


def test_a_storage_error_is_a_cache_miss_never_a_failure(tmp_path, s3, caplog, monkeypatch):
    monkeypatch.setitem(lb._STORE_LOG, "next", 0.0)                              # (logged at most once a minute)
    s3.fail = ConnectionError("the store is down")
    calls = []
    with caplog.at_level(logging.WARNING, logger="app.v2.label"):
        out = lb.label_page(_page(), 3, b"jpeg", sha=SHA, provider=PROVIDER, cache_dir=str(tmp_path),
                            call=_counting(calls))
    assert calls and out["blocks"] and not out["meta"]["cached"]
    assert len(_files(tmp_path)) == len(calls)                                   # the folder still keeps them
    assert "carrying on as a cache miss" in caplog.text and "ConnectionError" in caplog.text
    assert "secret-key" not in caplog.text
    # an unreadable object is a miss too
    s3.fail = None
    for k in list(s3.objects) or [f"v2-cache/{n}" for n in _files(tmp_path)]:
        s3.objects[k] = b"{not json"
    calls.clear()
    lb.label_page(_page(), 3, b"jpeg", sha=SHA, provider=PROVIDER, cache_dir=str(tmp_path / "new"), call=_counting(calls))
    assert calls


def test_a_store_that_cannot_be_opened_is_a_miss(tmp_path, monkeypatch):
    def broken():
        raise storage.StorageError("S3_BUCKET is required when STORAGE_BACKEND=s3")
    monkeypatch.setattr(storage, "backend_kind", lambda: "s3")
    monkeypatch.setattr(storage, "_backend", broken)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    calls = []
    out = lb.label_page(_page(), 3, b"jpeg", sha=SHA, provider=PROVIDER, cache_dir=str(tmp_path), call=_counting(calls))
    assert calls and out["blocks"] and len(_files(tmp_path)) == len(calls)


def test_with_local_storage_nothing_changes(tmp_path, monkeypatch):
    assert storage.backend_kind() == "local"                                     # (the tests' settings)
    touched = []
    monkeypatch.setattr(storage, "_backend", lambda: touched.append(1))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    calls = []
    first = lb.label_page(_page(), 3, b"jpeg", sha=SHA, provider=PROVIDER, cache_dir=str(tmp_path), call=_counting(calls))
    n = len(calls)
    again = lb.label_page(_page(), 3, b"jpeg", sha=SHA, provider=PROVIDER, cache_dir=str(tmp_path), call=_counting(calls))
    assert touched == [] and len(calls) == n and again["blocks"] == first["blocks"]
    assert len(_files(tmp_path)) == n
    assert lb._store() is None

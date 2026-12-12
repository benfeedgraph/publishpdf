"""v2 in the app: the build stages' v2 path (PIPELINE_V2).

    extract_v2(pdf_bytes, meta, progress) -> (schema, artifact)
    render_v2(schema, theme=..., images=...) -> (files, page_map)
    validate_v2(schema, pdf_bytes, artifact, files, threshold=...) -> (issues, summary)

extract: read the PDF into pieces (pieces.py), label every page with one model call each, in
parallel (label.py), assemble the labelled pages into the v2 report document (assemble.py) and
run the v2 checks on it (verify.py). The schema stored on the version is that document
(schema_version 2.0); the extraction artifact keeps the labelled pages (each with its pieces, as
run_label.py writes them), the verify report, the stage times and the model's use, plus the
per-page list today's checks read ("pages").

render: the v2 web edition (render/site_v2.py), with the PDF's own picture files. No AI layout.

validate: today's figure checks on the document's text-layer figures (verify.v1_view), the web
page check on every figure the page shows, and the v2 checks' findings as review items: a chart
value read off the picture (no text prints it) needs a second read; a page whose content sits
under another page's title, a page in no section, pieces missing from or doubled on the web page,
words out of their page's section and table cells that don't trace to their pieces block
publishing until a person decides them.
"""

from __future__ import annotations

import contextlib
from collections import Counter
import copy
import hashlib
import json
import logging
import os
import re
import threading
import time
from typing import Any, Callable

from app.v2 import label as lb
from app.v2.assemble import SCHEMA_VERSION, assemble, same_title

log = logging.getLogger(__name__)

PIPELINE = "v2"
FEATURE = "v2_read"          # its row in the AI usage ledger (ai_usage.FEATURES)


class V2Unavailable(Exception):
    """v2 can't read this PDF here (no model key, or the model answered for no page at all): the
    caller stops the build with a plain message (no other reader builds it)."""


class V2NoProvider(V2Unavailable):
    """No model key is set on this server for v2."""


class V2Scanned(V2Unavailable):
    """The PDF has no text layer at all (a scan): only PDFs with real text are built."""


def is_v2(schema: dict | None) -> bool:
    return str((schema or {}).get("schema_version") or "").split(".")[0] == SCHEMA_VERSION.split(".")[0]


# ------------------------------------------------------------------ settings


def provider_from_settings(cfg=None) -> lb.Provider | None:
    """The model provider the server's settings name (V2_PROVIDER, GMI_*, GEMINI_API_KEY with
    V2_GEMINI_MODEL, never GEMINI_MODEL); None when its key isn't set."""
    if cfg is None:
        from app.config import get_settings
        cfg = get_settings()
    name = (cfg.v2_provider or ("gmi" if cfg.gmi_api_key else "gemini")).lower()
    if name == "gmi":
        if not cfg.gmi_api_key:
            return None
        return lb.Provider("gmi", cfg.gmi_model or "google/" + lb.DEFAULT_MODEL, cfg.gmi_api_key,
                           (cfg.gmi_base_url or "https://api.gmi-serving.com/v1").rstrip("/"), lb.IN_FLIGHT["gmi"])
    if name == "gemini":
        if not cfg.gemini_api_key:
            return None
        return lb.Provider("gemini", cfg.gemini_model or lb.DEFAULT_MODEL, cfg.gemini_api_key, "", lb.IN_FLIGHT["gemini"])
    raise ValueError(f"V2_PROVIDER {name!r}: gmi or gemini")


def fallback_provider(primary: lb.Provider, cfg=None) -> lb.Provider | None:
    """The other provider, when its key is set: pages the first one couldn't read go to it."""
    if cfg is None:
        from app.config import get_settings
        cfg = get_settings()
    if primary.name == "gmi" and cfg.gemini_api_key:
        return lb.Provider("gemini", cfg.gemini_model or lb.DEFAULT_MODEL, cfg.gemini_api_key, "", lb.IN_FLIGHT["gemini"])
    if primary.name == "gemini" and cfg.gmi_api_key:
        return lb.Provider("gmi", cfg.gmi_model or "google/" + lb.DEFAULT_MODEL, cfg.gmi_api_key,
                           (cfg.gmi_base_url or "https://api.gmi-serving.com/v1").rstrip("/"), lb.IN_FLIGHT["gmi"])
    return None


def cache_dir_from_settings(cfg=None) -> str:
    """Where model answers are kept: V2_CACHE_DIR, else "v2-cache" beside the local storage root."""
    if cfg is None:
        from app.config import get_settings
        cfg = get_settings()
    if cfg.v2_cache_dir:
        return cfg.v2_cache_dir
    return os.path.join(os.path.dirname(os.path.abspath(cfg.storage_local_root)), "v2-cache")


def image_key(pdf_sha: str, name: str) -> str:
    """Storage key of one of the PDF's own picture files (kept once per PDF)."""
    return f"v2/images/{pdf_sha}/{name}"


# ------------------------------------------------------------------ extract

CALL_SECONDS = 360          # one call, its retries included, may take this long: then the next provider


def _fits(x: Any, schema: dict) -> bool:
    """`x` has the shape of a (Gemini-style) response schema, as far as the code reading it relies
    on: objects where objects go, lists where lists go, each property it gives of its type. (A
    property left out, or a word outside a vocabulary, is the labeller's to handle.)"""
    if "anyOf" in schema:                 # (a block: checked against the kind its "type" names)
        if not isinstance(x, dict):
            return False
        kind = next((s for s in schema["anyOf"]
                     if x.get("type") in (((s.get("properties") or {}).get("type") or {}).get("enum") or [])), None)
        return kind is None or _fits(x, kind)
    if x is None:
        return bool(schema.get("nullable")) or schema.get("type") in ("STRING", "INTEGER", "BOOLEAN")
    t = schema.get("type")
    if t == "OBJECT":
        return isinstance(x, dict) and all(_fits(x[k], s) for k, s in (schema.get("properties") or {}).items() if k in x)
    if t == "ARRAY":
        return isinstance(x, list) and all(_fits(v, schema.get("items") or {}) for v in x)
    if t == "STRING":
        return isinstance(x, (str, int, float)) and not isinstance(x, bool)
    if t == "INTEGER":
        return isinstance(x, (int, float)) and not isinstance(x, bool)
    if t == "BOOLEAN":
        return isinstance(x, bool)
    return True


DEAD_SECONDS = 600           # a provider that refused for good (no credit, no quota, no key) is not asked again for this long
_dead: dict[str, tuple[float, str]] = {}
_dead_lock = threading.Lock()


def _refused_for_good(code: int, body: str) -> bool:
    """An answer no retry can change: no credit or key (402, 401, 403), or a quota that is used up
    (429 saying so), as against a busy moment (429, 5xx) that clears in seconds."""
    if code in (401, 402, 403):
        return True
    low = body.lower()
    return code == 429 and ("insufficient" in low or "exceeded your current quota" in low or "billing" in low)


def provider_refused(provider: lb.Provider) -> str | None:
    """Why `provider` isn't asked now (it refused for good within DEAD_SECONDS), or None."""
    with _dead_lock:
        got = _dead.get(provider.name)
        if got and time.monotonic() - got[0] < DEAD_SECONDS:
            return got[1]
        _dead.pop(provider.name, None)
        return None


def _post_once(provider: lb.Provider, parts: list, schema: dict, thinking: bool) -> dict:
    """label._post, but an answer that refuses for good fails at once, with no retries, and marks
    the provider so every other call this build makes fails at once too (the page then goes to the
    fallback provider, or to a Step 1 item), instead of minutes of retries per page."""
    import io
    import urllib.error
    try:
        return lb._post(provider, parts, schema, thinking)
    except urllib.error.HTTPError as e:
        body = e.read()[:2000]
        text = body.decode(errors="replace")
        if provider.key:
            text = text.replace(provider.key, "[key]")
        if _refused_for_good(e.code, text):
            reason = f"{provider.name}: HTTP {e.code}: {text[:160]}"
            with _dead_lock:
                _dead[provider.name] = (time.monotonic(), reason)
            log.warning("v2: %s refused for good; not asked again for %ss", provider.name, DEAD_SECONDS)
            raise lb.LabelError(reason) from None
        raise urllib.error.HTTPError(e.url, e.code, e.msg, e.hdrs, io.BytesIO(body)) from None


def app_call(parts: list, schema: dict, *, provider: lb.Provider) -> dict:
    """One model call as the app makes it: label.call_model (each request within its time limit)
    with its retries within CALL_SECONDS, and an answer that isn't JSON of the asked shape is a
    failed call (never cached), so the page goes to the fallback provider or to review. A provider
    that refused for good (no credit, quota used up) isn't asked: the call fails at once."""
    why = provider_refused(provider)
    if why:
        raise lb.LabelError(why)
    t0 = time.monotonic()

    def sleep(s: float) -> None:
        if time.monotonic() - t0 + s > CALL_SECONDS:
            raise lb.LabelError(f"no answer within {CALL_SECONDS}s")
        if provider_refused(provider):
            raise lb.LabelError(provider_refused(provider) or "refused")
        time.sleep(s)
    resp = lb.call_model(parts, schema, provider=provider, sleep=sleep, post=_post_once)
    if not _fits(lb._answer(resp), schema):
        raise lb.LabelError("the answer doesn't have the asked shape")
    return resp


def _label_safely(pdf_bytes: bytes, pages: list[dict], n_pages: int, provider: lb.Provider, cache_dir: str | None,
                  call, on_page=None, all_pieces: list[dict] | None = None) -> list[dict]:
    """label.label, but an unexpected error on one page fails that page only (read again page by
    page; cached answers make that cheap). `all_pieces`: every page of the document (labelling
    compares a page's lines with the other pages')."""
    every = all_pieces or pages
    try:
        return lb.label(pdf_bytes, pages, n_pages=n_pages, provider=provider, cache_dir=cache_dir, call=call,
                        on_page=on_page, all_pieces=every)
    except Exception:  # noqa: BLE001
        log.exception("v2 labelling failed as a whole; labelling page by page")
    out = []
    for k, pg in enumerate(pages, 1):
        try:
            out += lb.label(pdf_bytes, [pg], n_pages=n_pages, provider=provider, cache_dir=cache_dir, call=call,
                            all_pieces=every)
        except Exception as e:  # noqa: BLE001
            out.append(lb._failed(pg, provider, f"{type(e).__name__}: {e}", 0.0))
        if on_page:
            on_page(k, len(pages))
    return out


class Meter:
    """Counts the model calls that really went out (a cached answer costs nothing and isn't
    counted), per provider: calls, failures, tokens, seconds spent waiting for answers."""

    def __init__(self, call=app_call) -> None:
        self._call = call
        self._lock = threading.Lock()
        self.by: dict[tuple[str, str], dict] = {}

    def _row(self, provider: lb.Provider) -> dict:
        return self.by.setdefault((provider.name, provider.model), {
            "provider": provider.name, "model": provider.model, "calls": 0, "errors": 0, "tokens_in": 0,
            "tokens_out": 0, "tokens_thinking": 0, "call_seconds": 0.0})

    def __call__(self, parts: list, schema: dict, *, provider: lb.Provider) -> dict:
        t = time.monotonic()
        try:
            resp = self._call(parts, schema, provider=provider)
        except Exception:
            with self._lock:
                r = self._row(provider)
                r["errors"] += 1
                r["call_seconds"] += time.monotonic() - t
            raise
        u = lb._usage(resp)
        with self._lock:
            r = self._row(provider)
            r["calls"] += 1
            r["tokens_in"] += u["in"]
            r["tokens_out"] += u["out"]
            r["tokens_thinking"] += u["thinking"]
            r["call_seconds"] += time.monotonic() - t
        return resp

    def rows(self) -> list[dict]:
        return [{**r, "call_seconds": round(r["call_seconds"], 2)} for r in self.by.values()]


def metadata(meta: dict, pdf_sha: str, page_count: int) -> dict:
    """The document's metadata from the report's own settings (as the current schema has them)."""
    from app.extraction.schema_builder import period_label
    fy = meta["fiscal_year"]
    return {"company": meta["company_name"], "report_type": meta["report_type"], "fiscal_year": fy,
            "period": meta["period"], "period_label": period_label(meta["period"], fy, meta.get("fiscal_year_label")),
            "fiscal_year_label": meta.get("fiscal_year_label") or f"FY{fy}",
            "period_start": meta.get("period_start"), "period_end": meta.get("period_end"),
            "currency": meta["currency"], "reporting_unit": meta["reporting_unit"],
            "source_pdf": {"sha256": pdf_sha, "filename": meta.get("filename"), "page_count": page_count},
            "version": meta.get("version", 1)}


def _for_assemble(page: dict) -> dict:
    """A page's pieces without the image bytes, each image naming its file as the bundle does (its
    own copies of the text pieces: attach_words gives them their words, the labeller never sees those)."""
    from app.v2.pieces import without_data
    shown = without_data(page)
    shown["text"] = [dict(t) for t in shown["text"]]
    for im in shown["images"]:
        im["file"] = f"images/{im['name']}" if im.get("name") else None
    return shown


def _stored_page(lp: dict, page: dict) -> dict:
    """A labelled page as run_label.py writes it (the label, the page's size and its pieces)."""
    return {**{k: v for k, v in lp.items() if k != "meta"}, "width": page["width"], "height": page["height"],
            "pieces": {k: [{kk: vv for kk, vv in p.items() if kk != "words"} for p in page[k]]
                       for k in ("text", "images", "drawings")},
            "meta": lp.get("meta", {})}


@contextlib.contextmanager
def words_once():
    """While one PDF is read or checked: each page's text-layer words (extraction.pdf.text_layer_words, the
    slowest part of reading a page) are worked out once and handed out as fresh copies, so reading
    the pieces and giving them their words' boxes (run_assemble.attach_words) don't both read them.
    The words are exactly what a fresh read gives. One PDF at a time in this process."""
    from app.extraction import pdf as px
    original = px.text_layer_words
    memo: dict[tuple, tuple] = {}

    def once(page, *, hidden: list | None = None, turned_numbers: bool = False):
        if hidden is not None:
            return original(page, hidden=hidden, turned_numbers=turned_numbers)
        key = (page.number, turned_numbers)
        if key not in memo:
            memo[key] = original(page, turned_numbers=turned_numbers)
        return copy.deepcopy(memo[key])
    px.text_layer_words = once
    try:
        yield
    finally:
        px.text_layer_words = original


def extract_v2(pdf_bytes: bytes, meta: dict, progress: Callable[[int, int], None] | None = None, *,
               provider: lb.Provider | None = None, fallback: lb.Provider | None = None, cache_dir: str | None = None,
               call=app_call, max_pages: int | None = None, put_image: Callable[[str, bytes], None] | None = None,
               on_usage: Callable[[dict], None] | None = None) -> tuple[dict, dict]:
    """(the v2 report document, the extraction artifact). `progress(done, total)` as each page's
    model call comes back; `put_image(name, data)` for each of the PDF's own picture files;
    `on_usage(usage)` for each provider used, once its work is done (also when something after it
    fails), with what really went out. Pages the provider couldn't read go to `fallback` (default:
    the other provider, when its key is set); a page neither read is flagged for review.
    Raises V2Unavailable when there is no provider (V2NoProvider), the PDF has no text layer at all
    (a scan: V2Scanned), no page could be read, or the pages can't be assembled."""
    from app.extraction.pdf import open_pdf
    from app.v2 import pieces as pc
    from app.v2.run_assemble import attach_words
    from app.v2.verify import verify

    provider = provider or provider_from_settings()
    if provider is None or not provider.key:
        raise V2NoProvider("no model key is set for v2")
    sha = hashlib.sha256(pdf_bytes).hexdigest()
    doc = open_pdf(pdf_bytes)
    try:
        page_count = doc.page_count
    finally:
        doc.close()
    if max_pages and page_count > max_pages:
        from app.extraction.pdf import PdfError
        raise PdfError(f"This PDF has {page_count} pages; the limit is {max_pages}.")

    timing: dict[str, float] = {}
    t0 = time.monotonic()
    with words_once():
        pages = pc.pieces(pdf_bytes)
        shown = [_for_assemble(pg) for pg in pages]
        try:
            worded, n_text = attach_words(pdf_bytes, shown)
        except Exception as e:  # noqa: BLE001 - said as a plain V2Unavailable, the log has why
            log.exception("v2: word boxes failed")
            raise V2Unavailable(f"the pages' word boxes couldn't be read ({type(e).__name__}: {str(e)[:150]})") from e
    no_text = [pg["page"] for pg in pages if not pg["text"]]
    if pages and len(no_text) == len(pages):
        raise V2Scanned("the PDF has no text layer (a scanned PDF)")
    images = {im["name"]: im["data"] for pg in pages for im in pg["images"] if im.get("name") and im.get("data")}
    if put_image:
        for name, data in sorted(images.items()):
            put_image(name, data)
    timing["read_seconds"] = round(time.monotonic() - t0, 2)

    def run(p: lb.Provider, todo: list[dict], on_page=None) -> tuple[list[dict], dict]:
        meter = Meter(call)
        t = time.monotonic()
        usage: dict[str, Any] = {"provider": p.name, "model": p.model}
        try:
            return _label_safely(pdf_bytes, todo, len(pages), p, cache_dir, meter, on_page, all_pieces=pages), usage
        finally:
            wall = round(time.monotonic() - t, 2)
            rows = meter.rows()
            usage.update({k: sum(r[k] for r in rows) for k in ("calls", "errors", "tokens_in", "tokens_out",
                                                                 "tokens_thinking")},
                         seconds=wall, by_provider=rows)
            if on_usage:
                # one ledger row per provider that answered (label.py may hand a page to the fallback)
                for r in rows:
                    on_usage({**r, "seconds": wall if (r["provider"], r["model"]) == (p.name, p.model)
                              else r["call_seconds"]})

    def failed_of(lps: list[dict]) -> list[int]:
        return [lp["page"] for lp in lps if (lp.get("meta") or {}).get("error")]

    t1 = time.monotonic()
    labelled, usage = run(provider, pages, progress)
    usage_fallback = None
    failed = failed_of(labelled)
    if failed:
        fallback = fallback or fallback_provider(provider)
        if fallback is not None and fallback.key:
            log.warning("v2: %s couldn't read pages %s; asking %s", provider.name, failed, fallback.name)
            again, usage_fallback = run(fallback, [pages[n - 1] for n in failed])
            got = {lp["page"]: lp for lp in again if not (lp.get("meta") or {}).get("error")}
            labelled = [got.get(lp["page"], lp) for lp in labelled]
            failed = failed_of(labelled)
    timing["label_seconds"] = round(time.monotonic() - t1, 2)
    if labelled and len(failed) == len(labelled):
        err = (labelled[0].get("meta") or {}).get("error") or "no answer"
        raise V2Unavailable(f"the model read none of the {len(labelled)} pages: {err[:200]}")

    t2 = time.monotonic()
    labels = [{k: v for k, v in lp.items() if k != "meta"} for lp in labelled]
    try:
        schema = assemble(shown, labels, metadata(meta, sha, page_count))
    except Exception as e:  # noqa: BLE001 - said as a plain V2Unavailable, the log has why
        log.exception("v2: assembling failed")
        raise V2Unavailable(f"the labelled pages couldn't be assembled ({type(e).__name__}: {str(e)[:150]})") from e
    # the report named and addressed by what the PDF prints, not by guesses (docmeta)
    try:
        from app.v2 import docmeta
        schema["metadata"].update(docmeta.decide(schema, pdf_bytes, labels, shown))
    except Exception:  # noqa: BLE001 - the report is then named as entered for it
        log.exception("v2: the document's own title and period couldn't be read")
    timing["assemble_seconds"] = round(time.monotonic() - t2, 2)
    t3 = time.monotonic()
    # (today's figure checks run in the validate stage, on the stored document)
    try:
        report = verify(schema, shown, labels, pdf_bytes=pdf_bytes, figure_checks=False)
    except Exception as e:  # noqa: BLE001 - the checks of validate still run; this one says it couldn't
        log.exception("v2: verify failed")
        report = {"error": f"{type(e).__name__}: {str(e)[:200]}", "checks": [], "per_page": []}
    timing["verify_seconds"] = round(time.monotonic() - t3, 2)
    report["word_boxes"] = {"exact": worded, "text_pieces": n_text}

    by_page = {pg["page"]: pg for pg in shown}
    artifact = {
        "pipeline_version": PIPELINE, "source_sha256": sha,
        # what today's checks read for each page (validation.py): its method and where its pictures are
        "pages": [{"page": pg["page"], "method": "text_layer", "width": pg["width"], "height": pg["height"],
                   "words": [], "image_regions": [im["bbox"] for im in pg["images"]], "hidden_numbers": 0,
                   "chart_regions": []} for pg in shown],
        "v2": {"labelled": [_stored_page(lp, by_page[lp["page"]]) for lp in labelled],
               "verify": report, "timing": timing, "usage": usage, "usage_fallback": usage_fallback,
               "failed_pages": failed, "no_text_pages": no_text, "images": sorted(images)},
    }
    return schema, artifact


# ------------------------------------------------------------------ render


def picture_keys(schema: dict) -> list[str]:
    """The keys of the PDF's own picture files the web edition shows ("images/x6.png")."""
    from app.render import site_v2
    return [k for k, _ in site_v2.picture_files(site_v2.normalise(schema))]


def page_map(schema: dict) -> list[dict]:
    """Where each PDF page is on the web page (the shape of render.site.page_map): its section,
    whether a section with its own title opens on it, else the heading its content sits under."""
    from app.render import site_v2
    info = {p["page"]: p for p in schema.get("pages") or []}
    count = (schema.get("metadata", {}).get("source_pdf") or {}).get("page_count") or len(info)
    front = site_v2.front_section(site_v2.normalise(schema))
    opening: dict[int, dict] = {}
    holder: dict[int, dict] = {}
    shown_pages: set[int] = set()
    for s in schema.get("sections") or []:
        pages = s.get("pages") or []
        if pages and s.get("heading_ids") and all(_page_of_id(i) == pages[0] for i in s["heading_ids"]):
            opening.setdefault(pages[0], s)
        for n in pages:
            holder.setdefault(n, s)
        if s.get("heading_ids"):
            shown_pages.update(_page_of_id(i) for i in s["heading_ids"])
        for b in s.get("blocks") or []:
            if b.get("type") != "page_marker" and (b.get("ids") or b.get("runs")):
                shown_pages.add((b.get("source") or {}).get("page"))
    out = []
    for n in range(1, count + 1):
        sec = opening.get(n) or holder.get(n)
        head = sec
        if sec is not None and sec is not opening.get(n) and not sec.get("heading_ids"):
            head = None
        if front is not None and sec is not None and sec.get("id") == front["id"]:
            shown = "cover"
        else:
            shown = "text" if n in shown_pages else "none"
        hp = (head or {}).get("pages") or [None]
        out.append({"page": n, "title": (info.get(n) or {}).get("title"), "shown": shown,
                    "own_section": n in opening and shown not in ("none",),
                    "section": (sec or {}).get("id"), "heading": (head or {}).get("heading_text") or None,
                    "heading_page": hp[0], "hidden_heading": False, "chapter": None})
    return out


def _page_of_id(pid: str) -> int | None:
    m = re.match(r"^p(\d+)-", str(pid))
    return int(m.group(1)) if m else None


def render_v2(schema: dict, *, theme: dict, disclaimer: str | None, logo_src: str | None,
              images: dict[str, bytes] | None = None, pdf_bytes: bytes | None = None,
              pieces: list[dict] | None = None, locked: dict | None = None,
              exports: bool = True) -> tuple[dict[str, bytes], list[dict]]:
    """(the v2 web edition's files, where each PDF page is on it). With the PDF and the pages'
    pieces (the labelled pages the extract stage kept), charts and diagrams are shown as the PDF
    prints them. `locked`: a free-trial build's locked pages (app.trial.locked_pages), shown blurred
    at the end."""
    from app.render import site
    files = site.render_report_v2(schema, theme=theme, disclaimer=disclaimer, logo_src=logo_src, images=images,
                                  pdf_bytes=pdf_bytes, pieces=pieces, locked=locked, exports=exports)
    return files, page_map(schema)


def stored_pieces(artifact: dict | None) -> list[dict] | None:
    """The labelled pages (each with its pieces) an extract stage kept in its artifact."""
    return ((artifact or {}).get("v2") or {}).get("labelled") or None


# ------------------------------------------------------------------ validate


def _sections_of(schema: dict) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for s in schema.get("sections") or []:
        for n in s.get("pages") or []:
            out.setdefault(n, []).append(s)
    return out


# a page number as printed: digits or a roman numeral, with marks around it ("| 4 |", "- iii -", "Page 12")
_PAGE_NO = re.compile(r"[\W_]*(?:page\s*)?(?:\d{1,4}|(?=[mdclxvi])m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3}))"
                      r"(?:\s*(?:of|/)\s*\d{1,4})?[\W_]*", re.I)


def _norm(x: Any) -> str:
    return re.sub(r"\s+", " ", str(x or "")).strip().lower()


def second_reads(schema: dict, artifact: dict | None) -> dict[str, Any]:
    """For each chart value read off a picture, how its second, independent reading went (label.py
    apply_second): "confirmed" (the same value), or ("review", the second value or None). Found by
    the point's page, label, series and value in the labelled pages the extract stage kept; a value
    not found there has no entry (it stays a note)."""
    by_key: dict[tuple, list] = {}
    by_value: dict[tuple, list] = {}
    for lp in ((artifact or {}).get("v2") or {}).get("labelled") or []:
        for b in lp.get("blocks") or []:
            if b.get("type") != "chart":
                continue
            for p in b.get("points") or []:
                if p.get("value_id"):
                    continue
                if p.get("confirmed_by_second_read"):
                    state: Any = "confirmed"
                elif p.get("review") or "second_read" in p:
                    state = ("review", p.get("second_read"))
                else:
                    continue
                n, v = lp.get("page"), _norm(p.get("value"))
                by_key.setdefault((n, _norm(p.get("label")), _norm(p.get("series")), v), []).append(state)
                by_value.setdefault((n, v), []).append(state)
    out: dict[str, Any] = {}
    if not by_key:
        return out
    figures = schema.get("figures") or {}
    for sec in schema.get("sections") or []:
        for b in sec.get("blocks") or []:
            if b.get("type") != "chart":
                continue
            cats, sers = b.get("categories") or [], b.get("series") or []
            n = (b.get("source") or {}).get("page")
            for pt in b.get("points") or []:
                fid = pt.get("figure")
                if not fid or fid in out or pt.get("source") == "text_layer" or fid not in figures:
                    continue
                ci, si = pt.get("category"), pt.get("series")
                cat = cats[ci].get("name") if isinstance(ci, int) and ci < len(cats) else ""
                ser = sers[si].get("name") if isinstance(si, int) and si < len(sers) else ""
                v = _norm(pt.get("value") or figures[fid].get("raw"))
                hits = by_key.get((n, _norm(cat), _norm(ser), v)) or by_value.get((n, v))
                if hits:
                    out[fid] = hits.pop(0)
    return out


_INTERNAL_ID = re.compile(r"\b(?:s\d+b\d+\w*|p\d+-(?:t|i|d|img)\d+|p\d+f\d+)\b")


def _no_ids(text: str) -> str:
    """A message without the document's internal ids (blocks s6b27, pieces p6-t13, figures p6f3)."""
    out = _INTERNAL_ID.sub("", text)
    out = re.sub(r"\(\s*[,;]?\s*\)", "", out)
    return re.sub(r"\s{2,}", " ", re.sub(r"\s+([,.;:)])", r"\1", out)).strip()


def layout_notes(artifact: dict | None) -> list[str]:
    """Where a figure's text lies against its area, titles re-paired, crops larger than their pieces:
    details for the audit log, not for Step 1."""
    rep = ((artifact or {}).get("v2") or {}).get("verify") or {}
    return [w for c in rep.get("checks") or [] if c.get("key") == "figure_text"
            for w in c.get("warnings") or [] if "shown as its pieces, not cut" not in w]


def table_basis(schema: dict) -> dict[str, str]:
    """Each table's basis, by the document's own words: its caption, else the heading of its
    section (two tables under different titles, standalone and consolidated, or another period,
    state different things)."""
    from app.v2.verify import runs_text
    figures = schema.get("figures") or {}

    def text(x) -> str:
        if isinstance(x, dict):
            return runs_text(x.get("runs") or [], figures)
        if isinstance(x, list):
            return runs_text(x, figures)
        return str(x or "")
    out = {}
    for s in schema.get("sections") or []:
        for b in s.get("blocks") or []:
            if b.get("type") != "table":
                continue
            cap = text(b.get("caption")) or next((text(g.get("caption")) for g in b.get("page_groups") or []
                                                  if g.get("caption")), "")
            out[b["id"]] = " ".join((cap or s.get("heading_text") or "").casefold().split())
    return out


def same_basis_cross_tables(schema: dict, view: dict) -> list:
    """Today's cross-table check, comparing only tables of one basis (table_basis)."""
    from app import validation
    basis = table_basis(schema)
    groups: dict[str, set[str]] = {}
    for tid, b in basis.items():
        groups.setdefault(b, set()).add(tid)
    out = []
    for tids in groups.values():
        if len(tids) < 2:
            continue
        sub = {**view, "figures": {k: f for k, f in view["figures"].items() if f.get("table_id") in tids},
               "sections": [{**sec, "blocks": [b for b in sec["blocks"] if b.get("type") != "table" or b["id"] in tids]}
                            for sec in view["sections"]]}
        out += validation.check_cross_tables(sub)
    return out


def review_items(schema: dict, artifact: dict | None) -> list:
    """The v2 checks' findings as Step 1 items (validation.Issue)."""
    from app.validation import Issue
    issues: list = []
    figures = schema.get("figures") or {}
    info = {p["page"]: p for p in schema.get("pages") or []}
    held = _sections_of(schema)

    # A chart value no text of the PDF prints was read off the picture. Read twice, independently
    # (label.py's second read): the same value both times is checked; a different one, or none, is
    # a note for a person to read it against the PDF, with both readings.
    reads = second_reads(schema, artifact)
    seen: set[str] = set()
    for s in schema.get("sections") or []:
        for b in s.get("blocks") or []:
            if b.get("type") != "chart":
                continue
            for pt in b.get("points") or []:
                fid = pt.get("figure")
                f = figures.get(fid or "")
                if not f or fid in seen or pt.get("source") == "text_layer" or f.get("method") != "picture":
                    continue
                if f.get("status", "active") != "active":
                    continue
                seen.add(fid)
                state = reads.get(fid)
                if state == "confirmed":
                    continue
                where = " / ".join(x for x in (f.get("row_label"), f.get("col_label")) if x)
                second = (f"; a second reading gave “{state[1]}”" if state[1] else "; a second reading found no value") \
                    if isinstance(state, tuple) else ""
                issues.append(Issue("low_confidence", "warning",
                                    "Chart value read from the chart's picture (no text in the PDF prints it)"
                                    f"{second}: read it against the PDF{f' ({where})' if where else ''}.",
                                    fid, f["source"]["page"], f.get("section_id") or s.get("id"),
                                    f["source"].get("bbox"), expected=state[1] if isinstance(state, tuple) else None,
                                    actual=f.get("raw")))

    # A page with a title of its own whose content sits under another page's title: from the
    # sections (a page joined to a section whose heading isn't its title) and from verify's
    # own-title check (a block of the page under another page's title); one item per page.
    under: dict[int, dict] = {}
    for n, secs in sorted(held.items()):
        p = info.get(n) or {}
        title = (p.get("title") or "").strip()
        if not title or not p.get("title_ids"):
            continue
        if any((s.get("pages") or [None])[0] == n and set(s.get("heading_ids") or []) & set(p["title_ids"]) for s in secs):
            continue
        for s in secs:
            if (s.get("pages") or [None])[0] == n or same_title(title, s.get("heading_text") or ""):
                continue
            under.setdefault(n, s)
    rep = ((artifact or {}).get("v2") or {}).get("verify") or {}
    texts = {p["id"]: p.get("text") or "" for lp in ((artifact or {}).get("v2") or {}).get("labelled") or []
             for p in (lp.get("pieces") or {}).get("text") or []}
    for row in rep.get("per_page") or []:
        for x in row.get("problems") or []:
            m = re.match(r"^content under page (\d+)'s title$", x)
            if m and row["page"] not in under:
                tp = int(m.group(1))
                s = next((s for s in held.get(row["page"], []) if (s.get("pages") or [None])[0] == tp),
                         next(iter(held.get(tp, [])), None))
                if s is not None:
                    under[row["page"]] = s
    for n, s in sorted(under.items()):
        title = ((info.get(n) or {}).get("title") or "").strip()
        first = (s.get("pages") or [None])[0]
        named = f" (“{title}”)" if title else ""
        issues.append(Issue("completeness", "blocking",
                            f"Page {n}'s content{named} is under “{s.get('heading_text') or ''}” from page {first} "
                            "on the web page, not under its own title. Compare it with the PDF.", None, n, s.get("id")))

    for row in rep.get("per_page") or []:
        n = row["page"]
        sid = (row.get("section_ids") or [None])[0]
        if not row.get("section_ids"):
            issues.append(Issue("completeness", "blocking",
                                f"Page {n} of the PDF is in no section of the web page.", None, n, None))
        ids = row.get("ids") or {}
        if ids.get("missing") or ids.get("doubled"):
            parts = [f"{ids['missing']} of its pieces aren't on the web page" if ids.get("missing") else "",
                     f"{ids['doubled']} are shown twice" if ids.get("doubled") else ""]
            issues.append(Issue("completeness", "blocking",
                                f"Page {n}: {'; '.join(x for x in parts if x)}. Compare it with the PDF.", None, n, sid))
        words = [x for x in row.get("problems") or [] if x.endswith("word problem(s)")]
        if words:
            k = words[0].split(" ", 1)[0]
            issues.append(Issue("completeness", "blocking",
                                f"Page {n}: {k} of its words or lines aren't in its own section, in order, as printed. "
                                "Compare it with the PDF.", None, n, sid))
        # (a page number, arabic or roman, is hidden for a reason: not an item)
        hidden = [x for x in row.get("problems") or [] if x.startswith("text hidden: ")
                  and not _PAGE_NO.fullmatch(texts.get(x[len("text hidden: "):].strip(), "").strip())]
        if hidden:
            issues.append(Issue("completeness", "blocking",
                                f"Page {n}: {len(hidden)} line(s) of its text aren't on the web page (treated as a running "
                                "header, page number or decoration). Compare it with the PDF.", None, n, sid))
        unread = [x for x in row.get("problems") or [] if "whose labels couldn't be read" in x]
        if unread:
            issues.append(Issue("completeness", "warning",
                                f"Page {n}: {unread[0]}. Compare it with the PDF.", None, n, sid))
        if "page has no usable labels: its text kept unlabelled, for review" in (row.get("problems") or []) and \
                n not in (((artifact or {}).get("v2") or {}).get("failed_pages") or []):
            issues.append(Issue("completeness", "blocking",
                                f"Page {n}: the AI's reading of it couldn't be used; its text is on the web page without "
                                "its structure. Compare it with the PDF.", None, n, sid))
        moved = [x for x in row.get("problems") or [] if " attached to a figure of page " in x]
        if moved:
            issues.append(Issue("completeness", "blocking",
                                f"Page {n}: {len(moved)} line(s) of its text are shown with a chart, table or diagram of "
                                "another page. Compare it with the PDF.", None, n, sid))
        if row.get("title_ok") is False:
            issues.append(Issue("completeness", "warning",
                                f"Page {n}'s title as the AI read it isn't the PDF's text; the web page shows the "
                                "PDF's own words. Check the page's heading.", None, n, sid))
    # notes for a look, in plain words, one per page: a chart, table or diagram shown in parts
    # instead of as one picture; a title printed at the same place on several pages in a row. (Where
    # a figure's text lies against its area is kept for the audit log: layout_notes.)
    parts: dict[int, Counter] = {}
    for c in rep.get("checks") or []:
        for w in c.get("warnings") or []:
            if c.get("key") == "figure_text" and "shown as its pieces, not cut" in w:
                m = re.match(r"^(\w+) \S+ \(page (\d+)\)", w)
                if m:
                    parts.setdefault(int(m.group(2)), Counter())[m.group(1)] += 1
            elif c.get("key") == "pages":
                m = re.match(r"^pages (\d+)-(\d+): the same title “(.*?)” at the same place on (\d+) pages", w)
                if m:
                    issues.append(Issue("completeness", "warning",
                                        f"Pages {m.group(1)}–{m.group(2)}: the same title “{m.group(3)}” is printed at "
                                        f"the same place on {m.group(4)} pages in a row. Check that each page's heading "
                                        "is right.", None, int(m.group(1)), None))
    for n, kinds in sorted(parts.items()):
        k = sum(kinds.values())
        what = f"a {next(iter(kinds))}" if k == 1 else f"{k} {next(iter(kinds))}s" if len(kinds) == 1 else f"{k} figures"
        issues.append(Issue("completeness", "warning",
                            f"Page {n}: {what} {'is' if k == 1 else 'are'} shown in parts instead of as one picture. "
                            "Check it against the PDF.", None, n, None))
    for t in rep.get("per_table") or []:
        if t.get("untraced"):
            pg = (t.get("pages") or [None])[0]
            issues.append(Issue("traceability", "blocking",
                                f"Table on page{'s' if len(t.get('pages') or []) > 1 else ''} "
                                f"{', '.join(map(str, t.get('pages') or []))}: {len(t['untraced'])} of its "
                                f"{t.get('cells', 0)} cells don't trace back to the PDF's text.", None, pg, None))
    for c in rep.get("per_chart") or []:
        wrong = [m for m in c.get("mismatches") or [] if "; traced to" not in m and "; shown as read" not in m]
        if wrong:
            example = _no_ids(wrong[0].split(": ", 1)[-1])
            issues.append(Issue("traceability", "blocking",
                                f"Chart on page {c['page']}: {len(wrong)} value(s) differ from the PDF's text "
                                f"(e.g. {example[:140]}).", None, c["page"], None))
    for n in ((artifact or {}).get("v2") or {}).get("no_text_pages") or []:
        issues.append(Issue("completeness", "warning",
                            f"Page {n} has no text in the PDF (a scanned page or a picture): its words can't be read "
                            "as text, so the web page shows its pictures only. Compare it with the PDF.", None, n, None))
    for n in ((artifact or {}).get("v2") or {}).get("failed_pages") or []:
        issues.append(Issue("completeness", "blocking",
                            f"The AI couldn't read page {n}; its text is on the web page without its structure. "
                            "Compare it with the PDF.", None, n, None))
    for i in issues:
        i.message = _no_ids(i.message)
    return issues


def picture_fids(schema: dict) -> list[str]:
    return sorted(k for k, f in (schema.get("figures") or {}).items()
                  if f.get("method") == "picture" and f.get("status", "active") == "active")


# The web page check on the v2 edition, in two groups:
#  - what people read (the page's text, every data-fig element): today's check unchanged, so every
#    number there is a figure's element, character for character;
#  - the machine-readable copies the renderer generates from the figures and the pages' words (the
#    page's <title> and description, a chart's SVG <desc>, its marks' <title>, aria-label, alt and
#    title text, the JSON-LD, report.md): each number in them must be a
#    figure's printed text (or a report label), since they repeat the figures in other words.
_DESC = re.compile(r"(<desc\b[^>]*>)(.*?)(</desc>)", re.S)
_SVG = re.compile(r"<svg\b.*?</svg>", re.S)
_SVG_TITLE = re.compile(r"(<title\b[^>]*>)(.*?)(</title>)", re.S)
_ATTR = re.compile(r'(\s(?:aria-label|alt|title)=")([^"]*)(")')
# the page's own title and description, written from its headings and words: copies too
_HEAD_TITLE = re.compile(r"(<head\b.*?<title\b[^>]*>)(.*?)(</title>)", re.S)
_META = re.compile(r'(<meta\s+(?:name="description"|property="og:(?:title|description)")\s+content=")([^"]*)(")')
_JSONLD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)
_NUMBERISH = re.compile(r"[^\s\"'{}\[\]=<>|]*\d[^\s\"'{}\[\]=<>|]*")    # ("3,288," is one token)
_EDGE = ",.;:()[]{}\"'*_`“”‘’"


def _known_numbers(schema: dict) -> tuple[set[str], list[str]]:
    """Every figure's printed text (and its words), the report labels and headings with digits, the
    page a section with no printed title is named by; and the printed texts longest first (to find
    one inside a longer token)."""
    from app.extraction.numbers import has_digit
    raws = {str(f.get("raw") or "") for f in (schema.get("figures") or {}).values()}
    known = {r for r in raws if r} | {p for r in raws for p in r.split()}
    for v in (schema.get("metadata") or {}).values():
        if isinstance(v, (str, int)):
            known |= {t.strip(_EDGE) for t in str(v).split()}
    for s in schema.get("sections") or []:
        known |= {t.strip(_EDGE) for t in (s.get("heading_text") or "").split()}
        first = (s.get("source") or {}).get("page") or (s.get("pages") or [None])[0]
        if not (s.get("heading_text") or "").strip() and first:
            known.add(str(first))           # (a section with no printed title is named by its page: "Page 27")
    return {k for k in known if has_digit(k)}, sorted((r for r in raws if has_digit(r)), key=len, reverse=True)


def _from_figures(text: str, known: set[str], longest: list[str]) -> list[str]:
    """The number-bearing tokens of `text` that aren't a figure's printed text or a report label."""
    from app.extraction.numbers import has_digit
    bad = []
    for tok in _NUMBERISH.findall(text):
        core = tok.strip(_EDGE)
        if not has_digit(core) or core in known or tok in known:
            continue
        rest = core
        for r in longest:
            if r in rest:
                rest = rest.replace(r, " ")
        # a figure set against a word, as a heading copies it ("Flow1": a note mark): the digits are a figure
        if has_digit(rest) and all(d in known for d in re.findall(r"\d+(?:[.,]\d+)*", rest)) \
                and re.fullmatch(r"(?:[^\W\d_]+|\d+(?:[.,]\d+)*|[^\w\s])+", rest.strip()):
            rest = re.sub(r"\d", "", rest)
        if has_digit(rest):
            bad.append(tok)
    return bad


_LINK_KEYS = ("@context", "@type", "url", "@id", "contentUrl", "sameAs", "encodingFormat", "isBasedOn")


def _jsonld_texts(v: Any) -> list[str]:
    """The values structured data states (as validation._check_jsonld reads it: links and types aside)."""
    if isinstance(v, dict):
        return [t for k, x in v.items() if k not in _LINK_KEYS for t in _jsonld_texts(x)]
    if isinstance(v, list):
        return [t for x in v for t in _jsonld_texts(x)]
    if isinstance(v, bool) or v is None:
        return []
    from app.render.site import ORIGIN_PLACEHOLDER
    s = str(v)
    return [] if re.match(r"^(https?:)?//|^/", s) or s.startswith(ORIGIN_PLACEHOLDER) else [s]


def web_page_check(shown: dict, files: dict[str, bytes]) -> tuple[list, list]:
    """(what people read: today's web page check, the machine-readable copies: numbers that are
    figures' printed texts) on the v2 web edition."""
    from app import validation
    from app.validation import Issue
    known, longest = _known_numbers(shown)
    machine: list = []
    readable: dict[str, bytes] = {}
    for name, data in sorted(files.items()):
        if name.endswith(".md"):
            # (a page's anchor, <a id="p3"></a>, is where a link to that PDF page lands, not a number)
            md = re.sub(r'<a id="p\d+"></a>', "", data.decode("utf-8"))
            for i in validation.check_markdown(shown, md):
                for tok in _from_figures(i.actual or "", known, longest):
                    machine.append(Issue("rendered_page", "blocking",
                                         f"{name}: a number in a data copy isn't any figure's printed text.", actual=tok))
            continue
        if not name.endswith(".html"):
            continue
        html = data.decode("utf-8")
        copies: list[str] = []

        def keep(m: re.Match) -> str:
            import html as _html
            copies.append(_html.unescape(m.group(2)))     # (as a reader gets it: "&#39;" is an apostrophe)
            return m.group(1) + m.group(3)

        html = _HEAD_TITLE.sub(keep, html, count=1)
        html = _META.sub(keep, html)
        html = _DESC.sub(keep, html)
        html = _SVG.sub(lambda m: _SVG_TITLE.sub(keep, m.group(0)), html)
        html = _ATTR.sub(keep, html)
        for block in _JSONLD.findall(html):
            try:
                copies.extend(_jsonld_texts(json.loads(block)))
            except ValueError:
                machine.append(Issue("rendered_page", "blocking", f"{name}: structured data is not valid JSON."))
        html = _JSONLD.sub("", html)
        for text in copies:
            for tok in _from_figures(text, known, longest):
                machine.append(Issue("rendered_page", "blocking",
                                     f"{name}: a number in a machine-readable copy (chart description, alt text, "
                                     "structured data) isn't any figure's printed text.", actual=tok))
        readable[name] = html.encode("utf-8")
    visible = validation.check_bundle(shown, readable)
    return visible, machine


# ------------------------------------------------------------------ nothing lost, nothing doubled


_SKIP = {"runs", "marker", "model_runs", "heading", "repeats", "page_start", "breaks"}
# (and table header rows: <thead> and the rows a later page's part repeats them on, like the
# document's header rows, which this check leaves out; text only screen readers get)
_LEFT_OUT_CLASSES = ("chart-data", "v2-data", "doc-note", "web-actions", "web-eyebrow", "web-hero-kind",
                     "v2-rep-head", "sr-only", "cap-sr")


BLOCK_MARK = "\x00"          # where a block of a web page starts or ends, for counting an element's words within one


def _words(text: str) -> list[str]:
    import unicodedata
    return re.sub(r"[^\w]+", " ", unicodedata.normalize("NFKC", text).casefold().replace("_", " ")).split()


def _text_elements(x: Any):
    """Every element of a block that shows the PDF's own text pieces ({"runs", "ids"} with ids), in
    order; a page marker's repeated running lines aside (shown quietly, as site chrome)."""
    if isinstance(x, dict):
        if isinstance(x.get("runs"), list) and x.get("ids"):
            yield x
        for k, v in x.items():
            if k not in _SKIP:
                yield from _text_elements(v)
    elif isinstance(x, list):
        for v in x:
            yield from _text_elements(v)


def document_words(schema: dict) -> list[tuple[int, str, list[str], str, list[float] | None]]:
    """(page, the element's text, its words, its section's id, where it is on its PDF page) for
    every heading and element of the document that shows the PDF's own text pieces, in document
    order (table header rows aside: the web page repeats them over each page's rows, by design).
    The place is the element's own box, else its block's (when on the same page), else None."""
    from app.v2.verify import runs_text
    figures = schema.get("figures") or {}

    def box(x: dict, page: int) -> list[float] | None:
        src = x.get("source") if isinstance(x.get("source"), dict) else None
        b = (src or {}).get("bbox")
        if (src or {}).get("page") not in (None, page) or not isinstance(b, list) or len(b) != 4:
            return None
        return b if b[2] > b[0] and b[3] > b[1] else None

    out = []
    for s in schema.get("sections") or []:
        if s.get("heading_ids") and s.get("heading"):
            t = runs_text(s["heading"], figures)
            pg = _page_of_id(s["heading_ids"][0]) or 0
            out.append((pg, t, _words(t), s.get("id"), box(s, pg)))
        for b in s.get("blocks") or []:
            if b.get("type") in ("page_marker", "header_footer", "decoration"):
                continue
            src = {k: v for k, v in b.items() if k != "header_rows"}
            if b.get("type") == "table":
                src["page_groups"] = [{k: v for k, v in g.items() if k != "header_rows"} for g in b.get("page_groups") or []]
            for el in _text_elements(src):
                t = runs_text(el["runs"], figures)
                pg = _page_of_id(el["ids"][0]) or (b.get("source") or {}).get("page") or 0
                out.append((pg, t, _words(t), s.get("id"), box(el, pg) or box(b, pg)))
    return out


def section_files(schema: dict, files: dict[str, bytes]) -> dict[str, str]:
    """Which built web page holds each section (as the v2 renderer lays a report out)."""
    from app.render import site, site_v2
    doc = site_v2.normalise(schema)
    base = site.report_base_path(doc["metadata"]).lstrip("/")
    front = site_v2.front_section(doc)
    chs = site_v2.chapters(doc, front["id"] if front else None)
    out = {s["id"]: base + "index.html" for s in doc["sections"]}
    for c in chs or []:
        for sid in c["section_ids"]:
            out[sid] = base + c["slug"] + "/index.html"
    return {sid: f for sid, f in out.items() if f in files}


def site_text(files: dict[str, bytes], blocks: bool = False) -> str:
    """The report's content as a reader (or a crawler) gets it from every web page: the article's
    visible text and the cut figures' text layers, without the site's chrome (navigation, page
    markers, notes), the charts' values tables, scripts, titles and descriptions. `blocks`: each
    block's text starts at BLOCK_MARK (a heading and the caption printed after it are two texts)."""
    gap = BLOCK_MARK if blocks else " "
    import html.parser

    class Scan(html.parser.HTMLParser):
        VOID = {"br", "img", "meta", "link", "hr", "input", "source", "col", "wbr", "area", "base", "image", "path",
                "use", "rect", "circle", "line", "polyline", "polygon", "ellipse", "stop"}

        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.stack: list[bool] = []      # each open element: is its content left out?
            self.inside = 0                  # depth inside <article>
            self.parts: list[str] = []

        INLINE = {"span", "a", "strong", "em", "b", "i", "u", "sup", "sub", "data", "tspan", "small", "abbr", "mark",
                  "code", "s", "q", "cite", "time", "bdi", "bdo", "wbr"}

        def handle_starttag(self, tag, attrs):
            if tag not in self.INLINE:
                self.parts.append(gap)         # (a block's text never runs into the next block's)
            if tag in self.VOID:
                return
            a = dict(attrs)
            cls = (a.get("class") or "").split()
            out = (tag in ("script", "style", "title", "desc", "nav", "template", "thead", "head") or "data-nocheck" in a
                   or any(c in cls for c in _LEFT_OUT_CLASSES))
            self.stack.append(out or bool(self.stack and self.stack[-1]))
            if tag == "article":
                self.inside += 1

        def handle_startendtag(self, tag, attrs):
            pass

        def handle_endtag(self, tag):
            if tag not in self.INLINE:
                self.parts.append(gap)
            if tag in self.VOID or not self.stack:
                return
            self.stack.pop()
            if tag == "article":
                self.inside -= 1

        def handle_data(self, data):
            if self.inside > 0 and not (self.stack and self.stack[-1]):
                self.parts.append(data)

    out = []
    for name in sorted(files):
        if name.endswith(".html"):
            sc = Scan()
            sc.feed(files[name].decode("utf-8", "replace"))
            out.append("".join(sc.parts))
    return " \n ".join(out)


def _cut_layers_text(html_bytes: bytes) -> str:
    """The words of a web page's cut figures' text layers (the picture's own printed lines), each
    layer's lines as their own texts: " w w  w w w "."""
    import html.parser

    class Layers(html.parser.HTMLParser):
        VOID = {"br", "img", "meta", "link", "hr", "input", "source", "col", "wbr", "area", "base", "image", "path",
                "use", "rect", "circle", "line", "polyline", "polygon", "ellipse", "stop"}

        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.depth: list[bool] = []   # each open element: inside a text layer?
            self.parts: list[str] = []

        def handle_starttag(self, tag, attrs):
            if tag in self.VOID:
                return
            cls = (dict(attrs).get("class") or "").split()
            self.depth.append("v2-text-layer" in cls or bool(self.depth and self.depth[-1]))
            if tag == "text":
                self.parts.append(BLOCK_MARK)

        def handle_endtag(self, tag):
            if tag in self.VOID or not self.depth:
                return
            self.depth.pop()

        def handle_data(self, data):
            if self.depth and self.depth[-1]:
                self.parts.append(data)
    sc = Layers()
    sc.feed(html_bytes.decode("utf-8", "replace"))
    return " " + "  ".join(" ".join(ws) for seg in "".join(sc.parts).split(BLOCK_MARK) for ws in [_words(seg)] if ws) + " "


def page_text_check(schema: dict, files: dict[str, bytes], page_files: dict[int, str] | None = None) -> list:
    """Nothing lost, nothing doubled, on the built web pages: every word of every element the
    document shows (its PDF's own text pieces) is on the web page that holds its section, as text or
    in a cut's text layer; an element of five words or more found on the site more often than the
    document has it is doubled. One blocking item per PDF page that lost words (naming some), one per
    doubled element. (A table's header rows are left out: the web page repeats them by design.)"""
    from collections import Counter
    from app.validation import Issue
    doc = document_words(schema)
    if page_files is not None:
        # the exact edition: a page's words are on the web page that shows that page (a section can
        # run over two chapters' pages), so each element is looked for by its page
        doc = [(page, text, ws, f"page:{page}", at) for page, text, ws, _, at in doc]
        where = {f"page:{n}": f for n, f in page_files.items() if f in files}
    else:
        where = section_files(schema, files)
    texts = {f: site_text({f: files[f]}) for f in set(where.values())}
    have = {f: Counter(_words(t)) for f, t in texts.items()}
    # (an element's words counted within one block of the page: a heading and the caption set after
    # it never make up another element's text together, as the document's elements never do)
    blocked = {f: site_text({f: files[f]}, blocks=True) for f in texts}
    flat = {f: " " + "  ".join(" ".join(ws) for seg in t.split(BLOCK_MARK) for ws in [_words(seg)] if ws) + " "
            for f, t in blocked.items()}
    lost: dict[int, list[str]] = {}
    lost_at: dict[tuple[int, str], list[float]] = {}     # (page, word): the element it is in, on the PDF
    total: Counter = Counter()
    for f in texts:
        mine = [(page, ws, at) for page, _, ws, sid, at in doc if where.get(sid) == f]
        need = Counter(w for _, ws, _ in mine for w in ws)
        short = {w: n - have[f][w] for w, n in need.items() if n > have[f][w]}
        for page, ws, at in mine:
            total[page] += len(ws)
            for w in ws:
                if short.get(w, 0) > 0:
                    short[w] -= 1
                    lost.setdefault(page, []).append(w)
                    if at and (page, w) not in lost_at:
                        lost_at[(page, w)] = at
    issues = []
    for page, ws in sorted(lost.items()):
        order = sorted(set(ws), key=lambda w: (-len(w), w))
        # outline where the first example is in the PDF, so the reviewer can find it at a glance
        first = next((w for w in order if (page, w) in lost_at), order[0])
        order = [first] + [w for w in order if w != first]
        sample = " ".join(order[:6])
        issues.append(Issue("completeness", "blocking",
                            f"Page {page}: {len(ws)} of its {total[page]} words aren't on the web page "
                            f"(e.g. “{sample}”). Compare it with the PDF.", None, page or None, None,
                            lost_at.get((page, first)),
                            expected=str(total[page]), actual=str(total[page] - len(ws))))
    # doubled: on its own web page (blocking), or only across the site's pages (a note: a heading a
    # contents page also lists, a statement's signatures on each statement)
    site = " ".join(flat[f] for f in sorted(flat))
    # how often the PDF prints these words: as an element, or inside a longer element ("On behalf
    # of the Board" inside each statement's signature block), or in a cut's text layer (a picture's own
    # printed lines, each a piece of the PDF shown once: the next slide's title printed in its picture)
    printed = {f: " ".join(" " + " ".join(ws) + " " for _, _, ws, sid, _ in doc if where.get(sid) == f)
               + _cut_layers_text(files[f]) for f in flat}
    every = " ".join(printed[f] for f in sorted(printed))
    seen: set[str] = set()
    for page, text, ws, sid, at in doc:
        if sid not in where or len(ws) < 5:
            continue
        key = " " + " ".join(ws) + " "
        if key in seen:
            continue
        seen.add(key)
        f = where[sid]
        here, want_here = flat[f].count(key), printed[f].count(key)
        got, want = site.count(key), every.count(key)
        if here > want_here:
            issues.append(Issue("completeness", "blocking",
                                f"Page {page}: “{text.strip()[:80]}” is on its web page {here} times, "
                                f"{want_here} in the PDF. Compare it with the PDF.", None, page or None, None, at,
                                expected=str(want_here), actual=str(here)))
        elif got > want:
            issues.append(Issue("completeness", "warning",
                                f"Page {page}: “{text.strip()[:80]}” is on the web pages {got} times, "
                                f"{want} in the PDF. Compare it with the PDF.", None, page or None, None, at,
                                expected=str(want), actual=str(got)))
    return issues


def figure_tiebreak(pdf_bytes: bytes, stats: dict, *, provider: lb.Provider | None = None,
                    cache_dir: str | None = None, call=None):
    """The re-read's tie-break (validation.check_reextraction): one model reading of each printed
    figure the OCR outvotes, through the labels' provider chain and cache (the server's settings
    unless given); None when no provider is set (the findings then stay as they are). `stats`
    gets what it cost (lb.read_figures)."""
    provider = provider or provider_from_settings()
    if provider is None:
        return None
    sha = hashlib.sha256(pdf_bytes).hexdigest()
    cache_dir = cache_dir if cache_dir is not None else cache_dir_from_settings()

    def ask(crops: list[tuple[dict, bytes]]) -> dict[str, str | None]:
        got, st = lb.read_figures(crops, sha=sha, provider=provider, cache_dir=cache_dir,
                                  **({"call": call} if call is not None else {}))
        stats.update(st)
        return got
    return ask


def validate_v2(schema: dict, pdf_bytes: bytes, artifact: dict, files: dict[str, bytes] | None, *,
                threshold: float, progress=None, reextract: bool = True, tiebreak=True,
                edition: str = "web") -> tuple[list, dict]:
    """(issues, summary) as validation.run_all gives them, for a v2 document drawn as `edition`
    (app.editions). `tiebreak`: True
    for the re-read's tie-break from the server's settings (figure_tiebreak), a function to use
    one, or None for none; what it asked and cost is in summary["reread_tiebreak"]."""
    from app import validation
    from app.v2.verify import v1_view
    view = v1_view(schema, {})            # the text-layer figures, as today's checks read a document
    tie_stats: dict = {}
    if tiebreak is True:
        tiebreak = figure_tiebreak(pdf_bytes, tie_stats)
    with words_once():                    # (the source trace and completeness read the same words)
        issues, summary = validation.run_all(view, pdf_bytes, artifact, None, threshold=threshold,
                                             reextract=reextract, progress=progress, tiebreak=tiebreak)
    if tie_stats:
        summary["reread_tiebreak"] = tie_stats
    page: list = []
    if files is not None:
        # the web page shows every figure, picture-read chart values too, with the report's labels
        shown = {**view, "metadata": schema["metadata"], "figures": schema["figures"]}
        visible, machine = web_page_check(shown, files)
        rendered = visible + machine
        if edition == "exact":
            from app.render import site_exact
            once = page_text_check(schema, files, page_files=site_exact.page_files(schema, files))
        else:
            once = page_text_check(schema, files)
        summary["web_page"] = {"visible": len(visible), "machine_readable": len(machine),
                               "lost_or_doubled": len(once)}
        rendered_once = once
        page = rendered + rendered_once + validation.check_text_on_site(view, pdf_bytes, files)
        now = {a["key"]: a for a in validation._agent_summary(
            shown, rendered, {}, {}, validation._page_counts(artifact, files), ran={"rendered_page": True})}
        summary["agents"] = [now["rendered_page"] if a["key"] == "rendered_page" else a
                             for a in summary.get("agents") or []]
    # cross-table: only tables of one basis are compared (the document's own titles say which)
    issues = [i for i in issues if i.check != "cross_table"] + same_basis_cross_tables(schema, view)
    issues = validation.merge_figure_duplicates(issues + page + review_items(schema, artifact))
    summary["layout_notes"] = layout_notes(artifact)
    pics = picture_fids(schema)
    reads = second_reads(schema, artifact)
    twice = {fid for fid in pics if reads.get(fid) == "confirmed"}
    # a value read off a picture counts as confirmed (by one check) only when its second, independent
    # reading gave the same value; until then, or until a person confirms it, it is not confirmed
    summary["unconfirmed_fids"] = sorted(set(summary.get("unconfirmed_fids") or []) | (set(pics) - twice))
    cons = dict(summary.get("consensus") or {"3+": 0, "2": 0, "1": 0, "0": 0})
    cons["0"] = cons.get("0", 0) + len(pics) - len(twice)
    cons["1"] = cons.get("1", 0) + len(twice)
    summary["consensus"] = cons
    summary["second_read"] = {"picture_values": len(pics), "confirmed": len(twice)}
    return issues, summary


# ------------------------------------------------------------------ chapter names

CHAPTER_NAME_PROMPT = """You name the chapters of a company's report for the contents menu of its website. Each chapter below starts with a heading that names nothing (a printed number such as "001", or no heading at all). For EACH chapter, read what it says (its headings, then its opening text) and give it a short, plain title a reader recognises at a glance: 2 to 6 words, in the document's own language, in the capitalisation the document uses for its headings. Prefer a heading or phrase the chapter itself prints (its own words); otherwise sum up what the chapter is about. Never add a number, a date, a figure or a fact the text doesn't give; no quotation marks, no numbering, no full stop. Answer for every listed chapter once, with its id as listed."""
CHAPTER_NAME_SCHEMA = lb._obj({"names": lb._arr(lb._obj({"id": lb._STR, "title": lb._STR}))})
CHAPTER_TEXT_CHARS = 1200


def chapters_to_name(schema: dict) -> list[dict]:
    """[{id, text}] for each section (not the cover's) whose heading names nothing to a reader
    ("001", a roman numeral, none), with what its chapter says: its headings and opening text, up
    to the next section that shows content (a divider names the page of the section after it)."""
    from app.render import site_v2
    from app.v2.verify import runs_text
    doc = site_v2.normalise(schema)
    figures = doc.get("figures") or {}
    front = site_v2.front_section(doc)
    secs = [s for s in doc["sections"] if not front or s["id"] != front["id"]]
    titles = {p.get("page"): (p.get("title") or "").strip() for p in doc.get("pages") or []}
    out = []
    for k, s in enumerate(secs):
        if not site_v2.weak_name(s["heading_plain"]):
            continue
        group = [s]
        for nxt in secs[k + 1:]:
            if site_v2.content_blocks(group[-1]):
                break
            group.append(nxt)
        lines: list[str] = []
        if titles.get(s.get("first_page")) and not site_v2.weak_name(titles[s["first_page"]]):
            lines.append(f"Page title: {titles[s['first_page']]}")
        for g in group:
            if g["heading_plain"]:
                lines.append(f"Heading: {g['heading_plain']}")
            for b in g["blocks"]:
                for el in _text_elements({k2: v for k2, v in b.items() if k2 != "header_rows"}):
                    t = " ".join(runs_text(el["runs"], figures).split())
                    if t:
                        lines.append(("Heading: " if b["type"] == "heading" else "") + t)
        text = "\n".join(lines)[:CHAPTER_TEXT_CHARS].strip()
        if text:
            out.append({"id": str(s["id"]), "text": text})
    return out


def name_chapters(schema: dict, pdf_sha: str, *, provider: lb.Provider | None = None,
                  cache_dir: str | None = None, call=None) -> tuple[dict[str, str], dict]:
    """({section id: name}, usage) for the chapters whose heading names nothing (chapters_to_name),
    written by the model in one call (cached by what the chapters say, so a rebuild asks nothing
    again). Kept in the document as chapter_names: the contents, the web pages' titles and their
    addresses use them (render.site_v2.chapter_name). No provider, or no answer: {} (the contents
    then name such a chapter by its first heading that names something)."""
    usage = {"provider": None, "model": None, "in": 0, "out": 0, "calls": 0}
    todo = chapters_to_name(schema)
    provider = provider or provider_from_settings()
    if not todo or provider is None:
        return {}, usage
    cache_dir = cache_dir if cache_dir is not None else cache_dir_from_settings()
    listing = "\n\n".join(f"CHAPTER id={c['id']}\n{c['text']}" for c in todo)
    prompt = CHAPTER_NAME_PROMPT + "\n\n" + listing
    key = hashlib.sha256(prompt.encode()).hexdigest()
    try:
        resp, cached, prov = lb._call_chain(cache_dir, (pdf_sha, 0, "chapter_names", key), [{"text": prompt}],
                                            CHAPTER_NAME_SCHEMA, provider=provider,
                                            **({"call": call} if call is not None else {}))
        answer = lb._answer(resp)
    except lb.LabelError as e:
        log.warning("v2: chapter names not written: %s", str(e)[:200])
        return {}, usage
    if not cached:
        u = lb._usage(resp)
        usage = {"provider": prov.name, "model": prov.model, "in": u["in"], "out": u["out"] + u["thinking"], "calls": 1}
    wanted = {c["id"] for c in todo}
    from app.render import site_v2
    names = {}
    for item in answer.get("names") or []:
        sid, title = str(item.get("id") or ""), " ".join(str(item.get("title") or "").split()).strip(" .\"'“”‘’")
        if sid in wanted and title and not site_v2.weak_name(title) and len(title) <= 80:
            names[sid] = title
    return names, usage

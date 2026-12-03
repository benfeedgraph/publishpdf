"""AI double-check of flagged figures (opt-in, per report, estimate first).

Only figures the validation agents flagged are sent: a small crop of the PDF around
each one. The model is asked to transcribe what the crop shows; the answer can only
CONFIRM the value we already extracted (exact digits, sign and kind, the same rule the
visual re-read uses). It never supplies or changes a number. A confirmed figure's issue
drops to a warning; a disagreement stays with a person, with the AI's reading shown.

Cost is estimated before anything runs, from token counts x the configured Gemini
prices, and shown in credits (AI_CREDIT_USD per credit). Actual usage — from the
provider's own token counts — is written to the ai_usage ledger after every request
(app/ai_usage.py), and totalled on the job and in the audit log.
"""

from __future__ import annotations

import base64
import json
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

import pymupdf

from app.config import get_settings

CHECKS = ("re_extraction", "low_confidence")     # the per-figure disagreements AI can help settle
BATCH = 12                    # crops per request
MAX_SIDE = 384                # px; Gemini bills an image this size as one 258-token tile
IMAGE_TOKENS = 258
PROMPT_TOKENS = 160           # instructions, per request
LABEL_TOKENS = 8              # "Image 7:" per crop
OUTPUT_TOKENS = 18            # {"i": 7, "text": "1,234.56"} per crop

PROMPT = (
    "Each image is a small crop of a financial report page. For each image, transcribe EXACTLY the "
    "number, percentage or date shown in the crop, character for character as "
    "printed (keep commas, brackets, minus signs, % and currency symbols). If you cannot read it with "
    "certainty, return an empty string. Reply with JSON only: [{\"i\": <image number>, \"text\": \"...\"}]."
)


def eligible(issues: list, schema: dict) -> list[str]:
    """Figure ids worth an AI look: open blocking per-figure disagreements, one per figure,
    not already checked at their current value."""
    out, seen = [], set()
    for i in issues:
        fid = getattr(i, "fid", None) if not isinstance(i, dict) else i.get("fid")
        check = i.check_name if hasattr(i, "check_name") else i.get("check")
        sev = i.severity if hasattr(i, "severity") else i.get("severity")
        status = i.status if hasattr(i, "status") else i.get("status")
        if not fid or check not in CHECKS or sev != "blocking" or status != "open" or fid in seen:
            continue
        f = schema["figures"].get(fid)
        if not f or not (f.get("source") or {}).get("bbox"):
            continue
        done = f.get("ai_check")
        if done and done.get("raw") == f["raw"]:
            continue
        seen.add(fid)
        out.append(fid)
    # Figures read from images (OCR) first — those are the ones a person would otherwise
    # have to look at — then page order, so a run is reproducible.
    return sorted(out, key=lambda fid: (schema["figures"][fid].get("method") != "ocr",
                                        schema["figures"][fid]["source"]["page"], fid))


def items_within(credits: int, n_items: int) -> int:
    """How many of n_items the estimate fits in `credits` (0 if not even one batch)."""
    lo, hi = 0, n_items
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if estimate(mid)["credits"] <= credits:
            lo = mid
        else:
            hi = mid - 1
    return lo


def estimate(n_items: int) -> dict[str, Any]:
    cfg = get_settings()
    calls = math.ceil(n_items / BATCH) if n_items else 0
    tin = n_items * (IMAGE_TOKENS + LABEL_TOKENS) + calls * PROMPT_TOKENS
    tout = n_items * OUTPUT_TOKENS
    usd = tin * cfg.gemini_price_in_per_m / 1e6 + tout * cfg.gemini_price_out_per_m / 1e6
    return {"items": n_items, "requests": calls, "input_tokens": tin, "output_tokens": tout,
            "usd": round(usd, 4), "credits": credits_for(usd), "model": cfg.gemini_model,
            "credit_usd": cfg.ai_credit_usd}


def credits_for(usd: float) -> int:
    cfg = get_settings()
    return math.ceil(usd / cfg.ai_credit_usd - 1e-9) if usd > 0 else 0


def crop_png(doc: pymupdf.Document, f: dict) -> bytes:
    page = doc[f["source"]["page"] - 1]
    x0, y0, x1, y1 = f["source"]["bbox"]
    clip = pymupdf.Rect(x0 - 4, y0 - 2, x1 + 4, y1 + 2) & page.rect
    zoom = min(4.0, MAX_SIDE / max(clip.width, clip.height, 1))
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, alpha=False).tobytes("png")


# A transport takes the request body and returns the provider's JSON response. Tests pass a
# fake one; nothing here reaches the network unless the real transport is used.
Transport = Callable[[dict], dict]


def gemini_url(api_key: str | None, model: str, api: str = "") -> str:
    """Where a Gemini request goes. Google issues two kinds of key: Gemini API (AI Studio)
    keys start "AIza" and use generativelanguage.googleapis.com; Vertex AI express-mode
    keys start "AQ." and only work on aiplatform.googleapis.com (sent to the other address
    they get 401/404). GEMINI_API picks one explicitly: "gemini" or "vertex"."""
    vertex = api == "vertex" or (api != "gemini" and (api_key or "").startswith("AQ."))
    if vertex:
        return f"https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent"
    return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def _google_reason(r, key: str | None) -> str:
    """Google's own explanation of a refusal ("API not enabled for project X", "API key
    expired"...), which says what to fix. The key itself is never repeated."""
    try:
        err = r.json().get("error") or {}
        msg = str(err.get("message") or "").strip()
        status = str(err.get("status") or "").strip()
        reasons = [d.get("reason") for d in err.get("details") or [] if isinstance(d, dict) and d.get("reason")]
    except Exception:  # noqa: BLE001 - not JSON
        msg, status, reasons = "", "", []
    if key:
        msg = msg.replace(key, "[key]")
    tag = ", ".join(x for x in [status, *reasons] if x)
    if not msg and not tag:
        return f" (HTTP {r.status_code})."
    if len(msg) > 400:  # cut at a sentence (or word) boundary, never mid-word
        cut = msg[:400]
        end = cut.rfind(". ")
        msg = cut[:end + 1] if end > 120 else cut.rsplit(" ", 1)[0] + "…"
    return f" (HTTP {r.status_code}{', ' + tag if tag else ''}): {msg}".rstrip() + ("" if msg.endswith((".", "…")) else ".")


def gemini_transport(body: dict) -> dict:  # pragma: no cover - live network, never used in tests
    import httpx

    cfg = get_settings()
    url = gemini_url(cfg.gemini_api_key, cfg.gemini_model, cfg.gemini_api)
    # The key goes in a header, never the URL: URLs end up in tracebacks, logs and job records.
    try:
        r = httpx.post(url, headers={"x-goog-api-key": cfg.gemini_api_key or ""}, json=body, timeout=60)
    except httpx.TimeoutException as e:
        raise ProviderBusy("Google didn't answer within 60 seconds.") from e
    except httpx.TransportError as e:
        raise ProviderBusy(f"Google couldn't be reached ({type(e).__name__}).") from e
    if r.status_code in (401, 403):
        raise ProviderRejected("Google rejected the platform's AI key" + _google_reason(r, cfg.gemini_api_key)
                               + " Nothing was charged.")
    if r.status_code == 404:
        raise ProviderRejected(f"Google doesn't offer the model '{cfg.gemini_model}' to this key"
                               + _google_reason(r, cfg.gemini_api_key) + " Nothing was charged.")
    if r.status_code == 429 or r.status_code >= 500:
        try:
            payload = r.json()
        except Exception:  # noqa: BLE001 - not JSON
            payload = None
        raise busy(r.status_code, payload, r.headers.get("retry-after"),
                   "Google is busy" + _google_reason(r, cfg.gemini_api_key))
    r.raise_for_status()
    return r.json()


class ProviderRejected(Exception):
    """The provider refused the platform's credentials: retrying can't help."""


# ------------------------------------------------------------------ a busy provider
#
# A rate limit (HTTP 429), an overloaded or failing server (5xx), a timeout or a dropped
# connection says nothing about the request: the same request may well succeed a little later.
# What the provider says decides how much later. Google answers a 429 with the quota that ran
# out (QuotaFailure: each violation's quotaId, named by its period: "...PerMinute...",
# "...PerDay...") and how long to wait (RetryInfo.retryDelay, "56197s"); other providers send a
# Retry-After header. A per-minute limit asks for seconds: worth waiting for. A daily quota asks
# for hours: no request will succeed until it resets, so a run stops asking at once.

RETRY_TRIES = 4             # one request is sent at most this many times
RETRY_FIRST_WAIT = 2.0      # seconds before the second try, doubled before each try after it
RETRY_MAX_WAIT = 60.0       # the longest single wait: a per-minute limit has reset by then; a
                            # provider asking for longer (a daily quota) is not waited for


class ProviderBusy(Exception):
    """The provider couldn't answer just now (rate limit, overload, server error, timeout).

    `retry_after`: the wait it asked for, in seconds (None when it named none); `quotas`: the
    quotas it said ran out (quotaId); `status`: the HTTP status, when there was one."""

    def __init__(self, message: str, *, retry_after: float | None = None, quotas: tuple[str, ...] = (),
                 status: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.quotas = quotas
        self.status = status

    @property
    def exhausted(self) -> bool:
        """A quota that won't come back within a run: a daily one, or one whose reset is further
        off than the longest wait a run makes."""
        return any("perday" in q.lower() for q in self.quotas) or (
            self.retry_after is not None and self.retry_after > RETRY_MAX_WAIT)


def _seconds(v) -> float | None:
    """"56197s" / "1.5s" / "30" / an HTTP date -> seconds from now (None if unreadable)."""
    if v is None:
        return None
    s = str(v).strip()
    try:
        return max(0.0, float(s[:-1] if s.endswith("s") else s))
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        return max(0.0, (parsedate_to_datetime(s) - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


def busy(status: int | None, payload, retry_after_header: str | None, message: str) -> ProviderBusy:
    """What a 429/5xx answer says: the quotas that ran out and how long to wait (Google's
    RetryInfo, else the Retry-After header)."""
    quotas: list[str] = []
    delay = None
    err = payload.get("error") if isinstance(payload, dict) else None
    for d in (err or {}).get("details") or [] if isinstance(err, dict) else []:
        if not isinstance(d, dict):
            continue
        kind = str(d.get("@type") or "")
        if kind.endswith("QuotaFailure"):
            quotas += [str(v.get("quotaId") or v.get("quotaMetric") or "") for v in d.get("violations") or []
                       if isinstance(v, dict)]
        elif kind.endswith("RetryInfo"):
            delay = _seconds(d.get("retryDelay"))
    if delay is None:
        delay = _seconds(retry_after_header)
    return ProviderBusy(message, retry_after=delay, quotas=tuple(q for q in quotas if q), status=status)


_sleep = time.sleep          # tests replace this: a retry never really waits in a test


class Patience:
    """How long one run may spend, in all, waiting on a busy provider: the waits between tries
    and the time lost to tries that failed. A run with none left asks each request once."""

    def __init__(self, seconds: float) -> None:
        self.left = float(seconds)

    def ask(self, transport: "Transport", body: dict) -> dict:
        """The provider's answer, asking again after a short wait while it is busy (waits double
        from RETRY_FIRST_WAIT; a wait it asks for is honoured up to RETRY_MAX_WAIT). Raises the
        last ProviderBusy when it stays busy, at once when its quota is exhausted; any other
        error (a rejected key, a malformed request) is raised as it is."""
        wait = RETRY_FIRST_WAIT
        for k in range(RETRY_TRIES):
            t0 = time.monotonic()
            try:
                return transport(body)
            except (ProviderBusy, TimeoutError, ConnectionError) as e:
                self.left -= time.monotonic() - t0
                b = e if isinstance(e, ProviderBusy) else ProviderBusy(f"No answer ({type(e).__name__}: {e}).")
                pause = max(wait, b.retry_after or 0.0)
                if not b.exhausted and k < RETRY_TRIES - 1 and pause <= RETRY_MAX_WAIT and pause > self.left:
                    self.left = 0.0          # a wait the run can no longer afford: its patience is spent
                if b.exhausted or k == RETRY_TRIES - 1 or pause > min(RETRY_MAX_WAIT, self.left):
                    if b is e:
                        raise
                    raise b from e
                _sleep(pause)
                self.left -= pause
                wait *= 2
        raise AssertionError("unreachable")  # pragma: no cover


_OVERRIDE: list[Transport] = []      # tests install a fake transport here; never the network


def transport() -> Transport:
    return _OVERRIDE[-1] if _OVERRIDE else gemini_transport


def _request(pngs: list[bytes]) -> dict:
    parts: list[dict] = [{"text": PROMPT}]
    for k, png in enumerate(pngs, start=1):
        parts.append({"text": f"Image {k}:"})
        parts.append({"inline_data": {"mime_type": "image/png", "data": base64.b64encode(png).decode()}})
    return {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}


def _parse(resp: dict, n: int) -> list[str]:
    text = "".join(p.get("text", "") for c in resp.get("candidates", [])[:1]
                   for p in (c.get("content") or {}).get("parts", []))
    try:
        rows = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return [""] * n
    out = [""] * n
    for row in rows if isinstance(rows, list) else []:
        try:
            k = int(row.get("i")) - 1
        except (TypeError, ValueError, AttributeError):
            continue
        if 0 <= k < n:
            out[k] = str(row.get("text") or "").strip()
    return out


@dataclass
class Outcome:
    confirmed: int
    disagreed: int
    input_tokens: int
    output_tokens: int
    usd: float
    credits: int


UsageSink = Callable[[int, int], None]     # (input_tokens, output_tokens) of one request


def run(schema: dict, pdf_bytes: bytes, fids: list[str], transport: Transport,
        on_usage: UsageSink | None = None) -> Outcome:
    """Reads each figure's crop and records the outcome on the figure (schema is updated
    in place). Only confirmations change anything downstream, and only to a warning.
    `on_usage` is called after EACH request, so spend is recorded even if a later one fails."""
    from app.validation import reextraction_matches

    cfg = get_settings()
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    tin = tout = 0
    confirmed = disagreed = 0
    now = datetime.now(timezone.utc).isoformat()
    try:
        for start in range(0, len(fids), BATCH):
            batch = fids[start:start + BATCH]
            figs = [schema["figures"][fid] for fid in batch]
            resp = transport(_request([crop_png(doc, f) for f in figs]))
            usage = resp.get("usageMetadata") or {}
            bin_, bout = int(usage.get("promptTokenCount") or 0), int(usage.get("candidatesTokenCount") or 0)
            tin += bin_
            tout += bout
            if on_usage is not None:
                on_usage(bin_, bout)
            for f, read in zip(figs, _parse(resp, len(figs))):
                match = bool(read) and reextraction_matches(f["raw"], read, f["kind"])
                f[FIELD] = {"raw": f["raw"], "read": read, "match": match, "model": cfg.gemini_model, "at": now}
                confirmed += match
                disagreed += not match
    finally:
        doc.close()
    usd = tin * cfg.gemini_price_in_per_m / 1e6 + tout * cfg.gemini_price_out_per_m / 1e6
    return Outcome(confirmed, disagreed, tin, tout, round(usd, 4), credits_for(usd))


FIELD = "ai_check"            # the one thing a run writes: each checked figure's AI reading


def without_readings(schema: dict) -> dict:
    """The schema as it was before any AI reading was recorded on it: what the web page is
    built from. (The page shows the figures as extracted; the AI's reading only decides
    whether a finding still blocks, so it is never on the page.)"""
    if not schema.get("figures"):
        return schema
    return {**schema, "figures": {k: {fk: fv for fk, fv in f.items() if fk != FIELD} for k, f in schema["figures"].items()}}


def apply_confirmations(issues: list, schema: dict) -> None:
    """An AI reading that agrees exactly with the extracted value (at its current raw)
    counts as one more independent confirmation: the figure's re-read/low-confidence
    issue becomes a warning. Disagreements are left blocking, with the AI's reading."""
    for i in issues:
        if i.check not in CHECKS or i.severity != "blocking" or not i.fid:
            continue
        f = schema["figures"].get(i.fid) or {}
        ac = f.get("ai_check")
        if not ac or ac.get("raw") != f.get("raw"):
            continue
        if ac.get("match"):
            i.severity = "warning"
            i.message += " An independent AI reading of the page agrees exactly."
        elif ac.get("read"):
            i.message += f" An AI reading of the page shows “{ac['read']}”."

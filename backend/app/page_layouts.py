"""AI layouts for a report's design-led pages: cached per PDF, capped per version, metered.

For each design-led page: a cached layout made for exactly the same elements is reused (a
re-render or a new version of the same PDF costs nothing). Missing ones are asked of the
model, in page order. Each call is recorded in the AI usage ledger as it returns.

A report is laid out the same way throughout: by the AI on every page it can lay out, or by
the built-in layout on every page. Never the AI for its first pages and the built-in layout for
the rest because a limit ran out part-way:
  - the credits are checked before the first call: when this render can't pay for every page
    still to lay out (the build option's cap, the workspace's monthly limit), no page is asked
    and the whole report gets the built-in layout;
  - a busy provider (rate limit, overload, timeout) is asked again after a short wait
    (ai_check.Patience); a page it still can't answer keeps the built-in layout and the next
    page is asked — and it is asked once more at the end of the run;
  - when the provider stops answering for the whole run (its quota exhausted until a reset hours
    away, a rejected key, or busy past the run's patience), no page uses an AI layout this time.
    The layouts already made stay cached: a later render, once the quota is back, completes them.
Only a lasting failure is remembered (an unusable answer, asked twice; a request the provider
refuses), so the re-renders that follow every review decision don't ask again for it. A busy
provider is never remembered: the next render asks again.

What happened is written to `outcome` (the render job keeps it with the version's build).
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone

import pymupdf

from app import ai_check, ai_usage, storage
from app.config import get_settings
from app.render import ai_layout, elements, site
from app.tenancy import Context

log = logging.getLogger(__name__)

_REJECTED_UNTIL = [0.0]          # monotonic time: a rejected key pauses calls in this process
REJECT_PAUSE_SECONDS = 3600
# A page the model couldn't lay out (an unusable answer, twice; a request it refuses) is
# remembered, so the re-renders that follow every review decision don't wait on — and pay for —
# the same failing call again. It is retried once this long has passed.
FAILED_RETRY_SECONDS = 6 * 3600
# The longest one render waits on a busy provider, in all (ai_check.Patience): enough for a
# per-minute rate limit to reset a few times over, short enough that a provider that is down
# doesn't hold the page up for long.
PATIENCE_SECONDS = 180


def _recently_failed(hit: dict | None, fp: str) -> bool:
    return bool(hit and hit.get("fingerprint") == fp and hit.get("failed_at")
                and time.time() - float(hit["failed_at"]) < FAILED_RETRY_SECONDS)


def _usable(layout: dict | None, els: list) -> bool:
    """An answer that places at least one of the page's elements (not an empty or unknown list)."""
    if not layout:
        return False
    known = {e.id for e in els}

    def ids(x) -> set:
        if isinstance(x, str):
            return {x}
        if isinstance(x, dict):
            return set().union(*(ids(v) for v in x.values())) if x else set()
        if isinstance(x, list):
            return set().union(*(ids(v) for v in x)) if x else set()
        return set()
    return bool(ids(layout["sections"]) & known)


def cache_key(sha: str) -> str:
    return f"layouts/{sha}-v{ai_layout.LAYOUT_VERSION}.json"


def layouts_for(ctx: Context, version_id: uuid.UUID | None, sha: str, schema: dict, pdf: bytes,
                *, mode: str | None = None, progress=None, cached_only: bool = False,
                outcome: dict | None = None) -> dict[int, dict]:
    """{page: {"fingerprint", "sections"}} for design-led pages that have a layout.

    `cached_only`: use only the layouts already made, never ask the model (a change to the
    design alone: the page keeps the layouts it was built with, and costs nothing).

    `mode` is the report's build option (app.build_modes): "none" uses no AI layout at all
    (not even a cached one: the person chose the built-in layout); "layout"/"full" may
    spend up to that option's estimate; None (a version from before options) keeps the
    platform-wide AI_LAYOUT_MAX_CREDITS.

    `outcome`, when given, is filled with what happened: "status" (all | none | cached |
    over_budget | quota | rejected | busy | some), the pages laid out by the AI and those
    left to the built-in layout, and for a provider cut-off its reason and reset time."""
    from app import build_modes
    cfg = get_settings()
    note = outcome if outcome is not None else {}
    note.clear()
    if mode == "none":
        note.update(status="none", reason="the report is built without AI")
        return {}
    # Page 1 is skipped only when it is a true cover; a content-rich first page reflows too.
    pages = sorted(site.whole_pages(schema) - ({1} if site.page1_is_cover(schema) else set()))
    if not pages:
        note.update(status="none", reason="no design-led pages")
        return {}
    try:
        cache = json.loads(storage.get(ctx, cache_key(sha)))
    except Exception:  # noqa: BLE001 - nothing cached yet
        cache = {}
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    out: dict[int, dict] = {}
    todo: list[tuple[int, list, str, float, float]] = []
    failed_before: list[int] = []
    try:
        for n in pages:
            if n > doc.page_count:
                continue
            page = doc[n - 1]
            els = elements.page_elements(page, schema, n, site.chart_boxes(schema, n))
            if not any(e.kind == "text" for e in els):
                continue
            fp = ai_layout.fingerprint(els)
            hit = cache.get(str(n))
            if hit and hit.get("fingerprint") == fp and hit.get("sections"):
                out[n] = hit
            elif _recently_failed(hit, fp):
                failed_before.append(n)     # keeps the built-in layout; no new call yet
            else:
                todo.append((n, els, fp, page.rect.width, page.rect.height))
    finally:
        doc.close()
    note.update(cached=sorted(out), unusable=failed_before)

    cap = build_modes.caps(mode, len(schema.get("pages") or []))["layout"]
    if not todo:
        note.update(status="cached" if out else "none", ai_pages=sorted(out))
        return out
    if cached_only or not cfg.gemini_api_key or time.monotonic() < _REJECTED_UNTIL[0]:
        # nothing can be asked this time (a design change only; no key; a key just rejected), and
        # pages are still without a layout: the whole report keeps the built-in layout rather than
        # the AI's on some pages only (a build cut off by a quota is built that way, and a later
        # change to its design must not show the layouts it kept for later)
        note.update(status="none", ai_pages=[], not_asked=[t[0] for t in todo], kept_for_later=sorted(out),
                    reason="design change only" if cached_only else "no AI key" if not cfg.gemini_api_key
                    else "the provider rejected the key recently")
        return {}

    # The whole report's cost, decided before the first call: either every page still to lay out
    # fits this render's credits, or none is asked and every page gets the built-in layout.
    est = {n: ai_usage.usd_for("gemini", *ai_layout.estimate_tokens(els)) / cfg.ai_credit_usd
           for n, els, *_ in todo}
    budget = float(cap)
    try:
        allowance = ai_usage.allowance(ctx)
        if allowance["available"] is not None:          # the month's credits left plus bought ones
            budget = min(budget, float(allowance["available"]))
    except Exception:  # noqa: BLE001
        pass
    need = sum(est.values())
    if need > budget:
        log.warning("AI layout: %d page(s) still to lay out need about %.1f credits; this render may spend %.1f. "
                    "The whole report uses the built-in layout.", len(todo), need, budget)
        note.update(status="over_budget", ai_pages=[], need_credits=round(need, 2), budget_credits=round(budget, 2),
                    reason="not enough pages left in the allowance for every page")
        return {}

    transport = ai_check.transport()
    patience = ai_check.Patience(PATIENCE_SECONDS)
    spent_exact = 0.0
    changed = False
    busy_pages: list[int] = []
    unusable: list[int] = []
    calls = 0
    stop: tuple[str, str, float | None] | None = None      # (status, reason, seconds until reset)

    def ask(n: int, els: list, fp: str, W: float, H: float) -> str:
        """'ok' | 'unusable' | 'busy' | 'stop' for one page (two tries for an unusable answer)."""
        nonlocal spent_exact, changed, calls, stop
        for attempt in range(2):
            if spent_exact + est[n] > budget:
                # (the estimate fell short of real use: stopping keeps the limit; see below)
                stop = ("over_budget", "the allowance ran out part-way (real use above the estimate)", None)
                return "stop"
            try:
                calls += 1
                resp = patience.ask(transport, ai_layout.request_body(els, W, H))
            except ai_check.ProviderRejected as e:
                _REJECTED_UNTIL[0] = time.monotonic() + REJECT_PAUSE_SECONDS
                stop = ("rejected", str(e), None)
                return "stop"
            except ai_check.ProviderBusy as e:
                if e.exhausted:
                    stop = ("quota", f"{e} {'quota: ' + ', '.join(e.quotas) if e.quotas else ''}".strip(), e.retry_after)
                    return "stop"
                if patience.left <= 0:
                    stop = ("busy", f"the provider stayed busy for {PATIENCE_SECONDS} s: {e}", e.retry_after)
                    return "stop"
                log.warning("AI layout: page %s not laid out this time (%s); asked again later", n, e)
                return "busy"
            except Exception:  # noqa: BLE001 - a request the provider refuses: it won't change
                log.exception("AI layout call failed for page %s", n)
                cache[str(n)] = {"fingerprint": fp, "failed_at": time.time()}
                changed = True
                return "unusable"
            usage = resp.get("usageMetadata") or {}
            used_in, used_out = int(usage.get("promptTokenCount") or 0), int(usage.get("candidatesTokenCount") or 0)
            ai_usage.record(ctx, feature="page_layout", provider="gemini", model=cfg.gemini_model,
                            input_tokens=used_in, output_tokens=used_out, version_id=version_id)
            spent_exact += ai_usage.usd_for("gemini", used_in, used_out) / cfg.ai_credit_usd
            layout = ai_layout.parse(resp)
            if _usable(layout, els):
                entry = {"fingerprint": fp, "sections": layout["sections"]}
                cache[str(n)] = entry
                out[n] = entry
                changed = True
                return "ok"
            log.warning("AI layout: an unusable answer for page %s (try %d of 2)", n, attempt + 1)
        cache[str(n)] = {"fingerprint": fp, "failed_at": time.time()}
        changed = True
        return "unusable"

    try:
        for i, job in enumerate(todo, start=1):
            if progress:
                progress(i, len(todo))          # the slowest render phase: one model call per page
            r = ask(*job)
            if r == "stop":
                break
            (busy_pages if r == "busy" else unusable if r == "unusable" else []).append(job[0])
        if stop is None and busy_pages:
            # once more at the end, for the pages the provider was too busy for
            again = [job for job in todo if job[0] in busy_pages]
            busy_pages = []
            for job in again:
                r = ask(*job)
                if r == "stop":
                    break
                (busy_pages if r == "busy" else unusable if r == "unusable" else []).append(job[0])
    finally:
        if changed:
            storage.put(ctx, cache_key(sha), json.dumps(cache).encode(), "application/json")
    note.update(asked=calls, unusable=sorted(set(failed_before) | set(unusable)))
    if stop is not None:
        status, reason, wait = stop
        reset = (datetime.now(timezone.utc) + timedelta(seconds=wait)).isoformat(timespec="seconds") if wait else None
        log.warning("AI layout stopped after %d call(s): %s%s. Every page of this report uses the built-in layout; "
                    "the %d layout(s) made are kept for a later render.", calls, reason,
                    f" (resets at {reset})" if reset else "", len(out))
        note.update(status=status, reason=reason, reset_at=reset, ai_pages=[], kept_for_later=sorted(out))
        return {}
    left = sorted(set(busy_pages) | set(unusable) | set(failed_before))
    note.update(status="some" if left else "all", ai_pages=sorted(out), built_in=left)
    if left:
        log.info("AI layout: pages %s keep the built-in layout (%s)", left,
                 "provider busy" if busy_pages else "no usable AI answer")
    return out

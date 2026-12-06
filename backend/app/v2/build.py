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

import hashlib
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
    caller builds it the current way instead."""


def is_v2(schema: dict | None) -> bool:
    return str((schema or {}).get("schema_version") or "").split(".")[0] == SCHEMA_VERSION.split(".")[0]


# ------------------------------------------------------------------ settings


def provider_from_settings(cfg=None) -> lb.Provider | None:
    """The model provider the server's settings name (V2_PROVIDER, GMI_*, GEMINI_*); None when its
    key isn't set."""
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


class Meter:
    """Counts the model calls that really went out (a cached answer costs nothing and isn't
    counted): calls, failures, tokens."""

    def __init__(self, call=lb.call_model) -> None:
        self._call = call
        self._lock = threading.Lock()
        self.calls = self.errors = self.tokens_in = self.tokens_out = self.tokens_thinking = 0

    def __call__(self, parts: list, schema: dict, *, provider: lb.Provider) -> dict:
        try:
            resp = self._call(parts, schema, provider=provider)
        except Exception:
            with self._lock:
                self.errors += 1
            raise
        u = lb._usage(resp)
        with self._lock:
            self.calls += 1
            self.tokens_in += u["in"]
            self.tokens_out += u["out"]
            self.tokens_thinking += u["thinking"]
        return resp

    def as_dict(self) -> dict:
        return {"calls": self.calls, "errors": self.errors, "tokens_in": self.tokens_in,
                "tokens_out": self.tokens_out, "tokens_thinking": self.tokens_thinking}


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
    """A page's pieces without the image bytes, each image naming its file as the bundle does."""
    from app.v2.pieces import without_data
    shown = without_data(page)
    for im in shown["images"]:
        im["file"] = f"images/{im['name']}" if im.get("name") else None
    return shown


def _stored_page(lp: dict, page: dict) -> dict:
    """A labelled page as run_label.py writes it (the label, the page's size and its pieces)."""
    return {**{k: v for k, v in lp.items() if k != "meta"}, "width": page["width"], "height": page["height"],
            "pieces": {k: [{kk: vv for kk, vv in p.items() if kk != "words"} for p in page[k]]
                       for k in ("text", "images", "drawings")},
            "meta": lp.get("meta", {})}


def extract_v2(pdf_bytes: bytes, meta: dict, progress: Callable[[int, int], None] | None = None, *,
               provider: lb.Provider | None = None, cache_dir: str | None = None, call=lb.call_model,
               max_pages: int | None = None, put_image: Callable[[str, bytes], None] | None = None,
               on_usage: Callable[[dict], None] | None = None) -> tuple[dict, dict]:
    """(the v2 report document, the extraction artifact). `progress(done, total)` as each page's
    model call comes back; `put_image(name, data)` for each of the PDF's own picture files;
    `on_usage(usage)` once the model's work is done (also when something after it fails), with
    what really went out. Raises V2Unavailable when there is no provider or no page could be read."""
    from app.extraction.pdf import open_pdf
    from app.v2 import pieces as pc
    from app.v2.run_assemble import attach_words
    from app.v2.verify import verify

    provider = provider or provider_from_settings()
    if provider is None or not provider.key:
        raise V2Unavailable("no model key is set for v2")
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
    pages = pc.pieces(pdf_bytes)
    images = {im["name"]: im["data"] for pg in pages for im in pg["images"] if im.get("name") and im.get("data")}
    if put_image:
        for name, data in sorted(images.items()):
            put_image(name, data)
    timing["read_seconds"] = round(time.monotonic() - t0, 2)

    meter = Meter(call)
    t1 = time.monotonic()
    usage: dict[str, Any] = {}
    try:
        labelled = lb.label(pdf_bytes, pages, provider=provider, cache_dir=cache_dir, call=meter, on_page=progress)
    finally:
        timing["label_seconds"] = round(time.monotonic() - t1, 2)
        usage = {"provider": provider.name, "model": provider.model, **meter.as_dict(),
                 "seconds": timing["label_seconds"]}
        if on_usage:
            on_usage(usage)
    failed = [lp["page"] for lp in labelled if (lp.get("meta") or {}).get("error")]
    if labelled and len(failed) == len(labelled):
        err = (labelled[0].get("meta") or {}).get("error") or "no answer"
        raise V2Unavailable(f"the model read none of the {len(labelled)} pages: {err[:200]}")

    t2 = time.monotonic()
    shown = [_for_assemble(pg) for pg in pages]
    worded, n_text = attach_words(pdf_bytes, shown)
    labels = [{k: v for k, v in lp.items() if k != "meta"} for lp in labelled]
    schema = assemble(shown, labels, metadata(meta, sha, page_count))
    timing["assemble_seconds"] = round(time.monotonic() - t2, 2)
    t3 = time.monotonic()
    # (today's figure checks run in the validate stage, on the stored document)
    report = verify(schema, shown, labels, pdf_bytes=pdf_bytes, figure_checks=False)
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
               "verify": report, "timing": timing, "usage": usage, "failed_pages": failed,
               "images": sorted(images)},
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
              images: dict[str, bytes] | None = None, pdf_bytes: bytes | None = None) -> tuple[dict[str, bytes], list[dict]]:
    """(the v2 web edition's files, where each PDF page is on it). The PDF goes to the renderer
    when it takes one (charts and diagrams placed from the PDF itself)."""
    import inspect

    from app.render import site, site_v2
    kw = {"pdf_bytes": pdf_bytes} if pdf_bytes is not None and \
        "pdf_bytes" in inspect.signature(site_v2.render_report_v2).parameters else {}
    files = site.render_report_v2(schema, theme=theme, disclaimer=disclaimer, logo_src=logo_src, images=images, **kw)
    return files, page_map(schema)


# ------------------------------------------------------------------ validate


def _sections_of(schema: dict) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for s in schema.get("sections") or []:
        for n in s.get("pages") or []:
            out.setdefault(n, []).append(s)
    return out


def review_items(schema: dict, artifact: dict | None) -> list:
    """The v2 checks' findings as Step 1 items (validation.Issue)."""
    from app.validation import Issue
    issues: list = []
    figures = schema.get("figures") or {}
    info = {p["page"]: p for p in schema.get("pages") or []}
    held = _sections_of(schema)

    # A chart value no text of the PDF prints was read off the picture: a person (or the AI
    # double-check) reads it again before it counts as checked.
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
                where = " / ".join(x for x in (f.get("row_label"), f.get("col_label")) if x)
                issues.append(Issue("low_confidence", "warning",
                                    "Chart value read from the chart's picture (no text in the PDF prints it): "
                                    f"read it again against the PDF{f' ({where})' if where else ''}.",
                                    fid, f["source"]["page"], f.get("section_id") or s.get("id"),
                                    f["source"].get("bbox"), actual=f.get("raw")))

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
        if row.get("title_ok") is False:
            issues.append(Issue("completeness", "warning",
                                f"Page {n}'s title as the AI read it isn't the PDF's text; the web page shows the "
                                "PDF's own words. Check the page's heading.", None, n, sid))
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
            issues.append(Issue("traceability", "blocking",
                                f"Chart on page {c['page']}: {len(wrong)} value(s) differ from the PDF's text "
                                f"(e.g. {wrong[0][:160]}).", None, c["page"], None))
    for n in ((artifact or {}).get("v2") or {}).get("failed_pages") or []:
        issues.append(Issue("completeness", "blocking",
                            f"The AI couldn't read page {n}; its text is on the web page without its structure. "
                            "Compare it with the PDF.", None, n, None))
    return issues


def picture_fids(schema: dict) -> list[str]:
    return sorted(k for k, f in (schema.get("figures") or {}).items()
                  if f.get("method") == "picture" and f.get("status", "active") == "active")


def validate_v2(schema: dict, pdf_bytes: bytes, artifact: dict, files: dict[str, bytes] | None, *,
                threshold: float, progress=None, reextract: bool = True) -> tuple[list, dict]:
    """(issues, summary) as validation.run_all gives them, for a v2 document."""
    from app import validation
    from app.v2.verify import v1_view
    view = v1_view(schema, {})            # the text-layer figures, as today's checks read a document
    issues, summary = validation.run_all(view, pdf_bytes, artifact, None, threshold=threshold,
                                         reextract=reextract, progress=progress)
    page: list = []
    if files is not None:
        # the web page shows every figure, picture-read chart values too, with the report's labels
        shown = {**view, "metadata": schema["metadata"], "figures": schema["figures"]}
        rendered = validation.check_bundle(shown, files)
        page = rendered + validation.check_text_on_site(view, pdf_bytes, files)
        now = {a["key"]: a for a in validation._agent_summary(
            shown, rendered, {}, {}, validation._page_counts(artifact, files), ran={"rendered_page": True})}
        summary["agents"] = [now["rendered_page"] if a["key"] == "rendered_page" else a
                             for a in summary.get("agents") or []]
    issues = validation.merge_figure_duplicates(issues + page + review_items(schema, artifact))
    pics = picture_fids(schema)
    # no check confirms a value read off a picture: until a person does, it counts as not confirmed
    summary["unconfirmed_fids"] = sorted(set(summary.get("unconfirmed_fids") or []) | set(pics))
    cons = dict(summary.get("consensus") or {"3+": 0, "2": 0, "1": 0, "0": 0})
    cons["0"] = cons.get("0", 0) + len(pics)
    summary["consensus"] = cons
    return issues, summary

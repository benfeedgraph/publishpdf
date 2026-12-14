"""The exact edition (app.editions "exact"): every PDF page shown exactly as printed.

Each page is drawn by render/pages.py, whole: its artwork as an image with the words lifted out,
and those words laid back over it as real HTML text where the PDF prints them (selectable,
searchable, copyable), its links working. Numbers keep the zero-discrepancy rule: a digit reaches
the HTML only as a figure, through data-fig; any other digit stays in the artwork, as printed.

A report of more than SPLIT_AFTER_PAGES pages is split into a web page per chapter, with the
site's sidebar. Chapters are runs of consecutive PDF pages, started (most reliable first) by:
  1. the PDF's own bookmarks (outline, top level);
  2. its contents page (the entries it links);
  3. the chapters the report's sections make (the web edition's own split, site_v2.chapters);
  4. else groups of GROUP_PAGES pages, each named by its first page's title.
Pages before the first chapter (a cover, a contents page) open the report on its home page.

The machine-readable copies (report.md, figures.json / .csv, a CSV per chart and table) and the
JSON-LD are the web edition's, made from the same report document.
"""

from __future__ import annotations

import copy
import html as _html
import re

from markupsafe import Markup

from app import slugs
from app.render import crawl_v2, site, site_v2
from app.render import pages as pages_mod
from app.render import theme as theming
from app.render.site import (ORIGIN_PLACEHOLDER, REPORT_TYPE_TITLE, WEB_CSS, disclaimer_html, page_css,
                             powered_by_html, report_base_path)
from app.v2 import docmeta

SPLIT_AFTER_PAGES = site_v2.SINGLE_PAGE_MAX_PAGES   # a report this long or shorter is one web page
GROUP_PAGES = 10                                    # pages per chapter when the PDF names none
OPENING_TITLE = "Cover"                             # the pages before the first chapter

EXACT_CSS = """
.exact .exact-pages{display:flex;flex-direction:column;gap:clamp(16px,2.4vw,28px);margin:0 auto;max-width:min(100%,1100px)}
.exact .exact-page{margin:0;scroll-margin-top:84px}
.exact .exact-page .part{border-radius:6px;box-shadow:0 0 0 1px var(--c-border),var(--shadow-2)}
.exact .exact-pn{margin:8px 2px 0;font-size:.78rem;color:var(--c-muted);text-align:right}
.exact .web-body.exact-body{padding-top:clamp(20px,3vw,36px)}
.exact .exact-head{margin:0 0 clamp(14px,2vw,22px)}
.exact .exact-head h1{margin:0;font-size:clamp(1.25rem,2.2vw,1.7rem)}
.exact .exact-actions{margin:10px 0 0;display:flex;gap:10px;flex-wrap:wrap}
@media (max-width:640px){.exact .exact-page .part{border-radius:3px}}
@media print{.exact .exact-page{break-after:page}.exact .exact-pn{display:none}}
"""


# ------------------------------------------------------------------ chapters


def _outline_starts(pdf_bytes: bytes | None, page_count: int) -> list[tuple[int, str]]:
    """(page, title) of the PDF's own top-level bookmarks."""
    if not pdf_bytes:
        return []
    try:
        import pymupdf
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
            toc = doc.get_toc()
    except Exception:  # noqa: BLE001 - no readable outline: the next source
        return []
    return [(pg, " ".join(str(title).split())) for lvl, title, pg in toc
            if lvl == 1 and isinstance(pg, int) and 1 <= pg <= page_count and str(title).strip()]


def _plain(label: str) -> str:
    """A contents entry's text without its markup (the menu marks its figures up)."""
    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", label or "")).split())


def _menu_starts(menu: list[dict]) -> list[tuple[int, str]]:
    return [(int(it["page"]), _plain(it.get("label") or "")) for it in menu or [] if it.get("page")]


def _section_starts(doc: dict) -> list[tuple[int, str]]:
    front = site_v2.front_section(doc)
    chs = site_v2.chapters(doc, front["id"] if front else None) or []
    by_id = {s["id"]: s for s in doc["sections"]}
    out = []
    for c in chs:
        pages = (by_id.get(c["start_id"]) or {}).get("pages") or []
        if pages:
            out.append((int(pages[0]), c["title"]))
    return out


def _group_starts(doc: dict, page_count: int) -> list[tuple[int, str]]:
    titles = {p["page"]: (p.get("title") or "").strip() for p in doc.get("pages") or []}
    out = []
    for first in range(1, page_count + 1, GROUP_PAGES):
        last = min(page_count, first + GROUP_PAGES - 1)
        out.append((first, titles.get(first) or f"Pages {first}–{last}"))
    return out


def _clean(starts: list[tuple[int, str]], page_count: int) -> list[tuple[int, str]]:
    """In page order, one per page (the first named), within the PDF, each with a title."""
    seen: set[int] = set()
    out = []
    for pg, title in sorted(starts, key=lambda x: x[0]):
        title = title.strip(" .·•▪◆–-")
        if not title or pg in seen or not 1 <= pg <= page_count:
            continue
        seen.add(pg)
        out.append((pg, title))
    return out


def chapter_starts(doc: dict, pdf_bytes: bytes | None, menu: list[dict], page_count: int) -> tuple[list[tuple[int, str]], str]:
    """(page, title) of each chapter's first page, and where they came from: 'outline',
    'contents', 'sections' or 'pages'. Every source needs two chapters at least to be used."""
    got, source = _raw_starts(doc, pdf_bytes, menu, page_count)
    return _named(doc, got, page_count), source


def _raw_starts(doc: dict, pdf_bytes: bytes | None, menu: list[dict], page_count: int) -> tuple[list[tuple[int, str]], str]:
    """chapter_starts with the titles as the source gives them (an outline's "001" too)."""
    for source, starts in (("outline", lambda: _outline_starts(pdf_bytes, page_count)),
                           ("contents", lambda: _menu_starts(menu)),
                           ("sections", lambda: _section_starts(doc))):
        got = _clean(starts(), page_count)
        if len(got) >= 2:
            return got, source
    return _clean(_group_starts(doc, page_count), page_count), "pages"


NAMED_MARK = "~exact"        # in chapter_names: this edition's chapters have been through naming once
CHAPTER_TEXT_CHARS = 1200


def chapter_key(first_page: int) -> str:
    """chapter_names' key for the exact edition's chapter that starts on this PDF page."""
    return f"page:{first_page}"


def chapters_to_name(schema: dict, pdf_bytes: bytes, menu: list[dict]) -> list[dict]:
    """[{id, text}] for each of this edition's chapters whose title names nothing (an outline's
    "001", a divider's number), with what its first pages print, for app.v2.build.name_chapters.
    None when the report is one web page."""
    import pymupdf
    doc = site_v2.normalise(schema)
    page_count = (schema.get("metadata", {}).get("source_pdf") or {}).get("page_count") or len(schema.get("pages") or [])
    if page_count <= SPLIT_AFTER_PAGES:
        return []
    starts, _ = _raw_starts(doc, pdf_bytes, menu, page_count)
    if len(starts) < 2:
        return []
    out = []
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
        for k, (first, title) in enumerate(starts):
            if not site_v2.weak_name(title):
                continue
            last = (starts[k + 1][0] - 1) if k + 1 < len(starts) else page_count
            lines = []
            if (pn := site_v2.page_name(doc, first)):
                lines.append(f"Page title: {pn}")
            for p in range(first, min(last, first + 2) + 1):
                if 1 <= p <= pdf.page_count:
                    lines.append(" ".join(pdf[p - 1].get_text("text").split()))
            text = "\n".join(x for x in lines if x)[:CHAPTER_TEXT_CHARS].strip()
            if text:
                out.append({"id": chapter_key(first), "text": text})
    return out


def _named(doc: dict, starts: list[tuple[int, str]], page_count: int) -> list[tuple[int, str]]:
    """Each chapter with a title that names something: one that names nothing (an outline's
    "001", a divider's number) takes the name written for this chapter (chapter_names, keyed by
    chapter_key), else the name written for the section starting there, else the first heading in the chapter that names something, else the PDF
    page's own title; otherwise it stays as it is."""
    secs = [s for s in doc.get("sections") or [] if s.get("first_page")]
    out = []
    for k, (first, title) in enumerate(starts):
        if site_v2.weak_name(title):
            last = (starts[k + 1][0] - 1) if k + 1 < len(starts) else page_count
            inside = [x for x in secs if first <= int(x["first_page"]) <= last]
            got = (doc.get("chapter_names") or {}).get(chapter_key(first))
            better = (" ".join(got.split()) if isinstance(got, str) and got.strip() else None) \
                or next((n for x in inside if int(x["first_page"]) == first
                           for n in [site_v2.chapter_name(doc, x)] if n), None) \
                or next((x["heading_plain"] for x in inside if not site_v2.weak_name(x.get("heading_plain"))), None) \
                or next((n for x in inside for n in [site_v2.chapter_name(doc, x)] if n), None) \
                or site_v2.page_name(doc, first)
            title = better or title
        out.append((first, title))
    return out


def chapters(doc: dict, pdf_bytes: bytes | None, menu: list[dict], page_count: int) -> list[dict] | None:
    """The report's web pages: [{slug, title, pages: [first..last]}], the first one the home page
    (slug ""); None for one web page (a short report, or one with fewer than two chapters)."""
    if page_count <= SPLIT_AFTER_PAGES:
        return None
    starts, _ = chapter_starts(doc, pdf_bytes, menu, page_count)
    if len(starts) < 2:
        return None
    if starts[0][0] > 1:
        starts = [(1, OPENING_TITLE)] + starts
    used = set(site_v2.RESERVED) | {"pages", "fonts", "data", "images", "index"}
    out = []
    for k, (first, title) in enumerate(starts):
        last = (starts[k + 1][0] - 1) if k + 1 < len(starts) else page_count
        if k == 0:
            slug = ""
        else:
            base_slug = slugs.slugify(title) or "chapter"
            slug, n = base_slug, 2
            while slug in used:
                slug, n = f"{base_slug}-{n}", n + 1
            used.add(slug)
        out.append({"slug": slug, "title": title, "pages": list(range(first, last + 1))})
    return out


# ------------------------------------------------------------------ drawing


def page_figures(schema: dict) -> dict:
    """What render/pages.py reads: the figures set in the PDF's text (a value read off a picture
    is printed in the artwork, never re-set as text)."""
    figs = {k: f for k, f in (schema.get("figures") or {}).items()
            if f.get("method", "text_layer") in ("text_layer", "ocr") and (f.get("source") or {}).get("bbox")}
    return {"figures": figs, "sections": []}


def draw_pages(schema: dict, pdf_bytes: bytes, *, progress=None, max_pages: int | None = None,
               pdf_page_sink=None) -> tuple[list[dict], dict[str, bytes], list[dict]]:
    """(each page drawn whole, its artwork files, the contents pages' entries): render/pages.py."""
    methods = {int(p["page"]): ("ocr" if p.get("method") == "ocr" else "text_layer") for p in schema.get("pages") or []}
    return pages_mod.render_pages(page_figures(schema), pdf_bytes, page_methods=methods, progress=progress,
                                  max_pages=max_pages, pdf_page_sink=pdf_page_sink, whole=True)


def drawing_key(schema: dict, pdf_sha: str) -> str:
    """What the drawn pages depend on: the PDF, the figures set as text, how each page is read,
    and this build of the app. Never the design: a design change reuses the drawing."""
    import hashlib
    import json
    from app.code_version import code_version
    figs = page_figures(schema)["figures"]
    keep = {k: [f.get("raw"), f.get("kind"), f.get("value"), f.get("iso"), f.get("status"), f.get("sub"), f.get("sup"),
                (f.get("source") or {}).get("bbox"), (f.get("source") or {}).get("page"),
                len((f.get("source") or {}).get("parts") or [])] for k, f in figs.items()}
    methods = {str(p.get("page")): p.get("method") for p in schema.get("pages") or []}
    blob = json.dumps({"pdf": pdf_sha, "figs": keep, "methods": methods, "code": code_version()}, sort_keys=True,
                      default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


_PAGE_LINK = re.compile(r'href="#p(\d+)"')


def _relink(html: str, here: str, page_file: dict[int, str], href) -> str:
    """A link to another PDF page goes to the web page that shows it."""
    def go(m: re.Match) -> str:
        n = int(m.group(1))
        target = page_file.get(n)
        if target is None or target == here:
            return m.group(0)
        return f'href="{href(target)}#p{n}"'
    return _PAGE_LINK.sub(go, html)


def _sections_on(doc: dict, pages: set[int]) -> list[dict]:
    """The sections that start on these pages (a section is described where it starts)."""
    out = []
    for s in doc["sections"]:
        ps = s.get("pages") or []
        if ps and ps[0] in pages:
            out.append(s)
    return out


def render_report_exact(schema: dict, *, theme: dict, disclaimer: str | None = None, logo_src: str | None = None,
                        pdf_bytes: bytes, locked: dict | None = None, progress=None, max_pages: int | None = None,
                        drawn: tuple[list[dict], dict[str, bytes], list[dict]] | None = None) -> dict[str, bytes]:
    """All files of the exact edition of one v2 report version, keyed by path relative to the site
    root (as site_v2.render_report_v2). `drawn`: the pages already drawn (draw_pages) — the drawing
    is the same in every design, so a design change can reuse it. `locked`: a free-trial build's
    locked pages (app.trial), named after the last page."""
    doc = site_v2.normalise(copy.deepcopy(schema))
    m = doc["metadata"]
    m["period"] = m.get("period") or "fy"
    if not m.get("period_label"):
        fy = m.get("fiscal_year_label") or f"FY{m['fiscal_year']}"
        m["period_label"] = fy if m.get("period") in (None, "fy") else f"{m['period'].upper()} {fy}"
    base = report_base_path(m)
    prefix = base.lstrip("/")
    href = lambda rel: f"{ORIGIN_PLACEHOLDER}{base}{rel}"  # noqa: E731
    figures = doc["figures"]
    named = docmeta.name(m)
    title = f"{named} · {m['company']}" if named else m["company"]
    allowed = crawl_v2.labels(doc)

    parts, art, menu = drawn if drawn is not None else draw_pages(schema, pdf_bytes, progress=progress,
                                                                   max_pages=max_pages)
    parts = sorted(parts, key=lambda p: p["n"])
    # every page is drawn whole, so the pages drawn are the PDF's (a trial build's: its first pages)
    page_count = parts[-1]["n"] if parts else int((m.get("source_pdf") or {}).get("page_count") or 0)
    chs = chapters(doc, pdf_bytes, menu, page_count)
    if not chs:
        chs = [{"slug": "", "title": named or m["company"], "pages": list(range(1, page_count + 1))}]
        nav = None
    else:
        nav = [{"slug": c["slug"], "title": c["title"], "href": href(c["slug"] + "/" if c["slug"] else "")}
               for c in chs]
    page_file = {n: (c["slug"] + "/" if c["slug"] else "") for c in chs for n in c["pages"]}
    by_page = {p["n"]: p for p in parts}
    # each section's anchor where it starts (#<slug>), on its first page
    anchors: dict[int, list[str]] = {}
    for s in doc["sections"]:
        ps = s.get("pages") or []
        if ps and s.get("slug"):
            anchors.setdefault(int(ps[0]), []).append(s["slug"])

    css = Markup(page_css(theme) + WEB_CSS + "}" + site_v2.chart_vars(theme) + site_v2.V2_CSS
                 + (site_v2.LOCKED_CSS if locked else "") + pages_mod.fonts_css(href) + EXACT_CSS)
    common = dict(
        m=m, figures=figures, theme=theme, css=css, company=m["company"],
        report_type_label=REPORT_TYPE_TITLE[m["report_type"]], origin=ORIGIN_PLACEHOLDER, base_path=href(""),
        hero_title=named or None, hero_kind=docmeta.kind_shown(m, REPORT_TYPE_TITLE),
        pdf_href=href("source.pdf"), disclaimer_html=Markup(disclaimer_html(disclaimer)), logo_src=logo_src,
        powered_by=powered_by_html(theme), fonts_href=theming.google_fonts_href(theme),
        downloads=[{"href": href("report.md"), "title": "Markdown"}, {"href": href("figures.json"), "title": "Figures (JSON)"},
                   {"href": href("figures.csv"), "title": "Figures (CSV)"}],
        alternates=[{"type": "text/markdown", "href": href("report.md"), "title": "Markdown version"},
                    {"type": "application/json", "href": href("figures.json"), "title": "Figures as JSON"},
                    {"type": "text/csv", "href": href("figures.csv"), "title": "Figures as CSV"}],
        locked=locked, upgrade_href=site_v2.upgrade_href() if locked else None, nav=nav,
    )
    tmpl = site._ENV.get_template("exact.html")
    files: dict[str, bytes] = {}
    used: set[str] = set()
    for i, c in enumerate(chs):
        here = page_file[c["pages"][0]] if c["pages"] else ""
        shown = []
        for n in c["pages"]:
            p = by_page.get(n)
            if p is None:
                continue
            shown.append({**p, "html": Markup(_relink(p["html"], here, page_file, href)),
                          "anchors": anchors.get(n, [])})
        secs = _sections_on(doc, set(c["pages"]))
        home = i == 0
        name = crawl_v2.whole(c["title"], allowed) or crawl_v2.safe(c["title"], allowed)
        ptitle = title if home or not name else f"{name} · {title}"
        desc = crawl_v2.describe(secs or doc["sections"][:1], doc, used,
                                 more=[n_["title"] for n_ in (nav or [])] if home else ())
        url = href(here)
        files[prefix + here + "index.html"] = tmpl.render(
            **common, home=home, current=c, parts=shown,
            prev=(nav[i - 1] if nav and i > 0 else None), next=(nav[i + 1] if nav and i + 1 < len(chs) else None),
            last=i + 1 == len(chs), page_title=ptitle, canonical_path=base + here, description=desc,
            jsonld=Markup(crawl_v2.jsonld(doc, base, url, ptitle, desc, secs))).encode()
    for k in [k for k in files if k.endswith(".html")]:
        files[k] = site._with_emphasis_css(files[k], theme)
    files.update({prefix + k: v for k, v in art.items() if not k.endswith("-print.webp")})
    files.update({prefix + k: v for k, v in pages_mod.font_files().items()})
    files[prefix + "report.md"] = site_v2.render_markdown_v2(doc, base).encode()
    js, cs = site_v2.figures_v2(doc, base)
    files[prefix + "figures.json"] = js.encode()
    files[prefix + "figures.csv"] = cs.encode()
    for s in doc["sections"]:
        for b in s["blocks"]:
            if b["type"] in ("chart", "table"):
                files[prefix + f"data/{b['id']}.csv"] = site_v2.block_csv(b, figures).encode()
    return crawl_v2.finish(files, base)     # a Dataset points at the anchor of the PDF page it is on


def page_map(schema: dict) -> list[dict]:
    """Where each PDF page is on the exact edition: every page is shown, as printed."""
    from app.v2 import build as v2build
    out = v2build.page_map(schema)
    for row in out:
        if row["shown"] == "none":
            row["shown"] = "text"
    return out


def section_files(schema: dict, files: dict[str, bytes], pdf_bytes: bytes | None = None) -> dict[str, str]:
    """Which built web page holds each section's first page (as render_report_exact lays it out)."""
    doc = site_v2.normalise(schema)
    base = site.report_base_path(doc["metadata"]).lstrip("/")
    page_file = page_files(schema, files)
    out = {}
    for s in doc["sections"]:
        ps = s.get("pages") or []
        f = page_file.get(int(ps[0])) if ps else None
        out[s["id"]] = f or base + "index.html"
    return {sid: f for sid, f in out.items() if f in files}


_PAGE_ID = re.compile(r'<figure class="exact-page" id="p(\d+)"')


def page_files(schema: dict, files: dict[str, bytes]) -> dict[int, str]:
    """Which built web page shows each PDF page, read from the pages themselves."""
    doc_base = site.report_base_path(site_v2.normalise(schema)["metadata"]).lstrip("/")
    out: dict[int, str] = {}
    for name, data in files.items():
        if name.startswith(doc_base) and name.endswith(".html"):
            for n in _PAGE_ID.findall(data.decode("utf-8", "replace")):
                out.setdefault(int(n), name)
    return out

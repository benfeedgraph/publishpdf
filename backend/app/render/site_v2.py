"""The v2 web edition: a v2 report document drawn with the site's templates.

The v2 report document (~/Desktop/pp/v2/SPEC.md, "v2 report document") is a list of sections, one
per topic, each over consecutive PDF pages, each a list of typed blocks: heading, paragraph (with
its role), list, table (with page groups), chart (its data), diagram, image, kpi_tiles. Every digit
is a figure in `figures`, shown through _macros.fig() as its exact printed string.

This module draws that document, with nothing cut out of the PDF's pages:
  - one <section> per topic, its heading the page's own title; a quiet "Page N" marker and an
    #pN anchor where each PDF page starts (inside a joined paragraph, an anchor only);
  - tables as one <table>, a <tbody> per page group with the header rows repeated at its top;
  - charts drawn as SVG from their data (charts_svg), with a values table;
  - diagrams as ordered steps or boxes, images from the PDF's own files, KPI tiles;
  - a long report as one web page per section (a section is never split over two pages), each
    with its title, description, canonical address and JSON-LD (WebPage, Report, and a Dataset
    for every chart and table, pointing at that block on that page), plus report.md (charts as
    fenced `chart` data blocks), a CSV per chart and table, and figures.json / figures.csv.

The site shell (header, footer, sidebar, hero, theme) is the one the current web edition uses.
"""

from __future__ import annotations

import copy
import csv
import io
import json
import logging
import re

from markupsafe import Markup

from app.render import charts_svg
from app.render import site
from app.render.site import (ORIGIN_PLACEHOLDER, REPORT_TYPE_LABEL, REPORT_TYPE_TITLE, WEB_CSS, disclaimer_html,
                             page_css, powered_by_html, report_base_path)
from app.render import theme as theming

log = logging.getLogger(__name__)

# A report of at most this many PDF pages is one web page; a longer one has a page per section.
SINGLE_PAGE_MAX_PAGES = 6
PARA_ROLES = ("paragraph", "note", "footnote", "caption", "quote", "disclaimer", "label")
STEP_KINDS = ("process_steps", "flowchart", "timeline", "value_chain", "cycle")
SHOWN_NOWHERE = ("header_footer", "decoration")
# names the bundle uses itself: a section's page never takes one
RESERVED = {"data", "images", "report", "source", "figures", "fonts", "index"}
GALLERY_KINDS = ("logo", "icon", "product_photo", "photo", "illustration", "qr_code", "other_image")


# ------------------------------------------------------------------ the document, made regular
#
# The renderer reads the document assemble.py writes (app/v2/assemble.py): text as elements
# {"runs", "ids"}; a `page_marker` block where each page starts (`again`: the page began in the
# section before); a paragraph's `breaks` [{"at", "page"}] where it carries on over a page; a list
# item's, a table page group's or a chart note's `page_start` where a page starts inside them;
# chart `categories` and `series` entries with points naming them by index and their value by
# `figure`; image blocks with the PDF's own picture files in `images`. normalise() turns all of it
# into one shape for the templates (and, leniently, also takes plain runs, label-named points,
# tables without page groups and documents without page markers).


def _runs(x) -> list[dict]:
    return charts_svg.as_runs(x)


def _plain(runs, figures: dict) -> str:
    return charts_svg.plain(runs, figures)


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:60].rstrip("-") or "section"


def _page_of(b: dict) -> int | None:
    return (b.get("source") or {}).get("page")


def _start_page(x: dict) -> int | None:
    """The page that starts at this item, group or note (assemble's `page_start` marker)."""
    ps = x.get("page_start")
    return ps.get("page") if isinstance(ps, dict) else ps if isinstance(ps, int) else None


def bundle_path(key: str | None) -> str | None:
    """Where one of the PDF's own picture files sits in the report's bundle."""
    if not key:
        return None
    key = str(key).lstrip("/")
    return key if key.startswith("images/") else "images/" + key.rsplit("/", 1)[-1]


def _pics(x: dict, alt: str = "") -> list[dict]:
    """The PDF's own pictures an element carries (a logo in a card, an icon on a tile)."""
    out = []
    for im in x.get("images") or []:
        f = im.get("file") if isinstance(im, dict) else im
        if f:
            out.append({"file": bundle_path(f), "key": f, "alt": alt})
    return out


def _list_tree(items: list[dict], page: int | None) -> list[dict]:
    """A list's items (each with its level, 1 = top) as nested items."""
    root: list[dict] = []
    stack: list[tuple[int, list]] = [(0, root)]
    for it in items or []:
        lvl = max(1, int(it.get("level") or 1))
        node = {"runs": _runs(it.get("runs") if "runs" in it else it), "page": it.get("page") or _page_of(it) or page,
                "start": _start_page(it), "anchor": None, "children": [], "ordered": bool(it.get("ordered")),
                "marker": _runs(it.get("marker")), "pics": _pics(it)}
        while len(stack) > 1 and stack[-1][0] >= lvl:
            stack.pop()
        stack[-1][1].append(node)
        stack.append((lvl, node["children"]))
    return root


def _flat(tree: list[dict]):
    for n in tree:
        yield n
        yield from _flat(n["children"])


def _cell(c) -> dict:
    if isinstance(c, dict):
        return {"runs": _runs(c.get("runs")), "colspan": int(c.get("colspan") or 1), "pics": _pics(c)}
    return {"runs": _runs(c), "colspan": 1, "pics": []}


def _table(b: dict) -> dict:
    groups = b.get("page_groups")
    if not groups:          # (a table on one page: one group)
        groups = [{"page": _page_of(b), "header_rows": b.get("header_rows") or [], "rows": b.get("rows") or []}]
    out = []
    for g in groups:
        rows = []
        for r in g.get("rows") or []:
            cells = r.get("cells") if isinstance(r, dict) else r
            label = _runs(r["label"]) if isinstance(r, dict) and r.get("label") is not None else None
            rows.append({"label": label, "cells": [_cell(c) for c in cells or []]})
        out.append({"page": g.get("page"), "start": _start_page(g),
                    "header_rows": [[_cell(c) for c in (r.get("cells") if isinstance(r, dict) else r) or []]
                                    for r in g.get("header_rows") or []],
                    "rows": rows, "caption": _runs(g.get("caption")),
                    "notes": [_runs(n) for n in g.get("notes") or []], "anchor": None, "marker": False})
    width = int(b.get("columns") or 0) if isinstance(b.get("columns"), int) else 0
    for g in out:
        for r in g["header_rows"]:
            width = max(width, sum(c["colspan"] for c in r))
        for r in g["rows"]:
            width = max(width, (1 if r["label"] is not None else 0) + sum(c["colspan"] for c in r["cells"]))
    for g in out:
        # a header row narrower than the table (no cell over the row names) starts with an empty corner
        g["header_rows"] = [{"pad": width - sum(c["colspan"] for c in r), "cells": r} for r in g["header_rows"]]
    b["page_groups"] = out
    b["ncols"] = max(width, 1)
    b["row_headers"] = b.get("row_headers", True)
    # the caption: the table's own, else its first page's (a caption printed again over a later
    # page's part is shown at that part)
    b["caption"] = _runs(b.get("caption")) or (out[0]["caption"] if out else [])
    if out and not _runs(b.get("caption")):
        out[0]["caption"] = []
    # a unit the PDF prints is text (runs); a unit name worked out for the figures ("crore") is only
    # the table's data-unit, never a line of text the PDF doesn't print
    unit = b.get("unit")
    b["data_unit"] = unit if isinstance(unit, str) else ""
    b["unit"] = _runs(unit) if not isinstance(unit, str) else []
    return b


def _node(n) -> dict:
    if not isinstance(n, dict):
        n = {"runs": n}
    return {"id": n.get("id"), "index": n.get("index"), "title": _runs(n.get("title")),
            "runs": _runs(n.get("runs") if "runs" in n else n.get("text")),
            "items": [_runs(i) for i in n.get("items") or []], "level": int(n.get("level") or 1), "pics": _pics(n)}


def _diagram(b: dict) -> dict:
    kind = b.get("diagram_kind") or "other_diagram"
    nodes = [_node(n) for n in b.get("nodes") or []]
    b["nodes"] = nodes
    if kind in STEP_KINDS:
        b["layout"] = "steps"
    elif kind == "org_chart" and len({n["level"] for n in nodes}) > 1:
        b["layout"] = "tree"
        b["tree"] = _list_tree([{"runs": n["runs"] or n["title"], "level": n["level"]} for n in nodes], None)
    else:
        b["layout"] = "boxes"

    def find(ref):
        for k, n in enumerate(nodes):
            if ref is not None and (ref == n["id"] or ref == n["index"]):
                return k
        return ref if isinstance(ref, int) and not isinstance(ref, bool) and 0 <= ref < len(nodes) else None
    edges = []
    for e in b.get("edges") or []:
        if not isinstance(e, dict):
            continue
        a, z = find(e.get("from")), find(e.get("to"))
        if a is not None and z is not None:
            edges.append({"a": a, "z": z, "from": nodes[a]["title"] or nodes[a]["runs"],
                          "to": nodes[z]["title"] or nodes[z]["runs"], "label": _runs(e.get("label"))})
    # connections are listed in words where the order of the steps doesn't already say them: a
    # labelled connection, or one that isn't simply "this step to the next"
    chain = b["layout"] == "steps" and all(e["z"] == e["a"] + 1 or (kind == "cycle" and e["z"] == 0) for e in edges)
    b["edge_list"] = edges if edges and (any(e["label"] for e in edges) or not chain) else []
    b["title"] = _runs(b.get("title"))
    b["texts"] = [_runs(t) for t in b.get("texts") or []]
    return b


def _chart(b: dict, figures: dict) -> dict:
    b["title"] = _runs(b.get("title"))
    b["unit"] = _runs(b.get("unit"))
    unit, title = _plain(b["unit"], figures), _plain(b["title"], figures)
    b["unit_shown"] = bool(unit) and unit not in title
    b["notes"] = [{"runs": _runs(n), "start": _start_page(n) if isinstance(n, dict) else None, "anchor": None}
                  for n in b.get("notes") or []]
    b["texts"] = [_runs(t) for t in b.get("texts") or []]
    pics = _pics(b)
    key = b.get("image") or b.get("file") or (pics[0]["key"] if pics else None)
    b["image_key"] = key
    b["image"] = bundle_path(key)
    return b


def _image(b: dict, figures: dict) -> dict:
    b["caption"] = _runs(b.get("caption"))
    b["overlay"] = [_runs(o) for o in b.get("overlay") or []]
    b["alt"] = b.get("alt") or _plain(b["caption"], figures)
    files = _pics(b, b["alt"])
    if not files and (b.get("file") or b.get("image")):
        k = b.get("file") or b.get("image")
        files = [{"file": bundle_path(k), "key": k, "alt": b["alt"]}]
    b["files"] = files
    return b


def normalise(doc: dict) -> dict:
    """A copy of the document with every block in one regular shape, ids, slugs and each
    section's reading plan (where its page markers and anchors go)."""
    doc = copy.deepcopy(doc)
    figures = doc.setdefault("figures", {})
    for fid, f in figures.items():
        f.setdefault("id", fid)
        f.setdefault("status", "active")
        if not f.get("kind"):
            f["kind"] = "number" if f.get("value") not in (None, "") else "identifier"
    used: set[str] = set(RESERVED)
    n_block = 0
    anchored: set[int] = set()
    for si, s in enumerate(doc.get("sections") or []):
        s.setdefault("id", f"s{si + 1}")
        s["heading"] = _runs(s.get("heading"))
        s["heading_plain"] = _plain(s["heading"], figures)
        slug = _slugify(s.get("slug") or s["heading_plain"] or s["id"])
        base_slug, k = slug, 2
        while slug in used:
            slug = f"{base_slug}-{k}"
            k += 1
        used.add(slug)
        s["slug"] = slug
        blocks = []
        for b in s.get("blocks") or []:
            t = b.get("type")
            if t in SHOWN_NOWHERE:
                continue
            n_block += 1
            b.setdefault("id", f"b{n_block}")
            if t in PARA_ROLES or t == "other":
                b["role"], b["type"] = (t if t in PARA_ROLES else "paragraph"), "paragraph"
            t = b["type"]
            if t == "page_marker":
                b["title"] = _runs(b.get("title"))
            elif t == "paragraph":
                b["role"] = b.get("role") if b.get("role") in PARA_ROLES else "paragraph"
                runs = _runs(b.get("runs"))
                for br in sorted(b.get("breaks") or [], key=lambda x: -int(x.get("at") or 0)):
                    if br.get("page"):
                        at = int(br.get("at") or 0)
                        runs = runs[:at] + [{"pa": int(br["page"])}] + runs[at:]
                b["runs"] = runs
                b["pics"] = _pics(b)
            elif t == "heading":
                b["runs"] = _runs(b.get("runs"))
                b["level"] = int(b.get("level") or 2)
            elif t == "list":
                b["tree"] = _list_tree(b.get("items") or [], _page_of(b))
                b["start"] = int(b.get("start") or 1)
                b["marked"] = any(n["marker"] for n in _flat(b["tree"]))
            elif t == "table":
                _table(b)
            elif t == "chart":
                _chart(b, figures)
            elif t == "diagram":
                _diagram(b)
            elif t == "image":
                _image(b, figures)
                if not b["files"] and not b["caption"]:
                    continue
            elif t == "kpi_tiles":
                b["tiles"] = [{"value": _runs(x.get("value")), "label": _runs(x.get("label")),
                               "change": _runs(x.get("change")), "pics": _pics(x)} for x in b.get("tiles") or []]
            else:
                log.warning("v2 render: block type %r is not drawn (%s)", b.get("type"), b["id"])
                continue
            blocks.append(b)
        s["blocks"] = blocks
        pages = s.get("pages") or sorted({p for p in (_page_of(b) for b in blocks) if p})
        s["pages"] = pages
        s["first_page"] = pages[0] if pages else None
        _plan(s, anchored)
    return doc


def _plan(s: dict, anchored: set[int]) -> None:
    """Where each PDF page starts in the section, in reading order: a quiet marker block (the
    document's page_marker, or where the first block of a page stands), a marker row at the top of
    a table's page group, an anchor on a list item, inside a joined paragraph or before a chart's
    note. Each page's #pN anchor is set once in the whole document, where the page starts (a page
    that began in the section before shows its marker again without one)."""
    blocks = s["blocks"]
    explicit = any(b["type"] == "page_marker" for b in blocks)
    seen: set[int] = set()
    inline: set[int] = set()
    items: list[dict] = []

    def claim(p) -> bool:
        """The page's anchor goes here (its first start in the document)."""
        if not p or p in anchored:
            return False
        anchored.add(p)
        return True

    # the section's first page: its marker stands over the section's heading
    first = s["first_page"]
    head = None
    if explicit and blocks and blocks[0]["type"] == "page_marker":
        mk = blocks[0]
        head = {"page": mk.get("page"), "anchor": claim(mk.get("page")) and not mk.get("again"), "title": mk["title"]}
        if mk.get("again") and head["anchor"] is False:
            pass
        blocks = blocks[1:]
    elif first:
        head = {"page": first, "anchor": claim(first), "title": []}
    s["head_marker"] = head
    if head:
        seen.add(head["page"])

    def new(p) -> bool:
        return bool(p) and p not in seen

    for b in blocks:
        if b["type"] == "page_marker":
            p = b.get("page")
            if p and p not in seen:
                seen.add(p)
                items.append({"b": None, "marker": p, "anchor": claim(p) and not b.get("again"), "title": b["title"],
                              "page": p})
            continue
        bp = _page_of(b)
        marker = None
        if not explicit and new(bp) and b["type"] != "table":
            marker = bp
            seen.add(bp)
        if b["type"] == "table":
            for gi, g in enumerate(b["page_groups"]):
                p = g["start"] or (g["page"] if not explicit else None)
                if gi == 0 and not explicit and new(g["page"]):
                    marker = g["page"]
                    seen.add(g["page"])
                elif p and new(p):
                    g["marker"] = True
                    g["anchor"] = p if claim(p) else None
                    seen.add(p)
        elif b["type"] == "list":
            for k, it in enumerate(_flat(b["tree"])):
                p = it["start"] or (it["page"] if not explicit else None)
                if p and new(p):
                    if k == 0 and not explicit and marker is None:
                        marker = p
                    else:
                        it["anchor"] = p if claim(p) else None
                    seen.add(p)
        elif b["type"] == "paragraph":
            keep = []
            for r in b["runs"]:
                if "pa" in r:
                    if new(r["pa"]) and claim(r["pa"]):
                        inline.add(r["pa"])
                        keep.append(r)
                    seen.add(r["pa"])
                    continue
                keep.append(r)
            b["runs"] = keep
        elif b["type"] == "chart":
            for nt in b["notes"]:
                if nt["start"] and new(nt["start"]):
                    nt["anchor"] = nt["start"] if claim(nt["start"]) else None
                    seen.add(nt["start"])
        items.append({"b": b, "marker": marker, "anchor": bool(marker) and claim(marker), "title": [], "page": bp})
    # pages of the section that start nowhere above (a page of pictures only): their markers, in order
    for p in s["pages"]:
        if p in seen:
            continue
        at = next((k for k, it in enumerate(items) if it["page"] and it["page"] > p), len(items))
        items.insert(at, {"b": None, "marker": p, "anchor": claim(p), "title": [], "page": p})
        seen.add(p)
    # consecutive pictures on one page (a row of logos, a strip of photos) are one gallery
    out: list[dict] = []
    for it in items:
        b = it["b"]
        prev = out[-1] if out else None
        if (b and b["type"] == "image" and not it["marker"] and prev and prev["b"] and prev["page"] == it["page"]
                and prev["b"]["type"] == "image" and b.get("image_kind") in GALLERY_KINDS
                and prev["b"].get("image_kind") == b.get("image_kind") and not b["caption"] and not prev["b"]["caption"]):
            prev.setdefault("gallery", [prev["b"]]).append(b)
            continue
        out.append(it)
    s["plan"] = out
    s["inline_pages"] = sorted(inline)


def content_blocks(s: dict) -> list[dict]:
    return [b for b in s["blocks"] if b["type"] not in ("heading", "page_marker")]


# ------------------------------------------------------------------ chapters (web pages)


def chapters(doc: dict, front_id: str | None) -> list[dict] | None:
    """Web pages of whole sections, for a long report: a page per section, a section with nothing
    under its title (a divider) opening the page of the section after it. None: one web page."""
    secs = [s for s in doc["sections"] if s["id"] != front_id]
    pages = (doc.get("metadata", {}).get("source_pdf") or {}).get("page_count") or \
        max([p for s in doc["sections"] for p in s["pages"]] or [0])
    if pages <= SINGLE_PAGE_MAX_PAGES or len(secs) < 2:
        return None
    out: list[dict] = []
    pending: list[dict] = []
    for s in secs:
        pending.append(s)
        if not content_blocks(s):
            continue
        out.append({"slug": pending[0]["slug"], "title": _title_of(pending[0]),
                    "section_ids": [x["id"] for x in pending], "start_id": pending[0]["id"]})
        pending = []
    if pending:
        if out:
            out[-1]["section_ids"] += [x["id"] for x in pending]
        else:
            out.append({"slug": pending[0]["slug"], "title": _title_of(pending[0]),
                        "section_ids": [x["id"] for x in pending], "start_id": pending[0]["id"]})
    return out


def _title_of(s: dict) -> str:
    """A section's name in the contents: its heading, or (a topic with no title of its own) the
    page it starts on."""
    return s["heading_plain"] or (f"Page {s['first_page']}" if s.get("first_page") else s["slug"])


def front_section(doc: dict) -> dict | None:
    """The cover's section (the first section, on a page the document calls a cover): shown in
    the hero and on the home page, never a page of its own."""
    secs = doc.get("sections") or []
    if not secs:
        return None
    roles = {p.get("page"): p.get("page_role") for p in doc.get("pages") or []}
    s = secs[0]
    if s.get("role") == "cover" or roles.get(s["first_page"]) == "cover":
        return s
    return None


# ------------------------------------------------------------------ crawlability


def excerpt(s: dict, figures: dict, max_chars: int = 155) -> str:
    """A section's first words for its meta description: its first paragraph's text up to its
    first figure (digit-free, as the current site's descriptions)."""
    for b in s["blocks"]:
        rs = b.get("runs") if b["type"] == "paragraph" else (b["tree"][0]["runs"] if b["type"] == "list" and b["tree"] else None)
        if not rs:
            continue
        text = ""
        for r in rs:
            if "f" in r:
                break
            text += r.get("t", "")
        text = " ".join(text.split()).strip(" ,;:")
        if len(text) >= 40:
            return text if len(text) <= max_chars else text[:max_chars].rsplit(" ", 1)[0] + "…"
    return ""


def dataset_name(b: dict, s: dict, figures: dict) -> str:
    if b["type"] == "chart":
        return _plain(b["title"], figures) or s["heading_plain"] or "Chart"
    return _plain(b.get("caption"), figures) or s["heading_plain"] or "Table"


def jsonld(doc: dict, base: str, page_url: str, page_name: str, description: str, secs: list[dict]) -> str:
    m = doc["metadata"]
    figures = doc["figures"]
    O = ORIGIN_PLACEHOLDER
    report_id = f"{O}{base}#report"
    graph = [
        {"@type": "Organization", "@id": f"{O}/#org", "name": m["company"], "url": f"{O}/"},
        {"@type": "Report", "@id": report_id,
         "name": f"{m['company']} {m.get('period_label', '')} {REPORT_TYPE_TITLE[m['report_type']]}".replace("  ", " "),
         "url": f"{O}{base}", "inLanguage": "en", "publisher": {"@id": f"{O}/#org"}, "about": {"@id": f"{O}/#org"},
         "isBasedOn": f"{O}{base}source.pdf",
         "encoding": [{"@type": "MediaObject", "encodingFormat": "application/pdf", "contentUrl": f"{O}{base}source.pdf"}]},
        {"@type": "WebPage", "@id": f"{page_url}#webpage", "url": page_url, "name": page_name,
         "description": description, "inLanguage": "en", "isPartOf": {"@id": report_id}},
    ]
    kind_label = REPORT_TYPE_LABEL[m["report_type"]]
    for s in secs:
        for b in s["blocks"]:
            if b["type"] not in ("chart", "table"):
                continue
            pages = [g["page"] for g in b["page_groups"] if g.get("page")] if b["type"] == "table" else [_page_of(b)]
            pages = [p for p in pages if p]
            where = (f"page {pages[0]}" if len(pages) == 1 else f"pages {pages[0]}–{pages[-1]}") if pages else "the PDF"
            what = charts_svg.KIND_NAME.get(b.get("chart_kind"), "Chart").lower() if b["type"] == "chart" else "table"
            graph.append({
                "@type": "Dataset", "@id": f"{page_url}#{b['id']}",
                "name": f"{m['company']} {m.get('period_label', '')} {dataset_name(b, s, figures)}".replace("  ", " "),
                "description": f"Data of the {what} on {where} of the {m['company']} {m.get('period_label', '')} "
                               f"{kind_label} PDF, every value as printed in the PDF.".replace("  ", " "),
                "url": f"{page_url}#{b['id']}", "isPartOf": {"@id": f"{page_url}#webpage"},
                "isBasedOn": f"{O}{base}source.pdf" + (f"#page={pages[0]}" if pages else ""),
                "creator": {"@id": f"{O}/#org"}, "license": f"{O}{base}source.pdf",
                "distribution": [{"@type": "DataDownload", "encodingFormat": "text/csv",
                                  "contentUrl": f"{O}{base}data/{b['id']}.csv"}],
            })
    return json.dumps({"@context": "https://schema.org", "@graph": graph}, ensure_ascii=False).replace("</", "<\\/")


def block_csv(b: dict, figures: dict) -> str:
    """A chart's points (label, series, value as printed, where it was read, page) or a table's
    rows (all its page groups, under the first group's header) as CSV."""
    buf = io.StringIO()
    w = csv.writer(buf)
    if b["type"] == "chart":
        m = charts_svg.model(b, figures)
        w.writerow(["label", "series", "value", "read_from", "page"])
        for (ci, si), c in sorted(m.cells.items()):
            w.writerow([m.cats[ci]["name"], m.series[si]["name"], c.raw, "chart image" if c.picture else "pdf text",
                        _page_of(b) or ""])
        return buf.getvalue()
    g0 = b["page_groups"][0] if b["page_groups"] else {"header_rows": []}
    if g0["header_rows"]:
        hr = g0["header_rows"][-1]
        row = [""] * hr["pad"]
        for c in hr["cells"]:
            row += [_plain(c["runs"], figures)] + [""] * (c["colspan"] - 1)
        w.writerow(row + ["page"])
    for g in b["page_groups"]:
        for r in g["rows"]:
            row = ([_plain(r["label"], figures)] if r["label"] is not None else [])
            for c in r["cells"]:
                row += [_plain(c["runs"], figures)] + [""] * (c["colspan"] - 1)
            w.writerow(row + [g.get("page") or ""])
    return buf.getvalue()


def _md(runs, figures: dict) -> str:
    out = []
    for r in runs or []:
        if "f" in r:
            f = figures.get(r["f"])
            out.append(f["raw"] if f else "")
        elif "t" in r:
            out.append(r["t"])
    return "".join(out).replace("|", "\\|")


def chart_json(b: dict, figures: dict) -> dict:
    """A chart as data, for report.md's fenced `chart` block: the plan's shape, a point per
    category with each series' value as printed."""
    m = charts_svg.model(b, figures)
    names = [s["name"] or f"series {i + 1}" for i, s in enumerate(m.series)]
    points = []
    for ci, c in enumerate(m.cats):
        p = {"label": c["name"]}
        for si, nm in enumerate(names):
            cell = m.cells.get((ci, si))
            if cell is not None:
                p[nm] = cell.raw
        pic = [names[si] for si in range(len(names)) if (cell := m.cells.get((ci, si))) is not None and cell.picture]
        if pic:
            p["read_from_image"] = pic
        points.append(p)
    out = {"type": m.kind, "title": m.title, "unit": m.unit, "series": names, "points": points}
    if b.get("notes"):
        out["notes"] = [_md(n["runs"], figures) for n in b["notes"]]
    return out


def render_markdown_v2(doc: dict, base: str) -> str:
    m = doc["metadata"]
    f = doc["figures"]
    out = [f"# {m['company']} — {m.get('period_label', '')} {REPORT_TYPE_TITLE[m['report_type']]}", "",
           f"> The PDF filing is the official document: [original PDF]({ORIGIN_PLACEHOLDER}{base}source.pdf). "
           "Figures below are copied from it unchanged.", ""]
    for s in doc["sections"]:
        out += [f"## {_md(s['heading'], f) or s['slug']}", ""]
        for it in s["plan"]:
            if it["marker"] and it["anchor"]:
                out += [f"<a id=\"p{it['marker']}\"></a>", ""]
            for b in it.get("gallery") or ([it["b"]] if it["b"] else []):
                out += _md_block(b, f, base)
    return "\n".join(out) + "\n"


def _md_block(b: dict, f: dict, base: str) -> list[str]:
    t = b["type"]
    if t == "heading":
        return ["#" * min(6, b["level"] + 1) + " " + _md(b["runs"], f), ""]
    if t == "paragraph":
        text = _md([r for r in b["runs"] if "pa" not in r], f)
        if b["role"] == "quote":
            return ["> " + text, ""]
        if b["role"] in ("footnote", "disclaimer", "note", "caption"):
            return [f"_{text.strip()}_", ""]
        if b["role"] == "label":
            return [f"**{text.strip()}**", ""]
        return [text, ""]
    if t == "list":
        lines: list[str] = []

        def walk(nodes, depth, ordered, start):
            for k, n in enumerate(nodes):
                mark = (f"{start + k}." if ordered else "-") if not n["marker"] else "-"
                own = (_md(n["marker"], f) + " ") if n["marker"] else ""
                lines.append("   " * depth + f"{mark} {own}{_md(n['runs'], f)}")
                walk(n["children"], depth + 1, n["ordered"], 1)
        walk(b["tree"], 0, bool(b.get("ordered")), b["start"])
        return lines + [""]
    if t == "table":
        out = []
        if b["caption"]:
            out += [f"_{_md(b['caption'], f)}_", ""]
        g0 = b["page_groups"][0]
        head = [""] * b["ncols"]
        if g0["header_rows"]:
            hr = g0["header_rows"][-1]
            head = [""] * hr["pad"]
            for c in hr["cells"]:
                head += [_md(c["runs"], f).replace("\n", " ")] + [""] * (c["colspan"] - 1)
        head = (head + [""] * b["ncols"])[: b["ncols"]]
        out.append("| " + " | ".join(head) + " |")
        out.append("|" + "---|" * b["ncols"])
        notes = []
        for g in b["page_groups"]:
            for r in g["rows"]:
                cells = ([_md(r["label"], f)] if r["label"] is not None else [])
                for c in r["cells"]:
                    cells += [_md(c["runs"], f)] + [""] * (c["colspan"] - 1)
                out.append("| " + " | ".join((cells + [""] * b["ncols"])[: b["ncols"]]) + " |")
            notes += [f"_{_md(n, f)}_" for n in g["notes"]]
        out.append("")
        for n in notes:
            out += [n, ""]
        return out
    if t == "chart":
        out = []
        if b["title"]:
            out += [f"**{_md(b['title'], f)}**", ""]
        out += ["```chart", json.dumps(chart_json(b, f), ensure_ascii=False), "```", ""]
        if b["texts"]:
            out += [" · ".join(_md(t, f) for t in b["texts"]), ""]
        return out
    if t == "diagram":
        lines = []
        if b["title"]:
            lines += [f"**{_md(b['title'], f)}**", ""]
        for k, n in enumerate(b["nodes"]):
            bits = [x for x in (_md(n["title"], f), _md(n["runs"], f)) if x]
            lines.append(f"{k + 1}. " + ": ".join(bits) if b["layout"] == "steps" else "- " + ": ".join(bits))
            lines += [f"   - {_md(i, f)}" for i in n["items"]]
        for e in b["edge_list"]:
            lines.append(f"- {_md(e['from'], f)} → {_md(e['to'], f)}" + (f": {_md(e['label'], f)}" if e["label"] else ""))
        lines += [_md(t, f) for t in b["texts"]]
        return lines + [""]
    if t == "image":
        out = [f"![{im['alt']}]({ORIGIN_PLACEHOLDER}{base}{im['file']})" for im in b["files"]] or [f"_{b['alt']}_"]
        if b["caption"]:
            out.append(f"_{_md(b['caption'], f)}_")
        out += [_md(o, f) for o in b["overlay"]]
        return out + [""]
    if t == "kpi_tiles":
        return [f"- **{_md(x['value'], f)}** {_md(x['label'], f)}" + (f" ({_md(x['change'], f)})" if x["change"] else "")
                for x in b["tiles"]] + [""]
    return []


def figures_v2(doc: dict, base: str) -> tuple[str, str]:
    m = doc["metadata"]
    rows = []
    for fid, f in doc["figures"].items():
        src = f.get("source") or {}
        rows.append({"id": fid, "raw": f.get("raw"), "value": f.get("value"), "kind": f.get("kind"),
                     "page": src.get("page"), "bbox": src.get("bbox"), "method": f.get("method"),
                     "section": f.get("section_id")})
    js = json.dumps({"report": {k: m.get(k) for k in ("company", "report_type", "fiscal_year", "period", "period_label",
                                                     "currency", "reporting_unit")},
                     "source_pdf": {"url": f"{ORIGIN_PLACEHOLDER}{base}source.pdf",
                                    "sha256": (m.get("source_pdf") or {}).get("sha256")},
                     "note": "raw = exactly as printed in the PDF; value = normalised decimal string; method picture = "
                             "read from a chart's image, not printed as text. The PDF is the official source.",
                     "figures": rows}, ensure_ascii=False, indent=1)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["id", "raw", "value", "kind", "page", "bbox", "method", "section"])
    w.writeheader()
    for r in rows:
        w.writerow({**r, "bbox": " ".join(str(x) for x in r["bbox"] or [])})
    return js, buf.getvalue()


# ------------------------------------------------------------------ the pages

_CH = "".join(f".v2c .s{i}{{fill:var(--ch-{i})}}.v2c path.ln.s{i}{{fill:none;stroke:var(--ch-{i})}}"
              f".v2c-legend .sw.s{i}{{background:var(--ch-{i})}}.v2c .val.in.k{i}{{fill:var(--ch-ink-{i})}}"
              for i in range(charts_svg.SLOTS))


def chart_colors(theme: dict) -> list[tuple[str, str]]:
    """The chart series colours (charts_svg.SLOTS, in a fixed order) built from the theme's own
    colours — its primary and secondary, lighter steps of each toward the page, a blend of the
    two, its muted grey — each with the ink (white or the theme's text colour) that reads on it."""
    c = theme["colors"]
    bg, pri, sec = c["background"], c["primary"], c["secondary"]
    mix = theming._mix
    cols = [pri, mix(pri, bg, 0.45), sec, mix(sec, bg, 0.5), mix(pri, sec, 0.5), c["muted"], mix(pri, bg, 0.72),
            mix(sec, bg, 0.72)]
    ink = lambda col: "#FFFFFF" if theming.contrast("#FFFFFF", col) >= theming.contrast(c["text"], col) else c["text"]  # noqa: E731
    return [(col, ink(col)) for col in cols]


def chart_vars(theme: dict) -> str:
    return ":root{" + "".join(f"--ch-{i}:{col};--ch-ink-{i}:{ink};" for i, (col, ink) in enumerate(chart_colors(theme))) + "}"

V2_CSS = """
/* ---- v2: the report document drawn as web content (no picture cut-outs, no laid-over text) ---- */
.v2 .web-body>*{max-width:860px;margin-left:auto;margin-right:auto}
.v2-sec{padding:clamp(26px,4vw,44px) 0;border-top:1px solid var(--c-border);scroll-margin-top:80px;color:var(--c-text)}
.v2 .web-body>.v2-sec:first-child,.web-main .v2-sec:first-of-type{border-top:0}
.web-main .v2-sec{padding-top:6px}
.v2-sec-h{font-size:clamp(1.35em,2.4vw,1.75em);line-height:1.25;margin:0 0 .7em}
.v2-sec h2,.v2-sec h3,.v2-sec h4{margin:1.3em 0 .5em;line-height:1.3}
.v2-sec h3{font-size:1.18em}.v2-sec h4{font-size:1.05em}
.v2-body,.v2-sec{font-size:1.04em;line-height:1.72}
.v2-sec p{margin:0 0 .95em}
.v2-pm{display:block;margin:0 0 .5em;font-size:.72em;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--c-muted);scroll-margin-top:92px}
.v2-pm+.v2-pm{display:none}
.v2-pm-row>td{padding:12px 18px 4px!important;text-align:left!important;border-bottom:0;background:transparent}
.v2-pm-row .v2-pm{margin:0}
.v2-note{font-size:.96em;color:var(--c-muted);border-left:3px solid var(--c-primary-line);padding-left:.85em}
.v2-footnote{font-size:.82em;line-height:1.5;color:var(--c-muted)}
.v2-caption{font-size:.9em;color:var(--c-muted)}
.v2-quote{margin:1.3em 0;padding:.1em 0 .1em 1.1em;border-left:4px solid var(--c-primary);font-size:1.08em;font-style:italic}
.v2-quote p{margin:0}
.v2-disclaimer{font-size:.8em;line-height:1.5;color:var(--c-muted)}
.v2-label{font-size:.82em;font-weight:700;letter-spacing:.05em;text-transform:uppercase;color:var(--c-link);margin:1.1em 0 .3em!important}
.v2-pm-t{text-transform:none;letter-spacing:0;font-weight:500}
.v2-list{margin:0 0 1em;padding-left:1.45em}.v2-list .v2-list{margin:.3em 0 .2em}
.v2-list.v2-marked{list-style:none;padding-left:0}.v2-marked .v2-marked{padding-left:1.6em}
.v2-marked>li{display:grid;grid-template-columns:auto minmax(0,1fr);column-gap:.55em}
.v2-marked>li>:not(.v2-li-m):not(.pa){grid-column:2}
.v2-li-m{color:var(--c-link);font-variant-numeric:tabular-nums;min-width:1.1em}
.v2-pic{display:inline-block;vertical-align:middle;max-height:2.2em;width:auto;margin:0 .5em .2em 0}
.v2-gcap{margin-left:.8em;font-weight:600;color:var(--c-text)}
.v2-note-row>td{text-align:left!important;white-space:normal!important;font-size:.84em;color:var(--c-muted)}
.v2-d-texts,.v2c-texts{display:flex;flex-wrap:wrap;gap:2px 14px;margin:.6em 0 0;font-size:.84em;color:var(--c-muted)}
.v2-img-many{display:flex;flex-wrap:wrap;gap:12px;align-items:center}.v2-img-many figcaption{flex-basis:100%}
.v2-img-o{display:block}
.v2-list li{margin:.32em 0}.v2-list li::marker{color:var(--c-link)}
/* tables: one <table>; each page group's header rows again at its top, as the PDF prints them */
.table-wrap.v2-table{box-shadow:none;border-radius:10px}
.table-wrap table tbody tr.v2-rep-head>th{position:static;background:var(--c-primary-deep);color:var(--c-on-primary-deep);text-align:right;font-weight:700;font-size:.86em;white-space:pre-line}
.table-wrap table tbody tr.v2-rep-head>th:first-child{position:sticky;left:0;text-align:left}
.v2-table td.tl{text-align:left;white-space:normal}
/* charts: drawn from the data, in the theme's colours */
.v2-chart{margin:1.6em 0 1.9em;display:grid;grid-template-columns:minmax(0,1fr);grid-template-areas:"cap" "legend" "plot" "notes" "data"}
.v2-chart>figcaption{display:contents}
.v2c-title{grid-area:cap;font-family:var(--font-heading);font-weight:700;font-size:1.04em;line-height:1.35;margin:0 0 .55em}
.v2c-unit{font-weight:500;color:var(--c-muted)}
.v2c-notes{grid-area:notes;display:block;margin:.5em 0 0}
.v2c-note{display:block;font-size:.82em;line-height:1.5;color:var(--c-muted)}
.v2c-legend{grid-area:legend;list-style:none;display:flex;flex-wrap:wrap;gap:4px 18px;margin:0 0 10px;padding:0;font-size:.86em;line-height:1.4;color:var(--c-text)}
.v2c-legend li{display:inline-flex;align-items:center;gap:7px}
.v2c-legend .sw{display:inline-block;width:12px;height:12px;border-radius:3px;flex:none}
.v2c-legend .sw.ln{height:3px;width:16px;border-radius:2px}
.v2c-plot{grid-area:plot;min-width:0;container-type:inline-size}
/* value labels in a narrow column (charts_svg.NARROW): smaller, or turned along their bars */
@container (max-width:560px){.v2c .sm{font-size:10px}.v2c .wd{display:none}}
@container (min-width:561px){.v2c .tn{display:none}}
.v2c-img{grid-area:plot;display:block;max-width:100%;height:auto;margin:0 auto;border-radius:8px}
.v2-data{grid-area:data;margin:.7em 0 0}
.v2-data>summary{cursor:pointer;font-weight:650;color:var(--c-link);font-size:.88em}
.v2-data .table-wrap{margin:.6em 0 0;box-shadow:none;border-radius:10px}
.v2-chart-pic .v2-data>summary{display:none}
.pic-mark{color:var(--c-muted);font-size:.78em;margin-left:2px;vertical-align:super}
.v2-pic-note{font-size:.8em;color:var(--c-muted);margin:.45em 0 0}
.v2c{display:block;overflow:visible;font-family:var(--font-body)}
.v2c text{font-size:12px;fill:var(--c-text)}
.v2c .cat{fill:var(--c-muted)}
.v2c .val{font-variant-numeric:tabular-nums;font-weight:600}
.v2c .val.pic{font-style:italic;font-weight:500}
.v2c .val.in{font-weight:600}
.v2c .base{stroke:var(--c-muted);stroke-width:1}
.v2c .sep{stroke:var(--c-border);stroke-dasharray:3 3}
.v2c .bar,.v2c .sl{stroke:var(--c-background);stroke-width:1.5}
.v2c path.ln{stroke-width:2.5;stroke-linejoin:round;stroke-linecap:round}
.v2c .ar{stroke:none;opacity:.22}
.v2c .mk{stroke:var(--c-background);stroke-width:2}
.v2c .lead{fill:none;stroke:var(--c-muted);stroke-width:1}
.v2c rect:hover,.v2c path.sl:hover,.v2c circle:hover{opacity:.82}
/* diagrams: steps in order, or boxes, in reading order (nothing placed over anything) */
.v2-diagram{margin:1.5em 0}
.v2-d-title{display:block;font-family:var(--font-heading);font-weight:700;margin:0 0 .7em}
.v2-steps{list-style:none;margin:0;padding:0}
.v2-step{display:grid;grid-template-columns:26px minmax(0,1fr);gap:10px;padding:0 0 16px;
  background:linear-gradient(var(--c-primary-line),var(--c-primary-line)) 12px 20px/2px calc(100% - 14px) no-repeat}
.v2-step:last-child{background:none;padding-bottom:0}
.v2-step::before{content:"";width:12px;height:12px;margin:7px 0 0 7px;border-radius:50%;background:var(--c-primary);box-shadow:0 0 0 4px var(--c-primary-soft)}
.v2-cycle::after{content:"↺";display:block;margin:2px 0 0 4px;color:var(--c-link);font-size:1.2em}
.v2-node-t{display:block;font-weight:700;color:var(--c-text);line-height:1.4}
.v2-node p{margin:.2em 0 0}.v2-node ul{margin:.35em 0 0;padding-left:1.2em}.v2-node li{margin:.15em 0}
.v2-boxes{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,200px),1fr));gap:12px}
.v2-box{padding:14px 16px;border:1px solid var(--c-border);border-top:3px solid var(--c-primary);border-radius:12px;background:var(--c-surface);line-height:1.55}
.v2-d-matrix_quadrant .v2-boxes{grid-template-columns:repeat(2,minmax(0,1fr))}
.v2-hub{grid-column:1/-1;background:var(--c-primary-soft);border-color:var(--c-primary-line);text-align:center}
.v2-d-pyramid .v2-boxes{grid-template-columns:minmax(0,1fr);justify-items:center}
.v2-d-pyramid .v2-box{width:calc(45% + 55% * var(--i) / var(--d));text-align:center}
.v2-tree,.v2-tree ul{list-style:none;margin:0;padding-left:1.2em;border-left:2px solid var(--c-primary-line)}
.v2-tree{padding-left:.9em}.v2-tree li{margin:.4em 0}
.v2-edges{margin:.8em 0 0;padding-left:1.2em;font-size:.9em;color:var(--c-muted)}
/* images: the PDF's own picture files */
.v2-img{margin:1.4em 0}
.v2-img img{max-width:100%;height:auto;border-radius:10px}
.v2-img-logo img,.v2-img-icon img,.v2-img-qr_code img{border-radius:0}
.v2-img-logo img{max-height:96px;width:auto}.v2-img-icon img{max-height:56px;width:auto}
.v2-img figcaption{margin-top:.5em;font-size:.88em;color:var(--c-muted);line-height:1.5}
.v2-gallery{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,180px),1fr));gap:16px;align-items:center;margin:1.4em 0}
.v2-gallery .v2-img{margin:0}
.v2-gallery.v2-g-logo,.v2-gallery.v2-g-icon{grid-template-columns:repeat(auto-fill,minmax(110px,1fr))}
/* KPI tiles */
.v2-kpis{list-style:none;margin:1.3em 0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,160px),1fr));gap:12px}
.v2-kpi{display:flex;flex-direction:column;gap:4px;padding:14px 16px;border-radius:12px;background:var(--c-surface);border:1px solid var(--c-border);border-top:3px solid var(--c-primary)}
.v2-kpi-v{font-family:var(--font-heading);font-size:1.6em;font-weight:750;line-height:1.15;color:var(--c-link);font-variant-numeric:tabular-nums}
.v2-kpi-l{font-size:.92em;line-height:1.4;color:var(--c-text)}
.v2-kpi-c{font-size:.86em;font-weight:600;color:var(--c-muted)}
""" + _CH


def chart_view(b: dict, figures: dict) -> dict:
    """What the template needs for a chart: its SVG (None: not drawn), legend and values table."""
    svg = charts_svg.chart_svg(b, figures, uid=f"{b['id']}-svg")
    return {"svg": svg, "legend": charts_svg.legend(b, figures) if svg else [],
            "table": charts_svg.values_table(b, figures)}


site._ENV.globals["chart_view"] = chart_view


def render_report_v2(doc: dict, *, theme: dict, disclaimer: str | None = None, logo_src: str | None = None,
                     images: dict[str, bytes] | None = None) -> dict[str, bytes]:
    """All files for one v2 report version, keyed by path relative to the site root (as
    site.render_report). `images`: the PDF's own picture files, by the keys the image blocks name."""
    doc = normalise(doc)
    m = doc["metadata"]
    base = report_base_path(m)
    figures = doc["figures"]
    sections = doc["sections"]
    type_label = REPORT_TYPE_LABEL[m["report_type"]]
    title = f"{m.get('period_label', '')} {REPORT_TYPE_TITLE[m['report_type']]} · {m['company']}".strip()
    href = lambda rel: f"{ORIGIN_PLACEHOLDER}{base}{rel}"  # noqa: E731
    front = front_section(doc)
    lead = next((t for t in (excerpt(s, figures) for s in sections) if t), "")
    desc = f"{m['company']} {m.get('period_label', '')} {type_label}" + (f": {lead}" if lead else "")
    css = Markup(page_css(theme) + WEB_CSS + "}" + chart_vars(theme) + V2_CSS)
    inline = {p for s in sections for p in s["inline_pages"]}
    common = dict(
        m=m, figures=figures, sections=sections, theme=theme, css=css, company=m["company"],
        report_type_label=REPORT_TYPE_TITLE[m["report_type"]], origin=ORIGIN_PLACEHOLDER, base_path=href(""),
        pdf_href=href("source.pdf"), disclaimer_html=Markup(disclaimer_html(disclaimer)), logo_src=logo_src,
        powered_by=powered_by_html(theme), fonts_href=theming.google_fonts_href(theme),
        downloads=[{"href": href("report.md"), "title": "Markdown"}, {"href": href("figures.json"), "title": "Figures (JSON)"},
                   {"href": href("figures.csv"), "title": "Figures (CSV)"}],
        alternates=[{"type": "text/markdown", "href": href("report.md"), "title": "Markdown version"},
                    {"type": "application/json", "href": href("figures.json"), "title": "Figures as JSON"},
                    {"type": "text/csv", "href": href("figures.csv"), "title": "Figures as CSV"}],
        front=front, cover_title=front["heading"] if front else None, inline_anchors=inline,
        sections_by_id={s["id"]: s for s in sections},
    )
    tmpl = site._ENV.get_template("web_v2.html")
    files: dict[str, bytes] = {}
    chs = chapters(doc, front["id"] if front else None)
    if chs:
        nav = [{"slug": c["slug"], "title": c["title"], "href": href(c["slug"] + "/")} for c in chs]
        home_secs = [front] if front else []
        files[base.lstrip("/") + "index.html"] = tmpl.render(
            **common, mode="home", nav=nav, current=None, start_href=nav[0]["href"], prev=None, next=None,
            page_title=title, canonical_path=base, description=desc,
            jsonld=Markup(jsonld(doc, base, href(""), title, desc, home_secs))).encode()
        by_id = common["sections_by_id"]
        for i, c in enumerate(chs):
            st = by_id[c["start_id"]]
            ex = excerpt(st, figures) or next((excerpt(by_id[x], figures) for x in c["section_ids"] if excerpt(by_id[x], figures)), "")
            sdesc = (f"{m['company']} {m.get('period_label', '')} {type_label}" + (f": {ex}" if ex else f": {c['title']}"))[:300]
            ptitle = f"{c['title']} · {title}"
            url = href(c["slug"] + "/")
            files[base.lstrip("/") + c["slug"] + "/index.html"] = tmpl.render(
                **common, mode="section", nav=nav, current=c, start_href=None,
                prev=(nav[i - 1] if i > 0 else None), next=(nav[i + 1] if i + 1 < len(chs) else None),
                page_title=ptitle, canonical_path=base + c["slug"] + "/", description=sdesc,
                jsonld=Markup(jsonld(doc, base, url, ptitle, sdesc, [by_id[x] for x in c["section_ids"]]))).encode()
    else:
        first = next((s for s in sections if s is not front), None)
        files[base.lstrip("/") + "index.html"] = tmpl.render(
            **common, mode="full", nav=None, current=None, start_href=f"#{first['slug']}" if first else None,
            prev=None, next=None, page_title=title, canonical_path=base, description=desc,
            jsonld=Markup(jsonld(doc, base, href(""), title, desc, sections))).encode()
    for k in [k for k in files if k.endswith(".html")]:
        files[k] = site._with_emphasis_css(files[k], theme)
    files[base.lstrip("/") + "report.md"] = render_markdown_v2(doc, base).encode()
    js, cs = figures_v2(doc, base)
    files[base.lstrip("/") + "figures.json"] = js.encode()
    files[base.lstrip("/") + "figures.csv"] = cs.encode()
    for s in sections:
        for b in s["blocks"]:
            if b["type"] in ("chart", "table"):
                files[base.lstrip("/") + f"data/{b['id']}.csv"] = block_csv(b, figures).encode()
    # the PDF's own picture files the pages show
    for key, path in picture_files(doc):
        if images and key in images:
            files[base.lstrip("/") + path] = images[key]
        elif images and path in images:
            files[base.lstrip("/") + path] = images[path]
    return files


def picture_files(doc: dict) -> list[tuple[str, str]]:
    """(the document's key for a picture file, its path in the bundle) for every picture shown."""
    out: dict[str, str] = {}

    def walk(x):
        if isinstance(x, dict):
            if "file" in x and "key" in x and x["file"]:
                out.setdefault(str(x["key"]), x["file"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for s in doc["sections"]:
        for b in s["blocks"]:
            walk(b)
            if b["type"] == "chart" and b.get("image") and b.get("image_key"):
                out.setdefault(str(b["image_key"]), b["image"])
    return sorted(out.items())


def section_pages(files: dict[str, bytes], base: str) -> list[str]:
    """The report's web pages other than its home page, as the sitemap lists them (reports.py
    reads them from the bundle the same way)."""
    prefix = base.lstrip("/")
    return sorted("/" + rel[: -len("index.html")] for rel in files
                  if rel.startswith(prefix) and rel.endswith("/index.html") and rel != prefix + "index.html")

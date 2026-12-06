"""What search and answer engines read on a v2 web page, beyond its visible text: the meta
description, image alt text, and the JSON-LD (WebPage, Report, a Dataset for every chart and table).

Every word here is the page's own: a description is a section's own sentences, an alt text an
image's caption or the words printed next to it, a Dataset's name the chart's title or the table's
caption or heading. None of it adds a number: a number may only stand on the page inside its figure
element (validation.check_rendered_html), so attributes and structured data carry words only, plus
the report's labels (its period, its section titles) that validation allows there.

  labels(doc)                     the number-bearing words allowed in attributes and JSON-LD
  fill_alt(doc)                   an alt text on every picture of a normalised document
  describe(secs, doc, used)       a page's meta description, from its sections' own words
  jsonld(doc, base, page_url, ...) the page's JSON-LD (WebPage, Report, Datasets)
  finish(files, base)             after rendering: every Dataset's address is an element of its page
"""

from __future__ import annotations

import json
import re
import unicodedata

from app.render import charts_svg
from app.render.site import ORIGIN_PLACEHOLDER, REPORT_TYPE_LABEL, REPORT_TYPE_TITLE

DIGIT = re.compile(r"\d")
DESCRIPTION_MAX = 155
DESCRIPTION_MIN = 50
ALT_MAX = 150
MAX_VARIABLES = 40
PROSE_ROLES = ("paragraph", "quote", "note", "label")
LOW_ROLES = ("footnote", "disclaimer", "caption")
BREAK = "\x00"          # where a figure (or a number in the text) stood


# ------------------------------------------------------------------ words without numbers


def labels(doc: dict) -> set[str]:
    """The number-bearing words a page may carry outside figure elements: the report's metadata
    labels and the words of its section titles — the same set validation.check_rendered_html
    allows in attributes and JSON-LD."""
    out = {t for v in (doc.get("metadata") or {}).values() if isinstance(v, (str, int)) and not isinstance(v, bool)
           for t in re.split(r"\s+", str(v)) if DIGIT.search(t)}
    for s in doc.get("sections") or []:
        for t in re.split(r"\s+", s.get("heading_text", "") or ""):
            t = t.strip(",.;:()")
            if DIGIT.search(t):
                out.add(t)
    return out


def _ok(tok: str, allowed: set[str]) -> bool:
    return not DIGIT.search(tok) or tok.strip(",.;:()") in allowed


def _mark(tok: str) -> bool:
    """A bullet or other mark printed before a line ("▪", "•"), not a word."""
    return tok != "…" and all(unicodedata.category(c) in ("So", "Co") or c in "•◦‣⁃∙·*" for c in tok)


def tidy(text: str) -> str:
    text = " ".join(t for t in (text or "").split() if not _mark(t))
    text = re.sub(r"\s+([,.;:!?)])", r"\1", text)
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"([(])\s+", r"\1", text)
    return text.strip(" ,;:-–—·|/(&").strip()


def safe(text: str, allowed: set[str]) -> str:
    """The text with every number-bearing word that isn't a report label left out."""
    return tidy(" ".join(t for t in (text or "").split() if _ok(t, allowed)))


def whole(text: str, allowed: set[str]) -> str:
    """The text when it holds no number other than a report label, else nothing (a name that
    loses a word to a left-out number, "2010-19 average", isn't the name any more)."""
    return tidy(text) if all(_ok(t, allowed) for t in (text or "").split()) else ""


def _flat(runs, figures: dict, allowed: set[str]) -> str:
    """A text's runs as one string, BREAK where a figure or another number stands."""
    out = []
    for r in charts_svg.as_runs(runs):
        if not isinstance(r, dict):
            continue
        if "f" in r:
            raw = (figures.get(r["f"]) or {}).get("raw") or ""
            out.append(raw if raw and all(_ok(t, allowed) for t in raw.split()) else BREAK)
        elif "a" in r:
            out.append(_flat(r.get("runs"), figures, allowed))
        elif "t" in r:
            out.append(" ".join(t if _ok(t, allowed) else BREAK for t in re.split(r"(\s+)", r["t"]) if t))
    return "".join(out)


def lead(runs, figures: dict, allowed: set[str]) -> str:
    """A text's words up to its first number: a whole sentence where it has none."""
    s = _flat(runs, figures, allowed)
    return tidy(s.split(BREAK, 1)[0])


def sentences(runs, figures: dict, allowed: set[str], min_words: int = 4) -> list[str]:
    """A text's sentences, words only: a sentence with a number in it gives the words before it
    (followed by "…"), when there are at least `min_words` of them."""
    out = []
    for sent in re.split(r"(?<=[.!?])\s+", _flat(runs, figures, allowed)):
        if BREAK not in sent:
            t = tidy(sent)
            if len(t.split()) >= min_words or (out == [] and len(t.split()) >= 2 and t[-1:] in ".!?"):
                out.append(t)
            continue
        head = tidy(sent.split(BREAK, 1)[0])
        if len(head.split()) >= min_words:
            out.append(head.rstrip(",;:") + " …")
    return out


def _cap(text: str, n: int) -> str:
    if len(text) <= n:
        return text
    cut = text[: n - 2].rsplit(" ", 1)[0].rstrip(" ,;:-–—·")
    # (a report label stays a word of its own: "FY27 …", never "FY27…", which isn't one)
    return cut + (" …" if DIGIT.search(cut.rsplit(" ", 1)[-1]) else "…")


# ------------------------------------------------------------------ the text units of a section


def _units(s: dict, figures: dict, allowed: set[str]):
    """(kind, text) in the section's reading order: kind "prose" (sentences), "struct" (titles,
    labels, row names) or "low" (footnotes, disclaimers, captions)."""
    for b in s.get("blocks") or []:
        t = b.get("type")
        if t == "paragraph":
            kind = "prose" if b.get("role", "paragraph") in PROSE_ROLES else "low"
            got = sentences(b.get("runs"), figures, allowed)
            for x in got:
                yield kind, x
            if not got and kind == "prose":     # labels between figures ("Gross Revenue: … Net Revenue: …")
                for x in _flat(b.get("runs"), figures, allowed).split(BREAK):
                    x = tidy(x)
                    if len(x) >= 3:
                        yield "struct", x
        elif t == "list":
            for n in _tree(b.get("tree") or []):
                for x in sentences(n.get("runs"), figures, allowed, min_words=3):
                    yield "prose", x
        elif t == "heading":
            x = lead(b.get("runs"), figures, allowed)
            if x:
                yield "struct", x
        elif t == "kpi_tiles":
            for tile in b.get("tiles") or []:
                x = lead(tile.get("label"), figures, allowed)
                if x:
                    yield "struct", x
        elif t == "chart":
            x = lead(b.get("title"), figures, allowed)
            if x:
                yield "struct", x
        elif t == "table":
            x = lead(b.get("caption"), figures, allowed)
            if x:
                yield "struct", x
            for name in _row_names(b, figures, allowed)[:6]:
                yield "struct", name
        elif t == "diagram":
            x = lead(b.get("title"), figures, allowed)
            if x:
                yield "struct", x
            for n in b.get("nodes") or []:
                x = lead(n.get("title"), figures, allowed)
                if x:
                    yield "struct", x
                for y in sentences(n.get("runs"), figures, allowed, min_words=3):
                    yield "prose", y
        elif t == "image":
            x = lead(b.get("caption"), figures, allowed) or safe(b.get("alt") or "", allowed)
            if x:
                yield "low", x


def _tree(nodes):
    for n in nodes or []:
        yield n
        yield from _tree(n.get("children"))


def describe(secs: list[dict], doc: dict, used: set[str] | None = None, *, more: list[str] = (),
             allowed: set[str] | None = None) -> str:
    """A web page's meta description from its sections' own words: their first sentences, else
    their titles, labels and row names; never a number outside the report's labels. `more`: other
    words the page shows (a home page's list of sections). `used`: the descriptions given to other
    pages (one that would repeat one gets its section's title first)."""
    figures = doc.get("figures") or {}
    allowed = labels(doc) if allowed is None else allowed
    units = [u for s in secs for u in _units(s, figures, allowed)]
    units += [("struct", x) for x in (safe(t, allowed) for t in more) if x]
    # in reading order: sentences as sentences, a run of titles / labels / row names as a list;
    # footnotes, disclaimers and captions only when nothing else says enough
    text = _compose([u for u in units if u[0] != "low"])
    if len(text) < DESCRIPTION_MIN:
        text = _compose([u for u in units if u[0] != "low"] + [("prose", x) for k, x in units if k == "low"])
    head = next((safe(s.get("heading_plain") or "", allowed) for s in secs if s.get("heading_plain")), "")
    if len(text) < DESCRIPTION_MIN and head and head not in text:
        text = f"{head}: {text}" if text else head
    if len(text) < DESCRIPTION_MIN:
        m = doc.get("metadata") or {}
        bits = [m.get("company"), m.get("period_label"), REPORT_TYPE_LABEL.get(m.get("report_type"), "")]
        tail = safe(" ".join(str(b) for b in bits if b), allowed)
        text = f"{text} ({tail})" if text and tail else text or tail
    text = _cap(text, DESCRIPTION_MAX)
    if used is not None:
        if text in used and head and not text.startswith(head):
            text = _cap(f"{head}: {text}", DESCRIPTION_MAX)
        used.add(text)
    return text


def _compose(units: list[tuple[str, str]]) -> str:
    text, last = "", None
    for kind, x in units:
        if len(text) >= DESCRIPTION_MAX:
            break
        if not x or x in text:
            continue
        if not text:
            text = x
        elif kind == "struct" and last == "struct" and not re.search(r"[.!?:…]$", text):
            text += ", " + x
        elif re.search(r"[.!?:…]$", text):
            text += " " + x
        else:
            text += ". " + x
        last = kind
    return text


# ------------------------------------------------------------------ alt text


def _pages_titles(doc: dict) -> dict[int, str]:
    return {p.get("page"): p.get("title") or "" for p in doc.get("pages") or [] if p.get("page")}


def _own(x: dict, figures: dict, allowed: set[str]) -> str:
    """An element's own words: a tile's label, a node's title, an item's or a cell's text."""
    for k in ("label", "title", "runs", "value"):
        if x.get(k):
            t = lead(x[k], figures, allowed) or safe(charts_svg.plain(charts_svg.as_runs(x[k]), figures), allowed)
            if t:
                return t
    return ""


def fill_alt(doc: dict) -> None:
    """Give every picture of a normalised document an alt text from its page's own words, without
    a number: an image's own alt (the words printed on or by it) or caption, else the words printed
    nearest before it on its page (a heading first), else its page's title, else its section's.
    A picture inside a list item, tile, diagram box or table cell takes that element's words.
    A chart shown as its picture takes the chart's title (b["image_alt"])."""
    figures = doc.get("figures") or {}
    allowed = labels(doc)
    titles = _pages_titles(doc)
    for s in doc.get("sections") or []:
        head = safe(s.get("heading_plain") or "", allowed)
        near: dict[int, str] = {}           # page -> the words printed last before here
        near_head: dict[int, str] = {}      # page -> the last heading before here

        def context(page) -> str:
            return (near_head.get(page) or near.get(page) or safe(titles.get(page, ""), allowed) or head
                    or safe((doc.get("metadata") or {}).get("company", ""), allowed))
        for b in s.get("blocks") or []:
            t = b.get("type")
            page = (b.get("source") or {}).get("page")
            ctx = context(page)
            if t == "image":
                alt = safe(b.get("alt") or "", allowed) or lead(b.get("caption"), figures, allowed) or ctx
                b["alt"] = _cap(alt, ALT_MAX)
                for f in b.get("files") or []:
                    f["alt"] = b["alt"]
            elif t == "chart":
                b["image_alt"] = _cap(lead(b.get("title"), figures, allowed) or ctx, ALT_MAX)
            _fill_pics(b, figures, allowed, ctx)
            if t == "heading":
                x = lead(b.get("runs"), figures, allowed)
                if x and page:
                    near_head[page] = x
            elif t in ("paragraph", "list") and page:
                x = lead(b.get("runs") if t == "paragraph" else ((b.get("tree") or [{}])[0].get("runs")), figures, allowed)
                if x:
                    near[page] = x


def _fill_pics(x, figures: dict, allowed: set[str], ctx: str, own: str = "") -> None:
    """Every `pics` list inside a block: an alt from its element's own words, else the block's."""
    if isinstance(x, dict):
        mine = _own(x, figures, allowed) if x.get("pics") else ""
        for p in x.get("pics") or []:
            if isinstance(p, dict) and not safe(p.get("alt") or "", allowed):
                p["alt"] = _cap(mine or own or ctx, ALT_MAX)
            elif isinstance(p, dict):
                p["alt"] = _cap(safe(p["alt"], allowed), ALT_MAX)
        for k, v in x.items():
            if k != "pics" and isinstance(v, (dict, list)):
                _fill_pics(v, figures, allowed, ctx, mine or own)
    elif isinstance(x, list):
        for v in x:
            _fill_pics(v, figures, allowed, ctx, own)


# ------------------------------------------------------------------ JSON-LD


def _row_names(b: dict, figures: dict, allowed: set[str]) -> list[str]:
    """A table's row names (its first column), each without a number, in order, once each."""
    out: list[str] = []
    for g in b.get("page_groups") or []:
        for r in g.get("rows") or []:
            runs = r.get("label") if r.get("label") is not None else ((r.get("cells") or [{}])[0].get("runs") if r.get("cells") else None)
            x = whole(charts_svg.plain(charts_svg.as_runs(runs), figures), allowed) if runs else ""
            if x and x not in out:
                out.append(x)
    return out


def _header_names(b: dict, figures: dict, allowed: set[str]) -> list[str]:
    out: list[str] = []
    g0 = (b.get("page_groups") or [{}])[0]
    for hr in g0.get("header_rows") or []:
        for c in (hr.get("cells") if isinstance(hr, dict) else hr) or []:
            x = whole(charts_svg.plain(c.get("runs"), figures), allowed)
            if x and x not in out:
                out.append(x)
    return out


def _chart_names(b: dict, figures: dict, allowed: set[str]) -> tuple[list[str], list[str]]:
    """(series names, category names) of a chart, each without a number."""
    try:
        m = charts_svg.model(b, figures)
    except Exception:  # noqa: BLE001  (a chart the model can't read still gets its name)
        return [], []
    ser = [x for x in dict.fromkeys(whole(se.get("name") or "", allowed) for se in m.series) if x]
    cat = [x for x in dict.fromkeys(whole(c.get("name") or "", allowed) for c in m.cats) if x]
    return ser, cat


def _unit(b: dict, figures: dict, allowed: set[str]) -> str:
    u = b.get("data_unit") or charts_svg.plain(charts_svg.as_runs(b.get("unit")), figures)
    return safe(u, allowed)


def dataset_name(b: dict, s: dict, figures: dict, allowed: set[str], prev_heading: str = "") -> str:
    """A chart's title, a table's caption, else the heading printed over it, else its section's title."""
    own = lead(b.get("title") if b["type"] == "chart" else b.get("caption"), figures, allowed)
    return own or prev_heading or safe(s.get("heading_plain") or "", allowed) or (
        "Chart" if b["type"] == "chart" else "Table")


def variables(b: dict, figures: dict, allowed: set[str], name: str) -> list[dict]:
    """What a chart or table measures, in its own words: a chart's series (its name where the
    series are years or other numbers), a table's row names (else its column headings)."""
    unit = _unit(b, figures, allowed)
    if b["type"] == "chart":
        names = _chart_names(b, figures, allowed)[0]
    else:
        names = _row_names(b, figures, allowed) or _header_names(b, figures, allowed)
    out = []
    for n in names[:MAX_VARIABLES] or [name]:
        v = {"@type": "PropertyValue", "name": n}
        if unit:
            v["unitText"] = unit
        out.append(v)
    return out


def _tell_apart(b: dict, figures: dict, allowed: set[str]) -> str:
    """Words that tell one chart or table from another under the same name: its first categories
    or row names."""
    names = _chart_names(b, figures, allowed)[1] if b["type"] == "chart" else _row_names(b, figures, allowed)
    return ", ".join(names[:3])


def datasets(doc: dict, secs: list[dict], page_url: str, base: str, *, allowed: set[str] | None = None) -> list[dict]:
    """A Dataset for every chart and table in these sections: its address the block's element on
    this page (`page_url#<block id>`), what it measures, and its values as a CSV file."""
    m = doc["metadata"]
    figures = doc.get("figures") or {}
    allowed = labels(doc) if allowed is None else allowed
    O = ORIGIN_PLACEHOLDER
    report = safe(f"{m.get('company', '')} {m.get('period_label', '')} {REPORT_TYPE_LABEL.get(m.get('report_type'), '')}",
                  allowed)
    found: list[tuple[dict, str, str]] = []          # (block, its name, its section's title)
    for s in secs:
        heading = ""
        sec_title = safe(s.get("heading_plain") or "", allowed)
        for b in s.get("blocks") or []:
            if b.get("type") == "heading":
                heading = lead(b.get("runs"), figures, allowed) or heading
            elif b.get("type") in ("chart", "table"):
                found.append((b, dataset_name(b, s, figures, allowed, heading), sec_title))
    count: dict[str, int] = {}
    for _, name, _ in found:
        count[name] = count.get(name, 0) + 1
    out: list[dict] = []
    for b, name, sec_title in found:
        if count[name] > 1:         # several on one page under one name: their first categories or rows tell them apart
            extra = _tell_apart(b, figures, allowed)
            name = f"{name}: {extra}" if extra else name
        what = (charts_svg.KIND_NAME.get(b.get("chart_kind"), "Chart").lower() if b["type"] == "chart" else "table")
        page = (b.get("source") or {}).get("page")
        where = f", in the section {sec_title}" if sec_title and not name.startswith(sec_title) else ""
        out.append({
            "@type": "Dataset", "@id": f"{page_url}#{b['id']}", "url": f"{page_url}#{b['id']}",
            "name": f"{name} ({report})" if report else name,
            "description": f"Values of the {what} {name}{where}, from the {report} PDF; each value exactly as "
                           "printed in the PDF.",
            "inLanguage": "en", "isPartOf": {"@id": f"{page_url}#webpage"},
            "isBasedOn": f"{O}{base}source.pdf" + (f"#page={page}" if page else ""),
            "creator": {"@id": f"{O}/#org"}, "publisher": {"@id": f"{O}/#org"},
            "variableMeasured": variables(b, figures, allowed, name),
            "distribution": [{"@type": "DataDownload", "encodingFormat": "text/csv",
                              "contentUrl": f"{O}{base}data/{b['id']}.csv"}],
        })
    return out


def jsonld(doc: dict, base: str, page_url: str, page_name: str, description: str, secs: list[dict]) -> str:
    """The page's JSON-LD: the organisation, the report (its PDF), this WebPage, and a Dataset for
    every chart and table on it."""
    m = doc["metadata"]
    allowed = labels(doc)
    O = ORIGIN_PLACEHOLDER
    report_id = f"{O}{base}#report"
    graph = [
        {"@type": "Organization", "@id": f"{O}/#org", "name": m["company"], "url": f"{O}/"},
        {"@type": "Report", "@id": report_id,
         "name": safe(f"{m['company']} {m.get('period_label', '')} {REPORT_TYPE_TITLE[m['report_type']]}", allowed),
         "url": f"{O}{base}", "inLanguage": "en", "publisher": {"@id": f"{O}/#org"}, "about": {"@id": f"{O}/#org"},
         "isBasedOn": f"{O}{base}source.pdf",
         "encoding": [{"@type": "MediaObject", "encodingFormat": "application/pdf", "contentUrl": f"{O}{base}source.pdf"}]},
        {"@type": "WebPage", "@id": f"{page_url}#webpage", "url": page_url, "name": safe(page_name, allowed),
         "description": safe(description, allowed), "inLanguage": "en", "isPartOf": {"@id": report_id}},
    ]
    graph += datasets(doc, secs, page_url, base, allowed=allowed)
    return json.dumps({"@context": "https://schema.org", "@graph": graph}, ensure_ascii=False).replace("</", "<\\/")


# ------------------------------------------------------------------ after rendering

_LD = re.compile(r'(<script type="application/ld\+json">)(.*?)(</script>)', re.S)
_ID = re.compile(r'\sid="([^"]+)"')


def finish(files: dict[str, bytes], base: str) -> dict[str, bytes]:
    """Check every web page's Datasets against the page as drawn: a Dataset whose block has no
    element there points at the page's anchor for the PDF page it came from (#pN) when there is
    one (and drops its @id, which would name nothing), else it is left out; a distribution whose
    file isn't in the bundle is left out."""
    prefix = base.lstrip("/")
    for k in [k for k in files if k.endswith(".html") and k.startswith(prefix)]:
        html = files[k].decode("utf-8")
        ids = set(_ID.findall(html))
        changed = False

        def fix(mt):
            nonlocal changed
            try:
                data = json.loads(mt.group(2).replace("<\\/", "</"))
            except ValueError:
                return mt.group(0)
            graph = data.get("@graph")
            if not isinstance(graph, list):
                return mt.group(0)
            keep = []
            for it in graph:
                if not (isinstance(it, dict) and it.get("@type") == "Dataset"):
                    keep.append(it)
                    continue
                url = it.get("url") or ""
                frag = url.split("#", 1)[1] if "#" in url else ""
                if frag not in ids:
                    page = (it.get("isBasedOn") or "").rsplit("#page=", 1)
                    anchor = f"p{page[1]}" if len(page) == 2 else ""
                    changed = True
                    if anchor in ids:
                        it["url"] = url.split("#", 1)[0] + "#" + anchor
                        it.pop("@id", None)
                    else:
                        continue
                dist = [d for d in it.get("distribution") or []
                        if (d.get("contentUrl") or "").replace(ORIGIN_PLACEHOLDER, "").lstrip("/") in files]
                if len(dist) != len(it.get("distribution") or []):
                    changed = True
                    if dist:
                        it["distribution"] = dist
                    else:
                        it.pop("distribution", None)
                keep.append(it)
            data["@graph"] = keep
            return mt.group(1) + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + mt.group(3)
        new = _LD.sub(fix, html)
        if changed:
            files[k] = new.encode("utf-8")
    return files

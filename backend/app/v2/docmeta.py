"""The report's name, period and web address, as the PDF itself prints them.

The upload form files a report under a company, a kind, a fiscal year and a period: the person's
confirmed values. Some of those are guesses the PDF doesn't back (a deck's quarter worked out from
the day it was presented, its kind from the shape of its pages) or typed into a box the PDF left
blank. The web edition names the report only by what the PDF prints: its own printed title, as
printed (it says "Results" or "Annual Report" when the PDF does), and the period it states, read
with the period formats the upload form reads (detect.stated) from its own title words (its cover,
its first page's and cover's titles and headings, the lines the model read as their header or
footer, and the lines running at the top or foot of its pages). The report's kind is never claimed
from its words; a period or year the PDF doesn't state is left out of the page and its address.

`decide` runs once when a document is built and keeps its answer in the document's metadata:
  printed    {"year", "period", "in_title"}: whether the PDF states the report's fiscal year and
             its period (for a whole year's report: its year), and whether its title itself does
  title      the document's own printed title (its cover's title, else its first page's), or None
  site_path  the report's web address: the period it prints, then its title without the period
             ("/fy2027/q2/results/" for "Q2 FY27 Results", "/key-ratios-for-itc-ltd-standalone/")
A document built before this has none of them and is named and addressed as it always was.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

FIRST_PAGES = 25          # pages whose shape and running lines are looked at (as detect.NAME_PAGES)
HEAD_PAGES = 6            # pages read for how the report states its fiscal year's end
RUNNING_SHARE = 0.4       # a line at the top or foot of this share of the pages with text is a running line
EDGE_SHARE = 0.10         # the top and foot tenth of a page: where running lines are
TITLE_SLUG_MAX = 80       # a web address named by a long title keeps its words up to this length


# ------------------------------------------------------------------ the document's own words


def cover_pages(schema: dict) -> list[int]:
    """Page 1 and the deck's own cover: when page 1 is in another orientation than most pages (a
    covering letter before slides), the first page shaped like most of them (as detect does)."""
    pages = [p for p in schema.get("pages") or [] if p.get("page")][:FIRST_PAGES]
    if not pages:
        return [1]
    land = [float(p.get("width") or 0) > float(p.get("height") or 0) for p in pages]
    majority = Counter(land).most_common(1)[0][0]
    deck = next(p["page"] for p, shape in zip(pages, land) if shape == majority)
    return sorted({pages[0]["page"], deck})


def _strings(x, figures: dict, out: list[str]) -> None:
    """Every word of a block as the page sets it: its runs' text and its figures as printed."""
    if isinstance(x, dict):
        if isinstance(x.get("t"), str):
            out.append(x["t"])
        if isinstance(x.get("f"), str) and x["f"] in figures:
            out.append(str(figures[x["f"]].get("raw") or ""))
        for k, v in x.items():
            if k not in ("source", "ids", "t", "f") and isinstance(v, (dict, list)):
                _strings(v, figures, out)
    elif isinstance(x, list):
        for v in x:
            _strings(v, figures, out)


def _roles(schema: dict) -> dict[int, str]:
    return {p["page"]: str(p.get("page_role") or "") for p in schema.get("pages") or [] if p.get("page")}


def _read_words(schema: dict, covers: list[int]) -> list[str]:
    """The cover pages' title words as the model read them: each page's title, and all of a page
    the model calls a cover (title, subtitle, date: on a page with no text layer, the words it
    read off the picture). A first page that is content (a statement, a table) gives its title
    only: its notes and columns ("adopted from FY 2016-17") don't name the document."""
    figures = schema.get("figures") or {}
    roles = _roles(schema)
    out: list[str] = []
    for p in schema.get("pages") or []:
        if p.get("page") in covers:
            out += [str(p.get("model_title") or ""), str(p.get("title") or "")]
    for s in schema.get("sections") or []:
        if (s.get("pages") or [None])[0] in covers:
            words: list[str] = []
            _strings(s.get("heading") or [], figures, words)
            out.append(" ".join(words))
        for b in s.get("blocks") or []:
            n = b.get("page") or (b.get("source") or {}).get("page")
            # a cover's words, and the headings of a first page (a covering letter's subject line:
            # "Q2 FY26 Unaudited Financial Results Presentation")
            if n in covers and (roles.get(n) == "cover" or b.get("type") == "heading"):
                words = []
                _strings(b, figures, words)
                out.append(" ".join(words))
    return out


def _printed_words(pdf_bytes: bytes, covers: list[int], roles: dict[int, str]) -> tuple[list[str], str]:
    """(the PDF's own title words in its text layer: a cover's text and the lines running at the
    top or foot of its pages; the first pages' text)."""
    import pymupdf

    from app.extraction.detect import _lines
    out: list[str] = []
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception:  # noqa: BLE001 - an unreadable PDF prints nothing
        return out, ""
    try:
        n = min(FIRST_PAGES, doc.page_count)
        texts = [doc[i].get_text("text", flags=pymupdf.TEXTFLAGS_TEXT) for i in range(n)]
        seen: Counter[str] = Counter()
        first: dict[str, str] = {}
        with_text = 0
        for i in range(n):
            if len(texts[i].strip()) < 10:
                continue
            with_text += 1
            h = doc[i].rect.height
            lines = _lines(doc[i].get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT))
            if i + 1 in covers and roles.get(i + 1) == "cover":
                out.append(texts[i])
            edge = {}
            for _, bb, t in lines:
                if len(t) >= 3 and not h * EDGE_SHARE <= (bb[1] + bb[3]) / 2 <= h * (1 - EDGE_SHARE):
                    edge.setdefault(re.sub(r"\d+", "#", t), t)
            seen.update(edge.keys())
            for k, t in edge.items():
                first.setdefault(k, t)
        need = max(2, math.ceil(RUNNING_SHARE * with_text))
        out += [first[k] for k, c in seen.items() if c >= need]
        return out, "\n".join(texts[:HEAD_PAGES])
    finally:
        doc.close()


def _labelled_running(covers: list[int], labels: list[dict] | None, pieces: list[dict] | None) -> list[str]:
    """The lines the model read as the first page's and cover's header or footer: where a page
    names its document ("REPORT AND ACCOUNTS 2026" at a statement's foot), also on a document of
    one page, where no line can be seen to run over pages."""
    from app.v2.assemble import block_ids
    text = {str(t.get("id")): str(t.get("text") or "") for pg in pieces or [] if pg.get("page") in covers
            for t in pg.get("text") or [] if isinstance(t, dict)}
    out: list[str] = []
    for lb in labels or []:
        if isinstance(lb, dict) and lb.get("page") in covers:
            for b in lb.get("blocks") or []:
                if isinstance(b, dict) and b.get("type") == "header_footer":
                    out += [text.get(i, "") for i in block_ids(b)]
    return out


def title_words(schema: dict, pdf_bytes: bytes | None, labels: list[dict] | None = None,
                pieces: list[dict] | None = None) -> tuple[str, str]:
    """(the document's own title words, the first pages' text for its fiscal calendar), given the
    PDF, and the labelled pages and their pieces (the model's reading of each page) when at hand."""
    covers = cover_pages(schema)
    words = _read_words(schema, covers) + _labelled_running(covers, labels, pieces)
    head = ""
    if pdf_bytes:
        printed, head = _printed_words(pdf_bytes, covers, _roles(schema))
        words += printed
    return "\n".join(w for w in words if w and w.strip()), head or "\n".join(words)


# ------------------------------------------------------------------ the document's title


def doc_title(schema: dict) -> str | None:
    """The document's own printed title: its cover's title (the hero's), else its first page's,
    else its deck cover's (a covering letter's PDF), else a heading on a page the model calls a
    cover ("Investor and Analyst Presentation" under the company's name); as printed (as the model
    read it where the line kept is cut mid-phrase), never the company's name alone. None when it
    prints none."""
    from app.extraction.page_titles import is_the_company, key
    from app.render import site_v2
    from app.v2.assemble import mid_phrase
    doc = site_v2.normalise(schema)
    company = (schema.get("metadata") or {}).get("company")
    covers = cover_pages(schema)
    front = site_v2.front_section(doc)
    pages = {p.get("page"): p for p in doc.get("pages") or []}
    cands: list[tuple[str, str]] = [(front["heading_plain"] if front else "", "")]
    for n in covers:
        p = pages.get(n) or {}
        model = " ".join(str(p.get("model_title") or "").split())
        cands += [(str(p.get("title") or ""), model), (model, model)]
    first = min(covers)
    for s in doc.get("sections") or []:
        for b in s.get("blocks") or []:
            n = b.get("page") or (b.get("source") or {}).get("page")
            # a heading on a cover: one the model calls a cover, or the deck's own cover after a letter
            if b.get("type") == "heading" and n in covers and \
                    ((pages.get(n) or {}).get("page_role") == "cover" or n != first):
                words: list[str] = []
                _strings(b.get("runs") or b.get("text") or [], schema.get("figures") or {}, words)
                cands.append((" ".join(words), ""))
    from app.extraction.dates import parse_date
    from app.extraction.detect import _LEGAL_SUFFIX         # (its legal form, as is_the_company drops it)
    core = key(_LEGAL_SUFFIX.sub("", " " + str(company or "")).strip()).split()
    for t, model in cands:
        t = " ".join(t.split())
        if t and mid_phrase(t) and model.startswith(t) and len(model) > len(t):
            t = model
        words = key(t).split()
        # never the company's name alone, nor the short form of it a cover sets as a logo
        # ("HINDALCO" for Hindalco Industries Limited, "Dr. Reddy's"), nor a date alone
        # ("September 2025" on a cover)
        if words and not is_the_company(t, company) and words != core[:len(words)] and not parse_date(t):
            return t
    return None


# ------------------------------------------------------------------ deciding


def decide(schema: dict, pdf_bytes: bytes | None, labels: list[dict] | None = None,
           pieces: list[dict] | None = None) -> dict:
    """{"printed", "title", "site_path"} for the document's metadata (see the module's note), from
    the assembled document, the PDF, and the labelled pages with their pieces."""
    from app.extraction.detect import fiscal_start, stated
    m = schema["metadata"]
    words, head = title_words(schema, pdf_bytes, labels, pieces)
    fs = fiscal_start(head, m.get("currency"))
    said = stated(words, fs)
    fy = m.get("fiscal_year")
    year = fy in said["years"]
    period = year if m.get("period") in (None, "fy") else (m["period"], fy) in said["periods"]
    title = doc_title(schema)
    # whether the title itself says the period shown (then the hero doesn't say it again)
    own = stated(title or "", fs)
    in_title = (m["period"], fy) in own["periods"] if period and m.get("period") not in (None, "fy") else fy in own["years"]
    out = {"printed": {"year": year, "period": period, "in_title": bool(in_title and (year or period))},
           "title": title}
    out["site_path"] = site_path({**m, **out}, fs)
    return out


def is_title(m: dict, text: str | None) -> bool:
    """`text` is the document's printed title (as `decide` found it)."""
    return bool(text) and " ".join(str(text).split()) == m.get("title")


def _title_key(text: str | None) -> list[str]:
    return re.findall(r"\w+", unicodedata.normalize("NFKC", str(text or "")).casefold())


def says_title(m: dict, text: str | None) -> bool:
    """`text` says the document's printed title, word for word (its case and marks aside): a
    heading the page would otherwise show right under the title it repeats."""
    return bool(m.get("title")) and _title_key(text) == _title_key(m["title"])


def legacy(m: dict) -> bool:
    """A document built before docmeta: named by its period and kind as entered, as it always was."""
    return m.get("printed") is None


def period_shown(m: dict) -> str:
    """The report's period as the PDF states it ("Q2 FY27"; its year alone when it states no
    period: "FY2026"), "" when it states neither."""
    pr = m.get("printed")
    if pr is None or pr.get("period"):
        return str(m.get("period_label") or "")
    if pr.get("year"):
        return str(m.get("fiscal_year_label") or f"FY{m['fiscal_year']}")
    return ""


def period_extra(m: dict) -> str:
    """The printed period, when the document's printed title doesn't state it itself ("Q2 FY27
    Results", "... for the Quarter ended 30th June, 2026" do); else ""."""
    return "" if (m.get("printed") or {}).get("in_title") else period_shown(m)


def kind_shown(m: dict, labels: dict[str, str]) -> str:
    """The report's kind in `labels`' words: only for a document built before docmeta (as it always
    was); never claimed otherwise."""
    return labels.get(m.get("report_type"), "") if legacy(m) else ""


def name(m: dict) -> str:
    """The report's name for its web page's title, report.md, description and structured data: the
    PDF's own printed title, else the period it prints (a document built before: its period and
    kind as entered)."""
    from app.render.site import REPORT_TYPE_TITLE
    if legacy(m):
        return f"{m.get('period_label') or ''} {REPORT_TYPE_TITLE.get(m.get('report_type'), '')}".strip()
    return m.get("title") or period_shown(m)


def listing_labels(m: dict) -> tuple[str, str]:
    """(period label, name) a list of the company's reports names this one by: the period it
    prints (unless its title says it) and its printed title; the company's name when it prints
    neither. A document built before: its period and kind label as entered."""
    from app.render.site import REPORT_TYPE_LABEL
    if legacy(m):
        return str(m.get("period_label") or ""), REPORT_TYPE_LABEL.get(m.get("report_type"), "")
    if m.get("title"):
        return period_extra(m), m["title"]
    return period_shown(m), ("" if period_shown(m) else str(m.get("company") or ""))


# ------------------------------------------------------------------ the web address


def _slug(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", "-", re.sub(r"['’]", "", t)).strip("-")


# where a title's phrase ends inside it: a comma, colon, semicolon, bar or a dash set apart
_PHRASE_END = re.compile(r"(?:[,;:|]|\s[–—-])\s")


def _whole(text: str) -> str:
    """`text` without a phrase it stops in the middle of: joining marks at its ends, and the words
    after the last word a title-case title can end on (assemble.mid_phrase: "... Results for the"
    -> "... Results")."""
    from app.v2.assemble import mid_phrase
    t = " ".join(text.split()).strip(" ,;:|/&+-–—(")
    while t and mid_phrase(t):
        t = t.rsplit(" ", 1)[0].strip(" ,;:|/&+-–—(") if " " in t else ""
    return t


def title_slug(title: str | None) -> str:
    """A title as a web address part: its letters and digits, lower case, joined by hyphens; "" when
    it has no Latin letters to spell it with. A title longer than TITLE_SLUG_MAX is cut after a whole
    word, back to where a phrase of it ends when it has one there, and never on a word its phrase
    goes on after (_whole)."""
    t = " ".join((title or "").split())
    if not re.search(r"[a-z]", _slug(t)):
        return ""
    if len(_slug(t)) > TITLE_SLUG_MAX:
        words, kept = t.split(" "), []
        for w in words:
            if kept and len(_slug(" ".join(kept + [w]))) > TITLE_SLUG_MAX:
                break
            kept.append(w)
        cut = " ".join(kept)
        ends = [m.start() for m in _PHRASE_END.finditer(cut + " ")]
        if ends and _slug(cut[:ends[-1]]):
            cut = cut[:ends[-1]]
        t = _whole(cut) or cut
    s = _slug(t)
    return s[:TITLE_SLUG_MAX].rstrip("-") if len(s) > TITLE_SLUG_MAX else s


def address_title(m: dict, fy_start: int | None = None) -> str:
    """The title's words for the web address: without the period phrases its year and period parts
    already say ("Q2 FY27 Results" under /fy2027/q2/ -> "Results"; "... Financial Results for the
    Quarter ended 30th June, 2026" under /fy2027/q1/ -> "... Financial Results"), as detect.stated
    reads them, and without a phrase that removal leaves cut (_whole)."""
    from app.extraction.detect import fiscal_start, stated
    t = unicodedata.normalize("NFKC", " ".join(str(m.get("title") or "").split()))
    pr = m.get("printed") or {}
    if not t or not (pr.get("year") or pr.get("period")):
        return t
    fy, period = m.get("fiscal_year"), m.get("period") or "fy"
    fs = fy_start if fy_start is not None else fiscal_start("", m.get("currency"))
    drop = [(a, b) for a, b, periods, years in stated(t, fs)["spans"]
            if (pr.get("period") and (period, fy) in periods)
            or (pr.get("year") and not periods and years == {fy})]
    if not drop:
        return t
    keep = [c for i, c in enumerate(t) if not any(a <= i < b for a, b in drop)]
    return _whole("".join(keep))


def site_path(m: dict, fy_start: int | None = None) -> str:
    """The report's web address (see the module's note): the year and period the PDF prints, then
    its printed title without the period they already say ("/fy2027/q2/results/" for "Q2 FY27
    Results", "/fy2026/<title>/", "/<title>/"); "/report/" when it prints none of them
    (reports.unique_site_path tells two such reports apart). `fy_start`: the month the report's
    fiscal year starts (detect.fiscal_start), for a title that dates its period ("Quarter ended
    30th June, 2026"). A document built before docmeta: "/fy<year>/<period>/<kind>/", as it
    always was."""
    from app.render.site import REPORT_TYPE_SLUG
    period = m.get("period") or "fy"
    if legacy(m):
        kind = REPORT_TYPE_SLUG.get(m.get("report_type"), REPORT_TYPE_SLUG["other"])
        return f"/fy{m['fiscal_year']}/{kind}/" if period == "fy" else f"/fy{m['fiscal_year']}/{period}/{kind}/"
    pr = m["printed"]
    segs = []
    if pr.get("year"):
        segs.append(f"fy{m['fiscal_year']}")
    if pr.get("period") and period != "fy":
        segs.append(period)
    if slug := title_slug(address_title(m, fy_start)):
        segs.append(slug)
    return "/" + "/".join(segs or [REPORT_TYPE_SLUG["other"]]) + "/"

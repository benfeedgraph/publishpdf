"""Presentation hints for the web edition of a PDF: question headings, bullets, links,
where visuals sit and how wide they are, and the PDF's own index as navigation.

Nothing here creates, rounds or recomputes a number that is shown. Hints come from block
positions and text structure; figures are only ever referenced by id.
"""

from __future__ import annotations

import re
from decimal import Decimal

from app.extraction.pdf import direction_mark, lead_list_mark, lead_mark, list_mark

def _fig_of(schema: dict, runs: list[dict]) -> dict | None:
    for r in runs:
        if "f" in r:
            f = schema["figures"][r["f"]]
            if f.get("status") == "active":
                return f
    return None


# ------------------------------------------------------------------ FAQ-style reports

# a numbered question: "Q1." "Q 2:" "Q3)" — the number is followed by its separator, so a
# quarter ("Q2 FY27 Results") is never one (as layout._QMARK)
_QMARK_TEXT = re.compile(r"^\s*(Q\s?\d{1,3}(?=\s*[.:)])|\([a-z]\))")


def question_parts(schema: dict, sec: dict) -> tuple[list[dict], list[dict]] | None:
    """A numbered-question heading split into (marker runs, question runs), e.g.
    [Q1] + [What is …?]. Nothing is re-typed: the marker is the heading's own first run
    (a figure when it carries a digit), and only the separating punctuation is trimmed."""
    runs = sec.get("heading") or []
    if not runs:
        return None
    first = runs[0]
    first_text = schema["figures"][first["f"]]["raw"] if "f" in first else first["t"]
    # the separator may be the next run ("Q1" read as a figure, then ". What is …")
    probe = first_text + (runs[1].get("t", "") if "f" in first and len(runs) > 1 else "")
    m = _QMARK_TEXT.match(probe)
    if not m or m.end() > len(first_text):
        return None
    if "f" in first:
        marker, rest = [first], [dict(r) for r in runs[1:]]
    else:
        marker, tail = [{"t": m.group(1)}], first["t"][m.end():]
        rest = ([{"t": tail}] if tail else []) + [dict(r) for r in runs[1:]]
    if rest and "t" in rest[0]:
        rest[0]["t"] = rest[0]["t"].lstrip(" .:)–-")
    rest = [r for r in rest if "f" in r or r["t"]]
    return (marker, rest) if rest else None


def is_faq(schema: dict) -> bool:
    return sum(1 for s in schema["sections"] if question_parts(schema, s)) >= 3


def bullet_runs(b: dict) -> list[dict] | None:
    """A paragraph that starts with a list glyph, returned without the glyph (so the
    page can draw its own marker); None for ordinary paragraphs."""
    runs = b.get("runs") or []
    if not runs:
        return None
    t = runs[0]["t"].lstrip() if "t" in runs[0] else ""
    # (a direction mark in a run of its own, coloured, before a value — "▲" then "28%" — says
    # which way the value moved: the paragraph is that value, not a list item)
    if t and len(t) == 1 and direction_mark(t) and b.get("list") is None:
        after = "".join(r.get("t", "") if "t" in r else "#" for r in runs[1:2]).lstrip()
        if not after or after[0].isdigit() or "f" in runs[1]:
            return None
    # any mark the extractor read as a list item's bullet ("➢", "✓") is drawn by the page instead
    marked = bool(t) and b.get("list") is not None and lead_mark(t[0])
    if not t or (not (lead_list_mark(t) or len(t) == 1 and list_mark(t)) and not marked):
        # a point the extractor found in a list (one nested under a bullet, whose own mark the
        # PDF drew rather than typed) is a list item all the same
        return runs if b.get("list") is not None else None
    head = t[1:].lstrip()
    # a direction mark set alone before a number ("▲" then the figure "28%") says how the value
    # moved: it is the value's, never a list's bullet (pdf.lead_list_mark reads "▲ 28%" so too)
    nxt = runs[1] if len(runs) > 1 else {}
    if not head and direction_mark(t[0]) and ("f" in nxt or nxt.get("t", "").lstrip()[:1].isdigit()):
        return runs if b.get("list") is not None else None
    return ([{**runs[0], "t": head}] if head else []) + runs[1:]


def _next_column(a: dict, b: dict) -> bool:
    """b is set in the next column or panel of the page, not under a: on the same page, wholly to
    the right of a and starting above a's foot (the right panel's points after the left panel's).
    Its points are a list of their own."""
    sa, sb = a.get("source") or {}, b.get("source") or {}
    ba, bb = sa.get("bbox"), sb.get("bbox")
    return bool(ba and bb) and sa.get("page") == sb.get("page") and bb[0] >= ba[2] and bb[1] < ba[3]


def nest_lists(blocks: list[dict], apart: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """List items (paragraphs with the extractor's list level) as nested HTML lists: each item
    gets the markup that opens it ("list_open", before its <li>) and closes it ("list_close",
    after its text), so consecutive items read as one <ul> with their nesting (depths from
    layout.list_depths). Blocks shown inside a picture (``apart``) are left as they are."""
    from app.extraction.layout import list_depths
    out = [dict(b) for b in blocks]

    def item(b: dict) -> bool:
        return b["type"] == "paragraph" and b.get("list") is not None and b["id"] not in apart and bullet_runs(b) is not None

    i = 0
    while i < len(out):
        if not item(out[i]):
            i += 1
            continue
        j = i + 1
        while j < len(out) and item(out[j]) and not _next_column(out[j - 1], out[j]):
            j += 1
        run = out[i:j]
        cur = 0
        levels = [int(b["list"]) for b in run]
        # (points that go on with a list broken off on the page before: under an item standing
        # for the point they belong to, unmarked — _list_resumed)
        base = run[0].get("list_base")
        lift = base is not None and base < levels[0]
        depths = list_depths([base] + levels)[1:] if lift else list_depths(levels)
        # (notes numbered one after another, their numbers printed with them, are an ordered list)
        tag = "ol" if all(b.get("numbered") for b in run) else "ul"
        for k, (b, d) in enumerate(zip(run, depths)):
            b["list_close"] = ""
            if k == 0:
                b["list_open"] = (f'<{tag} class="doc-list doc-num">' if tag == "ol" else '<ul class="doc-list">') \
                    + ('<li class="doc-list-on">' + "<ul>" * d if lift else "")
                cur = d if lift else 0
            elif d > cur:
                b["list_open"] = "<ul>"
            else:
                b["list_open"] = ""
                run[k - 1]["list_close"] += "</li>" + "</ul></li>" * (cur - d)
            cur = d
        run[-1]["list_close"] += "</li>" + "</ul></li>" * cur + f"</{tag}>"
        i = j
    return out


# ------------------------------------------------------------------ document layout
# The "document" layout keeps the PDF's own order and arrangement. These helpers derive
# presentation hints from block positions only — never from, or into, figure values.


def document_layout(schema: dict, visuals: dict) -> dict[str, dict]:
    """Per visual block: its width as a share of the page's text column (so a small chart
    stays small, as in the PDF) and whether body text runs beside it (so it floats on the
    same side, the way the PDF wraps text around it)."""
    paras: dict[int, list[list[float]]] = {}
    for s in schema["sections"]:
        for b in s["blocks"]:
            if b["type"] == "paragraph" and b.get("source", {}).get("bbox"):
                paras.setdefault(b["source"]["page"], []).append(b["source"]["bbox"])
    # The document's usual text column, for pages that have no body text of their own.
    spans = sorted((min(p[0] for p in ps), max(p[2] for p in ps)) for ps in paras.values())
    usual = spans[len(spans) // 2] if spans else None
    out: dict[str, dict] = {}
    for s in schema["sections"]:
        for b in s["blocks"]:
            if b["id"] not in visuals:
                continue
            pg, (x0, y0, x1, y1) = b["source"]["page"], b["source"]["bbox"]
            col = paras.get(pg) or []
            ref = [(p[0], p[2]) for p in col] or ([usual] if usual else [])
            cx0 = min([r[0] for r in ref] + [x0])
            cx1 = max([r[1] for r in ref] + [x1])
            width = max(1.0, cx1 - cx0)
            share = min(100, max(30, round(100 * (x1 - x0) / width)))
            side = "right" if (x0 + x1) / 2 > (cx0 + cx1) / 2 else "left"
            # Text beside the visual: overlaps it vertically and starts clear of it on the
            # other side (it may run full width again below the visual, as wrapped text does).
            beside = [p for p in col if p[1] < y1 - 6 and p[3] > y0 + 6 and
                      ((side == "right" and p[0] <= x0 - 60) or (side == "left" and p[2] >= x1 + 60))
                      and not (p[0] >= x0 - 8 and p[2] <= x1 + 8)]
            centred = abs((x0 + x1) / 2 - (cx0 + cx1) / 2) < 0.1 * width
            out[b["id"]] = {"w": share, "float": side if beside and share <= 62 and not centred else None}
    return out


def document_order(schema: dict, layout: dict[str, dict], apart: set[str] | frozenset[str] = frozenset()) -> dict[str, list[dict]]:
    """Blocks per section in PDF reading order, except that a floated visual moves just
    before the first paragraph that wraps around it (a float must precede its text).
    ``apart``: blocks shown inside a picture (the cover, a graphic) — never joined with text
    from another page, or that text would be hidden with them.

    Every page opens a section of its own (schema_builder), so a sentence carried over a page
    break can end the previous section: the first paragraph of an untitled page's section is
    joined to it as it would be within one section."""
    out: dict[str, list[dict]] = {}
    prev: str | None = None
    for s in schema["sections"]:
        blocks = list(s["blocks"])
        for b in [x for x in blocks if layout.get(x["id"], {}).get("float")]:
            pg, (x0, y0, x1, y1) = b["source"]["page"], b["source"]["bbox"]
            i = blocks.index(b)
            for j, p in enumerate(blocks[:i]):
                bb = p.get("source", {}).get("bbox")
                if p["type"] == "paragraph" and p["source"]["page"] == pg and bb and bb[1] < y1 - 6 and bb[3] > y0 + 6:
                    blocks.insert(j, blocks.pop(i))
                    break
        # (both only from the previous page's last block: notes and a footer the PDF sets at
        # that page's foot are read before this page's words and stay before them, so each
        # page's words stay under its own anchor)
        if prev is not None and out[prev] and blocks and not s.get("heading"):
            # (a sentence's rest at the head of the page, in lower case, set in the column of a
            # point the page before breaks off over its notes and footer: that point's rest)
            at = _fragment_home(out[prev], blocks[0], apart)
            if at is not None:
                home = out[prev][at]
                out[prev][at] = {**home, "runs": list(home.get("runs") or []) + [{"t": " "}, {"t": "", "pa": blocks[0]["source"]["page"]}]
                                 + list(blocks[0].get("runs") or [])}
                blocks = blocks[1:]
        if prev is not None and out[prev] and blocks and not s.get("heading"):
            joined = _join_across_pages([out[prev][-1], blocks[0]], apart)
            if len(joined) == 1:
                out[prev][-1] = joined[0]
                blocks = blocks[1:]
        if prev is not None and out[prev] and blocks and not s.get("heading"):
            # a list the previous page breaks off goes on with this page's first points
            at, moved = _list_carried_over(out[prev], blocks, apart)
            if moved:
                out[prev] = nest_lists(out[prev][:at] + moved + out[prev][at:], apart)
                blocks = blocks[len(moved):]
            else:
                blocks = _list_resumed(out[prev], blocks, apart)
        out[s["id"]] = nest_lists(mend_lists(_join_across_pages(blocks, apart)), apart)
        prev = s["id"]
    return out


LIST_INDENT_SLACK = 4.0   # points: a point this close to a point's indent on the page before is at its level
FRAGMENT_EDGE = 3.0       # points: a sentence's rest ending this close to a point's right edge is set in its column
FRAGMENT_INDENT = 0.25    # share of a point's width: its rest starts within this of the point's left edge (past its mark)


def _fragment_home(prev: list[dict], b: dict, apart) -> int | None:
    """Where in the page before (`prev`, its blocks in reading order) the block `b` — the first
    on its page — goes on: a paragraph opening in lower case with no mark, set in the column of a
    block on the page before (its right edge at that block's, its left within that block's
    indent, past a point's mark) that ends mid-sentence and is followed on its page only by
    unmarked lines set under it (the page's notes and footer, which the PDF prints at its foot
    and a reader skips): the sentence carried over the page break is that block's rest. None when
    the page before ends with the block itself (_join_across_pages joins those) or when nothing
    fits."""
    src = b.get("source") or {}
    bb, page = src.get("bbox"), src.get("page")
    if b.get("type") != "paragraph" or b.get("list") is not None or b.get("footnote") or b["id"] in apart \
            or not bb or not page or bullet_runs(b) is not None or not _starts_lower_text(b):
        return None
    on = [k for k, x in enumerate(prev) if (x.get("source") or {}).get("page") == page - 1]
    for k in reversed(on):
        x = prev[k]
        xb = (x.get("source") or {}).get("bbox")
        if x.get("type") != "paragraph" or x.get("footnote") or x["id"] in apart or not xb:
            continue
        after = [prev[j] for j in on if j > k]
        if not after:
            return None
        width = xb[2] - xb[0]
        if abs(bb[2] - xb[2]) <= FRAGMENT_EDGE and xb[0] <= bb[0] <= xb[0] + FRAGMENT_INDENT * width:
            runs = x.get("runs") or [{}]
            tail = _run_text(runs[-1]).rstrip() if "t" in runs[-1] else "x"
            if not tail or tail[-1] in ".?!:;\"”’)" or any(
                    a.get("list") is not None or not (a.get("source") or {}).get("bbox")
                    or a["source"]["bbox"][1] < xb[3] - 1 for a in after):
                return None
            return k
        # (an unmarked line in another column — a note at the page's foot — is passed over; a
        # point that isn't the sentence's home ends the search)
        if x.get("list") is not None:
            return None
    return None


def _list_carried_over(prev: list[dict], blocks: list[dict], apart) -> tuple[int, list[dict]]:
    """(where, the points): a page whose first blocks are points of the list the page before
    ends with — that page's last block is a point, and each of these opens at the indent of one
    of its list's points — goes on with that list there, each point at the level of the point it
    lines up with ("- Digital-first …" under the page before's "• FMCG Segment …", not a list of
    its own at the top), up to the first point at that list's top level, which opens the page's
    own list. The first moved point carries its page's anchor, so "#pN" still lands on that
    page's first words. When notes or a footer end the page before, the PDF reads them before
    these points: they stay where they are, after them (nothing is moved)."""
    k = len(prev) - 1
    page = (prev[k].get("source") or {}).get("page")
    if prev[k].get("list") is None or prev[k]["id"] in apart:
        return 0, []
    run = []
    i = k
    while i >= 0 and prev[i].get("list") is not None and (prev[i].get("source") or {}).get("page") == page:
        run.append(prev[i])
        i -= 1
    moved: list[dict] = []
    for b in blocks:
        bb = (b.get("source") or {}).get("bbox")
        if b.get("list") is None or not bb or b["id"] in apart or (b.get("source") or {}).get("page") != (page or 0) + 1:
            break
        match = next((q for q in run if (q.get("source") or {}).get("bbox")
                      and abs(q["source"]["bbox"][0] - bb[0]) <= LIST_INDENT_SLACK), None)
        # (only the broken-off sub-points: a point at the list's own top level starts the page's
        # own list, as the page sets it)
        if match is None or match["list"] <= min(q["list"] for q in run):
            break
        nb = {**b, "list": match["list"]}
        if not moved:
            nb["runs"] = [{"t": "", "pa": b["source"]["page"]}] + list(b.get("runs") or [])
        moved.append(nb)
    return k + 1, moved


def _list_resumed(prev: list[dict], blocks: list[dict], apart) -> list[dict]:
    """This page's first points, when the page before ends with a list and then its notes or
    footer (_list_carried_over moves nothing past them): each point that lines up with a sub-point
    of that list takes that sub-point's level, and the first carries the list's top level as its
    base ("list_base"), so it is drawn nested where the PDF sets it — after the notes, as the PDF
    reads, under a parent that is the point the page before broke off (nest_lists)."""
    if not prev or not blocks:
        return blocks
    page = (prev[-1].get("source") or {}).get("page")
    k = len(prev) - 1
    while k >= 0 and prev[k].get("list") is None and (prev[k].get("source") or {}).get("page") == page:
        k -= 1
    if k < 0 or k == len(prev) - 1 or (prev[k].get("source") or {}).get("page") != page or prev[k]["id"] in apart:
        return blocks
    run = []
    while k >= 0 and prev[k].get("list") is not None and (prev[k].get("source") or {}).get("page") == page:
        run.append(prev[k])
        k -= 1
    top = min(q["list"] for q in run)
    out = list(blocks)
    first = True
    for n, b in enumerate(out):
        bb = (b.get("source") or {}).get("bbox")
        # (the rest of a sentence the page before broke off, "mitigated through …", stays where
        # the PDF sets it; the points after it go on with the list)
        if first and n == 0 and b.get("list") is None and _starts_lower_text(b):
            continue
        if b.get("list") is None or not bb or b["id"] in apart or (b.get("source") or {}).get("page") != (page or 0) + 1:
            break
        match = next((q for q in run if (q.get("source") or {}).get("bbox")
                      and abs(q["source"]["bbox"][0] - bb[0]) <= LIST_INDENT_SLACK), None)
        if match is None or match["list"] <= top:
            break
        out[n] = {**b, "list": match["list"], **({"list_base": top} if first else {})}
        first = False
    return out


def _starts_lower_text(b: dict) -> bool:
    """The block's text starts with a word in lower case (a sentence's carried-over rest)."""
    t = "".join(r.get("t", "") for r in (b.get("runs") or [])[:2]).lstrip()
    w = t.split()[0] if t.split() else ""
    return w.isalpha() and w.islower()


def _directly_below(a: dict, b: dict) -> bool:
    """b starts right under a on the same page (a wrapped line), not further down. Without
    positions, adjacency in reading order is all there is to go on."""
    sa, sb = a.get("source") or {}, b.get("source") or {}
    if not (sa.get("bbox") and sb.get("bbox")) or sa.get("page") != sb.get("page"):
        return sa.get("page") == sb.get("page")
    gap = sb["bbox"][1] - sa["bbox"][3]
    return -2 <= gap <= 14


def _set_in_from(a: dict, b: dict) -> bool:
    """b starts right of where bullet a starts (its mark): a wrapped line of the bullet's text set
    under that text, never a paragraph of its own set at the list's edge, flush with the marks
    ("• Enterprise Risk Management System" over "ESG topics to be contextualised …"). Without
    positions, as before: it may be."""
    sa, sb = (a.get("source") or {}).get("bbox"), (b.get("source") or {}).get("bbox")
    return not (sa and sb) or sb[0] > sa[0] + 1


_INLINE_BULLET = re.compile(r"\s[•▪●]\s")


def mend_lists(blocks: list[dict]) -> list[dict]:
    """Lists as the PDF meant them. Runs are only regrouped, never re-typed:
    - bullets the PDF ran into one paragraph ("…accuracy • E-Commerce sales…") split back
      into separate bullets;
    - a bullet's wrapped line that came out as its own paragraph ("…CAGR of 11% and Segment"
      | "Results grew at CAGR of 27%") joins its bullet again."""
    split: list[dict] = []
    for b in blocks:
        if b["type"] != "paragraph" or b.get("footnote") or \
                not any("t" in r and _INLINE_BULLET.search(r["t"]) for r in b.get("runs") or []):
            split.append(b)
            continue
        pieces: list[list[dict]] = [[]]
        for r in b["runs"]:
            if "t" not in r:
                pieces[-1].append(r)
                continue
            parts = _INLINE_BULLET.split(r["t"])
            for k, t in enumerate(parts):
                if k:
                    pieces.append([{"t": "• "}])
                if t:
                    pieces[-1].append({**r, "t": t})
        pieces = [p for p in pieces if any(("f" in r) or r.get("t", "").strip(" •") for r in p)]
        split.extend({**b, "id": b["id"] if k == 0 else f"{b['id']}~{k}", "runs": p} for k, p in enumerate(pieces))
    out: list[dict] = []
    for b in split:
        prev = out[-1] if out else None
        if prev and prev["type"] == b["type"] == "paragraph" and not (prev.get("footnote") or b.get("footnote")) \
                and bullet_runs(prev) is not None \
                and bullet_runs(b) is None and b.get("list") is None and prev.get("runs") and b.get("runs") and not prev.get("_mended") \
                and _directly_below(prev, b) and _set_in_from(prev, b):
            last = prev["runs"][-1]
            tail = last.get("t", "x").rstrip() if "t" in last else "x"
            if tail and tail[-1] not in ".?!:;\"”’)":
                out[-1] = {**prev, "runs": prev["runs"] + [{"t": " "}] + b["runs"], "_mended": True}
                continue
        out.append(b)
    return out


def _run_text(r: dict) -> str:
    return r.get("t", "")


def _join_across_pages(blocks: list[dict], apart: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """A sentence the PDF carries over a page break ("…grew 28%" | next page "YoY, while…")
    is one paragraph again: the last paragraph on a page that doesn't end a sentence is
    joined with the first paragraph of the next page. Runs are concatenated, not re-typed.
    A block shown inside a picture is never joined with one shown as text (``apart``)."""
    out: list[dict] = []
    for b in blocks:
        # (only the page's last block: notes at its foot stand between a sentence and the rest
        # of it on the next page, and the PDF reads them first)
        prev = out[-1] if out else None
        if prev and (prev["id"] in apart) == (b["id"] in apart) and not (prev.get("footnote") or b.get("footnote")) \
                and prev["type"] == b["type"] == "paragraph" and bullet_runs(b) is None \
                and b.get("source", {}).get("page") == (prev.get("source", {}).get("page") or 0) + 1 + prev.get("_extra_pages", 0):
            tail = _run_text(prev["runs"][-1]).rstrip() if prev["runs"] and "t" in prev["runs"][-1] else "x"
            if tail and tail[-1] not in ".?!:;\"”’)":
                # (where the next page's words start, the paragraph carries that page's anchor:
                # a "#pN" link lands on them, and each page's words stay under its own anchor)
                out[-1] = {**prev, "runs": prev["runs"] + [{"t": " "}, {"t": "", "pa": b["source"]["page"]}] + b["runs"],
                           "_extra_pages": prev.get("_extra_pages", 0) + 1}
                continue
        out.append(b)
    return out


def inline_anchors(order: dict[str, list[dict]], hidden: set[str] | frozenset[str] = frozenset()) -> dict[int, str]:
    """{page: section} for the pages whose anchor a paragraph carried over a page break holds
    where that page's words start (_join_across_pages), in the sections shown."""
    out: dict[int, str] = {}
    for sid, blocks in order.items():
        if sid in hidden:
            continue
        for b in blocks:
            for r in b.get("runs") or []:
                if "pa" in r:
                    out.setdefault(r["pa"], sid)
    return out


def _text_columns(schema: dict) -> tuple[dict, dict, dict]:
    """Per page: where its running text (lines of more words than a label) starts and ends, every
    block's box, and the page's width."""
    from app.extraction.layout import LABEL_MAX_WORDS
    from app.render.site import _words
    column: dict[int, tuple[float, float]] = {}
    boxes: dict[int, list] = {}
    for s in schema["sections"]:
        for b in s["blocks"]:
            pg, bb = (b.get("source") or {}).get("page"), (b.get("source") or {}).get("bbox")
            if pg and bb:
                boxes.setdefault(pg, []).append((b["id"], bb))
                if b["type"] == "paragraph" and _words(b) > LABEL_MAX_WORDS and not b.get("footnote"):
                    x0, x1 = column.get(pg, (bb[0], bb[2]))
                    column[pg] = (min(x0, bb[0]), max(x1, bb[2]))
    return column, boxes, {pi.get("page"): pi.get("width") for pi in schema.get("pages") or []}


def _centred(bid: str, bb: list, pg: int, column: dict, boxes: dict, width: dict) -> bool:
    """A line set centred on its page's text column: on a page whose running text spans most of its
    width (a column of text, not a slide), narrower than half that column, its middle within its
    own line height of the column's middle, and nothing else on the page beside it at its height —
    a title set centred, never a caption in a row of pictures or a short line at the left margin."""
    if pg not in column or not width.get(pg):
        return False
    x0, x1 = column[pg]
    h = bb[3] - bb[1]
    return x1 - x0 >= 0.6 * width[pg] and bb[2] - bb[0] < 0.5 * (x1 - x0) and bb[0] - x0 > h \
        and abs((bb[0] + bb[2]) / 2 - (x0 + x1) / 2) <= h \
        and not any(o != bid and ob[1] < bb[3] and ob[3] > bb[1] for o, ob in boxes.get(pg, []))


def heading_nested(schema: dict, ids: set[str]) -> set[str]:
    """Of the heading-like lines (heading_like), those set flush left under a centred one on their
    page — not centred themselves, starting left of where it starts ("Standalone" and
    "Consolidated" under the centred "Highlights" of a press release): one level below it, as the
    PDF nests them, up to the next centred one."""
    column, boxes, width = _text_columns(schema)
    out: set[str] = set()
    for s in schema["sections"]:
        top: dict[int, list] = {}
        for b in s["blocks"]:
            pg, bb = (b.get("source") or {}).get("page"), (b.get("source") or {}).get("bbox")
            if b["id"] not in ids or not bb:
                continue
            if _centred(b["id"], bb, pg, column, boxes, width):
                top[pg] = bb
            elif pg in top and bb[0] < top[pg][0]:
                out.add(b["id"])
    return out


_NOTED_WORD = re.compile(r"^[^\W\d_]{2,}\d{1,2}$")   # a word with a note's number set against it: "HIGHLIGHTS1"


def heading_like(schema: dict) -> set[str]:
    """Short title lines the PDF sets above a table or chart ("Index") — shown as headings. On a
    page of running text, also a short line set wholly in bold over the text that follows it on
    its page ("FMCG – CIGARETTES" in a press release), or alone on its line and centred on the
    page's text column ("Media Statement", "Highlights"): the PDF's own section heading, set at
    body size. Only lines that can be titles at all (layout.not_a_title): never a lone mark or a
    number, nor a line holding a figure (a date, an amount); a last word with its note's number
    set against it ("PERFORMANCE HIGHLIGHTS¹", read as one identifier) is still a word."""
    from app.extraction.layout import LABEL_MAX_WORDS, not_a_title
    from app.render.site import REFLOW_MIN_WORDS, _words
    words: dict[int, int] = {}
    for s in schema["sections"]:
        for b in s["blocks"]:
            if b["type"] == "paragraph" and (b.get("source") or {}).get("page"):
                words[b["source"]["page"]] = words.get(b["source"]["page"], 0) + _words(b)
    column, boxes, width = _text_columns(schema)
    figures = schema.get("figures") or {}

    def plain(runs: list[dict]) -> bool:
        """Words only: text runs, the last one possibly a word with its note's number."""
        for k, r in enumerate(runs):
            if "t" in r:
                continue
            f = figures.get(r.get("f")) if isinstance(figures, dict) else None
            if not (k == len(runs) - 1 and f and f.get("kind") == "identifier" and _NOTED_WORD.match(f.get("raw") or "")):
                return False
        return True

    def all_bold(x: dict) -> bool:
        return all(r.get("b") for r in x.get("runs") or [] if (r.get("t") or "").strip() or "f" in r)

    # the sections whose heading is set inside their page, under a section that opened it first (a
    # column's label on a colour bar below the slide's title)
    opened: set = set()
    inner: set[str] = set()
    for s in schema["sections"]:
        sp = (s.get("source") or {}).get("page")
        if sp is not None and sp in opened and s.get("heading"):
            inner.add(s["id"])
        opened.add(sp)

    ids = set()
    for s in schema["sections"]:
        bl = s["blocks"]
        for i, b in enumerate(bl[:-1]):
            if b["type"] != "paragraph":
                continue
            pg = (b.get("source") or {}).get("page")
            nxt, before = bl[i + 1], (bl[i - 1] if i else None)
            bb, nb = (b.get("source") or {}).get("bbox"), (nxt.get("source") or {}).get("bbox")
            pb = (before.get("source") or {}).get("bbox") if before and (before.get("source") or {}).get("page") == pg else None
            # (a picture set up beside the line, sharing none of its width and ending where the line
            # starts — a logo over and to the side of the heading — is not over it; a picture running
            # on down beside the line is a column of its own, the line no title standing alone)
            if pb and before["type"] != "paragraph" and bb and (pb[2] <= bb[0] or pb[0] >= bb[2]) and pb[3] <= bb[1] + 1:
                pb = None
            text_all = "".join(r.get("t", "") for r in b.get("runs") or [])
            # (standing alone: space above it — half its own height at least — and running text after
            # it on its page, more words than a label, or the points of a list; or set centred, alone
            # on its line; a bold line over another short line, a bold lead-in or a bold first word of
            # a paragraph is emphasis)
            # (nor a label that introduces what follows it, "Note: …": a colon in it)
            under = nxt["type"] == "paragraph" and (nxt.get("source") or {}).get("page") == pg and \
                bool(nb) and bool(bb) and nb[1] >= bb[3] - 1 and \
                (bullet_runs(nxt) is not None or _words(nxt) > LABEL_MAX_WORDS)
            bold = bool(b.get("runs")) and all_bold(b) and len(text_all.split()) <= LABEL_MAX_WORDS and \
                ":" not in text_all and words.get(pg, 0) >= REFLOW_MIN_WORDS and b.get("list") is None and \
                not b.get("footnote") and bool(bb) and (pb is None or bb[1] - pb[3] >= 0.5 * (bb[3] - bb[1])) and \
                (under or _centred(b["id"], bb, pg, column, boxes, width))
            # (not the first words under its section's own heading — nothing but a lone number or
            # mark between them: it leads that section's text, and made a heading too, the two
            # would stand stacked over one body, "1. Material Accounting Policies" over "Statement
            # of Compliance", or a label inside the panel its section heads)
            leads = bool(s.get("heading")) and all(x["type"] == "paragraph" and not any(
                ch.isalpha() for r in x.get("runs") or [] for ch in (r.get("t") or "")) for x in bl[:i])
            if bold and leads:
                bold = False
            # (nor one line of a run of bold labels set one under another at one left edge, line
            # after line — "Diversity, Equity and Inclusion / Human Rights / Learning and
            # Development": the last of them has text after it, yet it is an item of that run)
            if bold and pb is not None and before["type"] == "paragraph" and all_bold(before) and \
                    len("".join(r.get("t", "") for r in before.get("runs") or []).split()) <= LABEL_MAX_WORDS and \
                    abs(pb[0] - bb[0]) <= 2 and bb[1] - pb[3] <= 1.5 * (bb[3] - bb[1]):
                bold = False
            # (a title over a table or chart is set apart from the running text, in bold; a line in
            # the running text's own plain type under the last chart of its page — a colour key,
            # "Environment / Social Governance" — names none of them)
            over = nxt["type"] in ("table", "chart") and (all_bold(b) or not (bb and nb and nb[3] <= bb[1] + 1))
            # (nor a chart's or table's title set first under a heading set inside its page — a
            # column's label on its bar, "Immense headroom for Growth", with the column's chart and
            # its title "Per capita consumption (in Kgs)" under it: the label heads that column, the
            # title is a label inside it, and made a heading too the two would stand stacked over the
            # one chart, as above. Under the heading that opens its page — the slide's own title —
            # a chart's title stays the first heading of the page's body)
            if over and leads and s["id"] in inner:
                over = False
            if not over and not bold:
                continue
            # (a short line before a table or chart titles it only when set over it — sharing some of
            # its width, the table or chart running on below the line: one set beside a picture, a
            # box's last line next to a photo on a slide, is that box's text. A line set apart in
            # bold across the chart's width titles it wherever it stands, over or under it; set
            # beside it, sharing none of its width, it is still the box's text)
            if not bold and bb and nb and not (nb[0] < bb[2] and bb[0] < nb[2] and (nb[3] > bb[3] or all_bold(b))):
                continue
            text = text_all.strip()
            # (a line of several letters whose box is taller than it is wide is set running up or
            # down the page: a side tab printed in the margin, "ITC Limited" beside a statement,
            # never the title of the table next to it)
            turned = bool(bb) and len(text) > 1 and bb[3] - bb[1] > bb[2] - bb[0]
            if text and len(text.split()) <= 6 and plain(b["runs"]) and text[-1] not in ".,;:!?" \
                    and not not_a_title(text) and not turned:
                ids.add(b["id"])
    return ids


_LEAD = re.compile(r"^(\s*)([A-Z][\w’'&\- ]{1,30}:)(\s+)")


def lead_label(runs: list[dict]) -> tuple[str, list[dict]] | None:
    """'Vision: Our brands…' -> ('Vision:', [rest]) so the label can be set in bold, as in the PDF."""
    if not runs or "t" not in runs[0]:
        return None
    m = _LEAD.match(runs[0]["t"])
    words = m.group(2).rstrip(":").split() if m else []
    # A label reads like a title ("Vision:", "Fresh Food Business:"), not a clause ("The Company said:").
    if not m or len(words) > 3 or not all(w[0].isupper() or w in ("&", "of", "and") for w in words):
        return None
    rest = runs[0]["t"][m.end():]
    return m.group(2), ([{**runs[0], "t": rest}] if rest else []) + runs[1:]


_WRAP_HYPHEN = re.compile(r"(?<=[a-z])- (?=[a-z])")
_URL_START = re.compile(r"^(https?://|www\.)", re.I)
_URL_CONT = re.compile(r"^[A-Za-z0-9\-._~/%#?=&+:]+$")


def _keep_mark_words(runs: list[dict]) -> list[dict]:
    """End each legend mark's nowrap span at its first word boundary, even across styled runs."""
    if not any("mk" in run for run in runs):
        return runs
    out = []
    after_mark = False
    for run in runs:
        if after_mark:
            if "f" in run or "a" in run:
                out.append(run)  # A figure or printed URL is one indivisible inline item.
                continue
            text = run.get("t", "")
            first = re.match(r"\S+", text)
            if first:
                out.append({**run, "t": first[0]})
                if first.end() == len(text):
                    continue  # The word may continue in the next styled run.
                run = {**run, "t": text[first.end():]}
            out[-1] = {**out[-1], "mark_end": True}
        after_mark = "mk" in run
        out.append(run)
    if after_mark:
        out[-1] = {**out[-1], "mark_end": True}
    return out


def linkify(runs: list[dict], figures: dict) -> list[dict]:
    """Web addresses printed in the PDF become links. A link that the PDF wrapped onto the
    next line (…/quarterly-results- ⏎ 2026-2027/…) is re-joined, dropping only the wrap
    space. Figure runs stay whole; their text is untouched."""
    # A compound word the PDF broke at its hyphen ("pay- outs") is re-joined; the hyphen
    # stays, only the line-wrap space goes.
    runs = [{**r, "t": _WRAP_HYPHEN.sub("-", r["t"])} if "t" in r else r for r in runs]
    toks: list[dict] = []
    for r in runs:
        style = {k: r[k] for k in ("b", "i", "em", "c") if r.get(k)}  # emphasis stays with its words
        if "pa" in r:
            toks.append({"pa": r["pa"], "s": "", "st": {}, "keep": {k: r[k] for k in ("rep", "na") if k in r}})   # a page's anchor (_join_across_pages)
        elif "mk" in r:
            toks.append({"mk": r["mk"], "s": "", "st": {}})     # a mark printed among the words (site_v2.inline_marks)
        elif "f" in r:
            toks.append({"f": r["f"], "s": figures[r["f"]]["raw"], "st": style})
        else:
            toks += [{"t": p, "s": p, "st": style} for p in re.split(r"(\s+)", r["t"]) if p]
    if not any(_URL_START.match(t["s"]) for t in toks):
        return _keep_mark_words(runs)
    out: list[dict] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if not _URL_START.match(t["s"]):
            out.append({"t": "", "pa": t["pa"], **t["keep"]} if "pa" in t else {"t": "", "mk": t["mk"]} if "mk" in t
                       else {"f": t["f"], **t["st"]} if "f" in t else {"t": t["s"], **t["st"]})
            i += 1
            continue
        group, href, j = [t], t["s"], i + 1
        while j < len(toks):
            nxt = toks[j]
            if nxt["s"].isspace():
                after = toks[j + 1] if j + 1 < len(toks) else None
                if after and href[-1] in "-/_" and _URL_CONT.match(after["s"]) and re.search(r"[/.\-]", after["s"]):
                    group.append(after)
                    href += after["s"]
                    j += 2
                    continue
                break
            if not _URL_CONT.match(nxt["s"].rstrip(".,;)")):
                break
            group.append(nxt)
            href += nxt["s"]
            j += 1
        trail = re.search(r"[.,;)]+$", href)
        link_runs = [{"f": g["f"]} if "f" in g else {"t": g["s"]} for g in group]
        tail = None
        if trail and "t" in link_runs[-1] and link_runs[-1]["t"].endswith(trail.group()):
            link_runs[-1]["t"] = link_runs[-1]["t"][: -len(trail.group())]
            href, tail = href[: -len(trail.group())], trail.group()
        if href.lower().startswith("www."):
            href = "https://" + href
        out.append({"a": href, "runs": [r for r in link_runs if "f" in r or r["t"]]})
        if tail:
            out.append({"t": tail})
        i = j
    # Merge adjacent text runs back together.
    merged: list[dict] = []
    def style(r: dict) -> dict:
        return {k: r[k] for k in ("b", "i", "em", "c") if r.get(k)}
    for r in out:
        if "t" in r and "pa" not in r and "mk" not in r and merged and "t" in merged[-1] and "pa" not in merged[-1] \
                and "mk" not in merged[-1] \
                and style(r) == style(merged[-1]):
            merged[-1] = {**merged[-1], "t": merged[-1]["t"] + r["t"]}
        else:
            merged.append(r)
    return _keep_mark_words(merged)


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", s.lower()) if w not in {"the", "and", "what", "please", "provide", "company", "how", "has", "been"}}


def index_links(schema: dict, page_count: int | None) -> dict[str, dict[int, str]]:
    """The PDF's own index/contents table: each entry links to the section it names
    (matched on the entry's words among sections that start on the page it cites)."""
    figs = schema["figures"]
    out: dict[str, dict[int, str]] = {}
    for s in schema["sections"]:
        for b in s["blocks"]:
            if b["type"] != "table" or len(b["columns"]) != 1 or len(b["rows"]) < 4:
                continue
            pages = []
            for row in b["rows"]:
                f = _fig_of(schema, row["cells"][0]["runs"]) if row["cells"] else None
                v = f.get("value") if f else None
                pages.append(int(Decimal(v)) if v is not None and Decimal(v) == Decimal(v).to_integral_value() else None)
            if any(p is None or p < 1 or (page_count and p > page_count) for p in pages) or pages != sorted(pages):
                continue
            links = {}
            for i, (row, pg) in enumerate(zip(b["rows"], pages)):
                want = _words(row.get("label_text") or "".join(figs[r["f"]]["raw"] if "f" in r else r["t"] for r in row["label"]))
                cands = [x for x in schema["sections"] if x.get("source", {}).get("page") in (pg, pg - 1) and x.get("heading")] \
                    or [x for x in schema["sections"] if x.get("heading")]
                best = max(cands, key=lambda x: len(want & _words(x.get("heading_text", ""))), default=None)
                if best and len(want & _words(best.get("heading_text", ""))) >= 1:
                    links[i] = best["slug"]
            if links:
                out[b["id"]] = links
    return out


def landing_parts(schema: dict, max_stats: int = 8, max_highlights: int = 8) -> dict:
    """Content for the extractive landing page — all referenced verbatim, never recomputed.

    - stats:      the report's own stat blocks (label + value), in reading order, for tiles.
    - highlights: paragraph blocks from the classified "highlights" section(s) — the report's
                  own summary lines (bullets kept as bullets via bullet_runs in the template).
    - toc:        sections that carry a heading, to link into the full report's anchors.

    Returns block dicts straight from the schema so the template renders them through the
    same fig()/runs() macros as the main page (figures keep their exact PDF string and
    data-fig, so the rendered-page check covers them too)."""
    sections = schema.get("sections") or []
    stats: list[dict] = []
    highlights: list[dict] = []
    for s in sections:
        for b in s["blocks"]:
            if b["type"] == "stat" and len(stats) < max_stats:
                stats.append(b)
        if s.get("type") == "highlights":
            # Same bullet mending as the full report, so a list the PDF ran into one paragraph
            # ("…accuracy • E-Commerce…") reads as separate bullets here too.
            for b in mend_lists(s["blocks"]):
                # Only the report's own prose/bullets here; tables and charts stay in the
                # full report (the landing links to it).
                if b["type"] == "paragraph" and len(highlights) < max_highlights \
                        and any(("f" in r) or r.get("t", "").strip() for r in b.get("runs") or []):
                    highlights.append(b)
    toc = [s for s in sections if s.get("heading") or question_parts(schema, s)]
    return {"stats": stats, "highlights": highlights, "toc": toc}


def plain_excerpt(sec: dict, max_chars: int = 155) -> str:
    """Digit-free summary for meta descriptions: text runs up to the first figure."""
    for b in sec["blocks"]:
        if b["type"] == "paragraph":
            text = ""
            for r in b["runs"]:
                if "f" in r:
                    break
                text += r["t"]
            text = _WRAP_HYPHEN.sub("-", re.sub(r"\s+", " ", text)).strip(" ,;:")
            if len(text) >= 40 and not any(ch.isdigit() for ch in text):
                return text if len(text) <= max_chars else text[:max_chars].rsplit(" ", 1)[0] + "…"
    return ""


# ------------------------------------------------------------------ phone reading order


def _bbox(it: dict) -> list[float] | None:
    src = (it.get("b") or it.get("sec") or {}).get("source") or {}
    return src.get("bbox")


def _xy_cut(items: list[dict]) -> list[dict]:
    """Reading order for one page's blocks, column by column: recursively split at the
    widest clear gap — a vertical gap (between columns, preferred) or a horizontal one
    (between rows) — so a three-column panel reads down each column in turn instead of
    across the columns line by line."""
    if len(items) <= 1:
        return items
    boxes = [_bbox(i) for i in items]

    def best_gap(axis: int) -> tuple[float, float]:
        spans = sorted((b[axis], b[axis + 2]) for b in boxes)
        best, at, end = 0.0, 0.0, spans[0][1]
        for a, b in spans[1:]:
            if a - end > best:
                best, at = a - end, (a + end) / 2
            end = max(end, b)
        return best, at

    vgap, vx = best_gap(0)          # gap along x: columns
    hgap, hy = best_gap(1)          # gap along y: rows
    if vgap >= 6 and vgap * 1.5 >= hgap:
        left = [i for i, b in zip(items, boxes) if (b[0] + b[2]) / 2 < vx]
        right = [i for i, b in zip(items, boxes) if (b[0] + b[2]) / 2 >= vx]
        if left and right:
            return _xy_cut(left) + _xy_cut(right)
    if hgap >= 1.5:
        top = [i for i, b in zip(items, boxes) if (b[1] + b[3]) / 2 < hy]
        bottom = [i for i, b in zip(items, boxes) if (b[1] + b[3]) / 2 >= hy]
        if top and bottom:
            return _xy_cut(top) + _xy_cut(bottom)
    return sorted(items, key=lambda i: (_bbox(i)[1], _bbox(i)[0]))


def reflow_order(items: list[dict]) -> list[dict]:
    """A page's blocks for the phone view: column-aware order, then lines the PDF set as
    separate blocks (centred text, narrow columns) joined back into their paragraph."""
    placed = [i for i in items if _bbox(i)]
    loose = [i for i in items if not _bbox(i)]
    ordered = _xy_cut(placed) + loose
    out: list[dict] = []
    for it in ordered:
        prev = out[-1] if out else None
        if prev and prev["kind"] == it["kind"] == "paragraph" and prev.get("sec") is it.get("sec") \
                and bullet_runs(it["b"]) is None and lead_label(it["b"]["runs"]) is None:
            a, b = prev["_box"], _bbox(it)
            overlap = min(a[2], b[2]) - max(a[0], b[0])
            line = min(a[3] - a[1], b[3] - b[1], 16)
            ends = "".join(r.get("t", "") for r in prev["b"]["runs"][-1:]).rstrip()
            if overlap > 0.5 * min(a[2] - a[0], b[2] - b[0]) and 0 <= b[1] - a[3] <= line * 0.9 \
                    and not ends.endswith((".", ":", "?", "!")):
                prev["b"] = {**prev["b"], "runs": prev["b"]["runs"] + [{"t": " "}] + it["b"]["runs"]}
                prev["_box"] = [min(a[0], b[0]), a[1], max(a[2], b[2]), b[3]]
                continue
        out.append({**it, "_box": _bbox(it)})
    return out

"""AI-assisted layout of design-led pages: an AI model arranges a page's element IDs into
web sections (headings, paragraphs, cards, stat tiles, picture grids).

The model only ever returns IDs. Every word and number on the web page comes from the PDF
elements (app/render/elements.py) through the usual figure rules; the model cannot type
anything into the page. Its answer is checked: unknown IDs are dropped, an ID is used at
most once, and any text it left out is added back in reading order — content is never lost.

Layouts are cached per PDF and page (re-renders cost nothing), recorded in the AI usage
ledger, and capped per report version (AI_LAYOUT_MAX_CREDITS). No key, cap reached, or a
bad answer: that page keeps its designed look.
"""

from __future__ import annotations

import hashlib
import html as html_mod
import json
import math
import re
from typing import Any

from app.extraction.numbers import has_digit
from app.extraction.pdf import lead_list_mark
from app.render.elements import TITLE_MAX_WORDS, Element, is_bullet, kpi_line, lead_figure_line, stray



def _unbullet(h: str) -> str:
    """A list item without its printed bullet (the list draws one)."""
    n = lead_list_mark(h)
    return h[:len(h) - len(h.lstrip())] + h[n:] if n else h


# Bump when the prompt or the id→HTML mapping changes in a way that should re-ask cached pages.
LAYOUT_VERSION = "5"
PROMPT_TOKENS = 1800           # instructions, per page
TOKENS_PER_ELEMENT = 45        # id, box, style and up to 140 characters of text
OUTPUT_TOKENS_PER_ELEMENT = 6

PROMPT = """You are a senior web designer building the definitive web version of a company's financial report —
pages that will represent big, listed companies to investors, so they must look genuinely professional. You are
given ONE page of the report and you re-compose it as the structure of a rich, modern, magazine-quality web page:
the kind of page a reader opens on their phone or laptop and finds a pleasure to read — with a clear hierarchy, a
confident visual rhythm, and the same richness and care as the printed page. It is a responsive web page, not a
photograph of the PDF, so you reflow the content to work at any width; but it is NOT a stripped-back page — never
flatten a designed, colour-blocked, multi-panel spread into a thin single column of plain grey paragraphs, and never
leave a flat wall of text.

Think of the page as web content that honours the original's design. You decide how the content reads best on the
web, but you preserve what the designer built: how the page groups into sections, columns, boxes and colour-blocked
panels, and how dense and considered it feels. Reflow the geometry for the web; keep the structure, the grouping and
the richness. Open with a strong lead, then carry the reader through self-contained, scannable sections, with
repetition pulled into real components.

Accuracy is absolute and comes first. Every word and number already exists as a page element; you only decide how
those elements are grouped and arranged. You return element IDs only — never text, numbers or dates of your own, and
you never drop, merge, reword, re-order within an element, or duplicate content. The figures a reader sees must be
exactly the report's figures; your job is presentation, never authorship.

Each element you are given is a text block (with position as % of the page, font size, whether it is bold, and
its colour) or a picture. Return JSON only, in this exact shape:
{"sections": [ ... ]}
where each section is ONE of:
  {"type": "heading", "level": 1|2|3, "ids": [text ids]}            the page's main title is level 1, section titles 2, small sub-titles 3
  {"type": "paragraph", "ids": [text ids]}                           the consecutive lines of ONE paragraph, in reading order
  {"type": "list", "items": [[text ids], ...]}                       a bullet / numbered list; each item is its own group of ids
  {"type": "cards", "cards": [{"title": [text ids], "body": [text ids], "picture": picture id or null}, ...]}
                                                                     parallel items shown side by side, each with its own mini-title, text and optional picture
  {"type": "stats", "items": [{"ids": [text ids]}, ...]}             a row of highlight tiles, each built around one headline number (e.g. "₹1,234 cr revenue", "23 lakh customers")
  {"type": "gallery", "items": [{"picture": picture id, "caption": [text ids]}, ...]}   a row of pictures, each with its nearby caption
  {"type": "picture", "picture": picture id, "caption": [text ids]}  one picture shown on its own
  {"type": "skip", "ids": [ids]}                                     ONLY page numbers, running headers/footers, and stray single characters

How to make it look like a real web page that keeps the original's richness, not a stripped-back reflow:
- Lead with structure. Open the page with a clear level-1 heading when the page has a title, and give every distinct
  topic its own level-2 heading so the reader can scan. Use level 3 for sub-points under a section.
- Never emit one giant paragraph. Keep each paragraph to the lines that truly belong to the same thought; start a
  new paragraph (or heading) when the topic turns.
- Turn repetition into components. When several short lines each carry a headline figure or metric (revenue, margin,
  growth %, counts like "23 lakh children"), group them as a "stats" row — this is the single biggest win for a
  report page and makes the numbers pop. When the page shows parallel blocks (pillars, segments, product lines,
  business units, "our values"), each with its own little title and maybe a picture and a few lines, put them ALL
  in ONE "cards" section — one card per block — so they tile into a compact grid. Do NOT emit each block as its own
  separate full-width section: that strands each one in a wide empty row and makes the page feel blank. When you have
  a simple enumeration, make it a "list" rather than running the items together as prose.
- Fill the width; match the page's density. A report page is information-rich: when the source packs several panels,
  tiles or boxes across the page, your output should be an equally dense grid of cards/stats that uses the full
  width — never a thin column of one item per row with large empty margins beside it. Aim for the richness of the
  original: group aggressively into stats rows and card grids so the page looks full and considered, not sparse.
- Preserve the design's structure and its colour. Where the page is built as columns, boxes or coloured panels, keep
  that: mirror columns and boxes with cards or a gallery rather than flattening everything into one column, and group
  the lines of a column under that column's heading. When a run of blocks sits together inside one coloured panel,
  card or box in the source, keep those blocks together and in their order — do not interleave content from outside it
  — so that section reads, and is coloured, as one coherent unit. Put each caption with the picture it sits beside.
- Handle pictures well. A wide picture — a banner, or a row of product packs shown as one strip — is a SINGLE
  picture: give it its own "picture" section (with its caption) at full width, never slice it up or drop it into a
  multi-column grid. Use a "gallery" ONLY for several separate pictures of similar size that belong together (a set
  of logos, a set of photos). A picture that illustrates a short block of text pairs well as a "cards" item (picture
  + its title + blurb); keep that picture with its own text, not someone else's.
- Keep prose whole. Each paragraph element is already a full paragraph — place it as one "paragraph"; never split a
  paragraph across sections or print a heading between its sentences.
- Prefer a few well-chosen, varied section types over a long chain of plain paragraphs. Visual rhythm — heading,
  stats, short paragraph, cards, picture — is what makes the page feel designed.

Hard rules: use only the given ids; use each id at most once; preserve the page's overall reading order; put an id in
the section where it belongs and nowhere else. Choose "stats" only for genuinely short, number-led highlight lines;
keep ordinary sentences and explanations as paragraphs. Never invent, rewrite, translate, summarise or re-order the
words inside any element — you arrange ids, you do not author text.

The finished page must read as one cohesive, professional web page — accurate to the last figure, easy to read, and
clearly designed — not as a PDF forced onto the web.
"""


def fingerprint(elements: list[Element]) -> str:
    """What the layout depends on: the page's elements (not how figures are reviewed)."""
    sig = [(e.id, e.kind, [round(v) for v in e.bbox], e.text[:140],
            " ".join(c.text for c in e.meta.get("caption") or [])[:140]) for e in elements]
    return hashlib.sha256(json.dumps([LAYOUT_VERSION, sig]).encode()).hexdigest()[:16]


def describe(elements: list[Element], W: float, H: float) -> str:
    rows = []
    for e in elements:
        x0, y0, x1, y1 = e.bbox
        box = f"x{100 * x0 / W:.0f} y{100 * y0 / H:.0f} w{100 * (x1 - x0) / W:.0f} h{100 * (y1 - y0) / H:.0f}"
        if e.kind == "picture":
            # (its caption is shown under it whatever the layout: named so the layout knows it)
            cap = " ".join(c.text for c in e.meta.get("caption") or [])
            rows.append(f"{e.id} picture {box}" + (f" | captioned: {cap[:140]}" if cap else ""))
        else:
            style = f"size {e.size:g}{' bold' if e.bold else ''} {e.color}"
            rows.append(f"{e.id} text {box} {style} | {e.text[:140]}")
    return "\n".join(rows)


def estimate_tokens(elements: list[Element]) -> tuple[int, int]:
    return PROMPT_TOKENS + TOKENS_PER_ELEMENT * len(elements), 40 + OUTPUT_TOKENS_PER_ELEMENT * len(elements)


def request_body(elements: list[Element], W: float, H: float) -> dict:
    return {"contents": [{"role": "user", "parts": [{"text": PROMPT + "\nElements:\n" + describe(elements, W, H)}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}


def parse(resp: dict) -> dict | None:
    text = "".join(p.get("text", "") for c in resp.get("candidates", [])[:1]
                   for p in (c.get("content") or {}).get("parts", []))
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("sections"), list) else None


# ------------------------------------------------------------------ checking the answer


def validate(layout: dict, elements: list[Element]) -> list[dict]:
    """The model's sections, made safe: known ids only, each at most once, every text
    element present (left-outs are added back as paragraphs where they fall)."""
    by_id = {e.id: e for e in elements}

    # The words a placed picture draws itself — its labels (laid over it, or listed with it) and
    # its title (set over it) — are that picture's: they count as used, so a section naming them
    # again (or a text element printed at the very same place with the very same words) would
    # show them twice and is left out.
    def key(s: str) -> str:
        return " ".join(s.split()).casefold()

    def named(x) -> set[str]:
        if isinstance(x, str):
            return {x}
        if isinstance(x, dict):
            return set().union(*(named(v) for v in x.values())) if x else set()
        if isinstance(x, list):
            return set().union(*(named(v) for v in x)) if x else set()
        return set()
    # Every picture is shown: one the model left out is added back where it falls in reading
    # order (below), so its labels and title are its own here too, placed or not.
    pictured = [w for e in elements if e.kind == "picture"
                for w in [*(e.meta.get("labels") or []), *([e.meta["title"]] if e.meta.get("title") is not None else [])]
                if w.kind == "text" and w.text.strip()]

    def same_place(e: Element) -> bool:
        cx, cy = (e.bbox[0] + e.bbox[2]) / 2, (e.bbox[1] + e.bbox[3]) / 2
        return e.kind == "text" and any(key(w.text) == key(e.text) and w.bbox[0] - 1 <= cx <= w.bbox[2] + 1
                                        and w.bbox[1] - 1 <= cy <= w.bbox[3] + 1 for w in pictured)
    used: set[str] = {w.id for w in pictured} | {e.id for e in elements if same_place(e)}

    def take(ids, kind: str | None = None) -> list[str]:
        out = []
        for i in ids if isinstance(ids, list) else [ids]:
            if isinstance(i, str) and i in by_id and i not in used and (kind is None or by_id[i].kind == kind):
                used.add(i)
                out.append(i)
        return out

    sections: list[dict] = []
    for sec in layout.get("sections", []):
        if not isinstance(sec, dict):
            continue
        t = sec.get("type")
        if t == "heading":
            ids = take(sec.get("ids", []), "text")
            if ids:
                lvl = sec.get("level") if sec.get("level") in (1, 2, 3) else 2
                sections.append({"type": "heading", "level": lvl, "ids": ids})
        elif t == "paragraph":
            ids = take(sec.get("ids", []), "text")
            if ids:
                sections.append({"type": "paragraph", "ids": ids})
        elif t == "list":
            items = [x for x in (take(it, "text") for it in sec.get("items", []) if isinstance(it, list)) if x]
            if items:
                sections.append({"type": "list", "items": items})
        elif t == "cards":
            cards = []
            for c in sec.get("cards", []):
                if not isinstance(c, dict):
                    continue
                card = {"title": take(c.get("title", []), "text"), "body": take(c.get("body", []), "text"),
                        "picture": (take([c.get("picture")], "picture") or [None])[0]}
                if card["title"] or card["body"] or card["picture"]:
                    cards.append(card)
            if cards:
                sections.append({"type": "cards", "cards": cards})
        elif t == "stats":
            items = [x for x in (take(it.get("ids", []), "text") for it in sec.get("items", []) if isinstance(it, dict)) if x]
            if items:
                sections.append({"type": "stats", "items": items})
        elif t == "gallery":
            items = []
            for it in sec.get("items", []):
                if isinstance(it, dict):
                    pic = (take([it.get("picture")], "picture") or [None])[0]
                    cap = take(it.get("caption", []), "text")
                    if pic or cap:
                        items.append({"picture": pic, "caption": cap})
            if items:
                sections.append({"type": "gallery", "items": items})
        elif t == "picture":
            pic = (take([sec.get("picture")], "picture") or [None])[0]
            if pic:
                sections.append({"type": "picture", "picture": pic, "caption": take(sec.get("caption", []), "text")})
        elif t == "skip":
            # only what can't be content: the page's furniture (its page number, a running
            # header), stray marks — never a short value or label ("30", "3X", "12")
            take([i for i in sec.get("ids", []) if isinstance(i, str) and i in by_id and stray(by_id[i])])
    # nothing is lost: text the model left out goes back where it falls in reading order
    order = [e.id for e in elements]
    for e in elements:
        if e.kind == "text" and e.id not in used and not stray(e):
            pos = order.index(e.id)
            at = len(sections)
            for k, sec in enumerate(sections):
                ids = _section_ids(sec)
                if ids and min(order.index(i) for i in ids) > pos:
                    at = k
                    break
            sections.insert(at, {"type": "paragraph", "ids": [e.id]})
            used.add(e.id)
    # ...and so is every picture: the page's pictures carry its content as much as its words do
    # (a photo beside a divider's title, tiles whose words are only pixels), and a page left with
    # its title alone makes no sense
    for e in elements:
        if e.kind == "picture" and e.id not in used:
            pos = order.index(e.id)
            at = next((k for k, sec in enumerate(sections)
                       if (ids := _section_ids(sec)) and min(order.index(i) for i in ids) > pos), len(sections))
            sections.insert(at, {"type": "picture", "picture": e.id, "caption": []})
            used.add(e.id)
    # A heading with nothing under it — no content before the next heading of its level or higher,
    # or before the page's end — heads nothing. On a page with content of its own it is not drawn
    # as a heading: left out when its words are a placed picture's own (shown with the picture
    # already), else kept as a line of text, so no word is lost. (A page of headings only, a
    # divider, and the page's level-1 title keep theirs.)
    shown = {key(w.text) for w in pictured}
    if any(s["type"] != "heading" for s in sections):
        out: list[dict] = []
        for k, s in enumerate(sections):
            if s["type"] == "heading" and s["level"] > 1:
                nxt = next((x for x in sections[k + 1:] if x["type"] != "heading" or x["level"] <= s["level"]), None)
                if nxt is None or nxt["type"] == "heading":
                    if key(" ".join(by_id[i].text for i in s["ids"])) in shown:
                        continue
                    s = {"type": "paragraph", "ids": s["ids"]}
            out.append(s)
        sections = out
    sections = in_reading_order(sections, elements)
    # the PDF's coloured tiles are one card each, whatever the model made of them
    from app.render.web_layout import structure
    return structure(sections, elements)


def in_reading_order(sections: list[dict], elements: list[Element]) -> list[dict]:
    """The model groups the page's elements; it never re-orders them. Its sections, and the
    items, cards and lines inside each, are put back in the page's reading order (the order of
    `elements`, elements.page_elements): each by the first of its elements the PDF reads, so the
    web page reads in the PDF's sequence ("Foods, Personal Care, …" as the slide sets them, not
    as the model listed them). Only the order changes: every grouping the model made stays."""
    pos = {e.id: k for k, e in enumerate(elements)}
    end = len(pos)

    def at(ids) -> int:
        return min((pos.get(i, end) for i in ids if i), default=end)

    def ids_sorted(ids: list[str]) -> list[str]:
        return sorted(ids, key=lambda i: pos.get(i, end))

    out = []
    for sec in sections:
        s = dict(sec)
        t = s["type"]
        if t in ("heading", "paragraph"):
            s["ids"] = ids_sorted(s["ids"])
        elif t in ("list", "stats"):
            s["items"] = sorted((ids_sorted(it) for it in s["items"]), key=at)
        elif t == "cards":
            cards = [{**c, "title": ids_sorted(c["title"]), "body": ids_sorted(c["body"])} for c in s["cards"]]
            s["cards"] = sorted(cards, key=lambda c: at(c["title"] + c["body"] + [c["picture"]]))
        elif t == "gallery":
            items = [{**it, "caption": ids_sorted(it["caption"])} for it in s["items"]]
            s["items"] = sorted(items, key=lambda it: at([it["picture"]] + it["caption"]))
        elif t == "picture":
            s["caption"] = ids_sorted(s["caption"])
        out.append(s)
    # A row of cards (or a list, stats, a gallery) never runs across what the PDF reads between
    # its items: where another section's element is read between two of its items, it is two
    # rows, one before that section and one after (a card grid the model made of a left panel's
    # box and a right panel's boxes reads the left panel, then what follows it, then the right).
    parts = {"list": "items", "stats": "items", "cards": "cards", "gallery": "items"}

    def item_ids(t: str, it) -> list[str]:
        if t == "cards":
            return it["title"] + it["body"] + ([it["picture"]] if it["picture"] else [])
        if t == "gallery":
            return ([it["picture"]] if it["picture"] else []) + it["caption"]
        return it
    split: list[dict] = []
    for s in out:
        t = s["type"]
        if t not in parts or len(s[parts[t]]) < 2:
            split.append(s)
            continue
        mine = set(_section_ids(s))
        others = sorted(pos[i] for x in out if x is not s for i in _section_ids(x) if i in pos and i not in mine)
        runs: list[list] = [[]]
        for it in s[parts[t]]:
            if runs[-1]:
                lo = max(at(item_ids(t, p)) for p in runs[-1])
                hi = at(item_ids(t, it))
                if any(lo < k < hi for k in others):
                    runs.append([])
            runs[-1].append(it)
        split.extend({**s, parts[t]: r} for r in runs)
    return sorted(split, key=lambda s: at(_section_ids(s)))


# ------------------------------------------------------------------ holding the answer to the page's structure
#
# The model arranges ids; validate() makes its answer safe (known ids, each once, nothing lost) and
# puts its sections, cards and items back in the page's reading order (in_reading_order). It can
# still be a different page: groups that pair words from far apart on the page (no order of such
# groups reads like the page), a filled box's text scattered, most of the page left for validate()
# to put back. checked() judges the repaired answer against the page's own structure — the
# elements' reading order (elements.page_elements, the order in_reading_order repairs to) and the
# built-in layout of the same elements (web_layout.auto_layout, its panels kept whole), which is also
# what the page shows when the answer falls short.

ORDER_MIN_TAU = 0.5
# Kendall's tau between the repaired answer's order and the page's: 1 = the same sequence, 0 = no
# relation. Two equal columns read across, line by line, instead of down each column score 0.5 (a
# quarter of all pairs swapped): the classic broken reading order. Further off than that, even after
# its groups were put in the page's order, the answer's groups themselves are not the page's.
LEFT_OUT_MAX = 0.5
# More than half of the page's words left out by the model (validate() puts them back where they
# fall): the model didn't lay out this page, its answer is mostly the fallback anyway.


def _flat_ids(secs: list[dict], members: dict[str, list[str]]) -> list[str]:
    from app.render.web_layout import _section_ids as all_ids         # (cards' flows and media too)
    out: list[str] = []
    for sec in secs:
        for i in all_ids(sec):
            out.extend(members.get(i, [i]))
    return list(dict.fromkeys(out))


def _tau(order: list[str], rank: dict[str, int]) -> float:
    """Kendall's tau of `order` against `rank`, over the ids both know."""
    r = [rank[i] for i in order if i in rank]
    n = len(r)
    if n < 3:
        return 1.0
    agree = sum(1 if r[a] < r[b] else -1 for a in range(n) for b in range(a + 1, n) if r[a] != r[b])
    return agree / (n * (n - 1) / 2)


def _split_panels(order: list[str], by_id: dict[str, Element]) -> int:
    """Filled panels (elements meta "panel") whose words the order interrupts with something that
    sits outside the panel's box: the panel's text scattered."""
    pos = {i: k for k, i in enumerate(order)}
    panels: dict = {}
    for e in by_id.values():
        p = e.meta.get("panel") if e.kind == "text" else None
        if p and e.id in pos:
            panels.setdefault(p[0] if isinstance(p, (list, tuple)) else p, []).append(e)
    split = 0
    for ms in panels.values():
        if len(ms) < 2:
            continue
        box = ms[0].meta.get("panel_box")
        lo, hi = min(pos[e.id] for e in ms), max(pos[e.id] for e in ms)
        own = {e.id for e in ms}
        for i in order[lo + 1:hi]:
            e = by_id.get(i)
            if i in own or e is None:
                continue
            cx, cy = (e.bbox[0] + e.bbox[2]) / 2, (e.bbox[1] + e.bbox[3]) / 2
            if not box or not (box[0] - 1 <= cx <= box[2] + 1 and box[1] - 1 <= cy <= box[3] + 1):
                split += 1
                break
    return split


def checked(layout: dict, elements: list[Element], auto: list[dict], extra: list[Element] = ()) -> tuple[list[dict] | None, str]:
    """The model's sections, validated and put in the page's reading order (validate), when they
    keep the page's own structure; else None with the reason, and the page uses the built-in
    layout `auto` (its extra picture groups in `extra`):
      - more than LEFT_OUT_MAX of the page's words were left out by the model;
      - a filled panel's words are interrupted by something outside it where the built-in layout
        keeps them together (a unit scattered);
      - even in the page's order, its groups read further from the page than ORDER_MIN_TAU."""
    by_id = {e.id: e for e in elements}
    members = {g.id: list(g.meta.get("members") or []) for g in extra}
    secs = validate(layout, elements)
    base = _flat_ids(auto, members)
    shown = set(base)                  # (page numbers and running headers are on neither page)
    rank = {e.id: k for k, e in enumerate(elements) if e.id in shown}
    # left out: the page's words the model never named (validate() put them back)
    named: set[str] = set()

    def walk(x) -> None:
        if isinstance(x, str):
            named.add(x)
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(layout.get("sections") or [])
    words = {e.id: len(e.text.split()) for e in elements if e.kind == "text" and e.id in rank}
    total = sum(words.values())
    missed = sum(w for i, w in words.items() if i not in named)
    if total and missed > LEFT_OUT_MAX * total:
        return None, f"the model left out {missed} of the page's {total} words"
    order = _flat_ids(secs, {})
    if _split_panels(order, by_id) > _split_panels(base, by_id):
        return None, "a filled panel's words are interrupted by content from outside it"
    tau = _tau(order, rank)
    if tau < ORDER_MIN_TAU:
        return None, f"its groups don't read like the page (tau {tau:.2f})"
    return secs, ""


def _section_ids(sec: dict) -> list[str]:
    t = sec["type"]
    if t in ("heading", "paragraph"):
        return sec["ids"]
    if t == "list":
        return [i for it in sec["items"] for i in it]
    if t == "cards":
        return [i for c in sec["cards"] for i in c["title"] + c["body"] + ([c["picture"]] if c["picture"] else [])]
    if t == "stats":
        return [i for it in sec["items"] for i in it]
    if t == "gallery":
        return [i for it in sec["items"] for i in ([it["picture"]] if it["picture"] else []) + it["caption"]]
    if t == "picture":
        return [sec["picture"], *sec["caption"]]
    return []


# ------------------------------------------------------------------ HTML


def caption_rows(sections: list[dict], by_id: dict) -> list[dict]:
    """Pictures with their own captions (elements._captions_under) shown as the PDF sets them:
    each picture over its caption. A run of such pictures placed one after another (picture or
    gallery sections next to each other, never across another section, so never across a panel
    or past a heading) becomes galleries, one per row of the PDF (tops within half the shorter
    picture's height, or level with each picture of the row: web_layout._level), rows top to
    bottom and each row left to right, as many columns as the row
    holds. A captioned picture shown on its own keeps its caption under it."""
    def cap_ids(pid) -> list[str]:
        pic = by_id.get(pid) if pid else None
        return [c.id for c in (pic.meta.get("caption") or [])] if pic is not None and pic.kind == "picture" else []

    def captioned(sec: dict) -> bool:
        if sec.get("type") == "picture":
            return bool(cap_ids(sec.get("picture")))
        if sec.get("type") == "gallery" and not sec.get("cols"):
            return any(cap_ids(it.get("picture")) for it in sec.get("items", []))
        return False

    def flush(run: list[dict], out: list[dict]) -> None:
        items = []
        for sec in run:
            if sec["type"] == "picture":
                items.append({"picture": sec["picture"], "caption": list(sec.get("caption") or [])})
            else:
                items += [dict(it) for it in sec["items"]]
        for it in items:
            own = [i for i in cap_ids(it.get("picture")) if i not in it["caption"]]
            it["caption"] = own + it["caption"]
        # pictures read in different drawn panels (elements.panel_order) are never one row: each
        # panel's pictures are a card of their own, its rows inside it, panels in reading order
        frames = [by_id[it["picture"]].meta.get("panel_frame") if it.get("picture") in by_id else None for it in items]
        if len({f for f in frames if f is not None}) >= 2:
            # (a picture poking a few points past its panel's border is still in it: most of it lies inside)
            def inside_most(b, f) -> bool:
                w, h = max(0.0, min(b[2], f[2]) - max(b[0], f[0])), max(0.0, min(b[3], f[3]) - max(b[1], f[1]))
                return w * h >= 0.8 * max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
            known = {f for f in frames if f is not None}
            frames = [f if f is not None or it.get("picture") not in by_id else
                      next((g for g in known if inside_most(by_id[it["picture"]].bbox, g)), None)
                      for it, f in zip(items, frames)]
            order = {k: i for i, k in enumerate(by_id)}
            groups: dict = {}
            for it, f in zip(items, frames):
                groups.setdefault(f, []).append(it)
            cards = []
            for f, its in sorted(groups.items(), key=lambda kv: min(order.get(it.get("picture"), 1 << 30) for it in kv[1])):
                flow: list[dict] = []
                rows_of(its, flow)
                cards.append({"title": [], "body": [], "picture": None, "flow": flow, "panel": True})
            out.append({"type": "cards", "cards": cards})
            return
        rows_of(items, out)

    def rows_of(items: list[dict], out: list[dict]) -> None:
        if len(items) == 1 and items[0].get("picture"):
            out.append({"type": "picture", "picture": items[0]["picture"], "caption": items[0]["caption"]})
            return
        pics = [it for it in items if it.get("picture") in by_id]
        rest = [it for it in items if it.get("picture") not in by_id]
        from app.render.web_layout import _level
        rows: list[list[dict]] = []
        for it in sorted(pics, key=lambda it: by_id[it["picture"]].bbox[1]):
            b = by_id[it["picture"]].bbox
            if rows:
                r = by_id[rows[-1][0]["picture"]].bbox
                # (or it stands level with every picture of the row, as web_layout._rows reads a
                # row: a flat pack set centred on a row of taller packs starts lower than the
                # row's first, and is still that row's, read in its place)
                if b[1] - r[1] <= 0.5 * min(b[3] - b[1], r[3] - r[1]) or all(
                        _level(by_id[it["picture"]], by_id[q["picture"]]) for q in rows[-1]):
                    rows[-1].append(it)
                    continue
            rows.append([it])
        for row in rows:
            row.sort(key=lambda it: by_id[it["picture"]].bbox[0])
            out.append({"type": "gallery", "items": row, "cols": len(row)})
        if rest:
            out.append({"type": "gallery", "items": rest})

    out: list[dict] = []
    run: list[dict] = []
    for sec in sections:
        if captioned(sec):
            run.append(sec)
            continue
        if run:
            flush(run, out)
            run = []
        out.append(sec)
    if run:
        flush(run, out)
    return out


# The smallest size (CSS px) a word laid over a picture may be drawn at. An overlay word is sized
# as a share of the picture's width (--s, % of it: pages.piece_html), so a picture squeezed into a
# narrow card shrinks its words with it; under about 9px a word stops being readable on screen.
MIN_OVERLAY_PX = 9.0
_WORD_SIZE = re.compile(r"(?<![\w-])--s:([0-9]*\.?[0-9]+)")
_MIN_WIDTH = re.compile(r"--mw:(\d+)px")


def overlay_min_width(words: str, natural: float) -> int:
    """The narrowest width (CSS px) a picture with these words laid over it may be shown at: the
    width at which its smallest word is MIN_OVERLAY_PX, but never more than its natural width
    (--vw: it is never blown up past it, a word printed smaller than that stays as printed).
    0 when no word is laid over it."""
    sizes = [s for s in (float(m) for m in _WORD_SIZE.findall(words)) if s > 0]
    if not sizes:
        return 0
    return min(round(natural), math.ceil(round(MIN_OVERLAY_PX * 100 / min(sizes), 6)))


def min_width_of(html: str) -> int:
    """The widest minimum width (--mw) any picture in this HTML needs: a row of cards or tiles
    holding them takes it as its narrowest column (site.WEB_CSS), so it wraps rather than shrink
    the picture's words."""
    return max((int(m) for m in _MIN_WIDTH.findall(html)), default=0)


def _mw_style(mw: int) -> str:
    return f";--mw:{mw}px" if mw else ""


def render(sections: list[dict], elements: list[Element], *, crop_url, W: float, H: float, overlay=None) -> str:
    """The page as web HTML. Text comes from the elements' safe HTML (figures as data-fig);
    pictures, and any text block holding an unverified number, are crops of the printed page.

    `crop_url(element)` returns the URL of that element's own cropped image (and arranges for the
    file to be produced): each picture or kept line is its own small file, so the reader isn't
    waiting on a full-page image to decode before anything appears."""
    by_id = {e.id: e for e in elements}
    for e in elements:
        for c in e.meta.get("caption") or [] if e.kind == "picture" else []:
            by_id[c.id] = c
    sections = caption_rows(sections, by_id)
    # (the pictures whose captions their gallery tile or figure shows: also those of a panel's
    # card made by caption_rows)
    tops = sections + [f for s in sections if s["type"] == "cards" for c in s["cards"] if c.get("panel")
                       for f in c.get("flow") or []]
    capped = {it["picture"] for s in tops if s["type"] == "gallery" for it in s["items"] if it.get("picture")} | \
             {s["picture"] for s in tops if s["type"] == "picture"}

    def crop(e: Element, cls: str = "ai-pic") -> str:
        inner = _crop(e, cls)
        cap = e.meta.get("caption") if e.kind == "picture" and e.id not in capped else None
        if not cap:
            return inner
        # a picture placed in a card or beside text still carries its caption under it
        return f'<figure class="ai-figure">{inner}<figcaption>{" ".join(c.html for c in cap)}</figcaption></figure>'

    def _crop(e: Element, cls: str = "ai-pic") -> str:
        x0, y0, x1, y1 = e.bbox
        w, h = max(1.0, x1 - x0), max(1.0, y1 - y0)
        # its own title, above it as printed: one unit with the picture wherever it is placed
        # (also over a callout or tiles made from it)
        head = ""
        if e.kind == "picture" and e.meta.get("title") is not None:
            t = e.meta["title"]
            head = f'<p class="ai-chart-t" style="--vw:{round(w * 1.6)}px">{t.html if t.safe else textcrop(t)}</p>'
        # (a word holding a number that isn't a verified figure stays in the picture only)
        # (a word of a chart the extractor read stays in its picture and "Chart values" table: elements.in_chart)
        every = [lb for lb in e.meta.get("labels") or [] if any(ch.isalnum() for ch in lb.text)   # not a lone "(%)"
                 and not lb.meta.get("in_chart")]
        labels = [lb for lb in every if lb.safe]
        if e.kind == "picture" and labels and e.meta.get("pair"):
            # a picture and its label (elements._label_pairs): the label is the item's words, laid
            # over the pair as printed, or under it where that can't be cut
            form = ("words", "".join(f'<p class="ai-pic-words">{lb.html}</p>' for lb in labels))
        elif e.kind == "picture" and labels:
            form = picture_text(e, labels)
            if form[0] in ("callout", "stats") and len(labels) < len(every):
                form = ("words", form[1]) if form[0] == "stats" else ("words", "".join(
                    f'<p class="ai-pic-words">{lb.html}</p>' for lb in labels))
            # words that fill the picture were all it showed (a box, a photo backdrop): shown as
            # text instead of the picture; under words that fill only part of it, the rest stays
            # (a callout box is a few lines tall by its own rule)
            fill = max(lb.bbox[3] for lb in labels) - min(lb.bbox[1] for lb in labels)
            if form[0] == "callout" and overlay is not None:
                # a box drawn for its words: the box as printed, without its words, the words laid
                # over it as text (site._web_pages); as a text callout where that can't be cut
                ov = overlay(e)
                if ov is not None:
                    url, words, (bx0, by0, bx1, by1) = ov
                    bw, bh = max(1.0, bx1 - bx0), max(1.0, by1 - by0)
                    mw = _mw_style(overlay_min_width(words, bw * 1.6))
                    return head + (f'<div class="{cls} rf-vis ai-callout-pic" style="aspect-ratio:{bw:.1f}/{bh:.1f};--vw:{round(bw * 1.6)}px{mw}">'
                            f'<img src="{html_mod.escape(url)}" alt="" loading="lazy" decoding="async" '
                            f'style="width:100%;left:0;top:0"><div class="rf-vis-t">{words}</div></div>')
            if form[0] == "callout" or (form[0] == "stats" and fill >= 0.5 * h):
                return head + form[1]
        else:
            form = ("", "")
        # what the picture shows, for screen readers: its own title (the line set over it), else
        # the words set on it — never a number (an attribute never carries one)
        alt = title_over(e) if e.kind == "picture" and not e.meta.get("pair") else ""
        # (a pair's label carries its meaning as text: its picture's alt says nothing more)
        if e.kind == "picture" and not alt and every and not e.meta.get("pair"):
            alt = " ".join(t for lb in every for t in lb.text.split() if not has_digit(t))[:240].strip()
        # a chart or map (a picture with its own title, or with words set on it) is never squeezed
        # into a narrow card: its labels must stay readable (see .ai-chart in site.WEB_CSS)
        if e.kind == "picture" and (alt or labels):
            cls += " ai-chart"
        # (a chart the extractor read keeps its words on it too — its name, values and axis laid
        # over its cut-out as text where they are printed, never only pixels; they are not
        # listed again under it)
        charted = [lb for lb in e.meta.get("labels") or [] if lb.meta.get("in_chart")]
        ov = overlay(e) if overlay is not None and e.kind == "picture" and (labels or charted or e.meta.get("backdrop")) else None
        if ov is not None:
            # the picture without its text, its words laid over it where printed (site._web_pages)
            url, words, (bx0, by0, bx1, by1) = ov
            bw, bh = max(1.0, bx1 - bx0), max(1.0, by1 - by0)
            # (never so narrow that its smallest word is unreadable: --mw, see overlay_min_width)
            mw = _mw_style(overlay_min_width(words, bw * 1.6))
            img = head + (f'<div class="{cls} rf-vis" style="aspect-ratio:{bw:.1f}/{bh:.1f};--vw:{round(bw * 1.6)}px{mw}">'
                          f'<img src="{html_mod.escape(url)}" alt="{html_mod.escape(alt)}" loading="lazy" decoding="async" '
                          f'style="width:100%;left:0;top:0"><div class="rf-vis-t">{words}</div></div>')
            # its words are on it now: only the values paired with their categories follow
            vals = form[1][form[1].find('<dl class="ai-chart-vals">'):] if '<dl class="ai-chart-vals">' in form[1] else ""
            # (a value with no category of its own would only say again what is laid over it)
            vals = re.sub(r"<div><dt></dt><dd>.*?</dd></div>", "", vals)
            vals = "" if vals == '<dl class="ai-chart-vals"></dl>' else vals
            return img + (f'<div class="ai-pic-text" style="--vw:{round(bw * 1.6)}px">{vals}</div>' if vals else "")
        # no cut-out to lay a chart's own words on: they are listed under it like any picture's
        # words (each value with the category the page proves for it), never left only in pixels
        shown = [lb for lb in charted if lb.safe and any(ch.isalnum() for ch in lb.text)]
        if e.kind == "picture" and shown and not e.meta.get("pair"):
            keep = {id(lb) for lb in labels + shown}
            words = [lb for lb in e.meta.get("labels") or [] if id(lb) in keep]
            form = picture_text(e, words)
            form = ("words", "".join(f'<p class="ai-pic-words">{lb.html}</p>' for lb in words)) \
                if form[0] == "callout" else form
            if not alt:
                alt = " ".join(t for lb in words for t in lb.text.split() if not has_digit(t))[:240].strip()
        img = head + (f'<div class="{cls}" style="aspect-ratio:{w:.1f}/{h:.1f};--vw:{round(w * 1.6)}px">'
               f'<img src="{html_mod.escape(crop_url(e))}" alt="{html_mod.escape(alt)}" loading="lazy" decoding="async"></div>')
        # (a picture cut from the page as printed shows its own words in its pixels: listed again
        # under it, they would be read twice — so the plain list of its words is there for screen
        # readers and search only; values paired with their categories stay in view)
        if form[0] == "words" and form[1]:
            k = form[1].find('<dl class="ai-chart-vals">')
            said, vals = (form[1][:k], form[1][k:]) if k >= 0 else (form[1], "")
            return img + (f'<div class="ai-pic-text sr-only">{said}</div>' if said else "") + \
                (f'<div class="ai-pic-text" style="--vw:{round(w * 1.6)}px">{vals}</div>' if vals else "")
        return img + (f'<div class="ai-pic-text" style="--vw:{round(w * 1.6)}px">{form[1]}</div>' if form[1] else "")

    def title_over(e: Element) -> str:
        """The line of words set directly over a picture, within its width (its title), when it
        holds no number (an attribute never carries one)."""
        x0, y0, x1, _ = e.bbox
        if e.meta.get("title") is not None:
            t = e.meta["title"].text
            return " ".join(t.split()) if not has_digit(t) else ""
        best = None
        for t in elements:
            if t.kind != "text" or t.lines != 1:
                continue
            th = t.bbox[3] - t.bbox[1]
            if y0 - 1.6 * th <= t.bbox[3] <= y0 + 0.5 * th and x0 <= (t.bbox[0] + t.bbox[2]) / 2 <= x1:
                if best is None or t.bbox[3] > best.bbox[3]:
                    best = t
        return " ".join(best.text.split()) if best is not None and not has_digit(best.text) else ""

    def picture_text(e: Element, labels: list[Element]) -> tuple[str, str]:
        """The words set on a picture, as web text (they are the PDF's text layer, so crawlers
        and screen readers get them):
          - "callout": a box drawn as a picture round one block of words, hugging it — the
            words are the content: a callout;
          - "stats": highlight figures, each label over its value (schema_builder.kpi_tiles) —
            stat tiles;
          - otherwise a chart, map or photo with labels — the picture stays, its words listed
            under it, each number with the label set under it (its category) where there is one."""
        from app.extraction.schema_builder import kpi_tiles
        x0, y0, x1, y1 = e.bbox
        if len(labels) == 1:
            # one block of words the box hugs: at most about three line heights of margin
            # round it (a box drawn for its words), not a picture with a caption set on it
            (lb,) = labels
            lh = (lb.bbox[3] - lb.bbox[1]) / max(1, lb.lines)
            if (y1 - y0) <= (lb.bbox[3] - lb.bbox[1]) + 3 * lh and (x1 - x0) <= (lb.bbox[2] - lb.bbox[0]) + 6 * lh:
                return "callout", f'<p class="ai-callout">{lb.html}</p>'
        tiles = kpi_tiles([([lb], lb.text) for lb in labels], box=lambda lb: lb.bbox, digit=lambda lb: has_digit(lb.text),
                          height=lambda lb: lb.size)
        if tiles:
            return "stats", '<div class="ai-stats">' + "".join(
                f'<div class="ai-stat"><span class="ai-stat-l">{" ".join(x.html for x in lab)}</span> '
                f'{" ".join(x.html for x in val + chg)}</div>' for lab, val, chg in tiles) + "</div>"
        # a value is a label that is a number ("11.4", "9.9%"), as the extractor reads a chart's
        # data labels; a date ("Sep-26") names a category; a sentence with a number in it is the
        # picture's text, listed as it reads
        from app.extraction.layout import (CATEGORY_MAX_WORDS, _starts_lower, category_pairs, is_numeric_cell,
                                           names_a_period, one_name)
        values = [lb for lb in labels if (is_numeric_cell(lb.text.strip().rstrip("%")) or is_numeric_cell(lb.text.strip()))
                  and not names_a_period(lb.text)]      # (a date names a category: never a value)
        names = [lb for lb in labels if lb not in values]
        # each value with the category it stands over, only where the geometry proves it (the
        # extractor's rule, layout.category_pairs); every other word, numbers too, is listed as
        # it reads — never a value under a name it merely lies near
        named = category_pairs([v.bbox for v in values],
                               [(c.bbox, (c.bbox[3] - c.bbox[1]) / max(1, c.lines),
                                 len(c.text.split()) <= CATEGORY_MAX_WORDS * max(1, c.lines) and one_name(c.text)
                                 and not _starts_lower(c.text), False)
                                for c in names])
        pairs = sorted(((names[named[k]], v) for k, v in enumerate(values) if k in named),
                       key=lambda cv: (cv[1].bbox[0], cv[1].bbox[1]))
        used = {id(x) for cv in pairs for x in cv}
        out = "".join(f'<p class="ai-pic-words">{lb.html}</p>' for lb in labels if id(lb) not in used)
        if pairs:
            out += '<dl class="ai-chart-vals">' + "".join(
                f'<div><dt>{c.html}</dt><dd>{v.html}</dd></div>' for c, v in pairs) + "</dl>"
        return "words", out

    def kpis(ids: list[str]) -> str | None:
        """Two or more highlight lines (elements.kpi_line, or with the figure first:
        elements.lead_figure_line) as tiles: each label with its figure."""
        es = [by_id[i] for i in ids if i in by_id]
        if len(es) < 2 or not all(e.kind == "text" and e.safe and (kpi_line(e.text) or lead_figure_line(e.text))
                                  for e in es):
            return None
        return '<div class="ai-stats">' + "".join(f'<div class="ai-stat">{e.html}</div>' for e in es) + "</div>"

    def text(ids: list[str], sep: str = " ", alt: str | None = None, pictured: bool = False) -> str:
        out = []
        for i in ids:
            e = by_id[i]
            out.append(e.html if e.safe and not pictured else textcrop(e, alt if len(ids) == 1 else None))
        return sep.join(out)

    sized = sorted(e.size for e in elements if e.kind == "text" and e.size)
    body = sized[len(sized) // 2] if sized else 10.0

    def textcrop(e: Element, alt: str | None = None) -> str:
        """A line kept as printed (it holds a number not yet verified, or text the extractor
        left out): shown at the size of the text around it — the page's body size maps to
        ~16px. Its words, read from the PDF, are the picture's alt text, so screen readers and
        search still get them — unless it holds a number: an unverified number is never typed
        into the page, not even in an attribute (a heading can't be such a line:
        web_layout.title_like). `alt` is given for the page's own title (site.title_first):
        the section heading the extractor read, which the page may say."""
        x0, y0, x1, y1 = e.bbox
        w, h = max(1.0, x1 - x0), max(1.0, y1 - y0)
        px = 15.5 / body                                                   # px per point
        if alt is None:
            alt = "" if has_digit(e.text) else " ".join(e.text.split())
        return (f'<span class="ai-pic ai-textcrop" style="aspect-ratio:{w:.1f}/{h:.1f};width:min(100%,{w * px:.0f}px)">'
                f'<img src="{html_mod.escape(crop_url(e))}" alt="{html_mod.escape(alt)}" loading="lazy" decoding="async"></span>')

    def look(ids: list[str], heading: bool = False) -> tuple[str, str]:
        """(extra classes, inline style) that keep the PDF's structure — which lines sit on a
        label bar, a heading's relative size — while the colours and typefaces come from the
        workspace's selected design (theme CSS variables), never from the PDF."""
        e = by_id[ids[0]] if ids else None
        if e is None or e.kind != "text":
            return "", ""
        cls, style = [], []
        if e.meta.get("bg"):
            # a label on its bar is a pill; a passage set on a coloured panel is a box of text
            # (a pill's round end would run over its lines)
            cls.append("ai-lbl" if len(e.text.split()) <= TITLE_MAX_WORDS else "ai-lbl ai-lbl-box")
        if heading:
            style.append(f"font-size:{max(1.0, min(2.4, e.size / body * 0.62)):.2f}em")
        return " ".join(cls), ";".join(style)

    def attrs(cls: str, ids: list[str], heading: bool = False) -> str:
        extra, style = look(ids, heading)
        c = " ".join(x for x in (cls, extra) if x)
        return f' class="{c}"' + (f' style="{style}"' if style else "")

    def bullets_style(ids: list[str]) -> str:
        return ' class="ai-list"'          # bullet colour and face come from the theme

    def items(ids: list[str]) -> str:
        """Blocks one after another: each its own paragraph; bullet points as a list, with the
        nesting their indents give."""
        out, bullets = [], []

        def flush() -> None:
            if bullets:
                out.append(nested_list(f"<ul{bullets_style(bullets)}>", [(_unbullet(text([b])), by_id[b]) for b in bullets]))
                bullets.clear()
        for i in ids:
            e = by_id[i]
            if is_bullet(e):
                bullets.append(i)
                continue
            flush()
            out.append(crop(e) if e.kind == "picture" else f"<p{attrs('', [i])}>{text([i])}</p>")
        flush()
        return "".join(out)

    def over(pid, ids) -> bool:
        """The caption lies wholly over its picture in the PDF (its bottom at or above the picture's
        top): shown before it, as the reader meets it."""
        pic = by_id.get(pid) if pid else None
        cs = [by_id[i] for i in ids or [] if i in by_id]
        return pic is not None and bool(cs) and all(c.bbox[3] <= pic.bbox[1] + 2 for c in cs)

    def charted(sec: dict) -> bool:
        """A section showing a chart, map or titled picture."""
        pic = by_id.get(sec.get("picture") or "") if sec.get("type") in ("picture", "media") else None
        return pic is not None and bool(pic.meta.get("title") is not None or pic.meta.get("labels"))

    def sits_on(a: dict, b: dict) -> bool:
        """Section a is a plain picture set right on top of section b's picture (a logo standing
        on its caption box: the two touch, a's middle over b)."""
        pa = by_id.get(a.get("picture") or "") if a.get("type") == "picture" and not charted(a) else None
        pb = by_id.get(b.get("picture") or "") if b.get("type") in ("picture", "media") else None
        return pa is not None and pb is not None and -2 <= pb.bbox[1] - pa.bbox[3] <= 4 \
            and pb.bbox[0] <= (pa.bbox[0] + pa.bbox[2]) / 2 <= pb.bbox[2]

    def one_chart_per_card(cards: list[dict]) -> list[dict]:
        """A card whose flow holds two charts or more is cut into one card per chart (each
        with what follows it): two unrelated charts never share a card. A plain picture set
        right on top of the next chart (its logo) goes with it."""
        out = []
        for c in cards:
            flow = c.get("flow")
            if not flow or sum(1 for f in flow if charted(f)) < 2:
                out.append(c)
                continue
            chunk: list[dict] = []
            first = True
            for f in flow:
                if charted(f) and any(charted(x) for x in chunk):
                    lead = []
                    while chunk and sits_on(chunk[-1], lead[0] if lead else f):
                        lead.insert(0, chunk.pop())
                    out.append({**c, "flow": chunk, "title": c["title"] if first else [], "picture": c["picture"] if first else None})
                    first, chunk = False, lead
                chunk.append(f)
            out.append({**c, "flow": chunk, "title": c["title"] if first else [], "picture": c["picture"] if first else None})
        return out

    def draw(secs: list[dict], depth: int = 0) -> list[str]:
        """The sections as HTML; `depth` 1 inside a card with a title of its own: its headings are a
        level below that title (the card's <h4>), so the card's title heads them, never a heading
        stacked on theirs at one level."""
        parts = []
        for sec in secs:
            t = sec["type"]
            if t == "heading":
                tag = f'h{min(6, sec["level"] + 1 + depth)}'
                # its words keep the PDF's weight: bold where the PDF sets them bold (<strong>),
                # regular where it doesn't (the heading tag carries no weight of its own)
                h_html = text(sec["ids"], alt=sec.get("alt"), pictured=bool(sec.get("pictured")))
                parts.append(f'<{tag}{attrs("ai-h ai-h-" + "abc"[sec["level"] - 1], sec["ids"], True)}>{h_html}</{tag}>')
            elif t == "paragraph":
                k = kpis(sec["ids"])
                parts.append(k if k else f'<p{attrs("ai-p", sec["ids"])}>{text(sec["ids"])}</p>')
            elif t == "list":
                flat = [i for it in sec["items"] for i in it]
                cols = f' data-cols="{sec["cols"]}"' if sec.get("cols", 1) > 1 else ""
                parts.append(nested_list(f"<ul{bullets_style(flat)}{cols}>",
                                         [(_unbullet(text(it)), by_id[it[0]]) for it in sec["items"]],
                                         flat=sec.get("cols", 1) > 1 or bool(sec.get("flat"))))
            elif t == "chips":
                bgs = {by_id[it[0]].meta.get("bg") for it in sec["items"]}
                if len(bgs) == 1 and None not in bgs:      # one coloured bar, as printed
                    parts.append('<ul class="ai-chips ai-bar">'
                                 + "".join(f"<li>{text(it)}</li>" for it in sec["items"]) + "</ul>")
                else:
                    parts.append('<ul class="ai-chips">' + "".join(
                        f'<li{attrs("", it)}>{text(it)}</li>' for it in sec["items"]) + "</ul>")
            elif t == "cards":
                cards = []
                for c in one_chart_per_card(sec["cards"]):
                    pic = crop(by_id[c["picture"]]) if c["picture"] else ""
                    title = f'<h4{attrs("ai-card-t", c["title"], True)}>{text(c["title"])}</h4>' if c["title"] else ""
                    # the card's text the PDF sets wholly over its picture (a panel's heading
                    # over its photos) is read before the picture, as printed; the rest after it
                    flow = c.get("flow")
                    seq = [_section_ids(f) for f in flow] if flow is not None else [[i] for i in c["body"]]
                    pb = by_id[c["picture"]].bbox if c["picture"] and c["picture"] in by_id else None
                    top = pb[1] if pb is not None else None

                    # (over it: above its top and across it — a tile's label beside it, over the next
                    # tile's photo, is no text over this picture)
                    def over_pic(i: str) -> bool:
                        b = by_id[i].bbox
                        w = by_id[i].meta.get("bg_box") or b        # (a label on its bar: the bar's width)
                        return b[3] <= top + 2 and min(w[2], pb[2]) - max(w[0], pb[0]) >= 0.5 * min(w[2] - w[0], pb[2] - pb[0])
                    lead_n = 0
                    while top is not None and lead_n < len(seq) and seq[lead_n] and all(
                            i in by_id and over_pic(i) for i in seq[lead_n]):
                        lead_n += 1
                    if flow is not None:
                        deeper = 1 if c["title"] else 0
                        lead, body = "".join(draw(flow[:lead_n], deeper)), "".join(draw(flow[lead_n:], deeper))
                    else:
                        lead, body = (items(c["body"][:lead_n]) if lead_n else ""), items(c["body"][lead_n:])
                    # the label above or below the photo, as printed
                    above = c["title"] and c["picture"] and by_id[c["title"][0]].bbox[1] < by_id[c["picture"]].bbox[1]
                    # a tile's own colour from the PDF, as the card's accent
                    accent = c.get("accent")
                    # (a box joined to a drawing's part is named after that part for screen readers:
                    # its words, never a number — an attribute never carries one)
                    key = " ".join(w for w in (c.get("key") or "").split() if not has_digit(w))
                    named = f' role="group" aria-label="{html_mod.escape(key)}"' if key else ""
                    tag = (f'<div class="ai-card ai-tile-card"{named} style="border-top:6px solid {html_mod.escape(accent)}">'
                           if accent and re.fullmatch(r"#[0-9a-f]{6}", accent) else f'<div class="ai-card"{named}>')
                    if sec.get("rows"):
                        # (a row: its label's picture, the box's text beside it — web_layout.label_row_cards)
                        cards.append(f'{tag}{pic}<div class="ai-row-body">{title}{lead}{body}</div></div>')
                        continue
                    cards.append(f'{tag}{title}{lead}{pic}{body}</div>' if above else f'{tag}{lead}{pic}{title}{body}</div>')
                # (a row holding a picture with words laid over it wraps rather than shrink them)
                mw = _mw_style(min_width_of("".join(cards)))
                # (boxes keyed to a drawing's parts keep its columns: web_layout.keyed_cards)
                keyed = " ai-keyed" if sec.get("keyed") else " ai-rows" if sec.get("rows") else ""
                cols = sec.get("cols") if sec.get("keyed") else None
                parts.append(f'<div class="ai-cards{keyed}" style="--cols:{cols or min(4, max(1, len(cards)))}{mw}">'
                             + "".join(cards) + "</div>")
            elif t == "stats":
                parts.append('<div class="ai-stats">' + "".join(f'<div class="ai-stat">{text(it)}</div>' for it in sec["items"]) + "</div>")
            elif t == "gallery":
                tiles = []
                for it in sec["items"]:
                    pic = crop(by_id[it["picture"]]) if it["picture"] else ""
                    # (a picture's own caption reads as one line of text under it, not as label pills)
                    own = {c.id for c in by_id[it["picture"]].meta.get("caption") or []} if it["picture"] else set()
                    cap = (f'<figcaption>{text(it["caption"])}</figcaption>' if it["caption"] and set(it["caption"]) <= own
                           else f'<figcaption>{items(it["caption"])}</figcaption>' if it["caption"] else "")
                    # (a caption the PDF sets over its picture — a panel's name — stays over it)
                    tiles.append(f'<figure class="ai-tile">{cap}{pic}</figure>' if over(it["picture"], it["caption"])
                                 else f'<figure class="ai-tile">{pic}{cap}</figure>')
                # (a grid of pairs keeps the PDF's column count: web_layout.pair_grid)
                cols = sec.get("cols") or min(4, max(1, len(tiles)))
                mw = _mw_style(min_width_of("".join(tiles)))
                parts.append(f'<div class="ai-gallery{" ai-pairs" if sec.get("cols") else ""}" style="--cols:{cols}{mw}">'
                             + "".join(tiles) + "</div>")
            elif t == "picture":
                k = kpis(sec["caption"]) if sec["caption"] else None
                cap = k if k else (f'<figcaption>{text(sec["caption"])}</figcaption>' if sec["caption"] else "")
                parts.append(f'<figure class="ai-figure">{cap}{crop(by_id[sec["picture"]])}</figure>'
                             if over(sec["picture"], sec["caption"]) else
                             f'<figure class="ai-figure">{crop(by_id[sec["picture"]])}{cap}</figure>')
            elif t == "media":
                side = "left" if sec.get("side") == "left" else "right"
                body = "".join(draw(sec["body"]))
                if not body.strip():
                    # nothing left beside the picture (its text went to the page's heading, or was
                    # template furniture): the picture alone, full width — never beside an empty column
                    parts.append(f'<figure class="ai-figure">{crop(by_id[sec["picture"]])}</figure>')
                    continue
                # the two in the page's reading order (the column on the left first), so crawlers
                # and screen readers read them as the PDF does; the stylesheet sets them side by side
                # (a picture beside text that would be too narrow for the words laid over it
                # stacks over the text instead)
                pic_html = crop(by_id[sec["picture"]])
                mw = _mw_style(min_width_of(pic_html)).lstrip(";")
                pic = f'<figure class="ai-media-pic">{pic_html}</figure>'
                text_col = f'<div class="ai-media-body">{body}</div>'
                parts.append(f'<div class="ai-media ai-media-{side}"' + (f' style="{mw}"' if mw else "") + '>'
                             + (pic + text_col if side == "left" else text_col + pic) + '</div>')
        return parts

    parts = draw(sections)

    def panel_of(sec: dict):
        """The colour panel (id, colour) most of a top-level section's text sits on, if any."""
        if sec.get("keyed") or sec.get("rows"):
            return None         # (a grid or stack of boxes, each its own card: no one panel round them)
        try:
            ids = _section_ids(sec)
        except Exception:  # noqa: BLE001 - an unusual section shape just gets no panel
            return None
        counts: dict = {}
        for i in ids:
            p = by_id[i].meta.get("panel") if i in by_id else None
            if p:
                counts[p] = counts.get(p, 0) + 1
        return max(counts, key=counts.get) if counts else None

    # Group the runs of sections that share one panel in the PDF into a card, so the page keeps
    # the PDF's blocking instead of flattening everything onto white. The card is drawn in the
    # theme's surface colour, not the PDF's.
    pids = [panel_of(s) for s in sections]
    grouped: list[str] = []
    i = 0
    while i < len(parts):
        pid = pids[i]
        if not pid:
            grouped.append(parts[i])
            i += 1
            continue
        j = i
        while j < len(parts) and pids[j] == pid:
            j += 1
        grouped.append('<div class="ai-panel">' + "".join(parts[i:j]) + "</div>")
        i = j
    return '<section class="ai-page">' + "".join(grouped) + "</section>"


def list_levels(els: list[Element]) -> list[int]:
    """Each list item's depth from where it starts on the page and the mark it opens with
    (layout.list_indents: points with the same mark set a little apart are one indent), drawn by
    layout.list_depths."""
    from app.extraction.layout import list_depths, list_indents
    if not els:
        return []

    def mark(e: Element) -> str | None:
        n = lead_list_mark(e.text)
        return e.text[:n].strip() or None if n else None
    # points set in columns (a box's brands three across): a point that starts higher than the one
    # before it begins the next column, a list of its own at the same depth — a column further
    # right is no deeper indent
    out: list[int] = []
    start = 0
    for k in range(1, len(els) + 1):
        if k == len(els) or els[k].bbox[1] < els[k - 1].bbox[1] - 1:
            col = els[start:k]
            out += list_depths(list_indents([(e.bbox[0], mark(e), max(e.size, 1.0)) for e in col]))
            start = k
    return out


def nested_list(open_tag: str, items: list[tuple[str, Element]], flat: bool = False) -> str:
    """List items as one HTML list that keeps the PDF's nesting (a point indented under another
    is a list inside that item)."""
    levels = [0] * len(items) if flat else list_levels([e for _, e in items])
    out, depth = [open_tag], 0
    for k, ((h, _), lv) in enumerate(zip(items, levels)):
        if k:
            if lv > depth:
                out.append("<ul>")
            else:
                out.append("</li>" + "</ul></li>" * (depth - lv))
        depth = lv
        out.append(f"<li>{h}")
    if items:
        out.append("</li>" + "</ul></li>" * depth)
    out.append("</ul>")
    return "".join(out)


def credits_for(input_tokens: int, output_tokens: int) -> int:
    from app.ai_usage import shown, usd_for
    from app.config import get_settings
    return shown(usd_for("gemini", input_tokens, output_tokens) / get_settings().ai_credit_usd)


def estimate_credits(pages: dict[int, list[Element]]) -> int:
    tin = tout = 0
    for els in pages.values():
        a, b = estimate_tokens(els)
        tin, tout = tin + a, tout + b
    return credits_for(tin, tout) if pages else 0

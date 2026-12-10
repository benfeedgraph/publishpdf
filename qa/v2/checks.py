"""Automatic checks of a built site against its PDF.

    python3 -I qa/v2/checks.py <run-dir> [--ref <reference.json|dir>]

Needs <run-dir>/pdf/facts.json (pdf_facts.py), <run-dir>/dom.json (shoot.mjs) and the saved HTML
(run_app.py). Writes <run-dir>/checks.json and <run-dir>/summary.md.

Per PDF page ("region" = the web content from the page's anchor #pN to the next page's anchor):
  present    the page has its anchor on the site, once, and the pages run 1..N in order
  title      the page's title (reference) is a heading in its region
  order      the page's lines appear in PDF order in its region (longest in-order run / lines found,
             best of the PDF's content order and its top-to-bottom order) >= 0.90
  misplaced  two words side by side that only PDF page N has both of (or a 3+ digit number only it has) show under another page
  missing    PDF words (>2% of them) or any PDF number (2+ digits) not in the page's region text
  doubled    a PDF line (4+ words) shown more often on the site than the PDF prints it
  charts     every reference chart is an SVG drawn from data (not a picture, not split), with at least
             the reference's number of points, and its values present as HTML text
  tables     a reference table is a real <table>; >=95% of web table cells trace to the page's text
  crawl      the page's numbers (2+ digits) in the JavaScript-off HTML of its region (>= 95%)
  visual     no text overlapping text, no white box on a non-white page (1440 px and 390 px)
Site checks (JavaScript off): numbers %, one h1 per page and titles as headings, JSON-LD valid,
Dataset links resolve, canonical, image alt filled.
Charts, tables and titles use the available PDF inventory. Source-reviewed geometry and values
are used where available (reference.py).
"""
import argparse
import json
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reference
from section_regions import split_page_text  # noqa: E402

ANCH = re.compile(r"^p(\d+)$")
NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
TOK = re.compile(r"[^\W_]+")


# ------------------------------------------------------------------ text helpers
HYPH = re.compile(r"(?<=[^\W\d_])[-‐‑]\s*(?=[^\W\d_])")


def norm(s: str) -> str:
    """Lower case, one form of quotes, and a hyphen between two letters dropped (with any line
    break after it), the same way on the PDF and the HTML side: "large-\nscale", "large-scale"
    and "manu-\nfacturing" / "manufacturing" each read as one word."""
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = s.replace("’", "'").replace("‘", "'").replace("­", "")
    return HYPH.sub("", s)


def toks(s: str) -> list[str]:
    return TOK.findall(norm(s))


def words(s: str) -> list[str]:
    return [t for t in toks(s) if len(t) >= 2 and not t.isdigit()]


def nums(s: str) -> list[str]:
    out = []
    for m in NUM.findall(norm(s)):
        v = m.replace(",", "").rstrip(".")
        if sum(ch.isdigit() for ch in v) >= 2:
            out.append(v)
    return out


def num_set(s: str) -> set[str]:
    """Numbers as printed, plus the same number without trailing zeros after the point (7.10 -> 7.1)."""
    out = set()
    for v in nums(s):
        out.add(v)
        if "." in v:
            out.add(v.rstrip("0").rstrip("."))
    return out


def lis_len(xs: list[int]) -> tuple[int, set[int]]:
    """Length of the longest increasing subsequence and the indexes in it."""
    import bisect
    tails, tails_i, prev = [], [], [-1] * len(xs)
    for i, x in enumerate(xs):
        k = bisect.bisect_left(tails, x)
        if k == len(tails):
            tails.append(x); tails_i.append(i)
        else:
            tails[k] = x; tails_i[k] = i
        prev[i] = tails_i[k - 1] if k else -1
    keep, i = set(), tails_i[-1] if tails_i else -1
    while i >= 0:
        keep.add(i); i = prev[i]
    return len(tails), keep


def count_seq(hay: str, seq: list[str]) -> int:
    s = " " + " ".join(seq) + " "
    n, i = 0, hay.find(s)
    while i >= 0:
        n += 1
        i = hay.find(s, i + 1)
    return n


# ------------------------------------------------------------------ the PDF side
def printed_column_text(pages: list[dict]) -> str:
    """Include complete printed cells that wrap over furniture-classified lines in one column."""
    tokens = []
    for page in pages:
        previous = None
        for line in sorted(page["lines"], key=lambda line: line["order"]):
            b = line["bbox"]
            if previous:
                a = previous
                overlap = min(a[2], b[2]) - max(a[0], b[0])
                height = min(a[3] - a[1], b[3] - b[1])
                wrapped = (height > 0 and overlap >= 0.5 * min(a[2] - a[0], b[2] - b[0])
                           and 0.25 * height <= b[1] - a[1] <= 1.55 * height)
                if not wrapped:
                    tokens.append("\0")
            tokens.extend(toks(line["text"]))
            previous = b
        tokens.append("\0")
    return " " + " ".join(tokens) + " "


def pdf_pages(facts: dict) -> dict[int, dict]:
    out = {}
    for p in facts["pages"]:
        fur = set(p["furniture"])
        lines = [l for i, l in enumerate(p["lines"]) if i not in fur]
        # a word broken at a line end ("manu-" / "facturing") is read joined, as the web reflows it
        text_parts = []
        for l in sorted(lines, key=lambda l: l["order"]):
            t = l["text"]
            if text_parts and re.search(r"[a-z]-$", text_parts[-1]) and re.match(r"[a-z]", t):
                text_parts[-1] = text_parts[-1][:-1] + t
            else:
                text_parts.append(t)
        text = "\n".join(text_parts)
        out[p["page"]] = {"lines": lines, "text": text, "all_text": "\n".join(l["text"] for l in p["lines"]),
                          "images": len(p.get("images") or [])}
    return out


# ------------------------------------------------------------------ the HTML side (JavaScript off)
class Static(HTMLParser):
    """One saved HTML page as a crawler reads it: text per page region, headings, JSON-LD, canonical, images."""
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
    HIDE = {"script", "style", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.region, self.regions = [], None, defaultdict(list)
        self.all_text, self.headings, self.jsonld, self.canonical, self.imgs, self.ids = [], [], [], [], [], set()
        self._h = None
        self._script = None
        self.section_pages = {}

    def _hidden(self):
        return any(t in self.HIDE for t in self.stack)

    def _in(self, tag):
        return tag in self.stack

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "section" and a.get("data-section") and self._in("main"):
            self.section_pages[a["data-section"]] = [int(n) for n in a.get("data-pages", "").split() if n.isdecimal()]
        if a.get("id"):
            self.ids.add(a["id"])
            m = ANCH.match(a["id"])
            if m:
                self.region = int(m.group(1))
        if tag == "link" and "canonical" in (a.get("rel") or "").split():
            self.canonical.append(a.get("href"))
        if tag == "img":
            self.imgs.append({"src": a.get("src", ""), "alt": a.get("alt"), "role": a.get("role"), "aria_hidden": a.get("aria-hidden")})
        if tag == "script" and (a.get("type") or "").lower() == "application/ld+json":
            self._script = []
        if re.fullmatch(r"h[1-6]", tag):
            self._h = [int(tag[1]), []]
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID and self.stack and self.stack[-1] == tag:
            self.stack.pop()

    def handle_endtag(self, tag):
        if tag == "script" and self._script is not None:
            self.jsonld.append("".join(self._script))
            self._script = None
        if re.fullmatch(r"h[1-6]", tag) and self._h:
            self.headings.append({"level": self._h[0], "text": " ".join("".join(self._h[1]).split())})
            self._h = None
        if tag in self.stack:
            while self.stack and self.stack.pop() != tag:
                pass

    def handle_data(self, data):
        if self._script is not None:
            self._script.append(data)
            return
        if self._hidden():
            return
        self.all_text.append(data)
        if self._h:
            self._h[1].append(data)
        if self.region is not None and not self._in("nav"):
            self.regions[self.region].append(data)


def parse_static(path: Path) -> Static:
    s = Static()
    s.raw = path.read_text(errors="replace")
    s.feed(s.raw)
    s.close()
    return s


def strip_chrome(regions: dict, dom: dict, pdf: dict) -> list[str]:
    """Text the site repeats on most of its web pages (a footer note, a back link) is the site's
    chrome, not page content: dropped from the regions unless the PDF itself prints it."""
    html_of = {n: R.get("html") for n, R in regions.items()}
    where = defaultdict(set)
    for n, R in regions.items():
        for c in R.get("chunks") or []:
            if len(c) >= 20:
                where[" ".join(toks(c))].add(html_of[n])
    n_html = len({h for h in html_of.values()})
    pdf_all = " ".join(" ".join(toks(P["all_text"])) for P in pdf.values())
    chrome = {k for k, hs in where.items() if k and len(hs) >= 3 and len(hs) >= 0.5 * n_html and k not in pdf_all}
    # a variant of a chrome note on one web page (the landing page's "...split into the sections
    # above...") is chrome too: most of its words are a chrome note's, and the PDF doesn't print it
    chrome_sets = [set(k.split()) for k in chrome]

    def is_chrome(c):
        k = " ".join(toks(c))
        if k in chrome:
            return True
        if len(c) < 40 or k in pdf_all:
            return False
        w = set(k.split())
        return any(len(w & cs) >= 0.75 * len(w | cs) for cs in chrome_sets)
    if chrome:
        for R in regions.values():
            ch, own = R.get("chunks") or [], R.get("chunkCut") or []
            keep = [i for i, c in enumerate(ch) if not is_chrome(c)]
            R["chunks"] = [ch[i] for i in keep]
            if own:
                R["chunkCut"] = [own[i] for i in keep if i < len(own)]
            R["text"] = " ".join(R["chunks"])
    return sorted(chrome)


def xycut(lines: list[dict], prefer: str = "wide") -> list[dict]:
    """Reading order by recursive cuts at a blank band: the widest one ("wide"), or always a
    column gap first when there is one ("cols"), or always a row gap first ("rows")."""
    if len(lines) <= 1:
        return list(lines)

    def gaps(axis):
        lo, hi = (0, 2) if axis == "x" else (1, 3)
        iv = sorted((l["bbox"][lo], l["bbox"][hi]) for l in lines)
        best, end = (0.0, None), iv[0][1]
        for a, b in iv[1:]:
            if a - end > best[0]:
                best = (a - end, (end + a) / 2)
            end = max(end, b)
        return best

    gx, gy = gaps("x"), gaps("y")
    use_x = gx[0] >= 6 and (gx[0] >= gy[0] if prefer == "wide" else prefer == "cols" or gy[0] < 1)
    if use_x:
        cut = gx[1]
        a = [l for l in lines if (l["bbox"][0] + l["bbox"][2]) / 2 < cut]
        b = [l for l in lines if (l["bbox"][0] + l["bbox"][2]) / 2 >= cut]
    elif gy[0] >= 1:
        cut = gy[1]
        a = [l for l in lines if (l["bbox"][1] + l["bbox"][3]) / 2 < cut]
        b = [l for l in lines if (l["bbox"][1] + l["bbox"][3]) / 2 >= cut]
    else:
        return sorted(lines, key=lambda l: (l["bbox"][1], l["bbox"][0]))
    if not a or not b:
        return sorted(lines, key=lambda l: (l["bbox"][1], l["bbox"][0]))
    return xycut(a, prefer) + xycut(b, prefer)


def unit_orders(lines: list[dict]) -> dict[str, list[dict]]:
    """Candidate reading orders of a page: line by line (content stream, top-to-bottom, and three
    kinds of cuts), and unit by unit: each text block of the PDF read whole, blocks ordered by the
    same cuts (so a page of self-contained cards or titled tables read column by column counts)."""
    out = {"order": sorted(lines, key=lambda l: l["order"]), "gorder": sorted(lines, key=lambda l: l["gorder"])}
    for pref in ("wide", "cols", "rows"):
        out[f"xycut-{pref}"] = xycut(lines, pref)
    blocks = {}
    for l in lines:
        blocks.setdefault(l.get("block"), []).append(l)
    units = []
    for k, ls in blocks.items():
        ls = sorted(ls, key=lambda l: l["order"])
        units.append({"bbox": [min(l["bbox"][0] for l in ls), min(l["bbox"][1] for l in ls),
                               max(l["bbox"][2] for l in ls), max(l["bbox"][3] for l in ls)], "lines": ls})
    # unit readings only where the page is made of titled units (cards, tiles, titled tables): a
    # block whose first line is set apart (bold over plain text, or larger), at least 3 of them
    def titled(ls):
        return len(ls) >= 2 and ((ls[0]["bold"] and not all(x["bold"] for x in ls))
                                 or ls[0]["size"] > max(x["size"] for x in ls[1:]) + 0.4)
    if sum(1 for u in units if titled(u["lines"])) >= 3:
        for pref in ("wide", "cols", "rows"):
            out[f"units-{pref}"] = [l for u in xycut(units, pref) for l in u["lines"]]
    return out


# ------------------------------------------------------------------ checks
ORDER_TOKEN = re.compile(r"[~≈]\s*\d+|[^\W_]+")


def order_tokens(text: str) -> list[str]:
    """An approximate chart callout and an exact number in a paragraph mark different positions."""
    if "~" not in text and "≈" not in text:
        return toks(text)
    return ["~" + t[1:].lstrip() if t.startswith(("~", "≈")) else t
            for t in ORDER_TOKEN.findall(norm(text))]


def check_order(lines: list[dict], text: str) -> dict:
    hay = " " + " ".join(order_tokens(text)) + " "
    best = None
    for key, seq in unit_orders(lines).items():
        pos, used, last = [], [], -1
        for l in seq:
            t = order_tokens(l["text"])
            if len(t) < 2:
                continue
            s = " " + " ".join(t) + " "
            i = hay.find(s, last + 1)
            if i < 0:
                i = hay.find(s)
            if i < 0:
                continue
            pos.append(i); used.append(l["text"]); last = i
        n, keep = lis_len(pos)
        score = n / len(pos) if pos else None
        r = {"by": key, "score": None if score is None else round(score, 3), "lines_found": len(pos),
             "out_of_order": [used[i] for i in range(len(used)) if i not in keep][:6]}
        if best is None or (score or 0) > (best["score"] or 0):
            best = r
    best["pass"] = best["score"] is None or best["lines_found"] < 3 or best["score"] >= 0.9
    best["why"] = "" if best["pass"] else (f"{best['score']:.0%} of {best['lines_found']} lines in PDF order; out of order: "
                                           + " / ".join(x[:40] for x in best["out_of_order"][:3]))
    return best


MULTIPLIER = re.compile(r"(?<![\w.])(?:\d+(?:\.\d+)?\s*)?[x×](?!\w)", re.I)


def multiplier(text: str) -> str:
    return "".join(text.lower().split()).replace("×", "x")


def repeated_heading_content(lines: list[dict], section_headings: set[str], page_title: str) -> tuple[Counter, set[str]]:
    """A section title already shown can carry its own numbers. Body values still need page evidence."""
    heading_words, heading_numbers, body_numbers = Counter(), set(), set()
    title = " ".join(toks(page_title))
    numeric_title = title in section_headings and bool(nums(page_title))
    for line in lines:
        text = line["text"]
        key = " ".join(toks(text))
        if key in section_headings:
            heading_words.update(words(text))
        if numeric_title:
            target = heading_numbers if key == title else body_numbers
            target.update(nums(text))
    return heading_words, heading_numbers - body_numbers


def chart_values(points: list[dict]) -> list[str]:
    out = []
    for p in points:
        v = norm(str(p.get("value", ""))).replace(",", "").strip()
        if MULTIPLIER.fullmatch(v):
            out.append(multiplier(v))
            continue
        m = re.search(r"-?\d+(?:\.\d+)?", v)
        if m:
            out.append(m.group(0).lstrip("-"))
    return out


def present(v: str, numset: set[str], tokset: set[str]) -> bool:
    if v in numset or v in tokset:
        return True
    if "." in v and v.rstrip("0").rstrip(".") in numset | tokset:
        return True
    return False


NCC_OK = 0.55          # a located cut must match its page at least this well


def _area(b) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _inter(a, b) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _union_cover(ref, boxes) -> float:
    """Share of the reference area under at least one of the boxes (sampled on a 40 x 40 grid)."""
    if not boxes:
        return 0.0
    hit = 0
    for i in range(40):
        for j in range(40):
            x = ref[0] + (i + 0.5) * (ref[2] - ref[0]) / 40
            y = ref[1] + (j + 0.5) * (ref[3] - ref[1]) / 40
            hit += any(b[0] <= x <= b[2] and b[1] <= y <= b[3] for b in boxes)
    return hit / 1600


def placed_cuts(R: dict, n: int, loc: dict) -> list[tuple[dict, list, float, str]]:
    """The cuts in page n's region with the PDF area each shows: declared by the page
    (data-page / data-bbox), else found by matching its screenshot against page n."""
    out = []
    for c in R.get("cuts") or []:
        dec = c.get("declared")
        if dec and dec.get("page") in (None, n):
            out.append((c, dec["bbox"], 1.0, "declared"))
            continue
        L = loc.get(f"p{n:02d}-{c['i']}")
        if L and L.get("bbox") and L.get("ncc", 0) >= NCC_OK:
            out.append((c, L["bbox"], L["ncc"], "located"))
    return out


def check_figures(kind: str, items: list[dict], R: dict, n: int, loc: dict, lines: list[dict]) -> dict:
    """A chart / diagram placed as it is in the PDF passes when
    (a) present and whole: one cut covers >= 90% of its area on the page (and is not a much bigger picture);
    (b) that cut sits under its own page (in the section holding it);
    (c) readable: a chart's numbers are in the cut's SVG <text> or its values <table> (also inside <details>);
        a diagram's words are in the cut's SVG <text> or its figure;
    (d) none of its words shows again elsewhere on the page."""
    cuts = placed_cuts(R, n, loc)
    chunks, owner = R.get("chunks") or [], R.get("chunkCut") or []
    rows = []
    for it in items:
        bb = it.get("bbox")
        row = {"kind": it.get("kind"), "title": (it.get("title") or "")[:80], "area_known": bool(bb)}
        chosen = None
        if bb:
            cov = [(c, _inter(cb, bb) / max(_area(bb), 1e-6), _area(cb) / max(_area(bb), 1e-6), cb, how, sc) for c, cb, sc, how in cuts]
            max_area_ratio = it.get("max_area_ratio", 2.5)
            whole = [x for x in cov if x[1] >= 0.9 and x[2] <= max_area_ratio]
            big = [x for x in cov if x[1] >= 0.9 and x[2] > max_area_ratio]
            parts = [x for x in cov if x[1] >= 0.05]
            union = _union_cover(bb, [x[3] for x in parts])
            # Diagram references may describe parts of the same composition. A plotted chart
            # needs its own cut when another distinct plot is printed beside it.
            merged = [x for x in whole if kind == "chart" and any(other is not it and other.get("bbox")
                      and _area(other["bbox"]) > 0 and _inter(bb, other["bbox"]) == 0
                      and _inter(x[3], other["bbox"]) >= 0.9 * _area(other["bbox"])
                      for other in items)]
            whole = [x for x in whole if x not in merged]
            if whole:
                x = min(whole, key=lambda x: x[2])
                chosen = x[0]
                row["a"] = {"pass": True, "cover": round(x[1], 2), "size": round(x[2], 2), "how": x[4], "ncc": x[5]}
                # Even a full-size outer cut can leave a labelled part in another standalone image.
                for part in it.get("parts", []):
                    box = part["bbox"]
                    for other, cb, _, _ in cuts:
                        if other is not chosen and _inter(cb, box) >= 0.85 * max(_area(cb), _area(box)):
                            row["a"].update({"pass": False, "why": f"{part['title']} is shown in a separate cut"})
                            break
            elif merged:
                row["a"] = {"pass": False, "why": "merged with a separate reference chart", "cover": round(max(x[1] for x in merged), 2)}
            elif big:
                x = min(big, key=lambda x: x[2])
                row["a"] = {"pass": False, "why": f"inside a picture {x[2]:.1f}x its size", "cover": round(x[1], 2)}
            elif len(parts) >= 2 and union >= 0.9:
                row["a"] = {"pass": False, "why": f"split over {len(parts)} pieces", "cover": round(union, 2)}
            elif parts:
                row["a"] = {"pass": False, "why": f"only {union:.0%} of its area shown", "cover": round(union, 2)}
            else:
                row["a"] = {"pass": False, "why": "missing under its page", "cover": 0}
        else:                                         # no reference area: the first cut on the page stands in
            cs = R.get("cuts") or []
            chosen = cs[0] if cs else None
            row["a"] = {"pass": bool(cs), "why": "" if cs else "no picture or SVG under its page",
                        "note": "area not checked (the reference has no area)"}
        row["b"] = {"pass": chosen is not None}
        row["drawn_as"] = (chosen or {}).get("kind") and ("svg" if chosen["kind"] == "svg" else "picture")
        # (c) readable
        inside = [l for l in lines if bb and bb[0] <= (l["bbox"][0] + l["bbox"][2]) / 2 <= bb[2] and bb[1] <= (l["bbox"][1] + l["bbox"][3]) / 2 <= bb[3]]
        if chosen is None:
            row["c"] = {"pass": False, "why": "nothing to read"}
        elif kind == "chart":
            vals = chart_values(it.get("points") or [])
            txt = (chosen.get("svgText") or "") + " " + (chosen.get("tableText") or "")
            ns, ts = num_set(txt), set(toks(txt))
            multiples = {multiplier(m[0]) for m in MULTIPLIER.finditer(txt)}
            multiples.update(multiplier(v) for v in chosen.get("tableMultipliers", []))
            found = sum(v in multiples if v.endswith("x") else present(v, ns, ts) for v in vals)
            row["c"] = {"pass": not vals or found >= 0.9 * len(vals), "found": found, "of": len(vals),
                        "in_details": chosen.get("inDetails"), "why": f"numbers readable {found}/{len(vals)}"}
        else:
            want = [t for l in inside for t in toks(l["text"])]
            txt = set(toks((chosen.get("svgText") or "") + " " + (chosen.get("figText") or "")))
            found = sum(1 for t in want if t in txt)
            row["c"] = {"pass": not want or found >= 0.9 * len(want), "found": found, "of": len(want),
                        "why": f"words readable {found}/{len(want)}"}
        # (d) its words shown again elsewhere on the page
        if chosen is None or not bb:
            row["d"] = {"pass": chosen is not None, "na": not bb, "dups": []}
        else:
            out_hay = " " + " ".join(" ".join(toks(c)) for c, o in zip(chunks, owner) if o != chosen["i"]) + " "
            in_hay = " " + " ".join(" ".join(toks(c)) for c, o in zip(chunks, owner) if o == chosen["i"]) + " "
            outside_pdf = " " + " ".join(" ".join(toks(l["text"])) for l in lines if l not in inside) + " "
            dups = []
            page_pdf = " " + " ".join(" ".join(toks(l["text"])) for l in lines) + " "
            for l in inside:
                t = toks(l["text"])
                if not t or not any(len(x) >= 2 for x in t):
                    continue
                # a single short word ("Q2", "FY27") is compared with how often the whole PDF page prints it
                w, p_ = count_seq(out_hay, t), count_seq(page_pdf if len(t) == 1 else outside_pdf, t)
                # an SVG cut shows a line only if its visible text holds it (its <title>/<desc> and a
                # transparent text layer are not shown): otherwise the copy outside is the only one seen
                if chosen["kind"] == "svg" and not count_seq(in_hay, t):
                    continue
                if w > p_:
                    dups.append(l["text"][:40])
            row["d"] = {"pass": not dups, "dups": dups[:8]}
        row["pass"] = all(row[k]["pass"] for k in ("a", "b", "c", "d"))
        why = [row["a"].get("why")] if not row["a"]["pass"] else []
        if not row["c"]["pass"] and chosen is not None:
            why.append(row["c"]["why"])
        if not row["d"]["pass"] and row["d"]["dups"]:
            why.append("shown again on the page: " + ", ".join(row["d"]["dups"][:4]))
        row["why"] = "; ".join(w for w in why if w)
        rows.append(row)
    return {"ref": len(items), "cuts": len(R.get("cuts") or []), "placed": len(cuts), "items": rows,
            "svg_cuts": sum(1 for c in R.get("cuts") or [] if c["kind"] == "svg"),
            "pass": all(r["pass"] for r in rows), "na": not items,
            "why": "; ".join(f"{r['kind']}: {r['why']}" for r in rows if not r["pass"])[:400]}


def check_tables(ref_tables: list[dict], R: dict, pdf_text: str) -> dict:
    tables = [t for t in (R.get("tables") or []) if not t.get("isValues")]
    pdf_t, pdf_n = set(toks(pdf_text)), num_set(pdf_text)
    cells = [c for t in tables for row in t["cells"] for c in row if toks(c)]
    traced = sum(1 for c in cells if all(x in pdf_t for x in toks(c)))
    page_nums = set(nums(pdf_text))
    in_tables = set().union(*[num_set(" ".join(" ".join(r) for r in t["cells"])) for t in tables]) if tables else set()
    biggest = max((len(num_set(" ".join(" ".join(r) for r in t["cells"])) & page_nums) for t in tables), default=0)
    r = {"ref": len(ref_tables), "ref_rows": [t.get("rows") for t in ref_tables], "web": len(tables),
         "web_rows": [t["rows"] for t in tables], "tbodies": [t.get("tbodies") for t in tables],
         "cells": len(cells), "cells_traced": traced,
         "cells_traced_pct": round(traced / len(cells), 3) if cells else None,
         "page_numbers_in_tables": round(len(page_nums & in_tables) / len(page_nums), 3) if page_nums else None,
         "page_numbers_in_biggest_table": round(biggest / len(page_nums), 3) if page_nums else None,
         "anchor_in_table": R.get("anchorInTable"),
         "continues": any(t.get("part", 0) > 0 for t in tables),
         "header_repeated": [t.get("headRepeated") for t in tables if t.get("part", 0) > 0],
         "headers": [" | ".join(t["cells"][0])[:200] if t["cells"] else "" for t in tables]}
    why = []
    if ref_tables and not tables:
        why.append("no real <table> (picture or loose text)")
    if cells and traced < 0.95 * len(cells):
        why.append(f"cells traced to the PDF {traced}/{len(cells)}")
    r["pass"], r["why"], r["na"] = not why, "; ".join(why), not ref_tables and not tables
    _ = pdf_n
    return r


def check_visual(R: dict) -> dict:
    m = R.get("mobile") or {}
    ov, wb = R.get("overlaps") or [], R.get("whiteBoxes") or []
    mov, mwb = m.get("overlaps") or [], m.get("whiteBoxes") or []
    why = []
    if ov or mov:
        why.append(f"text over text: {len(ov)} at 1440, {len(mov)} at 390")
    if wb or mwb:
        why.append(f"white boxes: {len(wb)} at 1440, {len(mwb)} at 390")
    return {"overlaps": ov[:5], "overlaps_390": mov[:5], "white_boxes": wb[:5], "white_boxes_390": mwb[:5],
            "pass": not why, "why": "; ".join(why)}


def title_check(ref_title: str, R: dict | None, page_map_entry: dict | None, regions: dict, pdf_text: str = "") -> dict:
    """The page's title is a heading in its region, or (a title repeated over one topic's pages)
    the heading of the web section / web page that holds the page."""
    if not ref_title.strip():
        return {"pass": True, "na": True}
    if " ".join(toks(ref_title)) not in " ".join(toks(pdf_text)):
        return {"pass": True, "na": True, "ref": ref_title[:120], "why": "the reference title is not the PDF's own text"}
    heads = [h["text"] for h in (R or {}).get("headings") or []]
    for Rm in regions.values():
        if Rm is not R and Rm.get("page", 1e9) < (R or {}).get("page", 0) and (
                Rm.get("html") == (R or {}).get("html") or (Rm.get("section") and Rm.get("section") == (R or {}).get("section"))):
            heads += [h["text"] for h in Rm.get("headings") or []]
    t = " ".join(toks(ref_title))
    ok = any(t and (t == " ".join(toks(h)) or (len(t) > 8 and t in " ".join(toks(h)))) for h in heads)
    return {"pass": ok, "ref": ref_title[:120], "headings": [h[:120] for h in heads[:4]], "na": False,
            "why": "" if ok else "the page title is not a heading in its region"}


# ------------------------------------------------------------------ crawl (site level, JavaScript off)
def crawl_checks(run: dict, d: Path, site: str, statics: dict[str, Static], ref: dict, pdf: dict, http) -> dict:
    pages = [p for p in run.get(f"{site}_pages", []) if p.get("file")]
    root = run.get(f"{site}_root")
    hosts = set(run.get("published_hosts") or [])
    h1_bad, ld_bad, ld_n, ds, ds_ok, ds_bad, canon_bad, imgs, alt_ok = [], [], 0, 0, 0, [], [], 0, 0
    all_heads = []
    for p in pages:
        s = statics[p["path"]]
        if sum(1 for h in s.headings if h["level"] == 1) != 1:
            h1_bad.append(p["path"] or "/")
        all_heads += [" ".join(toks(h["text"])) for h in s.headings]
        for raw in s.jsonld:
            ld_n += 1
            try:
                j = json.loads(raw)
            except Exception as e:
                ld_bad.append(f"{p['path'] or '/'}: {str(e)[:60]}")
                continue
            items = j if isinstance(j, list) else (j.get("@graph") or [j])
            if not (isinstance(j, dict) and "schema.org" in str(j.get("@context", ""))) and not isinstance(j, list):
                ld_bad.append(f"{p['path'] or '/'}: no schema.org @context")
            for it in items:
                if isinstance(it, dict) and "Dataset" in str(it.get("@type")):
                    ds += 1
                    urls = [it.get("url"), it.get("@id")] + [x.get("contentUrl") for x in (it.get("distribution") or []) if isinstance(x, dict)]
                    urls = [u for u in urls if isinstance(u, str) and u]
                    ok = bool(urls) and all(resolve(u, p["path"], root, hosts, statics, http) for u in urls)
                    ds_ok += ok
                    if not ok:
                        ds_bad.append(f"{p['path'] or '/'}: {urls[:2]}")
        # exactly one canonical link, naming this page (the preview writes the site's origin as the
        # preview path; the published site writes its own origin)
        if len(s.canonical) != 1 or canon_path(s.canonical[0] or "", root, hosts) != own_path(p["path"], statics):
            canon_bad.append(f"{p['path'] or '/'}: {[canon_path(c or '', root, hosts) for c in s.canonical[:2]]}")
        for im in s.imgs:
            if im.get("aria_hidden") == "true" or im.get("role") == "presentation":
                continue
            imgs += 1
            alt_ok += bool((im.get("alt") or "").strip())
    titles = [r["title"] for r in ref.values() if r.get("title", "").strip()]
    t_ok = sum(1 for t in titles if any(" ".join(toks(t)) in h or h == " ".join(toks(t)) for h in all_heads if h))
    out = {
        "html_pages": len(pages),
        "one_h1": {"bad": h1_bad[:8], "pass": not h1_bad},
        "titles_as_headings": {"found": t_ok, "of": len(titles), "pass": not titles or t_ok >= 0.9 * len(titles)},
        "jsonld": {"blocks": ld_n, "bad": ld_bad[:8], "pages_without": sum(1 for p in pages if not statics[p["path"]].jsonld),
                   "pass": ld_n > 0 and not ld_bad},
        "datasets": {"count": ds, "resolve": ds_ok, "bad": ds_bad[:8], "pass": ds > 0 and ds_ok == ds},
        "canonical": {"bad": canon_bad[:8], "pass": not canon_bad},
        "image_alt": {"filled": alt_ok, "of": imgs, "pct": round(alt_ok / imgs, 3) if imgs else None,
                      "pass": not imgs or alt_ok >= 0.95 * imgs},
    }
    # numbers: every 2+ digit number of the PDF (running headers/footers aside) somewhere in the site's HTML
    site_nums = set()
    for s in statics.values():
        site_nums |= num_set(" ".join(s.all_text))
    tot = found = 0
    for n, P in pdf.items():
        ns = set(nums(P["text"]))
        tot += len(ns)
        found += sum(1 for v in ns if present(v, site_nums, set()))
    out["numbers_anywhere"] = {"found": found, "of": tot, "pct": round(found / tot, 3) if tot else None,
                               "pass": not tot or found >= 0.95 * tot}
    return out


def canon_path(u: str, root: str, hosts: set[str]) -> str | None:
    pu = urllib.parse.urlparse(u)
    if pu.netloc:
        return pu.path.lstrip("/") if pu.netloc in hosts or not hosts else None
    if pu.path.startswith(root + "/") or pu.path == root:
        return pu.path[len(root) + 1:]
    return None


def own_path(path: str, statics: dict) -> str:
    """The site root ("") serves the report's landing page: its canonical is the landing page's path."""
    if path:
        return path
    for k, v in statics.items():
        if k and v.raw == statics[""].raw:
            return k
    return path


def resolve(u: str, page_path: str, root: str, hosts: set[str], statics: dict, http) -> bool:
    """A Dataset link resolves when it lands on a saved site page (and its #anchor exists there) or the file answers 200."""
    pu = urllib.parse.urlparse(u)
    path, frag = pu.path, pu.fragment
    if pu.netloc and pu.netloc not in hosts:
        return http(u) == 200
    if path.startswith(root + "/"):
        rel = path[len(root) + 1:]
    elif pu.netloc:
        rel = path.lstrip("/")
    elif not path:
        rel = page_path
    else:
        rel = urllib.parse.urljoin("/" + page_path, path).lstrip("/")
    if rel in statics or (rel + "/") in statics:
        s = statics.get(rel) or statics.get(rel + "/")
        return not frag or frag in s.ids
    return http(f"{root}/{rel}") == 200


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--ref", help="reference JSON (inventory or v2 labelled pages); default: the content inventory")
    ap.add_argument("--areas", help="v2 report document giving chart / diagram areas; default: ~/Desktop/pp/v2/assembled/<pdf>/document.json")
    a = ap.parse_args()
    d = Path(a.run_dir)
    run = json.loads((d / "run.json").read_text())
    facts = json.loads((d / "pdf" / "facts.json").read_text())
    dom = json.loads((d / "dom.json").read_text())
    pmap = {p["page"]: p for p in json.loads((d / "page-map.json").read_text()).get("pages", [])} if (d / "page-map.json").exists() else {}
    stem = Path(run["pdf_name"]).stem
    ref_path = Path(a.ref) if a.ref else reference.default_ref(stem)
    ref = reference.load(ref_path)
    # chart / diagram areas: the v2 report document (page + area + points) when there is one
    areas_path = Path(a.areas) if a.areas else reference.default_areas(stem, d)
    areas = reference.load_areas(areas_path)
    loc = json.loads((d / "cuts.json").read_text()) if (d / "cuts.json").exists() else {}
    contrast = json.loads((d / "contrast.json").read_text()) if (d / "contrast.json").exists() else {}
    pdf = pdf_pages(facts)
    N = len(pdf)
    regions = {int(k): v for k, v in dom["pages"].items()}
    chrome = strip_chrome(regions, dom, pdf)

    # JavaScript-off HTML: the published site when there is one, else the preview
    n_pub = sum(1 for p in run.get("published_pages", []) if p.get("file"))
    n_pre = sum(1 for p in run.get("preview_pages", []) if p.get("file"))
    site = "published" if n_pub and n_pub >= n_pre - 1 else "preview"
    statics = {p["path"]: parse_static(d / "site" / site / p["file"]) for p in run.get(f"{site}_pages", []) if p.get("file")}
    static_region = defaultdict(str)
    for path in sorted(statics, key=lambda x: (x == "", x)):       # the report's own pages before the root copy
        for n, parts in statics[path].regions.items():
            if n not in static_region:
                static_region[n] = " ".join(parts)
    static_region.update(split_page_text(statics))

    cookie = {"Cookie": f"ppdf_session={run.get('token')}", "x-ppdf-csrf": "1"}

    def http(u: str) -> int:
        url = u if u.startswith("http") else run["api"] + u
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=cookie, method="GET"), timeout=30) as r:
                return r.status
        except Exception as e:
            return getattr(e, "code", 0)

    # what only one PDF page prints: a 3+ digit number no other page has, or two words side by side
    # on one of its lines (3+ letters each, one of 4+) that no other page has both of. A pair, not
    # a single word, so a button's "Download" never counts as page 5's "download".
    page_toks = {n: set(toks(P["all_text"])) for n, P in pdf.items()}
    # a page also "has" a word its text layer prints glued to others (no spaces): letters-only match
    page_letters = {n: "".join(toks(P["all_text"])) for n, P in pdf.items()}

    class Has:
        def __init__(self, n):
            self.t, self.l = page_toks[n], page_letters[n]

        def __contains__(self, w):
            return w in self.t or (len(w) >= 3 and w in self.l)
    unique = defaultdict(set)
    for n, P in pdf.items():
        others = [Has(m) for m in pdf if m != n]
        for line in P["all_text"].split("\n"):
            t = toks(line)
            for x in t:
                if x.isdigit() and len(x) >= 3 and not any(x in o for o in others):
                    unique[n].add(x)
            for a, b in zip(t, t[1:]):
                if (min(len(a), len(b)) >= 3 and max(len(a), len(b)) >= 4 and not (a.isdigit() or b.isdigit())
                        and not any(a in o and b in o for o in others)):
                    unique[n].add(f"{a} {b}")
    def region_marks(text):
        t = toks(text)
        return set(t) | {f"{a} {b}" for a, b in zip(t, t[1:])}
    region_toks = {n: region_marks(R.get("text", "")) for n, R in regions.items()}
    # every web region's text together, and every PDF line, for the doubled check
    web_all = " " + " ".join(" ".join(toks(regions[n].get("text", ""))) + " \u0000" for n in sorted(regions)) + " "
    # how often the PDF prints a line's words in a row, wherever its lines break: the most found
    # in any of three readings of each page (content stream, top-to-bottom, cuts), so a phrase the
    # content stream interleaves with other text is still counted
    def page_stream(P, key):
        seq = xycut(P["lines"]) if key == "xy" else sorted(P["lines"], key=lambda l: l[key])
        return " ".join(toks("\n".join(l["text"] for l in seq)))
    pdf_alls = [" " + " ".join(page_stream(P, k) + " \u0000" for _, P in sorted(pdf.items())) + " "
                for k in ("order", "gorder", "xy")]
    pdf_alls.append(printed_column_text(facts["pages"]))
    # Repeated lines near a page edge are classified as furniture for reading-order checks.
    # A signature or date printed there still counts when comparing how often the site shows it.
    printed_lines = Counter(" ".join(toks(line["text"])) for page in facts["pages"] for line in page["lines"])
    pdf_line_counts = {}

    # presence and order of pages across the site
    seen_order = []
    for h in dom["htmlPages"]:
        if h["path"] != "":
            seen_order.append(h["anchors"])
    flat = [n for a_ in seen_order for n in a_]
    chunks_sorted = all(a_ == sorted(a_) for a_ in seen_order)
    ranges = sorted((min(a_), max(a_)) for a_ in seen_order if a_)
    no_interleave = all(ranges[i][1] < ranges[i + 1][0] for i in range(len(ranges) - 1))

    pages_out = {}
    for n in range(1, N + 1):
        P, R, rf = pdf[n], regions.get(n), ref.get(n, {"title": "", "charts": [], "tables": [], "diagrams": []})
        row = {"page": n}
        anchors = (R or {}).get("anchorCount", 1 if R else 0)
        duplicate = flat.count(n) > 1 or (R or {}).get("dupAnchor") or anchors > 1
        row["present"] = {"pass": anchors == 1 and not duplicate, "html": (R or {}).get("html"),
                          "why": f"duplicate anchor #p{n}" if duplicate else ("" if anchors else f"no anchor #p{n} on the site")}
        if R and R.get("fragments"):
            row["present"]["sections"] = [part["html"] for part in R["fragments"]]
        if R is None:
            for k in ("title", "order", "misplaced", "missing", "doubled", "charts", "diagrams", "tables", "crawl", "visual"):
                row[k] = {"pass": False, "why": "page not on the site"}
            pages_out[n] = row
            continue
        row["title"] = title_check(rf.get("title", ""), R, pmap.get(n), regions, P["all_text"])
        row["order"] = check_order(P["lines"], R.get("text", ""))
        mis = {}
        for m, tk in region_toks.items():
            if m != n:
                hit = sorted(unique[n] & tk)
                if hit:
                    mis[m] = hit[:8]
        row["misplaced"] = {"pass": not mis, "under_other_pages": mis,
                            "why": "; ".join(f"under p{m}: {', '.join(w)}" for m, w in sorted(mis.items()))[:300]}
        # missing words (as a multiset) and numbers
        # words drawn in about the colour of what is under them can't be read: not shown
        inv_text = " ".join(t for _, t, _ in (contrast.get(str(n)) or {}).get("low", []))
        wc, pc = Counter(words(R.get("text", ""))) - Counter(words(inv_text)), Counter(words(P["text"]))
        rt = toks(R.get("text", ""))
        joined = {rt[i] + rt[i + 1] for i in range(len(rt) - 1)}
        # a title the PDF repeats on each page of one topic is shown once, as the heading of the web
        # section (or web page) that already holds an earlier page: not missing here
        shown_heads = {" ".join(toks(h["text"])) for m, Rm in regions.items() if m < n and (
            Rm.get("html") == R.get("html") or (Rm.get("section") and Rm.get("section") == R.get("section")))
            for h in Rm.get("headings") or []}
        repeated, heading_numbers = repeated_heading_content(P["lines"], shown_heads, (pmap.get(n) or {}).get("title", ""))
        pc = pc - repeated
        # a PDF page whose text layer has no spaces ("thecompanyisrequired") is matched letters-only
        web_letters = "".join(rt)
        shown_w = {w: c - wc[w] for w, c in pc.items() if c > wc[w] and w not in joined
                   and not (len(w) >= 6 and w in web_letters)}
        hc = Counter(words(R.get("hidden", "")))      # screen-reader-only text: in the HTML, but not shown as text
        miss_w = {w: c - hc[w] for w, c in shown_w.items() if c > hc[w]}
        hidden_only = sum(shown_w.values()) - sum(miss_w.values())
        miss_w_n = sum(miss_w.values())
        tot_w = sum(pc.values())
        web_nums, hid_nums = num_set(R.get("text", "")), num_set(R.get("hidden", ""))
        pdf_nums = set(nums(P["text"]))
        miss_n = sorted(v for v in pdf_nums if v not in heading_numbers and not present(v, web_nums | hid_nums, set()))
        hid_n = sorted(v for v in pdf_nums if not present(v, web_nums, set()) and present(v, hid_nums, set()))
        row["missing"] = {"words_missing": miss_w_n, "words": tot_w, "pct": round(miss_w_n / tot_w, 3) if tot_w else 0,
                          "numbers_missing": len(miss_n), "numbers": len(pdf_nums),
                          "hidden_only_words": hidden_only, "hidden_only_numbers": len(hid_n),
                          "invisible_text": [t[:60] for _, t, _ in (contrast.get(str(n)) or {}).get("low", [])][:8],
                          "examples": sorted(miss_w, key=lambda w: -miss_w[w])[:12], "number_examples": miss_n[:12],
                          "pass": (not tot_w or miss_w_n <= 0.02 * tot_w) and not miss_n}
        row["missing"]["why"] = "" if row["missing"]["pass"] else (
            f"{miss_w_n}/{tot_w} words, {len(miss_n)}/{len(pdf_nums)} numbers not in the HTML"
            + (f"; invisible (text on a same-colour ground): {', '.join(row['missing']['invisible_text'][:3])}" if row["missing"]["invisible_text"] else ""))
        dbl = []
        # a line ending in a hyphen is read together with the next one (the PDF broke a word there)
        logical, carry = [], ""
        for l in sorted(P["lines"], key=lambda l: l["order"]):
            txt = (carry + l["text"]) if carry else l["text"]
            if re.search(r"[^\W\d_][-‐‑]$", txt.strip()):
                carry = txt.strip()
                continue
            carry = ""
            logical.append({"text": txt})
        if carry:
            logical.append({"text": carry})
        for l in logical:
            t = toks(l["text"])
            if len(t) >= 4:
                key = " ".join(t)
                if key not in pdf_line_counts:
                    pdf_line_counts[key] = max(printed_lines[key], *(count_seq(pa, t) for pa in pdf_alls))
                c_web, c_pdf = count_seq(web_all, t), pdf_line_counts[key]
                if c_web > c_pdf:
                    dbl.append(f"{l['text'][:60]} (x{c_web}, PDF x{c_pdf})")
        row["doubled"] = {"pass": not dbl, "lines": dbl[:6], "why": "; ".join(dbl[:3])}
        st = static_region.get(n, "")
        fa = areas.get(n) if areas else None
        row["charts"] = check_figures("chart", (fa or {}).get("charts", []) if areas else rf["charts"], R, n, loc, P["lines"])
        row["diagrams"] = check_figures("diagram", (fa or {}).get("diagrams", []) if areas else rf.get("diagrams", []), R, n, loc, P["lines"])
        row["tables"] = check_tables(rf["tables"], R, P["text"])
        sn = num_set(st)
        cn = [v for v in pdf_nums if present(v, sn, set())]
        row["crawl"] = {"numbers_in_static_html": f"{len(cn)}/{len(pdf_nums)}",
                        "pct": round(len(cn) / len(pdf_nums), 3) if pdf_nums else None,
                        "pass": not pdf_nums or len(cn) >= 0.95 * len(pdf_nums)}
        row["crawl"]["why"] = "" if row["crawl"]["pass"] else f"numbers in JS-off HTML {len(cn)}/{len(pdf_nums)}"
        row["visual"] = check_visual(R)
        row["diagrams_ref"] = [f"{x['kind']} ({x['nodes']} nodes)" for x in rf.get("diagrams", [])]
        row["shot"] = R.get("shot")
        row["shot_390"] = (R.get("mobile") or {}).get("shot")
        row["cut"] = R.get("cut")
        pages_out[n] = row

    PAGE_CHECKS = ["present", "title", "order", "misplaced", "missing", "doubled", "charts", "diagrams", "tables", "crawl", "visual"]
    summary = {}
    for k in PAGE_CHECKS:
        na = sum(1 for r in pages_out.values() if r[k].get("na"))
        ps = sum(1 for r in pages_out.values() if r[k]["pass"] and not r[k].get("na"))
        summary[k] = {"pass": ps, "fail": N - ps - na, "na": na}
    for k in ("charts", "diagrams"):
        al = [c for r in pages_out.values() for c in (r[k].get("items") or [])]
        summary[f"{k}_detail"] = {
            "ref": len(al), "whole": sum(c["a"]["pass"] and c["area_known"] for c in al),
            "split": sum("split" in (c["a"].get("why") or "") for c in al),
            "inside_bigger_picture": sum("inside a picture" in (c["a"].get("why") or "") for c in al),
            "partial": sum("only" in (c["a"].get("why") or "") for c in al),
            "missing": sum("missing" in (c["a"].get("why") or "") or "no picture" in (c["a"].get("why") or "") for c in al),
            "readable": sum(c["c"]["pass"] for c in al), "no_duplicates": sum(c["d"]["pass"] for c in al),
            "as_svg": sum(c["drawn_as"] == "svg" for c in al), "as_picture": sum(c["drawn_as"] == "picture" for c in al),
            "area_known": sum(c["area_known"] for c in al), "pass": sum(c["pass"] for c in al)}
    site_checks = crawl_checks(run, d, site, statics, ref, pdf, http)
    site_checks["pages_in_order"] = {"pass": chunks_sorted and no_interleave and sorted(set(flat)) == list(range(1, N + 1)),
                                     "found": len(set(flat)), "of": N, "html_pages": len(seen_order)}

    cases = run_cases(Path(__file__).resolve().parent / "cases.json", run["pdf_name"], pages_out, N)
    out = {"pdf": run["pdf_name"], "site": site, "chrome_removed": chrome[:10], "reference": str(ref_path) if ref_path else None, "areas": str(areas_path) if areas_path else None, "pages_n": N,
           "summary": summary, "site_checks": site_checks, "cases": cases, "pages": pages_out}
    (d / "checks.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    write_summary(d, out, run)
    print(f"{run['pdf_name']}: " + ", ".join(f"{k} {v['pass']}/{v['pass'] + v['fail']}" for k, v in summary.items() if k in PAGE_CHECKS))


def run_cases(path: Path, pdf_name: str, pages: dict, N: int) -> list[dict]:
    cases = json.loads(path.read_text())["cases"]
    out = []
    for c in cases:
        if c["pdf"] != pdf_name:
            continue
        ps = list(range(1, N + 1)) if c["pages"] == "all" else c["pages"]
        fails = []
        for n in ps:
            r = pages.get(n)
            if r is None:
                fails.append(f"p{n}: not in the PDF")
                continue
            for k in c["checks"]:
                if k == "table_whole":
                    t = r["tables"]
                    v = t.get("page_numbers_in_biggest_table")
                    if not t["web"] or v is None or v < 0.9:
                        fails.append(f"p{n} table_whole: one table holds {v if v is not None else 0:.0%} of the page's numbers")
                elif k == "table_continues":
                    if n == ps[0]:
                        continue
                    prev = pages.get(n - 1)
                    t, tp = r["tables"], prev["tables"] if prev else {}
                    same_sec = (r["present"].get("html") == (prev or {}).get("present", {}).get("html"))
                    joined = t.get("anchor_in_table") or t.get("continues") or (t["web"] and tp.get("web") and t["headers"][:1] == tp["headers"][-1:])
                    rep = all(t.get("header_repeated") or [False]) if t.get("continues") else True
                    if not (same_sec and joined and rep):
                        fails.append(f"p{n} table_continues: " + ("other web page than p%d" % (n - 1) if not same_sec else
                                                                  "a new table, not the one from p%d" % (n - 1) if not joined else
                                                                  "same table, but its header row is not repeated for this page"))
                elif k in r and not r[k]["pass"]:
                    fails.append(f"p{n} {k}: {r[k].get('why') or 'fail'}"[:200])
        out.append({"id": c["id"], "complaint": c["complaint"], "pages": c["pages"], "checks": c["checks"],
                    "pass": not fails, "fails": fails[:12], "n_fails": len(fails)})
    return out


def write_summary(d: Path, out: dict, run: dict) -> None:
    s, sc = out["summary"], out["site_checks"]
    L = [f"# {out['pdf']}", "",
         f"Built on {run['api']} (report {run.get('rid')}), status {run.get('status')}, build {run.get('build_s')} s. "
         f"JavaScript-off checks read the {out['site']} site. Reference for charts/tables/titles: "
         f"`{Path(out['reference']).name if out['reference'] else 'none'}` (a model's reading, not ground truth).", "",
         "| Check (per PDF page) | Pass | Fail | n/a |", "|---|---|---|---|"]
    for k, v in s.items():
        if k.endswith("_detail"):
            continue
        L.append(f"| {k} | {v['pass']} | {v['fail']} | {v['na']} |")
    L += ["", f"Chart / diagram areas from: `{out['areas'] or 'none (charts from the reference, area not checked)'}`.", "",
          "| Placed as in the PDF | Reference | Whole | Split | Inside a bigger picture | Partial | Missing | Numbers/words readable | No duplicate words | Passing | (info) as SVG / as picture |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for k in ("charts", "diagrams"):
        v = s[f"{k}_detail"]
        L.append(f"| {k} | {v['ref']} (area known {v['area_known']}) | {v['whole']} | {v['split']} | {v['inside_bigger_picture']} | {v['partial']} | "
                 f"{v['missing']} | {v['readable']} | {v['no_duplicates']} | {v['pass']} | {v['as_svg']} / {v['as_picture']} |")
    L += ["", "| Site check (JavaScript off) | Result | Pass |", "|---|---|---|"]
    fmt = {"pages_in_order": lambda v: f"{v['found']}/{v['of']} pages over {v['html_pages']} web pages",
           "numbers_anywhere": lambda v: f"{v['found']}/{v['of']} numbers ({v['pct']})",
           "one_h1": lambda v: f"{len(v['bad'])} page(s) without exactly one h1",
           "titles_as_headings": lambda v: f"{v['found']}/{v['of']} page titles",
           "jsonld": lambda v: f"{v['blocks']} blocks, {len(v['bad'])} invalid, {v['pages_without']} page(s) without",
           "datasets": lambda v: f"{v['count']} Dataset(s), {v['resolve']} resolve",
           "canonical": lambda v: f"{len(v['bad'])} page(s) wrong",
           "image_alt": lambda v: f"{v['filled']}/{v['of']} images"}
    for k, f in fmt.items():
        v = sc[k]
        L.append(f"| {k} | {f(v)} | {'PASS' if v['pass'] else 'FAIL'} |")
    if out["cases"]:
        L += ["", "| Test case | Pages | Result |", "|---|---|---|"]
        for c in out["cases"]:
            L.append(f"| {c['id']}: {c['complaint']} | {c['pages']} | {'PASS' if c['pass'] else 'FAIL (' + str(c['n_fails']) + ')'} |")
    L += ["", "Gallery: gallery.html (PDF page left, web region right, the page's checks under it)."]
    (d / "summary.md").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    main()

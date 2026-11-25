"""The last check on a page's web content: the built HTML against the PDF page's own text layer.

Whatever the layout did (an AI arrangement, the built-in layout, the flowing text), the words and
numbers of the PDF page must reach its web content as HTML text exactly once, in a sensible
place, with nothing added. This module compares the two and repairs what can be repaired
without guessing:

- a word or number printed on the page that is in neither the visible text nor a picture's alt
  is put back right after the nearest preceding word of its PDF text block that is shown (or
  before the next one; a block shown nowhere goes in after the block before it), never at the
  end of the page;
- a passage shown twice as visible text (once as a caption, once as a paragraph) where the PDF
  prints it once keeps one copy;
- visible words that the PDF page doesn't print are reported (they come from somewhere else);
- a number and the label it is printed with (same PDF line, or the nearest line of the same
  block) that end up in different web blocks, with other content between them, are reported.

Ground truth is the PDF's text layer read with pymupdf: no OCR, no network. Page furniture is
what the renderer already knows as furniture: the running header/footer band
(pages.running_bands) — no word lists. Words drawn inside a picture that the web page shows as
a cut-out count as shown when they are its alt text or its words beside it; when a picture's
words are their only copy they are put back as visible text under it. A number is never typed in
here: an unverified number is never typed into the page (ai_layout.textcrop), so a number left out
is reported (and a number inside a cut-out is shown by it, reported as held as printed); an AI
arrangement that loses one gives way to the built-in layout when that one keeps it.

Everything here works on the HTML this backend writes (a flat, well-formed tag stream), not on
arbitrary web pages.
"""

from __future__ import annotations

import html as html_mod
import re
import unicodedata
from dataclasses import dataclass, field

# Text under this size is not meant to be read (hidden labels, printer marks) — the same floor the
# page checks use.
MIN_PT = 1.5
# A passage must be at least this many words before two copies of it count as a duplicate: one
# or two words ("FY27", "Net Revenue") legitimately recur as a table's or a chart's labels.
DUP_MIN_TOKENS = 3

_SEG = re.compile(r"<!--.*?-->|<[^>]*>|[^<]+", re.S)
_TAG = re.compile(r"<\s*(/)?\s*([a-zA-Z][a-zA-Z0-9]*)([^>]*?)(/)?\s*>", re.S)
_ATTR = re.compile(r'([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*("([^"]*)"|\'([^\']*)\')')
_TOK = re.compile(r"\d+(?:[.,]\d+)*|[^\W\d_]+")
_ENTITY = re.compile(r"&#?\w+;")
VOID = {"img", "br", "hr", "meta", "link", "input", "source", "wbr", "col", "area", "base", "embed", "track"}
INLINE = {"a", "span", "data", "strong", "em", "b", "i", "u", "sup", "sub", "small", "abbr", "mark", "time", "q", "s", "bdi"}
BLOCK = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "figcaption", "dt", "dd", "td", "th", "blockquote", "div",
         "figure", "section", "article", "aside", "header", "footer", "ul", "ol", "dl", "table", "tr", "caption"}
# block elements whose whole text can be dropped as a second copy (never a table cell: a table's
# labels repeat by design)
DROPPABLE = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "figcaption", "dt", "dd", "blockquote"}
HIDDEN_CLASSES = {"sr-only", "visually-hidden"}


def norm_token(raw: str) -> str:
    t = unicodedata.normalize("NFKC", raw).lower().replace("­", "")
    return re.sub(r"(?<=\d),(?=\d)", "", t)


def tokens(text: str) -> list[tuple[str, int, int]]:
    """(normalised token, start, end) for each run of letters or digits ('3,016' is one token,
    '3016cr' is two), so the PDF side and the web side tokenise alike."""
    return [(norm_token(m.group()), m.start(), m.end()) for m in _TOK.finditer(text)]


# ------------------------------------------------------------------ the PDF side


@dataclass
class PdfTok:
    tok: str
    raw: str
    word: int          # index of the PDF word it is part of
    line: int
    block: int
    bbox: tuple
    digit: bool
    alone: bool = True     # a number of its own, not the digits inside "FY27" / "Q2"


@dataclass
class PdfPage:
    toks: list[PdfTok] = field(default_factory=list)
    words: list[str] = field(default_factory=list)
    lines: list[list[int]] = field(default_factory=list)     # token indices per line, reading order
    line_block: list[int] = field(default_factory=list)


def pdf_page(page, band: tuple[float, float] | None = None) -> PdfPage:
    """The page's visible words in reading order (pymupdf's blocks and lines), without the running
    header/footer band. Each word keeps its block and line, which is what 'its neighbours' means."""
    import pymupdf
    out = PdfPage()
    top, bottom = band or (float("-inf"), float("inf"))
    d = page.get_text("dict", flags=pymupdf.TEXT_MEDIABOX_CLIP)
    for bi, b in enumerate(d.get("blocks", [])):
        if b.get("type") != 0:
            continue
        for ln in b.get("lines", []):
            spans = [s for s in ln.get("spans", []) if s.get("size", 0) >= MIN_PT and s.get("alpha", 255) > 0
                     and s.get("text", "").strip()]
            if not spans:
                continue
            y0, y1 = min(s["bbox"][1] for s in spans), max(s["bbox"][3] for s in spans)
            cy = (y0 + y1) / 2
            if cy < top or cy > bottom:
                continue
            idx = []
            li = len(out.lines)
            for s in spans:
                x0, sy0, x1, sy1 = s["bbox"]
                text = s["text"]
                n = max(1, len(text))
                for wm in re.finditer(r"\S+", text):
                    wi = len(out.words)
                    out.words.append(wm.group())
                    # a word's box: its share of the span (good enough to say which picture it sits in)
                    wx0 = x0 + (x1 - x0) * wm.start() / n
                    wx1 = x0 + (x1 - x0) * wm.end() / n
                    for t, _a, _b in tokens(wm.group()):
                        idx.append(len(out.toks))
                        out.toks.append(PdfTok(t, wm.group()[_a:_b], wi, li, bi, (wx0, sy0, wx1, sy1), t[0].isdigit(),
                                               not (_a and wm.group()[_a - 1].isalpha())))
            if idx:
                out.lines.append(idx)
                out.line_block.append(bi)
    return out


# ------------------------------------------------------------------ the web side


@dataclass
class WebTok:
    tok: str
    seg: int           # index of the text segment (or of the <img> tag, for alt text)
    start: int
    end: int
    visible: bool
    unit: int          # the web block it is in (see _unit)
    path: tuple        # indices of its open ancestors' start tags


class Web:
    """The HTML as a list of segments (tags and text) with each text token's place and web block."""

    def __init__(self, html: str):
        self.segs: list[str] = [m.group() for m in _SEG.finditer(html)]
        self.toks: list[WebTok] = []
        self.close_of: dict[int, int] = {}      # start-tag segment -> its end-tag segment
        self.tag_of: dict[int, tuple[str, dict]] = {}
        self.parent: dict[int, int | None] = {}
        stack: list[int] = []
        hidden_depth: list[int] = []
        for i, s in enumerate(self.segs):
            if s.startswith("<!--"):
                continue
            if s.startswith("<"):
                m = _TAG.match(s)
                if not m:
                    continue
                closing, name, attrs, selfclose = m.group(1), m.group(2).lower(), m.group(3), m.group(4)
                if closing:
                    # close the innermost open element of that name (our HTML is well formed)
                    for k in range(len(stack) - 1, -1, -1):
                        if self.tag_of[stack[k]][0] == name:
                            for j in stack[k:]:
                                self.close_of.setdefault(j, i)
                            if hidden_depth and hidden_depth[-1] >= k:
                                while hidden_depth and hidden_depth[-1] >= k:
                                    hidden_depth.pop()
                            del stack[k:]
                            break
                    continue
                a = {k.lower(): (v1 if v1 is not None else v2) for k, _q, v1, v2 in _ATTR.findall(attrs)}
                self.tag_of[i] = (name, a)
                self.parent[i] = stack[-1] if stack else None
                # (site chrome the template marks data-nocheck — its navigation — isn't page content)
                hide = (name in ("script", "style", "template", "noscript") or "hidden" in attrs.split()
                        or a.get("aria-hidden") == "true" or "data-nocheck" in a
                        or bool(HIDDEN_CLASSES & set((a.get("class") or "").split())))
                if name == "img" and a.get("alt"):
                    alt = html_mod.unescape(a["alt"])
                    for t, st, en in tokens(alt):
                        self.toks.append(WebTok(t, i, st, en, False, self._unit(stack), tuple(stack)))
                if name in VOID or selfclose:
                    self.close_of[i] = i
                    continue
                if hide:
                    hidden_depth.append(len(stack))
                stack.append(i)
                continue
            if any(self.tag_of[j][0] in ("script", "style") for j in stack):
                continue
            blanked = _ENTITY.sub(lambda m: " " * len(m.group()), s)
            vis = not hidden_depth
            unit = self._unit(stack)
            for t, st, en in tokens(blanked):
                self.toks.append(WebTok(t, i, st, en, vis, unit, tuple(stack)))

    def _unit(self, stack: list[int]) -> int:
        """The web block a token is in: its innermost list item, table row, figure or card-like
        box (a div whose class names a card, stat, tile or item), else its innermost block element."""
        for j in reversed(stack):
            name, a = self.tag_of[j]
            cls = a.get("class") or ""
            if name in ("li", "tr", "figure", "dt", "dd") or (name == "div" and re.search(r"card|stat|tile|item|cell", cls)):
                return j
        for j in reversed(stack):
            if self.tag_of[j][0] in BLOCK:
                return j
        return -1

    def block_of(self, seg: int, path: tuple) -> int | None:
        """The innermost block element holding a segment (a list item: its whole list; a cell: its table),
        i.e. where a new paragraph can go after it."""
        for j in reversed(path):
            name = self.tag_of[j][0]
            if name in ("li", "dt", "dd"):
                continue
            if name in ("td", "th", "tr", "thead", "tbody", "caption", "ul", "ol", "dl"):
                # go out to the table or list itself
                k = j
                while k is not None and self.tag_of[k][0] not in ("table", "ul", "ol", "dl"):
                    k = self.parent.get(k)
                if k is not None:
                    return k
                continue
            if name in BLOCK and name != "span":
                return j
        return None

    def text_of(self, start_seg: int) -> list[int]:
        """Indices of the visible tokens inside an element."""
        end = self.close_of.get(start_seg, start_seg)
        return [k for k, t in enumerate(self.toks) if t.visible and start_seg < t.seg < end]

    def html(self) -> str:
        return "".join(self.segs)


# ------------------------------------------------------------------ matching the two


@dataclass
class Report:
    missing: list[str] = field(default_factory=list)       # words put back (or that couldn't be)
    restored: int = 0
    held: list[str] = field(default_factory=list)          # numbers held as printed (not typed)
    duplicates: list[str] = field(default_factory=list)    # passages a second copy was removed of
    invented: list[str] = field(default_factory=list)
    separated: list[str] = field(default_factory=list)     # "number | label" pairs not in one web block
    fell_back: bool = False

    def ok(self) -> bool:
        """Nothing left out and no number apart from its label."""
        return not [m for m in self.missing if not m.startswith("+")] and not self.separated

    def as_dict(self) -> dict:
        d = {k: v for k, v in {"restored": self.missing and [m.lstrip("+") for m in self.missing if m.startswith("+")],
                               "missing": [m for m in self.missing if not m.startswith("+")],
                               "held_as_printed": self.held, "duplicates_removed": self.duplicates,
                               "invented": self.invented, "separated": self.separated}.items() if v}
        if self.fell_back:
            d["fell_back_to_built_in_layout"] = True
        return d


def match(pdf: PdfPage, web: Web) -> list[int | None]:
    """For each PDF token, the web token that shows it (None: shown nowhere). Whole lines are
    found first (so a word is matched where its line is), then the rest word by word, each web
    token used once, nearest after the previous word of the same line."""
    by_tok: dict[str, list[int]] = {}
    for k, t in enumerate(web.toks):
        by_tok.setdefault(t.tok, []).append(k)
    used = [False] * len(web.toks)
    out: list[int | None] = [None] * len(pdf.toks)
    # 1) whole lines, longest first (a short line is likelier to recur inside a long one)
    for li in sorted(range(len(pdf.lines)), key=lambda i: -len(pdf.lines[i])):
        idx = pdf.lines[li]
        seq = [pdf.toks[i].tok for i in idx]
        for k in by_tok.get(seq[0], []):
            if all(k + j < len(web.toks) and not used[k + j] and web.toks[k + j].tok == seq[j] for j in range(len(seq))):
                for j, i in enumerate(idx):
                    out[i] = k + j
                    used[k + j] = True
                break
    # 2) a word the PDF runs together ("bpson") shown as two ("bps on"), and two PDF words shown as
    #    one ("Run Rate" / "RunRate"): the same letters, only the spacing differs
    for i, t in enumerate(pdf.toks):
        if out[i] is not None or pdf.toks[i].digit:
            continue
        for k in range(len(web.toks)):
            if used[k] or not t.tok.startswith(web.toks[k].tok):
                continue
            acc, j = web.toks[k].tok, k
            while len(acc) < len(t.tok) and j + 1 < len(web.toks) and not used[j + 1]:
                j += 1
                acc += web.toks[j].tok
            if acc == t.tok and j > k:
                out[i] = k
                for q in range(k, j + 1):
                    used[q] = True
                break
    for k, w in enumerate(web.toks):
        if used[k] or w.tok[0].isdigit():
            continue
        for i in range(len(pdf.toks)):
            if out[i] is not None or not w.tok.startswith(pdf.toks[i].tok):
                continue
            acc, j = pdf.toks[i].tok, i
            while len(acc) < len(w.tok) and j + 1 < len(pdf.toks) and out[j + 1] is None:
                j += 1
                acc += pdf.toks[j].tok
            if acc == w.tok and j > i:
                for q in range(i, j + 1):
                    out[q] = k
                used[k] = True
                break
    # 3) word by word
    _word_by_word(pdf, web, out, used, by_tok)
    web.used = used
    return out


def _word_by_word(pdf: PdfPage, web: Web, out: list, used: list, by_tok: dict) -> None:
    for idx in pdf.lines:
        prev = None
        for i in idx:
            if out[i] is not None:
                prev = out[i]
                continue
            cands = [k for k in by_tok.get(pdf.toks[i].tok, []) if not used[k]]
            if not cands:
                continue
            k = min(cands, key=lambda c: (0, c - prev) if prev is not None and c > prev else (1, abs(c - (prev or 0))))
            out[i] = k
            used[k] = True
            prev = k


def _insert_after_token(web: Web, wt: WebTok, text: str) -> None:
    """Put `text` (already escaped) right after a shown word: inside its text, or after the inline
    element holding it (never inside a <data> or a link)."""
    path = list(wt.path)
    # out of any inline element the word sits in
    outer = None
    for j in reversed(path):
        if web.tag_of[j][0] in INLINE:
            outer = j
        else:
            break
    if outer is not None:
        end = web.close_of.get(outer)
        if end is not None:
            web.segs[end] = web.segs[end] + " " + text
            return
    s = web.segs[wt.seg]
    web.segs[wt.seg] = s[:wt.end] + " " + text + s[wt.end:]


def _insert_before_token(web: Web, wt: WebTok, text: str) -> None:
    outer = None
    for j in reversed(list(wt.path)):
        if web.tag_of[j][0] in INLINE:
            outer = j
        else:
            break
    if outer is not None:
        web.segs[outer] = text + " " + web.segs[outer]
        return
    s = web.segs[wt.seg]
    web.segs[wt.seg] = s[:wt.start] + text + " " + s[wt.start:]


def _insert_block(web: Web, wt: WebTok | None, text: str, after: bool = True) -> None:
    para = f'<p class="pf-add">{text}</p>'
    if wt is None:
        web.segs.append(para)
        return
    blk = web.block_of(wt.seg, wt.path)
    if blk is None:
        if after:
            web.segs[wt.seg] = web.segs[wt.seg] + para
        else:
            web.segs[wt.seg] = para + web.segs[wt.seg]
        return
    if after:
        end = web.close_of.get(blk)
        if end is None:
            # its block closes outside this stretch of HTML: before the next block that starts, or
            # at the end of the stretch
            nxt = next((k for k in sorted(web.tag_of) if k > wt.seg and web.tag_of[k][0] in BLOCK
                        and web.parent.get(k) == web.parent.get(blk)), None)
            if nxt is None:
                web.segs.append(para)
            else:
                web.segs[nxt] = para + web.segs[nxt]
            return
        web.segs[end] = web.segs[end] + para
    else:
        web.segs[blk] = para + web.segs[blk]


def _shown_words(pdf: PdfPage, idx: list[int]) -> str:
    """The PDF's own words for these tokens: a word all of whose tokens are missing as printed
    ('₹3,016'), otherwise the missing tokens themselves."""
    out, seen = [], set()
    for i in idx:
        w = pdf.toks[i].word
        if w in seen:
            continue
        mine = [j for j in idx if pdf.toks[j].word == w]
        whole = [j for j, t in enumerate(pdf.toks) if t.word == w]
        if len(mine) == len(whole):
            out.append(pdf.words[w])
            seen.add(w)
        else:
            out.extend(pdf.toks[j].raw for j in mine)
            seen.add(w)
    return " ".join(out)


def check_and_repair(html: str, pdf: PdfPage, *, held_boxes: list[tuple] | None = None,
                     restore: bool = True, restore_numbers: bool = True,
                     elsewhere: list[str] | None = None) -> tuple[str, Report]:
    """The page's HTML, repaired, and what was found. `held_boxes`: the boxes of lines the page
    shows as printed cut-outs because they hold a number not yet verified — their numbers stay
    pictures (reported as held), never typed."""
    rep = Report()
    web = Web(html)
    m = match(pdf, web)

    # -- duplicates: a block whose whole visible text is a passage the PDF prints fewer times than
    #    the page shows it; the later standalone copy goes (a heading's copy is kept over a
    #    paragraph's).
    pdf_seq = [t.tok for t in pdf.toks]

    def count(seq: list[str], hay: list[str]) -> int:
        n, L = 0, len(seq)
        for k in range(len(hay) - L + 1):
            if hay[k:k + L] == seq:
                n += 1
        return n
    removed_any = False
    vis = [t.tok for t in web.toks if t.visible]
    starts = [i for i, (name, _a) in web.tag_of.items() if name in DROPPABLE]
    cand: dict[tuple, list[int]] = {}
    for i in starts:
        inner = web.text_of(i)
        if len(inner) < DUP_MIN_TOKENS:
            continue
        # only an element that is just this text (no nested block holding other text)
        seq = tuple(web.toks[k].tok for k in inner)
        cand.setdefault(seq, []).append(i)
    drop: set[int] = set()
    for seq, els in cand.items():
        in_pdf = count(list(seq), pdf_seq)
        shown = count(list(seq), vis)
        if in_pdf < 1 or shown <= in_pdf:
            continue
        # leaves only (an element inside another candidate with the same text is the same copy)
        els = [e for e in els if not any(o != e and web.parent.get(e) == o for o in els)]
        extra = shown - in_pdf
        order = sorted(els, key=lambda e: (web.tag_of[e][0].startswith("h"), -e))
        for e in order:
            if extra <= 0 or len(els) - len([x for x in els if x in drop]) <= 1:
                break
            drop.add(e)
            extra -= 1
            rep.duplicates.append(" ".join(seq)[:80])
    if drop:
        for e in drop:
            end = web.close_of.get(e, e)
            for k in range(e, end + 1):
                web.segs[k] = ""
        removed_any = True
    if removed_any:
        web = Web(web.html())
        m = match(pdf, web)

    # -- missing words: back where their neighbours are
    held_boxes = held_boxes or []

    def held(i: int) -> bool:
        x0, y0, x1, y1 = pdf.toks[i].bbox
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        return pdf.toks[i].digit and any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in held_boxes)

    missing = [i for i, k in enumerate(m) if k is None]
    held_words = {pdf.toks[i].word for i in missing if held(i)}
    if held_words:
        rep.held = [pdf.words[w] for w in sorted(held_words)][:40]
    missing = [i for i in missing if pdf.toks[i].word not in held_words]
    edits: list[tuple[int, str, list[int]]] = []    # (anchor pdf token or -1, mode, tokens)
    # group runs of consecutive missing tokens of one block
    runs: list[list[int]] = []
    for i in missing:
        if runs and runs[-1][-1] == i - 1 and pdf.toks[i].block == pdf.toks[i - 1].block:
            runs[-1].append(i)
        else:
            runs.append([i])
    for run in runs:
        b = pdf.toks[run[0]].block
        before = next((j for j in range(run[0] - 1, -1, -1) if m[j] is not None and pdf.toks[j].block == b), None)
        after = next((j for j in range(run[-1] + 1, len(pdf.toks)) if m[j] is not None and pdf.toks[j].block == b), None)
        if not restore or (not restore_numbers and any(pdf.toks[i].digit for i in run)):
            rep.missing.append(_shown_words(pdf, run))
            continue
        # (its whole line already shown elsewhere on the same site page — the page's title above its
        # first anchor — is shown: putting it back would show it twice)
        line = [pdf.toks[i].tok for i in pdf.lines[pdf.toks[run[0]].line]] if pdf.lines else []
        if elsewhere and line and count(line, elsewhere):
            continue
        if before is not None:
            edits.append((before, "after", run))
        elif after is not None:
            edits.append((after, "before", run))
        else:
            prev_any = next((j for j in range(run[0] - 1, -1, -1) if m[j] is not None), None)
            next_any = next((j for j in range(run[-1] + 1, len(pdf.toks)) if m[j] is not None), None)
            edits.append((prev_any if prev_any is not None else (next_any if next_any is not None else -1),
                          "block-after" if prev_any is not None else "block-before", run))
    # apply from the end of the HTML backwards so earlier positions stay valid; edits anchored on the
    # same word keep the PDF's order
    def pos(e):
        a = e[0]
        if a < 0:
            return (10 ** 9, 0, e[2][0])
        wt = web.toks[m[a]]
        return (wt.seg, wt.end if e[1] in ("after", "block-after") else wt.start, e[2][0])
    for a, mode, run in sorted(edits, key=pos, reverse=True):
        text = html_mod.escape(_shown_words(pdf, run), quote=False)
        wt = web.toks[m[a]] if a >= 0 else None
        if wt is not None and not wt.visible and mode in ("after", "before"):
            mode = "block-after"          # next to a picture's alt text: as a caption under it
        if mode == "after":
            _insert_after_token(web, wt, f'<span class="pf-add">{text}</span>')
        elif mode == "before":
            _insert_before_token(web, wt, f'<span class="pf-add">{text}</span>')
        else:
            _insert_block(web, wt, text, after=(mode == "block-after"))
        rep.missing.append("+" + _shown_words(pdf, run))
        rep.restored += len(run)
    rep.missing.sort(key=lambda s: not s.startswith("+"))
    html_out = web.html()
    if edits:
        web = Web(html_out)
        m = match(pdf, web)

    # -- invented visible words: shown more often than the page prints them
    from collections import Counter
    have = Counter(t.tok for t in pdf.toks)
    used = getattr(web, "used", [False] * len(web.toks))
    rep.invented = sorted({t.tok for k, t in enumerate(web.toks) if t.visible and not used[k] and t.tok not in have})[:40]

    # -- a number and its label in one web block
    for li, idx in enumerate(pdf.lines):
        nums = [i for i in idx if pdf.toks[i].digit and pdf.toks[i].alone and m[i] is not None]
        if not nums:
            continue
        # a label leads its value in the reading direction ("EBITDA 450"); words after the number
        # are its unit ("3016 cr", "▲35.9% YoY"), and then the label is the nearest line
        first_num = min(nums)
        word = lambda i: not pdf.toks[i].digit and len(pdf.toks[i].tok) > 1 and m[i] is not None  # noqa: E731
        labels = [i for i in idx if i < first_num and word(i)]
        if not labels:
            # a value line: the nearest line of the same block (above, else below)
            b = pdf.line_block[li]
            near = [lj for lj in (li - 1, li + 1) if 0 <= lj < len(pdf.lines) and pdf.line_block[lj] == b]
            for lj in near:
                labels = [i for i in pdf.lines[lj] if word(i)]
                if labels:
                    break
        if not labels:
            labels = [i for i in idx if word(i)]
        if not labels:
            continue
        for n in nums:
            if not _together(web, m, pdf, n, labels):
                rep.separated.append(f"{pdf.toks[n].raw} | {' '.join(pdf.toks[i].raw for i in labels)}"[:80])
                break
    return html_out, rep


def _together(web: Web, m: list, pdf: PdfPage, n: int, labels: list[int]) -> bool:
    """A number is with its label when they share a web block, or when nothing but words of the same
    PDF block stands between them in the web page's reading order."""
    a = web.toks[m[n]]
    if any(web.toks[m[i]].unit == a.unit for i in labels):
        return True
    if not a.visible or not any(web.toks[m[i]].visible for i in labels):
        return True          # a picture's words: shown with the picture
    owner = {k: pdf.toks[i].block for i, k in enumerate(m) if k is not None}
    b = pdf.toks[n].block
    for i in labels:
        lo, hi = sorted((m[n], m[i]))
        between = [k for k in range(lo + 1, hi) if web.toks[k].visible]
        if all(owner.get(k) == b for k in between):
            return True
    return False


# ------------------------------------------------------------------ the two hooks


def _held_boxes(html: str, elements) -> list[tuple]:
    """Boxes of what this page shows as printed cut-outs: its pictures and the lines kept as printed
    (ai_layout.textcrop). A number inside one is shown by the picture until it is verified."""
    return [tuple(e.bbox) for e in elements if f"-x{e.id}.webp" in html]


def _cost(rep: Report) -> tuple[int, int]:
    """How far a page was from faithful: numbers parted from their labels, then words that had to be
    put back (or couldn't be)."""
    return len(rep.separated), rep.restored + len([m for m in rep.missing if not m.startswith("+")])


def finish_rebuilt_page(html: str, page, band, elements, fallback=None) -> tuple[str, dict, bool | None]:
    """A rebuilt ("rearranged") page, checked and repaired: (HTML, what was found, None — or, when
    the page was an AI arrangement that still lost words or parted a number from its label and
    `fallback()` built it again with the built-in layout, whether that layout has the page's title
    heading). The built-in layout is used when it is no further from faithful than the AI's."""
    try:
        return _finish_rebuilt(html, page, band, elements, fallback)
    except Exception:  # noqa: BLE001 - the check never stops a page from being published as built
        import logging
        logging.getLogger(__name__).exception("page check against the PDF failed")
        return html, {}, None


def _finish_rebuilt(html: str, page, band, elements, fallback) -> tuple[str, dict, bool | None]:
    pdf = pdf_page(page, band)
    if not pdf.toks:
        return html, {}, None
    out, rep = check_and_repair(html, pdf, held_boxes=_held_boxes(html, elements), restore_numbers=False)
    fell = None
    if fallback is not None and _cost(rep) != (0, 0):
        alt = fallback()
        if alt is not None:
            html2, els2, titled2 = alt
            out2, rep2 = check_and_repair(html2, pdf, held_boxes=_held_boxes(html2, els2), restore_numbers=False)
            if _cost(rep2) <= _cost(rep):
                out, rep, fell = out2, rep2, titled2
                rep.fell_back = True
    return out, rep.as_dict(), fell


_ANCHOR = re.compile(r'<span class="pa" id="p(\d+)"></span>')
_REGION_END = re.compile(r'<nav\b|<p class="doc-note')
_SITE_TITLE = re.compile(r'<h[12] class="web-sec-title')


def _joined(pages: list[PdfPage]) -> PdfPage:
    """Several PDF pages read one after another (a text page's region that runs on over the next
    page, which has no anchor of its own)."""
    out = PdfPage()
    for p in pages:
        t0, w0, l0 = len(out.toks), len(out.words), len(out.lines)
        b0 = (max(out.line_block) + 1) if out.line_block else 0
        out.words += p.words
        out.toks += [PdfTok(t.tok, t.raw, t.word + w0, t.line + l0, t.block + b0, t.bbox, t.digit, t.alone) for t in p.toks]
        out.lines += [[i + t0 for i in ln] for ln in p.lines]
        out.line_block += [b + b0 for b in p.line_block]
    return out


def finish_site_page(html: str, doc, bands: dict, skip: set[int], notes: dict[int, dict]) -> str:
    """A site page holding flowing (text) pages: each page's region — from its anchor to the next —
    checked against that PDF page (and the pages after it that have no anchor, whose text runs on
    there); words left out are put back as text where they belong (numbers are reported only: on a
    text page a number is shown through its verified figure), second copies removed. Regions of
    pages shown as pictures or rebuilt as web sections (`skip`, checked when built) are left alone."""
    marks = list(_ANCHOR.finditer(html))
    if not marks:
        return html
    end_m = _REGION_END.search(html, marks[-1].end())
    stop = end_m.start() if end_m else len(html)
    anchored = {int(mk.group(1)) for mk in _ANCHOR.finditer(html)}
    pieces, last = [], 0
    # the site page's own title, above its first anchor, belongs to that first page
    head = _SITE_TITLE.search(html, 0, marks[0].start())
    for k, mk in enumerate(marks):
        n = int(mk.group(1))
        r0 = head.start() if (k == 0 and head) else mk.end()
        r1 = marks[k + 1].start() if k + 1 < len(marks) else stop
        if n in skip or n > doc.page_count or r1 <= r0:
            continue
        region = html[r0:r1]
        # (an empty region — two anchors in a row for one section — is the next region's page too)
        if not re.search(r"[^\W_]", re.sub(r"<[^>]*>", "", region)):
            continue
        nxt = int(marks[k + 1].group(1)) if k + 1 < len(marks) else doc.page_count + 1
        run_on = [p for p in range(n + 1, min(nxt, doc.page_count + 1)) if p not in anchored and p not in skip]
        pdf = _joined([pdf_page(doc[p - 1], bands.get(p)) for p in [n, *run_on]])
        if not pdf.toks:
            continue
        body0 = head.start() if head else marks[0].start()
        outside = [t.tok for t in Web(html[body0:max(body0, r0)] + html[r1:stop]).toks if t.visible]
        new, rep = check_and_repair(region, pdf, restore_numbers=False, elsewhere=outside)
        d = rep.as_dict()
        if d:
            notes.setdefault(n, {}).update(d)
        pieces.append(html[last:r0])
        pieces.append(new)
        last = r1
    pieces.append(html[last:])
    return "".join(pieces)


class SiteChecker:
    """finish_site_page for every site page of one report, the PDF opened once."""

    def __init__(self, pdf_bytes: bytes, skip: set[int], notes: dict[int, dict]):
        self.pdf_bytes, self.skip, self.notes = pdf_bytes, skip, notes
        self.doc = None
        self.bands: dict = {}

    def __call__(self, html: str) -> str:
        try:
            if self.doc is None:
                import pymupdf

                from app.render import pages as pages_mod
                self.doc = pymupdf.open(stream=self.pdf_bytes, filetype="pdf")
                self.bands = pages_mod.running_bands(self.doc, range(1, self.doc.page_count + 1))
            return finish_site_page(html, self.doc, self.bands, self.skip, self.notes)
        except Exception:  # noqa: BLE001 - the check never stops a page from being published as built
            import logging
            logging.getLogger(__name__).exception("page check against the PDF failed")
            return html

    def close(self) -> None:
        if self.doc is not None:
            self.doc.close()
            self.doc = None

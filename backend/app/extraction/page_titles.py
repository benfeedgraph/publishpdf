"""A page's own title, read from the page itself.

A slide or report page usually opens with its title: the top line set in the page's largest
type, clearly bigger than the report's body text. That title is where the page's section starts,
even when the line doesn't pass the general heading rules (a full-sentence slide title, one
ending in a full stop). A page with no line like that at its top and no heading at all (a divider
slide whose name sits halfway down a side panel) is titled by its most prominent line anywhere
on the page; a page with none still gets a section of its own (schema_builder).

A title bar often carries a second, smaller phrase beside the title (a slide's tagline: "India
Remains Resilient" to the right of "Global Growth moderating ..."): that is the section's
subheading, never its name (`taglines`).

Everything here is decided from the PDF's own type sizes and positions, relative to the same
document: no word lists, no page numbers. Used by section building (schema_builder) and by the
page-coverage check (validation), so both agree on which pages have a title of their own.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

import statistics

from app.extraction.layout import ChartEl, TextEl, _overprints, _reads_as_text, group_lines, not_a_title, split_segments, \
    unfinished

TITLE_SIZE = 1.25        # a title's type is at least this many times the body text (as for headings)
TOP_SHARE = 0.4          # ...and it starts in the top part of the page
MAX_LINES = 3            # a title is a line or a few, not a block of text
MAX_WORDS = 30
RUNNING_PAGES = 3        # the same "title" on this many pages is a running title, not a page's own
_NUMBER = re.compile(r"[\d.,:%+\-–—()/\s]+", re.UNICODE)   # a token that is only a number


def is_wordy(text: str, boxes: list | None = None) -> bool:
    """Words, not a figure set large ("₹627bn", "15,2") or a phrase cut off mid-sentence. Letters
    are weighed against digits only: brackets and other marks (common in titles set in Japanese
    or Chinese) don't count either way. Given its words (`boxes`), text nobody can see is no
    title either (layout.not_a_title)."""
    chars = [c for c in text if c.isalnum()]
    if not chars:
        return False
    letters = sum(c.isalpha() for c in chars)
    tokens = text.split()
    words = sum(1 for w in tokens if sum(c.isalpha() for c in w) >= 2)
    # a bare number with a word ("3 Million+") is a callout, as the page reader's heading rule has
    # it (a title in a script without spaces is one long token, digits and all: still a title)
    if len(tokens) <= 2 and words < 2 and any(_NUMBER.fullmatch(t) or _figure(t) for t in tokens):
        return False
    # nor a line the page reader never takes for a heading: one that stops mid-phrase ("Hygiene
    # and", "… reduced the risk of"), starts in lower case, or is a list item ("• Gentle …")
    return letters >= 0.7 * len(chars) and words >= 1 and not text.rstrip().endswith((",", ":", ";")) \
        and not not_a_title(text, boxes)


def _figure(token: str) -> bool:
    """A token that is a figure whatever marks it carries: digits and no letters ("₹9.34", "~9",
    "6+", "~99%")."""
    return any(c.isdigit() for c in token) and not any(c.isalpha() for c in token)


def key(text: str) -> str:
    """How two titles are compared: case, punctuation and spacing aside."""
    t = unicodedata.normalize("NFKC", text or "").lower()
    return " ".join(re.sub(r"[^\w&%]+", " ", t).split())


def title_element(els: list, body: float, page_height: float, top_share: float = TOP_SHARE,
                  running: set | frozenset = frozenset()) -> TextEl | None:
    """The page's title among its elements: of the wordy text elements in the top part of the
    page (`top_share` of it; 1 for anywhere) whose type is clearly bigger than the body text,
    the one in the largest type (the top-most, of several that size). None when the page has
    no such line. Lines in `running` (see `running_lines`) are the report's running title, no
    page's own: the page's title is its most prominent other line."""
    cands = [e for e in _candidates(els, body, page_height, top_share) if _placed(e.words) not in running]
    if not cands:
        return None
    big = max(e.size for e in cands)
    # the page's top row of title-sized type (a slide's title bar) holds its title even when a
    # panel's name lower down is set a little larger ("ESG KEY FOCUS AREAS" at 23 pt over column
    # heads "Environment", "Social", "Governance" at 24 pt); only a line set clearly larger (by
    # the step that makes a title, TITLE_SIZE) names the page instead — as for a title printed on
    # a picture (title_on_picture). One line alone is its own top row.
    first = min(e.bbox[1] for e in cands)
    row = [e for e in cands if e.bbox[1] <= first + statistics.median(w.h for w in e.words)]
    top = max(e.size for e in row)
    if big < TITLE_SIZE * top:
        big = top
        cands = row
    return on_top(min((e for e in cands if e.size >= big - 0.5), key=lambda e: (e.bbox[1], e.bbox[0])), els)


def printed_over(a: TextEl, b: TextEl) -> bool:
    """Two text elements printed over each other: a word of one over a word of the other
    (`layout._overprints`), each set on its own baseline (`layout.group_lines` keeps them apart)."""
    return any(_overprints(x, y) for x in a.words for y in b.words)


def on_top(title: TextEl, els: list) -> TextEl:
    """Of a title line and a heading printed over it (two phrases set over each other in a
    title bar, in different type), the one drawn last: it is on top, the one the reader sees
    where they overlap, so it is the page's title and the other its subheading (`taglines`).
    Unchanged when no heading is printed over it, or when the page's drawing order isn't known
    (OCR words)."""
    over = [e for e in els if isinstance(e, TextEl) and e is not title and e.kind == "heading" and e.lines
            and len(e.lines) <= MAX_LINES and len(e.words) <= MAX_WORDS and not any(w.turned for w in e.words)
            and is_wordy(" ".join(w.text for w in e.words), e.words) and printed_over(e, title)]
    if not over:
        return title
    return max([title] + over, key=lambda e: max(w.seq for w in e.words))     # the title on a tie


def _candidates(els: list, body: float, page_height: float, top_share: float = TOP_SHARE) -> list[TextEl]:
    """The text elements that could be the page's title (see `title_element`). Not a line set in
    the type the page's own running text is set in — its paragraphs of more than one line — on a
    page with more of it than a title holds (the first line of a page of notes in a statement
    whose tables are set much smaller): that is the page's text, not its title."""
    if not body:
        return []
    sizes = [w.size for e in els if isinstance(e, TextEl) and e.kind == "paragraph" and len(e.lines) > 1
             for w in e.words if w.size]
    page_text = statistics.median(sizes) if len(sizes) > MAX_WORDS else None
    return [e for e in els if isinstance(e, TextEl) and e.lines and not any(w.turned for w in e.words)
            and not (page_text is not None and abs(e.size - page_text) <= 0.5)
            and e.size >= body * TITLE_SIZE and e.bbox[1] < top_share * page_height
            and len(e.lines) <= MAX_LINES and len(e.words) <= MAX_WORDS
            and is_wordy(" ".join(w.text for w in e.words), e.words)
            # set over several lines, it must not read as running text (a pull quote in large
            # type), by the same rule the page reader uses for headings; one line may be a sentence
            and not (len(e.lines) > 1 and _reads_as_text(e))]


def _picture_lines(els: list) -> list[list]:
    """The lines of words lying on the page's pictures, each one run of words: a line on a
    picture is split at column-sized gaps (as the page reader splits text into columns), so
    captions side by side never read as one title. A picture's name (the line over all its
    values, `ChartEl.title`) is one of its lines too, and so are the marks read as its values
    (a dash in "FMCG Cigarettes – Q2 FY27"): a line of values alone is no title (`is_wordy`)."""
    return [seg.words for e in els if isinstance(e, ChartEl)
            for ln in group_lines(list(e.axis) + list(e.title) + list(e.labels))
            for seg in split_segments(ln, max(14.0, 2.2 * statistics.median(w.h for w in ln)))]


def _stacked(first: list, lines: list) -> list:
    """`first` and the lines set right under it in the same type and column: a title the
    picture wraps over two or three lines ("Paperboards, Paper &" / "Packaging"). Words in
    reading order."""
    out, last = [first], first
    size = max(w.size for w in first)
    for ln in sorted(lines, key=lambda ln: min(w.bbox[1] for w in ln)):
        if len(out) >= MAX_LINES or ln is last or any(ln is o for o in out):
            continue
        top, bottom = min(w.bbox[1] for w in ln), max(w.bbox[3] for w in last)
        h = statistics.median(w.h for w in last)
        same_col = min(w.bbox[0] for w in ln) < max(w.bbox[2] for w in last) and \
            max(w.bbox[2] for w in ln) > min(w.bbox[0] for w in last)
        # the next line of the same title: same type size, under it with no more than a
        # line's gap (more is a separate line: a caption, a figure under a divider's name).
        # Large type set with tight leading has boxes that overlap the line under them a little
        # (a quarter of a line at most, as `title_lead` allows): still the next line
        # ("Shaping" / "the future" on a cover)
        if same_col and abs(max(w.size for w in ln) - size) <= 0.5 and -0.25 * h <= top - bottom <= h:
            out.append(ln)
            last = ln
    return [w for ln in out for w in sorted(ln, key=lambda w: w.bbox[0])]


def title_on_picture(els: list, body: float, page_height: float, top_share: float = TOP_SHARE,
                     slot: tuple | None = None, running: set | frozenset = frozenset()) -> list | None:
    """A title printed over one of the page's pictures (a banner, a slide drawn as one image):
    of the lines of words lying on its pictures, the same test as `title_element`. Its words,
    left to right (a title wrapped over lines: line by line); they stay part of the picture as
    well, and open the page's section. A line set where the report's slides carry their title
    (`slot`, see `title_slot`) is the title even when a banner lower down is set larger."""
    cands = [t for t in _picture_candidates(els, body, page_height, top_share) if _placed(t) not in running]
    if not cands:
        return None
    in_slot = [t for t in cands if slot and _slot_of(t) == slot]
    if in_slot:
        return in_slot[0]
    size = lambda t: max(w.size for w in t)          # noqa: E731
    top = lambda t: min(w.bbox[1] for w in t)        # noqa: E731
    # the page's top row of title-sized type (a slide's title bar): its title is set there even
    # when a heading lower down, a panel's name, is set a little larger. A line set clearly larger
    # than that row (by the step that makes a title, TITLE_SIZE) anywhere on the page names the
    # page instead: an infographic's name in large type lower down, under a row of small labels.
    first = min(top(t) for t in cands)
    row = [t for t in cands if top(t) <= first + statistics.median(w.h for w in t)]
    big = max(size(t) for t in row)
    anywhere = cands if top_share >= 1.0 else \
        [t for t in _picture_candidates(els, body, page_height, 1.0) if _placed(t) not in running]
    # (a phrase: a lone word set large in a diagram's hub, "LSTC", names the hub, not the page)
    anywhere = [t for t in anywhere if sum(1 for w in t if sum(c.isalpha() for c in w.text) >= 2) >= 2]
    most = max((size(t) for t in anywhere), default=0.0)
    if most >= TITLE_SIZE * big:
        return min((t for t in anywhere if size(t) >= most - 0.5), key=top)
    return min((t for t in row if size(t) >= big - 0.5), key=lambda t: (top(t), min(w.bbox[0] for w in t)))


def _picture_candidates(els: list, body: float, page_height: float, top_share: float = TOP_SHARE) -> list[list]:
    """The lines on the page's pictures that could be its title (see `title_on_picture`)."""
    if not body:
        return []
    lines = [ln for ln in _picture_lines(els) if ln]
    big_lines = [ln for ln in lines if max(w.size for w in ln) >= body * TITLE_SIZE]
    # a title wrapped over lines is judged whole: its first line alone may stop mid-phrase
    # ("Paperboards, Paper &")
    return [t for ln in big_lines if min(w.bbox[1] for w in ln) < top_share * page_height
            for t in [_stacked(ln, big_lines)] if len(t) <= MAX_WORDS and is_wordy(" ".join(w.text for w in t), t)
            and not _labels_a_figure(t, lines)]


def _labels_a_figure(words: list, lines: list[list]) -> bool:
    """The words name a figure set right over or under them in larger type ("150+" over
    "Hotels", a KPI tile drawn as a picture): a label, not a title. Right over or under: in the
    same column, no more than the words' own line height away (the boxes of large type may
    overlap the line under them a little)."""
    x0, y0 = min(w.bbox[0] for w in words), min(w.bbox[1] for w in words)
    x1, y1 = max(w.bbox[2] for w in words), max(w.bbox[3] for w in words)
    size, h = max(w.size for w in words), statistics.median(w.h for w in words)
    for ln in lines:
        lx0, ly0 = min(w.bbox[0] for w in ln), min(w.bbox[1] for w in ln)
        lx1, ly1 = max(w.bbox[2] for w in ln), max(w.bbox[3] for w in ln)
        if max(w.size for w in ln) > size + 0.5 and lx0 < x1 and lx1 > x0 and \
                not is_wordy(" ".join(w.text for w in ln)) and \
                ((ly0 + ly1 < y0 + y1 and y0 - ly1 <= h) or (y0 + y1 < ly0 + ly1 and ly0 - y1 <= h)):
            return True
    return False


def running_lines(per_page: dict[int, tuple[list, float, float]]) -> set[tuple]:
    """The report's running titles (`_placed` keys): title-sized lines at the top of a page, in
    text or on a picture, that come back at the same place in the same type on several pages
    (RUNNING_PAGES or more) and are page furniture there: printed on at least half the report's
    pages, or, on most of the pages that carry them, set smaller than another title-sized line
    on the page (a report's chapter line over each page's own title). A title a few pages share
    as their largest line ("Portfolios Developed for the Future" over four pages) stays each
    page's title."""
    smaller_on: dict[tuple, list[bool]] = {}
    for els, body, h in per_page.values():
        lines = [e.words for e in _candidates(els, body, h)] + _picture_candidates(els, body, h)
        if not lines:
            continue
        big = max(max(w.size for w in ws) for ws in lines)
        sizes: dict[tuple, float] = {}
        for ws in lines:
            sizes[_placed(ws)] = max(sizes.get(_placed(ws), 0.0), max(w.size for w in ws))
        for k, size in sizes.items():
            smaller_on.setdefault(k, []).append(size < big - 0.5)
    return {k for k, smaller in smaller_on.items() if len(smaller) >= RUNNING_PAGES
            and (2 * len(smaller) >= len(per_page) or 2 * sum(smaller) > len(smaller))}


def _slot_of(words: list) -> tuple:
    """Where a title sits: its top and left edge to the nearest line height, its size to the point."""
    h = max(1.0, statistics.median(w.h for w in words))
    return (round(min(w.bbox[1] for w in words) / h), round(min(w.bbox[0] for w in words) / h),
            round(max(w.size for w in words)))


def title_slot(text_titles: dict[int, TextEl]) -> tuple | None:
    """The place a report's pages carry their titles (a slide deck's title bar): the slot
    (`_slot_of`) most of its text titles share, when as many pages share it as make a title
    running (RUNNING_PAGES). None when titles sit anywhere."""
    counts = Counter(_slot_of(t.words) for t in text_titles.values())
    if not counts:
        return None
    slot, n = counts.most_common(1)[0]
    return slot if n >= RUNNING_PAGES else None


def has_heading(els: list) -> bool:
    """The page reader found a heading on the page (it opens a section there)."""
    return any(isinstance(e, TextEl) and e.kind == "heading" for e in els)


def _first_title(els: list, body: float, h: float, running: set | frozenset = frozenset()) -> TextEl | None:
    """The page's title in text: its top line in its largest type, else (a page with no
    heading at all) its most prominent line anywhere on the page."""
    return title_element(els, body, h, running=running) or \
        (None if has_heading(els) else title_element(els, body, h, 1.0, running=running))


def page_titles(per_page: dict[int, tuple[list, float, float]]) -> dict[int, TextEl]:
    """{page: title element} for every page that has a title of its own. `per_page` maps a page
    number to (its elements, the body text size, the page height). The report's running title
    is no page's own (`running_lines`)."""
    running = running_lines(per_page)
    found = {n: _first_title(els, body, h, running) for n, (els, body, h) in per_page.items()}
    found = {n: t for n, t in found.items() if t is not None}
    # where the report's pages carry their titles (a deck's title bar): a line set there is the
    # page's title even when a banner under it is set larger
    slot = title_slot(found)
    if slot:
        for n, (els, body, h) in per_page.items():
            there = [e for e in _candidates(els, body, h) if _slot_of(e.words) == slot and _placed(e.words) not in running]
            if there:
                found[n] = on_top(there[0], els)
    return found


def _placed(words: list) -> tuple:
    """A title's text and where it sits: a running title repeats both (the same line at the same
    place, in the same type, page after page), while a divider slide's name may come back as the
    next slides' title in their title bar. Positions are taken to the nearest line height, sizes
    to the point."""
    h = max(1.0, statistics.median(w.h for w in words))
    return (key(" ".join(w.text for w in words)), round(min(w.bbox[1] for w in words) / h),
            round(max(w.size for w in words)))


def picture_titles(per_page: dict[int, tuple[list, float, float]], text_titles: dict[int, TextEl]) -> dict[int, list]:
    """{page: the title's words} for pages with no title of their own in text, whose title is
    printed over a picture; running titles left out, as for text (`running_lines`)."""
    # at the page's top first; a page with no heading at all (a divider slide drawn as a
    # picture, its name halfway down a side panel) by its most prominent line anywhere
    slot = title_slot(text_titles)
    running = running_lines(per_page)
    out = {n: t for n, (els, body, h) in per_page.items() if n not in text_titles
           for t in [title_on_picture(els, body, h, slot=slot, running=running)
                     or (None if has_heading(els) else title_on_picture(els, body, h, 1.0, running=running))] if t}
    # a page with no title at all, in a report set in large type, whose own text is set smaller
    # than the report's (an awards slide: its captions at 14 pt in a deck of 18 pt slides): its
    # title is judged against its own text, by the same step (TITLE_SIZE) — the banner's
    # "AWARDS & ACCOLADES" over the captions. (A page whose only text is its title has no own
    # text to judge it by, and stays as it is.)
    for n, (els, body, h) in per_page.items():
        if n in text_titles or n in out:
            continue
        own = [w.size for e in els if isinstance(e, TextEl) for w in e.words if w.size]
        if len(own) > MAX_WORDS and statistics.median(own) < body:
            t = title_on_picture(els, statistics.median(own), h, slot=slot, running=running)
            if t:
                out[n] = t
    return out


def picture_title_beside(els: list, body: float, page_height: float, title: TextEl,
                         running: set | frozenset = frozenset()) -> list | None:
    """A title bar drawn as a picture, its title printed on it, with the page's text title set
    beside it (level with it, not in its columns) in smaller type: the line on the picture is the
    page's title and the text is the bar's tagline ("Consistently Strong Cash Flow Generation" on
    the bar's picture, "Strong Zero debt Balance Sheet" in yellow text at its right). The same
    test as `taglines`, with the two kinds of text the other way round; the report's running
    titles (`running_lines`) left out. The picture's line, or None."""
    tx0, ty0, tx1, ty1 = title.bbox
    tsize = max(w.size for w in title.words)
    for t in _picture_candidates(els, body, page_height):
        if _placed(t) in running:
            continue
        x0, y0 = min(w.bbox[0] for w in t), min(w.bbox[1] for w in t)
        x1, y1 = max(w.bbox[2] for w in t), max(w.bbox[3] for w in t)
        if (x0 >= tx1 or x1 <= tx0) and y0 < ty1 and y1 > ty0 and max(w.size for w in t) > tsize + 0.5:
            return t
    return None


def picture_title_above(els: list, body: float, page_height: float, title: TextEl,
                        running: set | frozenset = frozenset()) -> list | None:
    """A title bar drawn as a picture, its title printed on it, set in a row above the page's text
    title, which is not set clearly larger than it (by TITLE_SIZE): the line on the picture is the
    page's title and the text one a panel's name under it ("ESG KEY FOCUS AREAS" on the bar's
    picture at 23 pt over the column heads "Environment", "Social", "Governance" set as text at
    24 pt) — the top-row rule of `title_element` and `title_on_picture`, across the two kinds of
    line. The report's running titles left out. The picture's line, or None."""
    ty0 = title.bbox[1]
    tsize = max(w.size for w in title.words)
    th = statistics.median(w.h for w in title.words)
    best = None
    for t in _picture_candidates(els, body, page_height):
        if _placed(t) in running:
            continue
        y0 = min(w.bbox[1] for w in t)
        size = max(w.size for w in t)
        if y0 < ty0 - th and tsize < TITLE_SIZE * size and (best is None or y0 < min(w.bbox[1] for w in best)):
            best = t
    return best


def taglines(els: list, title: TextEl, as_large: bool = False) -> list[TextEl]:
    """The title bar's second phrase: text set beside the title, level with it (it shares the
    title's height on the page, not its columns), in smaller type; with the lines stacked right
    under it in the same column ("Robust growth across" / "Non-Cigarette Segments"). And a
    heading set over the title in smaller type (a report's running chapter line above each
    page's title): read in order it would open the page's section and take its content. Both
    are the section's subheading, never its name. Top to bottom. With `as_large`, a phrase set
    as large as the title counts too (beside a title that only names the company, the phrase
    beside it names the page however large it is set: `is_the_company`)."""
    tx0, ty0, tx1, ty1 = title.bbox
    tsize = max(w.size for w in title.words)
    th = statistics.median(w.h for w in title.words)
    out: list[TextEl] = []
    for e in sorted((e for e in els if isinstance(e, TextEl) and e is not title and e.lines),
                    key=lambda e: e.bbox[1]):
        x0, y0, x1, y1 = e.bbox
        over = e.kind == "heading" and y1 <= ty0 + 1
        # a phrase printed over or under the title (`on_top`): its own run, whatever its size
        printed = printed_over(e, title)
        if not out and second_line(e, title, tsize, th):
            out.append(e)
            continue
        if not over and not printed and not (x0 >= tx1 or x1 <= tx0):
            continue                                  # under the title: not beside it
        level = over or printed or (y0 < ty1 and y1 > ty0)
        under = any(x0 < o.bbox[2] and x1 > o.bbox[0] and 0 <= y0 - o.bbox[3] <= statistics.median(w.h for w in o.words)
                    for o in out)
        # smaller type than the title by more than rounding (half a point, as for `big` above)
        if (level or under) and (printed or max(w.size for w in e.words) < tsize + (0.5 if as_large else -0.5)) \
                and len(e.lines) <= MAX_LINES \
                and len(e.words) <= MAX_WORDS and is_wordy(" ".join(w.text for w in e.words), e.words):
            out.append(e)
    return out


def _ink(words: list) -> int:
    """The colour most of the words are set in."""
    return Counter(w.style[2] for w in words).most_common(1)[0][0]


def second_line(e: TextEl, title: TextEl, tsize: float, th: float) -> bool:
    """`e` is the title bar's second line: one line set right under the title (no more than half
    a line of its type below it, in its columns), in the title's type size and weight but in a
    colour of its own ("ITC Today : Contributing to all sectors of the economy" over a yellow
    "Agriculture, Manufacturing & Services"). A line in the title's colour carries the title on
    (`title_continuation`); one in other type is the page's text."""
    x0, y0, x1, _y1 = e.bbox
    tx0, _ty0, tx1, ty1 = title.bbox
    bold = sum(w.bold for w in title.words) * 2 >= len(title.words)
    return len(e.lines) == 1 and x0 < tx1 and x1 > tx0 and 0 <= y0 - ty1 <= 0.5 * th \
        and abs(max(w.size for w in e.words) - tsize) <= 0.5 and (sum(w.bold for w in e.words) * 2 >= len(e.words)) == bold \
        and _ink(e.words) != _ink(title.words) and e.list_level is None and len(e.words) <= MAX_WORDS \
        and not any(w.turned for w in e.words) and is_wordy(" ".join(w.text for w in e.words), e.words)


def is_the_company(text: str, company: str | None) -> bool:
    """The line names the report's own company, not the page: the company's name as given for
    the report (read from the PDF at upload), alone, with its legal form, or with one word more
    (the company named as a whole, "<name> Group"). A slide deck often prints that name on the
    left of a page's title bar, and the page's own subject is the phrase set beside it. A name
    with more words after it is a business or a topic of its own ("<name> Paperboards, Paper &
    Packaging Segment") and stays a title."""
    if not company:
        return False
    from app.extraction.detect import _LEGAL_SUFFIX
    core = key(_LEGAL_SUFFIX.sub("", " " + company.strip()).strip()).split()
    words = key(text).split()
    return bool(core) and words[:len(core)] == core and len(words) - len(core) <= 1


def picture_taglines(els: list, title: list) -> list[list]:
    """The title bar's other phrase when the title is printed on a picture (a title bar drawn as
    part of a banner): as `taglines` for text, the lines on the page's pictures set beside the
    title (level with it, not in its columns), set no larger than the title, with the lines stacked right under
    them in the same column. Each line is a phrase of its own (a tagline's second line is often
    set in another colour: "Contributing to all sectors of the economy" over "Agriculture,
    Manufacturing & Services"). Top to bottom; each line's words left to right."""
    tx0, ty0 = min(w.bbox[0] for w in title), min(w.bbox[1] for w in title)
    tx1, ty1 = max(w.bbox[2] for w in title), max(w.bbox[3] for w in title)
    tsize = max(w.size for w in title)
    out: list[list] = []
    for ln in sorted(_picture_lines(els), key=lambda ln: min(w.bbox[1] for w in ln)):
        if not ln or any(w is t for w in ln for t in title):
            continue
        x0, y0 = min(w.bbox[0] for w in ln), min(w.bbox[1] for w in ln)
        x1, y1 = max(w.bbox[2] for w in ln), max(w.bbox[3] for w in ln)
        if not (x0 >= tx1 or x1 <= tx0):
            continue                                  # under the title: not beside it
        level = y0 < ty1 and y1 > ty0
        under = any(x0 < max(w.bbox[2] for w in o) and x1 > min(w.bbox[0] for w in o)
                    and 0 <= y0 - max(w.bbox[3] for w in o) <= statistics.median(w.h for w in o) for o in out)
        # (as large as the title or smaller: a title that only names the company yields to the
        # phrase beside it however large that is set; a larger one would be the title already)
        if (level or under) and max(w.size for w in ln) < tsize + 0.5 and len(ln) <= MAX_WORDS \
                and is_wordy(" ".join(w.text for w in ln), ln):
            out.append(sorted(ln, key=lambda w: w.bbox[0]))
    return out


def subject_under(els: list, title: TextEl, body: float) -> TextEl | None:
    """The line set right under a title that only names the company (a letterhead, "ITC LIMITED",
    over "Segment-wise Revenue, Results, Assets and Liabilities for the Quarter …"): in the
    title's column, no more than a line of the title's type below it, set out from the running
    text (bold, or larger than the body text), a phrase of a few lines. None when what follows
    the name is the page's running text."""
    tx0, _ty0, tx1, ty1 = title.bbox
    gap = statistics.median(w.h for w in title.words)
    for e in sorted((e for e in els if isinstance(e, TextEl) and e is not title and e.lines), key=lambda e: e.bbox[1]):
        x0, y0, x1, _y1 = e.bbox
        if y0 < ty1 - 1 or not (x0 < tx1 and x1 > tx0):
            continue
        if y0 - ty1 > gap:
            return None                               # the next line in its column is further down
        set_out = 2 * sum(1 for w in e.words if w.bold) >= len(e.words) or e.size > body + 0.5
        text = " ".join(w.text for w in e.words)
        if set_out and e.list_level is None and len(e.lines) <= MAX_LINES and len(e.words) <= MAX_WORDS \
                and is_wordy(text, e.words):
            return e
        return None
    return None


def first_phrase(el: TextEl) -> tuple[TextEl, list[TextEl]]:
    """A tagline element's first phrase and the rest: its lines up to the first line set in
    another type or colour (a tagline over a line of the business's areas). The rest, one
    element per line."""
    def look(ln: list) -> tuple:
        return (round(max(w.size for w in ln)), Counter(w.style[2] for w in ln).most_common(1)[0][0])
    lines = [ln for ln in el.lines if ln]
    k = 1
    while k < len(lines) and look(lines[k]) == look(lines[0]):
        k += 1
    if k == len(lines):
        return el, []
    head = TextEl(el.kind, lines[:k], max(w.size for ln in lines[:k] for w in ln))
    return head, [TextEl(el.kind, [ln], max(w.size for w in ln)) for ln in lines[k:]]


def bar_title(els: list, body: float, page_height: float) -> TextEl | None:
    """The line in the page's title bar, its own title or not (a running title such as "Key
    Highlights" over several slides), when the page reader took it for a heading: the line
    whose taglines are set beside it."""
    t = title_element(els, body, page_height)
    return t if t is not None and t.kind == "heading" else None


def title_lead(els: list, title: TextEl) -> list[TextEl]:
    """The lines a title starts on, set right above it as one block with it: in the same type
    (size and weight), no more than a line apart, aligned with it (the same left edge, or centred
    on the same axis), and unable to stand as a title alone (a line that stops mid-phrase,
    "Announcing Strategic Acquisition of" over "Century Pulp & Paper Undertaking (CPP)"). The
    title picker skips such a line, so the title it finds is the block's second line; these are
    its first. Top to bottom; up to MAX_LINES lines in all. Colour may differ (a title's second
    line set in a brand colour)."""
    size = max(w.size for w in title.words)
    bold = sum(w.bold for w in title.words) * 2 >= len(title.words)
    out: list[TextEl] = []
    first = title
    while len(title.lines) + sum(len(o.lines) for o in out) < MAX_LINES:
        fx0, fy0, fx1, _ = first.bbox
        above = []
        for e in els:
            if not isinstance(e, TextEl) or e is title or any(e is o for o in out) or not e.lines or len(e.lines) != 1:
                continue
            x0, y0, x1, y1 = e.bbox
            text = " ".join(w.text for w in e.words)
            # (in the title's weight; or in another, when the line stops mid-phrase — "Announcing
            # Strategic Acquisition of" over the bold name it announces: it can only go on into
            # the line under it)
            same_type = abs(max(w.size for w in e.words) - size) <= 0.5 and \
                ((sum(w.bold for w in e.words) * 2 >= len(e.words)) == bold or unfinished(text))
            stacked = y1 <= fy0 + 0.25 * size and fy0 - y1 <= size
            aligned = abs(x0 - fx0) <= 0.5 * size or abs((x0 + x1) / 2 - (fx0 + fx1) / 2) <= 0.5 * size
            if same_type and stacked and aligned and not any(w.turned for w in e.words) and \
                    not is_wordy(text, e.words) and any(c.isalpha() for c in text):
                above.append(e)
        if len(above) != 1:            # none, or not one clear line: the title starts where it is
            break
        out.insert(0, above[0])
        first = above[0]
    return out


def title_continuation(els: list, title: TextEl) -> list[TextEl]:
    """The lines that carry the page's title on, set right under it in the same type: the next
    line starts in lower case or the title stops unfinished ("ITC: Building a Future-Forward
    Enterprise" / "for a Viksit Bharat"), or the title is a centred block its lines are set in
    one after the other — the same type and weight, centred on one axis, closer than half a
    line ("ITC : Leading ESG" / "Performance" on a cover). Top to bottom; up to MAX_LINES lines
    in all. (Lines set flush left, one under the other, may be separate items: those join only
    when the title runs on.)"""
    out: list[TextEl] = []
    last = title
    size = max(w.size for w in title.words)
    bold = sum(w.bold for w in title.words) * 2 >= len(title.words)
    for e in sorted((e for e in els if isinstance(e, TextEl) and e is not title and e.lines), key=lambda e: e.bbox[1]):
        if len(title.lines) + sum(len(o.lines) for o in out) + len(e.lines) > MAX_LINES:
            break
        x0, y0, x1, y1 = e.bbox
        lx0, ly0, lx1, ly1 = last.bbox
        if y0 <= ly0 or y0 > ly1 + size:
            continue
        text = " ".join(w.text for w in e.words)
        last_text = " ".join(w.text for w in last.words)
        same_type = abs(max(w.size for w in e.words) - size) <= 0.5 and \
            (sum(w.bold for w in e.words) * 2 >= len(e.words)) == bold
        # centred: every line of the block on one centre axis, and its lines starting at different
        # left edges (lines as wide as each other could as well be set flush left)
        block = [(min(w.bbox[0] for w in ln), max(w.bbox[2] for w in ln))
                 for ln in title.lines + [ln for o in out for ln in o.lines] + e.lines if ln]
        centres = [(a + b) / 2 for a, b in block]
        # ...in one colour: a line set in a colour of its own under a centred title is its tagline
        # ("RESPONSIBLE COMPETITIVENESS" over a yellow "CHAMPIONING TRIPLE BOTTOM LINE PERFORMANCE")
        colour = Counter(w.style[2] for w in last.words).most_common(1)[0][0]
        centred_block = same_type and y0 - ly1 <= 0.5 * size and \
            all(w.style[2] == colour for w in e.words) and \
            max(centres) - min(centres) <= size and max(a for a, _ in block) - min(a for a, _ in block) > 0.5 * size
        if abs(max(w.size for w in e.words) - size) <= 0.5 and x0 < lx1 and x1 > lx0 and \
                (text[:1].islower() or unfinished(last_text) or centred_block):
            out.append(e)
            last = e
        else:
            break
    return out

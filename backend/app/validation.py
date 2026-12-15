"""The validation checker (brief §4.4). Produces issues per report version; publishing
is blocked while any blocking issue is open.

Checks
  1 traceability     every figure's raw string is found at its PDF location
  2 re_extraction    each figure re-read visually (rendered page crop -> OCR) must match
  3 arithmetic       totals, balance sheet balance, stated % changes
  4 period_unit      period/unit consistency; no crore/lakh mixing without a label
  5 rendered_page    every number/date on the generated page exists in the schema, identically
  6 completeness     numeric tokens per PDF page vs figures captured
  7 low_confidence   OCR values under the threshold need a human check
  + schema           the document validates against app/schema/report.schema.json
"""

from __future__ import annotations

import html.parser
import logging
import re
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

import pymupdf

from app.extraction import ocr
from app.extraction.jsonschema_check import schema_errors
from app.extraction.numbers import NIL_TOKENS, has_digit, try_parse_number
from app.extraction.pdf import private_use
from app.extraction.tokens import _split_punct
from app.issue_filters import about_figure

log = logging.getLogger(__name__)

NUMERIC_KINDS = {"number", "percent", "bps", "multiple", "nil"}
REEXTRACT_KINDS = NUMERIC_KINDS | {"date"}


@dataclass
class Issue:
    check: str
    severity: str                  # 'blocking' | 'warning'
    message: str
    fid: str | None = None
    page: int | None = None
    section_id: str | None = None
    bbox: list[float] | None = None
    expected: str | None = None
    actual: str | None = None
    status: str = "open"
    resolution: str | None = None


def _fig_issue(check: str, severity: str, f: dict, message: str, expected=None, actual=None) -> Issue:
    return Issue(check, severity, message, f["id"], f["source"]["page"], f.get("section_id"),
                 f["source"]["bbox"], expected, actual)


def _active(schema: dict) -> list[dict]:
    return [f for f in schema["figures"].values() if f.get("status", "active") == "active"]


def fids_in_document(schema: dict) -> set[str]:
    """The figures still in the document (not marked "not a figure"), by id: the set Step 1's
    headline counts against (see reports.figure_states)."""
    return {k for k, f in (schema.get("figures") or {}).items() if f.get("status", "active") == "active"}


# ------------------------------------------------------------------ 1. traceability


def _words_in(words: list[tuple[str, list[float]]], bbox: list[float], pad: float = 1.5) -> list[str]:
    """The words at a figure's place: those centred in its box, and the word its box sits in when
    the figure is part of a longer printed word (a note mark set against a word, "years1")."""
    x0, y0, x1, y1 = bbox
    fx, fy = (x0 + x1) / 2, (y0 + y1) / 2
    out = []
    for text, b in words:
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        if x0 - pad <= cx <= x1 + pad and y0 - pad <= cy <= y1 + pad or \
                b[0] <= fx <= b[2] and b[1] <= fy <= b[3]:
            out.append((cy, b, text))
    # in reading order: line by line (a word whose middle is within the line's height is on that
    # line, however its font sets its top: "₹" beside "956"), left to right on each line
    lines: list[list] = []
    for cy, b, text in sorted(out, key=lambda w: w[0]):
        if lines and lines[-1][0] <= cy <= lines[-1][1]:
            lines[-1][2].append((b[0], text))
        else:
            lines.append([b[1], b[3], [(b[0], text)]])
    return [t for _, _, ws in lines for _, t in sorted(ws, key=lambda w: w[0])]


def _parts_in(raw: str, found: list[str]) -> bool:
    """A multi-word figure that wraps onto the next line (e.g. '30th September' /
    '2026'): every part must be present at the location, in reading order."""
    parts = raw.split(" ")
    if len(parts) < 2:
        return False
    words = [_split_punct(w)[1] for w in found]
    i = 0
    for w in words:
        if i < len(parts) and w == parts[i]:
            i += 1
    return i == len(parts)


def check_traceability(schema: dict, doc: pymupdf.Document, artifact: dict,
                       verified: set[str] | None = None, checked: set[str] | None = None) -> list[Issue]:
    issues = []
    page_words: dict[int, list[tuple[str, list[float]]]] = {}
    # Values printed up or down the page are read as text only on the pages that have one: every
    # other page is read exactly as the completeness check reads it, so the words are read once.
    turned = {f["source"]["page"] for f in _active(schema) if f["source"].get("turn")}
    for p in artifact["pages"]:
        if p["method"] == "ocr":
            page_words[p["page"]] = [(w["t"], w["b"]) for w in p["words"]]
        else:
            # Re-read the text layer from the PDF itself (not our extraction copy).
            page_words[p["page"]] = []
            from app.extraction.pdf import text_layer_words
            for w in text_layer_words(doc[p["page"] - 1], turned_numbers=p["page"] in turned)[0]:
                page_words[p["page"]].append((w.text, list(w.bbox)))
    for f in _active(schema):
        if f.get("edited"):
            continue           # human-entered value; checked by re-extraction instead
        if checked is not None:
            checked.add(f["id"])
        found = _words_in(page_words.get(f["source"]["page"], []), f["source"]["bbox"])
        joined = " ".join(found)
        cores = {joined, _split_punct(joined)[1]} | {_split_punct(w)[1] for w in found}
        if f["raw"] in cores or f["raw"] in joined.split(" ") or f["raw"] in joined or _parts_in(f["raw"], found):
            if verified is not None:
                verified.add(f["id"])
        else:
            issues.append(_fig_issue("traceability", "blocking", f,
                                     "The value isn't found at its recorded place in the PDF.",
                                     expected=f["raw"], actual=joined or "(nothing at that location)"))
    return issues


# ------------------------------------------------------------------ 2. independent re-extraction


def _digits(s: str) -> str:
    return re.sub(r"[^0-9.]", "", s).strip(".")


_CUR_PREFIX = re.compile(r"^(₹|Rs\.?\s?|INR\s?|US\$|USD\s?|\$|€|EUR\s?|£|GBP\s?)")


def _prefix_offset(raw: str, x0: float, x1: float) -> float:
    """Skip a leading currency symbol when cropping: OCR often reads 'Rs.' or '₹' as
    digits. The number part alone is re-read (the symbol isn't a digit to verify)."""
    m = _CUR_PREFIX.match(raw)
    if not m or len(raw) <= len(m.group(0)):
        return 0.0
    return max(0.0, (x1 - x0) * len(m.group(0)) / len(raw) - 0.8)


def _canon_read(raw: str, read: str) -> list[str]:
    """Candidate readings of an OCR crop. Digits are never altered; only separator and
    symbol confusions that OCR is known to make are normalised:
      - '-' or '–' between digits where the PDF has a decimal point ('45-55' ~ '45.55')
      - a currency glyph misread as a character ('₹3.50' read as '23.50' / '%3.50')"""
    cands = [read]
    if "." in raw:
        cands.append(re.sub(r"(?<=\d)[-–](?=\d)", ".", read))
    p = try_parse_number(raw)
    if p and p.currency_symbol:
        for c in list(cands):
            m = re.search(r"[\d(]", c)
            if m and m.start() == 0 and len(c) > 1:
                cands.append(c[1:])          # symbol read as a digit
            elif m:
                cands.append(c[m.start():])  # symbol read as junk
    return cands


def reextraction_matches(raw: str, read: str, kind: str) -> bool:
    read = read.strip().strip("°\"'`")
    if kind == "nil":
        return read == "" or read in NIL_TOKENS or set(read) <= set("-–—_ ")
    if kind == "date":
        return re.sub(r"\D", "", raw) == re.sub(r"\D", "", read)
    core = _split_punct(raw)[1] if not raw.startswith("(") else raw
    for cand in _canon_read(core, read):
        cand = cand.rstrip(" -–")          # trailing noise only; a leading minus is data
        if _digits(core) != _digits(cand):
            continue
        pr, po = try_parse_number(core), try_parse_number(cand)
        if pr and po:
            # 'x' and '%' are a known OCR glyph confusion; the digits still must match exactly.
            same_kind = pr.kind == po.kind or {pr.kind, po.kind} == {"multiple", "percent"}
            if pr.negative == po.negative and same_kind:
                return True
            continue
        if pr and pr.negative and not re.search(r"[(\-−–]", cand):
            continue                     # sign lost in the re-read
        if pr and pr.kind == "percent" and "%" not in cand:
            continue
        return True
    return False


REREAD_DPIS = (300, 600)
EDGE_KEEP = 0.8        # points kept either side of a figure's box when cutting it out for OCR
WIDE_SIDES = (0.25, 0.5)  # the last re-reads' side margins, as shares of the line's height
BATCH = 40


def ocr_contradicts(raw: str, read: str) -> bool:
    """Does an OCR reading actually contradict the value, or did OCR just fail to read it
    cleanly? A reading contradicts only if the value's digit groups can't all be found in
    it, in order ('23.53' vs '23.93', '5' vs '9'). Extra characters around or between the
    groups — a table rule read as '1' ('129' -> '1129'), '/' read as '1', 'Oct' read as
    '0' — and readings with no digits at all are OCR noise, not evidence of a different value."""
    got = re.sub(r"\D", "", read or "")
    if not got:
        return False
    pos = 0
    for group in re.findall(r"\d+", raw):
        k = got.find(group, pos)
        if k < 0:
            return True
        pos = k + len(group)
    return False


def _ocr_workers() -> int:
    """Tesseract runs as one process per call, so OCR scales with this job's CPU share."""
    from app.runtime import process_workers
    return max(2, process_workers(cap=16))


def reextraction_reads(figs: list[dict], doc: pymupdf.Document, workers: int) -> dict[str, list[str]]:
    """Every OCR reading of each figure's region. Pass 1 reads crops in batches (one
    Tesseract call per ~40 figures); anything not confirmed is read again, batched at a
    second resolution and two more ways, then individually in several configurations. Each
    crop of a batch is read as a page of its own (ocr.read_batch), so a figure's readings
    never depend on the figures batched with it."""
    figs = sorted(figs, key=lambda f: (f["source"]["page"], f["id"]))

    def crop(f: dict, dpi: int, loose: bool = False, side: float = 0.0):
        """Tight crop around the figure's own text line. Extra vertical padding pulls in
        the neighbouring line or a table rule, which OCR then reads as part of the
        figure; the white border added before OCR provides the margin instead.
        Wrapped figures are read line by line and stitched together. With `side`, the crop
        reaches that share of the line's height to either side and nothing is painted out:
        a thin first or last glyph ("1") at the edge of a tight crop is often lost."""
        page = doc[f["source"]["page"] - 1]
        boxes = f["source"].get("parts") or [f["source"]["bbox"]]
        ims = []
        for x0, y0, x1, y1 in boxes:
            x0 += _prefix_offset(f["raw"], x0, x1) if len(boxes) == 1 else 0
            h = y1 - y0
            vpad = 0.4 * h if loose else min(1.2, 0.12 * h)
            hpad = max(3.0, side * h)
            clip = pymupdf.Rect(x0 - hpad, y0 - vpad, x1 + hpad, y1 + vpad) & page.rect
            im = ocr.dark_on_light(ocr.render(page, dpi, clip))
            way = f["source"].get("turn")
            if way:
                # a value printed up or down the page is read the way its line runs: turned upright
                # (nothing is painted out: the edges of a turned crop are its line's ends)
                ims.append(im.rotate(-90 if way[1] < 0 else 90, expand=True, fillcolor=255))
                continue
            # Only the figure's own glyphs: a neighbour's edge inside the side padding
            # ("480 001" -> "1001") is painted out. The exact-match rule is unchanged.
            k = dpi / 72
            keep0, keep1 = int(max(0.0, x0 - EDGE_KEEP - clip.x0) * k), int(min(clip.width, x1 + EDGE_KEEP - clip.x0) * k)
            if not side and (0 < keep0 or keep1 < im.width):
                from PIL import ImageDraw
                draw = ImageDraw.Draw(im)
                if keep0 > 0:
                    draw.rectangle([0, 0, keep0 - 1, im.height], fill=255)
                if keep1 < im.width:
                    draw.rectangle([keep1, 0, im.width, im.height], fill=255)
            ims.append(im)
        if len(ims) == 1:
            return ims[0]
        from PIL import Image
        W = sum(i.width for i in ims) + 40 * len(ims)
        H = max(i.height for i in ims)
        sheet = Image.new("L", (W, H), 255)
        x = 0
        for i in ims:
            sheet.paste(i, (x, 0))
            x += i.width + 40
        return sheet

    reads: dict[str, list[str]] = {f["id"]: [] for f in figs}
    ok = lambda f: any(reextraction_matches(f["raw"], r, f["kind"]) for r in reads[f["id"]])  # noqa: E731

    def batched(group: list[dict], dpi: int, **how) -> None:
        """One Tesseract call per BATCH crops (ocr.read_batch, read `how`). Crops are cut on
        this thread (the PDF document isn't thread-safe) and each batch is read as soon as
        it's cut, so cutting and reading overlap."""
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = []
            for i in range(0, len(group), BATCH):
                b = group[i:i + BATCH]
                futures.append((b, pool.submit(ocr.read_batch, [crop(f, dpi) for f in b], **how)))
            for b, fut in futures:
                try:
                    texts = fut.result()
                except Exception as e:  # noqa: BLE001 — a failed or timed-out batch: its figures are read singly below
                    log.warning("OCR batch of %d crops failed (%s); reading them one by one", len(b), type(e).__name__)
                    texts = [""] * len(b)
                for f, t in zip(b, texts):
                    reads[f["id"]].append(t)

    # Pass 1: every figure, batched.
    batched(figs, ocr.CROP_DPI)
    # Pass 1b: what pass 1 didn't confirm, batched again at a different resolution — one
    # more independent reading configuration, far cheaper than a Tesseract start per figure.
    batched([f for f in figs if not ok(f)], REREAD_DPIS[0])
    # Pass 1c, 1d: what's still unconfirmed, batched two more ways. Each crop is read alone, so a
    # crop that only read right among the neighbours a shared sheet gave it is read under a line of
    # reference figures that is the same for every crop; and a figure set large beside smaller
    # words, which a block reading takes as one line, is read as sparse text (word by word).
    pending = [f for f in figs if not ok(f)]
    if pending:
        # Generate the PDF reference image on the cropping thread before the OCR workers start.
        batched(pending, ocr.CROP_DPI, guide=ocr.reference_line(ocr.CROP_DPI))
    batched([f for f in figs if not ok(f)], ocr.CROP_DPI, psm=11)
    # Pass 2+: individual reads for anything not yet confirmed. Each attempt is a
    # different reading configuration; a figure passes only if one agrees exactly.
    attempts = [
        (ocr.CROP_DPI, 7, 1, False),   # one line
        (ocr.CROP_DPI, 8, 2, False),   # one word, upscaled — short/isolated numbers
        (ocr.CROP_DPI, 10, 3, False),  # one character — lone digits (page numbers)
        (REREAD_DPIS[0], 7, 1, False),
        (REREAD_DPIS[1], 7, 1, False),
        (ocr.CROP_DPI, 7, 1, True),    # looser crop, in case the text box is clipped
    ]
    # wider crops, nothing painted out: a thin edge glyph the tight crop loses ("17" read "7")
    wide = [(ocr.CROP_DPI, 7, 1, False, WIDE_SIDES[0]), (ocr.CROP_DPI, 7, 1, False, WIDE_SIDES[1])]
    for dpi, psm, up, loose, *side in attempts + wide:
        pending = [(f, crop(f, dpi, loose, *side)) for f in figs if not ok(f)
                   and (psm != 10 or len(re.sub(r"\D", "", f["raw"])) == 1)]
        if not pending:
            continue
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for f, (text, _c) in zip([p[0] for p in pending],
                                     pool.map(lambda fc, psm=psm, up=up: ocr.ocr_image(fc[1], psm=psm, upscale=up), pending)):
                reads[f["id"]].append(text)
    return reads


def _unbracketed(read: str) -> str:
    """A re-read without the one pair of brackets round it ("(1)" -> "1")."""
    m = re.fullmatch(r"\s*[(\[]\s*(.*?)\s*[)\]]\s*", read)
    return m.group(1) if m else read


def check_reextraction(schema: dict, doc: pymupdf.Document | None, workers: int | None = None,
                       verified: set[str] | None = None, text_confirmed: set[str] | None = None,
                       reads: dict[str, list[str]] | None = None, checked: set[str] | None = None,
                       tiebreak=None) -> list[Issue]:
    """Render each figure's region and read it with OCR (a different method from the
    text layer). A figure passes only if a reading agrees exactly on digits, sign and kind.
    `reads` can come from reextraction_reads_parallel (run alongside other checks).
    `tiebreak`: when most OCR readings contradict a text-layer value that both PDF parsers
    confirm, one more reading of the printed figure decides (tiebreak([(figure, crop png)]) ->
    {fid: reading or None}, at most TIEBREAK_MAX figures a report): a reading that gives the
    value makes the finding a warning (OCR outvoted); any other answer, or none, leaves it
    blocking. Values the PDF parsers don't both confirm are never asked about."""
    figs = [f for f in _active(schema) if f["kind"] in REEXTRACT_KINDS]
    if checked is not None:
        checked.update(f["id"] for f in figs)
    issues, outvoted = [], []
    if reads is None:                       # (the same chunks as the pool reads: the same readings)
        reads = reextraction_reads_chunked(figs, doc, workers or _ocr_workers())
    # (a note's own number is printed in brackets, "(1)", its brackets text: the re-read is matched
    # without them, so it reads as the note's number, never as a negative amount)
    ok = lambda f: any(reextraction_matches(f["raw"], _unbracketed(r) if f.get("note_number") else r, f["kind"])  # noqa: E731
                       for r in reads.get(f["id"], []))
    for f in figs:
        if ok(f):
            if verified is not None:
                verified.add(f["id"])
            continue
        rs = [r for r in reads.get(f["id"], []) if r]
        # Text-layer values that two independent PDF parsers already read identically: when
        # OCR merely failed to read them cleanly, that's a warning. It still blocks when
        # most OCR readings show different digits — the sign of a text layer that doesn't
        # match what's printed (e.g. hidden text saying 46.20 over a printed 48.20).
        digit_reads = [r for r in rs if re.search(r"\d", r)]
        against = sum(1 for r in digit_reads if ocr_contradicts(f["raw"], r))
        confirmed = f["method"] == "text_layer" and bool(text_confirmed) and f["id"] in text_confirmed
        if confirmed and against * 2 < max(1, len(digit_reads)):
            issues.append(_fig_issue("re_extraction", "warning", f,
                                     "The image re-read couldn't read this cleanly, but two independent PDF "
                                     "parsers read it identically and no reading shows different digits.",
                                     expected=f["raw"], actual=rs[-1] if rs else "(unreadable)"))
            continue
        if confirmed and tiebreak is not None:
            outvoted.append((f, rs))
            continue
        issues.append(_reread_disagrees(f, rs))
    if outvoted:
        issues += _tiebroken(outvoted, doc, tiebreak)
    return issues


TIEBREAK_MAX = 40   # figures a report: the most outvoted values one more reading is asked about


def _reread_disagrees(f: dict, rs: list[str]) -> Issue:
    return _fig_issue("re_extraction", "blocking", f,
                      "A second, independent reading of the PDF page disagrees with this value.",
                      expected=f["raw"], actual=rs[-1] if rs else "(unreadable)")


def tiebreak_crop(doc: pymupdf.Document, f: dict) -> bytes | None:
    """The printed figure alone, as a PNG for one more reading: its box with a margin of half its
    line's height (a thin first or last glyph stays whole), at the OCR's crop resolution; a figure
    printed in parts (wrapped over lines) as its parts side by side, in reading order, as the OCR
    reads it."""
    page = doc[f["source"]["page"] - 1]
    pixes = []
    for x0, y0, x1, y1 in f["source"].get("parts") or [f["source"]["bbox"]]:
        m = 0.5 * (y1 - y0)
        clip = pymupdf.Rect(x0 - m, y0 - m / 2, x1 + m, y1 + m / 2) & page.rect
        if clip.is_empty:
            return None
        pixes.append(page.get_pixmap(dpi=ocr.CROP_DPI, clip=clip))
    if len(pixes) == 1:
        return pixes[0].tobytes("png")
    from PIL import Image
    ims = [Image.frombytes("RGB", (p.width, p.height), p.samples) for p in pixes]
    sheet = Image.new("RGB", (sum(i.width for i in ims) + 40 * (len(ims) - 1), max(i.height for i in ims)), "white")
    x = 0
    for i in ims:
        sheet.paste(i, (x, 0))
        x += i.width + 40
    return ocr._png(sheet)


def _tie_matches(f: dict, read: str) -> bool:
    """The tie-break's reading gives the figure's value, compared in the figure's own kind: a date
    as the extractor reads dates (parse_date: "1st July 2017" and "01-07-2017" are one date), a
    note's number without its brackets, any other value as the re-read compares it (digits, sign
    and kind: a percentage keeps its %)."""
    if f["kind"] == "date":
        from app.extraction.dates import parse_date
        a, b = parse_date(f["raw"]), parse_date(read)
        if a and b:
            return a.iso == b.iso
    return reextraction_matches(f["raw"], _unbracketed(read) if f.get("note_number") else read, f["kind"])


def _tiebroken(outvoted: list[tuple[dict, list[str]]], doc: pymupdf.Document | None, tiebreak) -> list[Issue]:
    """The findings of text-layer values both PDF parsers confirm and most OCR readings
    contradict, after one more reading of each printed figure (page order, TIEBREAK_MAX of them):
    a warning when that reading gives the value, else blocking as before."""
    outvoted = sorted(outvoted, key=lambda x: (x[0]["source"]["page"], x[0]["id"]))
    asked = []
    for f, _rs in outvoted[:TIEBREAK_MAX]:
        png = tiebreak_crop(doc, f) if doc is not None else None
        if png:
            asked.append((f, png))
    try:
        got = tiebreak(asked) if asked else {}
    except Exception:  # noqa: BLE001 - no reading: the finding stays as it was
        got = {}
    out = []
    for f, rs in outvoted:
        read = (got.get(f["id"]) or "").strip()
        if read and _tie_matches(f, read):
            out.append(_fig_issue("re_extraction", "warning", f,
                                  "OCR misreads this value: most of its readings show other digits, but the PDF's "
                                  "text layer, a second PDF parser and a separate reading of the printed figure "
                                  "all give it.",
                                  expected=f["raw"], actual=f"printed figure read as {read}; OCR {rs[-1] if rs else '(unreadable)'}"))
        else:
            out.append(_reread_disagrees(f, rs))
    return out


PARALLEL_REREAD_MIN = 800      # figures; below this one process is faster than starting several
REREAD_CHUNKS = 4


def _reads_chunk(pdf_bytes: bytes, figs: list[dict], workers: int) -> dict[str, list[str]]:
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        return reextraction_reads(figs, doc, workers)
    finally:
        doc.close()


def reread_chunks(figs: list[dict]) -> list[list[dict]]:
    """The figures in the chunks every OCR reading takes, however it runs: in page order, whole
    batches, REREAD_CHUNKS chunks on a report of PARALLEL_REREAD_MIN figures or more (else one).
    Each chunk is read on its own (its pass 1b and single reads take that chunk's unconfirmed
    figures), so one process reading them in turn gets the same readings as a pool (a figure's
    reading never depends on the figures batched with it: ocr.read_batch)."""
    figs = sorted(figs, key=lambda f: (f["source"]["page"], f["id"]))
    n = 1 if len(figs) < PARALLEL_REREAD_MIN else REREAD_CHUNKS
    size = max(BATCH, -(-(-(-len(figs) // n)) // BATCH) * BATCH) if figs else 1
    return [figs[i:i + size] for i in range(0, len(figs), size)] or [[]]


def reextraction_reads_chunked(figs: list[dict], doc: pymupdf.Document, workers: int) -> dict[str, list[str]]:
    """reextraction_reads chunk by chunk (reread_chunks), in this process."""
    out: dict[str, list[str]] = {}
    for c in reread_chunks(figs):
        out.update(reextraction_reads(c, doc, workers))
    return out


def reextraction_reads_parallel(schema: dict, pdf_bytes: bytes, pool=None) -> dict[str, list[str]]:
    """The OCR readings for every figure, its chunks (reread_chunks) across processes (cutting
    crops is single-threaded per PDF document). The same readings as one process, sooner."""
    figs = [f for f in _active(schema) if f["kind"] in REEXTRACT_KINDS]
    from app.runtime import process_workers
    cores = process_workers(cap=16)
    # Always the same split for the same document, whatever the machine: results must not
    # depend on hardware, nor on whether a pool ran them.
    chunks = reread_chunks(figs)
    per = max(2, -(-cores // len(chunks)) + 1)
    if pool is None or len(chunks) == 1:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            return reextraction_reads_chunked(figs, doc, _ocr_workers())
        finally:
            doc.close()
    futures = [pool.submit(_reads_chunk, pdf_bytes, c, per) for c in chunks]
    merged: dict[str, list[str]] = {}
    for fut in futures:
        merged.update(fut.result())
    return merged


# ------------------------------------------------------------------ 2b. independent parser (pdfminer)


def _pdfminer_words(pdf_bytes: bytes, page_numbers: list[int]) -> dict[int, list[tuple[str, list[float]]]]:
    """Words with boxes from pdfminer.six — a separate PDF parser implementation from
    PyMuPDF, so a bug or quirk in one is caught by the other. Top-left origin, points."""
    import io as _io

    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTChar, LTTextContainer, LTTextLine

    from app.extraction.glyphs import drawn_characters

    out: dict[int, list[tuple[str, list[float]]]] = {}
    wanted = sorted(set(page_numbers))
    # A sign a font draws on another character's key ("`" drawn as "₹") is read as drawn, as the
    # extractor reads it (extraction.glyphs): from the font programs, not from either parser.
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        drawn = {p: drawn_characters(doc[p - 1]) for p in wanted}
    for pno, layout in zip(wanted, extract_pages(_io.BytesIO(pdf_bytes), page_numbers=[p - 1 for p in wanted],
                                                   laparams=LAParams(char_margin=1.0, word_margin=0.1, all_texts=True))):
        h = layout.height
        words: list[tuple[str, list[float]]] = []

        def lines(obj):
            if isinstance(obj, LTTextLine):
                yield obj
            elif isinstance(obj, LTTextContainer) or hasattr(obj, "__iter__"):
                for child in obj:
                    yield from lines(child)

        for ln in lines(layout):
            cur: list = []

            def flush():
                if cur:
                    x0 = min(c.x0 for c in cur)
                    x1 = max(c.x1 for c in cur)
                    y0 = h - max(c.y1 for c in cur)
                    y1 = h - min(c.y0 for c in cur)
                    words.append(("".join(drawn[pno].get(c.get_text(), c.get_text()) for c in cur), [x0, y0, x1, y1]))
                cur.clear()

            for ch in ln:
                if isinstance(ch, LTChar) and not ch.get_text().isspace():
                    cur.append(ch)
                else:
                    flush()
            flush()
        out[pno] = words
    return out


_HYPHENS = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "–", "\u00ad": ""})


def _same_glyphs(s: str) -> str:
    """Two parsers can report the same printed glyph as different code points: a
    non-breaking hyphen vs a hyphen, or an invisible control byte. Neither changes a digit,
    and neither does an icon font's private-use glyph next to a number (the extractor leaves
    those out of words, extraction.pdf.private_use; pdfminer keeps them)."""
    s = re.sub(r"[\x00-\x1f\x7f]", "", s.translate(_HYPHENS))
    return "".join(c for c in s if not private_use(c))


def _visible(s: str) -> str:
    """The characters a reader sees, in order: no spaces and no invisible format marks (Unicode
    category Cf, e.g. a zero-width space after "2)"). Where one parser starts a new word is its
    own guess from the gaps between letters ("Q 3 F Y2 5" for a letter-spaced "Q3FY25", "25 %"
    for "25%"); the second parser is there to catch different characters, not a different guess."""
    return "".join(c for c in _same_glyphs(s) if not c.isspace() and unicodedata.category(c) != "Cf")


def check_second_parser(schema: dict, pdf_bytes: bytes, artifact: dict, verified: set[str] | None = None,
                        pool=None, checked: set[str] | None = None) -> list[Issue]:
    text_pages = {p["page"] for p in artifact["pages"] if p["method"] == "text_layer"}
    figs = [f for f in _active(schema) if f["source"]["page"] in text_pages and not f.get("edited")]
    if not figs:
        return []
    try:
        pages = sorted({f["source"]["page"] for f in figs})
        if pool is not None and len(pages) > 40:
            # pdfminer is pure Python: page ranges in separate processes.
            n = 4
            size = -(-len(pages) // n)
            words = {}
            for part in [pool.submit(_pdfminer_words, pdf_bytes, pages[i:i + size]) for i in range(0, len(pages), size)]:
                words.update(part.result())
        else:
            words = _pdfminer_words(pdf_bytes, pages)
    except Exception as e:  # noqa: BLE001 - a parser crash is itself worth a warning, not a silent pass
        return [Issue("second_parser", "warning", f"The second PDF parser couldn't read this file ({type(e).__name__}).")]
    if checked is not None:
        checked.update(f["id"] for f in figs)
    issues = []
    for f in figs:
        found = [g for g in (_same_glyphs(w) for w in _words_in(words.get(f["source"]["page"], []),
                                                                 f["source"]["bbox"], pad=2.5)) if g]
        joined = " ".join(found)
        cores = {joined, _split_punct(joined)[1]} | {_split_punct(w)[1] for w in found}
        raw = _same_glyphs(f["raw"])
        seen = _visible(raw)
        if raw in cores or raw in joined or (seen and seen in _visible(joined)) or _turned_reads(f, words):
            if verified is not None:
                verified.add(f["id"])
            continue
        issues.append(_fig_issue("second_parser", "blocking", f,
                                 "A second, independent PDF parser reads something different at this position.",
                                 expected=f["raw"], actual=joined or "(nothing at that location)"))
    return issues


def _turned_reads(f: dict, words: dict) -> bool:
    """A value printed up or down the page (source "turn", a bar's label along its bar): the second
    parser may give it back as one turned word or as its characters one by one. Its digits, read in
    the order its line runs, must be the value's digits exactly; nothing else counts."""
    way = f["source"].get("turn")
    want = re.sub(r"[^0-9]", "", f["raw"])
    if not way or not want:
        return False
    x0, y0, x1, y1 = f["source"]["bbox"]
    pad = 2.5
    inside = [(t, b) for t, b in words.get(f["source"]["page"], [])
              if x0 - pad <= (b[0] + b[2]) / 2 <= x1 + pad and y0 - pad <= (b[1] + b[3]) / 2 <= y1 + pad]
    inside.sort(key=lambda tb: (tb[1][1] + tb[1][3]) / 2, reverse=way[1] < 0)
    got = "".join(re.sub(r"[^0-9]", "", _same_glyphs(t) or "") for t, _ in inside)
    return got == want or (len(inside) == 1 and want in got)


# ------------------------------------------------------------------ 3b. cross-table consistency


def _norm_label(s: str | None) -> str:
    """A row name as the tables are compared by: its letters and digits, lower-cased. The digits
    are part of a name ("Zero Coupon Government Stock - 15-Jun-2027" is not the stock due
    22-Aug-2027); a bracket of digits and signs alone ("(1+2)", "(3-4+5)") says how the row adds
    up, not what it is, and is left out."""
    s = re.sub(r"\([^()a-z]*\)", "", (s or "").lower())
    return re.sub(r"[^a-z0-9]", "", s)


def _row_name(schema: dict, row: dict) -> str:
    """A table row's name as the tables are compared by (_norm_label), read from its words without
    a raised note mark ("Investment Property" and a raised "3") and without the mark numbering
    the row ("3C.", "(c)", "f)"): a note's "3C. Investment Property" is the statement's "(c)
    Investment Property"."""
    from app.extraction.layout import _letter_mark
    figures = schema["figures"]
    runs = row.get("label") or []
    text = "".join(r["t"] if "t" in r else "" if figures.get(r["f"], {}).get("sup") else figures.get(r["f"], {}).get("raw", "")
                   for r in runs) if runs else (row.get("label_text") or "")
    words = text.split()
    if words and (_letter_mark(words[0]) or re.fullmatch(r"\(?\d{1,3}[A-Za-z]?[.)]", words[0])):
        words = words[1:]
    return _norm_label(" ".join(words))


def _table_rows(schema: dict) -> dict[str, tuple[tuple[str, ...], tuple[str, ...]]]:
    """Each table's row names (as compared) and column names, in order."""
    return {blk["id"]: (tuple(_row_name(schema, r) for r in blk["rows"]),
                        tuple(" ".join((c.get("label") or "").lower().split()) for c in blk["columns"]))
            for sec in schema["sections"] for blk in sec["blocks"] if blk["type"] == "table"}


def _one_table(a: tuple | None, b: tuple | None) -> bool:
    """Two tables that are parts of one table restate nothing of each other: its columns carried
    over to the next page (the same rows: a fixed-asset note's gross block on one page, its
    depreciation and net book value on the next), or its rows (the same columns, the rows mostly
    other items, fewer than half of the smaller part's names in the other: a listing of
    investments continued over pages, its holdings under two headings)."""
    if a is None or b is None:
        return False
    (rows_a, cols_a), (rows_b, cols_b) = a, b
    if rows_a == rows_b and any(rows_a):
        return True
    if cols_a != cols_b:
        return False
    names_a, names_b = {n for n in rows_a if n}, {n for n in rows_b if n}
    return 2 * len(names_a & names_b) < min(len(names_a), len(names_b))


def check_cross_tables(schema: dict, verified: set[str] | None = None, checked: set[str] | None = None) -> list[Issue]:
    """The same line item for the same period and unit should have one value wherever it
    appears (e.g. revenue in the highlights table and in the P&L). Differences are
    warnings, since standalone and consolidated statements legitimately differ.

    A row name is one line item only where it names one row: a name set on several rows of one
    table (a fund house over each of its schemes, "Owners of the parent" under each total) or
    found in three tables or more with no two amounts agreeing (a running total carried from
    page to page) recurs, and isn't compared. Parts of one table (_one_table) aren't compared
    with each other."""
    tables_rows = _table_rows(schema)
    recurring = {t: {n for n, k in Counter(rows).items() if n and k > 1} for t, (rows, _cols) in tables_rows.items()}
    names = {(blk["id"], r.get("label_text")): _row_name(schema, r)
             for sec in schema["sections"] for blk in sec["blocks"] if blk["type"] == "table" for r in blk["rows"]}
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for f in _active(schema):
        if f.get("role") != "cell" or f["kind"] != "number" or not f.get("period") or not f.get("row_label"):
            continue
        name = names.get((f.get("table_id"), f["row_label"])) or _norm_label(f["row_label"])
        # A bare total names no measure of its own. Its printed table / row-group heading
        # identifies what was added (e.g. asset costs vs a construction ageing schedule).
        basis = " ".join((f.get("basis") or "").casefold().split()) if name in {"total", "subtotal", "grandtotal"} else None
        key = (name, f["period"].get("key"), f.get("unit"), f.get("currency"), basis)
        if key[0] and key[1] and key[0] not in recurring.get(f.get("table_id"), ()):
            groups[key].append(f)

    def apart(a: dict, b: dict) -> bool:          # two tables that may restate each other
        ta, tb = a.get("table_id"), b.get("table_id")
        return ta != tb and not _one_table(tables_rows.get(ta), tables_rows.get(tb))

    issues = []
    for key, fs in groups.items():
        tables = {f.get("table_id") for f in fs}
        if len(tables) < 2:
            continue
        # An amount is compared as an amount: shown in brackets as a deduction in one table (a cash
        # flow's "Share of (profit) / loss of associates" (182.87)) and plain in another (the
        # results' 182.87), it is the same amount.
        amount = {f["id"]: abs(Decimal(f["value"])) for f in fs if f.get("value") is not None}
        # (a name in three tables or more, no two amounts agreeing: a name that recurs)
        in_tables = defaultdict(set)
        for f in fs:
            if f["id"] in amount:
                in_tables[amount[f["id"]]].add(f.get("table_id"))
        if len(tables) >= 3 and in_tables and max(len(t) for t in in_tables.values()) < 2:
            continue
        if checked is not None:
            checked.update(f["id"] for f in fs)
        # a figure is confirmed when a table apart from its own states the same amount
        if verified is not None:
            verified.update(f["id"] for f in fs if f["id"] in amount and any(
                apart(f, g) and amount.get(g["id"]) == amount[f["id"]] for g in fs))
        if len(set(amount.values())) == 1:
            continue
        for i, other in enumerate(fs):
            first = next((f for f in fs[:i] if apart(f, other)), None)
            if first is None:
                continue
            # another part of other's own table already states first's amount: other is another
            # column of that table (the note's gross block beside the net book value the balance
            # sheet shows)
            if any(g is not other and g.get("table_id") != first.get("table_id") and not apart(g, other)
                   and amount.get(g["id"]) == amount.get(first["id"]) for g in fs):
                continue
            if amount.get(other["id"]) != amount.get(first["id"]):
                issues.append(_fig_issue(
                    "cross_table", "warning", other,
                    f"“{other['row_label']}” for {other['period'].get('raw')} is {other['raw']} here but "
                    f"{first['raw']} in another table (page {first['source']['page']}).",
                    expected=first["raw"], actual=other["raw"]))
    return issues


# ------------------------------------------------------------------ 3. arithmetic


def _val(schema: dict, runs: list[dict]) -> tuple[Decimal | None, dict | None]:
    for r in runs:
        if "f" in r:
            f = schema["figures"][r["f"]]
            if f.get("status") == "active" and f["kind"] == "number" and f.get("value") is not None:
                return Decimal(f["value"]), f
            if f.get("status") == "active" and f["kind"] == "nil":
                return Decimal(0), f
    return None, None


def _dp(raw: str) -> int:
    m = re.search(r"\.(\d+)", raw)
    return len(m.group(1)) if m else 0


_TOTAL = re.compile(r"^\s*(total|net total|grand total)\b|\btotal\b", re.I)
_ASSETS = re.compile(r"^total assets$", re.I)
_EQ_LIAB = re.compile(r"^total (equity and liabilities|liabilities and (shareholders'? )?equity|equity & liabilities)$", re.I)


def _periods_in_rows(schema: dict, blk: dict) -> bool:
    """The table's periods are its rows', not its columns': none of its columns names a period and
    its row names carry two dates or more (a statement of changes in equity: "Balance as at 1st
    April, 2025" … "Balance as at 31st March, 2026", its columns the reserves)."""
    if any(col.get("period") for col in blk["columns"]):
        return False
    dates = {schema["figures"][x["f"]]["raw"] for r in blk["rows"] for x in r.get("label") or []
             if "f" in x and schema["figures"][x["f"]]["kind"] == "date"}
    return len(dates) >= 2


def _dated_row(schema: dict, row: dict) -> bool:
    return any("f" in x and schema["figures"][x["f"]]["kind"] == "date" for x in row.get("label") or [])


def _words(cell: dict | None) -> str | None:
    """A cell's words, when it holds words and no figure."""
    runs = (cell or {}).get("runs") or []
    if any("f" in x for x in runs):
        return None
    return " ".join("".join(x.get("t", "") for x in runs).split()) or None


def _starts_group(rows: list[dict], ncols: int, start: int, i: int) -> bool:
    """Row `i` starts a group of rows of its own, like the group above it: in a column of words, the
    labels set beside the rows above it (one label a row, each a different one) repeat, in the same
    order, beside it and the rows under it — a metric whose category rows repeat under each metric.
    It names a metric of its own, not the total of the rows above, whatever its name says."""
    m = i - start
    if m < 2 or i + m > len(rows):
        return False
    for c in range(ncols):
        above = [_words(rows[k]["cells"][c] if c < len(rows[k]["cells"]) else None) for k in range(start, i)]
        if None in above or len(set(above)) != len(above):
            continue
        if [_words(rows[k]["cells"][c] if c < len(rows[k]["cells"]) else None) for k in range(i, i + m)] == above:
            return True
    return False


def _arithmetic_parts(blocks: list[dict]):
    """A numbered note starts a new set of subtotals within the same printed table."""
    for block in blocks:
        if block["type"] != "table":
            continue
        rows = block["rows"]
        start = 0
        for i, row in enumerate(rows):
            if row.get("title") and i > start:
                yield {**block, "rows": rows[start:i]}
                start = i
        yield {**block, "rows": rows[start:]} if start else block


def check_arithmetic(schema: dict, verified: set[str] | None = None, checked: set[str] | None = None) -> list[Issue]:
    """`checked` gets every figure that took part in a comparison: a total and the rows it
    adds up, both sides of a balance sheet, a stated % change and the two values behind it.
    A total in a table whose periods are its rows (_periods_in_rows) may add up what moved after a
    balance at a date (the year's profit and other comprehensive income after the opening
    balance): of the two readings, that one is checked unless the plain one adds up in more columns."""
    issues: list[Issue] = []
    for sec in schema["sections"]:
        for blk in _arithmetic_parts(sec["blocks"]):
            rows = blk["rows"]
            ncols = len(blk["columns"])
            matrix = [[_val(schema, r["cells"][c]["runs"]) if c < len(r["cells"]) else (None, None)
                       for c in range(ncols)] for r in rows]
            numeric_cols = [c for c in range(ncols) if not blk["columns"][c].get("change")
                            and blk["columns"][c].get("role") != "note"]          # (note references add up nothing)
            in_rows = _periods_in_rows(schema, blk)

            def added(i: int, cands: list[int]) -> list[tuple]:
                results = []
                for c in numeric_cols:
                    total, tf = matrix[i][c]
                    parts = [matrix[k][c][0] for k in cands]
                    if total is None or any(p is None for p in parts):
                        continue
                    s = sum(parts, Decimal(0))
                    tol = Decimal(5) * Decimal(10) ** (-_dp(tf["raw"]) - 1) * len(parts)
                    results.append((c, abs(s - total) <= tol, s, total, tf))
                return results
            # --- totals = sum of the rows since the previous total
            start = 0
            for i, r in enumerate(rows):
                if not _TOTAL.search(r.get("label_text", "")):
                    continue
                if _starts_group(rows, ncols, start, i):
                    start = i           # (a metric of its own, with the same category rows: no total)
                    continue
                cands = [k for k in range(start, i) if any(matrix[k][c][0] is not None for c in numeric_cols)
                         and not _TOTAL.search(rows[k].get("label_text", ""))]
                start = i + 1
                if len(cands) < 2:
                    continue
                results = added(i, cands)
                dated = [k for k in cands if _dated_row(schema, rows[k])] if in_rows else []
                moved = [k for k in cands if dated and k > dated[-1]]
                if len(moved) >= 2:
                    other = added(i, moved)
                    if any(x[1] for x in other) and sum(1 for x in other if x[1]) >= sum(1 for x in results if x[1]):
                        cands, results = moved, other     # (what moved after the balance at a date)
                ok = [x for x in results if x[1]]
                bad = [x for x in results if not x[1]]
                if checked is not None and ok:      # no column adds up: not a sum, so nothing was checked
                    for c, *_rest in results:
                        checked.add(matrix[i][c][1]["id"])
                        checked.update(matrix[k][c][1]["id"] for k in cands if matrix[k][c][1])
                if verified is not None:
                    for c, good, _s, _t, tf in ok:
                        verified.add(tf["id"])
                        verified.update(matrix[k][c][1]["id"] for k in cands if matrix[k][c][1])
                if not ok:
                    continue            # not a simple sum in this table (e.g. derived line) — don't guess
                for c, _, s, total, tf in bad:
                    sev = "blocking" if len(ok) >= len(bad) else "warning"
                    issues.append(_fig_issue(
                        "arithmetic", sev, tf,
                        f"“{r.get('label_text')}” doesn't equal the sum of the {len(cands)} rows above it "
                        f"in this column (it does in {len(ok)} other column(s)).",
                        expected=_fmt(s), actual=tf["raw"]))
            # --- balance sheet balances
            a_row = next((i for i, r in enumerate(rows) if _ASSETS.match(r.get("label_text", "").strip())), None)
            l_row = next((i for i, r in enumerate(rows) if _EQ_LIAB.match(r.get("label_text", "").strip())), None)
            if a_row is not None and l_row is not None:
                for c in numeric_cols:
                    (a, af), (lv, lf) = matrix[a_row][c], matrix[l_row][c]
                    if checked is not None and a is not None and lv is not None:
                        checked.update((af["id"], lf["id"]))
                    if a is not None and lv is not None and a != lv:
                        issues.append(_fig_issue("arithmetic", "blocking", lf,
                                                 "Total assets don't equal total equity and liabilities.",
                                                 expected=af["raw"], actual=lf["raw"]))
            # --- stated % changes
            issues.extend(_check_changes(schema, blk, matrix, checked))
    return issues


def _fmt(d: Decimal) -> str:
    return format(d, "f")


def _prev_key(key: str, kind: str) -> str | None:
    m = re.match(r"^(quarter|half|nine_months|year)(\d?):FY(\d{4})$", key)
    if not m:
        return None
    t, n, fy = m.group(1), m.group(2), int(m.group(3))
    if kind in ("yoy", "change"):
        return f"{t}{n}:FY{fy - 1}"
    if kind == "qoq" and t == "quarter":
        q = int(n)
        return f"quarter{q - 1}:FY{fy}" if q > 1 else f"quarter4:FY{fy - 1}"
    return None


def _check_changes(schema: dict, blk: dict, matrix, checked: set[str] | None = None) -> list[Issue]:
    issues = []
    cols = blk["columns"]
    for c, col in enumerate(cols):
        kind = col.get("change")
        if not kind:
            continue
        # current = the nearest period column to the left whose comparison period
        # (prior year for YoY, prior quarter for QoQ) is also in the table
        keyed = {cc["period"]["key"]: k for k, cc in enumerate(cols) if cc.get("period")}
        cur_c = prev_c = None
        for k in range(c - 1, -1, -1):
            if cols[k].get("period"):
                pk = _prev_key(cols[k]["period"]["key"], kind)
                if pk in keyed:
                    cur_c, prev_c = k, keyed[pk]
                    break
        if cur_c is None or prev_c is None:
            continue
        for i, r in enumerate(blk["rows"]):
            stated_f = None
            for run in r["cells"][c]["runs"] if c < len(r["cells"]) else []:
                if "f" in run:
                    f = schema["figures"][run["f"]]
                    if f["kind"] == "percent" and f.get("status") == "active":
                        stated_f = f
            (cur, cf), (prev, pf) = matrix[i][cur_c], matrix[i][prev_c]
            if stated_f is None or cur is None or prev is None or prev == 0:
                continue
            if checked is not None:
                checked.update((stated_f["id"], cf["id"], pf["id"]))
            stated = Decimal(stated_f["value"])
            dp = _dp(stated_f["raw"])
            computed = (cur - prev) / abs(prev) * 100
            # rounding in the stated % plus rounding of the two inputs
            in_err = Decimal(5) * Decimal(10) ** (-max(_dp(cf["raw"]), 0) - 1)
            tol = Decimal(5) * Decimal(10) ** (-dp - 1) + (in_err * 2 / abs(prev) * 100)
            if abs(computed - stated) > tol:
                issues.append(_fig_issue(
                    "arithmetic", "warning", stated_f,
                    f"Stated change for “{r.get('label_text')}” doesn't match {cols[cur_c]['label']} vs {cols[prev_c]['label']}.",
                    expected=f"{computed.quantize(Decimal(10) ** -dp)}%", actual=stated_f["raw"]))
    return issues


# ------------------------------------------------------------------ 4. period & unit consistency


def _numbers_rows(schema: dict, blk: dict, c: int) -> bool:
    """Column `c` numbers the table's rows rather than holding values for a period: a results
    statement's "(i)", "(ii)", "1", "2" … "15" set between the row names and the amounts. Each of
    its filled cells is one mark on a named row — a whole number, or a number written in letters
    ("(i)", "a)", layout._letter_mark) — at least two of them, and its whole numbers count up by
    one from top to bottom."""
    from app.extraction.layout import _letter_mark
    marks = []
    for r in blk["rows"]:
        runs = r["cells"][c]["runs"] if c < len(r["cells"]) else []
        text = "".join(x["t"] if "t" in x else schema["figures"][x["f"]]["raw"] for x in runs).strip()
        if not text:
            continue
        if " " in text or not (r.get("label_text") or "").strip():
            return False
        if m := re.fullmatch(r"\(?(\d{1,3})\)?\.?", text):
            marks.append(int(m.group(1)))
        elif _letter_mark(text):
            marks.append(None)
        else:
            return False
    whole = [n for n in marks if n is not None]
    return len(marks) >= 2 and all(b == a + 1 for a, b in zip(whole, whole[1:]))


def check_period_unit(schema: dict, checked: set[str] | None = None) -> list[Issue]:
    """`checked` gets every figure in the tables it checks (their unit label, and each value's
    period against its column). Figures outside tables have no table unit or column to check."""
    issues = []
    meta = schema["metadata"]
    mentioned = set(schema.get("units_mentioned", []))
    mixed = {"crore", "lakh"} <= mentioned
    for sec in schema["sections"]:
        for blk in sec["blocks"]:
            if blk["type"] == "chart" and blk.get("from_table"):
                # Its columns couldn't be told apart, so no unit or period could be checked
                # against them: say so, so a person can look at it on the page.
                src = blk["source"]
                issues.append(Issue("period_unit", "warning",
                                    "This table's numbers don't line up in rows and columns, so the web page "
                                    "shows it as it looks in the PDF instead of as a table. Each number is still "
                                    "checked, but its period and unit couldn't be matched to a column.",
                                    None, src["page"], sec["id"], src["bbox"]))
                continue
            if blk["type"] != "table":
                continue
            src = blk["source"]
            has_numbers = any(schema["figures"][r["f"]]["kind"] == "number"
                              for row in blk["rows"] for cell in row["cells"] for r in cell["runs"] if "f" in r)
            if not has_numbers:
                continue
            if checked is not None:
                checked.update(r["f"] for row in blk["rows"] for cell in row["cells"] for r in cell["runs"]
                               if "f" in r and schema["figures"][r["f"]].get("status", "active") == "active")
            if blk.get("unit_source") != "caption":
                sev = "blocking" if mixed else "warning"
                msg = ("This document uses both crore and lakh, and this table has no unit label."
                       if mixed else f"This table has no unit label; assumed the report unit ({meta['reporting_unit']}).")
                issues.append(Issue("period_unit", sev, msg, None, src["page"], sec["id"], src["bbox"],
                                    expected="a unit label such as “₹ in crore”", actual="none"))
            elif blk["unit"] != meta.get("reporting_unit_canonical"):
                issues.append(Issue("period_unit", "warning",
                                    f"This table is in {blk['unit']}, but the report unit is {meta['reporting_unit']}.",
                                    None, src["page"], sec["id"], src["bbox"],
                                    expected=meta["reporting_unit"], actual=blk["unit"]))
            in_rows = _periods_in_rows(schema, blk)
            for c, col in enumerate(blk["columns"]):
                if col.get("period") or col.get("change") or col.get("role") == "note" or _numbers_rows(schema, blk, c):
                    continue                     # (a column of note references holds no values: no period)
                if in_rows:
                    continue                     # (its periods are its rows: "Balance as at 1st April, 2025")
                if c and (col.get("part") or col.get("label") and col.get("label") == blk["columns"][c - 1].get("label")) \
                        and not blk["columns"][c - 1].get("period"):
                    continue                     # (one header, or one column the labels read, over several: one finding, at its first)
                if any(c < len(r["cells"]) and r["cells"][c]["runs"] for r in blk["rows"]):
                    issues.append(Issue("period_unit", "warning",
                                        f"Column {c + 1} (“{col['label'] or 'no header'}”) has no identifiable period.",
                                        None, src["page"], sec["id"], src["bbox"]))
            for row in blk["rows"]:
                for c, cell in enumerate(row["cells"]):
                    for r in cell["runs"]:
                        if "f" not in r:
                            continue
                        f = schema["figures"][r["f"]]
                        if c < len(blk["columns"]) and blk["columns"][c].get("role") == "note":
                            continue
                        colp = blk["columns"][c].get("period") if c < len(blk["columns"]) else None
                        if colp and f.get("period") and f["period"].get("key") != colp.get("key"):
                            issues.append(_fig_issue("period_unit", "blocking", f,
                                                     "This value's period doesn't match its column header.",
                                                     expected=colp["raw"], actual=f["period"]["raw"]))
    return issues + check_currency_signs(schema)


_BACKTICK_NUMBER = re.compile(r"`\s?[\d(]")


def check_currency_signs(schema: dict) -> list[Issue]:
    """Currency signs the other checks can't see (they compare digits, and skip the sign):
    - a value shown with one currency's sign in a table whose printed unit names another
      ("$1,234" under "(₹ in crore)"), or, outside such a table, another than the report's;
    - a backtick before a number: a rupee font's ₹ (typed on the backtick key) that couldn't be
      read as ₹, so the web page would print "` 1,234" or lose the sign.
    Both are notes (warnings): a person compares the sign with the PDF."""
    from app.extraction.tokens import CURRENCY_CODES, try_parse_number
    figures = schema.get("figures") or {}
    report_cur = str((schema.get("metadata") or {}).get("currency") or "").upper()
    issues: list[Issue] = []
    flagged: set[str] = set()
    noted_pages: set[int] = set()

    def sign_of(raw: str) -> tuple[str, str] | None:
        p = try_parse_number(raw)
        sym = p.currency_symbol if p else None
        code = CURRENCY_CODES.get(sym.lower()) if sym else None
        return (sym, code) if sym and code else None

    def look(runs: list, src: dict | None, sec_id: str | None, table_cur: str | None) -> None:
        for k, r in enumerate(runs):
            if not isinstance(r, dict):
                continue
            fid = r.get("f")
            f = figures.get(fid) if fid else None
            if f is not None:
                if fid in flagged or f.get("status", "active") != "active":
                    continue
                before = runs[k - 1].get("t", "") if k and isinstance(runs[k - 1], dict) else ""
                raw = f.get("raw") or ""
                if "`" in raw or before.rstrip().endswith("`"):
                    flagged.add(fid)
                    issues.append(_fig_issue("period_unit", "warning", f,
                                             "A backtick (`) is printed before this value where the PDF most likely "
                                             "shows ₹ (a rupee font). Check the currency sign against the PDF.",
                                             expected="₹", actual="`"))
                    continue
                got = sign_of(raw)
                want = table_cur or (report_cur if re.fullmatch(r"[A-Z]{3}", report_cur) else None)
                if got and want and got[1] != want:
                    flagged.add(fid)
                    where = "its table's unit is in" if table_cur else "the report's currency is"
                    issues.append(_fig_issue("period_unit", "warning", f,
                                             f"This value is shown with {got[0]} ({got[1]}), but {where} {want}. "
                                             "Check the currency sign against the PDF.", expected=want, actual=got[1]))
            elif src and _BACKTICK_NUMBER.search(str(r.get("t") or "")):
                page = src.get("page")
                if page not in noted_pages:
                    noted_pages.add(page)
                    issues.append(Issue("period_unit", "warning",
                                        "A backtick (`) is printed before a number on this page where the PDF most "
                                        "likely shows ₹ (a rupee font). Check the currency signs against the PDF.",
                                        None, page, sec_id, src.get("bbox"), expected="₹", actual="`"))

    def walk(x, src: dict | None, sec_id: str | None, table_cur: str | None) -> None:
        if isinstance(x, dict):
            src = x["source"] if isinstance(x.get("source"), dict) and "page" in x["source"] else src
            if x.get("type") == "table":
                cur = str(x.get("currency") or "").upper()
                table_cur = cur if x.get("unit_source") == "caption" and re.fullmatch(r"[A-Z]{3}", cur) else None
            if isinstance(x.get("runs"), list):
                look(x["runs"], src, sec_id, table_cur)
            for key, v in x.items():
                if key not in ("runs", "source") and isinstance(v, (dict, list)):
                    walk(v, src, sec_id, table_cur)
        elif isinstance(x, list):
            for v in x:
                walk(v, src, sec_id, table_cur)

    for sec in schema.get("sections") or []:
        walk(sec.get("blocks") or [], None, sec.get("id"), None)
    return issues


# ------------------------------------------------------------------ 6. completeness


# Matches a page's whole-page image, its printed-page image, or a per-element crop of it
# (pages/pNNNN-x<id>.webp): all carry the 4-digit page number, so a page shown as web
# sections with its pictures as crops still counts as "shown as printed".
_PAGE_ART = re.compile(rb'src="[^"]*/pages/p(\d{4})(?:-[a-z0-9]+)?\.webp"')


def pages_shown_as_printed(bundle_files: dict[str, bytes] | None) -> set[int]:
    """Pages whose own artwork the built web page shows (as picture crops of the printed
    page, or the page shown whole). Pictures on those pages are on the web page."""
    shown: set[int] = set()
    for name, data in (bundle_files or {}).items():
        if name.endswith(".html"):
            shown.update(int(m) for m in _PAGE_ART.findall(data))
    return shown


_TAGS = re.compile(r"<(script|style)\b.*?</\1>|<[^>]+>", re.S)


_WORD = re.compile(r"[^\W\d_]{3,}")
_DRAWN = re.compile(r'(?:src|srcset)="([^"]*)"|url\(([^)]*)\)')      # where a page's artwork is drawn
_ART_IN_URL = re.compile(r"pages/p(\d{4})\b")


def _words_of(text: str) -> set[str]:
    """Words of three letters or more (any script), lower-cased: what a page says, whatever
    order the web page lays it out in."""
    return {w.lower() for w in _WORD.findall(text)}


def _page_words(schema: dict) -> dict[int, set[str]]:
    """Each page's words, as extracted (its section headings and its blocks)."""
    said: dict[int, set[str]] = defaultdict(set)
    for sec in schema["sections"]:
        if (sec.get("source") or {}).get("page"):
            said[sec["source"]["page"]] |= _words_of(sec.get("heading_text") or "")
        for b in sec["blocks"]:
            page = (b.get("source") or {}).get("page")
            if page:
                said[page] |= _words_of(" ".join(r.get("t", "") for r in b.get("runs") or []))
    return said


def check_page_coverage(schema: dict, artifact: dict, page_map: list[dict]) -> list[Issue]:
    """Every PDF page with content is on the web page under a heading of its own, or is
    reported here (a warning under Completeness: it doesn't stop publishing):
      - a page with its own title (the extracted data's ``pages[].title``) whose content sits
        under another page's heading;
      - a page with pictures and nothing else that isn't on the web page at all (a page with
        text that is missing is reported by `check_text_on_site`).
    The PDF's contents page and pages that only repeat other pages (an agenda shown again
    before each part) are left out on purpose and not reported. ``page_map`` is the build's
    own account of where each page went (`app.render.site.page_map`)."""
    titles = {pi["page"]: pi.get("title") for pi in schema.get("pages", [])}
    pictures = {pg["page"]: len(pg.get("image_regions") or []) for pg in (artifact or {}).get("pages", [])}
    said = _page_words(schema)
    pages_with: dict[str, int] = defaultdict(int)
    for ws in said.values():
        for w in ws:
            pages_with[w] += 1
    issues = []
    for e in page_map:
        n = e["page"]
        if e["shown"] in ("left_out", "cover"):
            continue
        if said.get(n) and all(pages_with[w] >= 2 for w in said[n]) and not titles.get(n):
            continue                                 # every word of it is on another page too: it repeats
        if titles.get(n) and e["shown"] != "none" and not e["own_section"]:
            where = (f"is under \u201c{e['heading']}\u201d from page {e['heading_page']}" if e.get("heading") and e.get("heading_page")
                     else f"is under \u201c{e['heading']}\u201d" if e.get("heading") else "runs on from the page before")
            issues.append(Issue("completeness", "warning",
                                f"Page {n} has no section of its own on the web page: its content (\u201c{titles[n]}\u201d) {where}. "
                                "Compare it with the PDF before publishing.", page=n))
        elif e["shown"] == "none" and pictures.get(n) and len(said.get(n, ())) < 3:
            issues.append(Issue("completeness", "warning",
                                f"Page {n} of the PDF isn't on the web page: neither its text nor its pictures are there. "
                                "Compare it with the PDF before publishing.", page=n))
    return issues


def check_text_on_site(schema: dict, pdf_bytes: bytes, bundle_files: dict[str, bytes]) -> list[Issue]:
    """No page of the PDF disappears from the web page: each page with text read from it has
    its words on the web page, or is shown as printed (a picture of the page). Only the PDF's
    own contents page is left out, on purpose. A page whose text appears nowhere is noted for
    the reviewer (a warning, under Completeness: it doesn't stop publishing).

    A page is judged by its own words — the ones on at most two pages of the PDF — so words
    every page shares ("revenue", "quarter") can't make a missing page look present."""
    import html as _html

    from app.render.site import left_out_pages
    left_out = left_out_pages(schema, pdf_bytes)
    pages_html = " ".join(d.decode("utf-8", "replace") for n, d in bundle_files.items() if n.endswith((".html", ".css")))
    site = _words_of(_html.unescape(_TAGS.sub(" ", pages_html)))
    said: dict[int, set[str]] = defaultdict(set)
    for sec in schema["sections"]:
        if (sec.get("source") or {}).get("page"):
            said[sec["source"]["page"]] |= _words_of(sec.get("heading_text") or "")
        for b in sec["blocks"]:
            page = (b.get("source") or {}).get("page")
            if page:
                said[page] |= _words_of(" ".join(r.get("t", "") for r in b.get("runs") or []))
    pages_with: dict[str, int] = defaultdict(int)
    for ws in said.values():
        for w in ws:
            pages_with[w] += 1
    # pages shown as printed: their artwork is drawn on the page (not just named in its metadata);
    # one pass over the site, not one per page
    drawn = {int(n) for m in _DRAWN.finditer(pages_html)
             for n in _ART_IN_URL.findall(m.group(1) or m.group(2) or "")}
    issues = []
    for pg, ws in sorted(said.items()):
        if pg in left_out:
            continue
        own = {w for w in ws if pages_with[w] <= 2}
        pool = own if len(own) >= 3 else ws
        if len(pool) < 3:                    # too little text on the page to judge
            continue
        # (most of a page's words on the site: the page is there, even if a footnote isn't)
        if pg in drawn or len(pool & site) >= 0.5 * len(pool) or len(ws & site) >= 0.7 * len(ws):
            continue
        example = " ".join(sorted(pool - site, key=len, reverse=True)[:4])
        issues.append(Issue("completeness", "warning",
                            f"Page {pg} of the PDF isn't on the web page: its words aren't there "
                            f"(e.g. \u201c{example}\u201d). Compare it with the PDF before publishing.", page=pg))
    return issues


def check_completeness(schema: dict, doc: pymupdf.Document, artifact: dict,
                       bundle_files: dict[str, bytes] | None = None) -> list[Issue]:
    issues = []
    with_art = pages_shown_as_printed(bundle_files)
    covered: dict[int, int] = defaultdict(int)
    for f in schema["figures"].values():
        covered[f["source"]["page"]] += sum(1 for part in f["raw"].split(" ") if has_digit(part))
    excluded = {p["page"]: p.get("excluded_header_footer", []) for p in schema["pages"]}
    for p in artifact["pages"]:
        n = p["page"]
        if p["method"] == "ocr":
            words = [(w["t"], w["b"]) for w in p["words"]]
        else:
            from app.extraction.pdf import text_layer_words
            words = [(w.text, list(w.bbox)) for w in text_layer_words(doc[n - 1])[0]]
        ex_boxes = [e["bbox"] for e in excluded.get(n, [])]
        if p.get("hidden_numbers"):
            issues.append(Issue("completeness", "warning",
                                f"Page {n} has {p['hidden_numbers']} number(s) printed too small to read (a hidden text layer, "
                                "usually behind a chart image). They were left out, since no reader can see them.",
                                None, n, None, None))
        images = p.get("image_regions", [])

        def inside(b, boxes, pad=2.0):
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            return any(x0 - pad <= cx <= x1 + pad and y0 - pad <= cy <= y1 + pad for x0, y0, x1, y1 in boxes)

        total = sum(1 for t, b in words if has_digit(t) and not inside(b, ex_boxes))
        in_images = sum(1 for t, b in words if has_digit(t) and inside(b, images))
        gap = total - covered[n]
        if gap > 0:
            issues.append(Issue("completeness", "warning",
                                f"Page {n}: {gap} of {total} numbers in the PDF text weren't captured.",
                                None, n, None, None, expected=str(total), actual=str(covered[n])))
        del in_images
    # One warning per picture (each points at its own picture on the page). When a page has
    # several, each says which one it is — its number in reading order and where it sits — so
    # the rows aren't identical.
    missing: dict[int, list[tuple[dict, str]]] = {}
    for sec in schema["sections"]:
        for blk in sec["blocks"]:
            # the web edition shows pictures as crops of the printed page: nothing is lost
            if blk["type"] == "chart" and not blk.get("extracted") and blk["source"]["page"] not in with_art:
                missing.setdefault(blk["source"]["page"], []).append((blk, sec["id"]))
    sizes = {p.get("page"): (p.get("width"), p.get("height")) for p in schema.get("pages", [])}
    for n, found in missing.items():
        found.sort(key=lambda bs: (round((bs[0]["source"]["bbox"] or [0, 0])[1]), (bs[0]["source"]["bbox"] or [0])[0]))
        for k, (blk, sec_id) in enumerate(found, 1):
            which = "An image on this page (a chart, photo or logo)"
            if len(found) > 1:
                where = _where_on_page(blk["source"]["bbox"], *sizes.get(n, (None, None)))
                which = f"Image {k} of {len(found)} on this page{f' ({where})' if where else ''}, a chart, photo or logo,"
            issues.append(Issue("completeness", "warning",
                                f"{which} isn't reproduced on the web page; if it contains figures, they aren't "
                                "included. The page links to the PDF for it.", None, n, sec_id, blk["source"]["bbox"]))
    return issues


def _where_on_page(bbox, width, height) -> str | None:
    """Where a box sits on its page, in words ("top left", "middle", "bottom right")."""
    if not bbox or not width or not height:
        return None
    cx, cy = (bbox[0] + bbox[2]) / 2 / width, (bbox[1] + bbox[3]) / 2 / height
    v = "top" if cy < 1 / 3 else "bottom" if cy > 2 / 3 else "middle"
    h = "left" if cx < 1 / 3 else "right" if cx > 2 / 3 else ""
    return f"{v} {h}".strip() if h or v != "middle" else "middle"


# ------------------------------------------------------------------ 7. low confidence


_RANGE = re.compile(r"^\(?([^\s()\-–]+)\s?[-–]\s?([^\s()\-–]+)\)?%?$")


def printed_range(raw: str) -> bool:
    """A span of two numbers, the smaller first ("8-10", "30-60", "(0.618-0.829)"): printed as text
    it is two numbers, not one that couldn't be read. ("55-00", smaller last, is not a span.)"""
    m = _RANGE.match(raw.strip())
    if not m:
        return False
    a, b = try_parse_number(m.group(1)), try_parse_number(m.group(2))
    return bool(a and b and a.value is not None and b.value is not None and a.value < b.value)


# A low-confidence OCR value still needs a person unless an independent re-read of the
# same spot agreed with it exactly — and even then not when the first read was a guess.
AUTO_CLEAR_MIN_CONFIDENCE = 0.5


def check_low_confidence(schema: dict, threshold: float, reread_ok: set[str] | None = None,
                         checked: set[str] | None = None) -> list[Issue]:
    """Looks at every figure (`checked`): a number that couldn't be parsed, a low-confidence OCR
    reading or a date that reads either way round needs a person."""
    from app.extraction.tokens import YEAR_RANGE
    issues = []
    reread_ok = reread_ok or set()
    for f in _active(schema):
        if checked is not None:
            checked.add(f["id"])
        if f.get("unparsed_numeric") and YEAR_RANGE.match(f["raw"].strip()):
            continue          # a span of years (tenure, financial year) — flagged by older extractions
        if f.get("unparsed_numeric") and f.get("method") == "text_layer" and printed_range(f["raw"]):
            continue          # a span of two numbers the text layer prints ("8-10" years): no misread
        if f.get("unparsed_numeric"):
            issues.append(_fig_issue("low_confidence", "blocking", f,
                                     "This looks like a number but couldn't be read as one. Check and correct it.",
                                     actual=f["raw"]))
        elif f["method"] == "ocr" and f["confidence"] < threshold and f["kind"] in REEXTRACT_KINDS \
                and f["id"] in reread_ok and f["confidence"] >= AUTO_CLEAR_MIN_CONFIDENCE:
            issues.append(_fig_issue("low_confidence", "warning", f,
                                     f"Read from a scanned page with low confidence ({f['confidence']:.0%}), but an "
                                     "independent re-read of the same spot agrees exactly.", actual=f["raw"]))
        elif f["method"] == "ocr" and f["confidence"] < threshold and f["kind"] in REEXTRACT_KINDS:
            issues.append(_fig_issue("low_confidence", "blocking", f,
                                     f"Read from a scanned page with low confidence ({f['confidence']:.0%}). "
                                     "A person must confirm it.", actual=f["raw"]))
        elif f["kind"] == "date" and f.get("ambiguous"):
            issues.append(_fig_issue("low_confidence", "warning", f,
                                     "This date could be read day-first or month-first; confirm it.",
                                     expected=f.get("iso"), actual=f["raw"]))
    return issues


# ------------------------------------------------------------------ 5. rendered page


class _PageScan(html.parser.HTMLParser):
    """Collects every digit-bearing piece of visible text with the figure/meta context
    it sits in, the exact text of every data-fig element, display attributes, and
    JSON-LD blocks."""

    VOID = {"br", "img", "meta", "link", "hr", "input", "source", "col", "wbr", "area", "base"}
    ATTRS = ("title", "alt", "aria-label", "placeholder")

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[dict] = []
        self.found: list[tuple[str, str | None, str | None, bool]] = []   # (text, fid, meta, nocheck)
        self.fig_elems: list[dict] = []                                    # {"fid", "texts"}
        self.attr_texts: list[str] = []
        self.jsonld: list[str] = []
        self._script: str | None = None           # tag name while inside script/style
        self._script_buf: list[str] | None = None  # collecting JSON-LD

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "meta" and (a.get("name") == "description" or a.get("property") in ("og:title", "og:description")):
            self.attr_texts.append(a.get("content", ""))
        for k in self.ATTRS:
            if a.get(k):
                self.attr_texts.append(a[k])
        if tag in ("script", "style"):
            self._script = tag
            self._script_buf = [] if a.get("type") == "application/ld+json" else None
            return
        if tag in self.VOID:
            return
        entry = {"tag": tag, "attrs": a}
        if "data-fig" in a:
            entry["texts"] = []
            self.fig_elems.append({"fid": a["data-fig"], "texts": entry["texts"]})
        self.stack.append(entry)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            if self._script_buf is not None:
                self.jsonld.append("".join(self._script_buf))
            self._script, self._script_buf = None, None
            return
        if tag in self.VOID:
            return
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]["tag"] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self._script:
            if self._script_buf is not None:
                self._script_buf.append(data)
            return
        if self.stack and self.stack[-1]["tag"] == "title":
            self.attr_texts.append(data)          # <title> may only carry report labels
            return
        fid = meta = None
        nocheck = False
        for entry in reversed(self.stack):
            a = entry["attrs"]
            if fid is None and "data-fig" in a:
                fid = a["data-fig"]
                entry["texts"].append(data)
            if meta is None and "data-meta" in a:
                meta = a["data-meta"]
            if "data-nocheck" in a:
                nocheck = True
        if has_digit(data):
            self.found.append((data, fid, meta, nocheck))


def check_rendered_html(schema: dict, html_text: str, page_name: str) -> list[Issue]:
    issues = []
    meta = schema["metadata"]
    meta_values = {k: str(v) for k, v in meta.items() if isinstance(v, (str, int))}
    allowed_meta_tokens = {t for v in meta_values.values() for t in re.split(r"\s+", v) if has_digit(t)}
    # A split report's section pages carry the section's own heading in the <title> and breadcrumb.
    # Those headings are verified schema content (like the metadata labels), so their number-bearing
    # tokens (e.g. "FY26", "Q2") are allowed in attributes too — the body digit check is unchanged.
    for s in schema.get("sections", []):
        for t in re.split(r"\s+", s.get("heading_text", "") or ""):
            tok = t.strip(",.;:()")
            if has_digit(tok):
                allowed_meta_tokens.add(tok)
    scan = _PageScan()
    scan.feed(html_text)
    figs = schema["figures"]

    def bad(msg, actual, fid=None):
        f = figs.get(fid) if fid else None
        issues.append(Issue("rendered_page", "blocking", f"{page_name}: {msg}", fid,
                            f["source"]["page"] if f else None, f.get("section_id") if f else None,
                            f["source"]["bbox"] if f else None,
                            expected=f["raw"] if f else None, actual=actual))

    for text, fid, mkey, nocheck in scan.found:
        if nocheck:
            continue
        if fid:
            if fid not in figs:
                bad("a value on the page references a figure that doesn't exist.", text.strip())
            continue          # exact-text check below
        if mkey:
            if mkey not in meta_values or text.strip() != meta_values[mkey]:
                bad("a report label on the page doesn't match the report metadata.", text.strip())
            continue
        for tok in re.findall(r"\S*\d\S*", text):
            bad("a number on the page isn't in the schema.", tok)
    # exact text of every figure element
    for el in scan.fig_elems:
        fid = el["fid"]
        shown = "".join(el["texts"]).strip()
        f = figs.get(fid)
        if f is None:
            continue
        if f.get("status") != "active":
            if has_digit(shown) and shown != f["raw"]:
                bad("an excluded value is shown differently from the PDF.", shown, fid)
            continue
        if shown != f["raw"].strip():
            bad("a value on the page differs from the PDF.", shown, fid)
    for t in scan.attr_texts:
        for tok in re.findall(r"\S*\d\S*", t):
            if tok.strip(",.;:()") not in allowed_meta_tokens:
                bad("a number in page metadata/attributes isn't a report label.", tok)
    for block in scan.jsonld:
        issues.extend(_check_jsonld(block, allowed_meta_tokens, page_name))
    return issues


_URLISH = re.compile(r"^(https?:)?//|^/")


def _check_jsonld(text: str, allowed: set[str], page_name: str) -> list[Issue]:
    import json

    issues = []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return [Issue("rendered_page", "blocking", f"{page_name}: structured data is not valid JSON.")]

    def walk(v):
        if isinstance(v, dict):
            for k, x in v.items():
                if k in ("@context", "@type", "url", "@id", "contentUrl", "sameAs", "encodingFormat", "isBasedOn"):
                    continue
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, (int, float)):
            if str(v) not in allowed:
                issues.append(Issue("rendered_page", "blocking", f"{page_name}: structured data has a number not in the report labels.", actual=str(v)))
        elif isinstance(v, str) and has_digit(v) and not _URLISH.match(v):
            for tok in re.findall(r"\S*\d\S*", v):
                if tok.strip(",.;:()") not in allowed:
                    issues.append(Issue("rendered_page", "blocking", f"{page_name}: structured data has a number not in the report labels.", actual=tok))
    walk(data)
    return issues


def check_markdown(schema: dict, md: str) -> list[Issue]:
    raws = {f["raw"] for f in schema["figures"].values()}
    raw_parts = {part for r in raws for part in r.split(" ")}
    meta_tokens = {t for v in schema["metadata"].values() if isinstance(v, (str, int)) for t in str(v).split() if has_digit(t)}
    issues = []
    for line in md.splitlines():
        if line.startswith("<!--") or "](" in line and line.strip().startswith("["):
            line = re.sub(r"\]\([^)]*\)", "]", line)
        line = re.sub(r"\]\([^)]*\)", "]", line)
        for tok in re.findall(r"[^\s|]*\d[^\s|]*", line):
            core = tok.strip("*_`,;:\"'{}[]")      # (and a chart data block's JSON quotes and brackets)
            stripped = _split_punct(core)[1]
            if {tok, tok.rstrip(",;:"), core, stripped} & (raws | raw_parts | meta_tokens):
                continue
            issues.append(Issue("rendered_page", "blocking", "report.md: a number isn't in the schema.", actual=tok))
    return issues


def check_bundle(schema: dict, files: dict[str, bytes]) -> list[Issue]:
    issues = []
    for name, data in sorted(files.items()):
        if name.endswith(".html"):
            issues.extend(check_rendered_html(schema, data.decode("utf-8"), name))
        elif name.endswith(".md"):
            issues.extend(check_markdown(schema, data.decode("utf-8")))
    return issues


# ------------------------------------------------------------------ orchestration


AGENTS = [
    ("traceability", "Source trace", "Finds each figure at its recorded position in the PDF's text layer (or OCR record)."),
    ("second_parser", "Second PDF parser", "Re-reads each figure on a text-layer page with a different PDF engine (pdfminer) than the extractor."),
    ("re_extraction", "Visual re-read", "Renders the page as an image and reads each number, percentage and date again with OCR."),
    ("arithmetic", "Arithmetic", "Totals add up, the balance sheet balances, stated % changes match."),
    ("cross_table", "Cross-table consistency", "The same line and period has the same value in every table."),
    ("period_unit", "Periods & units", "Each table has a unit label and each value's period matches its column; no crore/lakh mix-ups."),
    ("rendered_page", "Web page check", "Every number on the generated page exists in the data, character for character."),
    ("completeness", "Completeness", "Counts the numbers on each PDF page against the figures captured."),
    ("low_confidence", "Human review", "Figures that couldn't be read cleanly need a person, unless an independent re-read agrees exactly."),
    ("schema", "Schema", "The data document matches the published JSON Schema."),
]
SHOWN_AGENTS = [a for a in AGENTS if a[0] != "schema"]   # the nine checks the screens list
# Agents that compare a figure with the PDF (or with other figures) and can confirm it: these
# are what the "how many agents confirmed each figure" bar counts.
CONFIRMING_AGENTS = ("traceability", "second_parser", "re_extraction", "arithmetic", "cross_table")


def checks_for(has_text_layer: bool, has_scanned: bool) -> dict:
    """How many of the nine checks can run on one figure of a PDF, from how its pages are read.
    The second PDF parser reads the PDF's text layer, so it can't run on scanned pages: a fully
    scanned PDF gets at most eight. (Arithmetic, cross-table and the other structural checks
    only look at the figures they apply to; the results screen counts those.)"""
    total = len(SHOWN_AGENTS)
    return {"total": total, "max_per_figure": total if has_text_layer else total - 1,
            "scanned": "all" if has_scanned and not has_text_layer else "some" if has_scanned else "none"}


def _check_pool(schema: dict):
    """A process pool for the large-report checks; None (run in-process) for small reports
    or where processes can't be started (sandbox, serverless)."""
    if sum(1 for f in _active(schema) if f["kind"] in REEXTRACT_KINDS) < PARALLEL_REREAD_MIN:
        return None
    try:
        import multiprocessing as mp
        import os
        from concurrent.futures import ProcessPoolExecutor
        from app.runtime import process_workers
        return ProcessPoolExecutor(max_workers=max(2, process_workers(cap=8)),
                                   mp_context=mp.get_context("spawn"))
    except Exception:  # noqa: BLE001
        return None


def _safe_reads(schema: dict, pdf_bytes: bytes, pool) -> dict[str, list[str]] | None:
    """OCR readings from the pool; None (so the check reads in-process) if the pool fails."""
    try:
        return reextraction_reads_parallel(schema, pdf_bytes, pool)
    except Exception:  # noqa: BLE001
        return None


def run_all(schema: dict, pdf_bytes: bytes, artifact: dict, bundle_files: dict[str, bytes] | None,
            *, threshold: float, reextract: bool = True, progress=None,
            page_map: list[dict] | None = None, tiebreak=None) -> tuple[list[Issue], dict[str, Any]]:
    """Runs every validation agent. Each positive confirmation is tallied per figure, so
    the summary can say how many independent agents agreed on each value, and each agent
    records which figures it looked at, so the summary can say how far each one reached.
    `tiebreak`: the re-read's one more reading of outvoted values (check_reextraction)."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    verified: dict[str, set[str]] = {k: set() for k, *_ in AGENTS}
    checked: dict[str, set[str]] = {k: set() for k, *_ in AGENTS}
    steps = []

    def step(name, fn):
        if progress:
            progress(name, len(steps) + 1)
        steps.append(name)
        return fn()

    issues: list[Issue] = [Issue("schema", "blocking", f"Schema document invalid: {e}") for e in schema_errors(schema)]
    # The slow checks — the second parser and the OCR readings — don't depend on each other,
    # so on a large report they run side by side in other processes while the rest goes on.
    pool = _check_pool(schema) if reextract else None
    try:
        sp_future = None
        if pool:
            import threading
            sp_box: dict = {}
            sp_ids: set[str] = set()
            sp_checked: set[str] = set()
            sp_th = threading.Thread(target=lambda: sp_box.update(r=check_second_parser(
                schema, pdf_bytes, artifact, sp_ids, pool=pool, checked=sp_checked)), daemon=True)
            sp_th.start()
            sp_future = (sp_th, sp_box, sp_ids, sp_checked)
        reads_future = None
        if pool:
            import threading
            box: dict = {}
            th = threading.Thread(target=lambda: box.update(r=_safe_reads(schema, pdf_bytes, pool)), daemon=True)
            th.start()
            reads_future = (th, box)
        issues += step("Source trace", lambda: check_traceability(schema, doc, artifact, verified["traceability"],
                                                                  checked["traceability"]))

        def second_parser():
            if sp_future is None:
                return check_second_parser(schema, pdf_bytes, artifact, verified["second_parser"],
                                           checked=checked["second_parser"])
            sp_future[0].join()
            verified["second_parser"].update(sp_future[2])
            checked["second_parser"].update(sp_future[3])
            return sp_future[1].get("r", [])
        issues += step("Second PDF parser", second_parser)
        if reextract:
            def reread():
                reads = None
                if reads_future:
                    reads_future[0].join()
                    reads = reads_future[1].get("r")
                return check_reextraction(schema, doc, verified=verified["re_extraction"],
                                          text_confirmed=verified["traceability"] & verified["second_parser"], reads=reads,
                                          checked=checked["re_extraction"], tiebreak=tiebreak)
            issues += step("Visual re-read", reread)
    finally:
        if pool:
            pool.shutdown(wait=False, cancel_futures=True)
    issues += step("Arithmetic", lambda: check_arithmetic(schema, verified["arithmetic"], checked["arithmetic"]))
    issues += step("Cross-table consistency", lambda: check_cross_tables(schema, verified["cross_table"],
                                                                         checked["cross_table"]))
    issues += step("Periods & units", lambda: check_period_unit(schema, checked["period_unit"]))
    issues += _page_checks(schema, doc, pdf_bytes, artifact, bundle_files, step, page_map)
    issues += step("Human review", lambda: check_low_confidence(
        schema, threshold, reread_ok=verified["re_extraction"] if reextract else None, checked=checked["low_confidence"]))
    issues = merge_figure_duplicates(issues)
    summary = summarize(schema, issues)
    has_text_layer = any(p["method"] == "text_layer" for p in artifact["pages"])
    summary["agents"] = _agent_summary(schema, issues, verified, checked, _page_counts(artifact, bundle_files), ran={
        "re_extraction": reextract, "rendered_page": bundle_files is not None,
        "second_parser": has_text_layer})
    summary["consensus"] = _consensus(schema, verified)
    # The figures no check confirmed (the bar's "not confirmed"), so Step 1 only says "every
    # figure matches the PDF" once a person has confirmed each of these too.
    summary["unconfirmed_fids"] = sorted(f["id"] for f in _active(schema)
                                         if not any(f["id"] in verified.get(k, ()) for k in CONFIRMING_AGENTS))
    return issues, summary


# The checks that read the generated web page. Every other check reads only the PDF and the data
# taken from it, so after a change to the design alone these two are the ones with anything new
# to find (a number in a new header or footer, a page's words still reaching the site).
PAGE_CHECKS = ("rendered_page", "completeness")


def _page_checks(schema: dict, doc: pymupdf.Document, pdf_bytes: bytes, artifact: dict,
                 bundle_files: dict[str, bytes] | None, step, page_map: list[dict] | None = None) -> list[Issue]:
    issues: list[Issue] = []
    if bundle_files is not None:
        issues += step("Web page check", lambda: check_bundle(schema, bundle_files))
    issues += step("Completeness", lambda: check_completeness(schema, doc, artifact, bundle_files)
                   + (check_text_on_site(schema, pdf_bytes, bundle_files) if bundle_files is not None else [])
                   + (check_page_coverage(schema, artifact, page_map) if page_map else []))
    return issues


def _page_counts(artifact: dict, bundle_files: dict[str, bytes] | None) -> dict[str, tuple[str, int]]:
    """Checks that look at pages rather than figures: how many pages they covered."""
    return {"completeness": ("pdf_pages", len(artifact["pages"])),
            "rendered_page": ("web_pages", sum(1 for n in bundle_files or {} if n.endswith((".html", ".md"))))}


def run_page_checks(schema: dict, pdf_bytes: bytes, artifact: dict, bundle_files: dict[str, bytes], *,
                    kept: list[Issue], agents: list[dict], progress=None,
                    page_map: list[dict] | None = None) -> tuple[list[Issue], dict[str, Any]]:
    """After a change to the design alone: the page checks run again on the new web page, and the
    other checks' findings stand (`kept`, with their per-check `agents` summary, from the last run
    on the same data by the same build of the app), since nothing they read has changed."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    done: list[str] = []

    def step(name, fn):
        done.append(name)
        if progress:
            progress(name, len(done))
        return fn()
    try:
        fresh = _page_checks(schema, doc, pdf_bytes, artifact, bundle_files, step, page_map)
    finally:
        doc.close()
    issues = [i for i in kept if i.check not in PAGE_CHECKS] + fresh
    summary = summarize(schema, issues)
    now = {a["key"]: a for a in _agent_summary(schema, fresh, {}, {}, _page_counts(artifact, bundle_files),
                                               ran={"rendered_page": True})}
    summary["agents"] = [now[a["key"]] if a["key"] in PAGE_CHECKS else a for a in agents]
    return issues, summary


# What a check that ran says when this PDF had nothing of the kind it checks.
_NOTHING_TO_CHECK = {
    "second_parser": "No figures in this PDF are on a page with a text layer.",
    "arithmetic": "Nothing to add up in this PDF: no totals, balance sheet or stated % changes.",
    "cross_table": "No figure in this PDF appears in more than one table.",
    "period_unit": "No tables with numbers in this PDF.",
}


def _reach(key: str, unit: str, n: int, total: int, found: bool) -> str:
    """One sentence on how far an agent reached in this PDF. It goes at the end of the card's
    description, which Step 1 shows under the agent's name, so the card says e.g. that the
    visual re-read looked at 153 of 228 figures, or that there were no totals to add up."""
    if unit == "figures":
        if n == 0 and not found:
            return _NOTHING_TO_CHECK.get(key, "Nothing to check in this PDF.")
        return f"Looked at {n:,} of {total:,} figures in this PDF."
    if unit == "pdf_pages":
        return f"Counted the numbers on {n:,} PDF page{'' if n == 1 else 's'}."
    if unit == "web_pages":
        return f"Checked every number on {n:,} generated page{'' if n == 1 else 's'}."
    return ""


def _agent_summary(schema: dict, issues: list[Issue], verified: dict[str, set[str]], checked: dict[str, set[str]],
                   page_counts: dict[str, tuple[str, int]], ran: dict[str, bool]) -> list[dict]:
    """Per agent: whether it ran, what it covered (`checked`, in `unit`: figures for the
    per-figure checks, PDF pages or generated web pages for the page checks), and what it found.
    An agent that ran also says how far it reached at the end of its `description`."""
    out = []
    total = len(_active(schema))
    for key, name, desc in AGENTS:
        mine = [i for i in issues if i.check == key]
        unit, n = page_counts.get(key, ("figures", len(checked.get(key, ()))))
        if key == "schema":
            unit, n = "documents", 1
        did_run = ran.get(key, True)
        if did_run and key != "schema":
            desc = f"{desc} {_reach(key, unit, n, total, bool(mine))}".strip()
        out.append({"key": key, "name": name, "description": desc, "ran": did_run,
                    "checked": n if did_run else 0, "unit": unit,
                    "confirmed": len(verified.get(key, ())),
                    "blocking": sum(1 for i in mine if i.severity == "blocking"),
                    "warnings": sum(1 for i in mine if i.severity == "warning")})
    return out


def _consensus(schema: dict, verified: dict[str, set[str]]) -> dict:
    """How many independent agents positively confirmed each figure — every extracted (active)
    figure, not just the numbers, so the buckets add up to the figures extracted. Only the four
    buckets Step 1 draws: a figure no agent confirmed is in "0" (shown as "not confirmed"),
    including one no confirming agent could look at (e.g. a period a reviewer typed in, which
    neither the source trace nor the visual re-read covers)."""
    counts = {"3+": 0, "2": 0, "1": 0, "0": 0}
    for f in _active(schema):
        n = sum(1 for k in CONFIRMING_AGENTS if f["id"] in verified.get(k, ()))
        counts["3+" if n >= 3 else str(n)] += 1
    return counts


def figure_states(active_fids: set[str], open_items: list[tuple[str | None, str, str]],
                  unconfirmed: list[str] | None = None, person_confirmed: set[str] = frozenset()) -> dict[str, Any]:
    """Step 1's numbers, all from one place: the items still open in the latest run, as they are
    now (a person's decision counts at once), and the figures still in the document.

    Each figure gets exactly one status: `need_attention` if any open item on it blocks,
    else `notes` if it only has open notes, else `passed` (a figure a person confirmed has no
    open items left, so it passes). The three add up to `figures`, however many checks
    flagged one figure.

    Items that aren't about a figure still in the document (a table's unit label, a page's
    number count, the web page, a flag on something marked "not a figure") are counted on
    their own, one per figure or item, as the review list shows them: `other_need_attention`
    and `other_notes`. `to_decide` is what the review list holds that blocks publishing:
    one per figure plus one per other item.

    `by_check` is each check's own open results (blocking / warnings), for the check cards.
    One figure flagged by two checks is one result on each card, so the cards count results,
    not figures.

    `not_confirmed` is how many figures still in the document no check confirmed (`unconfirmed`,
    from the run) and no person has confirmed either (`person_confirmed`): "every figure matches
    the PDF" is only true when it is 0 (None when the run didn't record it).

    `open_items`: (fid, check, severity) of every open item in the latest run."""
    blocking: set[str] = set()
    noted: set[str] = set()
    other_blocking: set[Any] = set()
    other_noted: set[Any] = set()
    by_check: dict[str, dict[str, int]] = {}
    for n, (fid, check, severity) in enumerate(open_items):
        c = by_check.setdefault(check, {"blocking": 0, "warnings": 0})
        c["blocking" if severity == "blocking" else "warnings"] += 1
        if about_figure(fid, active_fids):
            (blocking if severity == "blocking" else noted).add(fid)
        else:                                   # no figure, or one no longer in the document
            key = ("fig", fid) if fid else ("item", n)
            (other_blocking if severity == "blocking" else other_noted).add(key)
    noted -= blocking
    other_noted -= other_blocking
    return {"figures": len(active_fids), "passed": len(active_fids) - len(blocking) - len(noted),
            "need_attention": len(blocking), "notes": len(noted),
            "other_need_attention": len(other_blocking), "other_notes": len(other_noted),
            "to_decide": len(blocking) + len(other_blocking),
            "not_confirmed": None if unconfirmed is None else
            sum(1 for fid in unconfirmed if fid in active_fids and fid not in person_confirmed),
            "by_check": by_check}


def with_open_counts(agents: list[dict] | None, by_check: dict[str, dict[str, int]]) -> list[dict] | None:
    """The check cards with each one's blocking / warning counts taken from the items open
    now, so a card never still counts something a person has already decided."""
    if agents is None:
        return None
    return [{**a, **by_check.get(a["key"], {"blocking": 0, "warnings": 0})} for a in agents]


def figure_states_of(schema: dict, issues: list[Issue]) -> dict[str, Any]:
    """`figure_states` for a run's findings in memory (the pipeline, right after the checks)."""
    return figure_states({f["id"] for f in _active(schema)},
                         [(i.fid, i.check, i.severity) for i in issues if i.status == "open"])


def issue_key(check: str, page: int | None, bbox: list | None, message: str) -> str:
    import hashlib
    import json
    return hashlib.sha256(json.dumps([check, page, bbox, message]).encode()).hexdigest()[:24]


REVIEW_ONLY_KEYS = ("review", "ai_check")      # per-figure: people's and the AI's decisions


def checked_content_sha(schema: dict) -> str:
    """Hash of everything the checks read: the schema minus review decisions (a confirmed
    figure, an acknowledged note). Same hash + same rendered bundle = the checks would
    find exactly the same things again; only which of them are resolved can differ."""
    import hashlib
    import json
    figs = {k: {fk: fv for fk, fv in f.items() if fk not in REVIEW_ONLY_KEYS} for k, f in schema["figures"].items()}
    core = {**{k: v for k, v in schema.items() if k not in ("figures", "acknowledged")}, "figures": figs}
    return hashlib.sha256(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()


# Checks that each say "this one value may be misread". When several flag the same figure
# it is one decision for a person, so it's shown (and counted) once.
_SAME_VALUE_CHECKS = ("re_extraction", "low_confidence", "traceability")
_SAME_VALUE_LABEL = {"re_extraction": "independent re-reading", "low_confidence": "low reading confidence",
                     "traceability": "source trace"}


def merge_figure_duplicates(issues: list[Issue]) -> list[Issue]:
    """Fold open issues about the same figure from the value-reading checks into one, keeping
    the most informative (blocking first, then re-read > low confidence > trace) and noting
    which other checks agreed it needs a look."""
    groups: dict[tuple[str, str], list[Issue]] = {}
    for i in issues:
        if i.fid and i.check in _SAME_VALUE_CHECKS and i.status == "open":
            groups.setdefault(("fig", i.fid), []).append(i)
    drop: set[int] = set()
    for group in groups.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda i: (i.severity != "blocking", _SAME_VALUE_CHECKS.index(i.check)))
        keep, rest = group[0], group[1:]
        also = sorted({_SAME_VALUE_LABEL[r.check] for r in rest if r.check != keep.check})
        if also:
            keep.message = f"{keep.message} Also flagged by: {', '.join(also)}."
        keep.expected = keep.expected or next((r.expected for r in rest if r.expected), None)
        keep.actual = keep.actual or next((r.actual for r in rest if r.actual), None)
        drop.update(id(r) for r in rest)
    return [i for i in issues if id(i) not in drop]


def apply_reviews(issues: list[Issue], schema: dict) -> None:
    """A figure a person confirmed (at its current raw value) resolves that figure's
    issues from checks that compare against the PDF. Rendered-page and schema issues
    are platform faults and can never be waived by a reviewer."""
    acknowledged = schema.get("acknowledged", {})
    for i in issues:
        if i.check in ("rendered_page", "schema"):
            continue
        if not i.fid:
            # (also as approved before the check said where on the page it is: the same finding)
            if any(issue_key(i.check, i.page, box, i.message) in acknowledged for box in (i.bbox, None)):
                i.status, i.resolution = "resolved", "acknowledged"
            continue
        f = schema["figures"].get(i.fid)
        if f and reviewer_confirmed(f):
            i.status, i.resolution = "resolved", "confirmed"


def reviewer_confirmed(f: dict) -> bool:
    """A person confirmed (or corrected) this figure at its current value."""
    rv = f.get("review") or {}
    return rv.get("action") == "confirm" and rv.get("raw") == f.get("raw")


def summarize(schema: dict, issues: list[Issue]) -> dict[str, Any]:
    active = _active(schema)
    open_ = [i for i in issues if i.status == "open"]
    bad_fids = {i.fid for i in open_ if i.fid}
    return {
        "figures_checked": len(active),
        "passed": sum(1 for f in active if f["id"] not in bad_fids),
        "warnings": sum(1 for i in open_ if i.severity == "warning"),
        "blocking": sum(1 for i in open_ if i.severity == "blocking"),
        "resolved": sum(1 for i in issues if i.status == "resolved"),
        "by_check": {c: sum(1 for i in open_ if i.check == c) for c in sorted({i.check for i in issues})},
    }


def issue_dict(i: Issue) -> dict:
    return asdict(i)

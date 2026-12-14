"""Turn a sequence of words into text runs + figure tokens.

Invariant (enforced by `assert_no_loose_digits`): after tokenisation, *no* digit
survives in plain text. Every digit-bearing token becomes a figure (number, percent,
date, period or identifier) with its raw string and source bbox, so the rendered page
can only ever show digits that exist in the figure registry.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Literal

from app.extraction.dates import parse_date, parse_period
from app.extraction.numbers import has_digit, try_parse_number
from app.extraction.pdf import Word

FigKind = Literal["number", "percent", "bps", "multiple", "nil", "date", "period", "identifier"]

_TRAIL = ",;:.!?)"
_LEAD = "("
_CURRENCY_WORDS = {"₹", "Rs", "Rs.", "INR", "USD", "US$", "$", "€", "£", "EUR", "GBP"}
_UNIT_WORDS = {
    "crore": "crore", "crores": "crore", "cr": "crore", "cr.": "crore",
    "lakh": "lakh", "lakhs": "lakh", "lac": "lakh", "lacs": "lakh",
    "million": "million", "mn": "million", "mn.": "million", "billion": "billion", "bn": "billion",
    "thousand": "thousand",
}
_MONTH_WORD = re.compile(r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?,?$", re.I)


@dataclass
class Token:
    kind: FigKind
    raw: str                              # exact source characters (may span words)
    words: list[Word]
    parsed: object | None = None          # ParsedNumber | ParsedDate | Period
    unit_hint: str | None = None
    currency_hint: str | None = None
    raised: bool = False                  # a note's reference number set raised ("ARR" + "2"): Word.sup
    lowered: bool = False                 # ...or digits set lowered into a word ("tCO" + "2" + "e"): Word.sub
    note_number: bool = False             # a note's own number printed in brackets, opening the note ("(1)")

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (min(w.bbox[0] for w in self.words), min(w.bbox[1] for w in self.words),
                max(w.bbox[2] for w in self.words), max(w.bbox[3] for w in self.words))

    @property
    def source_bbox(self) -> tuple[float, float, float, float]:
        bs = [w.source_bbox for w in self.words]
        return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))

    @property
    def conf(self) -> float:
        return min(w.conf for w in self.words)


@dataclass
class Run:
    text: str | None = None
    token: Token | None = None


@dataclass
class Tokenized:
    runs: list[Run] = field(default_factory=list)

    def add_text(self, s: str) -> None:
        if self.runs and self.runs[-1].text is not None:
            self.runs[-1].text += s
        else:
            self.runs.append(Run(text=s))


def _split_punct(text: str) -> tuple[str, str, str]:
    """('(', '12.4%', ')') style split of leading/trailing punctuation that isn't part
    of the figure. Brackets are kept when they wrap a number (negative)."""
    core = text
    lead = trail = ""
    while core and core[-1] in _TRAIL:
        cand = core[:-1]
        if core[-1] == ")" and "(" in core:
            break
        if core[-1] == "." and try_parse_number(core) is not None and try_parse_number(cand) is None:
            break
        trail = core[-1] + trail
        core = cand
    while core and core[0] in _LEAD and ")" not in core:
        lead += core[0]
        core = core[1:]
    # a note's reference mark set against the value it refers from ("12,334#", "7.6*", "45^"):
    # the value is the figure, the mark its text, when the value reads as one and the whole doesn't
    k = len(core)
    whole = None
    while k > 1 and _after_value_mark(core[k - 1]):
        k -= 1
        if whole is None:
            whole = bool(try_parse_number(core) or parse_period(core) or parse_date(core))
            if whole:
                break
        if not core[k - 1].isspace() and (try_parse_number(core[:k]) or parse_period(core[:k])):
            trail = core[k:] + trail
            core = core[:k]
            break
    return lead, core, trail


def _after_value_mark(ch: str) -> bool:
    """A reference mark set against a value (by its Unicode category: other punctuation, or a
    symbol that is neither maths nor a currency: '#', '*', '^', '†', '§'), never a bracket, a dash,
    or a mark that quotes or joins words (a quote, an apostrophe, an ampersand, a slash: by its
    Unicode name, as layout._note_mark tells them). The caller splits marks off only where the
    whole doesn't read as a value and what is left of it, set against its last character, does
    ("12%#" keeps "12%", the percent, and "#" is its mark)."""
    return not ch.isalnum() and unicodedata.category(ch) in ("Po", "So", "Sk") \
        and not any(n in unicodedata.name(ch, "") for n in ("QUOTATION", "APOSTROPHE", "AMPERSAND", "SOLIDUS"))


def classify(raw: str, *, in_table_cell: bool = False, header: bool = False):
    """Return (kind, parsed) for a single digit-bearing (or nil) token."""
    if header:
        p = parse_period(raw)
        if p:
            return "period", p
    d = parse_date(raw)
    if d and not (try_parse_number(raw) and d.precision == "month"):
        return "date", d
    n = try_parse_number(raw)
    if n is not None:
        if n.kind == "nil" and not in_table_cell:
            return None, None
        return n.kind, n
    p = parse_period(raw)
    if p:
        return "period", p
    if has_digit(raw):
        return "identifier", None
    return None, None


YEAR_RANGE = re.compile(r"^(19|20)\d{2}\s?[-–]\s?((19|20)?\d{2})$")   # 2005-2018, 2024-25


def looks_numeric_unparsed(raw: str) -> bool:
    if YEAR_RANGE.match(raw.strip()):
        return False          # a span of years (a tenure, a financial year), not a garbled number
    return bool(re.match(r"^[(\-−–]?\d[\d,.\-–]*\)?%?$", raw)) and try_parse_number(raw) is None


# A note's number in brackets ("(1)", "(12)"), one or two digits
NOTE_NUMBER = re.compile(r"^\((\d{1,2})\)$")


def _unraised(words: list[Word]) -> tuple[list[Word], set[int]]:
    """Words with a note's reference number set raised in them (Word.sup: "ARR2", "HIGHLIGHTS1")
    cut into their pieces — the word before it, the raised number, any word after it — each piece
    after the first set against the one before with no space; the raised piece's sup covers it
    whole. Returns (words, indexes of the pieces glued to the word before)."""
    if not any(w.sup for w in words):
        return words, set()
    from dataclasses import replace
    out: list[Word] = []
    glued: set[int] = set()
    for w in words:
        if not w.sup:
            out.append(w)
            continue
        a, b, box = w.sup
        x0, y0, x1, y1 = w.bbox
        pieces = [(w.text[:a], (x0, y0, box[0], y1), ()), (w.text[a:b], box, (0, b - a, box)),
                  (w.text[b:], (box[2], y0, x1, y1), ())]
        first = True
        for text, bb, sup in pieces:
            if not text:
                continue
            if not first:
                glued.add(len(out))
            out.append(replace(w, text=text, bbox=bb, src=None, sup=sup, sub=w.sub and bool(sup)))
            first = False
    return out, glued


def tokenize(words: list[Word], *, table_cell: bool = False, header: bool = False,
             note_number: bool = False) -> Tokenized:
    """Tokenise words (already in reading order) into runs. With `note_number`, a first word that
    is a number in brackets ("(1)") is a note's number: the figure is the number, its brackets
    text — never a negative amount (the caller has told it opens a note). A note's reference
    number set raised (Word.sup) is a figure of its own, an identifier marked raised, set against
    the word it follows: "ARR" then "2", never the name "ARR2"."""
    out = Tokenized()
    words, glued = _unraised(words)
    i = 0
    n = len(words)
    if note_number and words and (m := NOTE_NUMBER.match(words[0].text)):
        out.add_text("(")
        tok = Token("number", m.group(1), [words[0]], try_parse_number(m.group(1)), note_number=True)  # type: ignore[arg-type]
        out.runs.append(Run(token=tok))
        out.add_text(")")
        i = 1
    while i < n:
        w = words[i]
        sep = " " if i > 0 and i not in glued else ""
        if w.sup:
            tok = Token("identifier", w.text, [w], None, raised=True, lowered=w.sub)
            out.add_text(sep)
            out.runs.append(Run(token=tok))
            i += 1
            continue
        # --- multi-word figures (longest match first) -------------------------------
        best = None
        for span in (4, 3, 2):
            if i + span > n:
                continue
            group = words[i:i + span]
            if not any(has_digit(g.text) for g in group) or any(g.sup for g in group) \
                    or any(k in glued for k in range(i + 1, i + span)):
                continue
            raw_full = " ".join(g.text for g in group)
            lead, core, trail = _split_punct(raw_full)
            kind = None
            if parse_period(core) and not try_parse_number(core):
                kind, parsed = "period", parse_period(core)
            elif (d := parse_date(core)) and not try_parse_number(core):
                kind, parsed = "date", d
            elif (num := try_parse_number(core)) and num.kind != "nil" and (" " in core):
                kind, parsed = num.kind, num
            if kind:
                best = (span, lead, core, trail, kind, parsed)
                break
        if best:
            span, lead, core, trail, kind, parsed = best
            out.add_text(sep + lead)
            tok = Token(kind, core, words[i:i + span], parsed)  # type: ignore[arg-type]
            _hints(tok, words, i, span)
            out.runs.append(Run(token=tok))
            if trail:
                out.add_text(trail)
            i += span
            continue
        # --- single word -----------------------------------------------------------
        lead, core, trail = _split_punct(w.text)
        kind, parsed = classify(core, in_table_cell=table_cell, header=header) if core else (None, None)
        if kind is None:
            out.add_text(sep + w.text)
        else:
            out.add_text(sep + lead)
            tok = Token(kind, core, [w], parsed)
            _hints(tok, words, i, 1)
            out.runs.append(Run(token=tok))
            if trail:
                out.add_text(trail)
        i += 1
    return out


def _hints(tok: Token, words: list[Word], i: int, span: int) -> None:
    if tok.kind not in ("number",):
        return
    if i > 0 and words[i - 1].text.strip("(") in _CURRENCY_WORDS:
        tok.currency_hint = words[i - 1].text.strip("(")
    nxt = words[i + span].text.lower().strip(",.;:)") if i + span < len(words) else ""
    if nxt in _UNIT_WORDS:
        tok.unit_hint = _UNIT_WORDS[nxt]


def assert_no_loose_digits(t: Tokenized) -> None:
    for r in t.runs:
        if r.text is not None and has_digit(r.text):
            raise AssertionError(f"digit leaked into plain text: {r.text!r}")


_UNIT_RE = re.compile(
    r"(?P<cur>₹|Rs\.?|INR|US\$|USD|\$|€|EUR|£|GBP)?\s*(?:in\s+)?(?P<cur2>₹|Rs\.?|INR|US\$|USD|\$|€|EUR|£|GBP)?\s*"
    r"(?P<unit>crores?|cr\.?|lakhs?|lacs?|millions?|mn|billions?|bn|thousands?|'000)\b", re.I)
CURRENCY_CODES = {"₹": "INR", "rs": "INR", "rs.": "INR", "inr": "INR", "us$": "USD", "usd": "USD", "$": "USD",
                  "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP"}
UNIT_CANON = {"crore": "crore", "crores": "crore", "cr": "crore", "cr.": "crore", "lakh": "lakh",
              "lakhs": "lakh", "lac": "lakh", "lacs": "lakh", "million": "million", "millions": "million",
              "mn": "million", "billion": "billion", "billions": "billion", "bn": "billion",
              "thousand": "thousand", "thousands": "thousand", "'000": "thousand"}


def detect_unit(text: str) -> tuple[str | None, str | None]:
    """('crore', 'INR') from captions like '(₹ in crore, except per share data)'."""
    m = _UNIT_RE.search(text)
    if not m:
        return None, None
    cur = m["cur"] or m["cur2"]
    return UNIT_CANON[m["unit"].lower()], CURRENCY_CODES.get(cur.lower()) if cur else None


# Active ISO 4217 currency codes: what a report's "Currency" field may hold.
ISO_CURRENCIES = frozenset("""
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD
CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD
GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT
LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR
NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SLL SOS SRD
SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UZS VES VND VUV WST XAF XCD
XCG XOF XPF YER ZAR ZMW ZWG ZWL
""".split())

# A reporting unit as a person types it: an optional currency (sign or code), an optional "in",
# then the scale, and nothing else ("₹ crore", "Rs. in lakhs", "USD million"; not "ghy crore").
_UNIT_FIELD_RE = re.compile(
    r"\s*(?:(?P<cur>₹|Rs\.?|US\$|\$|€|£|[A-Za-z]{3})\s*)?(?:in\s+)?"
    r"(?P<unit>crores?|cr\.?|lakhs?|lacs?|millions?|mn|billions?|bn|thousands?|'000)\s*", re.I)


def parse_reporting_unit(text: str) -> tuple[str, str | None] | None:
    """('crore', 'INR') for a whole reporting-unit field like '₹ crore'; None when the field
    is anything else (a stray word, a typo, an unknown currency)."""
    m = _UNIT_FIELD_RE.fullmatch(text or "")
    if not m:
        return None
    cur = m["cur"]
    code = None
    if cur:
        code = CURRENCY_CODES.get(cur.lower()) or (cur.upper() if cur.upper() in ISO_CURRENCIES else None)
        if code is None:
            return None
    return UNIT_CANON[m["unit"].lower()], code


def all_units_mentioned(text: str) -> set[str]:
    return {UNIT_CANON[m["unit"].lower()] for m in _UNIT_RE.finditer(text)}

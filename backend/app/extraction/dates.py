"""Date and reporting-period parsing.

Dates keep the raw string and get an ISO form. Numeric dates are read day-first
(Indian/UK convention) unless the report says otherwise; a numeric date where both
readings are valid and differ is flagged `ambiguous` rather than guessed silently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date
from typing import Literal

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"], start=1)}
MONTHS |= {k[:3]: v for k, v in list(MONTHS.items())}
MONTHS["sept"] = 9

_MON = r"(?P<mon>Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
_DAY = r"(?P<day>\d{1,2})(?:st|nd|rd|th)?"
_YEAR = r"(?P<year>\d{4}|\d{2})"

_PATTERNS = [
    ("numeric", re.compile(r"^(?P<a>\d{1,2})[./-](?P<b>\d{1,2})[./-](?P<year>\d{4}|\d{2})$")),
    ("iso", re.compile(r"^(?P<year>\d{4})-(?P<mon>\d{2})-(?P<day>\d{2})$")),
    ("dmy", re.compile(rf"^{_DAY}[\s-]{_MON}[\s,-]*{_YEAR}$", re.I)),
    ("mdy", re.compile(rf"^{_MON}\s{_DAY},?\s{_YEAR}$", re.I)),
    ("my", re.compile(rf"^{_MON}[\s'-]*{_YEAR}$", re.I)),
]


@dataclass(frozen=True)
class ParsedDate:
    raw: str
    iso: str                          # YYYY-MM-DD, or YYYY-MM for month-only
    precision: Literal["day", "month"]
    ambiguous: bool = False


def _year(y: str) -> int:
    n = int(y)
    return n if len(y) == 4 else 2000 + n


def parse_date(raw: str, *, day_first: bool = True) -> ParsedDate | None:
    s = raw.strip().rstrip(",")
    for kind, pat in _PATTERNS:
        m = pat.match(s)
        if not m:
            continue
        try:
            if kind == "numeric":
                a, b, y = int(m["a"]), int(m["b"]), _year(m["year"])
                d1 = _mk(y, b, a) if day_first else _mk(y, a, b)
                d2 = _mk(y, a, b) if day_first else _mk(y, b, a)
                if d1 is None:
                    if d2 is None:
                        return None
                    return ParsedDate(raw, d2.isoformat(), "day", ambiguous=True)
                return ParsedDate(raw, d1.isoformat(), "day", ambiguous=d2 is not None and d2 != d1)
            if kind == "iso":
                d = _mk(int(m["year"]), int(m["mon"]), int(m["day"]))
                return ParsedDate(raw, d.isoformat(), "day") if d else None
            key = m["mon"].lower().rstrip(".")
            mon = MONTHS.get(key) or MONTHS[key[:3]]
            if kind == "my":
                return ParsedDate(raw, f"{_year(m['year']):04d}-{mon:02d}", "month")
            d = _mk(_year(m["year"]), mon, int(m["day"]))
            return ParsedDate(raw, d.isoformat(), "day") if d else None
        except (KeyError, ValueError):
            return None
    return None


def _mk(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


# --------------------------------------------------------------------------- periods

PeriodType = Literal["quarter", "half", "nine_months", "year", "as_at"]   # as_at = balance-sheet date


@dataclass(frozen=True)
class Period:
    raw: str
    type: PeriodType
    fiscal_year: int | None           # FY ending year, e.g. FY26 / FY2025-26 -> 2026
    number: int | None = None         # quarter or half number
    end_date: str | None = None       # ISO, when the header states it

    @property
    def key(self) -> str:
        if self.end_date and self.fiscal_year is None:
            return f"{self.type}@{self.end_date}"
        n = f"{self.number}" if self.number else ""
        return f"{self.type}{n}:FY{self.fiscal_year}"

    def as_json(self) -> dict:
        return {"raw": self.raw, "type": self.type, "fiscal_year": self.fiscal_year,
                "number": self.number, "end_date": self.end_date, "key": self.key}


# --------------------------------------------------------------------------- fiscal years
#
# One convention everywhere (the upload form, stored reports, URLs, table headers, the
# upload auto-fill): a fiscal year is known by the year it ends. FY2025-26, FY26, FY'26,
# 2025-26 and 2026 are all 2026. How the company writes it is kept beside it as a label.

YEAR_MIN, YEAR_MAX = 1990, 2100
_FULL_WIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")


def end_year(start: str, end: str | None = None) -> int:
    """The year a fiscal year ends: '2026' -> 2026, '26' -> 2026, ('2025', '26') -> 2026,
    ('2024', '2025') -> 2025, ('1999', '00') -> 2000."""
    s = int(start) if len(start) == 4 else 2000 + int(start)
    if not end:
        return s
    if len(end) == 4:
        return int(end)
    e = s // 100 * 100 + int(end)
    return e + 100 if e < s else e


def fiscal_year_of(label: str) -> int:
    """The year in a year label: '26', "'26", '2025', '2025-26', '2024-2025', '24-25'."""
    s = re.sub(r"\s", "", label.translate(_FULL_WIDTH_DIGITS)).replace("’", "'").lstrip("'")
    parts = re.split(r"[-–/]", s)
    return end_year(parts[0], parts[1] if len(parts) > 1 and parts[1] else None)


_fy = fiscal_year_of


class FiscalYearError(ValueError):
    """Why some text isn't a fiscal year, in words that can be shown next to the field."""


@dataclass(frozen=True)
class FiscalYear:
    year: int          # the year it ends
    label: str         # as the company writes it: "FY2025-26", "FY26", "FY'26", "2025-26", "FY2026"


_YEAR_TEXT = re.compile(
    r"(?P<prefix>F\.?\s?Y\.?|fiscal(?: year)?|financial year)?\s?(?P<apos>')?"
    r"(?P<a>\d{4}|\d{2})(?:-(?P<b>\d{4}|\d{2}))?", re.I)
_PERIOD_TYPED = re.compile(r"(?P<p>Q[1-4]|H[12]|9\s?M|[1-4]Q)\s?-?\s?(?P<rest>.*)", re.I)
_PERIOD_NAME = {"9M": "Nine months"}


def parse_fiscal_year(text: object) -> FiscalYear:
    """Read a fiscal year the way people write it, or say plainly why it can't be read.

    Accepted: 2026, FY2026, FY 2026, fy2026, FY26, FY'26, F.Y. 2025-26, FY2025-26, FY2025–26,
    FY2025-2026, 2025-26, 2025-2026, fiscal 2025, fiscal year 2025-26 (spaces around it and
    full-width digits are fine). A bare four-digit year is labelled the way pages always have
    been: 2026 -> "FY2026". Raises FiscalYearError with a message for the form."""
    s = "" if text is None or isinstance(text, bool) else str(text)
    s = s.translate(_FULL_WIDTH_DIGITS).replace("’", "'").replace("‘", "'")
    s = re.sub(r"\s*[-–—‒−/]\s*", "-", " ".join(s.split()))
    if not s:
        raise FiscalYearError("Enter the fiscal year, like 2026 or FY2025-26.")
    m = _YEAR_TEXT.fullmatch(s)
    if not m:
        if p := _PERIOD_TYPED.fullmatch(s):             # "Q3 2025", "Q2 FY26", "3Q25"
            per = re.sub(r"\s", "", p["p"]).upper()
            per = "Q" + per[0] if per.endswith("Q") else per
            rest = p["rest"]
            try:                                         # "3Q25": a two-digit year is FY25
                like = parse_fiscal_year(f"FY{rest}" if re.fullmatch(r"'?\d{2}", rest) else rest).label if rest else "FY26"
            except FiscalYearError:
                like = "FY26"
            raise FiscalYearError(f"Enter only the year here, like {like}, and choose {_PERIOD_NAME.get(per, per)} under Period.")
        raise FiscalYearError("Enter a year like 2026 or FY2025-26.")
    prefix, apos, a, b = m["prefix"], m["apos"], m["a"], m["b"]
    if apos and not (prefix and len(a) == 2 and not b):
        raise FiscalYearError("Enter a year like 2026 or FY2025-26.")
    if not prefix and len(a) == 2 and not b:
        raise FiscalYearError(f"Enter the full year, like 20{a}, or write it as FY{a}.")
    if b and len(a) == 2:
        raise FiscalYearError(f"Enter it like FY20{a}-{b[-2:]}.")
    year = end_year(a, b)
    if b and year != int(a) + 1:
        raise FiscalYearError(f"{a}-{b} isn't one fiscal year. Enter it like FY{a}-{(int(a) + 1) % 100:02d}.")
    if not YEAR_MIN <= year <= YEAR_MAX:
        raise FiscalYearError(f"Enter a year between {YEAR_MIN} and {YEAR_MAX}.")
    if b:
        label = f"{'FY' if prefix else ''}{a}-{b[-2:]}"
    elif len(a) == 2:
        label = f"FY{apos or ''}{a}"
    else:
        label = f"FY{a}"
    return FiscalYear(year, label)


_FYNUM = r"(?:FY|F\.Y\.?)\s?'?(?P<fy>\d{4}\s?[-/]\s?\d{2,4}|\d{2,4})"
_PERIOD_PATTERNS: list[tuple[PeriodType, re.Pattern[str]]] = [
    ("quarter", re.compile(rf"^Q(?P<n>[1-4])\s?[-']?\s?{_FYNUM}$", re.I)),
    ("half", re.compile(rf"^H(?P<n>[12])\s?[-']?\s?{_FYNUM}$", re.I)),
    ("nine_months", re.compile(rf"^9\s?M\s?[-']?\s?{_FYNUM}$", re.I)),
    ("year", re.compile(rf"^{_FYNUM}$", re.I)),
]
_LENGTH = (r"(?P<what>quarter|three months|3 months|half[- ]year|six months|6 months|nine months|9 months|year"
           r"|twelve months|12 months)")
_ENDED = re.compile(rf"^{_LENGTH}\s+ended\s+(?:on\s+)?(?P<date>.+)$", re.I)
_WHAT = {"quarter": "quarter", "three months": "quarter", "3 months": "quarter",
         "half-year": "half", "half year": "half", "six months": "half", "6 months": "half",
         "nine months": "nine_months", "9 months": "nine_months", "year": "year",
         "twelve months": "year", "12 months": "year"}


def parse_period(raw: str) -> Period | None:
    s = " ".join(raw.split())
    for ptype, pat in _PERIOD_PATTERNS:
        m = pat.match(s)
        if m:
            n = m.groupdict().get("n")
            return Period(raw, ptype, _fy(m["fy"]), int(n) if n else None)
    m = _ENDED.match(s)
    if m:
        d = parse_date(m["date"])
        if d and d.precision == "day":
            return Period(raw, _WHAT[m["what"].lower()], None, None, d.iso)  # type: ignore[arg-type]
    return None


def parse_as_at(label: str) -> Period | None:
    """'As at 30.09.2025' or a bare date column header -> point-in-time period."""
    core = re.sub(r"^as\s+(at|on)\s+", "", label.strip(), flags=re.I)
    d = parse_date(core)
    if d and d.precision == "day":
        return Period(label, "as_at", None, None, d.iso)
    return None


# A table's column header says its period in a phrase, "3 Months ended 30.09.2026" or "As at
# 31.03.2026", with words before it telling the columns apart ("Corresponding 3 Months ended
# 30.09.2025", "Preceding …") and notes in brackets around it: the audit status after it
# ("(Unaudited)"), the table's unit line set on the header's first line ("(₹ in Crores)"). The
# period is the phrase, wherever it starts. parse_period stays a reading of a whole token: a
# sentence in running text that says "... the year ended 31 March 2026 ..." is no period figure.
_ENDED_IN = re.compile(rf"\b{_LENGTH}\s+ended\s+(?:on\s+)?(?P<date>.+)$", re.I)
_AS_AT_IN = re.compile(r"\bas\s+(?:at|on)\s+(?P<date>.+)$", re.I)
_NOTE_BEFORE = re.compile(r"^\([^()]*\)\s*")
_NOTE_AFTER = re.compile(r"\s*\([^()]*\)$")


def header_notes(label: str) -> tuple[list[str], str, list[str]]:
    """A column header's notes in brackets set before its words, the words, and the notes after:
    '(₹ in Crores) Twelve Months ended 31.03.2026 (Audited)' -> (['(₹ in Crores)'],
    'Twelve Months ended 31.03.2026', ['(Audited)']). A header that is all brackets keeps them
    as its words."""
    s = " ".join(label.split())
    before: list[str] = []
    while (m := _NOTE_BEFORE.match(s)) and m.end() < len(s):
        before.append(m.group().strip())
        s = s[m.end():]
    after: list[str] = []
    while (m := _NOTE_AFTER.search(s)) and m.start() > 0:
        after.insert(0, m.group().strip())
        s = s[:m.start()]
    return before, s, after


def parse_column_period(label: str) -> Period | None:
    """The period a table's column header names: its "<length> ended <date>" or "as at <date>"
    phrase, whatever words come before it, its bracketed notes set aside. A header that is a
    period token on its own ("Q2 FY27", "FY2025-26", "30.09.2025") reads as parse_period /
    parse_as_at read it. The period's raw text is the whole header."""
    s = header_notes(label)[1]
    if not s:
        return None
    p = parse_period(s) or parse_as_at(s)
    if p is None and (m := _ENDED_IN.search(s)):
        d = parse_date(m["date"])
        if d and d.precision == "day":
            p = Period(s, _WHAT[m["what"].lower()], None, None, d.iso)  # type: ignore[arg-type]
    if p is None and (m := _AS_AT_IN.search(s)):
        d = parse_date(m["date"])
        if d and d.precision == "day":
            p = Period(s, "as_at", None, None, d.iso)
    return replace(p, raw=label) if p else None


def is_change_header(label: str) -> str | None:
    """Return 'yoy' | 'qoq' | 'change' for growth columns, else None."""
    s = label.lower()
    if "yoy" in s or "y-o-y" in s or "y-o-y" in s or "year on year" in s:
        return "yoy"
    if "qoq" in s or "q-o-q" in s or "sequential" in s or "quarter on quarter" in s:
        return "qoq"
    if "% change" in s or "growth" in s or s.strip() in ("change", "% chg", "chg %", "var %", "% var"):
        return "change"
    return None

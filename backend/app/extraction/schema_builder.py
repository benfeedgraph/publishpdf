"""Build the report schema document from a PDF.

Figures flow  extraction -> registry -> schema -> page  unchanged. Blocks reference
figures by id; the value exists in exactly one place (`figures[fid]`).
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
import unicodedata
from datetime import datetime, timezone
from typing import Any

import pymupdf

from app.extraction import classify, layout, noise, page_titles
from app.extraction.dates import ParsedDate, Period, header_notes, parse_column_period, parse_period
from app.extraction.numbers import ParsedNumber, has_digit
from app.extraction.pdf import PAGE_SIZED, PageData, Word, direction_mark
from app.extraction.tokens import (
    NOTE_NUMBER,
    Token,
    Tokenized,
    all_units_mentioned,
    assert_no_loose_digits,
    detect_unit,
    tokenize,
)

PIPELINE_VERSION = "1.0.0"
SCHEMA_VERSION = "1.0"

REPORT_TYPES = ("quarterly_results", "investor_presentation", "annual_report", "other")


def _r(v: float) -> float:
    return round(v, 2)


def _bbox(b) -> list[float]:
    return [_r(b[0]), _r(b[1]), _r(b[2]), _r(b[3])]


class Builder:
    def __init__(self, metadata: dict[str, Any], pages: list[PageData]):
        self.meta = metadata
        self.pages = {p.number: p for p in pages}
        self.figures: dict[str, dict] = {}
        self._counter: dict[int, int] = {}
        self.section_units: list[str] = []
        # how the document's running text is set (most of its letters): a passage set bold or italic
        # against it is marked so, whole; None when there is no text layer to tell
        styled = [w for p in pages if p.method == "text_layer" for w in p.words]
        n = sum(len(w.text) for w in styled)
        self.body_style = (2 * sum(len(w.text) for w in styled if w.style[0]) > n,
                           2 * sum(len(w.text) for w in styled if w.style[1]) > n) if n else None
        # the colour of the running text: the colour most of the document's letters are set in
        tally: dict[int, int] = {}
        for w in styled:
            tally[w.style[2]] = tally.get(w.style[2], 0) + len(w.text)
        self.body_color = max(tally.items(), key=lambda kv: kv[1])[0] if tally else 0

    # ------------------------------------------------------------------ figures

    def _new_fid(self, page: int) -> str:
        self._counter[page] = self._counter.get(page, 0) + 1
        return f"p{page}f{self._counter[page]}"

    def figure(self, tok: Token, page: int, *, section_id: str, table_id: str | None = None,
               row_label: str | None = None, col_label: str | None = None, period: Period | None = None,
               unit: str | None = None, currency: str | None = None, role: str = "text") -> str:
        fid = self._new_fid(page)
        method = self.pages[page].method
        entry: dict[str, Any] = {
            "id": fid,
            "kind": tok.kind,
            "raw": tok.raw.strip(),
            "value": None,
            "iso": None,
            "unit": None,
            "currency": None,
            "period": period.as_json() if period else None,
            "row_label": row_label,
            "col_label": col_label,
            "table_id": table_id,
            "section_id": section_id,
            "role": role,
            "source": {"page": page, "bbox": _bbox(tok.source_bbox),
                       # a value printed up or down the page (a bar label): the way its line runs
                       **({"turn": list(next(w.turn_dir for w in tok.words if w.turn_dir))}
                          if any(getattr(w, "turn_dir", ()) for w in tok.words) else {})},
            "method": method,
            "confidence": round(tok.conf, 3),
            "status": "active",
            "review": None,
            # a note's reference number set raised in the PDF ("ARR" + "2"): the page sets it raised
            # (digits set lowered into a word, "tCO" + "2" + "e": the page sets them lowered)
            **({"sub": True} if tok.lowered else {"sup": True} if tok.raised else {}),
            # a note's own number printed in brackets ("(1)" opening the note): the number, its brackets text
            **({"note_number": True} if tok.note_number else {}),
        }
        p = tok.parsed
        if isinstance(p, ParsedNumber):
            entry["value"] = p.value_str
            entry["negative"] = p.negative
            entry["grouping"] = p.grouping
            if p.kind in ("number", "nil"):
                entry["unit"] = tok.unit_hint or unit
                cur = currency
                if tok.currency_hint or p.currency_symbol:
                    from app.extraction.tokens import CURRENCY_CODES
                    sym = (tok.currency_hint or p.currency_symbol or "").lower()
                    cur = CURRENCY_CODES.get(sym, cur)
                entry["currency"] = cur
            elif p.kind == "percent":
                entry["unit"] = "percent"
            elif p.kind == "bps":
                entry["unit"] = "bps"
            elif p.kind == "multiple":
                entry["unit"] = "x"
        elif isinstance(p, ParsedDate):
            entry["iso"] = p.iso
            entry["precision"] = p.precision
            entry["ambiguous"] = p.ambiguous
        elif isinstance(p, Period):
            entry["iso"] = p.end_date
            entry["period"] = p.as_json()
        elif role == "cell":
            from app.extraction.tokens import looks_numeric_unparsed
            if looks_numeric_unparsed(tok.raw):
                entry["unparsed_numeric"] = True     # e.g. OCR read '55-00' — needs human check
        # A figure whose words wrap onto another line keeps one box per line, so it can
        # be re-read visually line by line.
        if len(tok.words) > 1:
            lines: list[list] = []
            for w in tok.words:
                b = w.source_bbox
                if lines and abs(((b[1] + b[3]) / 2) - ((lines[-1][1] + lines[-1][3]) / 2)) < (b[3] - b[1]) * 0.6:
                    lb = lines[-1]
                    lines[-1] = [min(lb[0], b[0]), min(lb[1], b[1]), max(lb[2], b[2]), max(lb[3], b[3])]
                else:
                    lines.append(list(b))
            if len(lines) > 1:
                entry["source"]["parts"] = [_bbox(b) for b in lines]
        self.figures[fid] = entry
        return fid

    def runs(self, t: Tokenized, page: int, **kw) -> list[dict]:
        assert_no_loose_digits(t)
        out = []
        for r in t.runs:
            if r.token is not None:
                out.append({"f": self.figure(r.token, page, **kw)})
            elif r.text:
                out.append({"t": r.text})
        return out

    # ------------------------------------------------------------------ blocks

    def emphasised_runs(self, words: list[Word], page: int, *, tok: dict | None = None, emphasis: bool = True,
                        colour: bool | None = None, **kw) -> list[dict]:
        """Runs of a passage, each word group set apart as the PDF sets it: "b" for bold and "i"
        for italic against the passage or the document's running text (a bold phrase in a plain
        sentence; a bold point on a page of plain points), "em" for a colour of its own against the
        passage ("up 19%" in blue in black text). The text is the same as unmarked runs give: only
        cut where the type changes. A direction mark (▲ ▼ →) printed in a colour of its own keeps
        that colour ("c", as #rrggbb): green up, red down, as the PDF says it; so do words set in a
        colour of their own against the document's running text ("em" with "c"). `emphasis=False`
        marks only the PDF's bold and direction marks (headings, tiles, table cells); `colour=True`
        marks the words in a colour of their own as well (a table's cells: a statement's current-year
        column set in blue); `tok` is passed on to the tokeniser."""
        tok = tok or {}
        colour = emphasis if colour is None else colour

        def weight(attr) -> dict:
            out: dict = {}
            for w in words:
                out[attr(w)] = out.get(attr(w), 0) + len(w.text)
            return out
        if not words:
            return []
        # set apart from the passage or from the document's running text, either way: a bold phrase
        # in a plain sentence, and a bold point on a page of plain points
        _doc_bold, doc_italic = self.body_style or (True, True)
        own_italic = doc_italic and max(weight(lambda w: w.style[1]).items(), key=lambda kv: kv[1])[0]
        own_color = max(weight(lambda w: w.style[2]).items(), key=lambda kv: kv[1])[0]

        def own_colour(color: int) -> bool:
            # a colour of its own against the document's running text ("19%" in blue in black
            # text, a title line in yellow): clearly another colour (summed RGB distance over 90
            # of 765, past anti-aliasing and near-black vs black) and not a neutral black, grey or
            # white (channels within 32 of each other): the site draws its own neutral text
            # shades, and white text is set on a fill the web page doesn't carry
            rgb = [(color >> k) & 0xFF for k in (16, 8, 0)]
            body = [(self.body_color >> k) & 0xFF for k in (16, 8, 0)]
            return max(rgb) - min(rgb) > 32 and sum(abs(a - b) for a, b in zip(rgb, body)) > 90

        def marks(w: Word) -> dict:
            bold, italic, color = w.style
            if w.text and all(direction_mark(ch) for ch in w.text):
                return {"c": f"#{color:06x}"} if color not in (0, 0xFFFFFF) else {}
            if not any(ch.isalnum() for ch in w.text):
                return {}                                  # a mark or a bracket carries no emphasis
            # a word is bold exactly where the PDF sets it bold (a table cell's too), so the web page
            # shows the PDF's weight and never one of its own
            m = {"b": True} if bold else {}
            if not emphasis:
                # (a table cell: only a colour of its own against the running text, which the site
                # shows in a readable shade of it; never one the cell merely differs from its row in)
                if colour and own_colour(color):
                    m.update({"em": True, "c": f"#{color:06x}"})
                return m
            if italic and not own_italic:
                m["i"] = True
            if color != own_color and color not in (0, 0xFFFFFF) or own_colour(color):
                m["em"] = True
                if own_colour(color):
                    m["c"] = f"#{color:06x}"       # the site shows it in a readable shade of it
            return m
        groups: list[tuple[dict, list[Word]]] = []
        for w in words:
            m = marks(w)
            if not any(ch.isalnum() for ch in w.text) and "c" not in m and groups:
                # punctuation stays with the word before it (in its colour, but not a direction mark's)
                m = {k: v for k, v in groups[-1][0].items()
                     if k not in ("c", "em") or ("em" in groups[-1][0] and own_colour(w.style[2]))}
            if groups and groups[-1][0] == m:
                groups[-1][1].append(w)
            else:
                groups.append((m, [w]))
        # (a passage opened by a note's number in brackets, set a tab before its first word — wider
        # than a word space, half the type size or more: "(1)" | "The Group's corporate strategy …" —
        # numbers its note: the number is no negative amount)
        note = len(words) > 1 and bool(NOTE_NUMBER.match(words[0].text)) and words[1].text[:1].isalpha() \
            and words[1].bbox[0] - words[0].bbox[2] >= 0.5 * (words[0].size or words[0].h)
        if len(groups) == 1 and not groups[0][0]:
            return self.runs(tokenize(words, note_number=note, **tok), page, **kw)
        out: list[dict] = []
        for k, (m, ws) in enumerate(groups):
            rs = self.runs(tokenize(ws, note_number=note and k == 0, **tok), page, **kw)
            if k and rs:
                out.append({"t": " "})                 # the space between two groups carries no emphasis
            out.extend({**r, **m} for r in rs)
        merged: list[dict] = []                        # text runs set alike, one after another, as one
        for r in out:
            if "t" in r and merged and "t" in merged[-1] and {k: v for k, v in r.items() if k != "t"} == \
                    {k: v for k, v in merged[-1].items() if k != "t"}:
                merged[-1] = {**merged[-1], "t": merged[-1]["t"] + r["t"]}
            else:
                merged.append(r)
        return merged

    def text_block(self, el: layout.TextEl, page: int, section_id: str, bid: str) -> dict:
        words: list[Word] = []
        for ln in el.lines:
            words.extend(ln)
        runs = self.emphasised_runs(words, page, section_id=section_id)
        return {"id": bid, "type": "paragraph", "runs": runs,
                "source": {"page": page, "bbox": _bbox(el.bbox)},
                **({"list": el.list_level} if el.list_level is not None else {}),
                **({"numbered": True} if el.numbered else {})}

    def note_block(self, el: layout.TextEl, page: int, section_id: str, bid: str) -> dict:
        """A source line or footnote ("*Financial Year: Apr-Mar  Source: IMF WEO"): a paragraph
        marked as a note, its lines kept as the PDF sets them ("CY: …" over "LY: …"), never run
        together, never a list item. In a note set as a paragraph (NOTE_PARA_LINES lines or more),
        a line the note only wraps onto — the line above runs to the note's right edge, mid-sentence,
        its next word no longer fitting (layout.ends_short) — goes on after a space, as a
        paragraph's would: a note running over several lines reads as one text."""
        runs: list[dict] = []
        for k, (ln, sep) in enumerate(zip(el.lines, note_separators(el.lines, el.size or 10.0))):
            runs += ([{"t": sep}] if k else []) + self.emphasised_runs(list(ln), page, section_id=section_id)
        return {"id": bid, "type": "paragraph", "runs": runs, "footnote": True,
                "source": {"page": page, "bbox": _bbox(el.bbox)}}

    def table_block(self, el: layout.TableEl, page: int, section_id: str, bid: str) -> dict:
        caption_text = " ".join(w.text for w in el.caption_words)
        unit, currency = detect_unit(caption_text)
        if caption_text:
            self.section_units.append(caption_text)
        ncols = len(el.anchors)
        col_labels = [" ".join(w.text for w in el.header_label_words[c]) for c in range(ncols)]
        if not unit:
            unit, currency, note = header_unit(col_labels)
            if note:
                self.section_units.append(note)
        unit_source = "caption" if unit else "report_metadata"
        if not unit:
            unit = self.meta["reporting_unit_canonical"]
        if not currency:
            currency = self.meta["currency"]
        col_periods = [_period_from_label(lbl) for lbl in col_labels]
        header_rows = []
        for hr in el.header_rows:
            cells = []
            for cell in hr:
                # a column's name printed over several lines keeps its lines ("3 Months" / "ended" /
                # "30.09.2026" / "(Unaudited)"): the web cell breaks where the PDF does, so its column
                # is as narrow as the PDF's, not as wide as the name run into one line
                runs: list[dict] = []
                for k, ln in enumerate(_printed_lines(cell.words)):
                    runs += ([{"t": "\n"}] if k else []) + self.emphasised_runs(
                        ln, page, tok={"header": True}, emphasis=False, colour=True, section_id=section_id, table_id=bid, role="header")
                cells.append({"colspan": cell.colspan, "runs": runs})
            header_rows.append(cells)
        caption = self.runs(tokenize(el.caption_words), page, section_id=section_id, table_id=bid,
                            role="caption") if el.caption_words else []
        corner = self.emphasised_runs(el.corner_words, page, tok={"header": True}, emphasis=False, colour=True, section_id=section_id, table_id=bid,
                           role="header") if el.corner_words else []
        rows = []
        for i, (label_words, cells) in enumerate(el.rows):
            label_text = " ".join(w.text for w in label_words)
            row_unit, row_cur = _row_unit(label_text, unit, currency)
            label_runs = self.emphasised_runs(label_words, page, emphasis=False, colour=True, section_id=section_id, table_id=bid,
                                   role="row_label") if label_words else []
            out_cells = []
            for c in range(ncols):
                cw = cells[c]
                if not cw:
                    out_cells.append({"runs": []})
                    continue
                change = _change_kind(col_labels[c])
                runs = self.emphasised_runs(cw, page, tok={"table_cell": True}, emphasis=False, colour=True,
                                            section_id=section_id, table_id=bid,
                                            row_label=label_text, col_label=col_labels[c] or None,
                                            period=col_periods[c], unit=row_unit, currency=row_cur, role="cell")
                for r in runs:
                    if "f" in r and change:
                        self.figures[r["f"]]["change"] = change
                out_cells.append({"runs": runs})
            rows.append({"label": label_runs, "label_text": label_text, "cells": out_cells,
                         **({"group_start": True} if i in el.group_starts else {}),
                         **({"title": True} if _numbered_title_words(label_words) else {}),
                         # (a row named by a picture, a brand's logo in a ruled grid: its cell's box)
                         **({"picture": _bbox(el.row_pictures[i])} if i < len(el.row_pictures) else {})})
        # (a table whose rows are mostly numbered titles is a numbered list of items, not one whose
        # notes are titled inside it)
        if 2 * sum(1 for r in rows if r.get("title")) > len(rows):
            for r in rows:
                r.pop("title", None)
        # rows named together by a box set beside them (a table drawn as boxes): the group's name,
        # on its first row, spans its rows; the rows under it are marked as covered
        for start, span, gw in el.row_groups:
            gtext = " ".join(w.text for w in gw)
            rows[start]["group"] = {"runs": self.emphasised_runs(gw, page, emphasis=False, colour=True, section_id=section_id, table_id=bid,
                                                       role="row_label"), "rowspan": span, "text": gtext}
            for k in range(start + 1, start + span):
                rows[k]["in_group"] = True
        # With no unit line of its own, a table takes the report's unit and currency only when it
        # holds money amounts. Its values all percentages, basis points or multiples ("▲ 16%"):
        # its unit is theirs, and no currency.
        kinds = {self.figures[r["f"]]["kind"] for row in rows for cell in row["cells"] for r in cell["runs"] if "f" in r}
        if unit_source == "report_metadata" and kinds - {"nil"} and kinds <= {"percent", "bps", "multiple", "nil"}:
            own = sorted({self.figures[r["f"]]["unit"] for row in rows for cell in row["cells"] for r in cell["runs"]
                          if "f" in r and self.figures[r["f"]]["kind"] != "nil"})
            unit, currency, unit_source = "/".join(own), "", "values"
        return {
            "id": bid, "type": "table", "caption": caption, "unit": unit, "unit_source": unit_source,
            "currency": currency, "columns": [{"label": col_labels[c], "period": col_periods[c].as_json() if col_periods[c] else None,
                                                "change": _change_kind(col_labels[c])} for c in range(ncols)],
            "header_rows": header_rows, "rows": rows, **({"corner": corner} if corner else {}),
            **({"row_groups": True} if el.row_groups else {}),
            **({"group_corner": self.emphasised_runs(el.group_corner_words, page, tok={"header": True}, emphasis=False, colour=True,
                                                     section_id=section_id, table_id=bid, role="header")}
               if el.group_corner_words else {}),
            **({"text": True} if el.text_cells else {}),
            "source": {"page": page, "bbox": _bbox(el.bbox)},
        }

    def stat_block(self, el: layout.StatEl, page: int, section_id: str, bid: str) -> dict:
        label_text = " ".join(w.text for w in el.label)
        return {"id": bid, "type": "stat",
                "label": self.emphasised_runs(el.label, page, emphasis=False, section_id=section_id, role="text"),
                "value": self.emphasised_runs(el.value, page, emphasis=False, section_id=section_id, row_label=label_text,
                                   unit=self.meta["reporting_unit_canonical"], currency=self.meta["currency"], role="text"),
                "label_text": label_text, "source": {"page": page, "bbox": _bbox(el.bbox)}}

    def chart_block(self, el: layout.ChartEl, page: int, section_id: str, bid: str) -> dict:
        """The chart, and every word it took from the page that it doesn't show as one of its
        values, axis labels or name (a callout, a KPI line set on the shapes, the words on a
        picture) kept as its `texts`, one run list per line — so no word, and no number, the
        PDF prints is dropped: each number there is a figure like any other."""
        used: set[int] = set()
        out = self._chart_block(el, page, section_id, bid, used)
        rest = [w for w in el.title + el.axis + el.labels if id(w) not in used]
        if rest:
            out["texts"] = [self.runs(tokenize(ln), page, section_id=section_id, table_id=bid,
                                      unit=self.meta["reporting_unit_canonical"], currency=self.meta["currency"],
                                      role="text")
                            for ln in layout.group_lines(rest)]
        return out

    def _axis_runs(self, words: list[Word], page: int, section_id: str, bid: str) -> list[dict]:
        """An axis label line by line ("Q2" over "FY20"): each figure in it sits on one line, so
        the web page can show it as text where it is printed."""
        out: list[dict] = []
        for k, ln in enumerate(layout.group_lines(words)):
            if k:
                out.append({"t": " "})
            out += self.runs(tokenize(ln, header=True), page, section_id=section_id, table_id=bid, role="chart_axis")
        return out

    def _chart_block(self, el: layout.ChartEl, page: int, section_id: str, bid: str, used: set[int]) -> dict:
        if isinstance(el, _BackdropEl):
            return {"id": bid, "type": "chart", "extracted": False, "backdrop": True,
                    "note": "a photo behind a passage of the page's text",
                    "source": {"page": page, "bbox": _bbox(el.bbox)}}
        if isinstance(el, layout.DrawingEl):
            # (its words are the page's text blocks, read in the page's order; the web page lays
            # them over its cut-out where they are printed)
            return {"id": bid, "type": "chart", "extracted": False, "drawing": True,
                    "note": "a drawing whose words are the page's text, laid over it",
                    "source": {"page": page, "bbox": _bbox(el.bbox)}}
        if isinstance(el, _LogoEl):
            return {"id": bid, "type": "chart", "extracted": False, "pictures": True,
                    "note": "small pictures set together (logos, badges)",
                    "source": {"page": page, "bbox": _bbox(el.bbox)}}
        if not el.extracted:
            return {"id": bid, "type": "chart", "extracted": False,
                    "note": "image only, not extracted",
                    "source": {"page": page, "bbox": _bbox(el.bbox)}}
        if el.from_table:
            # Read as a table, but its numbers don't line up in rows and columns: shown as it
            # looks in the PDF. Each number is still a figure (checked like any other); no
            # label is guessed for it.
            points = [{"label": [], "value": self.runs(tokenize([w], table_cell=True), page, section_id=section_id,
                                                       table_id=bid, unit=self.meta["reporting_unit_canonical"],
                                                       currency=self.meta["currency"], role="chart_label")}
                      for w in sorted(el.labels, key=lambda w: (round(w.yc), w.xc))]
            used.update(id(w) for w in el.labels)
            return {"id": bid, "type": "chart", "extracted": True, "from_table": True, "points": points,
                    "note": "a table whose numbers don't line up in rows and columns; shown as in the PDF",
                    "source": {"page": page, "bbox": _bbox(el.bbox)}}
        tiles = kpi_tiles([(ln, " ".join(w.text for w in ln)) for ln in layout.group_lines(el.title + el.axis + el.labels)],
                          box=lambda w: w.bbox, digit=lambda w: has_digit(w.text), height=lambda w: w.h)
        if tiles:
            # Highlight figures set on a picture, not a chart: each label over its value (and
            # the change printed after it). Every number is still a figure, named by its label.
            used.update(id(w) for w in el.title + el.axis + el.labels)
            stats = []
            for label, value, change in tiles:
                label_text = " ".join(w.text for w in label)
                kw = dict(section_id=section_id, table_id=bid, row_label=label_text,
                          unit=self.meta["reporting_unit_canonical"], currency=self.meta["currency"], role="chart_label")
                stats.append({"label": self.emphasised_runs(label, page, tok={"header": True}, emphasis=False, section_id=section_id,
                                                 table_id=bid, role="chart_axis"),
                              "label_text": label_text, "value": self.emphasised_runs(value, page, emphasis=False, **kw),
                              "change": self.emphasised_runs(change, page, emphasis=False, **kw) if change else []})
            out = {"id": bid, "type": "chart", "extracted": True, "points": [], "stats": stats,
                   "note": "highlight figures set on a picture: each label over its value",
                   "source": {"page": page, "bbox": _bbox(el.bbox)}}
            if el.from_image:
                out["from_image"] = True
            return out
        def beside(w: Word) -> list[Word]:
            """The name on a horizontal bar's row: the words left of value `w` on its line, the
            phrase nearest it (words a word's height apart or closer), never a name further left."""
            row = sorted((a for a in el.axis if a.bbox[2] <= w.bbox[0] + 1 and a.bbox[1] < w.yc < a.bbox[3]),
                         key=lambda a: -a.bbox[2])
            out = row[:1]
            for a in row[1:]:
                if out[-1].bbox[0] - a.bbox[2] > out[-1].h:
                    break
                out.append(a)
            return out

        # The category each value stands over, where the geometry proves it (layout.category_pairs:
        # a row of short names with no number among them, the value straight over one of them,
        # the row naming two or more values); a value it doesn't prove has no name.
        units = layout.label_units(el.axis)
        # (a value written as a date, "15-16" over a legend, names a category: it is no value)
        dated = [w for w in el.labels if not layout.names_a_period(w.text)]

        # (the page's words: a name may run on past the chart's region)
        page_words = self.pages[page].words if page in self.pages else el.axis

        def whole(u: list[Word]) -> bool:
            """A name read whole: no line of it left under it (the rest of "Paperboards &" set on
            the next line, at its left edge, maybe past the chart's region), and it doesn't start
            in lower case — "billion Gross Revenue" carries on its value's line (the unit), it
            names nothing by itself."""
            x0, x1 = min(a.bbox[0] for a in u), max(a.bbox[2] for a in u)
            foot, h = max(a.bbox[3] for a in u), min(a.h for a in u)
            text = " ".join(a.text for a in sorted(u, key=lambda a: (round(a.yc), a.bbox[0])))
            mine = {id(a) for a in u}
            return not layout._starts_lower(text) and not any(
                id(a) not in mine and -0.25 * h <= a.bbox[1] - foot <= 0.6 * h and a.bbox[0] < x1 and a.bbox[2] > x0
                for a in page_words)
        named_by = layout.category_pairs(
            [w.bbox for w in dated],
            [((min(a.bbox[0] for a in u), min(a.bbox[1] for a in u), max(a.bbox[2] for a in u), max(a.bbox[3] for a in u)),
              min(a.h for a in u),
              all(len(ln) <= layout.CATEGORY_MAX_WORDS for ln in layout.group_lines(u))
              and layout.one_name(" ".join(a.text for a in u)) and whole(u),
              all(layout._is_label(a) for a in u)) for u in units])
        slot = {id(w): k for k, w in enumerate(dated)}

        def under(w: Word) -> list[Word]:
            k = named_by.get(slot.get(id(w), -1))
            return units[k] if k is not None else []

        # Bars run across the page when each value has a name on its own row to its left and
        # not every value stands over a name: each value is then named by its row, read top to
        # bottom as the PDF sets them; otherwise by the label under it, left to right.
        def ends_row(w: Word) -> bool:
            """Nothing of the chart set on `w`'s line to its right: the value ends its bar's row
            (a number inside a sentence, "Anchored on 25 Mother Brands", has words after it)."""
            return not any(a.bbox[0] >= w.bbox[2] - 1 and a.bbox[1] < w.yc < a.bbox[3] for a in el.title + el.axis + el.labels)

        rows = layout.group_lines(el.labels)
        # (a value set a word space after the words before it carries their line on — "Sustainability
        # 2.0", "monitor Scope 3" in a column of text — no bar runs between a name and it)
        across = len(rows) >= 2 and all(len(r) == 1 for r in rows) and \
            all(beside(w) and ends_row(w) and w.bbox[0] - beside(w)[0].bbox[2] > 0.5 * w.h for w in el.labels) \
            and not all(under(w) for w in el.labels)
        # ...and the names of bars that run across are set in one column, flush against the bars
        # (their right ends within a line's height of each other, as layout._bar_names reads
        # them): names scattered left of the values are the page's words, naming nothing
        if across:
            ends = [beside(w)[0].bbox[2] for w in el.labels]
            across = max(ends) - min(ends) <= min(w.h for w in el.labels)

        # A number set over a bar that already has its value, in a form no other number of the
        # chart has ("1.24x*" over the bar of "12505" with the trend arrow): the chart's note,
        # not a value of the bar. It stays one of the chart's texts. Form: what follows the last
        # digit ("x*", "%", nothing); the chart's values share the form most of them have.
        def form(w: Word) -> str:
            return w.text[max(i for i, ch in enumerate(w.text) if ch.isdigit()) + 1:] if has_digit(w.text) else w.text
        forms = [form(w) for w in el.labels]
        common = max(set(forms), key=forms.count) if forms else ""
        name_of = (lambda w: tuple(id(a) for a in (beside(w) if across else under(w))))
        named = {name_of(w) for w in el.labels if form(w) == common and name_of(w)}
        # (a form that comes back is a second series of values, a margin line's "%" over bars)
        values = [w for w in el.labels if form(w) == common or forms.count(form(w)) > 1 or name_of(w) not in named]
        points = []
        for w in sorted(values, key=lambda w: (w.yc, w.xc) if across else w.xc):
            axis = beside(w) if across else under(w)
            if not axis:
                # no name the page proves: the value is one of the chart's words (`texts`, in
                # reading order), never a row of a "Chart values" table with a guessed name
                continue
            axis_words = sorted(axis, key=lambda a: (round(a.yc), a.bbox[0]))
            axis_label = " ".join(a.text for a in axis_words)
            period = parse_period(axis_label) if axis_label else None
            label_runs = self._axis_runs(axis_words, page, section_id, bid) if axis_words else []
            used.update(id(a) for a in axis_words)
            used.add(id(w))
            val_runs = self.runs(tokenize([w], table_cell=True), page, section_id=section_id, table_id=bid,
                                 col_label=axis_label or None, period=period,
                                 row_label=" ".join(t.text for t in el.title) or None,
                                 unit=self.meta["reporting_unit_canonical"], currency=self.meta["currency"],
                                 role="chart_label")
            points.append({"label": label_runs, "label_text": axis_label, "value": val_runs})
        out = {"id": bid, "type": "chart", "extracted": True, "points": points,
               "note": "values read from the chart's data labels",
               "source": {"page": page, "bbox": _bbox(el.bbox)}}
        if el.from_image:
            out["from_image"] = True
        if el.title:
            out["title"] = self.emphasised_runs(el.title, page, tok={"header": True}, emphasis=False, section_id=section_id, table_id=bid,
                                     role="chart_axis")
            out["title_text"] = " ".join(w.text for w in el.title)
            used.update(id(w) for w in el.title)
        return out


def kpi_tiles(lines: list[tuple[list, str]], *, box, digit, height) -> list[tuple[list, list, list]] | None:
    """Highlight figures ("Segment Revenue" over "3016 cr. 35.9%"), not a chart: the lines,
    top to bottom, pair up as a label — words, no digit — directly over its value line: a
    number set at least as large as the label, its unit words, and at most one more number
    (the change). Returns (label, value, change) items per tile, or None unless every line
    pairs up that way. A chart's data labels fail it: they are set smaller than its name, and
    a row of them holds more than two numbers.

    `lines` are (items, text) in reading order; `box`, `digit` and `height` read an item (its
    bbox, whether it holds a digit, its type height), so
    the extractor (words) and the web page builder (text blocks) apply the same rule."""
    if len(lines) < 2 or len(lines) % 2:
        return None
    tiles = []
    for (lab, lab_text), (val, _t) in zip(lines[::2], lines[1::2]):
        if any(digit(w) for w in lab) or sum(ch.isalpha() for ch in lab_text) < 3:
            return None
        nums = [k for k, w in enumerate(val) if digit(w)]
        if not nums or nums[0] != 0 or len(nums) > 2:
            return None
        lb, vb = _union([box(w) for w in lab]), _union([box(w) for w in val])
        lh, vh = max(height(w) for w in lab), height(val[0])
        if vh < 0.95 * lh:                                 # the value is the big type
            return None
        gap = vb[1] - lb[3]
        # directly under its label (a line's gap at most), and across from it
        if not (-0.3 * lh <= gap <= vh) or min(lb[2], vb[2]) - max(lb[0], vb[0]) <= 0:
            return None
        # one label and one value: two tiles side by side are set a column gap apart, wider
        # than a word space in the label and than the space before a value's change
        if any(box(b)[0] - box(a)[2] > 2 * lh for a, b in zip(lab, lab[1:])) \
                or any(box(b)[0] - box(a)[2] > 1.5 * vh for a, b in zip(val, val[1:])):
            return None
        cut = nums[1] if len(nums) > 1 else len(val)
        tiles.append((lab, val[:cut], val[cut:]))
    return tiles


def _union(boxes: list) -> tuple:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def header_unit(labels: list[str]) -> tuple[str | None, str | None, str | None]:
    """(unit, currency, note) from the table's unit line set in its header, over or under a
    column's name ("(₹ in Crores)" over "Twelve Months ended 31.03.2026", "For the half year ended
    30th September, 2026 (₹ in Crores)"): a note in brackets before or after a name's words that
    reads as a unit is the table's unit label, as a caption line is."""
    for label in labels:
        before, _words, after = header_notes(label)
        for note in before + after:
            unit, currency = detect_unit(note)
            if unit:
                return unit, currency, note
    return None, None, None


def _period_from_label(label: str) -> Period | None:
    """A column header's period (dates.parse_column_period: its "… ended <date>" or "as at <date>"
    phrase, its notes in brackets set aside), else the year its words end on."""
    if not label:
        return None
    p = parse_column_period(label)
    if p:
        return p
    m = re.fullmatch(r"(?:.*\s)?((?:19|20)\d\d)", header_notes(label)[1])
    if m:
        return Period(label, "year", int(m.group(1)))
    return None


def _change_kind(label: str) -> str | None:
    from app.extraction.dates import is_change_header
    return is_change_header(label) if label else None


def _row_unit(label: str, unit: str, currency: str) -> tuple[str, str]:
    lab = label.lower()
    if "(%)" in lab or lab.endswith("%") or "margin" in lab and "(" not in lab:
        return "percent", currency
    if "eps" in lab or "per share" in lab or "(₹)" in lab or "(rs" in lab or "(inr)" in lab or "($)" in lab:
        return "per_share" if ("eps" in lab or "per share" in lab) else "absolute", currency
    return unit, currency


UNIT_ALIASES = {"crore": "crore", "crores": "crore", "cr": "crore", "₹ crore": "crore", "lakh": "lakh",
                "lakhs": "lakh", "million": "million", "mn": "million", "billion": "billion", "thousand": "thousand"}


def canonical_unit(reporting_unit: str) -> str:
    u, _ = detect_unit(reporting_unit)
    return u or reporting_unit.strip().lower()


# ------------------------------------------------------------------ entry point


def extract(pdf_bytes: bytes, metadata: dict[str, Any], *, llm: classify.LlmCall | None = None,
            max_pages: int | None = None, progress=None) -> tuple[dict, dict]:
    """Returns (schema_document, extraction_artifact)."""
    from app.extraction.pdf import PdfError, open_pdf

    doc = open_pdf(pdf_bytes)
    if max_pages and doc.page_count > max_pages:
        raise PdfError(f"This PDF has {doc.page_count} pages; the limit is {max_pages}.")
    sha = hashlib.sha256(pdf_bytes).hexdigest()
    from app.extraction.pdf import read_pages
    pages = read_pages(doc, progress=progress)
    exclude = layout.header_footer_words(pages)
    # Page numbers, axis ticks, OCR read off logos/icons: never figures.
    noise_reasons = noise.noise_words(pages, exclude)
    for n, reasons in noise_reasons.items():
        exclude[n] = exclude[n] | set(reasons)
    for n, ids in _band_ornaments(pages).items():
        noise_reasons.setdefault(n, {}).update({i: "decoration" for i in ids if i not in exclude[n]})
        exclude[n] = exclude[n] | ids

    sizes = [w.size for p in pages if p.method == "text_layer" for w in p.words if w.size]
    body_size = statistics.median(sizes) if sizes else 0.0
    # The smallest type the document prints in its own text layer (its 2nd percentile, so a
    # stray speck of tiny type doesn't set it). On a scanned page of a document that has one,
    # OCR text read uncertainly in smaller type than this was read off a photo or a screenshot
    # on the slide, not the page's own words: it never becomes text or a figure (_read_off_a_photo).
    smallest = sorted(sizes)[int(0.02 * (len(sizes) - 1))] if sizes else 0.0

    meta = dict(metadata)
    meta["reporting_unit_canonical"] = canonical_unit(metadata["reporting_unit"])
    b = Builder(meta, pages)

    sections: list[dict] = []
    current: dict | None = None
    block_no = 0
    page_info = []

    # the type size each section's heading is set in (not part of the schema: used to merge
    # an empty heading into the one under it, below)
    head_size: dict[str, float] = {}

    def new_section(heading_runs: list[dict] | None, heading_text: str, page: int, bbox, size: float = 0.0) -> dict:
        s = {"id": f"s{len(sections) + 1}", "type": "other", "heading": heading_runs or [],
             "heading_text": heading_text, "source": {"page": page, "bbox": _bbox(bbox) if bbox else None},
             "blocks": []}
        sections.append(s)
        if size:
            head_size[s["id"]] = size
        return s

    page_charts: list[dict] = []
    # Every page's elements first, so each page's own title is known before sections are built.
    page_els = []
    running = _running_logos(pages)
    for p in pages:
        page_body = body_size if p.method == "text_layer" and body_size else \
            (statistics.median(w.h for w in p.words) if p.words else 0.0)
        els = layout.analyse_page(p, exclude[p.number], page_body)
        els = els + _logo_pictures(p, els, running.get(p.number, []), doc[p.number - 1])
        # (a spread is read one page at a time: layout.spread_fold, spread_order; a grid's cells row
        # by row: layout.grid_dividers)
        page_els.append((p, page_body, layout.spread_order(els + _backdrop_pictures(p, els, doc[p.number - 1]),
                                                           layout.spread_fold(p, exclude[p.number]), layout.grid_dividers(p),
                                                           layout.seen_boxes(p))))
    # A page's title is judged against the report's body text, not the page's own: on a page whose
    # only text is its title (a picture page), the page's own "body" would be the title itself.
    # Scanned pages are measured by glyph height: the report's text-layer body size when it has
    # one, else the median glyph height of all its scanned pages.
    ocr_heights = [w.h for p in pages if p.method == "ocr" for w in p.words]
    # (A document none of whose pages has a word, text layer or OCR, has no body size: 0.)
    title_body = {p.number: body_size if (p.method == "text_layer" or not ocr_heights) and body_size
                  else body_size or (statistics.median(ocr_heights) if ocr_heights else 0.0) for p, _b, _e in page_els}
    per_page = {p.number: (_legible(p, els, smallest), title_body[p.number], p.height) for p, _b, els in page_els}
    titles = page_titles.page_titles(per_page)
    on_pictures = page_titles.picture_titles(per_page, titles)
    # a title bar drawn as a picture with the title printed on it, the page's text title set beside
    # it in smaller type: the picture's line names the page, the text is the bar's tagline
    bar_tags: dict[int, layout.TextEl] = {}
    under_bar: set[int] = set()        # pages whose text title gave way to the title bar's picture line above it
    running_titles = page_titles.running_lines(per_page)
    for n, t in list(titles.items()):
        ws = page_titles.picture_title_beside(*per_page[n], t, running=running_titles)
        if ws:
            on_pictures[n], bar_tags[n] = ws, t
            del titles[n]
            continue
        # ...or set in a row above it, the text line no clearly larger: the bar's line names the
        # page, the text line stays the heading it is (a panel's name under the title bar)
        ws = page_titles.picture_title_above(*per_page[n], t, running=running_titles)
        if ws:
            on_pictures[n] = ws
            del titles[n]
            under_bar.add(n)

    # a running header set as a heading ("Notes to the Standalone Financial Statements" at the top
    # of every page of the notes): the report's running title (page_titles.running_lines), page
    # furniture after the page it first heads — it opens no section there again
    # (one printed on at least half the report's pages: a section heading that comes back on a
    # few pages, a statement's "STANDALONE" over each of its tables, stays each page's heading)
    on_pages: dict[tuple, set[int]] = {}
    for p, _b, els in page_els:
        for e in els:
            if isinstance(e, layout.TextEl) and e.kind == "heading" and e.lines and page_titles._placed(e.words) in running_titles:
                on_pages.setdefault(page_titles._placed(e.words), set()).add(p.number)
    furniture = {k for k, ns in on_pages.items() if 2 * len(ns) >= len(page_els)}
    seen_running: set[tuple] = set()
    for p, page_body, els in page_els:
        if p.method == "text_layer" and furniture:
            again = [e for e in els if isinstance(e, layout.TextEl) and e.kind == "heading" and e.lines
                     and page_titles._placed(e.words) in furniture and page_titles._placed(e.words) in seen_running]
            seen_running |= {page_titles._placed(e.words) for e in els if isinstance(e, layout.TextEl) and e.kind == "heading"
                             and e.lines and page_titles._placed(e.words) in furniture}
            if again:
                els = [e for e in els if not any(e is a for a in again)]
                exclude[p.number] = exclude[p.number] | {id(w) for a in again for w in a.words}
        _combine_small_charts(page_charts)
        page_charts = []
        # Every page opens a section of its own: a page break ends a section, so a page whose
        # title isn't recognised (a divider slide, a picture page) is never folded into the
        # page before it. It opens under its title, else its first heading, else untitled.
        opened = False
        # The title bar's line opens the page's section, with the phrase set beside it in
        # smaller type (the slide's tagline) as its subheading: read in order, a tagline that
        # starts a little higher than the title would otherwise open the section and name it.
        # a title set over two lines the page reader kept apart ("… Enterprise" / "for a Viksit
        # Bharat"): one heading
        if p.number in titles and p.method == "text_layer":
            # ...and one whose first line, set above it as one block, stops mid-phrase
            # ("Announcing Strategic Acquisition of" / "Century Pulp & Paper Undertaking (CPP)")
            lead = page_titles.title_lead(els, titles[p.number])
            if lead:
                t = titles[p.number]
                whole = layout.TextEl(t.kind, [ln for e in lead for ln in e.lines] + t.lines, t.size)
                pos = min(i for i, e in enumerate(els) if e is t or any(e is m for m in lead))
                rest = [e for e in els if e is not t and not any(e is m for m in lead)]
                els = rest[:pos] + [whole] + rest[pos:]
                titles[p.number] = whole
            more = page_titles.title_continuation(els, titles[p.number])
            if more:
                whole = layout.TextEl(titles[p.number].kind, titles[p.number].lines + [ln for e in more for ln in e.lines],
                                      titles[p.number].size)
                els = [whole if e is titles[p.number] else e for e in els if not any(e is m for m in more)]
                titles[p.number] = whole
        if p.number in bar_tags:
            # (with the lines that carry the tagline on: "Cost Reduction | Speed to market" over
            # "De-risking Supply Chain | Sustainability")
            t = bar_tags[p.number]
            more = page_titles.title_continuation(els, t)
            bar_tags[p.number] = layout.TextEl(t.kind, t.lines + [ln for m in more for ln in m.lines], t.size)
            els = [e for e in els if e is not t and not any(e is m for m in more)]
        # (under a title bar drawn as a picture, whose line names the page, no text line lower down
        # is the bar: it stays where it is read, a panel's name)
        bar = titles.get(p.number) or (None if p.number in under_bar else
                                       page_titles.bar_title(els, title_body[p.number], p.height))
        tags = page_titles.taglines(els, bar) if bar is not None and p.method == "text_layer" else []
        names_company = bar is not None and p.method == "text_layer" and \
            page_titles.is_the_company(" ".join(w.text for w in bar.words), metadata.get("company_name"))
        if names_company:
            tags = page_titles.taglines(els, bar, as_large=True)
            if not tags:
                # nothing beside it: a letterhead names the company over the page's own name
                under = page_titles.subject_under(els, bar, title_body[p.number])
                tags = [under] if under is not None else []
        if names_company and tags:
            # the title bar names the company ("ITC" on the left) and the page's subject is the
            # phrase beside it: that phrase names the page; the company's name stays, under it
            head, more = page_titles.first_phrase(tags[0])
            named = layout.TextEl("heading", head.lines, head.size)
            if titles.get(p.number) is bar:
                titles[p.number] = named
            els = [named if e is tags[0] else e for e in els]
            tags, bar = more + tags[1:] + [bar], named
        if bar is not None:
            els = [bar] + [e for e in els if e is not bar and not any(e is t for t in tags)]
        excluded_words = [w for w in p.words if id(w) in exclude[p.number]]
        page_info.append({
            "page": p.number, "width": _r(p.width), "height": _r(p.height), "method": p.method,
            "method_reason": p.text_layer_reason,
            "ocr_mean_confidence": round(statistics.mean(w.conf for w in p.words), 3) if p.method == "ocr" and p.words else None,
            "excluded_header_footer": [_excluded(w, noise_reasons[p.number].get(id(w))) for w in excluded_words],
            "title": None,          # set below when the page's own title opens its section
        })
        if p.number in on_pictures:
            # The page's title is printed over one of its pictures (a banner, a slide drawn as one
            # image): it opens the page's section all the same; its words also stay in the picture.
            ws = on_pictures[p.number]
            # as for a title in text: a title bar that names the company takes its name from the
            # phrase beside it, and the company's name stays under it
            pic_sub: list[list] = []
            if page_titles.is_the_company(" ".join(w.text for w in ws), metadata.get("company_name")):
                beside = page_titles.picture_taglines(per_page[p.number][0], ws)
                if beside:
                    pic_sub, ws = beside[1:] + [ws], beside[0]
            if p.number in bar_tags:
                pic_sub = pic_sub + [list(ln) for ln in bar_tags[p.number].lines if ln]
            sid = f"s{len(sections) + 1}"
            current = new_section(b.emphasised_runs(ws, p.number, emphasis=False, section_id=sid, role="heading"),
                                  " ".join(w.text for w in ws), p.number,
                                  (min(w.bbox[0] for w in ws), min(w.bbox[1] for w in ws),
                                   max(w.bbox[2] for w in ws), max(w.bbox[3] for w in ws)))
            if pic_sub:
                sub: list[dict] = []
                for k, line in enumerate(pic_sub):
                    sub += ([{"t": "\n"}] if k else []) + b.emphasised_runs(line, p.number, emphasis=False, section_id=sid, role="heading")
                current["subheading"] = sub
                current["subheading_text"] = "\n".join(" ".join(w.text for w in line) for line in pic_sub)
            page_info[-1]["title"] = current["heading_text"]
            page_info[-1]["title_on_picture"] = True
            opened = True
        if p.method == "text_layer":
            els = _band_labels(els, p.boxes, keep=(bar, titles.get(p.number)))
            els = _heading_tails(els, keep=(bar, titles.get(p.number)))
            els = _heading_runons(els, keep=(bar, titles.get(p.number)))
            els = _trailing_heads(els)
        chart_notes = _marked_notes_off_charts(els, body_size, p.height) if p.method == "text_layer" else []
        els = els + chart_notes
        notes = (_footnotes(els, body_size, p.height) | {id(e) for e in chart_notes}) if p.method == "text_layer" else set()
        els, notes = _stacked_notes(els, notes)
        for src in els:
            el = src
            if p.method == "ocr" and isinstance(el, layout.TextEl) and _read_off_a_photo(el, smallest):
                page_info[-1]["excluded_header_footer"].extend(_excluded(w, "ocr_in_picture") for w in el.words)
                continue
            # OCR of a logo or texture read as a 'heading' ('gtaaliyy', 'MM ENA'), or a short
            # low-confidence scrap of the same: drop it rather than open a section with it.
            # Anything carrying a digit is kept (as a paragraph): its figures go through the
            # usual checks, and digit junk was already dropped word by word.
            if p.method == "ocr" and isinstance(el, layout.TextEl) and _ocr_garbage_text(el):
                if not any(has_digit(w.text) for w in el.words):
                    page_info[-1]["excluded_header_footer"].extend(_excluded(w, "ocr_garbage_text") for w in el.words)
                    continue
                el = layout.TextEl("paragraph", el.lines, el.size)
            elif p.method == "text_layer" and isinstance(el, layout.TextEl) and el.kind == "paragraph" and _numbered_title(el):
                el = layout.TextEl("heading", el.lines, el.size)
            elif p.method == "text_layer" and isinstance(el, layout.TextEl) and el.kind == "heading" \
                    and el is not titles.get(p.number) and layout.picked_figure(el.words):
                # a line with a number picked out in larger type than its words ("250+" set big
                # before "factories including"; "… value chains support 90 lakh sustainable
                # livelihoods" with the figure and its unit set larger): a figure called out, part of
                # the page's text — never a section's heading. (The page's own title keeps its
                # heading, a figure in it or not.)
                el = layout.TextEl("paragraph", el.lines, el.size)
            elif el is titles.get(p.number) and el.kind != "heading":
                # The page's own title (its top line in its largest type) opens the page's
                # section, even when it reads like a sentence: otherwise the whole page would
                # run on under the previous page's heading.
                el = layout.TextEl("heading", el.lines, el.size)
            if isinstance(el, layout.TextEl) and el.kind == "heading":
                sid = f"s{len(sections) + 1}"
                runs = b.emphasised_runs(el.words, p.number, emphasis=False, section_id=sid, role="heading")
                current = new_section(runs, " ".join(w.text for w in el.words), p.number, el.bbox, el.size)
                opened = True
                if src is titles.get(p.number):
                    page_info[-1]["title"] = current["heading_text"]
                    current["page_title"] = True
                if src is bar and tags:
                    # each phrase of the title bar on its own line, as the PDF sets them ("Cigarettes:
                    # Navigating Tax Increase" over "Agri: Robust growth"): never run together
                    sub: list[dict] = []
                    for k, t in enumerate(tags):
                        sub += ([{"t": "\n"}] if k else []) + b.emphasised_runs(t.words, p.number, emphasis=False, section_id=sid,
                                                                    role="heading")
                    current["subheading"] = sub
                    current["subheading_text"] = "\n".join(" ".join(w.text for w in t.words) for t in tags)
                continue
            if current is None or not opened:
                current = new_section(None, "", p.number, None)
                opened = True
            block_no += 1
            bid = f"b{block_no}"
            if isinstance(el, layout.TableEl):
                current["blocks"].append(b.table_block(el, p.number, current["id"], bid))
            elif isinstance(el, layout.StatEl):
                current["blocks"].append(b.stat_block(el, p.number, current["id"], bid))
            elif isinstance(el, layout.ChartEl):
                current["blocks"].append(b.chart_block(el, p.number, current["id"], bid))
                page_charts.append(current["blocks"][-1])
            elif id(src) in notes:
                current["blocks"].append(b.note_block(el, p.number, current["id"], bid))
            else:
                current["blocks"].append(b.text_block(el, p.number, current["id"], bid))

    _combine_small_charts(page_charts)
    sections = _join_badge_split_titles(sections, head_size, b.figures)

    # Merge empty heading-only sections into the following one (e.g. a title line).
    merged: list[dict] = []

    def one_of_a_set(k: int, prev: dict) -> bool:
        """sections[k] opens a section of its page as a later heading of that page in its type does
        ("Reporting Framework" as "Reporting Boundary", each over its own text): one of those
        sections, never the title's subheading (type sizes within half a point are one size). Not
        the next line of the empty heading before it, though: in its type, at its left edge, no
        more than a line under it ("Risk and Crisis" / "Management") — one heading set on two lines."""
        x = sections[k]
        size, page = head_size.get(x["id"]), (x["source"] or {}).get("page")
        xb, pb = (x["source"] or {}).get("bbox"), (prev["source"] or {}).get("bbox")
        if size and xb and pb and abs(head_size.get(prev["id"], 0.0) - size) <= 0.5 and abs(xb[0] - pb[0]) <= size \
                and -0.5 * size <= xb[1] - pb[3] <= size:
            return False
        return bool(size) and bool(x["blocks"]) and any(
            (y["source"] or {}).get("page") == page and y["blocks"] and abs(head_size.get(y["id"], 0.0) - size) <= 0.5
            for y in sections[k + 1:])
    for k, s in enumerate(sections):
        # Only merge one level deep, so no heading text is ever dropped.
        # A numbered question is never folded into the one before it, even if that one
        # has no answer text of its own. Nor is the next page's heading: a page break ends a
        # section, so a caption at the foot of one page never takes the next page's title.
        if merged and (not merged[-1]["blocks"] or _heading_art_only(merged[-1])) and merged[-1]["heading"] and s["heading"] \
                and not merged[-1].get("subheading") and not layout._QMARK.match(s["heading_text"]) \
                and (merged[-1]["source"] or {}).get("page") == (s["source"] or {}).get("page") \
                and not one_of_a_set(k, merged[-1]):
            prev = merged[-1]
            # a small line set over a heading in clearly larger type (a logo's tagline over a divider
            # slide's name, "Enduring Value" over "Agri Business"; a kicker over a title), on a page
            # whose own title isn't the small line: the larger heading names the section, as the
            # step that makes a page's title (page_titles.TITLE_SIZE), and the small line stays
            # under it
            larger = not prev.get("page_title") and not s.get("subheading") and \
                head_size.get(s["id"], 0.0) >= page_titles.TITLE_SIZE * head_size.get(prev["id"], float("inf"))
            if page_titles.is_the_company(prev["heading_text"], metadata.get("company_name")) or larger:
                # a letterhead naming the company ("ITC LIMITED" over "Statement of Standalone
                # Financial Results …"): the line under it names the section, the name stays under it
                prev["subheading"], prev["subheading_text"] = prev["heading"], prev["heading_text"]
                prev["heading"], prev["heading_text"] = s["heading"], s["heading_text"]
                if larger:
                    prev["source"] = {**prev["source"], "bbox": (s["source"] or {}).get("bbox")}
                    if s.get("page_title"):
                        prev["page_title"] = True
            else:
                prev["subheading"] = s["heading"]
                prev["subheading_text"] = s["heading_text"]
            prev["blocks"] = prev["blocks"] + s["blocks"]      # (the heading's own artwork first)
            for fid, f in b.figures.items():
                if f["section_id"] == s["id"]:
                    f["section_id"] = prev["id"]
            continue
        merged.append(s)
    sections = merged
    _continued_headings(sections)
    _notes_with_their_references(sections, b.figures)

    for s in sections:
        s["sample_text"] = _sample(s)
    labels = classify.classify_sections(sections, llm)
    for i, s in enumerate(sections, start=1):
        s["type"] = labels[s["id"]]
        s["order"] = i
        s["slug"] = _slug(s["heading_text"]) or s["type"].replace("_", "-")
        s.pop("sample_text", None)
    _dedupe_slugs(sections)
    # A long report with no bookmarks of its own: the AI picks where its chapters start, so the
    # web edition can still be split into one page per chapter with a sidebar.
    chapters: list[str] = []
    if doc.page_count >= classify.CHAPTER_MIN_PAGES and \
            sum(1 for lvl, *_ in doc.get_toc() if lvl == 1) < 2:
        chapters = classify.pick_chapters(sections, llm)

    now = datetime.now(timezone.utc).isoformat()
    schema = {
        "schema_version": SCHEMA_VERSION,
        "metadata": {
            "company": metadata["company_name"],
            "report_type": metadata["report_type"],
            "fiscal_year": metadata["fiscal_year"],
            "period": metadata["period"],
            "period_label": period_label(metadata["period"], metadata["fiscal_year"], metadata.get("fiscal_year_label")),
            "fiscal_year_label": metadata.get("fiscal_year_label") or f"FY{metadata['fiscal_year']}",
            "period_start": metadata.get("period_start"),
            "period_end": metadata.get("period_end"),
            "currency": metadata["currency"],
            "reporting_unit": metadata["reporting_unit"],
            "reporting_unit_canonical": meta["reporting_unit_canonical"],
            "source_pdf": {"sha256": sha, "filename": metadata.get("filename"), "page_count": doc.page_count},
            "extraction": {"timestamp": now, "pipeline_version": PIPELINE_VERSION,
                           "methods": {str(pi["page"]): pi["method"] for pi in page_info},
                           "llm_assist": llm is not None},
            "version": metadata.get("version", 1),
        },
        "pages": page_info,
        "sections": sections,
        "figures": b.figures,
        "units_mentioned": sorted({u for t in b.section_units for u in all_units_mentioned(t)}),
    }
    if chapters:
        schema["chapters"] = chapters
    artifact = {
        "pipeline_version": PIPELINE_VERSION, "source_sha256": sha,
        "pages": [{"page": p.number, "method": p.method, "width": p.width, "height": p.height,
                   "words": [{"t": w.text, "b": _bbox(w.source_bbox), "c": round(w.conf, 3)} for w in p.words],
                   "image_regions": [_bbox(r) for r in p.image_regions],
                   "hidden_numbers": p.hidden_numbers,
                   "chart_regions": [_bbox(r) for r in p.chart_regions]} for p in pages],
    }
    return schema, artifact


def _badge(block: dict, sec: dict) -> bool:
    """`block` is the number set beside a card's title (a numbered card's badge, "5" in a circle at
    the title's top right): a paragraph of figures and marks only, no letter, to the right of the
    heading and level with its first line (it starts within a line of the heading's top and ends
    within the heading's height)."""
    hb, bb = (sec.get("source") or {}).get("bbox"), (block.get("source") or {}).get("bbox")
    if block["type"] != "paragraph" or not hb or not bb or not block.get("runs"):
        return False
    if any(any(c.isalpha() for c in r.get("t") or "") for r in block["runs"]) or \
            not any(r.get("f") or any(c.isdigit() for c in r.get("t") or "") for r in block["runs"]):
        return False
    line = bb[3] - bb[1]
    return bb[0] >= hb[2] - 1 and bb[1] < hb[1] + line and bb[3] <= hb[3] + 1


def _join_badge_split_titles(sections: list[dict], head_size: dict[str, float], figures: dict) -> list[dict]:
    """A card's title read in two pieces around the number set beside it ("Innovation and Consumer
    / Brand", its badge "5", "Preference"): a heading whose only block is its badge (`_badge`),
    followed on the same page by a heading in the same type (size and weight) set right under it
    (no more than half a line of its type below, the same left edge), is one heading; the badge
    stays at the head of the section's text. No title is ever made of two of the page's titles:
    neither piece may be the page's own title or carry a subheading."""
    out: list[dict] = []
    for s in sections:
        prev = out[-1] if out else None
        pb, sb = ((prev or {}).get("source") or {}).get("bbox"), (s.get("source") or {}).get("bbox")
        size = head_size.get((prev or {}).get("id"), 0.0)
        if prev and pb and sb and size and prev.get("heading") and s.get("heading") \
                and not prev.get("page_title") and not s.get("page_title") \
                and not prev.get("subheading") and not s.get("subheading") \
                and prev["source"].get("page") == s["source"].get("page") \
                and len(prev["blocks"]) == 1 and _badge(prev["blocks"][0], prev) \
                and abs(head_size.get(s["id"], 0.0) - size) <= 0.5 \
                and all(r.get("b") for r in prev["heading"]) == all(r.get("b") for r in s["heading"]) \
                and -0.25 * size <= sb[1] - pb[3] <= 0.5 * size and abs(sb[0] - pb[0]) <= 0.5 * size:
            prev["heading"] = prev["heading"] + [{"t": " "}] + s["heading"]
            prev["heading_text"] = f"{prev['heading_text']} {s['heading_text']}"
            prev["source"] = {**prev["source"], "bbox": [min(pb[0], sb[0]), pb[1], max(pb[2], sb[2]), max(pb[3], sb[3])]}
            prev["blocks"] = prev["blocks"] + s["blocks"]
            for f in figures.values():
                if f["section_id"] == s["id"]:
                    f["section_id"] = prev["id"]
            continue
        out.append(s)
    return out


def _running_logos(pages: list[PageData]) -> dict[int, list]:
    """Small pictures printed at the same place on three pages or more (a logo in the slide
    template): page furniture, per page."""
    seen: dict[tuple, list[int]] = {}
    for p in pages:
        for r in p.logo_regions:
            seen.setdefault(tuple(round(v / 2) for v in r), []).append(p.number)
    out: dict[int, list] = {}
    for key, nums in seen.items():
        if len(nums) >= 3:
            for n in nums:
                out.setdefault(n, []).append(tuple(v * 2 for v in key))
    return out


def _within_text(b, e) -> bool:
    """Whether a picture lies in a text element's way: one of its lines runs into the picture (a
    laurel round its award's name, a graphic under a banner's sentence). A picture the element's
    box merely reaches — beside the ends of a list's lines, none of them touching it — is no part
    of it (the photos beside a list of points)."""
    for ln in e.lines:
        if not ln:
            continue
        lb = (min(w.bbox[0] for w in ln), min(w.bbox[1] for w in ln), max(w.bbox[2] for w in ln), max(w.bbox[3] for w in ln))
        if min(lb[2], b[2]) > max(lb[0], b[0]) and min(lb[3], b[3]) > max(lb[1], b[1]):
            return True
    return False


RULE_ASPECT = 8.0     # a picture eight times longer than it is thick is a line, not a logo


def _no_logos(page, regions: list, boxes: list) -> set:
    """The small pictures that are page decoration, not logos: a grid of one-ink icons each beside
    its own text (render.elements._icon_grid, as the web page reads them) and rules — a plain fill
    (render.elements.flat_image) RULE_ASPECT times longer than it is thick (an underline drawn as
    an image)."""
    from PIL import Image

    from app.render.elements import _icon_grid, flat_image
    out = set()
    try:
        tbs = [b for b in page.get_text("rawdict")["blocks"] if b.get("type") == 0]
        out |= {tuple(b) for b in _icon_grid(page, [list(r) for r in regions], tbs)}
    except Exception:  # noqa: BLE001 - no grid found is a safe answer
        pass
    for b in boxes:
        w, h = b[2] - b[0], b[3] - b[1]
        if min(w, h) <= 0 or max(w, h) < RULE_ASPECT * min(w, h):
            continue
        try:
            pix = page.get_pixmap(clip=pymupdf.Rect(b), matrix=pymupdf.Matrix(2, 2))
            if flat_image(Image.frombytes("RGB" if pix.n < 4 else "RGBA", (pix.width, pix.height), pix.samples)):
                out.add(tuple(b))
        except Exception:  # noqa: BLE001
            continue
    return out


def _logo_pictures(p: PageData, els: list, running: list, page=None) -> list[layout.ChartEl]:
    """The page's small pictures (logos, badges, packs) that nothing else on the page took:
    each run of them set together — side by side or stacked, about a picture's height apart —
    is one picture block, so the web page shows it (a row of brand logos is content). The slide
    template's own logo, a small picture with words on it, and a scanned page's regions are left
    alone."""
    def near(a, b, pad=2.0):
        return a[0] - pad <= b[2] and b[0] - pad <= a[2] and a[1] - pad <= b[3] and b[1] - pad <= a[3]
    if p.method == "ocr":
        return []            # a scanned page is one picture; its small regions only guide the OCR
    # (a picture another picture, a table or a chart took is theirs; text takes the pictures its
    # lines run into, never one its box merely reaches: _within_text)
    taken = [e.bbox for e in els if not isinstance(e, layout.TextEl)]
    texts = [e for e in els if isinstance(e, layout.TextEl)]
    from app.render.elements import corner_marks
    marks = corner_marks(p.logo_regions, p.width, p.height)
    boxes = [list(r) for r in p.logo_regions
             if not any(near(r, b, 0.0) for b in taken) and not any(_within_text(r, e) for e in texts)
             and tuple(r) not in marks
             and not any(abs(r[0] - q[0]) <= 3 and abs(r[1] - q[1]) <= 3 for q in running)
             and not any(r[0] <= w.xc <= r[2] and r[1] <= w.yc <= r[3] for w in p.words)]
    if page is not None and boxes:
        decoration = _no_logos(page, p.logo_regions, boxes)
        boxes = [b for b in boxes if tuple(b) not in decoration]
    def caption(b) -> frozenset:
        """The first line of words set directly under the picture, within its width, with no
        other picture between (a product photo's name), as the ids of its words (empty: none).
        'Directly' is closer than the picture is tall: a caption belongs to the picture it
        sits under. The line is read as its whole phrase (words a space apart, about a word's
        height or less), so two pictures over one name ("Sunfeast YiPPee!") share it."""
        under = [w for w in p.words if b[0] <= w.xc <= b[2] and b[3] - 2 <= w.bbox[1] <= b[3] + (b[3] - b[1])]
        if not under:
            return frozenset()
        top = min(under, key=lambda w: w.bbox[1])
        if any(o is not b and o[0] < b[2] and b[0] < o[2] and b[3] - 2 <= o[1] and o[3] <= top.bbox[1] + 2
               for o in boxes):
            return frozenset()
        line = sorted((w for w in p.words if abs(w.yc - top.yc) <= 0.5 * top.h), key=lambda w: w.bbox[0])
        k = next(i for i, w in enumerate(line) if w is top)
        lo = hi = k
        while lo > 0 and line[lo].bbox[0] - line[lo - 1].bbox[2] <= top.h:
            lo -= 1
        while hi + 1 < len(line) and line[hi + 1].bbox[0] - line[hi].bbox[2] <= top.h:
            hi += 1
        return frozenset(id(w) for w in line[lo:hi + 1])
    caps = [caption(b) for b in boxes]
    parts = [[tuple(b)] for b in boxes]          # the pictures each run is made of
    merged = True
    while merged:
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                h = max(min(a[3] - a[1], b[3] - b[1]), 1.0)
                # pictures each over a caption of their own are items of a grid, never one strip
                if caps[i] and caps[j] and not caps[i] & caps[j]:
                    continue
                # nor are two runs with a line of words set in the gap between them (a heading
                # over the second run, "Other Key Brands:"): the words part them
                gx0, gx1 = max(a[0], b[0]), min(a[2], b[2])
                gy0, gy1 = min(a[3], b[3]), max(a[1], b[1])
                if gy1 > gy0 and any(gx0 - h <= w.xc <= gx1 + h and gy0 <= w.yc <= gy1 for w in p.words):
                    continue
                if near(a, b, h):
                    boxes[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    boxes.pop(j)
                    caps[i] = caps[i] | caps.pop(j)
                    parts[i] = parts[i] + parts.pop(j)
                    merged = True
                    break
            if merged:
                break
    out = []
    for b, cap, members in zip(boxes, caps, parts):
        # (text in the way is judged by its lines running into one of the run's pictures: a run of
        # pictures beside a list, inside the list's box but touched by none of its lines, is no
        # part of the list)
        hit = [e for e in els if near(b, e.bbox, 0.0)
               and (not isinstance(e, layout.TextEl) or any(_within_text(m, e) for m in members))]
        if not hit and cap:
            # a picture with its own caption under it is a figure (a product photo), not a logo
            out.append(layout.ChartEl(tuple(b), extracted=False, labels=[], axis=[], from_image=True))
        elif not hit:
            out.append(_LogoEl(tuple(b), extracted=False, labels=[], axis=[], from_image=True))
        elif len(hit) == 1 and isinstance(hit[0], layout.ChartEl) and not hit[0].extracted \
                and not hit[0].labels and not hit[0].axis and not hit[0].title:
            # set together with a bigger picture of the same kind (a grid of brand logos, one of
            # them larger): one picture
            e = hit[0]
            e.bbox = (min(e.bbox[0], b[0]), min(e.bbox[1], b[1]), max(e.bbox[2], b[2]), max(e.bbox[3], b[3]))
    return out


def _backdrop_pictures(p: PageData, els: list, page: pymupdf.Page) -> list[layout.ChartEl]:
    """Photos with a passage of the page's text set on them: the extractor reads the passage
    as text (layout: a picture holding prose is a text box), so the photo itself would be lost.
    Each becomes a picture block that takes none of the words. A box drawn as an image to hold
    the text (a plain or graded fill, not a photo: render.elements._photo_split) is not one."""
    if p.method == "ocr" or not p.image_regions:
        return []
    from app.render.elements import photo_boxes

    def cover(a, b) -> float:
        w = min(a[2], b[2]) - max(a[0], b[0])
        h = min(a[3], b[3]) - max(a[1], b[1])
        return max(0.0, w) * max(0.0, h)
    photos = photo_boxes(page)
    # (a box of a table drawn as boxes, drawn as an image, is one of its cells: no backdrop)
    charts = [e.bbox for e in els if isinstance(e, layout.ChartEl) or (isinstance(e, layout.TableEl) and e.boxed)]
    out = []
    for r in p.image_regions:
        area = (r[2] - r[0]) * (r[3] - r[1])
        if not area or any(cover(r, c) >= 0.8 * area for c in charts) or any(cover(r, o.bbox) >= 0.8 * area for o in out):
            continue
        if any(cover(r, ph) >= 0.8 * area for ph in photos) and not _hugs_its_words(r, p.words) \
                and not _plain_image_at(r, page):
            out.append(_BackdropEl(tuple(r), extracted=False, labels=[], axis=[], from_image=True))
    # A band across the page's full width lying on a photo that fills the page (a strip of the
    # slide's template laid over its foot) is part of that photo's backdrop, never a second one
    # that cuts the photo in two with the passage between the halves.
    pw, ph_ = p.width, p.height
    full = [o.bbox for o in out if (o.bbox[2] - o.bbox[0]) * (o.bbox[3] - o.bbox[1]) >= PAGE_SIZED * pw * ph_]
    return [o for o in out if o.bbox in full or not (o.bbox[2] - o.bbox[0] >= BAND_ACROSS * pw
                                                      and any(cover(o.bbox, f) >= 0.95 * (o.bbox[2] - o.bbox[0]) * (o.bbox[3] - o.bbox[1])
                                                              for f in full))]


BAND_ACROSS = 0.95     # a band runs (nearly) the page's full width


def _plain_image_at(r, page: pymupdf.Page) -> bool:
    """The region is an image of its own placed right there (its box within a point of the
    region's, as pdf._image_regions finds them), and none of those images is a photo: each is a
    plain or graded fill (its detail under the document's photo split, render.elements.photo_boxes;
    an inline image, which has no reference to measure, the same). Such a box is drawn to hold the
    words set on it (a gradient box under a slide's closing lines), even where it lies on a photo
    that fills the page (the slide's template background): no photo behind a passage."""
    from app.render.elements import _photo_split, picture_detail
    try:
        infos = page.get_image_info(xrefs=True)
    except Exception:  # noqa: BLE001 - unknown images: as before
        return False
    own = [i for i in infos if all(abs(i["bbox"][k] - r[k]) <= 1.0 for k in range(4))]
    if not own:
        return False
    split = _photo_split(page.parent)
    for i in own:
        d = picture_detail(page.parent, i["xref"]) if i.get("xref") else None
        if d is not None and split is not None and d >= split:
            return False
    return True


def _printed_lines(words: list) -> list[list]:
    """Words in reading order cut into the lines they are printed on: a word that starts below the
    middle of the word before it starts a new line (the next line of a name set over several)."""
    out: list[list] = []
    for w in words:
        if out and w.bbox[1] < (out[-1][-1].bbox[1] + out[-1][-1].bbox[3]) / 2:
            out[-1].append(w)
        else:
            out.append([w])
    return out


def _hugs_its_words(r, words: list) -> bool:
    """A banner drawn as an image (shaded, so it has some detail) that holds a line or two of words
    and hugs them — they run across at least half of it, and it is no taller than they are plus two
    of their lines (render.elements._label_bar) — is the ground of those words, not a photo behind
    a passage: shown as a picture it is an empty bar with its words apart from it."""
    on = [w for w in words if r[0] <= w.xc <= r[2] and r[1] <= w.yc <= r[3]]
    if not on:
        return False
    lh = statistics.median(w.bbox[3] - w.bbox[1] for w in on)
    x0, x1 = min(w.bbox[0] for w in on), max(w.bbox[2] for w in on)
    y0, y1 = min(w.bbox[1] for w in on), max(w.bbox[3] for w in on)
    return x1 - x0 >= 0.5 * (r[2] - r[0]) and (r[3] - r[1]) <= (y1 - y0) + 2 * lh and (y1 - y0) <= 3 * lh


class _BackdropEl(layout.ChartEl):
    """A photo behind a passage of text (see _backdrop_pictures)."""


class _LogoEl(layout.ChartEl):
    """Small pictures set together (logos, badges): shown, but not what makes a page a picture
    page (site.design_led_pages)."""


def _combine_small_charts(charts: list[dict]) -> None:
    """Small charts on one page that share the same axis ("Snacks", "Spices", … each over
    2020 2025 2030 2035) read as one table: a row per chart (its name), a column per axis label
    — or, when the axis is the longer list, a row per axis label and a column per chart.
    The first chart carries it as `series_table`; the others point to it (`series_of`). Nothing
    is re-read: the cells are the charts' own value runs. Charts without a name, or whose
    values don't each sit over one distinct axis label, are left as they are."""
    def axis_of(c: dict) -> tuple | None:
        labels = [p.get("label_text") or "" for p in c.get("points") or []]
        if len(labels) < 2 or "" in labels or len(set(labels)) != len(labels):
            return None
        return tuple(labels)
    groups: dict[tuple, list[dict]] = {}
    for c in charts:
        if c.get("extracted") and c.get("title") and not c.get("from_table") and axis_of(c):
            groups.setdefault(axis_of(c), []).append(c)
    for axis, members in groups.items():
        if len(members) < 2:
            continue
        first = members[0]
        if len(axis) > len(members):
            # More categories than charts ("PBT", "PAT", "Market Cap." over eleven years): a row
            # per category and a column per chart, so the table runs down the page, not across it.
            first["series_table"] = {
                "columns": [c["title"] for c in members],
                "rows": [{"label": p["label"], "cells": [c["points"][k]["value"] for c in members]}
                         for k, p in enumerate(first["points"])],
            }
        else:
            first["series_table"] = {
                "columns": [p["label"] for p in first["points"]],
                "rows": [{"label": c["title"], "cells": [p["value"] for p in c["points"]]} for c in members],
            }
        for c in members[1:]:
            c["series_of"] = first["id"]


def _band_ornaments(pages: list[PageData]) -> dict[int, set[int]]:
    """{page: {id(word)}} for the ornaments of a running header or footer: words with no letter
    and no digit (Unicode categories L and N: only separators or symbols) in the page's top or bottom band
    (layout.BAND) that recur at the same place on as many pages as a running footer does
    (layout.header_footer_words: half of them). "The same place": centres apart by less than the
    word's own height, so a "|" moved a little by a wider page number ("| 9 |", "| 19 |") still
    counts. Elsewhere on a page such marks stay where they are."""
    marks = {p.number: [w for w in p.words if not any(unicodedata.category(c)[0] in "LN" for c in w.text)
                        and (w.bbox[3] < p.height * layout.BAND or w.bbox[1] > p.height * (1 - layout.BAND))]
             for p in pages}
    need = max(2, len(pages) // 2)
    out: dict[int, set[int]] = {}
    for n, ws in marks.items():
        for w in ws:
            same = sum(1 for m, others in marks.items()
                       if any(abs(o.xc - w.xc) < w.h and abs(o.yc - w.yc) < w.h and o.text == w.text for o in others))
            if len(pages) >= 2 and same >= need:
                out.setdefault(n, set()).add(id(w))
    return out


FOOT = 0.15      # the foot of a page: its bottom 15% (twice the running header/footer band, layout.BAND)
NOTE_SIZE = 0.85  # a note's type is a clear step down from the body text (as a heading's is a step up)


NOTE_PARA_LINES = 4   # a note of this many lines or more may be a paragraph that wraps (note_block)
NOTE_EDGE = 1.5       # type sizes: a line ending this close to a note's right edge runs to it


def note_separators(lines: list[list[Word]], size: float) -> list[str]:
    """What goes before each line of a note (note_block): "" before the first, a space before a
    line the note only wraps onto, a line break before one the PDF starts on purpose. A note set
    as a paragraph (NOTE_PARA_LINES lines or more) wraps where the line above runs to the note's
    right edge, mid-sentence, its next word no longer fitting (layout.ends_short); a shorter
    note keeps every line as the PDF sets it ("*Financial Year: Apr-Mar" over "Source: IMF WEO")."""
    out = [""]
    reach = max((max(w.bbox[2] for w in ln) for ln in lines if ln), default=0.0)
    for k in range(1, len(lines)):
        above, ln = lines[k - 1], lines[k]
        text = " ".join(w.text for w in above).rstrip()
        rights = [max(w.bbox[2] for w in l) for l in lines[:k] if l]
        # (a line opened by a label — "LY:" under "CY: …" — starts a note line of its own)
        label = next((k for k, w in enumerate(ln[:3]) if w.text.rstrip().endswith(":")), None) is not None
        wraps = len(lines) >= NOTE_PARA_LINES and bool(above) and bool(ln) and bool(text) and not label \
            and text[-1] not in ".:;!?" and rights[-1] >= reach - NOTE_EDGE * size \
            and not layout.ends_short(rights, list(ln), size, text, reach)
        out.append(" " if wraps else "\n")
    return out


def _footnotes(els: list, body: float, page_height: float) -> set[int]:
    """{id(element)} of the page's source lines and footnotes: the text set at the foot of the
    page, below everything else on it, in type clearly smaller than the report's body text, and
    not a list item ("*Financial
    Year: Apr-Mar  Source: IMF WEO", "^Annual Run rate basis GMV", "Exceptional items: CY: … LY:
    …"). Read from the bottom of the page up, they end at the first thing that isn't such text.
    Decided by type size and position only, never by what the words say."""
    if not body:
        return set()
    out: set[int] = set()
    for e in sorted(els, key=lambda e: -e.bbox[3]):
        # (to a tenth of a point, as the PDF's sizes are given: a 9 pt note under 10.6 pt text is
        # the step down it is set to be)
        small = isinstance(e, layout.TextEl) and e.kind == "paragraph" and e.words and \
            max(w.size for w in e.words) <= NOTE_SIZE * body + 0.1 and e.list_level is None and \
            not layout.list_item(" ".join(w.text for w in e.lines[0]))
        if not small or e.bbox[3] < (1 - FOOT) * page_height:
            break
        out.add(id(e))
    return out


def _stacked_notes(els: list, notes: set[int]) -> tuple[list, set[int]]:
    """A foot note's lines stacked one right under the other at one left edge ("Exceptional
    items:" / "CY: …" / "LY: …"), read as separate lines (each ended short: layout.short_line),
    are one note again, its lines kept as the PDF sets them (note_block). Notes set apart stay
    apart."""
    out: list = []
    keep: set[int] = set()
    for e in els:
        prev = out[-1] if out else None
        if prev is not None and id(e) in notes and id(prev) in keep and isinstance(e, layout.TextEl) \
                and isinstance(prev, layout.TextEl) and abs(e.size - prev.size) <= 0.5 \
                and abs(e.bbox[0] - prev.bbox[0]) <= 0.5 * e.size and -0.3 * e.size <= e.bbox[1] - prev.bbox[3] <= 0.8 * e.size:
            merged = layout.TextEl(prev.kind, prev.lines + e.lines, prev.size, prev.list_level)
            keep.discard(id(prev))
            out[-1] = merged
            keep.add(id(merged))
            continue
        out.append(e)
        if id(e) in notes:
            keep.add(id(e))
    return out, keep


def _reference_marks(els: list) -> set[str]:
    """The marks a page uses to refer to a footnote: a punctuation mark or symbol (by its Unicode
    category, not from a list of marks) set right after a word's letters or digits somewhere on
    the page ("VAAP*", "ARR^"). A list's bullet only ever starts a line; brackets and dashes are
    no references. The footnote that mark refers to is the foot line starting with it."""
    words: list[str] = []
    for e in els:
        for ln in getattr(e, "lines", None) or []:
            words += [w.text for w in ln]
        for attr in ("labels", "axis", "title", "caption_words", "corner_words"):
            words += [w.text for w in getattr(e, attr, None) or []]
    out: set[str] = set()
    for t in words:
        for i in range(1, len(t)):
            c = t[i]
            if t[i - 1].isalnum() and not c.isalnum() and unicodedata.category(c)[0] in "PS" \
                    and unicodedata.category(c) not in ("Ps", "Pe", "Pd"):
                out.add(c)
    return out


def _marked_notes_off_charts(els: list, body: float, page_height: float) -> list:
    """Footnotes the page reader took into a chart or a slide drawn as one picture ("*Owned by
    ITC", "^Annual RunRate basis Q2 FY27" at its foot): a line at the foot of the page, in type
    clearly smaller than the body text, that starts with a footnote mark. Taken out of the
    chart's words as text elements of their own, so they are kept as notes (_footnotes)."""
    if not body:
        return []
    out = []
    marks = _reference_marks(els)
    if not marks:
        return []
    for e in els:
        if not isinstance(e, layout.ChartEl) or not e.axis:
            continue
        taken: set[int] = set()
        foot = [w for w in e.axis if w.bbox[1] >= (1 - FOOT) * page_height and w.size <= NOTE_SIZE * body]
        for ln in layout.group_lines(foot):
            for seg in layout.split_segments(ln, max(14.0, 2.2 * statistics.median(w.h for w in ln))):
                if seg.words and seg.words[0].text[:1] in marks and any(c.isalpha() for w in seg.words for c in w.text):
                    out.append(layout.TextEl("paragraph", [list(seg.words)], max(w.size for w in seg.words)))
                    taken |= {id(w) for w in seg.words}
        if taken:
            e.axis = [w for w in e.axis if id(w) not in taken]
    return out


def _read_off_a_photo(el: layout.TextEl, smallest: float) -> bool:
    """OCR text read off a photo or screenshot on a scanned slide (a phone screen, a pack), not
    the page's own words: set smaller than the smallest type of the document's own text layer
    (see `extract`) and read uncertainly (under the confidence OCR read off a picture is trusted
    at, noise.LOGO_TRUST_CONF), or too small to read at all (under half that type). A scanned
    page of small but clear print keeps its words."""
    if not smallest or not el.words:
        return False
    size = statistics.median(w.size for w in el.words)
    return size < smallest / 2 or (size < smallest and statistics.mean(w.conf for w in el.words) < noise.LOGO_TRUST_CONF)


def _excluded(w: Word, reason: str | None) -> dict:
    e = {"text": w.text, "bbox": _bbox(w.bbox)}
    if reason:
        e["reason"] = reason
    return e


def _legible(p: PageData, els: list, smallest: float = 0.0) -> list:
    """The page's elements that can be its title: OCR read off a logo or a texture ("imX"), or
    off a photo, is never one (it is dropped as the page is read), so a scanned page is titled
    by its largest legible line instead."""
    return [e for e in els if not (p.method == "ocr" and isinstance(e, layout.TextEl)
                                   and (_ocr_garbage_text(e) or _read_off_a_photo(e, smallest)))]


def _heading_tails(els: list, keep: tuple = ()) -> list:
    """A heading that stops mid-phrase ("Q21. … philosophy & Environment, Social &") carries on
    into the first text after it when only pictures stand between them and that text is one line
    set in the heading's type (size and weight), under it and starting within its width: the
    heading's last line, set under the picture the PDF put in its way ("Governance (ESG)
    credentials."). Without a picture between them the page reader joins such lines already.
    Elements in `keep` (the page's title and title bar, matched by identity later) are left as they are."""
    out = list(els)
    i = -1
    while i + 1 < len(out):
        i += 1
        e = out[i]
        if any(e is k for k in keep if k is not None):
            continue
        if not (isinstance(e, layout.TextEl) and e.lines and e.list_level is None
                and (e.kind == "heading" or layout._QMARK.match(" ".join(w.text for w in e.words)))
                and layout.unfinished(" ".join(w.text for w in e.words))):
            continue
        j = i + 1
        while j < len(out) and isinstance(out[j], layout.ChartEl):
            j += 1
        if j == i + 1 or j >= len(out):
            continue
        n = out[j]
        bold = 2 * sum(w.bold for w in e.words) >= len(e.words)
        if isinstance(n, layout.TextEl) and n.kind == "paragraph" and len(n.lines) == 1 and n.list_level is None \
                and abs(n.size - e.size) <= 0.5 and (2 * sum(w.bold for w in n.words) >= len(n.words)) == bold \
                and n.bbox[1] >= e.bbox[3] and e.bbox[0] - 1 <= n.bbox[0] < e.bbox[2]:
            out[i] = layout.TextEl(e.kind, e.lines + n.lines, e.size, e.list_level)
            del out[j]
    return out


def _band_labels(els: list, boxes: list, keep: tuple = ()) -> list:
    """A photo tile's label: a line set on a band drawn right under a picture (a drawn box that
    starts at the picture's foot, no more than a line of the label's type below it, edge to edge
    with it), within the picture's width ("Environmental Stewardship" on the green band under its
    photo). It names the
    picture, not a part of the page: its text, never a section heading. A heading under a picture
    with no band of its own (a card's title on the page) stays a heading. Elements in `keep` stay."""
    pics = [e for e in els if isinstance(e, layout.ChartEl)]
    out = []
    for e in els:
        if isinstance(e, layout.TextEl) and e.kind == "heading" and e.lines and not any(e is k for k in keep if k is not None):
            x0, y0, x1, y1 = e.bbox
            for c in pics:
                cx0, _cy0, cx1, cy1 = c.bbox
                if not (x0 >= cx0 - 2 and x1 <= cx1 + 2 and cy1 - 2 <= y0 <= cy1 + 1.5 * e.size):
                    continue
                # (the band as wide as the picture, edge to edge: a pill set under a banner that runs
                # across the slide is the banner's neighbour, not its label; its top at the picture's
                # foot, or tucked under it by up to a line of the label's type — a band drawn first
                # with the photo laid over its top edge)
                if any(layout._in_panel(e, b) and cy1 - e.size <= b[1] <= cy1 + e.size
                       and abs(b[0] - cx0) <= e.size and abs(b[2] - cx1) <= e.size for b in boxes):
                    e = layout.TextEl("paragraph", e.lines, e.size, e.list_level)
                    break
        out.append(e)
    return out


def _open_quote(text: str) -> bool:
    """The text stops inside a quotation: the last quote mark in it opens one (Unicode initial
    punctuation, "‘A" in "… CDP Forest ‘A"), so the words after it are still the quote's."""
    marks = [c for c in text if unicodedata.category(c) in ("Pi", "Pf")]
    return bool(marks) and unicodedata.category(marks[-1]) == "Pi"


def _heading_runons(els: list, keep: tuple = ()) -> list:
    """A sentence the page reader cut into a heading and the text around it: two blocks one right
    under the other, in the same type (size, colour, weight), at one left edge, at least one of
    them read as a heading, where the first does not end where the second begins — the second
    starts in lower case, or the first stops mid-phrase or inside a quotation ("Anchored on the
    values of trusteeship, transparency, ethical corporate" / "citizenship, empowerment &
    accountability and control."; a pull quote "… its debut on the CDP Forest ‘A" / "List’ and
    becoming …"): one block, never a heading cut mid-sentence with its end as text. A heading
    still when it is a heading's length; a passage set large (`layout._reads_as_text`) is a
    paragraph. Elements in `keep` stay as they are."""
    out: list = []
    for e in els:
        prev = out[-1] if out else None
        if isinstance(prev, layout.TextEl) and isinstance(e, layout.TextEl) and "heading" in (prev.kind, e.kind) \
                and prev.lines and e.lines and prev.list_level is None and e.list_level is None \
                and not any(prev is k or e is k for k in keep if k is not None) \
                and abs(prev.size - e.size) <= 0.5 and page_titles._ink(prev.words) == page_titles._ink(e.words) \
                and (2 * sum(w.bold for w in prev.words) >= len(prev.words)) == (2 * sum(w.bold for w in e.words) >= len(e.words)) \
                and -0.25 * prev.size <= e.bbox[1] - prev.bbox[3] <= 0.5 * prev.size \
                and abs(e.bbox[0] - prev.bbox[0]) <= 0.5 * prev.size:
            first, then = " ".join(w.text for w in prev.words), " ".join(w.text for w in e.words)
            lower = next((c.islower() for c in then if c.isalpha()), False)     # its first letter
            # (or the first is running text that has not ended its sentence, and so is the second)
            # (a figure with its sign, "70+", is no phrase that runs on: words only)
            if sum(c.isalpha() for c in first) < sum(c.isdigit() for c in first) + 2:
                out.append(e)
                continue
            if lower or (not first.rstrip().endswith((".", "!", "?", ";", ":"))
                                               and (layout.unfinished(first) or _open_quote(first)
                                                    or (layout._reads_as_text(prev) and layout._reads_as_text(e)))):
                whole = layout.TextEl("heading", prev.lines + e.lines, prev.size)
                out[-1] = layout.TextEl("paragraph", whole.lines, whole.size) if layout._reads_as_text(whole) else whole
                continue
        out.append(e)
    return out


def _trailing_heads(els: list) -> list:
    """A paragraph whose last line is a short phrase set wholly in bold, after a line in the
    paragraph's own type that ends a sentence ("… recognised in the Statement of Profit and
    Loss." over a bold "Other Intangible Assets"), ends before it: that line is the heading of
    the text that follows, on a line of its own as the PDF sets it, never glued to the end of the
    paragraph above. Its own line, as a paragraph (sections are not changed)."""
    out = []
    for e in els:
        if isinstance(e, layout.TextEl) and e.kind == "paragraph" and e.list_level is None and len(e.lines) >= 2:
            last, before = e.lines[-1], e.lines[-2]
            text = " ".join(w.text for w in last)
            if last and before and all(w.bold for w in last) and not any(w.bold for w in before) \
                    and before[-1].text.rstrip("”’\")'").endswith((".", ";", "!", "?")) \
                    and len(last) <= layout.LABEL_MAX_WORDS and page_titles.is_wordy(text, last) \
                    and not text.rstrip().endswith((".", ";", "!", "?")):
                out += [layout.TextEl("paragraph", e.lines[:-1], e.size), layout.TextEl("paragraph", [last], e.size)]
                continue
        out.append(e)
    return out


def _heading_art_only(sec: dict) -> bool:
    """A section holding nothing but the heading's own artwork: pictures (not read for data) that
    the heading is set on or against — its box meets theirs (a tile with its name and an icon) —
    lying with it or under it, not above it (a logo at the top of the page that the heading
    merely touches belongs to the page, not to the heading). It is as empty as a heading alone,
    so the smaller line under it is still its subheading ("World-Class Talent" on its icon tile,
    "Material Issues Addressed" under it), never a section of its own that splits the tile's panel."""
    hb = (sec.get("source") or {}).get("bbox")
    if not hb or not sec["blocks"]:
        return False
    for blk in sec["blocks"]:
        bb = (blk.get("source") or {}).get("bbox")
        if blk.get("type") != "chart" or blk.get("extracted") or blk.get("texts") or blk.get("points") or not bb \
                or min(bb[2], hb[2]) - max(bb[0], hb[0]) <= 0 or min(bb[3], hb[3]) - max(bb[1], hb[1]) <= 0 \
                or (bb[1] + bb[3]) / 2 < hb[1]:
            return False
    return True


def _continued_headings(sections: list[dict]) -> None:
    """A heading that repeats the heading before it with only a bracketed note after it ("1.
    Material Accounting Policies (Contd.)") carries that section on over the page break: no new
    heading of its own (its page still opens a section, untitled, so its content stays under
    the page's anchor). Decided by the text and the brackets alone, never by the note's words.
    The line itself is the PDF's text and stays where it is printed: the first paragraph of that
    section, set as the PDF sets it (its words and its number are on the page, only no heading)."""
    last = ""
    taken = [int(b["id"][1:]) for x in sections for b in x.get("blocks", []) if re.fullmatch(r"b\d+", str(b.get("id")))]
    next_no = max(taken, default=0) + 1
    for s in sections:
        text = (s.get("heading_text") or "").strip()
        if not text:
            continue
        m = re.fullmatch(r"(.+?)\s*\([^()]*\)", text)
        # (only the heading the text before it runs under: the section it carries on)
        if m and last and page_titles.key(m.group(1)) == last and not s.get("page_title") and not s.get("subheading"):
            line = {"id": f"b{next_no}", "type": "paragraph", "runs": s["heading"],
                    "source": {k: v for k, v in (s.get("source") or {}).items() if k in ("page", "bbox")}}
            next_no += 1
            s["blocks"] = [line] + s.get("blocks", [])
            s["heading"], s["heading_text"] = [], ""
            continue
        last = page_titles.key(text)


def _numbered_title(el: layout.TextEl) -> bool:
    """A numbered section's title set as its own line: a section number ("5.", "1.2") then a
    capitalised title of a few words, all in bold ("5. Loans", "1. Material Accounting Policies
    (Contd.)"): a heading, though set at body size. A numbered sentence is longer, or not bold."""
    if len(el.lines) != 1 or not 2 <= len(el.words) <= 8 or not all(w.bold for w in el.words):
        return False
    first, nxt = el.words[0].text, el.words[1].text
    return bool(re.fullmatch(r"\d{1,3}(\.\d{1,3})*\.?", first)) and nxt[:1].isupper()


def _raised_refs(runs: list[dict], figures: dict) -> tuple[list[str], list[str]]:
    """(the raised note numbers a passage opens its lines with — a footnote's own numbers — and the
    raised note numbers it refers to inside its text), as printed ("2", "3")."""
    lead, inner = [], []
    at_start = True
    for r in runs:
        if "f" in r:
            f = figures.get(r["f"]) or {}
            if f.get("sup"):
                (lead if at_start else inner).append(f["raw"])
            at_start = False
        elif r.get("t", "").strip():
            # (a note set over lines starts each with its number: "2 Annual Revenue…" / "3 Set up…")
            at_start = r["t"].endswith("\n")
    return lead, inner


def _notes_with_their_references(sections: list[dict], figures: dict) -> None:
    """A footnote opened by a raised note number ("3 Annual Revenue Runrate") goes with the section
    whose text refers to it on its page ("… with ARR3 clocking …"), right after that section's last
    block on the page, when another section on the page took it in reading order (a question that
    starts under the reference, a page of answers cut into one web page each). The note's figures
    move with it. A note whose numbers are referred to from more than one section, or from none,
    stays where it is."""
    for k, s in enumerate(sections):
        for blk in list(s["blocks"]):
            if not blk.get("footnote"):
                continue
            nums, _ = _raised_refs(blk.get("runs") or [], figures)
            if not nums:
                continue
            page = blk["source"]["page"]
            homes = set()
            for j, other in enumerate(sections[:k + 1]):
                for x in other["blocks"]:
                    if x is blk or x.get("footnote") or x["source"].get("page") != page:
                        continue
                    _, refs = _raised_refs(x.get("runs") or [], figures)
                    if set(refs) & set(nums):
                        homes.add(j)
            if len(homes) != 1 or k in homes:
                continue
            home = sections[homes.pop()]
            s["blocks"].remove(blk)
            at = max(i for i, x in enumerate(home["blocks"]) if x["source"].get("page") == page)
            home["blocks"].insert(at + 1, blk)
            for r in blk.get("runs") or []:
                if "f" in r and r["f"] in figures:
                    figures[r["f"]]["section_id"] = home["id"]


TITLE_ROW_WORDS = 16   # a note's title in a table's name column is a name, not a passage


def _numbered_title_words(words: list[Word]) -> bool:
    """A table row named by a numbered note's title, set in bold ("3A. Property, Plant and
    Equipment", "3B. Capital work-in-progress", "5. Loans", "1. Segment Revenue"): a note number —
    digits, perhaps a capital letter after them ("3A"), a point — then a capitalised name of a few
    words. Notes of a statement share one table on a page (their values in the same columns): the
    row is the note's heading inside the table, whether its values are on it or under it
    (table_block marks it "title"; the page shows it as a heading without cutting the table)."""
    ws = [w for w in words if not w.sup]           # (a raised note reference is no part of the name)
    if not 2 <= len(ws) <= TITLE_ROW_WORDS or not all(w.bold for w in ws if any(ch.isalnum() for ch in w.text)):
        return False
    return bool(re.fullmatch(r"\d{1,3}[A-Z]?(\.\d{1,3})*\.", ws[0].text)) and ws[1].text[:1].isupper()


def _ocr_garbage_text(el: layout.TextEl) -> bool:
    """An OCR heading that doesn't read as words or was read with low confidence (a logo read
    as "MENA"), or a short paragraph (<= 4 words) that doesn't read as words and was read with
    low confidence."""
    if el.kind == "heading":
        return not noise.plausible_ocr_heading(el.words) or \
            statistics.mean(w.conf for w in el.words) < noise.OCR_LOW_CONF
    ws = el.words
    return len(ws) <= 4 and statistics.mean(w.conf for w in ws) < 0.6 and not noise.plausible_ocr_heading(ws)


def _sample(s: dict) -> str:
    texts = []
    for blk in s["blocks"][:2]:
        for r in blk.get("runs", [])[:20]:
            if "t" in r:
                texts.append(r["t"])
    return "".join(texts)[:300]


def _slug(text: str) -> str:
    t = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return t[:60].strip("-")


def _dedupe_slugs(sections: list[dict]) -> None:
    """Unique slugs. A heading repeated in the report (the cover's "Q2 FY27 Results" and a
    divider's) takes in its subheading's words ("q2-fy27-results-headline-financials-…") before
    falling back to a counter."""
    taken = {s["slug"] for s in sections}
    seen: dict[str, int] = {}
    for s in sections:
        base = s["slug"] or "section"
        longer = _slug(f"{s.get('heading_text') or ''} {s.get('subheading_text') or ''}")
        if base in seen and s.get("subheading_text") and longer and longer != base and longer not in taken:
            s["slug"] = longer
            taken.add(longer)
            continue
        if base in seen:
            seen[base] += 1
            s["slug"] = f"{base}-{seen[base] + 1}"
        else:
            seen[base] = 0


PERIOD_LABELS = {"q1": "Q1", "q2": "Q2", "q3": "Q3", "q4": "Q4", "h1": "H1", "h2": "H2", "9m": "9M", "fy": ""}


def period_label(period: str, fy: int, fy_label: str | None = None) -> str:
    """'Q2 FY2026', or with the company's own way of writing the year: 'Q2 FY26', 'FY2025-26'."""
    p = PERIOD_LABELS[period]
    return f"{p} {fy_label or f'FY{fy}'}".strip()


def schema_sha256(schema: dict) -> str:
    return hashlib.sha256(json.dumps(schema, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def figure_digits_in_runs(runs: list[dict]) -> bool:
    return any("t" in r and has_digit(r["t"]) for r in runs)


def render_page_png(pdf_bytes: bytes, page: int, zoom: float = 1.5) -> bytes:
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    return doc[page - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")

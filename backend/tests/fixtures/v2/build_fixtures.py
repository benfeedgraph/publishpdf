"""Writes the hand-made v2 report documents the v2 renderer is tested on (deck.json, statements.json
and their picture files in images/), in the shape app/v2/assemble.py writes (local/v2-assemble):

  - sections[]: one per topic over consecutive pages: id, heading (runs), heading_text, slug, pages,
    blocks; each page's start is a `page_marker` block ({page}; `again` when the page began in the
    section before), or a `page_start` marker on the list item / table page group / chart note it
    starts in, or a paragraph's `breaks` [{at, page}];
  - text as elements {"runs", "ids"}: a heading or paragraph's runs, a chart's title, a table's
    caption, a tile's value and label, an image's caption, a diagram node;
  - list: ordered, start, items [{level, page, marker?, runs, ids}];
  - table: columns, unit (a unit name, never shown as text), page_groups [{page, page_start?,
    caption?, notes?, header_rows: [[{colspan, runs, ids}]], rows: [{cells: [{runs, ids}]}],
    repeat_header?}] (a row's first cell is its name);
  - chart: chart_kind, title, unit, categories / series entries ({name, runs, ids}, or
    {name, model_runs, from_picture}), points {category, series, value, figure, source text_layer |
    picture, runs | model_runs}, notes (paragraph blocks), images (the chart's own picture);
  - diagram: diagram_kind, title, nodes [{index, runs, ids}], edges; image: image_kind, images
    [{id, file, xref, bbox}], caption, alt; kpi_tiles: tiles [{value, label}];
  - every digit is a figure in figures{} (raw as printed, value normalised, page, method).

Run:  python3 -I backend/tests/fixtures/v2/build_fixtures.py   (from the repo root; pure Python)
"""

from __future__ import annotations

import json
import re
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
NUM = re.compile(r"^\(?[-−]?\d[\d,]*(?:\.\d+)?%?\)?$")


class Doc:
    def __init__(self, meta: dict, pages: list[dict]):
        self.meta = meta
        self.pages = pages
        self.figures: dict[str, dict] = {}
        self.sections: list[dict] = []
        self.page = 1
        self.sid = None
        self.nb = 0
        self.npiece: dict[int, int] = {}

    # every digit a figure: a chunk of text holding a digit is one figure, as printed
    def fig(self, raw: str, method: str = "text_layer") -> str:
        fid = f"f{len(self.figures) + 1}"
        f = {"id": fid, "raw": raw, "source": {"page": self.page, "bbox": [0, 0, 0, 0]}, "method": method,
             "confidence": 1.0 if method == "text_layer" else 0.8, "status": "active", "section_id": self.sid}
        if NUM.match(raw):
            v = raw.strip("()").replace(",", "").replace("−", "-").rstrip("%")
            neg = raw.startswith("(") or v.startswith("-")
            v = v.lstrip("-")
            f.update(kind="percent" if raw.rstrip(")").endswith("%") else "number", value=("-" if neg else "") + v,
                     negative=neg)
        else:
            f.update(kind="period" if re.match(r"^(Q[1-4]|H[12]|FY|9M)", raw) else "identifier", value=None)
        self.figures[fid] = f
        return fid

    def r(self, text: str, method: str = "text_layer") -> list[dict]:
        out: list[dict] = []
        pos = 0
        for m in re.finditer(r"\S*\d\S*", text):
            chunk = m.group()
            lead = re.match(r"^[^\w(\-−]*", chunk).group()
            core = chunk[len(lead):]
            trail = re.search(r"[.,;:!?]*$", core).group()
            core = core[: len(core) - len(trail)] if trail else core
            if core.startswith("(") and not NUM.match(core):
                lead += "("
                core = core[1:]
                if core.endswith(")"):
                    trail = ")" + trail
                    core = core[:-1]
            if core.endswith(")") and "(" not in core:
                trail = ")" + trail
                core = core[:-1]
            pre = text[pos:m.start()] + lead
            if pre:
                out.append({"t": pre})
            out.append({"f": self.fig(core, method)})
            if trail:
                out.append({"t": trail})
            pos = m.end()
        if text[pos:]:
            out.append({"t": text[pos:]})
        merged: list[dict] = []
        for x in out:
            if "t" in x and merged and "t" in merged[-1]:
                merged[-1]["t"] += x["t"]
            else:
                merged.append(x)
        return merged

    def pid(self, kind: str = "t") -> str:
        self.npiece[self.page] = self.npiece.get(self.page, 0) + 1
        return f"p{self.page}-{kind}{self.npiece[self.page]}"

    def el(self, text: str, method: str = "text_layer") -> dict:
        """An element: the runs of one text piece, and its id."""
        return {"runs": self.r(text, method), "ids": [self.pid()]}

    def section(self, heading: str, pages: list[int], again: bool = False) -> dict:
        self.sid = f"s{len(self.sections) + 1}"
        self.page = pages[0]
        hd = self.el(heading) if heading else {"runs": [], "ids": []}
        s = {"id": self.sid, "type": "other", "heading": hd["runs"], "heading_ids": hd["ids"], "heading_text": heading,
             "order": len(self.sections) + 1, "slug": re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-"),
             "pages": pages, "source": {"page": pages[0], "bbox": [0, 0, 0, 0]}, "blocks": []}
        self.sections.append(s)
        self.marker(pages[0], again=again)
        return s

    def marker(self, page: int, again: bool = False) -> dict:
        self.page = page
        return self.block("page_marker", page=page, ids=[], **({"again": True} if again else {}))

    def block(self, type_: str, **kw) -> dict:
        self.nb += 1
        b = {"id": f"{self.sid}b{self.nb}", "type": type_, **kw, "source": {"page": self.page, "bbox": [0, 0, 0, 0]}}
        b.setdefault("ids", [])
        self.sections[-1]["blocks"].append(b)
        return b

    def para(self, text: str, role: str = "paragraph", **kw) -> dict:
        e = self.el(text)
        return self.block("paragraph", role=role, runs=e["runs"], ids=e["ids"], **kw)

    def note(self, text: str, role: str = "footnote", page_start: int | None = None) -> dict:
        e = self.el(text)
        self.nb += 1
        out = {"id": f"{self.sid}b{self.nb}", "type": "paragraph", "role": role, "runs": e["runs"], "ids": e["ids"],
               "source": {"page": self.page, "bbox": [0, 0, 0, 0]}}
        if page_start:
            out = {"page_start": {"page": page_start}, **out}
        return out

    def chart(self, kind: str, title: str, unit: str | None, series: list[str], points: list, notes=(), image=None,
              picture=(), title_from_picture: bool = False) -> dict:
        """points: (category, series index or None, printed value); `picture`: the (category, series)
        whose value is read from the chart's picture (a figure with method picture)."""
        cats: list[str] = []
        for lab, _, _ in points:
            if lab not in cats:
                cats.append(lab)
        entry = lambda name: {"name": name, **self.el(name)}  # noqa: E731
        pts = []
        cat_entries = [entry(c) for c in cats]
        ser_entries = [entry(x) for x in series]
        for lab, si, val in points:
            pt = {"category": cats.index(lab), "series": si, "value": val}
            if (lab, si) in picture:
                runs = self.r(val, "picture")
                pt.update(figure=runs[0]["f"], source="picture", value_id=None, model_runs=runs)
            else:
                e = self.el(val)
                pt.update(figure=e["runs"][0]["f"], source="text_layer", value_id=e["ids"][0], **e)
            pts.append(pt)
        kw = {"chart_kind": kind, "categories": cat_entries, "series": ser_entries, "points": pts}
        if title:
            kw["title"] = self.el(title)
        if unit:
            kw["unit"] = unit
        if notes:
            kw["notes"] = [self.note(n) for n in notes]
        if image:
            kw["images"] = [{"id": self.pid("i"), "file": image, "xref": 7, "bbox": [0, 0, 0, 0]}]
        return self.block("chart", **kw)

    def image(self, kind: str, file: str, alt: str, caption: str | None = None, width=None, height=None) -> dict:
        kw = {"image_kind": kind, "images": [{"id": self.pid("i"), "file": file, "xref": 9, "bbox": [0, 0, 0, 0]}],
              "alt": alt}
        if caption:
            kw["caption"] = self.el(caption)
        if width:
            kw.update(width=width, height=height)
        return self.block("image", **kw)

    def dump(self, name: str) -> None:
        doc = {"schema_version": "2.0", "metadata": self.meta, "pages": self.pages, "sections": self.sections,
               "figures": self.figures}
        (HERE / name).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")


# ------------------------------------------------------------------ picture files (tiny PNGs)


def png(w: int, h: int, pixel) -> bytes:
    raw = b"".join(b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(w)) for y in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def pictures() -> None:
    d = HERE / "images"
    d.mkdir(exist_ok=True)
    (d / "p1-i1.png").write_bytes(png(480, 300, lambda x, y: (40 + x // 6, 90 + y // 5, 150 + (x + y) // 12)))
    (d / "p14-i1.png").write_bytes(png(160, 64, lambda x, y: (30, 60, 140) if (x // 16 + y // 16) % 2 else (240, 240, 245)))
    (d / "p14-i2.png").write_bytes(png(160, 64, lambda x, y: (170, 40, 50) if abs(x - 80) + abs(y - 32) < 30 else (245, 245, 245)))
    (d / "p14-i3.png").write_bytes(png(400, 260, lambda x, y: (60 + y // 3, 120 + x // 8, 90)))
    (d / "p13-i1.png").write_bytes(png(360, 300, lambda x, y: (200, 215, 230) if ((x - 180) ** 2 / 2 + (y - 150) ** 2) < 14000 else (250, 250, 250)))
    (d / "p3-i1.png").write_bytes(png(320, 200, lambda x, y: (230, 200 - y // 2, 120 + x // 4)))


# ------------------------------------------------------------------ the slide deck


def deck() -> None:
    meta = {"company": "Sample Industries Limited", "report_type": "investor_presentation", "fiscal_year": 2027,
            "period": "q2", "period_label": "Q2 FY27", "currency": "INR", "reporting_unit": "crore",
            "source_pdf": {"sha256": "0" * 64, "page_count": 14, "filename": "deck.pdf"},
            "extraction": {"timestamp": "2026-12-07T00:00:00Z", "pipeline_version": "v2", "methods": {}}, "version": 1}
    roles = {1: "cover", 3: "divider"}
    d = Doc(meta, [{"page": n, "page_role": roles.get(n, "content")} for n in range(1, 15)])

    d.section("Quarterly Results Presentation", [1])
    d.para("Q2 FY2027 | 30 October 2026", role="label")
    d.image("photo", "p1-i1.png", "Packaging line in the company's main plant", width=480, height=300)

    d.section("Highlights", [2])
    d.block("kpi_tiles", tiles=[{"value": d.el("₹21,256 cr"), "label": d.el("Gross Revenue"), "change": d.el("+8.4% YoY")},
                                {"value": d.el("6,830"), "label": d.el("Profit before tax (₹ cr)"), "change": d.el("+5.2%")},
                                {"value": d.el("4.12"), "label": d.el("Earnings per share (₹)")}])
    d.para("Revenue growth was broad based, with every operating segment growing over the same quarter last year; "
           "the cost of key inputs eased during the quarter.")

    d.section("Macro environment", [3])

    d.section("Global Growth moderating, divergences remain across Economies", [4])
    d.chart("bar_grouped", "Real GDP Growth (%)", "%", ["2025", "2026"],
            [("World", 0, "3.5"), ("World", 1, "3.1"), ("US", 0, "2.3"), ("US", 1, "2.3"),
             ("Euro Area", 0, "1.2"), ("Euro Area", 1, "1.1"), ("EMDE", 0, "4.5"), ("EMDE", 1, "3.7"),
             ("China", 0, "5.0"), ("China", 1, "4.5"), ("India", 0, "7.3"), ("India", 1, "7.2"), ("India*", 1, "7.8")],
            notes=["Source: IMF World Economic Outlook, October 2026", "*India on a fiscal year basis (FY27)"],
            picture={("EMDE", 1), ("India*", 1)})
    items = [("Growth in advanced economies slows as earlier tariff front-loading unwinds", 1),
             ("Emerging markets stay ahead, led by South Asia", 1),
             ("India expected to grow 7.8% in FY27, the fastest among large economies", 2)]
    d.block("list", ordered=False, start=None,
            items=[{"level": lvl, "page": 4, "marker": [{"t": "•"}], **d.el(t)} for t, lvl in items])

    d.section("Segment Revenue", [5])
    d.chart("bar_vertical", "Segment revenue, Q2 FY27 (₹ cr)", "₹ cr", [],
            [("Consumer goods", None, "5,792.4"), ("Industrial products", None, "2,118.6"), ("Services", None, "861.3"),
             ("Exports", None, "1,304.9"), ("Others", None, "412.0")], notes=["Segment revenue before inter-segment eliminations"])

    d.section("Margin bridge", [6])
    d.chart("bar_horizontal", "Change in operating margin, percentage points", None, [],
            [("Input costs", None, "-2.4"), ("Pricing", None, "3.1"), ("Product mix", None, "0.8"),
             ("Other expenses", None, "(0.6)"), ("Operating leverage", None, "1.2")])

    d.section("Revenue mix by market", [7])
    qs = ["Q2 FY26", "Q3 FY26", "Q4 FY26", "Q1 FY27", "Q2 FY27"]
    vals = [("642", "118", "40"), ("660", "121", "44"), ("701", "117", "39"), ("688", "125", "47"), ("735", "131", "52")]
    d.chart("bar_stacked", "Revenue by market (₹ cr)", None, ["Domestic", "Exports", "Other"],
            [(q, si, v[si]) for q, v in zip(qs, vals) for si in range(3)])

    d.section("Volume trend", [8])
    d.chart("line", "Volume growth (%)", "%", ["Category A", "Category B"],
            [(q, si, v) for q, vv in zip(qs, [("4.1", "2.0"), ("5.6", "1.4"), ("6.2", "-0.8"), ("5.9", "1.1"), ("7.0", "2.6")])
             for si, v in enumerate(vv)])

    d.section("Capacity utilisation", [9])
    d.chart("area", "Capacity utilisation (%)", "%", [], [(q, None, v) for q, v in zip(qs, ["71", "74", "78", "77", "82"])])

    d.section("Portfolio share", [10])
    d.chart("pie", "Share of revenue, Q2 FY27", None, [],
            [("Consumer goods", None, "49%"), ("Industrial products", None, "18%"), ("Exports", None, "11%"),
             ("Services", None, "7%"), ("Others", None, "15%")])

    d.section("Channel mix", [11])
    d.chart("donut", "Sales by channel", None, [],
            [("General trade", None, "58%"), ("Modern trade", None, "21%"), ("E-commerce", None, "14%"), ("Institutions", None, "7%")],
            picture={("Institutions", None)})

    d.section("Revenue and margin", [12])
    d.chart("combo_bar_line", "Revenue (₹ cr) and EBITDA margin (%)", None, ["Revenue", "EBITDA margin"],
            [(q, si, v) for q, vv in zip(qs, [("4,812", "33.9%"), ("5,004", "34.6%"), ("5,231", "35.2%"), ("5,118", "34.1%"),
                                              ("5,507", "35.8%")]) for si, v in enumerate(vv)])

    d.section("Presence and reach", [13])
    d.chart("map", "Distribution reach by region (outlets, lakh)", None, [],
            [("North", None, "18.2"), ("South", None, "21.7"), ("East", None, "12.4"), ("West", None, "16.9")], image="p13-i1.png")
    d.chart("funnel", "Consumer reach", None, [],
            [("Households reached", None, "250 mn"), ("Regular buyers", None, "120 mn"), ("Loyal buyers", None, "48 mn")])

    d.section("Creating value", [14])
    nodes = ["Sourcing: farm-linked sourcing from 2.1 million farmers", "Manufacturing: 42 plants with shared services",
             "Distribution: reach across 7 million outlets", "Consumers: brands in 250 million households"]
    d.block("diagram", diagram_kind="process_steps", title=d.el("How value is created"),
            nodes=[{"index": k, **d.el(t)} for k, t in enumerate(nodes)],
            edges=[{"from": 0, "to": 1}, {"from": 1, "to": 2}, {"from": 2, "to": 3}])
    d.block("diagram", diagram_kind="framework_boxes", title=d.el("Strategic pillars"),
            nodes=[{"index": k, **d.el(t)} for k, t in enumerate(["Grow: new categories and a premium portfolio",
                                                                 "Build: digital-first brands",
                                                                 "Sustain: net zero by 2040, water positive"])])
    d.image("logo", "p14-i1.png", "Brand A logo", width=160, height=64)
    d.image("logo", "p14-i2.png", "Brand B logo", width=160, height=64)
    d.image("photo", "p14-i3.png", "Farmers at a collection centre", "A collection centre run with farmer producer groups",
            width=400, height=260)
    d.para("This presentation may contain forward-looking statements; actual results may differ materially.",
           role="disclaimer")
    d.dump("deck.json")


# ------------------------------------------------------------------ the financial statements


def statements() -> None:
    meta = {"company": "Sample Industries Limited", "report_type": "annual_report", "fiscal_year": 2026,
            "period": "fy", "period_label": "FY2026", "currency": "INR", "reporting_unit": "crore",
            "source_pdf": {"sha256": "1" * 64, "page_count": 6, "filename": "statements.pdf"},
            "extraction": {"timestamp": "2026-12-07T00:00:00Z", "pipeline_version": "v2", "methods": {}}, "version": 1}
    d = Doc(meta, [{"page": n, "page_role": "statement"} for n in range(1, 7)])

    d.section("Material accounting policies", [1, 2, 3])
    e = d.el("Basis of preparation")
    d.block("heading", level=2, **e)
    d.para("These financial statements are prepared under the historical cost convention, except for items "
           "measured at fair value as set out below.")
    items = []
    for k, (txt, lvl, pg) in enumerate([
            ("Financial instruments at fair value through profit or loss", 1, 1),
            ("Defined benefit plans, where plan assets are at fair value", 1, 1),
            ("Derivative financial instruments", 1, 1),
            ("Share-based payments measured at grant-date fair value", 1, 2),
            ("Equity-settled awards", 2, 2),
            ("Assets held for sale, at the lower of carrying amount and fair value", 1, 2)]):
        d.page = pg
        mark = d.r(f"{k + 1}." if lvl == 1 else "(a)")
        it = {"level": lvl, "page": pg, "marker": mark, **d.el(txt)}
        if k == 3:
            it = {"page_start": {"page": 2}, **it}
        items.append(it)
    d.page = 1
    d.block("list", ordered=True, start=1, items=items)
    d.page = 2
    first = d.el("Revenue is recognised when control of goods passes to the customer, which is usually on dispatch; "
                 "for exports, control passes")
    d.page = 3
    rest = d.el("when the goods are loaded on board, under the agreed terms of 30 to 90 days.")
    d.page = 2
    d.block("paragraph", role="paragraph", runs=first["runs"] + [{"t": " "}] + rest["runs"], ids=first["ids"] + rest["ids"],
            breaks=[{"at": len(first["runs"]) + 1, "page": 3}])
    d.page = 3
    d.block("diagram", diagram_kind="hub_and_spoke", title=d.el("Risk management framework"),
            nodes=[{"index": k, **d.el(t)} for k, t in enumerate(["Risk Management Committee", "Market risk", "Credit risk",
                                                                 "Liquidity risk", "Operational risk"])])
    d.image("illustration", "p3-i1.png", "Illustration of the risk management cycle", "The annual risk review cycle",
            width=320, height=200)
    d.para("Prudence in recognising income is a principle we hold to.", role="quote")
    d.para("1 Amounts below ₹0.5 crore are shown as 0.", role="footnote")

    d.section("Note 9: Trade receivables", [4, 5, 6])
    hdr = lambda: [[{"colspan": 1, **d.el("Particulars")}, {"colspan": 1, **d.el("As at 31 March 2026")},  # noqa: E731
                    {"colspan": 1, **d.el("As at 31 March 2025")}]]
    rows_by_page = {4: [("Secured, considered good", "312.45", "298.10"), ("Unsecured, considered good", "2,841.66", "2,602.38"),
                        ("Credit impaired", "41.20", "38.75")],
                    5: [("Less: allowance for expected credit loss", "(41.20)", "(38.75)"), ("Related parties", "118.04", "96.52"),
                        ("Others", "2,035.83", "1,925.42")],
                    6: [("Total trade receivables", "3,154.11", "2,900.48")]}
    groups = []
    for pg, rows in rows_by_page.items():
        d.page = pg
        g = {"page": pg}
        if pg == 4:
            g["caption"] = d.el("Trade receivables (₹ in Crores)")
        else:
            g["page_start"] = {"page": pg}
        g["header_rows"] = hdr() if pg != 6 else []
        g["rows"] = [{"cells": [d.el(a), d.el(b), d.el(c)], "label_text": a} for a, b, c in rows]
        if pg == 5:
            g["notes"] = [d.note("* Includes amounts due from a joint venture.", role="note")]
        if pg == 6:
            g["repeat_header"] = True
        groups.append(g)
    d.page = 4
    d.block("table", columns=3, col_labels=["Particulars", "As at 31 March 2026", "As at 31 March 2025"], unit="crore",
            currency="INR", page_groups=groups)
    d.page = 6
    d.para("No trade receivables are due from directors or other officers of the company; ageing is set out in "
           "Note 9A.", role="note")

    d.section("Events after the reporting period", [6], again=True)
    d.para("No material events occurred between the balance sheet date and the date these statements were approved.")
    d.dump("statements.json")


if __name__ == "__main__":
    pictures()
    deck()
    statements()
    sys.stdout.write("wrote deck.json, statements.json and images/\n")

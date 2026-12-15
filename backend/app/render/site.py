"""Static site generation from an approved schema.

Output is a dict {relative_path: bytes}. HTML carries every figure as its exact PDF
string. URLs use ORIGIN_PLACEHOLDER, substituted when served, so a published
(immutable) bundle picks up the client's custom domain the moment it goes live
without re-rendering its content.
"""

from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import logging
import re
from copy import deepcopy
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from app.extraction import layout
from app.render import pages as pages_mod
from app.render import story
from app.render import theme as theming

log = logging.getLogger(__name__)

ORIGIN_PLACEHOLDER = "__PPDF_ORIGIN__"
TEMPLATES = Path(__file__).parent / "templates"

REPORT_TYPE_SLUG = {"quarterly_results": "results", "investor_presentation": "investor-presentation",
                    "annual_report": "annual-report", "other": "report"}
REPORT_TYPE_LABEL = {"quarterly_results": "results", "investor_presentation": "investor presentation",
                     "annual_report": "annual report", "other": "report"}
# in a title the report's kind is a name, capitalised as the document's own titles are ("Q2 FY27 Results")
REPORT_TYPE_TITLE = {k: " ".join(w[:1].upper() + w[1:] for w in v.split()) for k, v in REPORT_TYPE_LABEL.items()}
SECTION_TYPE_LABEL = {"highlights": "Highlights", "profit_and_loss": "Profit and loss",
                      "balance_sheet": "Balance sheet", "cash_flow": "Cash flow",
                      "segment_results": "Segment results", "management_commentary": "Management commentary",
                      "outlook": "Outlook", "notes": "Notes", "other": "Overview"}
UNIT_LABEL = {"crore": "crore", "lakh": "lakh", "million": "million", "billion": "billion",
              "thousand": "thousand", "percent": "percent", "per_share": "per share", "absolute": "units",
              "bps": "basis points", "x": "times (x)"}


def report_base_path(meta: dict) -> str:
    """/fy2026/q2/results/   ·   /fy2026/annual-report/   (PLAN D8). A v2 document keeps the
    address its build worked out from what the PDF prints (app/v2/docmeta.site_path)."""
    if meta.get("site_path"):
        return meta["site_path"]
    fy = f"fy{meta['fiscal_year']}"
    t = REPORT_TYPE_SLUG[meta["report_type"]]
    if meta["period"] == "fy":
        return f"/{fy}/{t}/"
    return f"/{fy}/{meta['period']}/{t}/"


CHART_MIN_ROWS = 3
CHART_MAX_ROWS = 12
_NO_CHART_ROW = re.compile(r"per share|\beps\b|%|\bratios?\b|\bmargins?\b|\(x\)", re.I)


def _cell_figure(cell: dict, figures: dict) -> dict | None:
    """The one active number a cell holds, or None (text, several figures, excluded)."""
    fs = [r["f"] for r in cell.get("runs") or [] if "f" in r]
    if len(fs) != 1 or any(r.get("t", "").strip() for r in cell.get("runs") or [] if "f" not in r):
        return None
    f = figures.get(fs[0])
    if not f or f.get("status") != "active" or f.get("kind") != "number":
        return None
    try:
        float(f.get("value"))
    except (TypeError, ValueError):
        return None
    return f


def table_chart(b: dict, figures: dict) -> dict | None:
    """A bar chart for a table of amounts: the latest period (and the one it is compared
    with) for each line. Built from the table's own figures — the labels are the PDF's
    strings, the bar lengths their values. No AI, no credits. None when a chart wouldn't
    help: too few lines, mixed units, ratios, or no period columns."""
    cols = b.get("columns") or []
    periods = [k for k, c in enumerate(cols) if c.get("period") and not c.get("change")]
    if not periods:
        return None
    first = periods[0]
    p0 = cols[first]["period"]
    # its comparison: the same kind of period a year earlier, else the next period column
    second = next((k for k in periods[1:] if cols[k]["period"].get("type") == p0.get("type")
                   and cols[k]["period"].get("fiscal_year") == (p0.get("fiscal_year") or 0) - 1), None)
    if second is None and len(periods) > 1:
        second = periods[1]
    series = [first] + ([second] if second is not None else [])
    rows = []
    for r in b.get("rows") or []:
        if _NO_CHART_ROW.search(r.get("label_text") or ""):
            continue
        cells = r.get("cells") or []
        fs = [_cell_figure(cells[k], figures) if k < len(cells) else None for k in series]
        if any(f is None for f in fs):
            continue
        rows.append({"label": r["label"], "label_text": r.get("label_text") or "", "figs": fs})
    units = {f.get("unit") for row in rows for f in row["figs"]}
    if len(rows) < CHART_MIN_ROWS or len(units) > 1:
        return None
    # a total next to its parts flattens every other bar: leave totals to the table
    parts = [row for row in rows if "total" not in row["label_text"].lower()]
    if len(parts) >= CHART_MIN_ROWS:
        rows = parts
    rows = rows[:CHART_MAX_ROWS]
    top = max(abs(float(f["value"])) for row in rows for f in row["figs"]) or 1.0
    for row in rows:
        row["bars"] = [{"fig": f, "w": round(100 * abs(float(f["value"])) / top, 2),
                        "neg": float(f["value"]) < 0} for f in row["figs"]]
    header = (b.get("header_rows") or [[]])[-1]
    legend = []
    for k in series:
        # the header cell over this column (header cells may span columns)
        at = 0
        cell = None
        for h in header:
            if at <= k < at + (h.get("colspan") or 1):
                cell = h
                break
            at += h.get("colspan") or 1
        legend.append(cell["runs"] if cell else [{"t": cols[k]["label"]}])
    return {"rows": rows, "legend": legend, "unit": unit_label_of(b.get("unit"))}


def unit_label_of(u: str | None) -> str:
    return UNIT_LABEL.get(u, u or "")


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=select_autoescape(["html"]),
                      trim_blocks=False, lstrip_blocks=False)
    env.globals["section_type_label"] = lambda t: SECTION_TYPE_LABEL.get(t, "Section")
    env.globals["unit_label"] = lambda u: UNIT_LABEL.get(u, u)
    env.globals["bullet_runs"] = story.bullet_runs
    env.globals["lead_label"] = story.lead_label
    env.globals["linkify"] = story.linkify
    env.globals["table_chart"] = table_chart
    from app.render.ai_layout import overlay_min_width
    env.globals["overlay_min_width"] = overlay_min_width
    return env


_ENV = _env()


def disclaimer_html(text: str | None) -> str:
    """Client-supplied disclaimer -> safe HTML. Plain text only: paragraphs from blank
    lines, **bold**, and https links written as [label](https://...)."""
    if not text:
        return ""
    out = []
    for para in re.split(r"\n\s*\n", text.strip()):
        esc = html.escape(para)
        esc = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc)
        esc = re.sub(r"\[([^\]]{1,200})\]\((https://[^\s)\"'<>]{1,500})\)", r'<a href="\2" rel="nofollow">\1</a>', esc)
        out.append(f"<p>{esc.replace(chr(10), '<br>')}</p>")
    return "".join(out)


BASE_CSS = """
:root{--c-primary-soft:color-mix(in srgb,var(--c-primary) 9%,var(--c-background));--c-primary-line:color-mix(in srgb,var(--c-primary) 22%,var(--c-border));--c-secondary-soft:color-mix(in srgb,var(--c-secondary) 14%,var(--c-background));--radius:18px;--shadow-1:0 1px 2px rgba(16,24,40,.05),0 1px 3px rgba(16,24,40,.06);--shadow-2:0 12px 32px -12px rgba(16,24,40,.18),0 4px 10px -4px rgba(16,24,40,.08);--shadow-3:0 32px 64px -24px rgba(16,24,40,.32),0 12px 24px -12px rgba(16,24,40,.14)}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%;scroll-behavior:smooth}
@media (prefers-reduced-motion:reduce){html{scroll-behavior:auto}*{transition:none!important}}
body{margin:0;background:var(--c-background);color:var(--c-text);font:var(--base-size)/1.65 var(--font-body);-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
img{max-width:100%;height:auto;display:block}
h1,h2,h3{font-family:var(--font-heading);line-height:1.15;letter-spacing:-.02em;margin:0 0 .5em;text-wrap:balance}
h1{font-size:clamp(2em,4.6vw,3.4em);font-weight:800;letter-spacing:-.035em}h2{font-size:clamp(1.4em,2.4vw,1.9em);font-weight:750}h3{font-size:1.15em}
p{margin:0 0 1em;text-wrap:pretty}a{color:var(--c-link);text-underline-offset:.18em;text-decoration-thickness:1px}
a:focus-visible,[tabindex]:focus-visible,summary:focus-visible{outline:3px solid var(--c-focus);outline-offset:3px;border-radius:6px}
.wrap{max-width:1200px;margin:0 auto;padding:0 24px}
.skip{position:absolute;left:-999px}.skip:focus{left:8px;top:8px;background:var(--c-background);padding:8px;z-index:9}
.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.muted{color:var(--c-muted)}.fine{color:var(--c-muted);font-size:.85em}
/* header */
.site-header{background:color-mix(in srgb,var(--c-header-bg) 82%,transparent);-webkit-backdrop-filter:saturate(1.6) blur(14px);backdrop-filter:saturate(1.6) blur(14px);color:var(--c-header-text);border-bottom:1px solid color-mix(in srgb,var(--c-border) 70%,transparent);position:sticky;top:0;z-index:20}
.site-header .wrap{display:flex;align-items:center;justify-content:space-between;gap:16px;min-height:68px;flex-wrap:wrap}
.site-header a{color:var(--c-header-text);text-decoration:none}
.site-header nav{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.site-header nav a{padding:8px 12px;border-radius:999px;font-weight:550;font-size:.95em;opacity:.85}
.site-header nav a:hover{opacity:1;background:color-mix(in srgb,var(--c-header-text) 7%,transparent)}
.site-header nav a.nav-cta{background:var(--c-primary);color:var(--c-on-primary);opacity:1;padding:8px 16px;box-shadow:var(--shadow-1)}
.site-header nav a.nav-cta:hover{background:var(--c-primary-hover)}
.header-solid .site-header{background:var(--c-primary);border-bottom:0}
.header-solid .site-header a{color:var(--c-on-primary)}.header-solid .site-header nav a.nav-cta{background:var(--c-background);color:var(--c-link)}
.header-minimal .site-header{border-bottom:0;position:static;background:transparent;backdrop-filter:none}
.brand{display:flex;align-items:center;gap:12px;font-weight:750;font-size:1.05em;letter-spacing:-.01em}.brand img{display:block;max-height:38px;width:auto}
/* buttons, chips */
.btn{display:inline-flex;align-items:center;gap:8px;padding:.8em 1.25em;border-radius:12px;border:1px solid var(--c-border);text-decoration:none;font-weight:650;color:var(--c-text);background:var(--c-background);box-shadow:var(--shadow-1);transition:transform .15s,box-shadow .15s,border-color .15s}
.btn:hover{transform:translateY(-1px);box-shadow:var(--shadow-2);border-color:var(--c-primary-line)}
.btn-primary{background:var(--c-primary);border-color:var(--c-primary);color:var(--c-on-primary)}
.btn-primary:hover{background:var(--c-primary-hover);border-color:transparent}
.btn .arr{transition:transform .15s}.btn:hover .arr{transform:translateX(3px)}
.toc-title{font-weight:700;text-transform:uppercase;letter-spacing:.1em;font-size:.76em;color:var(--c-muted);margin:0 0 10px 12px}
.table-wrap{position:relative;overflow-x:auto;margin:1.4em 0;border:1px solid var(--c-border);border-radius:var(--radius);background:var(--c-background);box-shadow:var(--shadow-1)}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:.94em}
caption{text-align:left;padding:16px 18px;background:var(--c-surface);border-bottom:1px solid var(--c-border)}
caption>span{display:block}.cap-title{font-weight:750;font-size:1.05em;font-family:var(--font-heading)}.cap-note,.cap-meta{color:var(--c-muted);font-size:.86em}
caption.cap-sr{padding:0;border:0;height:0}
th.corner{text-align:left;text-transform:none;letter-spacing:0}
tr.grp th{padding-top:.9em}tbody th.rgroup{vertical-align:middle;background:var(--c-surface);border-right:1px solid var(--c-border)}tr.sep>*{border-top:2px solid var(--c-border)}
th,td{padding:calc(10px*var(--space)) 18px;border-bottom:1px solid var(--c-border);vertical-align:top}
thead th{text-align:right;background:var(--c-surface);font-weight:700;white-space:pre-line;font-size:.86em;color:var(--c-muted);text-transform:uppercase;letter-spacing:.04em}
tbody th{text-align:left;font-weight:500;min-width:9em}td{text-align:right;white-space:nowrap}
tbody tr:hover{background:var(--c-primary-soft)}
/* a table wider than its box scrolls inside it with the row names kept in view: the names column
   sticks to the left edge (on its own background, so the figures pass under it). (Not with a column
   of row groups before the names: two stuck columns would cover each other.) */
.table-wrap table:not(:has(.rgroup)) :is(tbody th,thead th.corner){position:sticky;left:0;z-index:1;box-shadow:inset -1px 0 var(--c-border)}
.table-wrap table:not(:has(.rgroup)) tbody th{background:var(--c-background)}
.table-wrap table:not(:has(.rgroup)) tbody tr:hover th{background:var(--c-primary-soft)}
/* A statement is read whole, never in parts: the more columns a table has, the tighter its cells'
   sides and the smaller its type, step by step, so up to eight columns fit the content column at
   1280px (beside the contents sidebar, about 880px) without scrolling sideways. Column names are
   set as printed, not in spaced capitals that widen every column; the names column may wrap.
   Narrower than that, the table scrolls in its box with the names in view. */
.table-wrap thead th{text-transform:none;letter-spacing:0}
.table-wrap table:has(tr>:nth-child(6)) :is(th,td){padding-left:10px;padding-right:10px}
.table-wrap table:has(tr>:nth-child(8)){font-size:.88em}
.table-wrap table:has(tr>:nth-child(8)) :is(th,td){padding-left:8px;padding-right:8px}
.table-wrap table:has(tr>:nth-child(9)){font-size:.84em}
.table-wrap table:has(tr>:nth-child(9)) :is(th,td){padding-left:6px;padding-right:6px}
.table-wrap table:has(tr>:nth-child(9)) tbody th{min-width:7em}
.table-wrap table:has(tr>:nth-child(11)){font-size:.8em}
/* a list of names and their descriptions laid out as a table: the descriptions are text, read
   from the left and wrapped like text, not figures set right on one line */
table.t-text td{text-align:left;white-space:normal}table.t-text thead th{text-align:left}
/* a name over a group of columns (a year's, "Previous GAAP" over eight years) is centred over them
   with a line at the group's left edge, so where one group ends and the next begins shows */
thead th[colspan]{text-align:center;border-left:1px solid var(--c-border)}
tbody tr:last-child th,tbody tr:last-child td{border-bottom:0}
data.neg{color:var(--c-negative)}
.stat-tile{display:inline-flex;flex-direction:column;gap:2px;min-width:min(190px,100%);margin:0 12px 12px 0;padding:16px 18px;border:1px solid var(--c-border);border-radius:var(--radius);background:var(--c-background);box-shadow:var(--shadow-1);border-top:4px solid var(--c-primary);vertical-align:top}
.stat-label{color:var(--c-muted);font-weight:600;font-size:.9em}.stat-value{font-family:var(--font-heading);font-size:1.8em;font-weight:800;font-variant-numeric:tabular-nums}
.chart-missing{background:var(--c-surface);border:1px dashed var(--c-border);padding:16px;border-radius:14px;margin:1em 0}
.archive{list-style:none;padding:0;display:grid;gap:10px}.archive a{display:block;padding:16px 18px;border:1px solid var(--c-border);border-radius:14px;text-decoration:none;font-weight:650;box-shadow:var(--shadow-1)}
.site-index{padding:56px 0}
/* footer */
.site-footer{margin-top:5em;background:var(--c-surface);border-top:1px solid var(--c-border);padding:40px 0 48px;font-size:.94em}
.site-footer .official{font-weight:700;font-size:1.02em}
.downloads a{font-weight:600}
@media (max-width:640px){.wrap{padding:0 16px}body{font-size:calc(var(--base-size) - 1px)}th,td{padding:8px 10px}.site-header nav a:not(.nav-cta){display:none}}
@media print{.site-header,.skip{display:none}}
/* ---- document layout ("same as the PDF") ---- */
.layout-document{background:color-mix(in srgb,var(--c-primary) 5%,var(--c-surface))}
.layout-document .site-footer{margin-top:3em}
.doc-shell{max-width:1320px;margin:0 auto;padding:32px 24px 0;display:grid;grid-template-columns:230px minmax(0,900px);gap:40px;justify-content:center}
.doc-rail{position:sticky;top:92px;align-self:start;max-height:calc(100vh - 110px);overflow:auto;font-size:.84em;padding:4px 6px 12px 0}
.doc-rail ol{list-style:none;margin:0;padding:0;border-left:2px solid var(--c-border)}
.doc-rail a{display:flex;gap:8px;padding:6px 10px;margin-left:-2px;border-left:2px solid transparent;color:var(--c-muted);text-decoration:none;line-height:1.35}
.doc-rail a:hover{color:var(--c-link);border-left-color:var(--c-primary);background:color-mix(in srgb,var(--c-background) 70%,transparent)}
.doc-rail .tq{font-weight:800;color:var(--c-text);min-width:2.3em;flex:none}
@media (max-width:1180px){.doc-shell{grid-template-columns:minmax(0,900px)}.doc-rail{display:none}}
.sheet{position:relative;background:var(--c-background);border-radius:6px;box-shadow:0 1px 2px rgba(16,24,40,.06),0 18px 48px -24px rgba(16,24,40,.28);padding:clamp(40px,6vw,72px) clamp(20px,6.5vw,80px) clamp(28px,5vw,56px);margin:0 0 28px}
.sheet::before{content:"";position:absolute;top:clamp(18px,2.6vw,28px);left:clamp(20px,6.5vw,80px);right:clamp(20px,6.5vw,80px);height:3px;border-radius:3px;background:var(--c-primary)}
.cover-sheet{text-align:center;padding-bottom:clamp(36px,5vw,64px)}
.cover-art{width:var(--w);max-width:100%;margin:clamp(16px,3vw,40px) auto 20px}
.cover-page{padding-top:clamp(28px,4vw,44px)}.cover-page::before{display:none}
.cover-img{width:min(100%,520px);margin:0 auto 28px;border-radius:4px;box-shadow:0 0 0 1px var(--c-border),0 24px 48px -28px rgba(16,24,40,.45)}
.cover-page h1{font-size:clamp(1.5em,3vw,2.1em)}
.cover-eyebrow{margin:0;color:var(--c-link);font-weight:800;letter-spacing:.14em;text-transform:uppercase;font-size:.82em}
.cover-sheet h1{margin:.25em 0 .6em;font-size:clamp(1.9em,4.4vw,3em)}.cover-sheet h1 span{display:block;font-weight:600;color:var(--c-muted);font-size:.5em;letter-spacing:-.01em;margin-top:.3em}
.cover-sheet .dv{margin-left:auto;margin-right:auto}
.cover-actions{display:flex;gap:12px;justify-content:center;flex-wrap:wrap;margin:28px 0 0}
.doc-sec{display:flow-root;padding:30px 0;border-top:1px solid var(--c-border);scroll-margin-top:92px}
.sheet>.doc-sec:first-child{border-top:0;padding-top:4px}
.doc-q{font-size:clamp(1.06em,1.6vw,1.18em);font-weight:750;line-height:1.38;letter-spacing:-.012em;margin:0 0 .85em}
h1.doc-q{font-size:clamp(1.45em,3vw,2em);line-height:1.25}
.q-mark{flex:none;color:var(--c-link);font-weight:850}
.doc-sub{font-weight:650;color:var(--c-text);white-space:pre-line}
.pdf-note{font-size:.82em;line-height:1.45;color:var(--c-muted);white-space:pre-line;margin:.5em 0 0}
.doc-body{font-size:1.04em;line-height:1.76;color:color-mix(in srgb,var(--c-text) 88%,var(--c-background))}
.doc-body p{margin:0 0 .95em}
.doc-body ul.doc-list{margin:0 0 .9em;padding-left:1.4em}.doc-body ul.doc-list ul{margin:.4em 0 .2em;padding-left:1.3em}
.doc-body ul.doc-list li{margin-bottom:.5em}.doc-body ul.doc-list li::marker{color:var(--c-link)}
.doc-body ol.doc-num{list-style:none;margin:0 0 .9em;padding-left:0}.doc-body ol.doc-num>li{margin-bottom:.5em;padding-left:1.2em;text-indent:-1.2em}
.doc-body ul.doc-list li.doc-list-on{list-style:none}
.doc-body p.li{position:relative;padding-left:1.5em;margin-bottom:.65em}
.doc-body p.li::before{content:"";position:absolute;left:.3em;top:.74em;width:.42em;height:.42em;border-radius:1px;background:var(--c-primary);transform:rotate(45deg)}
.lead-label{color:var(--c-text)}
.doc-h{font-size:1.3em;margin:.2em 0 .7em;text-align:center}
.doc .ext{color:var(--c-link);word-break:break-word;overflow-wrap:anywhere;font-style:italic}
.dv{width:var(--w);max-width:100%;margin:22px auto 24px}
.dv-img{display:block;border-radius:8px;cursor:zoom-in;transition:box-shadow .2s,transform .2s}
.dv-img:hover{box-shadow:0 12px 30px -12px rgba(16,24,40,.35);transform:translateY(-1px)}
.dv img{width:100%;border-radius:8px}
.dv figcaption{margin-top:6px;text-align:right;font-size:.76em}.dv figcaption a{color:var(--c-muted);text-decoration:none}.dv figcaption a:hover{color:var(--c-link)}
.dv.fl-right{float:right;margin:4px 0 14px 30px}.dv.fl-left{float:left;margin:4px 30px 14px 0}
.dv-data{clear:both;margin:-10px 0 20px;font-size:.92em}
@media (max-width:720px){.dv{width:100%}.dv.fl-right,.dv.fl-left{float:none;margin:18px 0}.doc-shell{padding:0}.sheet{border-radius:0;margin-bottom:10px;box-shadow:none}}
.doc .table-wrap{box-shadow:none;border-radius:10px}
.doc thead th{background:var(--c-primary-deep);color:var(--c-on-primary-deep);text-transform:none;letter-spacing:0;font-size:.9em}
.toc-wrap{max-width:720px;margin:10px auto 8px}
.toc-table{font-size:.95em}.toc-table thead th:first-child{text-align:left}
.toc-table tbody th{font-weight:500;padding:9px 16px}.toc-table td{width:1%;color:var(--c-muted);padding:9px 16px}
.toc-table tbody th a{color:var(--c-text);text-decoration:underline;text-decoration-color:color-mix(in srgb,var(--c-primary) 45%,transparent);text-underline-offset:.22em}
.toc-table tbody th a:hover{color:var(--c-link);text-decoration-color:var(--c-primary)}
.toc-table tbody tr:nth-child(even){background:color-mix(in srgb,var(--c-primary) 4%,var(--c-background))}
.doc-note{text-align:center;margin:8px auto 0;max-width:40em}
@media print{.layout-document{background:#fff}.sheet{box-shadow:none;padding:0}.doc-rail,.cover-actions{display:none}}
.powered-by{margin:1.2em 0 0;font-size:.85em}.powered-by a{display:inline-flex;align-items:center;gap:6px;color:var(--c-muted);text-decoration:none}.powered-by a:hover span{text-decoration:underline}.powered-by svg{flex:none}.disclaimer{color:var(--c-muted);font-size:.9em;max-width:60em}
.card{font-size:1.1em}
.kpi-tiles{display:flex;flex-wrap:wrap;align-content:center;justify-content:center;gap:12px;padding:16px;position:relative}
.kpi-tiles .stat-tile{margin:0}.stat-change{font-weight:700;font-variant-numeric:tabular-nums;color:var(--c-link)}
details.chart-data{margin:-.6em 0 1.6em}details.chart-data summary{cursor:pointer;font-weight:650;color:var(--c-link);font-size:.9em}
.doc-sec.is-q .doc-body{margin-left:var(--qm)}
.doc{--qm:3.1em}
/* a question's mark and text side by side; any other heading is one line of text (its runs, a
   date or figure, flow inline: as flex items they split into columns) */
.is-q>.doc-q{display:flex;gap:.55em;align-items:baseline}
.doc-sec.is-q>.doc-q{display:grid;grid-template-columns:var(--qm) minmax(0,1fr);gap:0}
.lead-label{display:block;margin-bottom:.15em}
@media (max-width:640px){.doc{--qm:2.6em}}
/* Weight follows the PDF: text taken from the PDF (section and page headings, tables, tiles, key
   figures, captions, labels) is set in the regular weight, and only words the PDF sets bold (its
   runs marked bold: <strong>) are bold. Heading tags stay for structure; never their own weight. A
   piece of text set over a page's or picture's artwork (.w, pages.py) already carries its PDF font's
   own weight (its face class). */
:is(.doc-sec,.ai-page,.web-sec-title,.kf-value,.kf-label){font-weight:400}
:is(.doc-sec,.ai-page,.web-sec-title,.kf-value,.kf-label) :not(strong,b,.w){font-weight:inherit}
:is(.doc-sec,.ai-page,.web-sec-title,.kf-value,.kf-label) :is(strong,b){font-weight:700}
"""


# A page is design-led — shown as designed, like the PDF — when (no tables, under 300 words):
DESIGNED_MIN_SHARE = 0.40          # pictures cover this much of the page, or
DESIGNED_MANY_VISUALS = 5          # this many pictures covering
DESIGNED_MANY_SHARE = 0.20         #   at least this much, or
DESIGNED_MIN_VISUALS = 3           # a few pictures with
DESIGNED_MAX_CAPTION_WORDS = 14    #   captions (not prose) for text
DESIGNED_MAX_WORDS = 300           # never a page of prose with a photo on it
GRAPHIC_FRAGMENT_WORDS = 5   # a "paragraph" this short, among many, is a label inside a graphic


def graphic_labels(paras: list[dict]) -> list[dict]:
    """The paragraphs short enough to be a graphic's loose labels. A list's points are a list,
    however short (the extractor found them nested under one another), never a graphic's labels."""
    return [b for b in paras if 0 < _words(b) <= GRAPHIC_FRAGMENT_WORDS and b.get("list") is None]


def drawing_parts(bl: list[dict]) -> list[tuple[str, tuple, list[str]]]:
    """A page's drawings whose words are the page's text (the extractor's "drawing" blocks: a
    diagram of numbered steps drawn as boxes of text), each one cut-out: [(its id, its box, the ids
    of the blocks it shows in page order)]. Its blocks are the paragraphs set on it (their middle on
    it), laid over it where they are printed and read in the page's order (pages.in_text_order),
    never repeated as text; the box is grown to the whole of each, so none of their words is cut."""
    out = []
    paras = [b for b in bl if b["type"] == "paragraph" and (b.get("source") or {}).get("bbox")]
    for d in bl:
        if d["type"] != "chart" or not d.get("drawing") or not (d.get("source") or {}).get("bbox"):
            continue
        db = d["source"]["bbox"]
        on = [b for b in paras if db[0] <= (b["source"]["bbox"][0] + b["source"]["bbox"][2]) / 2 <= db[2]
              and db[1] <= (b["source"]["bbox"][1] + b["source"]["bbox"][3]) / 2 <= db[3]]
        box = (min([db[0]] + [b["source"]["bbox"][0] for b in on]), min([db[1]] + [b["source"]["bbox"][1] for b in on]),
               max([db[2]] + [b["source"]["bbox"][2] for b in on]), max([db[3]] + [b["source"]["bbox"][3] for b in on]))
        out.append((d["id"], box, [b["id"] for b in bl if b is d or any(b is o for o in on)]))
    return out


def running_pictures(page_blocks: dict[int, list]) -> set[str]:
    """The pictures that are page furniture (a logo in the page's corner): the same box, to the
    point, on RUNNING_PAGES or more pages — as a running title is (page_titles.RUNNING_PAGES) —
    and in the page's margin there: no other block on the page starts above its foot (a header)
    or ends below its top (a footer). Full-page photos set in the same box on several pages are
    the pages' own pictures: text runs over them, so they are in no margin."""
    from app.extraction.page_titles import RUNNING_PAGES
    seen: dict[tuple, list[tuple[int, dict]]] = {}
    for pg, bl in page_blocks.items():
        for b in bl:
            if b["type"] == "chart" and (b.get("source") or {}).get("bbox"):
                seen.setdefault(tuple(round(v) for v in b["source"]["bbox"]), []).append((pg, b))
    out: set[str] = set()
    for _box, at in seen.items():
        if len({pg for pg, _ in at}) < RUNNING_PAGES:
            continue
        for pg, b in at:
            x0, y0, x1, y1 = b["source"]["bbox"]
            # (a picture under the whole of it, the page's backdrop, is behind it, not beside it)
            others = [o["source"]["bbox"] for o in page_blocks[pg] if o is not b and (o.get("source") or {}).get("bbox")
                      and not (o["type"] == "chart" and o["source"]["bbox"][0] <= x0 + 1 and o["source"]["bbox"][1] <= y0 + 1
                               and o["source"]["bbox"][2] >= x1 - 1 and o["source"]["bbox"][3] >= y1 - 1)]
            if all(o[1] >= y1 - 1 for o in others) or all(o[3] <= y0 + 1 for o in others):
                out.add(b["id"])
    return out


def graphic_parts(members: list[dict], box: list, bl: list[dict], heads: list[dict]) -> list[tuple[tuple, list[str]]]:
    """A graphic's cut-out, cut where the page's running text crosses it: a heading or a
    paragraph that is not one of the graphic's blocks, set across it in a gap between its blocks
    (a panel, a section heading and its paragraph, then a second panel), is the page's text, not
    part of a picture — one cut-out over it would show those words twice, in the picture and as
    text. Each part spans the graphic's width (a photo in a panel is wider than its labels) and
    reaches up to a heading set on it (a panel's title). [(box, its block ids)], top to bottom;
    each part's ids start with the block it is drawn at: its first block in reading order after
    the running text above it (a caption the reader put before that text still belongs to the
    picture under it)."""
    pos = {b["id"]: i for i, b in enumerate(bl)}
    ids = {b["id"] for b in members}
    bb = lambda b: b["source"]["bbox"]  # noqa: E731
    # the running text: headings opened on the page, and paragraphs that are not the graphic's
    # (a heading's place in reading order: just before its section's first block on the page)
    seps: list[tuple[list, float, bool]] = []
    for x in heads:
        first = next((pos[b["id"]] for b in x["blocks"] if b["id"] in pos), None)
        seps.append((x["source"]["bbox"], (first if first is not None else len(bl)) - 0.5, False))
    seps += [(bb(b), pos[b["id"]], _words(b) > GRAPHIC_FRAGMENT_WORDS) for b in bl if b["type"] == "paragraph"
             and b["id"] not in ids and (b.get("source") or {}).get("bbox")]
    seps = [(s, p, t) for s, p, t in seps if s[0] < box[2] and s[2] > box[0]]
    # columns of the graphic (no block of it spans the gap between them), one of which has running
    # text of its own set over it ("Executive Management" and its line of text over a table, beside
    # a diagram): each column is a unit of its own, read in turn under its own text
    cols: list[list[dict]] = []
    for b in sorted(members, key=lambda b: bb(b)[0]):
        if cols and bb(b)[0] < max(bb(o)[2] for o in cols[-1]):
            cols[-1].append(b)
        else:
            cols.append([b])
    if len(cols) > 1:
        spans = [(min(bb(o)[0] for o in c), max(bb(o)[2] for o in c), min(bb(o)[1] for o in c)) for c in cols]
        # (text set over the graphic as a whole — above every block of it — over one column only)
        top_all = min(bb(o)[1] for o in members)

        def heads_one(sb) -> bool:
            over = [(x0, x1, top) for x0, x1, top in spans if sb[0] < x1 and sb[2] > x0]
            return len(over) == 1 and sb[3] <= top_all + 1

        # (or running text set under or over one column's pictures, in the graphic's box only
        # because the next column's picture reaches down (or up) beside it — the page's text
        # columns under a framework, beside the taller drawing of the next column: one cut-out
        # over the whole box would take that text into the picture. Such a paragraph is the
        # page's text even when it lies wholly in the box: it leaves the graphic)
        art = [o for o in members if o["type"] != "paragraph"]
        col_art = [[o for o in c if o["type"] != "paragraph"] for c in cols]

        def beside_one(sb) -> bool:
            cx, cy = (sb[0] + sb[2]) / 2, (sb[1] + sb[3]) / 2
            over = [k for k, (x0, x1, _top) in enumerate(spans) if sb[0] < x1 and sb[2] > x0]
            if len(over) != 1 or not col_art[over[0]] or not (box[0] <= cx <= box[2] and box[1] <= cy <= box[3]):
                return False
            # (clear of its column's pictures and labels alike: a long label between the labels of
            # a contents table's column is that column's, not text under it)
            own = [o for o in cols[over[0]] if not (o["type"] == "paragraph" and _words(o) > GRAPHIC_FRAGMENT_WORDS)]
            clear = sb[1] >= max(bb(o)[3] for o in own) - 1 or sb[3] <= min(bb(o)[1] for o in own) + 1
            return clear and any(bb(o)[1] <= cy <= bb(o)[3] for k, ca in enumerate(col_art) if k != over[0] for o in ca)
        apart = [o for o in members if o["type"] == "paragraph" and _words(o) > GRAPHIC_FRAGMENT_WORDS
                 and beside_one(bb(o))] if art else []
        if apart or any(t and (heads_one(sb) or beside_one(sb)) for sb, _p, t in seps):
            keep = [o for o in members if o not in apart]
            if apart:
                return graphic_parts(keep, [min(bb(o)[0] for o in keep), min(bb(o)[1] for o in keep),
                                            max(bb(o)[2] for o in keep), max(bb(o)[3] for o in keep)], bl, heads)
            out: list[tuple[tuple, list[str]]] = []
            for c, (x0, x1, _top) in zip(cols, spans):
                cb = [x0, min(bb(o)[1] for o in c), x1, max(bb(o)[3] for o in c)]
                out += graphic_parts(c, cb, bl, heads)
            return sorted(out, key=lambda part: pos[part[1][0]])
    parts: list[list[dict]] = []
    bottom = None
    for b in sorted(members, key=lambda b: (bb(b)[1], pos[b["id"]])):
        # (only running text cuts it — a paragraph of more words than a label: a heading alone in
        # a gap may be a label of the diagram, which stays one picture)
        if bottom is not None and any(t and bottom - 1 <= s[1] and s[3] <= bb(b)[1] + 1 for s, _, t in seps):
            parts.append([b])
        elif parts:
            parts[-1].append(b)
        else:
            parts.append([b])
        bottom = bb(b)[3] if bottom is None else max(bottom, bb(b)[3])
    # a paragraph whose middle lies on a part is in its picture (the words laid over a cut-out
    # are those whose middle is on it, pages.words_on): it is that part's, shown once, there, and
    # the part reaches over the whole of it
    loose = [b for b in bl if b["type"] == "paragraph" and b["id"] not in ids and (b.get("source") or {}).get("bbox")]

    def absorb(x0: float, y0: float, x1: float, y1: float, part: list[dict]) -> tuple:
        for b in loose:
            cx, cy = (bb(b)[0] + bb(b)[2]) / 2, (bb(b)[1] + bb(b)[3]) / 2
            if b not in part and x0 <= cx <= x1 and y0 <= cy <= y1:
                part.append(b)
                x0, y0, x1, y1 = min(x0, bb(b)[0]), min(y0, bb(b)[1]), max(x1, bb(b)[2]), max(y1, bb(b)[3])
        return x0, y0, x1, y1
    if len(parts) == 1:
        part = list(members)
        whole = absorb(*box, part)
        return [(tuple(whole), [b["id"] for b in bl if any(b is m for m in part)])]
    out = []
    for part in parts:
        y0, y1 = min(bb(b)[1] for b in part), max(bb(b)[3] for b in part)
        # a heading set on the part's top edge (it starts above the part and reaches into it)
        y0 = min([y0] + [s[1] for s, _, _ in seps if s[1] < y0 < s[3] <= y1])
        x0, y0, x1, y1 = absorb(box[0], y0, box[2], y1, part)
        above = [p for s, p, _ in seps if s[3] <= y0 + 1]
        after = max(above) if above else -1.0
        order = sorted(part, key=lambda b: pos[b["id"]])
        start = next((b for b in order if pos[b["id"]] > after), order[0])
        out.append(((x0, y0, x1, y1), [start["id"]] + [b["id"] for b in order if b is not start]))
    return out


def _drop_id(sec: dict, eid: str) -> dict | None:
    """The layout section without element `eid` (wherever it sits, nested ones included), or
    None when nothing is left of it."""
    t = sec["type"]
    if t in ("heading", "paragraph"):
        ids = [i for i in sec["ids"] if i != eid]
        return {**sec, "ids": ids} if ids else None
    if t in ("list", "chips", "stats"):
        items = [x for x in ([i for i in it if i != eid] for it in sec["items"]) if x]
        return {**sec, "items": items} if items else None
    if t == "cards":
        cards = []
        for c in sec["cards"]:
            c = {**c, "title": [i for i in c["title"] if i != eid], "body": [i for i in c["body"] if i != eid]}
            if "flow" in c:
                c["flow"] = [x for x in (_drop_id(f, eid) for f in c["flow"]) if x]
            if c["title"] or c["body"] or c["picture"] or c.get("flow"):
                cards.append(c)
        return {**sec, "cards": cards} if cards else None
    if t == "gallery":
        items = [{**it, "caption": [i for i in it["caption"] if i != eid]} for it in sec["items"]]
        return {**sec, "items": [it for it in items if it["picture"] or it["caption"]]}
    if t == "picture":
        return {**sec, "caption": [i for i in sec["caption"] if i != eid]}
    if t == "media":
        return {**sec, "body": [x for x in (_drop_id(b, eid) for b in sec["body"]) if x]}
    return sec


def _without_picture(secs: list[dict], eid: str) -> list[dict]:
    """The layout sections without picture `eid`: a picture section becomes its caption's text
    (nothing when it has none), a picture beside text leaves the text, a card keeps its title and
    text. A picture in a gallery stays (a tile is its picture). Nested sections too."""
    out: list[dict] = []
    for sec in secs:
        t = sec["type"]
        if t == "picture" and sec.get("picture") == eid:
            if sec.get("caption"):
                out.append({"type": "paragraph", "ids": list(sec["caption"])})
            continue
        if t == "media":
            body = _without_picture(sec.get("body") or [], eid)
            if sec.get("picture") == eid:
                out += body
                continue
            sec = {**sec, "body": body}
        if t == "cards":
            cards = []
            for c in sec["cards"]:
                c = {**c, "picture": None if c.get("picture") == eid else c.get("picture")}
                if "flow" in c:
                    c["flow"] = _without_picture(c["flow"], eid)
                if c["title"] or c["body"] or c["picture"] or c.get("flow"):
                    cards.append(c)
            if not cards:
                continue
            sec = {**sec, "cards": cards}
        out.append(sec)
    return out


def drop_pictures(secs: list[dict], ids: list[str]) -> list[dict]:
    """The layout sections without the pictures `ids`, the pictures themselves and not only their
    ids among the texts (_drop_id keeps a picture section's picture): a picture section becomes
    its caption's text (_without_picture), so a blank bar dropped from the page leaves its words."""
    for eid in ids:
        secs = _without_picture([x for x in (_drop_id(sec, eid) for sec in secs) if x], eid)
    return secs


def _holds(sec: dict, eid: str) -> bool:
    """Element `eid` is somewhere in this layout section (an exact id, nested ones included)."""
    return json.dumps(eid) in json.dumps(sec)


def _title_line(els: list, title: str | None, sub: str | None = None):
    """The page element holding the page's title: the same words, or (a title on two lines)
    the first line of them, or the title with the phrase set beside it in the title bar when
    that phrase opens the page's subheading ("Strategy Refresh c.2018   Pivot to Asset Right")."""
    from app.extraction.page_titles import key
    tk = key(title or "")
    if not tk:
        return None
    sk = key(sub or "")
    return next((e for e in els if e.kind == "text" and key(e.text) and (
        key(e.text) == tk or (tk.startswith(key(e.text) + " ") and len(key(e.text)) >= 0.5 * len(tk))
        or _title_then_sub(key(e.text), tk, sk)
        # (or the subheading set over the title, read as one line with it: "ITC Hotels" over
        # "Poised for Next Horizon of Growth")
        or (sk and key(e.text) == f"{sk} {tk}"))), None)


def _title_then_sub(k: str, tk: str, sk: str) -> bool:
    """`k` is the title `tk` followed by the opening words of the subheading `sk`."""
    rest = k[len(tk) + 1:] if k.startswith(tk + " ") else ""
    return bool(rest and sk) and (sk == rest or sk.startswith(rest + " "))


def has_title_heading(secs: list[dict], els: list, title: str | None, sub: str | None = None) -> bool:
    """The page's own title is one of this layout's headings."""
    el = _title_line(els, title, sub)
    return el is not None and any(x["type"] == "heading" and el.id in x["ids"] for x in secs)


def title_first(secs: list[dict], els: list, title: str | None, sub: str | None = None) -> list[dict]:
    """A page rebuilt as web sections keeps its own title as its heading: when the layout set
    the line holding the page's title as something else (a row of labels, a card title, a
    paragraph), it becomes the heading where it stood."""
    el = _title_line(els, title, sub)
    if el is None or has_title_heading(secs, els, title, sub):
        return secs
    out, placed = [], False
    for x in secs:
        if not placed and _holds(x, el.id):
            placed = True
            # a title that can't be shown as text (a picture of itself, or text that would read as a
            # lone mark) is shown as printed, and still says its words: the section heading
            from app.render.web_layout import title_like
            out.append({"type": "heading", "level": 1, "ids": [el.id],
                        **({} if title_like([el]) else {"alt": title, "pictured": True})})
            rest = _drop_id(x, el.id)
            if rest:
                out.append(rest)
        else:
            out.append(x)
    return out


def title_apart(secs: list[dict], els: list, title: str | None, sub: str | None = None) -> list[dict]:
    """The page's title is a heading of its own: other lines a layout set in the same heading
    (the slide's tagline, "India Remains Resilient" beside "Global Growth moderating …") follow
    it as a line of their own, so the two never run together."""
    el = _title_line(els, title, sub)
    if el is None:
        return secs
    out = []
    for x in secs:
        if x["type"] == "heading" and el.id in x["ids"] and len(x["ids"]) > 1:
            out.append({**x, "ids": [el.id]})
            out.append({"type": "paragraph", "ids": [i for i in x["ids"] if i != el.id]})
        else:
            out.append(x)
    return out


def alts_unrepeated(page_html: str, also: str = "") -> str:
    """The page's HTML with each picture's alt text keeping only the words the page doesn't
    show as text (`also`: its title and subheading, shown over it): words laid over the picture,
    set under it or anywhere else on the page are read there already, so an alt never repeats
    them. An alt left with fewer than two words is empty (alt=""): the picture says nothing the
    page's text doesn't."""
    from app.extraction.page_titles import key as _key
    shown = set(_key(html.unescape(re.sub(r"<[^>]+>", " ", page_html)) + " " + (also or "")).split())

    def fix(m) -> str:
        rest = [w for w in html.unescape(m.group(1)).split() if _key(w) and not all(t in shown for t in _key(w).split())]
        return f'alt="{html.escape(" ".join(rest)) if len(rest) >= 2 else ""}"'
    return re.sub(r'alt="([^"]*)"', fix, page_html)


def inner_pictures(els: list, overlaid=None) -> list[str]:
    """The ids of the elements an overlaid picture already shows: the pictures with words set
    on them that lie inside another picture of the
    page with words of its own: cut from the page with its words laid over it (`overlaid(o)`,
    `_web_pages`), the outer one shows the inner one and every word inside its box, the inner
    one's among them. Inside: its words within the outer picture's box with its words (what its
    cut-out takes), most of its own box too (a pill drawn a little wider than its word), and
    smaller than it."""
    def region(e) -> tuple:
        lbs = e.meta.get("labels") or []
        return (min([e.bbox[0]] + [lb.bbox[0] for lb in lbs]), min([e.bbox[1]] + [lb.bbox[1] for lb in lbs]),
                max([e.bbox[2]] + [lb.bbox[2] for lb in lbs]), max([e.bbox[3]] + [lb.bbox[3] for lb in lbs]))

    def words(e) -> set[str]:
        return {w for lb in e.meta.get("labels") or [] for w in lb.text.split()}
    pics = [e for e in els if e.kind == "picture"]
    out = []
    for e in pics:
        if not words(e):
            continue
        r = region(e)
        area = (r[2] - r[0]) * (r[3] - r[1])
        own = max(1e-6, (e.bbox[2] - e.bbox[0]) * (e.bbox[3] - e.bbox[1]))
        for o in pics:
            R = region(o)
            if o is e or (R[2] - R[0]) * (R[3] - R[1]) <= area or not words(o):
                continue
            covered = max(0.0, min(e.bbox[2], R[2]) - max(e.bbox[0], R[0])) * max(0.0, min(e.bbox[3], R[3]) - max(e.bbox[1], R[1]))
            if all(R[0] - 1 <= lb.bbox[0] and lb.bbox[2] <= R[2] + 1 and R[1] - 1 <= lb.bbox[1] and lb.bbox[3] <= R[3] + 1
                   for lb in e.meta.get("labels") or []) and covered >= 0.5 * own and (overlaid is None or overlaid(o)):
                out.append(e.id)
                break
    # text the layout shows on its own (a caption, a label) set wholly inside such a picture's
    # cut-out is laid over that picture, word for word: shown there, not a second time under it
    # (a photo behind a passage lays nothing over itself: its passage stays the page's text)
    for t in els:
        if t.kind != "text":
            continue
        for o in pics:
            R = region(o)
            if words(o) and not o.meta.get("backdrop") and not o.meta.get("pair") and \
                    R[0] - 1 <= t.bbox[0] and t.bbox[2] <= R[2] + 1 and R[1] - 1 <= t.bbox[1] and t.bbox[3] <= R[3] + 1 \
                    and (overlaid is None or overlaid(o)):
                out.append(t.id)
                break
    return out


def printed_bars(els: list, overlay, plain, head: str = "", printed=None) -> list[str]:
    """The ids of the pictures that are only a bar with words printed on it, which can't be cut
    out without them (`overlay(o)` is None: it runs into the page's running band, a title bar at
    the slide's top), every one of those words set on the page as text already — the page's title
    and its tagline (`head`), a text block, a picture's title or caption: the bar as printed
    would show those words a second time, in its pixels. A flat fill as cut from the page as
    printed (`plain(o)`: a bar, never a photo or a chart). Its words are its labels, the text
    blocks set on it and, given `printed(o)`, the words the page prints in its box (a title the
    page took for its heading is no block of its own)."""
    from app.extraction.page_titles import key as _key
    shown: set[str] = set(_key(head).split())
    for e in els:
        texts = [e.text] if e.kind == "text" else [t.text for t in ([e.meta["title"]] if e.meta.get("title") is not None else [])
                                                   + list(e.meta.get("caption") or [])]
        for t in texts:
            shown |= set(_key(t).split())
    out = []
    for e in els:
        if e.kind != "picture" or e.meta.get("backdrop"):
            continue
        x0, y0, x1, y1 = e.bbox
        on = [lb.text for lb in e.meta.get("labels") or []] + \
             [t.text for t in els if t.kind == "text" and x0 <= (t.bbox[0] + t.bbox[2]) / 2 <= x1
              and y0 <= (t.bbox[1] + t.bbox[3]) / 2 <= y1] + (list(printed(e)) if printed else [])
        words = set(_key(" ".join(on)).split())
        if words and words <= shown and overlay(e) is None and plain(e):
            out.append(e.id)
    return out


def bare_bars(els: list, overlay, plain) -> list[str]:
    """The ids of the pictures that are only the bar their words were printed on: cut out with
    no word laid over it (`overlay(o)` gives its words' HTML, none), a flat fill as cut from
    the page's artwork (`plain(o)`, elements.flat_image: a bar, not a photo or a chart), and
    every word printed on it set
    on the page as text elsewhere (a text block, a picture's title or caption) — or a flat
    picture behind the page's text (a backdrop: its text is the page's)."""
    from app.extraction.page_titles import key as _key
    shown: set[str] = set()
    for e in els:
        texts = [e.text] if e.kind == "text" else [t.text for t in ([e.meta["title"]] if e.meta.get("title") is not None else [])
                                                   + list(e.meta.get("caption") or [])]
        for t in texts:
            shown |= set(_key(t).split())
    out = []
    for e in els:
        if e.kind != "picture":
            continue
        lbs = e.meta.get("labels") or []
        words = set(_key(" ".join(lb.text for lb in lbs)).split())
        # (a picture behind text — a backdrop — lays none of the text over itself: the text is the
        # page's own; a flat one is only the bar or panel that text was printed on)
        if not e.meta.get("backdrop") and (not words or not words <= shown):
            continue
        ov = overlay(e)
        if ov is not None and not re.sub(r"<[^>]+>|\s", "", ov[1]) and plain(e):
            out.append(e.id)
    return out


def captions_laid_over(els: list, overlaid) -> None:
    """A picture's own caption (elements: the text set right under it) printed inside the
    picture's cut-out is laid over that picture with its other words when it is cut out with
    them (`overlaid(o)`): it is no caption under it as well. Such captions are taken off the
    picture (its meta), in place."""
    for o in els:
        caps = o.meta.get("caption") if o.kind == "picture" else None
        lbs = o.meta.get("labels") or []
        if not caps or not lbs or o.meta.get("backdrop") or o.meta.get("pair"):
            continue
        R = (min([o.bbox[0]] + [lb.bbox[0] for lb in lbs]), min([o.bbox[1]] + [lb.bbox[1] for lb in lbs]),
             max([o.bbox[2]] + [lb.bbox[2] for lb in lbs]), max([o.bbox[3]] + [lb.bbox[3] for lb in lbs]))
        inside = [c for c in caps if R[0] - 1 <= c.bbox[0] and c.bbox[2] <= R[2] + 1 and R[1] - 1 <= c.bbox[1] and c.bbox[3] <= R[3] + 1]
        if inside and overlaid(o):
            o.meta["caption"] = [c for c in caps if not any(c is i for i in inside)]


# A hub diagram's centre is set at least this many times the size of every block round it: a step
# up the type scale (sizes a heading steps up by are a fifth or more apart), not a rounding apart.
HUB_STEP = 1.2


def hub_html(pieces: list, labels: list, words) -> str:
    """The words laid over a picture (`words(pieces)` is their positioned HTML). When the
    picture is a hub-and-spoke diagram — one block of its words set larger than every other,
    with the others round it on both sides across and down — the hub is the diagram's heading
    and the blocks round it a list under it, in reading order, so screen readers and crawlers
    get its structure. Each word is still laid over the picture once, where it is printed (the
    heading and list wrap the positioned words and take no room: .rf-vis-t h4/ul/li)."""
    if len(labels) < 3:
        return words(pieces)
    hub = max(labels, key=lambda lb: lb.size or 0)
    rest = [lb for lb in labels if lb is not hub]
    mid = lambda b: ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)                      # noqa: E731
    hx, hy = mid(hub.bbox)
    cs = [mid(lb.bbox) for lb in rest]
    # (set a type size up from every other block, HUB_STEP: a bar chart's values set alike, "25311"
    # in 15.3 pt beside "75309" in 15.2 pt, have no hub — a point's tenth is no heading)
    if not (all((hub.size or 0) >= HUB_STEP * (lb.size or 0) for lb in rest)
            and min(c[0] for c in cs) < hx < max(c[0] for c in cs) and min(c[1] for c in cs) < hy < max(c[1] for c in cs)):
        return words(pieces)

    def of(lb) -> list:
        x0, y0, x1, y1 = lb.bbox
        return [q for q in pieces if x0 - 1 <= (q.x0 + q.x1) / 2 <= x1 + 1 and y0 - 1 <= q.baseline - q.size * 0.3 <= y1 + 1]
    taken = {id(q) for lb in labels for q in of(lb)}
    loose = [q for q in pieces if id(q) not in taken]
    # (the spokes in the order the words come: as the drawing reads round, words_in_order)
    at = {id(q): k for k, q in enumerate(pieces)}
    rest.sort(key=lambda lb: min((at[id(q)] for q in of(lb)), default=len(pieces)))
    return (f'<h4>{words(of(hub))}</h4> <ul>' + "".join(f"<li>{words(of(lb))}</li>" for lb in rest if of(lb))
            + "</ul>" + (" " + words(loose) if loose else ""))


def _web_pages(schema: dict, pdf_bytes: bytes, numbers: list[int], layouts: dict[int, dict], base: str,
               art: dict, titles: dict[int, str] | None = None,
               titled: set[int] | None = None,
               title_only: set[int] | None = None,
               subtitles: dict[int, str] | None = None,
               tops: dict[int, float] | None = None, doc=None,
               overlays: dict[int, list] | None = None) -> tuple[dict[int, Markup], dict[str, bytes]]:
    """Design-led pages rebuilt as web sections. A paid-for AI layout is used when it was
    made for exactly these elements (same fingerprint); every other page gets the built-in
    layout (no AI, no credits). A page that can't be read keeps its designed look.

    Each picture and each kept line is cut from the page's printed artwork into its own small
    webp file, so the reader sees images appear one by one instead of waiting on the whole
    page to download. Returns (page HTML, the crop files to add to the bundle). `doc`, when
    given, is the PDF already open (its page furniture, elements._furniture, is read once)."""
    if not numbers:
        return {}, {}
    import io

    import pymupdf
    from PIL import Image

    from app.render import ai_layout, elements, web_layout
    out: dict[int, Markup] = {}
    crop_files: dict[str, bytes] = {}
    own = doc is None
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf") if own else doc
    try:
        bands = pages_mod.running_bands(doc, range(1, doc.page_count + 1))
        for n in sorted(set(numbers)):
            printed = f"pages/p{n:04d}-print.webp"
            if printed not in art or n > doc.page_count:
                continue
            page = doc[n - 1]
            els = elements.page_elements(page, schema, n, chart_boxes(schema, n))
            if not els:
                continue
            lay = layouts.get(n)
            by_ai = bool(lay and ai_layout.fingerprint(els) == lay.get("fingerprint"))
            secs, drawn = web_layout.auto_layout(els, bands.get(n))
            if by_ai:
                # the model's answer, held to the page's own structure (ai_layout.checked): its order
                # and units, or the built-in layout of the page when it strays too far
                mine, why = ai_layout.checked({"sections": lay.get("sections") or []}, els, secs,
                                              drawn[len(els):])
                if mine is not None:
                    secs, drawn = mine, els
                if why:
                    log.info("page %s: AI layout %s", n, "set aside: " + why if mine is None else why)
            if not secs:
                continue
            # one heading rule for both layouts; the page's own title then stays its heading
            sub = (subtitles or {}).get(n)
            secs = title_apart(title_first(web_layout.checked_headings(secs, drawn), drawn, (titles or {}).get(n), sub),
                               drawn, (titles or {}).get(n), sub)
            if titled is not None and has_title_heading(secs, drawn, (titles or {}).get(n), sub):
                titled.add(n)
            # nothing but the page's title and its subheading (a divider slide's name on a plain
            # page, "Q2 FY27 Results" over "Headline Financials & Business Highlights")
            from app.extraction.page_titles import key as _key
            ids = [i for x in secs for i in x.get("ids", [])]
            if title_only is not None and all(x["type"] == "heading" for x in secs) and (titles or {}).get(n) and \
                    _key(" ".join(e.text for e in drawn if e.id in ids)) in \
                    {_key(titles[n]), _key(titles[n] + " " + ((subtitles or {}).get(n) or ""))}:
                title_only.add(n)
            W, H = page.rect.width, page.rect.height
            sheet = Image.open(io.BytesIO(art[printed]))         # the page as printed, at render scale
            sx, sy = sheet.width / W, sheet.height / H

            def crop_url(e, _n=n, _sheet=sheet, _sx=sx, _sy=sy) -> str:
                name = f"pages/p{_n:04d}-x{e.id}.webp"
                if name not in crop_files:
                    x0, y0, x1, y1 = e.bbox
                    box = (max(0, int(x0 * _sx)), max(0, int(y0 * _sy)),
                           min(_sheet.width, int(round(x1 * _sx))), min(_sheet.height, int(round(y1 * _sy))))
                    if box[2] > box[0] and box[3] > box[1]:
                        crop_files[name] = pages_mod.webp(_sheet.crop(box))
                return f"{ORIGIN_PLACEHOLDER}{base}{name}"

            # A picture with words of its own set on it (captions under packs, a chart's labels) is
            # cut from the page's artwork without its text, and the words are laid over it as text
            # where they are printed — as on a text page — so they are never shown twice (once in
            # the picture, once as text).
            art_name = f"pages/p{n:04d}.webp"
            c0 = (tops or {}).get(n)
            overlay = None
            artwork = None
            if art_name in art and c0 is not None and (schema["metadata"].get("extraction") or {}).get("methods", {}).get(str(n)) != "ocr":
                artwork = Image.open(io.BytesIO(art[art_name]))
                ax = artwork.width / W
                pieces = pages_mod._merge_adjacent(pages_mod.page_pieces(page, schema, n))

                def overlay(e, _n=n, _art=artwork, _ax=ax, _c0=c0, _pieces=pieces, _W=W, _H=H, _drawn=drawn,
                            _charts=[tuple(c) for c in chart_boxes(schema, n)]):
                    labels = e.meta.get("labels") or []
                    if e.kind != "picture" or not (labels or e.meta.get("backdrop")):
                        return None
                    x0 = min([e.bbox[0]] + [lb.bbox[0] for lb in labels])
                    y0 = min([e.bbox[1]] + [lb.bbox[1] for lb in labels])
                    x1 = max([e.bbox[2]] + [lb.bbox[2] for lb in labels])
                    y1 = max([e.bbox[3]] + [lb.bbox[3] for lb in labels])
                    own = (x0, y0, x1, y1)              # the picture and its labels, as read
                    if not e.meta.get("backdrop") and y0 >= _c0 - 0.5:
                        x0, y0, x1, y1 = pages_mod.words_reach((x0, y0, x1, y1), _pieces, _c0, _c0 + _art.height / _ax)
                    # a picture bled past the page's edge (a side panel set from -2 to 543 on a
                    # 540-high slide) is the part of it on the page
                    x0, y0, x1, y1 = max(0.0, x0), max(0.0, y0), min(_W, x1), min(_H, y1)
                    # a picture run into the page's running header or footer band (merged with the
                    # footer bar it touches) is the part of it in the drawn part of the page: the
                    # band is page furniture, left out of every page. Most of it must be there (and
                    # all of its words), else it is cut from the page as printed, as before.
                    d1 = _c0 + _art.height / _ax
                    cy0, cy1 = max(y0, _c0), min(y1, d1)
                    if cy1 - cy0 >= max(20.0, 0.5 * (y1 - y0)) and \
                            all(_c0 - 0.5 <= lb.bbox[1] and lb.bbox[3] <= d1 + 0.5 for lb in labels):
                        y0, y1 = cy0, cy1
                    box = (max(0, int(x0 * _ax)), max(0, int((y0 - _c0) * _ax)),
                           min(_art.width, int(round(x1 * _ax))), min(_art.height, int(round((y1 - _c0) * _ax))))
                    if y0 < _c0 - 0.5 or (y1 - _c0) * _ax > _art.height + 1 or box[2] <= box[0] or box[3] <= box[1]:
                        return None                    # partly outside the drawn part of the page
                    name = f"pages/p{_n:04d}-c{e.id}.webp"
                    if name not in crop_files:
                        crop_files[name] = pages_mod.webp(_art.crop(box))
                    rw, rh = x1 - x0, y1 - y0
                    # (a photo behind a passage: the passage is the page's text, nothing is laid over)
                    inside = [] if e.meta.get("backdrop") else pages_mod.words_on(own, _pieces)
                    # (its own caption is HTML text under it: never laid over it as well)
                    caps = [c.bbox for c in e.meta.get("caption") or []]
                    inside = [q for q in inside if not any(c[0] - 1 <= (q.x0 + q.x1) / 2 <= c[2] + 1
                                                           and c[1] - 1 <= q.baseline - 0.3 * q.size <= c[3] + 1
                                                           for c in caps)]
                    # read as the drawing reads: each block of the page's text set on it whole, the
                    # blocks along the widest white space first (web_layout.words_in_order) — a
                    # chart's values and axis row by row, as before
                    blocks = [lb.bbox for lb in labels] + [t.bbox for t in _drawn if t.kind == "text" and
                                                           own[0] <= (t.bbox[0] + t.bbox[2]) / 2 <= own[2] and
                                                           own[1] <= (t.bbox[1] + t.bbox[3]) / 2 <= own[3]]
                    if read_by_blocks(own, labels, blocks, inside, _charts):
                        inside = web_layout.words_in_order(inside, blocks)
                    else:
                        inside = pages_mod.overlay_order(inside)      # row by row; a chart's columns down
                    html_ = hub_html(inside, labels, lambda ps: pages_mod.pieces_html(
                        ps, lambda q: pages_mod.piece_html(q, rw, rh, schema["figures"], y0, x0)))
                    if overlays is not None:
                        overlays.setdefault(_n, []).append((x0, y0, x1, y1))
                    return f"{ORIGIN_PLACEHOLDER}{base}{name}", html_, (x0, y0, x1, y1)

            # a picture set inside another picture of the page (a label's pill drawn over a photo
            # strip, its word among the strip's) is shown by that one, pill and word, when that one
            # is cut out with its words laid over it: never a second time on its own
            if overlay is not None:
                for eid in inner_pictures(drawn, lambda o, _ov=overlay: _ov(o) is not None):
                    secs = [x for x in (_drop_id(sec, eid) for sec in secs) if x]
                captions_laid_over(drawn, lambda o, _ov=overlay: _ov(o) is not None)
                # a bar its words were printed on (a grey label bar over a chart), cut out with none of
                # them left on it because the page sets them as text (the chart's title): a blank bar,
                # never a picture of its own
                def plain(o, _ov=overlay, _art=artwork, _c0=c0, _W=W):
                    # the picture as cut from the page's artwork, which is drawn without its words
                    got = _ov(o)
                    if got is None or _art is None:
                        return False
                    x0, y0, x1, y1 = got[2]
                    k = _art.width / _W
                    return elements.flat_image(_art.crop((int(x0 * k), int((y0 - _c0) * k), int(x1 * k), int((y1 - _c0) * k))))
                secs = drop_pictures(secs, bare_bars(drawn, lambda o, _ov=overlay: _ov(o), plain))
            # a bar shown as printed, its words in its pixels, whose words the page sets as text
            # already (a title bar in the running band, under the page's own title): never twice
            def printed_plain(o, _sheet=sheet, _sx=sx, _sy=sy, _drawn=drawn, _page=page):
                # the bar as printed, its words painted out in its own commonest colour (the
                # printed page still has them: they are not what makes it a photo)
                x0, y0, x1, y1 = o.bbox
                box = (max(0, int(x0 * _sx)), max(0, int(y0 * _sy)), min(_sheet.width, int(round(x1 * _sx))),
                       min(_sheet.height, int(round(y1 * _sy))))
                if box[2] <= box[0] or box[3] <= box[1]:
                    return False
                img = _sheet.crop(box).convert("RGB")
                ground = max(img.getcolors(img.width * img.height) or [(0, (255, 255, 255))])[1]
                boxes = [w.bbox for w in list(o.meta.get("labels") or []) + [t for t in _drawn if t.kind == "text"]] + \
                    [tuple(w[:4]) for w in _page.get_text("words")]
                from PIL import ImageDraw
                pen = ImageDraw.Draw(img)
                for b in boxes:
                    if x0 <= (b[0] + b[2]) / 2 <= x1 and y0 <= (b[1] + b[3]) / 2 <= y1:
                        # (a little past the word's box: its shadow and the letters' soft edges)
                        pad = 0.25 * (b[3] - b[1])
                        pen.rectangle([(b[0] - x0 - pad) * _sx, (b[1] - y0 - pad) * _sy,
                                       (b[2] - x0 + pad) * _sx, (b[3] - y0 + pad) * _sy], fill=ground)
                return elements.flat_image(img)
            def printed_words(o, _page=page):
                # the words the page prints with their middle in the picture's box
                x0, y0, x1, y1 = o.bbox
                return [w[4] for w in _page.get_text("words") if x0 <= (w[0] + w[2]) / 2 <= x1 and y0 <= (w[1] + w[3]) / 2 <= y1]
            for eid in printed_bars(drawn, overlay or (lambda o: None), printed_plain,
                                    f"{(titles or {}).get(n) or ''} {(subtitles or {}).get(n) or ''}", printed_words):
                secs = _without_picture([x for x in (_drop_id(sec, eid) for sec in secs) if x], eid)
            out[n] = Markup(alts_unrepeated(str(ai_layout.render(secs, drawn, crop_url=crop_url, W=W, H=H, overlay=overlay)),
                                            f"{(titles or {}).get(n) or ''} {(subtitles or {}).get(n) or ''}"))
    finally:
        if own:
            doc.close()
    return out, crop_files


def design_led_pages(schema: dict) -> set[int]:
    """Pages led by pictures, not prose (see DESIGNED_*): shown whole, or as AI-laid-out
    web sections. One definition, used by the renderer and by the AI layout step."""
    sizes = {p["page"]: (p["width"], p["height"]) for p in schema.get("pages") or []}
    page_blocks: dict[int, list] = {}
    for sec in schema["sections"]:
        for b in sec["blocks"]:
            pg = (b.get("source") or {}).get("page")
            if pg:
                page_blocks.setdefault(pg, []).append(b)
    out = set()
    for pg, bl in page_blocks.items():
        # a table — or one shown as it looks in the PDF — makes the page a text page
        if any(b["type"] == "table" or b.get("from_table") for b in bl):
            continue
        # (a run of small logos is shown, but doesn't make a page a picture page)
        # (nor does a drawing whose words are the page's text, as a photo behind a passage doesn't)
        charts = [b for b in bl if b["type"] == "chart" and b["source"].get("bbox") and not b.get("pictures")
                  and not b.get("backdrop") and not b.get("drawing")]
        paras = [b for b in bl if b["type"] == "paragraph"]
        w, h = sizes.get(pg, (595.0, 842.0))
        share = sum((b["source"]["bbox"][2] - b["source"]["bbox"][0]) * (b["source"]["bbox"][3] - b["source"]["bbox"][1])
                    for b in charts) / max(1.0, w * h)
        total_words = sum(_words(b) for b in paras)
        avg_words = (total_words / len(paras)) if paras else 0
        # (or two or more pictures on a page whose text is nothing but many separate labels of
        # a few words each — a spread of photos and icons under their names, more named items
        # than the pictures found: a picture laid twice, on its own shadow, is now read once, so
        # the page is not judged by counting duplicates. A few labels round two charts stay that
        # graphic's labels.)
        labels_only = len(paras) >= DESIGNED_MANY_VISUALS and all(0 < _words(b) <= GRAPHIC_FRAGMENT_WORDS for b in paras)
        picture_led = (share >= DESIGNED_MIN_SHARE
                       or (len(charts) >= DESIGNED_MANY_VISUALS and share >= DESIGNED_MANY_SHARE)
                       or (len(charts) >= DESIGNED_MIN_VISUALS and avg_words < DESIGNED_MAX_CAPTION_WORDS)
                       or (len(charts) >= 2 and labels_only))
        if total_words < DESIGNED_MAX_WORDS and picture_led:
            out.add(pg)
    return out


def whole_pages(schema: dict) -> set[int]:
    """Pages shown whole rather than as web text: design-led pages, and pages with little
    text, no table and nothing to cut out (a photo spread). AI layout may rebuild these."""
    words: dict[int, int] = {}
    kinds: dict[int, set] = {}
    for sec in schema["sections"]:
        for b in sec["blocks"]:
            pg = (b.get("source") or {}).get("page")
            if not pg:
                continue
            kinds.setdefault(pg, set()).add(b["type"] if b["type"] != "chart" or b["source"].get("bbox") else "x")
            if b["type"] == "paragraph":
                words[pg] = words.get(pg, 0) + _words(b)
    sparse = {pg for pg, k in kinds.items()
              if words.get(pg, 0) < REFLOW_MIN_WORDS and "table" not in k and "chart" not in k}
    return design_led_pages(schema) | sparse


def company_printed(pdf_bytes: bytes | None, page: int, company: str | None) -> bool:
    """The company's name (without its legal form: "ITC" for "ITC Limited") is printed as text on
    PDF page `page`: as whole words, in its text layer. Without the PDF, as before: True."""
    if not pdf_bytes:
        return True
    if not company:
        return False
    from app.extraction.detect import _LEGAL_SUFFIX
    from app.extraction.page_titles import key
    core = key(_LEGAL_SUFFIX.sub("", " " + company.strip()).strip()) or key(company)
    return bool(core) and f" {core} " in f" {printed_text(pdf_bytes, page)} "


def cover_art_boxes(pdf_bytes: bytes | None, schema: dict, page: int) -> list[tuple]:
    """The boxes of the pictures placed on PDF page `page` when the extractor read that page by
    OCR (its text layer is nearly empty: a cover drawn as artwork). OCR read off such a picture
    — the brand names printed on the packs of a collage — is lettering in the picture, which the
    cover shows as it is; it is no line the cover prints. A picture covering the page
    (pdf.PAGE_SIZED: a scan, or the cover's background photo) is not one: the words read off it
    are the page's own. [] without the PDF, or for a page read from its text layer."""
    from app.extraction.pdf import PAGE_SIZED
    info = next((p for p in schema.get("pages") or [] if p.get("page") == page), None)
    if not pdf_bytes or not info or info.get("method") != "ocr":
        return []
    import pymupdf
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception:  # noqa: BLE001 - an unreadable PDF: no pictures known
        return []
    try:
        if not 0 < page <= doc.page_count:
            return []
        pg = doc[page - 1]
        area = pg.rect.width * pg.rect.height
        return [tuple(i["bbox"]) for i in pg.get_image_info()
                if (i["bbox"][2] - i["bbox"][0]) * (i["bbox"][3] - i["bbox"][1]) < PAGE_SIZED * area]
    finally:
        doc.close()


def _on_art(b: dict, art: list[tuple]) -> bool:
    """Block `b` lies wholly inside one of the pictures `art` (cover_art_boxes), to a point."""
    bb = (b.get("source") or {}).get("bbox")
    return bool(bb) and any(a[0] - 1 <= bb[0] and a[1] - 1 <= bb[1] and bb[2] <= a[2] + 1 and bb[3] <= a[3] + 1
                            for a in art)


def printed_text(pdf_bytes: bytes | None, page: int) -> str | None:
    """The words PDF page `page` prints in its text layer, compared as titles are
    (`page_titles.key`). None without the PDF."""
    if not pdf_bytes:
        return None
    import pymupdf
    from app.extraction.page_titles import key
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception:  # noqa: BLE001 - an unreadable PDF prints nothing
        return ""
    try:
        return key(doc[page - 1].get_text()) if 0 < page <= doc.page_count else ""
    finally:
        doc.close()


def _cover_title(sections: list[dict], cover: dict | None, m: dict, sizes: dict[str, float] | None = None,
                 printed: str | None = None) -> dict | None:
    """The title the cover prints, when it has one of its own: the heading of the section that
    page opens, found as that page's title (its top line in its largest type, page_titles), and
    more than the company's name. A cover whose title is set lower than where pages carry their
    titles (centred under a picture, so the page has no title of its own) is titled by its
    heading in the largest type, given `sizes` (section id -> its heading's type size in the
    PDF, `heading_sizes`). {"runs": its runs, "kind_shown": whether the report's period and
    kind add words the title doesn't already say — and, given `printed` (the cover's own text,
    `page_titles.key` form), only words the cover prints: under the cover's own title the hero
    shows no words the PDF doesn't (the report's period and kind as entered for it, "Q2 FY2024-25
    Investor Presentation" over a sustainability report's cover, stay for screen readers)}.
    None: the hero names the report by its period and kind, as before."""
    from app.extraction.page_titles import key
    if not cover:
        return None
    # the section the cover's own title opens (other lines on the cover open sections after it)
    on_cover = [x for x in sections if x.get("heading") and (x.get("source") or {}).get("page") == cover["n"]]
    sec = next((x for x in on_cover if x.get("page_title")), None)
    if not sec and sizes:
        from app.extraction.page_titles import is_the_company
        # (a phrase: a lone word on a cover is a fragment of a title set over several lines, or a label)
        heads = [x for x in on_cover if sizes.get(x["id"]) and not _is_junk_heading(x.get("heading_text") or "")
                 and not is_the_company(x.get("heading_text") or "", m.get("company"))
                 and sum(1 for w in (x.get("heading_text") or "").split() if sum(c.isalpha() for c in w) >= 2) >= 2]
        if heads:
            big = max(sizes[x["id"]] for x in heads)
            sec = next(x for x in heads if sizes[x["id"]] >= big - 0.5)
    if not sec:
        return None
    text = key(sec.get("heading_text") or "")
    if not text or text == key(m.get("company") or ""):
        return None
    said = set(key(f"{m.get('period_label') or ''} {REPORT_TYPE_TITLE.get(m.get('report_type'), '')}").split())
    return {"runs": sec["heading"], "id": sec["id"],
            "kind_shown": not said <= set(text.split()) and label_printed(m, printed)}


def company_heads_page(sections: list[dict], cover: dict | None, m: dict, printed: str | None = None) -> bool:
    """The first page shows the company's name itself, as entered for the report (compared as
    titles are, `page_titles.key`): as its own heading, or among the words it prints (`printed`,
    `printed_text`): a statement page with "ITC Limited" set over its table."""
    from app.extraction.page_titles import key
    name = key(m.get("company") or "")
    first = cover["n"] if cover else 1
    if not name:
        return False
    if printed and f" {name} " in f" {printed} ":
        return True
    return any(key(x.get("heading_text") or "") == name for x in sections
               if x.get("heading") and (x.get("source") or {}).get("page") == first)


def label_printed(m: dict, printed: str | None) -> bool:
    """The report's period and kind as entered for it ("Q1 FY27" "Results") are words its first
    page prints, given that page's text (`printed_text`): only then are they on the web page's
    body, as text; otherwise they name the report in the document's title, description and
    structured data only, never set among the PDF's words. No PDF text to compare: as before."""
    from app.extraction.page_titles import key
    said = set(key(f"{m.get('period_label') or ''} {REPORT_TYPE_TITLE.get(m.get('report_type'), '')}").split())
    return printed is None or said <= set(printed.split())


def page1_is_cover(schema: dict) -> bool:
    """Page 1 is shown whole as the hero's cover ONLY when it is a true title/picture cover —
    little text, no table — with nothing to read. A content-rich first page (a product
    spread, an opening section) is rebuilt as a real web page like every other page, instead
    of being pasted in as a screenshot of the PDF. One definition, used by the renderer and
    the AI-layout step so they agree on whether page 1 reflows."""
    words = 0
    has_table = False
    for sec in schema["sections"]:
        for b in sec["blocks"]:
            if (b.get("source") or {}).get("page") == 1:
                if b["type"] == "paragraph":
                    words += _words(b)
                elif b["type"] == "table" or b.get("from_table"):
                    has_table = True
    return not (words >= REFLOW_MIN_WORDS or has_table)


def read_by_blocks(own: tuple, labels: list, blocks: list, inside: list, charts: list) -> bool:
    """The words laid on a picture are read block by block (web_layout.words_in_order) — unless
    they are a chart's: labels the extractor's chart took (in_chart), or words set inside a chart
    region lying on the picture (its values and axis, read row by row). A chart region with none
    of the words in it (a photo the extractor kept as an image-only chart) leaves them blocks."""
    def holds_words(c) -> bool:
        return any(c[0] <= (q.x0 + q.x1) / 2 <= c[2] and c[1] <= q.baseline - 0.3 * q.size <= c[3] for q in inside)
    return len(blocks) >= 2 and not any(lb.meta.get("in_chart") for lb in labels) \
        and not any(_overlap_share(own, c) >= 0.5 and holds_words(c) for c in charts)


def _overlap_share(a: tuple, b: tuple) -> float:
    """How much of box b lies on box a (0..1)."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    area = (b[2] - b[0]) * (b[3] - b[1])
    return w * h / area if w > 0 and h > 0 and area > 0 else 0.0


def chart_boxes(schema: dict, page: int) -> list:
    return [b["source"]["bbox"] for sec in schema["sections"] for b in sec["blocks"]
            if b["type"] == "chart" and (b.get("source") or {}).get("page") == page and b["source"].get("bbox")]


_CONTENTS_TITLE = re.compile(r"^\s*(table of )?contents\s*$", re.I | re.M)


def _contents_title_sizes(page) -> list[float]:
    """The type size of each line on the page that reads as a contents title."""
    if not _CONTENTS_TITLE.search(page.get_text()):
        return []
    return [max(s["size"] for s in ln["spans"]) for blk in page.get_text("dict")["blocks"]
            for ln in blk.get("lines", []) if ln["spans"]
            and _CONTENTS_TITLE.search("".join(s["text"] for s in ln["spans"]))]


def _contents_pages(pdf_bytes: bytes) -> set[int]:
    """The PDF's own contents page(s) near the front: page numbers mean nothing on the web.

    A contents title set the same size on many pages is a navigation tab or running header
    (a small "Contents" link printed on every page), not that page's own title: it doesn't
    make the page a contents page. The same rule as a page's title (page_titles.RUNNING_PAGES)."""
    import pymupdf

    from app.extraction.page_titles import RUNNING_PAGES
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        front = range(1, min(6, doc.page_count + 1))
        sizes = {n: _contents_title_sizes(doc[n - 1]) for n in front}
        if not any(sizes.values()):
            return set()
        sizes |= {n: _contents_title_sizes(doc[n - 1]) for n in range(len(front) + 1, doc.page_count + 1)}

        def running(size: float) -> bool:
            return sum(1 for ss in sizes.values() if any(abs(s - size) <= 0.5 for s in ss)) >= RUNNING_PAGES
        return {n for n in front if any(not running(s) for s in sizes[n])}
    finally:
        doc.close()


def left_out_pages(schema: dict, pdf_bytes: bytes) -> set[int]:
    """Pages the web edition leaves out on purpose: the PDF's own contents page(s) near the front
    ("In this report" does that job on the web). The page check uses the same rule."""
    page_count = (schema["metadata"].get("source_pdf") or {}).get("page_count")
    tables = {b["id"]: b for x in schema["sections"] for b in x["blocks"] if b["type"] == "table"}
    return ({tables[tid]["source"]["page"] for tid in story.index_links(schema, page_count)
             if tid in tables and tables[tid]["source"]["page"] <= 5} | _contents_pages(pdf_bytes))


def _words(b: dict) -> int:
    return sum(len(r.get("t", "").split()) + ("f" in r) for r in b.get("runs") or [])


# ---- key figures: the report's own headline numbers, in a strip on its front page ----------
# Chosen from the PDF's structure only: a number the PDF sets far larger than its body text, with
# a short label set right over, under or beside it (a KPI tile, "Segment Revenue" over "4452 cr.
# ▲12.0%"), and the extractor's KPI tiles (schema "stat" blocks). The value and its label are the
# page's own text as the web page shows it (elements.page_elements: every number a verified
# figure, its direction mark and colour kept), never typed.
KEY_FIGURE_SIZE = 1.5        # a headline number is set at least half again as large as the body
                             # text (a heading starts at 1.3×, web_layout.heading_level): what the
                             # eye reads first on its page
KEY_TILE_SIZE = 1.2          # a KPI tile the extractor found (a label over its value) needs only
                             # its value set visibly larger than the body text
KEY_VALUE_WORDS = 2          # a value is its number(s) with at most this many words (a unit: "cr.")
KEY_FIGURES_PER_PAGE = 2     # a page's own one or two headline numbers, not its whole grid of them
KEY_FIGURES_MAX = 8          # a strip to start from, not a second copy of the report
_FIG_ID = re.compile(r'data-fig="([^"]+)"')
_DIGIT_RE = re.compile(r"\d")
_NUMERIC_KINDS = ("number", "percent", "bps", "multiple")


def _doc_body_size(doc) -> float:
    """The type size the document's running text is set in: the median size, weighted by
    characters, of every visible span on every page."""
    from app.extraction.pdf import MIN_VISIBLE_PT
    sizes: dict[float, int] = {}
    for page in doc:
        for blk in page.get_text("dict")["blocks"]:
            for ln in blk.get("lines", ()):
                for s in ln["spans"]:
                    n = len(s["text"].strip())
                    if n and s["size"] >= MIN_VISIBLE_PT:
                        sizes[round(s["size"], 1)] = sizes.get(round(s["size"], 1), 0) + n
    total, acc = sum(sizes.values()), 0
    for size in sorted(sizes):
        acc += sizes[size]
        if 2 * acc >= total:
            return size
    return 10.0


def _plain_words(text: str) -> list[str]:
    return [w for w in text.split() if not any(ch.isdigit() for ch in w)]


def _value_like(e, figures: dict) -> bool:
    """A piece of text that is a number as printed: it starts with a verified figure (with a value;
    a sign or a direction mark may come first), followed by at most a unit or a couple of words —
    every digit in it a figure (Element.safe). "Onboarding 4,000 FPOs" is a sentence, not a value."""
    if e.kind != "text" or not e.safe or e.lines > 2 or e.meta.get("unseen"):
        return False
    numeric = any(_amount(figures.get(fid) or {}) for fid in _FIG_ID.findall(e.html))
    toks = e.text.split()
    lead = next((i for i, t in enumerate(toks) if any(ch.isdigit() for ch in t)), None)
    return numeric and lead is not None and not any(sum(ch.isalpha() for ch in t) >= 2 for t in toks[:lead]) \
        and len([w for w in _plain_words(e.text) if any(ch.isalpha() for ch in w)]) <= KEY_VALUE_WORDS


def _mid_sentence(v, pool: list) -> bool:
    """A value set right under (within two of its lines, across half the narrower of the two) a line
    that carries on a sentence: it starts in lower case (layout._starts_lower, the second half of a
    sentence) and ends without a full stop, question or exclamation mark."""
    from app.extraction.layout import _starts_lower
    for u in pool:
        if u is v or u.kind != "text" or not u.text.strip():
            continue
        lh = (u.bbox[3] - u.bbox[1]) / max(1, u.lines)
        across = min(u.bbox[2], v.bbox[2]) - max(u.bbox[0], v.bbox[0])
        if 0 <= v.bbox[1] - u.bbox[3] <= 2 * lh and across >= 0.5 * min(u.bbox[2] - u.bbox[0], v.bbox[2] - v.bbox[0]) \
                and _starts_lower(u.text) and not u.text.rstrip().endswith((".", "!", "?")):
            return True
    return False


def _amount(f: dict) -> bool:
    """A figure that is an amount: a number, percentage, bps or multiple with a value, or a count
    printed with a mark the extractor keeps as written ("150+", "80+")."""
    return (f.get("kind") in _NUMERIC_KINDS and f.get("value") not in (None, "")) \
        or (f.get("kind") == "identifier" and (f.get("raw") or "")[:1].isdigit())


def _label_html(e) -> str:
    """A label's HTML: as the page shows it, or — words with no number in them that the page's
    pieces didn't reach (set under a large figure's box) — its own words, escaped."""
    return e.html or html.escape(e.text)


def _label_like(e, figures: dict) -> bool:
    """A short phrase that can name a value: a few words (a title's length at most), not itself a
    number, every digit in it a verified figure (a label with no digits is only words)."""
    from app.render.elements import TITLE_MAX_WORDS, is_bullet
    return e.kind == "text" and (e.safe or not _DIGIT_RE.search(e.text)) and not e.meta.get("unseen") and not is_bullet(e) \
        and len(e.text.split()) <= TITLE_MAX_WORDS and e.lines <= 3 and not _value_like(e, figures) \
        and sum(ch.isalpha() for w in _plain_words(e.text) for ch in w) >= 3


def _names_value(text: str) -> bool:
    """Words that can be a figure's name ("Segment Revenue", "FY24 Gross Revenue"): any number in
    them is a period, not another figure ("From 6 million" is a comparison, not a name); they
    start as a name starts, not in lower case ("over 1.2 million acres of land…", "lac acres"
    carry on a sentence or a unit); and they don't stop mid-phrase ("… equivalent to")."""
    from app.extraction import layout
    toks = text.split()
    if not toks or any(_DIGIT_RE.search(t) and not layout._period_word(t.strip(",.:;")) for t in toks):
        return False
    return not layout._starts_lower(text) and not layout.unfinished(text)


def _one_figure(e, figures: dict, value_html: str | None = None) -> bool:
    """A value is one number (and the change printed after it, "4452 cr. ▲12.0%"): its first
    figure an amount that is no period or span (a year set large, "2030", is a date), any
    second one a percentage. Two amounts side by side ("2.5 3.0 lac acres") are a comparison no
    single label names."""
    from app.extraction import layout
    fids = _FIG_ID.findall(e.html if value_html is None else value_html)
    if not fids or len(fids) > 2:
        return False
    first = figures.get(fids[0]) or {}
    raw = (first.get("raw") or "").strip("'’")
    # (nor a span of two numbers, "2-21", "68-135": a range of pages or years, not one figure)
    if layout._period_word(raw) or re.search(r"\d\s*[-–—]\s*\d", raw):
        return False
    return len(fids) == 1 or (figures.get(fids[1]) or {}).get("kind") == "percent"


def _counted(i: int, values: list[int], pool: list, sizes: dict, figures: dict) -> bool:
    """A value that is one of a run of counting numbers set alike on its page ("1" … "5", each in
    its step's badge): it numbers a step or an item, it is no headline figure. A whole number is
    counted when the number one below or above it is also set at its size (within a tenth)."""
    def whole(k: int) -> int | None:
        fids = _FIG_ID.findall(pool[k].html)
        f = figures.get(fids[0]) or {} if fids else {}
        raw = (f.get("raw") or "").strip()
        return int(raw) if raw.isdigit() and len(fids) == 1 and pool[k].text.strip() == raw else None
    n = whole(i)
    if n is None:
        return False
    return any(j != i and whole(j) in (n - 1, n + 1) and abs(sizes[j] - sizes[i]) <= 0.1 * sizes[i] for j in values)


def _label_gap(v, lab, vsize: float = 0.0) -> tuple[str, float] | None:
    """Where a label sits right next to a value, and how far (in the smaller type's size): "stack"
    (over or under it — the same reach as elements.reading_order's stacked pieces), "after" (on its
    line, just to its right) or "before" (just to its left), within one size of the value's type.
    None when it isn't next to it. A large number's box runs well above and below its digits (its
    type's ascent and descent), so a label may reach into it by up to half the number's size."""
    from app.render.elements import STACK_GAP_EM
    a, b = v.bbox, lab.bbox
    s = min(v.size, lab.size) or 10.0
    reach = 0.5 * max(vsize, v.size, lab.size)
    if min(a[2], b[2]) - max(a[0], b[0]) >= 0.5 * min(a[2] - a[0], b[2] - b[0]):
        gap = b[1] - a[3] if (b[1] + b[3]) >= (a[1] + a[3]) else a[1] - b[3]
        if -reach <= gap <= STACK_GAP_EM * s:
            return "stack", max(gap, 0.0) / s
    if min(a[3], b[3]) - max(a[1], b[1]) >= 0.5 * min(a[3] - a[1], b[3] - b[1]):
        after = b[0] >= a[0]
        gap = b[0] - a[2] if after else a[0] - b[2]
        if -0.5 * s <= gap <= v.size:
            return ("after" if after else "before"), max(gap, 0.0) / s
    return None


_LAST_FIG = re.compile(r'^(.*(?:</data>|</span>|</time>)(?:\s*</(?:strong|em|span)>)*)(.*)$', re.S)
# emphasis around words (bold, italic, a colour of their own) is no other markup
_EMPH_TAGS = re.compile(r'</?(?:strong|em)>|<span class="pc" data-pc="#[0-9a-f]{6}">|</span>')


def _bare(h: str) -> str:
    """A text box's HTML without the <strong> round all of it (a box set wholly bold): its label
    and value are split as they read."""
    m = re.fullmatch(r"<strong>(.*)</strong>", h, re.S)
    return m.group(1) if m and "<strong>" not in m.group(1) else h


def _rebold(h: str, parts: tuple[str, str]) -> tuple[str, str]:
    """The parts split out of a box set wholly bold (`h`) stay bold, as the PDF sets them."""
    return tuple(f"<strong>{x}</strong>" if x and _bare(h) != h else x for x in parts)


def _own_words(v) -> tuple[str, str] | None:
    """A value set with its name in the same line of text ("150+ Hotels"): the number part and the
    words after it, when those read as a name (three letters or more) rather than a unit ("cr.")."""
    m = _LAST_FIG.match(_bare(v.html))
    if not m or "<" in _EMPH_TAGS.sub("", m.group(2)):
        return None
    rest = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
    if sum(ch.isalpha() for ch in rest) < 3:
        return None
    return _rebold(v.html, (m.group(1), m.group(2).strip()))


_FIRST_FIG = re.compile(r'(?:<(?:strong|em)>|<span class="pc" data-pc="#[0-9a-f]{6}">)*<(?:data|span data-fig|span class="dir"|time)')


def _named_in_line(e, figures: dict, size: float) -> tuple[str, str] | None:
    """A label and its value set in one piece of text: a highlight line ("Gross Revenue: +78%", the
    label then the number, elements.kpi_line), or a label line over a value line set larger than it
    ("Segment Revenue" / "4452 cr." in one text box). Returns (value HTML, label HTML)."""
    from app.render.elements import kpi_line
    if e.kind != "text" or not e.safe or e.meta.get("unseen"):
        return None
    h = _bare(e.html)
    m = _FIRST_FIG.search(h)
    if not m or m.start() == 0:
        return None
    label, value = h[:m.start()].strip(), h[m.start():]
    words = html.unescape(re.sub(r"<[^>]+>", "", label)).strip(" :–-")
    if _DIGIT_RE.search(words) or sum(ch.isalpha() for ch in words) < 3 or "<" in _EMPH_TAGS.sub("", label):
        return None
    tail = html.unescape(re.sub(r"<[^>]+>", " ", value))
    tail_ok = not any(sum(ch.isalpha() for ch in t) >= 2 for t in tail.split()[:1]) \
        and len([w for w in _plain_words(tail) if any(ch.isalpha() for ch in w)]) <= KEY_VALUE_WORDS \
        and any(_amount(figures.get(fid) or {}) for fid in _FIG_ID.findall(value))
    if not tail_ok:
        return None
    if (e.lines == 1 and kpi_line(e.text)) or (e.lines == 2 and size > e.size):
        return _rebold(e.html, (value, re.sub(r"\s*:\s*$", "", label)))
    return None


def _page_key_figures(els: list, figures: dict, body: float, stats: list[dict], n: int,
                      digit_spans: list[tuple] = ()) -> list[dict]:
    """One page's headline numbers: each value set KEY_FIGURE_SIZE times the body size or more
    with its label, and each KPI tile (stat block) whose value is set KEY_TILE_SIZE times it.

    A label goes to the value it is set closest to: the words over or under the value ("Openings"
    over "29"), else the words on its line. Words on the value's line just after it, when the value
    has a label over or under it as well, finish the value as printed ("29" "hotels in 24 months").
    A value with no label of its own takes the words in its own line after the number ("150+
    Hotels"); one with no words naming it at all is left out. A label and its value set in one
    piece of text (_named_in_line: "Gross Revenue: +78%") are one key figure as they stand."""
    from app.render.elements import reading_order
    pool = []
    for e in els:                       # the page's text, and the words set on its pictures
        if e.kind == "text":
            pool.append(e)
        else:
            pool += [x for x in (e.meta.get("labels") or []) if x.kind == "text"]
            if e.meta.get("title") is not None:
                pool.append(e.meta["title"])
            pool += [c for c in e.meta.get("caption") or []]
    pool = reading_order(pool)

    def size_of(e) -> float:
        """A value's type size: that of its number (a "150+" set large over a small "Hotels" in one
        block is set large), else the block's own."""
        return max((sz for bb, sz in digit_spans if e.bbox[0] - 1 <= (bb[0] + bb[2]) / 2 <= e.bbox[2] + 1
                    and e.bbox[1] - 1 <= (bb[1] + bb[3]) / 2 <= e.bbox[3] + 1), default=e.size)
    sizes = {i: size_of(e) for i, e in enumerate(pool)}
    values = [i for i, e in enumerate(pool) if _value_like(e, figures) and sizes[i] >= KEY_TILE_SIZE * body]
    # (a value is one number, and no step's or item's count: _one_figure, _counted)
    values = [i for i in values if _one_figure(pool[i], figures) and not _counted(i, values, pool, sizes, figures)]
    # (nor a figure set inside a running sentence: right under a line that carries a sentence on —
    # it starts in lower case and ends no sentence — the figure is that sentence's next word
    # ("…of land, equivalent to" / "3X ITC's Net Water Consumption"): the words beside it name only
    # the end of the sentence, never what the figure measures, so it is no headline of its own)
    values = [i for i in values if not _mid_sentence(pool[i], pool)]
    labels = [i for i, e in enumerate(pool) if _label_like(e, figures)]
    pairs = sorted((g, kind != "stack", vi, li, kind) for vi in values for li in labels
                   if pool[li].size <= sizes[vi] and (k := _label_gap(pool[vi], pool[li], sizes[vi])) is not None
                   for kind, g in [k])
    stacked: dict[int, object] = {}
    beside: dict[int, tuple[str, object]] = {}
    taken: set[int] = set()
    for _g, _b, vi, li, kind in pairs:
        if li in taken:
            continue
        if kind == "stack" and vi not in stacked:
            stacked[vi] = pool[li]
            taken.add(li)
        elif kind != "stack" and vi not in beside:
            beside[vi] = (kind, pool[li])
            taken.add(li)
    out = []
    shown: set[str] = set()
    for i, e in enumerate(pool):
        if i in values or sizes[i] < KEY_FIGURE_SIZE * body or (both := _named_in_line(e, figures, sizes[i])) is None:
            continue
        if not _names_value(_visible(both[1])) or not _one_figure(e, figures, both[0]):
            continue
        shown |= set(_FIG_ID.findall(e.html))
        out.append({"page": n, "ratio": round(sizes[i] / body, 3), "order": i, "value": both[0], "label": both[1],
                    "figs": sorted(set(_FIG_ID.findall(e.html)))})
    for vi in values:
        v = pool[vi]
        fids = set(_FIG_ID.findall(v.html))
        stat = next((s for s in stats if fids & {r["f"] for r in s.get("value") or [] if "f" in r}), None)
        # a free-standing number must be set large; a KPI tile the extractor found, visibly larger
        if sizes[vi] < KEY_FIGURE_SIZE * body and stat is None:
            continue
        value, side = v.html, beside.get(vi)
        # its label is the words set right over, under or beside it on its page, when they name it
        # (_names_value); a value whose nearest words don't name it is left out, never given a
        # name from further away
        if vi in stacked:
            if not _names_value(stacked[vi].text):
                continue
            label = _label_html(stacked[vi])
            if side and side[0] == "after":
                value = f"{v.html} {_label_html(side[1])}"
        elif side:
            if not _names_value(side[1].text):
                continue
            label = _label_html(side[1])
        elif (own := _own_words(v)) is not None and _names_value(_visible(own[1])):
            value, label = own
        else:
            continue
        shown |= fids
        out.append({"page": n, "ratio": round(sizes[vi] / body, 3), "order": vi, "value": value, "label": label,
                    "figs": sorted(fids)})
    # a stat block whose value wasn't read as a piece of text of its own (its label and value in
    # one block): its runs, rendered like the report's (runs())
    for s in stats:
        vf = {r["f"] for r in s.get("value") or [] if "f" in r}
        vh = " ".join(f'<span data-fig="{r["f"]}"></span>' for r in s.get("value") or [] if "f" in r)
        if not vf or vf & shown or not s.get("label") or not _one_figure(None, figures, vh) \
                or not _names_value(s.get("label_text") or "".join(r.get("t", "0") for r in s["label"])):
            continue
        size = max((sizes[i] for i, e in enumerate(pool) if set(_FIG_ID.findall(e.html)) & vf), default=0.0)
        if size >= KEY_TILE_SIZE * body:
            out.append({"page": n, "ratio": round(size / body, 3), "order": len(pool), "value_runs": s["value"],
                        "label_runs": s["label"], "figs": sorted(vf)})
    out.sort(key=lambda k: (-k["ratio"], k["order"]))
    return out[:KEY_FIGURES_PER_PAGE]


def key_figures(schema: dict, pdf, skip: set[int] = frozenset()) -> list[dict]:
    """The report's headline numbers, ranked by how large the PDF sets them against its body text,
    then in the PDF's order: at most KEY_FIGURES_PER_PAGE a page. Each is {page, ratio, value (HTML),
    label (HTML)} — or value_runs/label_runs for a KPI tile — with no link yet (render_report adds
    the page's web address). A report with no such numbers (a table, a text-only report) has none.
    `pdf` is the PDF's bytes, or the PDF already open (shared with _web_pages: its page furniture,
    elements._furniture, is then read once)."""
    import pymupdf

    from app.render import elements
    figures = schema["figures"]
    stats: dict[int, list[dict]] = {}
    for sec in schema["sections"]:
        for b in sec["blocks"]:
            if b["type"] == "stat" and (b.get("source") or {}).get("page"):
                stats.setdefault(b["source"]["page"], []).append(b)
    own = not isinstance(pdf, pymupdf.Document)
    doc = pymupdf.open(stream=pdf, filetype="pdf") if own else pdf
    try:
        body = _doc_body_size(doc)
        out: list[dict] = []
        for n in range(1, doc.page_count + 1):
            if n in skip:
                continue
            page = doc[n - 1]
            # only a page with a number set at a headline size (or a KPI tile) is read closely
            floor = (KEY_TILE_SIZE if n in stats else KEY_FIGURE_SIZE) * body
            digit_spans = [(s["bbox"], s["size"]) for blk in page.get_text("dict")["blocks"] for ln in blk.get("lines", ())
                           for s in ln["spans"] if _DIGIT_RE.search(s["text"])]
            if not any(sz >= floor for _bb, sz in digit_spans):
                continue
            els = elements.page_elements(page, schema, n, chart_boxes(schema, n))
            # (a line in the page's top margin band, FURNITURE_BAND, set on a band the page's full
            # width, BAND_MIN_WIDTH — the slide's title bar — names the page: a number in it is part
            # of that name, "e-Choupal 4.0", a version, never a headline figure)
            W, H = page.rect.width, page.rect.height
            els = [e for e in els if not (e.kind == "text" and e.bbox[3] <= elements.FURNITURE_BAND * H
                                          and (bx := e.meta.get("panel_box") or e.meta.get("bg_box"))
                                          and bx[2] - bx[0] >= elements.BAND_MIN_WIDTH * W)]
            out += _page_key_figures(els, figures, body, stats.get(n, []), n, digit_spans)
    finally:
        if own:
            doc.close()
    # the same number under the same words on two pages (a summary page, then its own page) once
    seen: set = set()
    ranked = []
    for k in sorted(out, key=lambda k: (-k["ratio"], k["page"], k["order"])):
        shown = (_visible(k.get("value") or ""), _visible(k.get("label") or ""))
        if not (set(k["figs"]) & seen) and shown not in seen:
            seen |= set(k["figs"]) | ({shown} if shown != ("", "") else set())
            ranked.append({**k, "value": _mark_with_number(k["value"])} if k.get("value") else k)
    return ranked


def _mark_with_number(h: str) -> str:
    """A direction mark stays on the line of the number it points at ("▲ 35.9%" never wraps after
    the ▲): the space after it doesn't break."""
    return re.sub(r'(<span class="dir"[^>]*>[^<]*</span>)\s+', "\\1&nbsp;", h)


_PAGE_HREF = re.compile(r'href="#p(\d+)"')


def page_links_elsewhere(page_html: str, shown_at: dict[int, str]) -> str:
    """A report split into chapter pages: a link to a PDF page ("#p27", from the PDF's own links laid
    over a page or a cut-out) whose page is on another chapter page goes to that chapter page, at
    the page's anchor; one whose page is on this page stays as it is."""
    here = set(re.findall(r'id="p(\d+)"', page_html))
    return _PAGE_HREF.sub(lambda m: m.group(0) if m.group(1) in here or int(m.group(1)) not in shown_at
                          else f'href="{shown_at[int(m.group(1))]}"', page_html)


def linked_key_figures(ranked: list[dict], shown_at: dict[int, str], sections: list[dict]) -> list[dict]:
    """The strip's items: the ranked key figures whose page the web edition shows (a link to where
    it does), up to KEY_FIGURES_MAX, each with the title of the section that page opens or belongs
    to (the PDF's own heading, so two "Segment Revenue" tiles say whose revenue they are)."""
    title: dict[int, list] = {}
    for x in sections:
        n = (x.get("source") or {}).get("page")
        # the heading set on the figure's own page, when it is a name: never one carried over from
        # an earlier page, nor a line holding another figure ("41.2% Pioneer in…" read as a title)
        if n and x.get("heading") and n not in title and _names_value(x.get("heading_text") or _visible(
                "".join(r.get("t", "0") for r in x["heading"]))):
            title[n] = x["heading"]
    out = []
    for k in ranked:
        n = k["page"]
        if n not in shown_at:
            continue
        head = title.get(n)
        out.append({**k, "href": shown_at[n], "page_runs": head})
        if len(out) >= KEY_FIGURES_MAX:
            break
    return out


def _visible(h: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", h)).split())


REFLOW_MIN_WORDS = 40    # below this a page is mostly pictures: it is shown as designed, not as text

WEB_CSS = """
/* ---- web edition: the report as a web page ---- */
.layout-document:has(.web){background:var(--c-background)}
/* A bold, on-brand hero: a deep gradient built from the brand's own two colours (mixed toward
   near-black so white text is always legible, whatever the palette), with a primary-coloured
   glow and a dimensional cover. Theme-driven, with no hard-coded brand colour. */
.web-hero{position:relative;isolation:isolate;overflow:hidden;color:#fff;border-bottom:0;
  background:
    radial-gradient(1100px 520px at 88% -25%, color-mix(in srgb,var(--c-hero-glow) 60%, transparent), transparent 62%),
    linear-gradient(145deg, var(--c-hero-a) 0%, var(--c-hero-b) 100%)}
.web-hero::before{content:"";position:absolute;inset:0;z-index:-1;pointer-events:none;
  background:radial-gradient(70% 130% at 18% 115%, color-mix(in srgb,var(--c-hero-glow) 28%, transparent), transparent 70%)}
.web-hero-in{position:relative;max-width:1120px;margin:0 auto;padding:clamp(52px,8vw,116px) 24px clamp(44px,6vw,88px);display:grid;gap:clamp(28px,5vw,72px);align-items:center}
.web-hero-in.has-cover{grid-template-columns:minmax(0,1.15fr) minmax(0,.85fr)}
.web-eyebrow{margin:0 0 20px;display:inline-flex;align-items:center;gap:12px;color:rgba(255,255,255,.9);font-weight:700;letter-spacing:.16em;text-transform:uppercase;font-size:.8em}
.web-eyebrow::before{content:"";width:30px;height:2px;border-radius:2px;background:var(--c-hero-rule)}
.web-hero h1{margin:0;color:#fff;font-size:clamp(2.5em,5.8vw,4.3em);line-height:1.02;letter-spacing:-.022em;text-wrap:balance}
.web-cover-line{margin:18px 0 0;color:rgba(255,255,255,.86);font-size:1.05em;line-height:1.5}
.web-hero h1.web-hero-title{font-size:clamp(1.9em,3.8vw,3em);line-height:1.22;letter-spacing:-.015em}
.web-hero-kind{margin:.7em 0 0;font-weight:500;color:rgba(255,255,255,.74);font-size:1.15em;line-height:1.3}
.web-hero h1>span:not([data-meta]){display:block;margin-top:.4em;font-weight:500;color:rgba(255,255,255,.74);font-size:.4em;letter-spacing:.005em;line-height:1.3}
.web-actions{display:flex;gap:12px;flex-wrap:wrap;margin:clamp(28px,4vw,40px) 0 0}
.web-hero .btn{background:rgba(255,255,255,.1);color:#fff;border-color:rgba(255,255,255,.28);-webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px)}
.web-hero .btn:hover{background:rgba(255,255,255,.18);border-color:rgba(255,255,255,.5)}
.web-hero .btn-primary{background:var(--c-hero-btn);color:var(--c-secondary-ink);border-color:var(--c-hero-btn);box-shadow:0 12px 32px -12px rgba(0,0,0,.55)}
.web-hero .btn-primary:hover{background:var(--c-hero-btn);filter:brightness(.95)}
.web-hero .btn .arr{display:inline-block;transition:transform .15s}
.web-hero .btn-primary:hover .arr{transform:translateY(2px)}
.web-cover{margin:0;justify-self:end;width:100%;max-width:400px;border-radius:14px;overflow:hidden;background:#fff;
  box-shadow:0 0 0 1px rgba(255,255,255,.14),0 44px 84px -26px rgba(0,0,0,.62),0 16px 32px -18px rgba(0,0,0,.5);
  transform:perspective(1200px) rotateY(-7deg) rotate(.8deg);transition:transform .3s ease}
.web-cover:hover{transform:perspective(1200px) rotateY(-3deg) rotate(.4deg) translateY(-3px)}
/* ---- key figures: the report's headline numbers, under the cover band, as cards that wrap ---- */
.web-keyfigs{background:var(--c-background);border-bottom:1px solid var(--c-border)}
.web-keyfigs-in{max-width:1120px;margin:0 auto;padding:clamp(24px,4vw,40px) 24px}
.web-keyfigs h2{margin:0 0 16px;font-size:.82em;font-weight:800;letter-spacing:.14em;text-transform:uppercase;color:var(--c-link)}
.web-keyfigs ul{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,150px),1fr));gap:clamp(10px,1.6vw,14px)}
.web-keyfigs li{min-width:0}
.web-keyfigs a{display:flex;flex-direction:column;gap:8px;height:100%;box-sizing:border-box;padding:clamp(12px,1.6vw,16px) clamp(14px,1.8vw,18px);border:1px solid var(--c-border);border-radius:var(--radius);background:var(--c-surface);color:var(--c-text);text-decoration:none;box-shadow:inset 0 3px 0 var(--c-primary),var(--shadow-1);transition:transform .15s,box-shadow .15s}
.web-keyfigs a:hover{transform:translateY(-1px);box-shadow:inset 0 3px 0 var(--c-primary),var(--shadow-2)}
.web-keyfigs a:focus-visible{outline:2px solid var(--c-focus);outline-offset:2px}
.kf-value{font-family:var(--font-heading);font-size:clamp(1.25em,2.4vw,1.8em);line-height:1.15;color:var(--c-link);font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.kf-label{font-size:.95em;line-height:1.4;color:var(--c-text);overflow-wrap:anywhere}
.kf-page{order:-1;font-size:.74em;line-height:1.3;color:var(--c-muted);font-weight:700;letter-spacing:.06em;text-transform:uppercase;overflow-wrap:anywhere}
/* ---- long report split into one page per section: sidebar + section pages ---- */
.web-shell{max-width:1320px;margin:0 auto;padding:clamp(20px,3vw,36px) 24px 0;display:grid;grid-template-columns:248px minmax(0,1fr);gap:clamp(28px,4vw,56px);align-items:start}
.web-rail{position:sticky;top:84px;align-self:start;max-height:calc(100vh - 104px);overflow:auto;font-size:.92em}
.web-rail-top{display:block;font-weight:750;color:var(--c-text);text-decoration:none;padding:6px 12px;margin-bottom:6px;border-radius:8px}
.web-rail-top.is-current,.web-rail-top:hover{background:var(--c-primary-soft);color:var(--c-link)}
.web-rail ol{list-style:none;margin:0;padding:0;border-left:2px solid var(--c-border)}
.web-rail li a{display:block;padding:7px 12px;margin-left:-2px;border-left:2px solid transparent;color:var(--c-muted);text-decoration:none;line-height:1.4}
.web-rail li a:hover{color:var(--c-link);border-left-color:var(--c-primary-line)}
.web-rail li a.is-current{color:var(--c-link);border-left-color:var(--c-primary);background:color-mix(in srgb,var(--c-primary) 6%,transparent);font-weight:650}
.web-main{min-width:0}
/* A chapter page reads as a clean article: the reconstructed "designed" look is toned right down
   (no full-width colour-block panels or oversized headings), while the theme's colours stay as
   accents (headings, links, table headers, label bars). */
.web-main .ai-page{--ww:100%;width:100%;margin:0;padding:0}
.web-main .ai-panel{background:transparent;box-shadow:none;border-radius:0;padding:0;margin:18px 0}
.web-main .ai-h-a{font-size:1.45em;margin:1em 0 .4em}
.web-main .ai-h-b{font-size:1.2em}.web-main .ai-h-c{font-size:1.05em}
.web-main .ai-cards{gap:14px}
.web-main .ai-card{box-shadow:none;background:var(--c-surface)}
.web-main .ai-stat{background:var(--c-surface);border-left-color:var(--c-primary)}
.web-main .doc-sec{padding:14px 0}.web-main .doc-sec:first-of-type{padding-top:0}
.web-main .doc-q,.web-main .doc-h{font-size:1.2em;letter-spacing:-.01em}
.web-breadcrumb{margin:0 0 10px;font-size:.9em;color:var(--c-muted)}
.web-breadcrumb a{color:var(--c-muted);text-decoration:none}.web-breadcrumb a:hover{color:var(--c-link)}
.web-sec-title{font-size:clamp(1.7em,3.2vw,2.5em);line-height:1.08;letter-spacing:-.02em;margin:0 0 .7em;text-wrap:balance}
.web-prevnext{display:flex;gap:16px;justify-content:space-between;margin:40px 0 8px;padding-top:24px;border-top:1px solid var(--c-border)}
.web-prevnext a{display:flex;flex-direction:column;gap:3px;max-width:48%;padding:12px 16px;border:1px solid var(--c-border);border-radius:var(--radius);text-decoration:none;color:var(--c-text);box-shadow:var(--shadow-1);transition:border-color .15s,transform .15s}
.web-prevnext a:hover{border-color:var(--c-primary-line);transform:translateY(-1px)}
.web-prevnext .pn-next{margin-left:auto;text-align:right}
.web-prevnext .pn-k{font-size:.78em;color:var(--c-muted);font-weight:600}
.web-prevnext .pn-t{font-weight:650}
.web-contents{max-width:900px;margin:8px auto 0;padding:0 clamp(0px,2vw,24px)}
.web-contents-h{font-size:1.5em;margin:0 0 18px;letter-spacing:-.01em}
.web-contents-list{list-style:none;margin:0;padding:0;display:grid;gap:10px;counter-reset:wc}
.web-contents-list li{counter-increment:wc}
.web-contents-list a{display:flex;align-items:center;gap:16px;padding:16px 20px;border:1px solid var(--c-border);border-radius:var(--radius);text-decoration:none;color:var(--c-text);background:var(--c-background);box-shadow:var(--shadow-1);transition:border-color .15s,transform .15s,box-shadow .15s}
.web-contents-list a:hover{border-color:var(--c-primary-line);transform:translateY(-1px);box-shadow:var(--shadow-2)}
.web-contents-list .wc-n{font-family:var(--font-heading);font-weight:800;color:var(--c-link);font-variant-numeric:tabular-nums;font-size:1.05em;min-width:1.8em}
.web-contents-list .wc-n::before{content:counter(wc,decimal-leading-zero)}
.web-contents-list .wc-t{font-weight:650;font-size:1.08em}
.web-contents-list .wc-arr{margin-left:auto;color:var(--c-muted);transition:transform .15s}
.web-contents-list a:hover .wc-arr{transform:translateX(3px);color:var(--c-link)}
.sections-menu{display:none;margin:0 0 20px;border:1px solid var(--c-border);border-radius:12px;background:var(--c-surface)}
.sections-menu>summary{cursor:pointer;padding:12px 16px;font-weight:650;list-style:none}
.sections-menu>summary::-webkit-details-marker{display:none}
.sections-menu>summary::after{content:"▾";float:right;color:var(--c-muted)}
.sections-menu ol{list-style:none;margin:0;padding:0 8px 10px}
.sections-menu li a{display:block;padding:8px 10px;color:var(--c-text);text-decoration:none;border-radius:8px}
.sections-menu li a[aria-current]{color:var(--c-link);font-weight:650;background:var(--c-primary-soft)}
@media (max-width:1120px){.web-shell{grid-template-columns:minmax(0,1fr);max-width:900px}.web-rail{display:none}.sections-menu{display:block}}
@media (max-width:560px){.web-prevnext{flex-direction:column}.web-prevnext a{max-width:100%}}
/* A single-page report's column is as wide as its widest visual (1040px), so a slide, a rebuilt page
   or a page shown as designed fits inside it at a readable size; its text keeps the 780px measure. */
.web-body{max-width:1088px;margin:0 auto;padding:clamp(8px,2vw,24px) 24px 0}
.web-body>:not(.ai-page):not(.web-page):not(.doc-note){max-width:780px;margin-left:auto;margin-right:auto}
/* A table is as wide as its columns need, up to the visual width (1040px), like a picture: a
   statement from a portrait page with seven columns of figures is not squeezed into the text
   measure. Its section runs that wide; the section's text keeps the 780px measure, and the table
   is centred on it. Wider still, the table scrolls in its own box (its row names stay in view). */
/* (A block holding the table, a run of the section's text wrapped round it, runs wide too; its own
   text keeps the measure.) */
.web .web-body>.doc-sec:has(.table-wrap):not(.ai-page){max-width:1040px}
.web .web-body>.doc-sec:has(.table-wrap)>:not(.doc-body),
.web .web-body>.doc-sec:has(.table-wrap)>.doc-body>:not(.table-wrap):not(.web-vis):not(.web-page):not(:has(.table-wrap)),
.web .web-body>.doc-sec:has(.table-wrap)>.doc-body>:has(>.table-wrap)>:not(.table-wrap):not(.web-vis):not(.web-page):not(:has(.table-wrap)){max-width:780px;margin-left:auto;margin-right:auto}
.web .web-body>.doc-sec .table-wrap{width:fit-content;min-width:min(100%,780px);max-width:100%;margin-left:auto;margin-right:auto}
.web-body .web-vis:not(.kpi-photo){--ww:min(var(--vw),1040px,calc(100vw - 48px - 2 * var(--qm, 0px)))}
.web .doc-sec{padding:clamp(34px,4.5vw,52px) 0}
.web .doc-sec:first-of-type{border-top:0}
.web .doc-q{font-size:clamp(1.3em,2.3vw,1.65em);line-height:1.28;letter-spacing:-.02em}
.web .doc-body{font-size:1.09em;line-height:1.78}
.web .doc-body p:not(.li){text-align:left;hyphens:manual}
.pa{display:block;height:0;scroll-margin-top:92px}tr[id^="p"]{scroll-margin-top:92px}
.web .doc-sec{scroll-margin-top:80px}
/* Visuals may run wider than the text column, up to their own size. */
/* A visual is shown at its own size, never wider than the content column (it would run over the
   contents rail). (--qm, the question-number margin, is only set inside a FAQ document.) */
.web-vis{--ww:min(var(--vw),100%)}
.web-page{--ww:min(1040px,calc(100vw - 48px - 2 * var(--qm, 0px)))}
.web-vis,.web-page{width:var(--ww);margin:30px 0 34px calc((100% - var(--ww)) / 2)}
/* A cut-out as wide as the column, its words laid over it (--mw, ai_layout.overlay_min_width: the
   width at which its smallest word is 9px, never more than its natural width), is never drawn
   narrower than that: where the column is narrower, the picture keeps its --mw and scrolls sideways
   inside its own frame, as a wide table does. The page itself never scrolls sideways, and the
   words are never shown a second time. (Phones keep the picture at the column's width.) */
@media (min-width:641px){.web-vis[style*="--mw"]{overflow-x:auto}.web-vis[style*="--mw"]>.rf-vis{min-width:var(--mw)}}
.rf-vis{position:relative;overflow:hidden;container-type:inline-size;border-radius:12px;background:#fff;box-shadow:0 0 0 1px var(--c-border),var(--shadow-1)}
.rf-vis img{position:absolute;max-width:none;height:auto}
.rf-vis.cell-pic{display:block;width:min(100%,var(--vw));box-shadow:none;border-radius:0}
.rf-vis-t{position:absolute;inset:0}
.rf-vis-t h4,.rf-vis-t ul,.rf-vis-t li{all:unset}
.rf-vis .w,.part .w{position:absolute;left:calc(var(--x)*1%);top:calc(var(--y)*1%);font-size:calc(var(--s)*1cqw);line-height:1;white-space:pre;
  word-spacing:calc(var(--ws,0)*1em);transform-origin:0 0;transform:scaleX(var(--k,1));color:#000;font-kerning:normal}
.part{position:relative;width:100%;aspect-ratio:var(--pw)/var(--ph);container-type:inline-size;overflow:hidden;background:#fff}
.web-page .part{border-radius:12px;box-shadow:0 0 0 1px var(--c-border),var(--shadow-2)}
.part-bg{position:absolute;inset:0;width:100%;height:100%;display:block;user-select:none}
.part-t{position:absolute;inset:0}
.part .pl,.rf-vis .pl{position:absolute;left:calc(var(--x)*1%);top:calc(var(--y)*1%);width:calc(var(--lw)*1%);height:calc(var(--lh)*1%);border-radius:2px}
.part .pl:hover,.part .pl:focus-visible,.rf-vis .pl:hover,.rf-vis .pl:focus-visible{background:color-mix(in srgb,var(--c-primary) 12%,transparent)}
.web .doc-note{margin:40px auto 0;padding-top:28px;border-top:1px solid var(--c-border)}
/* Design-led pages rebuilt as web sections: the PDF's structure (label bars, columns, cards)
   drawn in the selected design's colours and typefaces. It, and a page shown as designed, fill
   the content column and are never wider: past it they would run over the contents rail, out of
   a single page's text column or off a phone screen (this overrides .web-page's width above). */
.ai-page,.web-page{--ww:100%}.ai-page{width:var(--ww);margin-left:calc((100% - var(--ww)) / 2);padding:clamp(12px,2vw,20px) 0}
.ai-page>:first-child{margin-top:clamp(20px,3vw,36px)}
/* a card/section carried over from the PDF: the run of blocks that sat on one fill is grouped
   on the theme's surface colour, so the page keeps the report's blocking instead of going flat */
.ai-panel{background:var(--c-surface);border:1px solid var(--c-border);border-radius:var(--radius);padding:clamp(18px,3vw,32px);
  margin:24px 0;box-shadow:var(--shadow-1)}
.ai-panel>:first-child{margin-top:0}.ai-panel>:last-child{margin-bottom:0}
.ai-h{font-family:var(--font-heading);color:var(--c-text);text-wrap:balance;line-height:1.2;letter-spacing:-.01em}
.ai-h-a{font-size:clamp(1.6em,3vw,2.2em);margin:.2em 0 .5em}
.ai-h-b{font-size:1.4em;margin:1.2em 0 .5em}
.ai-h-c{font-size:1.1em;margin:1.1em 0 .45em}
.ai-lbl{display:block;width:fit-content;max-width:100%;background:var(--c-primary);color:var(--c-on-primary);padding:.32em 1.6em .32em .7em;
  border-radius:0 999px 999px 0;line-height:1.25;letter-spacing:0}
h2.ai-lbl,h3.ai-lbl{width:100%;padding:.4em .8em;border-radius:0 18px 0 0}
/* a passage set on a coloured panel (more words than a label, elements.TITLE_MAX_WORDS) is a box of
   text on the panel's colour, never a pill whose round end runs over its lines */
.ai-lbl.ai-lbl-box{width:auto;padding:.7em .9em;border-radius:10px;line-height:1.5}
.ai-p{font-size:1em;line-height:1.7;margin:0 0 1em}
.ai-list{margin:0 0 1.2em;padding-left:1.15em;line-height:1.6}
.ai-list li{margin:.28em 0;padding-left:.2em}
.ai-list li::marker{color:var(--c-link);content:"● ";font-size:.8em}
/* two columns of points, but never under 14em each (one column in a narrow box) */
.ai-list[data-cols]{columns:14em 2;column-gap:40px}.ai-list[data-cols] li{break-inside:avoid}
/* Parallel blocks tile into a grid of equal columns (one column by default, see below). */
.ai-cards{display:grid;grid-template-columns:minmax(0,1fr);gap:18px;margin:18px 0 28px;align-items:start}
/* A row of N equal cards stays one row while each card is at least 180px wide in the box the cards
   sit in (180px x N + the gaps); narrower, it wraps evenly (4 -> 2 + 2, 6 -> 3 + 3, 3 -> one column),
   never N-1 + 1. Cards keep their own height: a short card isn't stretched to a tall empty box.
   (:where keeps every rule at one specificity, so the widest box that applies wins by order.) */
.ai-page,.ai-panel,.ai-card,.ai-media-body{container-type:inline-size}
@container (min-width:378px){.ai-cards:where(:has(>:nth-child(2)):not(:has(>:nth-child(3):last-child)):not(:has(.ai-chart))){grid-template-columns:repeat(2,minmax(0,1fr))}}
@container (min-width:576px){.ai-cards:where(:has(>:nth-child(3):last-child),:has(>:nth-child(5))):where(:not(:has(.ai-chart))){grid-template-columns:repeat(3,minmax(0,1fr))}}
@container (min-width:774px){.ai-cards:where(:has(>:nth-child(4):last-child):not(:has(.ai-chart))){grid-template-columns:repeat(4,minmax(0,1fr))}}
/* boxes keyed to a drawing's parts: as many columns as the drawing has parts a row, each box at its part's place */
.ai-card{padding:18px;border:1px solid var(--c-border);border-radius:var(--radius);background:var(--c-background);
  box-shadow:var(--shadow-1)}
.ai-card>:last-child{margin-bottom:0}
.ai-card>.ai-pic{margin:0 0 10px}
.ai-card-t{margin:0 0 .6em;font-size:1.02em;color:var(--c-text)}
/* a value set over its label (elements._value_over_label): stacked as printed, the value larger */
.ai-page .tv{display:block;line-height:1.15}.ai-page .tl{display:block;margin-top:.2em}.ai-card-t.ai-lbl{color:var(--c-on-primary)}
.ai-card .ai-p,.ai-card li{font-size:.95em;line-height:1.55}.ai-card .ai-p{margin:0 0 .7em}
.ai-card .ai-h{font-size:1em;margin:.8em 0 .4em}
.ai-stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(200px,100%),1fr));gap:12px;margin:14px 0 26px}
.ai-stat{background:var(--c-primary-soft);border:1px solid var(--c-primary-line);border-left:4px solid var(--c-primary);
  border-radius:12px;padding:14px 16px;line-height:1.5;font-weight:550}
/* the figure inside a KPI tile is the headline: make it stand out */
.ai-stat data,.ai-stat time{font-family:var(--font-heading);font-size:1.25em;color:var(--c-link);
  font-variant-numeric:tabular-nums}
/* up to --cols tiles a row, but a tile never narrower than 9em (a caption stays readable): in a
   narrow box (a card, beside a picture) the row wraps instead of shrinking its tiles */
.ai-gallery{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,max(9em,(100% - (var(--cols,3) - 1) * 18px) / var(--cols,3))),1fr));
  gap:18px;margin:18px 0 28px}
.ai-tile{margin:0;display:flex;flex-direction:column;gap:8px}
/* a picture is never shown larger than printed (--vw): a logo stays logo-sized, a photo
   isn't blown up past the page artwork's own resolution */
.ai-tile .ai-pic,.ai-card .ai-pic{width:min(100%,var(--vw))}
.ai-tile figcaption,.ai-figure figcaption{font-size:.92em;line-height:1.5;color:var(--c-muted)}
.ai-figure{margin:20px 0 26px}
.ai-chips{list-style:none;display:flex;flex-wrap:wrap;gap:10px;padding:0;margin:14px 0 24px}
.ai-chips li{padding:8px 16px;border-radius:999px;background:var(--c-primary-soft);color:var(--c-link);
  font-size:.95em;border:1px solid var(--c-primary-line)}
.ai-chips li.ai-lbl{background:var(--c-primary);color:var(--c-on-primary);border:0}
.ai-bar{gap:0;background:var(--c-primary);border-radius:0 22px 0 0;padding:6px 10px;justify-content:space-around}
.ai-bar li{background:none;border:0;color:var(--c-on-primary);padding:6px 14px;border-radius:0}
.ai-bar li+li{border-left:1px solid rgba(255,255,255,.55)}
.ai-media{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:clamp(20px,3vw,36px);align-items:center;margin:22px 0 30px}
.ai-media-right{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}
.ai-media-left .ai-media-pic{order:0}.ai-media-right .ai-media-pic{order:2}
.ai-media-pic{margin:0}.ai-media-pic .ai-pic{width:var(--vw);max-width:100%}
.ai-media-body>:first-child{margin-top:0}
.ai-pic{position:relative;overflow:hidden;width:min(100%,var(--vw));margin:0 auto}
.ai-pic img{display:block;width:100%;height:100%;object-fit:cover}
.ai-textcrop{display:inline-block;vertical-align:middle;margin:0}
/* words set on a picture, as text: a callout box, or a chart's labels and values under it */
.ai-callout{display:block;width:fit-content;max-width:100%;margin:14px auto 22px;padding:.7em 1.4em;border:1px solid var(--c-primary-line);
  border-radius:12px;background:var(--c-primary-soft);font-family:var(--font-heading);font-weight:750;font-size:1.15em;color:var(--c-text);text-align:center}
.ai-pic-text{margin:8px auto 18px;width:min(100%,var(--vw,100%));font-size:.9em;line-height:1.5;color:var(--c-muted)}
.ai-pic-words{margin:.3em 0}
.ai-chart-t{width:min(100%,var(--vw,100%));margin:0 auto .5em;font-weight:700;line-height:1.35;color:var(--c-text)}
/* nothing in a grid squeezes its neighbour or runs out of the column */
.ai-cards>*,.ai-gallery>*,.ai-media>*{min-width:0}.ai-page img{max-width:100%}
/* charts keep the PDF's columns (three small charts across stay three) and stay readable */
.ai-cards:has(.ai-chart),.ai-gallery:has(.ai-chart){grid-template-columns:repeat(auto-fit,minmax(min(280px,100%),1fr))}
/* A picture with words laid over it (.rf-vis-t) is never shown so narrow that its smallest word
   falls under 9px: its --mw (ai_layout.overlay_min_width; never more than its natural width, so it
   is never blown up) is its narrowest width. A row of cards or tiles holding one carries the widest
   --mw in it and takes that (plus a card's padding and border, 38px) as its narrowest column: the
   row wraps to fewer columns, all the same width, rather than shrink the picture; only a column
   narrower than that (a phone) caps it. A picture beside text that would be narrower than its --mw
   stacks over the text instead. (Phones keep their one-column rows.) */
@media (min-width:761px){
.ai-cards[style*="--mw"]{grid-template-columns:repeat(auto-fit,minmax(min(var(--mw) + 38px,100%),1fr))}
.ai-cards:has(.ai-chart)[style*="--mw"]{grid-template-columns:repeat(auto-fit,minmax(min(max(280px,var(--mw) + 38px),100%),1fr))}
.ai-media:where([style*="--mw"]){grid-template-columns:repeat(auto-fit,minmax(min(var(--mw),100%),1fr))}
}
.ai-gallery:not(.ai-pairs)[style*="--mw"]{grid-template-columns:repeat(auto-fill,minmax(min(100%,max(9em,(100% - (var(--cols,3) - 1) * 18px) / var(--cols,3),var(--mw))),1fr))}
.ai-gallery:not(.ai-pairs):has(.ai-chart)[style*="--mw"]{grid-template-columns:repeat(auto-fit,minmax(min(max(280px,var(--mw)),100%),1fr))}
@media (min-width:601px){.ai-gallery.ai-pairs[style*="--mw"]{grid-template-columns:repeat(auto-fill,minmax(min(100%,max((100% - (var(--cols) - 1) * 18px) / var(--cols),var(--mw))),1fr))}}
.ai-gallery.ai-pairs{grid-template-columns:repeat(var(--cols),minmax(0,1fr));align-items:center}
/* boxes keyed to a drawing's parts (web_layout.keyed_cards): as many columns as the drawing has
   parts a row, each box at its part's place; rows of a label (a picture) beside the box of text it
   names (web_layout.label_row_cards): one row each, the label first. (After the grid rules above, and as
   specific as the most specific of them, so they win over the rules for pictures with words.) */
@container (min-width:378px){.ai-page .ai-cards.ai-keyed{grid-template-columns:repeat(var(--cols),minmax(0,1fr))}}
.ai-page .ai-cards.ai-rows{grid-template-columns:minmax(0,1fr)}
.ai-rows>.ai-card{display:flex;gap:16px;align-items:center}
.ai-rows>.ai-card>.ai-pic,.ai-rows>.ai-card>.ai-figure{flex:0 0 auto;width:min(40%,var(--vw,160px));margin:0}
.ai-rows>.ai-card>.ai-row-body{flex:1 1 auto;min-width:0}.ai-row-body>:last-child{margin-bottom:0}
@media (max-width:600px){.ai-gallery.ai-pairs{grid-template-columns:1fr}}
.ai-chart-vals{display:flex;flex-wrap:wrap;gap:6px 18px;margin:.4em 0}.ai-chart-vals div{display:flex;gap:6px}
.ai-chart-vals dt{}.ai-chart-vals dd{margin:0;font-variant-numeric:tabular-nums;color:var(--c-text)}
.ai-stat-l{display:block;font-size:.9em;color:var(--c-muted)}
/* Tables of amounts get a bar chart above them, drawn from the table's own figures */
.tchart{margin:22px 0 10px;padding:18px 20px 14px;border:1px solid var(--c-border);border-radius:16px;background:var(--c-surface)}
.tchart-legend{display:flex;flex-wrap:wrap;gap:6px 18px;margin:0 0 14px;font-size:.86em;color:var(--c-muted)}
.tchart-legend span{display:inline-flex;align-items:center;gap:7px}
.tchart-legend i{width:12px;height:12px;border-radius:3px;background:var(--c-primary)}
.tchart-legend .s1 i,.tchart .tc-b.s1{background:color-mix(in srgb,var(--c-primary) 35%,var(--c-background))}
.tc-row{display:grid;grid-template-columns:minmax(0,34%) minmax(0,1fr);gap:4px 14px;align-items:center;padding:6px 0;
  border-top:1px solid color-mix(in srgb,var(--c-border) 60%,transparent)}
.tc-row:first-of-type{border-top:0}
.tc-l{font-size:.9em;line-height:1.35}
.tc-bars{display:grid;gap:4px}
.tc-bar{display:flex;align-items:center;gap:8px;font-size:.84em;font-variant-numeric:tabular-nums}
.tc-b{display:block;height:12px;min-width:2px;width:var(--w);border-radius:0 6px 6px 0;background:var(--c-primary)}
.tc-b.neg{background:repeating-linear-gradient(135deg,var(--c-secondary) 0 4px,color-mix(in srgb,var(--c-secondary) 60%,#fff) 4px 8px)}
.tchart-note{margin:10px 0 0;font-size:.8em;color:var(--c-muted)}
@media (max-width:560px){.tc-row{grid-template-columns:1fr}}
@media (max-width:640px){.ai-page{--ww:100%}}
@media (max-width:760px){.ai-list[data-cols]{columns:1}.ai-cards,.ai-media{grid-template-columns:1fr}.ai-media-right .ai-media-pic{order:-1}.ai-gallery{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:480px){.ai-gallery{grid-template-columns:1fr}}
/* a picture-beside-text row inside a card or beside another picture is in a box half the page wide
   or less: its picture and text stack, so the text keeps a readable width */
.ai-card .ai-media,.ai-media-body .ai-media{grid-template-columns:minmax(0,1fr)}.ai-card .ai-media-pic,.ai-media-body .ai-media-pic{order:-1}
.to-top{position:fixed;right:20px;bottom:20px;width:44px;height:44px;border-radius:50%;display:grid;place-items:center;background:var(--c-primary);color:var(--c-on-primary);text-decoration:none;font-weight:700;box-shadow:0 8px 20px -8px rgba(0,0,0,.45)}
/* the back-to-top button (44px, 20px from the edge) stays out of the content column: from tablet
   width up, the column's right gutter is at least 76px (wider screens already have it) */
/* narrower than that there is no gutter for it: it is the last thing on the page, never floating
   over the text, a table's figures or a picture */
@media (max-width:640px){.to-top{position:static;margin:28px auto 0}}
@media (min-width:641px){.web-shell{padding-right:max(24px,calc(76px - max(0px,(100% - 1320px) / 2)))}
  .web-body{padding-right:max(24px,calc(76px - max(0px,(100% - 1088px) / 2)))}}
@media (min-width:641px) and (max-width:1120px){.web-shell{padding-right:max(24px,calc(76px - max(0px,(100% - 900px) / 2)))}}
@media (max-width:860px){
  .web-hero-in.has-cover{grid-template-columns:1fr}
  .web-cover{justify-self:start;max-width:280px;transform:none}
  .web-cover:hover{transform:none}
}
@media (max-width:640px){
  .web-hero-in,    .web-vis{--ww:min(var(--vw),100%)}
  .web-page{--ww:100%}
  .web .doc-body{font-size:1.04em}
}
/* ---- landing page ("overview"): an extractive summary of a long report ---- */
.landing-lede{margin:.9em 0 0;max-width:40em}
.landing-sec{padding:clamp(28px,4vw,44px) 0;border-top:1px solid var(--c-border)}
.landing-sec:first-of-type{border-top:0}
.landing-h{font-size:clamp(1.3em,2.3vw,1.7em);margin:0 0 .7em}
.landing .ai-stats{margin:0}
.landing .ai-stat{display:flex;flex-direction:column;gap:4px;border:1px solid var(--c-border);border-top:4px solid var(--c-primary);box-shadow:var(--shadow-1)}
.landing-toc{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:8px 24px;counter-reset:toc}
.landing-toc li{counter-increment:toc;border-bottom:1px solid color-mix(in srgb,var(--c-border) 70%,transparent)}
.landing-toc a{display:flex;gap:.6em;align-items:baseline;padding:10px 4px;text-decoration:none;color:var(--c-text);line-height:1.35}
.landing-toc a::before{content:counter(toc,decimal-leading-zero);color:var(--c-link);font-weight:800;font-variant-numeric:tabular-nums;flex:none}
.landing-toc a:hover{color:var(--c-link)}
.landing-toc .tq{font-weight:800;color:var(--c-text)}
.landing-cta{margin:clamp(28px,4vw,44px) 0 0}
@media print{"""


_ASSETS = Path(__file__).parent / "assets"
_MARK = {"light": (_ASSETS / "publishpdf-mark-color.svg").read_text(),
         "dark": (_ASSETS / "publishpdf-mark-on-dark.svg").read_text()}


def powered_by_html(theme: dict) -> Markup:
    """Opt-in footer credit (theme.footer.show_powered_by). The mark variant follows the
    footer surface so the logo stays inside the brand's light/dark rules."""
    if not theme.get("footer", {}).get("show_powered_by"):
        return Markup("")
    dark = theming.luminance(theme["colors"]["surface"]) < 0.25
    mark = _MARK["dark" if dark else "light"].replace('width="32" height="32"', 'width="18" height="18" aria-hidden="true"')
    return Markup(f'<p class="powered-by"><a href="https://publishpdf.ai" rel="noopener">{mark}'
                  f'<span>Powered by PublishPDF</span></a></p>')


def page_css(theme: dict) -> str:
    return theming.css_variables(theme) + BASE_CSS


_PC = re.compile(rb'data-pc="(#[0-9a-f]{6})"')
# where text sits on the primary colour (label bars, chips, buttons) or on the table header band
_ON_PRIMARY = ".ai-lbl,.ai-bar,.ai-chips li.ai-lbl,.btn-primary,.header-solid .site-header"


def emphasis_css(theme: dict, colours) -> str:
    """CSS for words the PDF sets in a colour of their own (<span class="pc" data-pc="#0000ff">):
    each colour as the theme's readable shade of it on the page and its cards, on primary bars
    and on the table header band (theme.emphasis_colors) — never the PDF's colour unchecked."""
    out = []
    for col, (page, bar, deep) in sorted(theming.emphasis_colors(theme, colours).items()):
        # (and a direction mark, ▲ ▼ ↑, in its printed colour too: a yellow arrow from a navy
        # title bar is never left yellow on a white chip, where nobody sees it)
        for sel in (f'.pc[data-pc="{col}"]', f'.dir[data-pc="{col}"]'):
            out.append(f"{sel}{{color:{page}}}:is({_ON_PRIMARY}) {sel}{{color:{bar}}}.doc thead th {sel}{{color:{deep}}}")
    return "".join(out)


def _with_emphasis_css(page: bytes, theme: dict) -> bytes:
    """A page with colour spans gets their readable shades, in a stylesheet of their own after the
    page's (so no block left open at the end of the page's stylesheet can swallow them)."""
    cols = sorted({m.decode() for m in _PC.findall(page)})
    if not cols:
        return page
    return page.replace(b"</style>", b"</style><style>" + emphasis_css(theme, cols).encode() + b"</style>", 1)


# ------------------------------------------------------------------ report bundle


_JUNK_HEADING = re.compile(r"hyper.?link|^\s*(to\s+)?contents\b|^\s*index\s*$|click\b|refer\s+to\b"
                           r"|relevant\s+pages|return\s+to", re.I)


def _norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def _is_junk_heading(t: str, page_title: bool = False) -> bool:
    """A heading that is really a caption, an instruction or page furniture, not a section title.
    A page's own title (its top line in its largest type, page_titles) may be long ("Standalone
    Statement of Profit and Loss for the year ended 31st March, 2026"): never junk for that."""
    t = (t or "").strip()
    words = t.split()
    if len(t) < 2 or not words:
        return True
    if _JUNK_HEADING.search(t):
        return True
    if len(words) > 10 and not page_title:               # a sentence / caption, not a title
        return True
    if t[0].islower():                                   # a wrapped continuation ("to Contents Page")
        return True
    if t.endswith(".") and len(words) > 4 and not page_title:   # a full sentence
        return True
    if layout.unfinished(t):                             # cut off mid-phrase
        return True
    if not any(sum(ch.isalpha() for ch in w) >= 2 for w in words):   # a number, not a title
        return True
    return False


def _clean_heading_chapters(heads: list[dict], page_count: int | None = None) -> list[tuple[str, str]]:
    """(section id, title) for the heading-sections that are real chapter titles: duplicates and
    running titles (same text on several pages) collapse to one that is then dropped as furniture,
    captions/instructions are dropped, and only distinct, title-like headings remain.

    A running title repeats at the same place on the page (a header): the same words opening a
    divider slide halfway down it and then the next slides' title bars ("FMCG Others" on three
    pages) are one chapter's title, listed once, not furniture. Places are compared to the
    nearest line height (the heading's own box height). And a running title is page furniture
    on much of the report (half its pages or more, as for a page's own title:
    page_titles.running_lines): a title a few pages share in the same place ("Portfolios
    Developed for the Future" over five pages) is one chapter's, listed once.

    A page that opens with a title already listed continues that chapter: a heading lower on it
    (a sub-heading, a chart's name) never starts a chapter of its own. A running title is page
    furniture: the page's next heading is its first ("Notes to the Standalone Financial
    Statements" over "5. Loans")."""
    pages_of: dict[str, dict] = {}
    for s in heads:
        src = s.get("source") or {}
        bb = src.get("bbox")
        place = round(bb[1] / max(1.0, bb[3] - bb[1])) if bb else None
        pages_of.setdefault(_norm_title(s.get("heading_text", "")), {}).setdefault(place, set()).add(src.get("page"))
    total = page_count or len({(s.get("source") or {}).get("page") for s in heads})
    running = {norm for norm, places in pages_of.items()
               if max(len(p) for p in places.values()) > 2 and 2 * max(len(p) for p in places.values()) >= total}
    seen: set[str] = set()
    continued: set = set()                    # pages that open with a title already listed
    opened: set = set()                       # pages whose first heading has been looked at
    out: list[tuple[str, str]] = []
    for s in heads:
        t = (s.get("heading_text") or "").strip()
        norm = _norm_title(t)
        page = (s.get("source") or {}).get("page")
        first_on_page = page not in opened
        opened.add(page)
        if page in continued:
            continue
        if norm in seen:                      # listed already: the page continues that chapter
            if first_on_page:
                continued.add(page)
            continue
        seen.add(norm)
        if norm in running:                   # page furniture: a heading under it may open a chapter
            opened.discard(page)
            continue
        if _is_junk_heading(t, bool(s.get("page_title"))):   # a caption, an instruction, page furniture
            continue
        out.append((s["id"], t))
    return out


def heading_sizes(pdf_bytes: bytes | None, secs: list[dict]) -> tuple[dict[str, float], int]:
    """({section id: the largest type size of the text in its heading's box}, the PDF's page
    count), read from the PDF's text layer; a heading with no text there (a scanned page) has
    no size. ({}, 0) when the PDF can't be read."""
    if not pdf_bytes:
        return {}, 0
    import pymupdf
    size: dict[str, float] = {}
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception:  # noqa: BLE001
        return {}, 0
    page_count = doc.page_count
    try:
        for x in secs:
            src = x.get("source") or {}
            if not src.get("page") or not src.get("bbox") or src["page"] > doc.page_count:
                continue
            spans = [sp for b in doc[src["page"] - 1].get_text("dict", clip=pymupdf.Rect(src["bbox"]))["blocks"]
                     for ln in b.get("lines", []) for sp in ln["spans"] if sp["text"].strip()]
            if spans:
                size[x["id"]] = max(sp["size"] for sp in spans)
    finally:
        doc.close()
    return size, page_count


def _largest_headings(starts: list[tuple[str, str]], pdf_bytes: bytes | None,
                      by_id: dict[str, dict]) -> list[tuple[str, str]]:
    """Chapter titles are set larger than the sub-headings inside a chapter: keep the headings
    within a point of the largest size, when that still leaves at least two chapters."""
    if not pdf_bytes or len(starts) < 3:
        return starts
    size, page_count = heading_sizes(pdf_bytes, [by_id[sid] for sid, _t in starts])
    if not page_count:
        return starts
    if len(size) < len(starts) / 2:
        return starts
    top = max(size.values())
    big = [it for it in starts if size.get(it[0], 0) >= top - 1.0]
    if len(big) < 2:
        return starts
    # Chapters split the report into parts. When the largest headings would leave one part
    # holding more than half of it (two divider slides in a deck, two banner titles), they
    # aren't the report's chapters: keep every heading that opens a page.
    opens = sorted({(by_id[sid].get("source") or {}).get("page") or 1 for sid, _t in big})
    bounds = [1] + opens[1:] + [page_count + 1]
    longest = max(b - a for a, b in zip(bounds, bounds[1:]))
    return big if longest <= page_count / 2 else starts


def _drop_empty_chapters(chapters: list[dict], sections_by_id: dict, pictures: dict, quiet: set,
                         in_graphic: set, graphic_start: set, crops: dict, doc_order: dict) -> list[dict]:
    """Chapters whose page would show nothing (a cover already shown elsewhere, a contents page
    the web edition leaves out) are dropped; their sections fold into the next chapter (or the
    previous one, for the last) so their page anchors still resolve."""
    def shows(sid: str, is_start: bool) -> bool:
        sec = sections_by_id.get(sid)
        if sec is None:
            return False
        if pictures.get(sid):
            return True
        if sid in quiet:
            return False
        if not is_start and sec.get("heading"):
            return True
        return any((b["id"] in graphic_start and crops.get(b["id"])) or b["id"] not in in_graphic
                   for b in doc_order.get(sid, sec.get("blocks") or []))

    kept, carry = [], []
    for c in chapters:
        if any(shows(sid, sid == c["start_id"]) for sid in c["section_ids"]):
            kept.append({**c, "section_ids": carry + c["section_ids"]})
            carry = []
        else:
            carry += c["section_ids"]
    if carry and kept:
        kept[-1]["section_ids"] += carry
    return kept


_PAGE_REF = re.compile(r"(?:\d+|[ivxlcdm]+)(?:\s*[-–]\s*(?:\d+|[ivxlcdm]+))?", re.I)


def _contents_entry(b: dict) -> bool:
    """On the PDF's contents page: a block that is part of its list of links (a table, or a line
    ending on a page number or range: "Chairman's Message 2", "Social Stewardship 136-237",
    "i-xxiv"). The rest (photos, a note) is the page's own content."""
    if b["type"] == "table" or b.get("from_table"):
        return True
    if b["type"] != "paragraph":
        return False
    words = "".join(r.get("t", "#") for r in b.get("runs") or []).split()
    last = words[-1].strip(".,;:()") if words else ""
    return bool(last) and (bool(_PAGE_REF.fullmatch(last)) or last == "#")


UNDER_EDGE = 2.0   # points: two blocks starting this close are set flush to one left edge


def _set_under(a: dict, b: dict) -> bool:
    """Block `b` is set right under block `a`, flush to its left edge: no more than half a's height
    below it (a contents group's title under its page range, "62-67" over "Creating Sustained
    Economic Value"). A label set beside its range, level with it (a tile's), is not."""
    ba, bb = (a.get("source") or {}).get("bbox"), (b.get("source") or {}).get("bbox")
    if not ba or not bb:
        return False
    h = ba[3] - ba[1]
    return abs(ba[0] - bb[0]) <= UNDER_EDGE and -0.25 * h <= bb[1] - ba[3] <= 0.5 * h


def repeated_heads(c: dict, by_id: dict) -> set[str]:
    """Sections on a chapter's web page whose heading only repeats the chapter's title or the
    heading before them ("Key Highlights" over three slides): the title is shown once; their own
    subheadings and content stay."""
    out, last = set(), _norm_title(c.get("title") or "")
    for sid in c["section_ids"]:
        t = _norm_title((by_id.get(sid) or {}).get("heading_text") or "")
        if not t:
            continue
        if sid != c["start_id"] and t == last:
            out.add(sid)
        last = t
    return out


def unrepeated_title(page_html: str, title: str) -> str:
    """A rebuilt page without its own title heading where the web page shows that title already
    (a slide carrying the previous slide's title over, on the same chapter page: `repeated_heads`):
    the page's first heading, when it says only that title; the panel it leaves empty goes too."""
    from app.extraction.page_titles import key as _key
    m = re.search(r"<(h[1-6])\b[^>]*>(.*?)</\1>", page_html, re.S)
    if not m or _key(html.unescape(re.sub(r"<[^>]+>", " ", m.group(2)))) != _key(title):
        return page_html
    out = page_html[:m.start()] + page_html[m.end():]
    return re.sub(r'<div class="ai-panel">\s*</div>', "", out, count=1)


def _plain_runs(runs: list[dict] | None, figures: dict) -> str:
    return " ".join("".join(figures[r["f"]]["raw"] if "f" in r and r["f"] in figures else r.get("t", "")
                            for r in (runs or [])).split())


def _table_head(b: dict, figures: dict) -> tuple:
    """A table's column names as printed (its corner and header rows), to tell its continuation."""
    return (_plain_runs(b.get("corner"), figures),
            tuple(tuple((_plain_runs(c["runs"], figures), c.get("colspan", 1)) for c in hr) for hr in b.get("header_rows") or []))


def join_continued_tables(sections: list[dict], doc_order: dict, figures: dict, anchors: dict, *, quiet: set,
                          hidden: set, pictures: dict, chapter_of: dict | None = None, skip: frozenset = frozenset(),
                          silent=lambda b: False) -> dict:
    """A table carried over to the next PDF page is one table on the web page. When a section's
    shown blocks end with a table and the next section's (the next PDF page's) open with a table
    of the same columns under the same column names, with nothing between them but a repeat of
    the running title (the same heading, or none), the second table's rows join the first: its
    header is not shown again and its first row carries the page's anchor (#pN), so links and the
    page map still land on where that page starts. The joined block replaces the first table in
    `doc_order`; the next section keeps the rest of its page. Changes `doc_order` and `anchors` in
    place; returns {"rows": {page: id of the section whose table now opens it}, "moved": {id of a table whose rows moved},
    "emptied": {section left with nothing to show}}."""
    out = {"rows": {}, "moved": set(), "emptied": set()}
    prev = None                      # (section, its heading) whose shown blocks end where the next may join

    def shown(bl: list[dict]) -> list[dict]:         # (`silent`: a block that draws nothing here, a page's corner logo)
        return [b for b in bl if not silent(b)]
    for sec in sections:
        sid = sec["id"]
        blocks = doc_order.get(sid, sec.get("blocks") or [])
        if sid in quiet or sid in skip or not shown(blocks):
            if shown(blocks) or sid in quiet or sid in skip:
                prev = None
            continue
        first = shown(blocks)[0]
        if prev is not None and first.get("type") == "table" and first["id"] not in hidden \
                and not pictures.get(sid) and not sec.get("subheading") \
                and (not chapter_of or (chapter_of.get(sid) == chapter_of.get(prev[0]["id"]) and chapter_of.get(sid) is not None
                                        and not chapter_of.get(("start", sid)))) \
                and (_norm_title(sec.get("heading_text") or "") in ("", prev[1])):
            psec = prev[0]
            pblocks = doc_order.get(psec["id"], psec.get("blocks") or [])
            last = shown(pblocks)[-1]
            n = (first.get("source") or {}).get("page")
            if last.get("type") == "table" and last["id"] not in hidden and n \
                    and last.get("_last_page", (last.get("source") or {}).get("page")) == n - 1 \
                    and len(last.get("columns") or []) == len(first.get("columns") or []) \
                    and bool(last.get("text")) == bool(first.get("text")) and first.get("rows") \
                    and _table_head(last, figures) == _table_head(first, figures):
                rows = [dict(first["rows"][0], page_start=n)] + list(first["rows"][1:])
                joined = {**last, "rows": list(last["rows"]) + rows, "_last_page": n}
                doc_order[psec["id"]] = [joined if b is last else b for b in pblocks]
                doc_order[sid] = blocks = [b for b in blocks if b is not first]
                anchors[sid] = [x for x in anchors.get(sid, []) if x != n]
                out["rows"][n] = psec["id"]
                out["moved"].add(first["id"])
                if not shown(blocks):
                    out["emptied"].add(sid)
                    continue                 # the joined table may carry on to the page after
        prev = (sec, _norm_title(sec.get("heading_text") or ""))
    return out


def chapter_anchors(c: dict, by_id: dict, anchors: dict, pictures: dict, picture_anchors: set, hidden: set,
                    inline: dict | None = None) -> dict:
    """The #pN anchors on one chapter's web page: each section's own (the pages it opens), and
    for a PDF page whose content runs on from another web page (an answer carried over the page
    break, the rest of a slide), an anchor at the first of its content here. A page's anchor
    sits at the start of its content on every web page that shows it."""
    # (a page whose anchor a paragraph of this web page holds where its words start — carried
    # over the page break — has it there only: story.inline_anchors)
    held = {n for n, sid in (inline or {}).items() if sid in c["section_ids"]}
    out = {sid: [n for n in anchors.get(sid, []) if n not in held] for sid in c["section_ids"]}
    here = {n for sid in c["section_ids"] for n in anchors.get(sid, [])} | held
    here |= {p["n"] for sid in c["section_ids"] for p in pictures.get(sid, []) if p["n"] in picture_anchors}
    for sid in c["section_ids"]:
        sec = by_id.get(sid) or {}
        for b in sec.get("blocks") or []:
            n = (b.get("source") or {}).get("page")
            if n and n not in here and b["id"] not in hidden:
                out[sid].append(n)
                here.add(n)
    return out


def _without_title(page_html, title: str, sub: str):
    """The rebuilt page's HTML without the heading that repeats its section's title (with or
    without its subheading), or None when it has no such heading."""
    from app.extraction.page_titles import key as _key
    want = {_key(title), _key(f"{title} {sub}"), _key(f"{sub} {title}")} - {""}
    for m in re.finditer(r'<h([1-6]) class="ai-h[^"]*"[^>]*>(.*?)</h\1>', str(page_html), flags=re.S):
        k = _key(html.unescape(re.sub(r"<[^>]+>", " ", m.group(2))))
        # (or the title with the subheading's opening phrase beside it: the rest of that
        # subheading shows under the <h1> with it)
        if k in want or (want and _title_then_sub(k, _key(title), _key(sub))):
            out = str(page_html)[:m.start()] + str(page_html)[m.end():]
            out = re.sub(r'<div class="ai-panel">\s*</div>', "", out)
            return Markup(out)
    return None


_OVERLAY = re.compile(r'<div class="rf-vis-t">(.*?)</div>', re.S)


def overlay_words(page_html) -> str:
    """The words laid over the pictures in this HTML (.rf-vis-t: a picture cut from the page
    without its text, its words set on it as real text where they are printed), as one
    comparison key (page_titles.key), the overlays one after another."""
    from app.extraction.page_titles import key as _key
    return " | ".join(_key(html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))) for m in _OVERLAY.finditer(str(page_html)))


def on_overlay(text: str, words: str, bbox=None, boxes=None) -> bool:
    """`text` (a heading) is laid over a picture whose words are `words` (overlay_words): the
    same words, in the same order, as one phrase of one overlay — and, given the heading's box
    and the boxes of the cut-outs those words are laid over, printed inside one of them (the
    same words elsewhere on the picture, a table's row label "Segment Revenue" under the page's
    title "Segment Revenue", are another line)."""
    from app.extraction.page_titles import key as _key
    k = _key(text)
    if not k:
        return False
    if boxes is None:
        return any(f" {k} " in f" {part.strip()} " for part in words.split(" | "))
    # given where it is: printed inside a cut-out, every one of its words among the words laid
    # over the page's cut-outs (an overlay reads row by row, so a heading set over two lines
    # beside another column comes out interleaved with it: "Well-established player in One stop
    # shop packaging Paperboards & Specialty Papers solutions provider")
    # (inside as the overlay itself decides it — a word is laid over a cut-out when its middle is
    # on it, pages.words_on: a heading reaching a few points past the side of a cut-out that spans
    # the graphic's labels, its last word's middle still on it, is laid over it all the same; its
    # top and bottom stay within the cut-out)
    laid = set(" ".join(part for part in words.split(" | ")).split())
    return bbox is not None and set(k.split()) <= laid and any(
        b[0] <= (bbox[0] + bbox[2]) / 2 <= b[2] and b[1] - 1.5 <= bbox[1] and bbox[3] <= b[3] + 1.5 for b in boxes)


def laid_over(b: dict, part_html: str) -> bool:
    """Every word and figure of block `b` is laid over a picture as text in `part_html` (its
    words in its text, its figures by their ids); a block with neither is not."""
    runs = b.get("runs") or []
    figs = [r["f"] for r in runs if r.get("f")]
    has_words = any((r.get("t") or "").strip() for r in runs)
    return bool(figs or has_words) and (not has_words or _shown_in(b, part_html)) \
        and all(f'data-fig="{f}"' in str(part_html) for f in figs)


def _shown_in(b: dict, page_html: str) -> bool:
    """Block `b`'s words are all in this page HTML's text."""
    from app.extraction.page_titles import key as _key
    text = _key(html.unescape(re.sub(r"<[^>]+>", " ", str(page_html))))
    words = _key(" ".join(r.get("t", "") for r in b.get("runs") or [])).split()
    return all(w in text for w in words)


WEB_PAGE_PDF_PAGES = 6     # a web page holding more PDF pages than this is split at its own headings
PART_MIN_PDF_PAGES = 3     # ...into parts of at least this many PDF pages each


def split_long_chapters(chapters: list[dict], by_id: dict) -> list[dict]:
    """A chapter too long to read as one web page (more than WEB_PAGE_PDF_PAGES of the PDF: a
    report's notes to the accounts under one running title) is split at its own headings ("2. Use
    of estimates and judgements", "4. Non-current Investments (Contd.)"), each part at least
    PART_MIN_PDF_PAGES long. A part is titled by the heading it opens at, never by a title the
    contents already lists."""
    def pages(sids) -> set:
        out = set()
        for sid in sids:
            sec = by_id[sid]
            out |= {(b.get("source") or {}).get("page") for b in sec.get("blocks") or []}
            out.add((sec.get("source") or {}).get("page"))
        return out - {None}
    used = {_norm_title(c["title"]) for c in chapters}
    out: list[dict] = []
    for c in chapters:
        # chapters the PDF's outline, contents or the AI chose are kept as chosen
        if not c.get("from_headings") or len(pages(c["section_ids"])) <= WEB_PAGE_PDF_PAGES:
            out.append(c)
            continue
        part = {**c, "section_ids": []}
        for sid in c["section_ids"]:
            sec = by_id[sid]
            t = (sec.get("heading_text") or "").strip()
            if sid != c["start_id"] and sec.get("heading") and sec.get("slug") and \
                    len(pages(part["section_ids"])) >= PART_MIN_PDF_PAGES and _norm_title(t) not in used and \
                    not _is_junk_heading(t, bool(sec.get("page_title"))):
                out.append(part)
                used.add(_norm_title(t))
                part = {"slug": sec["slug"], "title": t, "type": sec.get("type", "other"), "section_ids": [], "start_id": sid}
            part["section_ids"].append(sid)
        out.append(part)
    return out


def fold_dividers(chapters: list[dict], by_id: dict, cover_page: int | None = None,
                  heights: dict | None = None) -> list[dict]:
    """A divider slide (a part's name on a page of its own, with a picture at most) is no web
    page of its own: its chapter opens the chapter after it, when that one starts on the next
    page. A chapter is a divider when all its sections are on one page, none of them holds
    text, a table, a figure tile or a chart's values, and its name stands below the top part of
    the page where pages carry their titles (page_titles.TOP_SHARE): a photo page titled in its
    title bar ("Impactful Brand Integration" over a collage) is a page of its own. The cover's
    chapter (it opens on `cover_page`, the page found to be the cover) is the report's front page,
    never a divider."""
    from app.extraction.page_titles import TOP_SHARE

    def page(sid: str):
        return (by_id[sid].get("source") or {}).get("page")

    def apart(c: dict) -> bool:
        bb = (by_id[c["start_id"]].get("source") or {}).get("bbox")
        h = (heights or {}).get(page(c["start_id"]))
        return not (bb and h) or bb[1] >= TOP_SHARE * h

    def divider(c: dict) -> bool:
        pages = {page(sid) for sid in c["section_ids"]}
        return len(pages) == 1 and apart(c) and not any(
            b["type"] in ("paragraph", "table", "stat") or (b["type"] == "chart" and b.get("extracted"))
            for sid in c["section_ids"] for b in by_id[sid].get("blocks") or [])
    out: list[dict] = []
    for c in chapters:
        prev = out[-1] if out else None
        if prev is not None and divider(prev) and page(prev["start_id"]) != cover_page \
                and page(c["start_id"]) == page(prev["start_id"]) + 1:
            prev["section_ids"] = prev["section_ids"] + c["section_ids"]
            continue
        out.append(dict(c))
    return out


def _verified_title(title: str, section: dict) -> str:
    """A chapter title may come from the PDF's bookmarks, which aren't verified report text — and a
    page's <title> may only carry verified numbers. Keep the bookmark's words but drop any
    number-bearing word that isn't in the section's own (extracted, checked) heading; if nothing
    meaningful is left (a bookmark named "001"), use the heading itself."""
    heading = (section.get("heading_text") or "").strip()
    allowed = {t.strip(",.;:()") for t in heading.split()}
    kept = [t for t in (title or "").split()
            if not any(c.isdigit() for c in t) or t.strip(",.;:()") in allowed]
    cleaned = re.sub(r"^[\s\-–—:·|.,]+|[\s\-–—:·|.,]+$", "", " ".join(kept))
    if not any(c.isalpha() for c in cleaned):
        return heading
    return cleaned


def _outline_chapters(pdf_bytes: bytes | None, sections: list[dict], page_count: int | None) -> list[tuple[str, str]]:
    """(section id, title) from the PDF's embedded outline/bookmarks (top level), each mapped to the
    section that starts on or nearest after its page. Empty when the PDF has no outline."""
    if not pdf_bytes:
        return []
    try:
        import pymupdf
        toc = pymupdf.open(stream=pdf_bytes, filetype="pdf").get_toc()
    except Exception:  # noqa: BLE001
        return []
    tops = [(title, pg) for lvl, title, pg in toc if lvl == 1 and isinstance(pg, int) and pg >= 1
            and (not page_count or pg <= page_count)]
    if not tops:
        return []
    by_page = sorted(sections, key=lambda s: (s.get("source") or {}).get("page") or 10 ** 9)
    out, used = [], set()
    for title, pg in tops:
        sec = next((s for s in by_page if ((s.get("source") or {}).get("page") or 10 ** 9) >= pg
                    and s["id"] not in used and s.get("slug")), None)
        if sec:
            used.add(sec["id"])
            out.append((sec["id"], title.strip()))
    return out


MAX_HEADING_CHAPTERS = 25   # more heading-chapters than this: only those that open a page


def _mark_form(text: str) -> str:
    """The shape of a heading's opening mark, its letters and digits each by kind ("Q14." ->
    "A9.", "(b)" -> "(a)"): two marks of one form number the same level of a list."""
    mark = (text.split() or [""])[0]
    return re.sub(r"\d+", "9", re.sub(r"[^\W\d_]", lambda m: "a" if m.group().islower() else "A", mark))


def report_chapters(sections: list[dict], pdf_bytes: bytes | None, index_links: dict,
                    skip_ids: set[str] = frozenset(), has_contents_page: bool = False,
                    page_count: int | None = None, ai_starts: list[str] | None = None) -> list[dict] | None:
    """Group the report's sections into chapters for a multi-page split, or None to keep one page.

    Chapter STARTS come from the PDF's own structure in order of reliability — its outline, its
    contents table (``index_links``), the chapter starts the AI picked at extraction (``ai_starts``,
    section ids only — titles are always the PDF's heading text), else cleaned headings — so the
    sidebar lists real chapters, not every bold line. Sections between two starts (and the junk headings dropped by the cleaner)
    fold into the preceding chapter, and sections before the first start open the first chapter, so no
    content is lost (``skip_ids`` — the intro lead and a true cover's title — never start a chapter). Every report
    with two or more chapters is split the same way, short or long; one with fewer has nothing to split."""
    heads = [s for s in sections if s.get("heading") and s.get("slug") and s["id"] not in skip_ids]
    by_id_all = {s["id"]: s for s in sections}
    if len(heads) < 2:
        return None
    # chapter starts, most reliable source first
    starts = _outline_chapters(pdf_bytes, sections, page_count)
    if not starts and index_links:
        slugs = {sl for links in index_links.values() for sl in links.values()}
        starts = [(s["id"], (s.get("heading_text") or "").strip()) for s in heads if s["slug"] in slugs]
        # a contents table whose every entry is a numbered question (an FAQ's index) that skips
        # some questions ("Q8." set on Q7's page): each numbered question is a chapter all the
        # same, as its listed siblings are, never folded into the question before it
        # (a sibling opens with a mark of the form the listed entries' marks take: "Q8." beside
        # "Q7." and "Q9."; a part of a question, "(b) …" under "Q14. (a) …", is no question of its
        # own and stays in its question's chapter)
        from app.extraction.layout import _QMARK
        if len(starts) >= 2 and all(_QMARK.match(t) for _, t in starts):
            listed = {sid for sid, _ in starts}
            forms = {_mark_form(t) for _, t in starts}
            starts = [(s["id"], (s.get("heading_text") or "").strip()) for s in heads
                      if s["id"] in listed or (_QMARK.match((s.get("heading_text") or "").strip())
                                               and _mark_form((s.get("heading_text") or "").strip()) in forms)]
    if not starts and ai_starts:
        head_ids = {s["id"] for s in heads}
        starts = [(sid, (by_id_all[sid].get("heading_text") or "").strip()) for sid in ai_starts
                  if sid in head_ids and sid in by_id_all]
    from_headings = False
    # every report reads the same way: a page per chapter, whatever its length (its headings are
    # its chapters when it has no outline, contents table or AI-picked starts)
    if not starts:
        from_headings = True
        starts = _clean_heading_chapters(heads, page_count)
        # chapters open pages: of several on one page (a list of directors, a run of
        # sub-headings) only the first starts a chapter; the rest fold into it
        page_of = {s["id"]: (s.get("source") or {}).get("page") or 0 for s in heads}
        seen_pages: set[int] = set()
        one_per_page = []
        for it in starts:
            if page_of[it[0]] not in seen_pages:
                seen_pages.add(page_of[it[0]])
                one_per_page.append(it)
        starts = _largest_headings(one_per_page, pdf_bytes, by_id_all)
        if len(starts) > MAX_HEADING_CHAPTERS:
            # still too many to be chapters: keep the headings that open a new page
            first_on_page: dict[int, str] = {}
            for s in heads:
                first_on_page.setdefault(page_of[s["id"]], s["id"])
            opening = set(first_on_page.values())
            starts = [it for it in starts if it[0] in opening]
    if len(starts) < 2:
        return None
    order = {s["id"]: i for i, s in enumerate(sections)}
    starts = sorted(starts, key=lambda it: order.get(it[0], 10 ** 9))
    by_id = {s["id"]: s for s in sections}

    def opens(sid: str) -> int:
        """Where a chapter starting at `sid` begins: a heading lower on a page whose top has no
        heading takes that untitled top with it (a slide's logo or picture), so the page's
        content (and its #pN anchor) stays on one web page, under the chapter its heading opens.
        Text at the top carries on the chapter before (an answer running over the page break)."""
        i = order[sid]
        pg = (by_id[sid].get("source") or {}).get("page")
        while i > 0 and not sections[i - 1].get("heading") and pg and \
                (sections[i - 1].get("source") or {}).get("page") == pg and \
                not any(b["type"] in ("paragraph", "table", "stat") for b in sections[i - 1].get("blocks") or []):
            i -= 1
        return i
    chapters = []
    for k, (sid, title) in enumerate(starts):
        title = _verified_title(title, by_id[sid])
        # Everything before the first start opens the first chapter. That includes the sections
        # kept off the chapter starts (``skip_ids``: the intro lead, the cover's title section):
        # they're never a chapter of their own, but their text — the cover section often runs on
        # to page 2 (a safe-harbour notice) — must still be on a page.
        lo = opens(sid) if k else 0
        hi = opens(starts[k + 1][0]) if k + 1 < len(starts) else len(sections)
        members = [s["id"] for s in sections if lo <= order[s["id"]] < hi]
        chapters.append({"slug": by_id[sid]["slug"], "title": title or SECTION_TYPE_LABEL.get(by_id[sid]["type"], "Section"),
                         "type": by_id[sid]["type"], "section_ids": members, "start_id": sid,
                         **({"from_headings": True} if from_headings else {})})
    return chapters


def artwork_key(schema: dict, pdf_bytes: bytes, max_pages: int | None, layouts: dict | None) -> str:
    """Everything a report's page artwork is made from: the report data, the PDF, the page limit,
    the AI layouts and this build of the app. Not the design — the design only fills templates —
    nor the AI double-check's readings, which are never on the page (a check that only records
    them leaves the page as it was built, so its drawing stays the one to reuse)."""
    from app.ai_check import without_readings
    from app.code_version import code_version
    made_from = [code_version(), hashlib.sha256(pdf_bytes).hexdigest(), max_pages,
                 {str(k): v for k, v in (layouts or {}).items()}, without_readings(schema)]
    return hashlib.sha256(json.dumps(made_from, sort_keys=True, default=str).encode()).hexdigest()


def page_map(schema: dict, sections: list[dict], chapters: list[dict] | None, *, first: dict[int, str], owner_of,
             left_out: set[int], cover: int | None, pictures: dict[str, list], ai_pages: dict, hidden_heading: set[str],
             page_count: int, quiet: set[str] = frozenset(), ai_titled: set[int] = frozenset()) -> list[dict]:
    """Where each PDF page is on the web page: one entry per page.

    ``shown``: "text" (its words are web text), "picture" (shown as the page itself),
    "rearranged" (rebuilt as web sections), "cover", "left_out" (the PDF's contents page, on
    purpose) or "none" (nothing of it is on the web page). ``own_section``: a section with the
    page's own heading opens on it; otherwise ``heading``/``heading_page`` name the section its
    content sits under. ``chapter``: the web page (sidebar entry) it is on, for a split report."""
    by_id = {x["id"]: x for x in sections}
    order = {x["id"]: i for i, x in enumerate(sections)}
    pages_info = {pi["page"]: pi for pi in schema.get("pages", [])}
    drawn = {pg["n"] for ps in pictures.values() for pg in ps}
    chapter_of: dict[str, dict] = {}
    for c in chapters or []:
        for sid in c["section_ids"]:
            chapter_of.setdefault(sid, c)

    def headed(sid: str | None) -> dict | None:
        """The section `sid`, or the nearest one before it that has a heading."""
        if sid not in order:
            return None
        for x in reversed(sections[: order[sid] + 1]):
            if x.get("heading"):
                return x
        return None

    opening = {}
    for x in sections:
        pg = (x.get("source") or {}).get("page")
        if pg and x.get("heading"):
            opening.setdefault(pg, x)
    out = []
    for n in range(1, page_count + 1):
        sec = opening.get(n)
        at = sec["id"] if sec else first.get(n) or owner_of(n)
        head = sec or headed(at)
        if n in left_out:
            shown = "left_out"
        elif cover and n == cover:
            shown = "cover"
        elif n in ai_pages:
            shown = "rearranged"
        elif n in drawn:
            shown = "picture"
        elif n in first:
            shown = "text"
        else:
            shown = "none"
        c = chapter_of.get(at) if at else None
        if c is None and chapters and at in by_id:
            c = chapters[0]                       # the intro and the cover's title lead the first page
        # the opening section's heading is on the web page: as the section's own heading, as the
        # hidden heading over its page's picture, or (a rebuilt page) as that page's heading
        heading_shown = sec is not None and (sec["id"] not in quiet or sec["id"] in hidden_heading
                                             or (shown == "rearranged" and n in ai_titled))
        out.append({"page": n, "title": (pages_info.get(n) or {}).get("title"), "shown": shown,
                    "own_section": heading_shown and shown not in ("left_out", "none"),
                    "section": at, "heading": (head or {}).get("heading_text") or None,
                    "heading_page": ((head or {}).get("source") or {}).get("page"),
                    "hidden_heading": bool(sec and sec["id"] in hidden_heading),
                    "chapter": c["title"] if c else None})
    return out


def render_report(schema: dict, *, theme: dict, disclaimer: str | None, logo_src: str | None = None,
                  pdf_bytes: bytes | None = None, progress=None, max_pages: int | None = None,
                  pdf_page_sink=None, layouts: dict[int, dict] | None = None,
                  landing: bool = False, memo: dict | None = None, page_map_sink: list | None = None,
                  exports: bool = True) -> dict[str, bytes]:
    """All files for one report version, keyed by path relative to the site root.

    `exports`: the Markdown, JSON and CSV copies (a Pro plan feature, app.plans): without them
    the pages neither link to nor carry them.

    `page_map_sink`, when given, receives one entry per PDF page saying where that page is on
    the web page (see `page_map`); it isn't one of the published files.

    With the PDF (always, in the pipeline) the report page is the page-faithful web
    edition: every PDF page as designed, its text as real HTML on top. Without it (a
    design preview on sample data) the report's text is laid out as one flowing page.

    Drawing the PDF's pages is nearly all of the work, and the design plays no part in it. With
    `memo` (a dict the caller keeps between builds) the drawn pages of the last build are reused
    when they were made from exactly the same things (`artwork_key`), so a change to the design
    only fills the templates again; otherwise the pages are drawn and left in `memo`
    (memo["artwork"] = (key, drawing), replaced in one step: a memo may be shared)."""
    key = artwork_key(schema, pdf_bytes, max_pages, layouts) if memo is not None and pdf_bytes and not pdf_page_sink else None
    kept = memo.get("artwork") if key else None
    reuse = kept[1] if kept and kept[0] == key else None
    m = schema["metadata"]
    base = report_base_path(m)
    figures = schema["figures"]
    sections = schema["sections"]
    type_label = REPORT_TYPE_LABEL[m["report_type"]]
    title = f"{m['period_label']} {REPORT_TYPE_TITLE[m['report_type']]} · {m['company']}"
    description = f"{m['company']} {m['period_label']} {type_label}: sections, tables and key figures taken unchanged from the published PDF."
    pdf_href = f"{ORIGIN_PLACEHOLDER}{base}source.pdf"
    css = page_css(theme)
    common = dict(
        m=m, figures=figures, sections=sections, theme=theme, css=Markup(css), company=m["company"],
        report_type_label=REPORT_TYPE_TITLE[m["report_type"]], origin=ORIGIN_PLACEHOLDER, base_path=f"{ORIGIN_PLACEHOLDER}{base}",
        pdf_href=pdf_href, disclaimer_html=Markup(disclaimer_html(disclaimer)), logo_src=logo_src,
        powered_by=powered_by_html(theme),
        fonts_href=theming.google_fonts_href(theme),
        downloads=None if not exports else [{"href": f"{ORIGIN_PLACEHOLDER}{base}report.md", "title": "Markdown"},
                   {"href": f"{ORIGIN_PLACEHOLDER}{base}figures.json", "title": "Figures (JSON)"},
                   {"href": f"{ORIGIN_PLACEHOLDER}{base}figures.csv", "title": "Figures (CSV)"}],
        alternates=None if not exports else [{"type": "text/markdown", "href": f"{ORIGIN_PLACEHOLDER}{base}report.md", "title": "Markdown version"},
                    {"type": "application/json", "href": f"{ORIGIN_PLACEHOLDER}{base}figures.json", "title": "Figures as JSON"},
                    {"type": "text/csv", "href": f"{ORIGIN_PLACEHOLDER}{base}figures.csv", "title": "Figures as CSV"}],
    )
    href = lambda rel: f"{ORIGIN_PLACEHOLDER}{base}{rel}"  # noqa: E731
    lead_text = next((t for t in (story.plain_excerpt(s) for s in sections) if t), "")
    desc = f"{m['company']} {m['period_label']} {type_label}: {lead_text}" if lead_text else description
    files: dict[str, bytes] = {}
    if pdf_bytes:
        methods = {int(k): v for k, v in (m.get("extraction") or {}).get("methods", {}).items()}
        page_count = (m.get("source_pdf") or {}).get("page_count")
        index_links = story.index_links(schema, page_count)
        # The PDF's own contents page is left out: "In this report" does that job on the web.
        contents_pages = _contents_pages(pdf_bytes)
        skip = left_out_pages(schema, pdf_bytes)
        vis_boxes: dict[int, list] = {}
        words: dict[int, int] = {}
        table_pages: set[int] = set()
        page_blocks: dict[int, list] = {}
        for sec in sections:
            for b in sec["blocks"]:
                pg = (b.get("source") or {}).get("page")
                if not pg:
                    continue
                page_blocks.setdefault(pg, []).append(b)
                if b["type"] == "paragraph":
                    words[pg] = words.get(pg, 0) + _words(b)
                elif b["type"] == "table" or b.get("from_table"):
                    # a table shown as it looks in the PDF stays on a text page, cut out with its
                    # words laid over it as real text
                    table_pages.add(pg)
        # A graphic whose words came out as loose fragments ("Ghee & RTE", "#1 in Bridges")
        # is one picture: one cut-out spanning the charts and fragments, which then aren't
        # repeated as text. Other charts are cut out one by one, trimmed so one never
        # shows the top of the next.
        region_at: dict[str, str] = {}      # first block of a graphic -> its cut-out
        region_members: dict[str, list[str]] = {}   # cut-out -> the blocks it shows, in page order
        in_graphic: set[str] = set()
        # Design-led pages (a product spread: many pictures with short captions) read far
        # better as designed than cut into pieces: shown whole — or, with an AI layout,
        # rebuilt as web sections. Text-led pages become web text.
        # The PDF's own contents page is a text page: its list of links is left out (the sidebar
        # is the contents), the rest of it (its photos, a note) stays, under its #pN anchor.
        designed = design_led_pages(schema) - skip
        for pg in designed:
            in_graphic.update(b["id"] for b in page_blocks.get(pg, []))
        furniture = running_pictures(page_blocks)
        for pg, bl in page_blocks.items():
            if pg in designed:
                vis_boxes.pop(pg, None)
                continue
            charts = [b for b in bl if b["type"] == "chart" and b["source"].get("bbox")]
            paras = [b for b in bl if b["type"] == "paragraph" and b["source"].get("bbox")]
            # A drawing whose words are the page's text: one cut-out, its paragraphs laid over it
            # and never repeated as text, drawn where the first of them stands (drawing_parts)
            drawn_vis = []
            for did, dbox, ids in drawing_parts(bl):
                drawn_vis.append((did, dbox))
                region_at[ids[0]] = did
                region_members[did] = ids
                in_graphic.update(ids)
            charts = [b for b in charts if not b.get("drawing")]
            paras = [b for b in paras if b["id"] not in in_graphic]
            frags = graphic_labels(paras)
            # (a running logo — the same picture at the same place page after page — is page
            # furniture, part of no graphic: it would stretch the graphic's cut-out to the page's
            # top and draw the page's own title and text as a picture)
            g_charts = [b for b in charts if b["id"] not in furniture]
            # (a table shown as it looks in the PDF is a table area, not part of a graphic: its
            # page keeps its text, the table cut out on its own)
            # (or: the page's only text is a few labels between two or more diagrams. Separator
            # marks such as "| |" are no longer paragraphs, so they no longer count as labels)
            # (nor is a page with a table: its short lines beside the table, a statement's
            # signatures, are the page's text, not a graphic's labels — as design_led_pages)
            if g_charts and not any(c.get("from_table") for c in charts) and pg not in table_pages and \
                    ((len(frags) >= 4 and len(frags) * 2 >= len(paras))
                     or (len(g_charts) >= 2 and len(frags) >= 2 and len(frags) == len(paras))):
                members = g_charts + frags
                box = [min(b["source"]["bbox"][0] for b in members), min(b["source"]["bbox"][1] for b in members),
                       max(b["source"]["bbox"][2] for b in members), max(b["source"]["bbox"][3] for b in members)]
                inside = lambda bb: bb[0] >= box[0] - 2 and bb[1] >= box[1] - 2 and bb[2] <= box[2] + 2 and bb[3] <= box[3] + 2  # noqa: E731
                members += [b for b in paras if b not in members and inside(b["source"]["bbox"])]
                heads = [x for x in sections if (x.get("source") or {}).get("page") == pg and x.get("heading")
                         and (x.get("source") or {}).get("bbox")]
                vis_boxes[pg] = list(drawn_vis)
                for k, (part_box, ids) in enumerate(graphic_parts(members, box, bl, heads)):
                    rid = f"graphic-p{pg}" + (f"-{k + 1}" if k else "")
                    vis_boxes[pg].append((rid, part_box))
                    region_at[ids[0]] = rid
                    region_members[rid] = ids
                    in_graphic.update(ids)
                # the running logo stays as it is on the report's other pages: cut out on its own
                vis_boxes[pg] += [(b["id"], tuple(b["source"]["bbox"])) for b in charts if b["id"] in furniture]
                continue
            boxes = sorted(([b["id"], list(b["source"]["bbox"])] for b in charts), key=lambda x: x[1][1])
            for (_, a), (_, nxt) in zip(boxes, boxes[1:]):
                if a[3] > nxt[1] and a[0] < nxt[2] and nxt[0] < a[2]:
                    # side by side (they overlap less across than down: two pictures in one row,
                    # their shadows touching): trimmed at the side where they meet, never cut
                    # down to a strip of its top
                    if min(a[2], nxt[2]) - max(a[0], nxt[0]) < a[3] - nxt[1] and a[0] < nxt[0] and nxt[0] - 2 - a[0] >= 20:
                        a[2] = nxt[0] - 2
                    elif min(a[2], nxt[2]) - max(a[0], nxt[0]) < a[3] - nxt[1] and nxt[2] < a[2] and a[2] - nxt[2] - 2 >= 20:
                        a[0] = nxt[2] + 2
                    else:
                        a[3] = max(a[1] + 20, nxt[1] - 2)
            vis_boxes[pg] = drawn_vis + [(bid, tuple(bb)) for bid, bb in boxes]
            # (a table row named by a picture, a brand's logo in a ruled grid: its name cell, cut out)
            vis_boxes[pg] += [(f"{b['id']}-r{k}", tuple(r["picture"])) for b in bl if b["type"] == "table"
                              for k, r in enumerate(b["rows"]) if r.get("picture")]
        # Only pages the web page shows as pictures need artwork: a picture-led cover, pages
        # with charts or graphics to cut out, and picture pages. Text pages are web text.
        total_pages = page_count or max([p for x in sections for p in [(x.get("source") or {}).get("page") or 0]] + [1])
        wanted = {n for n in range(1, total_pages + 1)
                  if n == 1 or n in vis_boxes or n in designed or not (words.get(n, 0) >= REFLOW_MIN_WORDS or n in table_pages)}
        shown_whole = whole_pages(schema)
        layouts = {n: lay for n, lay in (layouts or {}).items() if n in shown_whole}
        # Page 1 is kept whole only when it is a true cover (a title / picture page with
        # nothing to read). A content-rich first page reflows into a web page like the rest,
        # instead of being pasted in as a screenshot of the PDF.
        p1_cover = page1_is_cover(schema)
        # Pages rebuilt as web sections need the page as printed, to cut their pictures from.
        rebuilt = {n for n in wanted if (n != 1 or not p1_cover) and (n in designed or not (words.get(n, 0) >= REFLOW_MIN_WORDS
                                                                                            or n in table_pages))}
        if reuse:
            page_list, art = deepcopy(reuse["parts"]), dict(reuse["art"])
        else:
            page_list, art, _ = pages_mod.render_pages(schema, pdf_bytes, page_methods=methods, progress=progress,
                                                       max_pages=max_pages, visuals=vis_boxes, pdf_page_sink=pdf_page_sink,
                                                       skip_pages=set(range(1, total_pages + 1)) - wanted,
                                                       keep_printed=rebuilt)
            drawn = {"parts": deepcopy(page_list), "art": dict(art)}
        # the report's headline numbers depend on the PDF and its figures only, like its drawn pages
        import pymupdf
        open_pdf = None if reuse else pymupdf.open(stream=pdf_bytes, filetype="pdf")
        key_figs = deepcopy(reuse["key_figures"]) if reuse and "key_figures" in reuse \
            else key_figures(schema, open_pdf or pdf_bytes, skip)
        if not reuse:
            drawn["key_figures"] = deepcopy(key_figs)
        files.update({base.lstrip("/") + k: v for k, v in art.items()})
        files.update({base.lstrip("/") + k: v for k, v in pages_mod.font_files().items()})
        # Charts and graphics: cut from their page's artwork, labels as real text on top.
        crops = {bid: {**v, "bg": p["bg"]} for p in page_list for bid, v in p["vis"].items()}
        # a photo behind a passage is shown without words over it: the passage is set as text
        for x in sections:
            for b in x["blocks"]:
                if b.get("backdrop") and b["id"] in crops:
                    crops[b["id"]] = {**crops[b["id"]], "html": ""}
        for first_id, rid in region_at.items():
            if rid in crops:
                crops[first_id] = crops[rid]
        crop_pages = {p["n"] for p in page_list if p["vis"]}

        def text_page(n: int) -> bool:
            return words.get(n, 0) >= REFLOW_MIN_WORDS or n in table_pages
        # A bare picture-led first page is the cover; a content-rich first page reflows into
        # the body like any other page (p1_cover), and other picture pages (an infographic
        # spread) are rebuilt where they fall. Everything else is web text.
        cover = page_list[0] if page_list and page_list[0]["n"] == 1 and p1_cover else None
        owner: dict[int, str] = {}            # page -> last section with content on it
        first: dict[int, str] = {}            # page -> first section with content on it
        for sec in sections:
            pgs = {b["source"]["page"] for b in sec["blocks"] if (b.get("source") or {}).get("page")}
            if (sec.get("source") or {}).get("page"):
                pgs.add(sec["source"]["page"])
            for pg in sorted(pgs):
                owner[pg] = sec["id"]
                first.setdefault(pg, sec["id"])

        def owner_of(n: int) -> str | None:
            if n in owner:
                return owner[n]
            prior = [x for x in sections if ((x.get("source") or {}).get("page") or 10 ** 9) <= n]
            return (prior[-1] if prior else sections[0])["id"] if sections else None
        pictures: dict[str, list] = {}
        for p in page_list:
            if p is not cover and p["n"] not in skip and \
                    (p["n"] in designed or (not text_page(p["n"]) and p["n"] not in crop_pages)):
                pictures.setdefault(owner_of(p["n"]), []).append(p)
        # Pages shown whole (the cover, design-led and picture pages) carry their own words:
        # blocks from them aren't repeated as text, and a section with nothing else to show
        # appears only as its pictures (no stray heading above a page that already has it).
        picture_pages = ({p["n"] for ps in pictures.values() for p in ps}
                         | ({cover["n"]} if cover else set()))
        # (and the title set over the contents list, "Index" over its table: it names a list the
        # web page leaves out, so it would head whatever follows it instead)
        titled = heading_ids = story.heading_like(schema)
        for x in sections:
            for i, b in enumerate(x["blocks"]):
                pg = (b.get("source") or {}).get("page")
                if pg in picture_pages or (pg in skip and _contents_entry(b)) or \
                        (pg in skip and b["id"] in titled and i + 1 < len(x["blocks"])
                         and (x["blocks"][i + 1].get("source") or {}).get("page") == pg and _contents_entry(x["blocks"][i + 1])) or \
                        (pg in skip and any(o is not b and (o.get("source") or {}).get("page") == pg
                                            and _contents_entry(o) and _set_under(o, b) for o in x["blocks"])):
                    in_graphic.add(b["id"])
        lead = sections[0] if sections and not sections[0].get("heading") else None
        def quiet_sections() -> set[str]:
            return {x["id"] for x in sections
                    if x is not lead and ((x.get("source") or {}).get("page") in picture_pages)
                    and all(b["id"] in in_graphic for b in x["blocks"])}
        quiet = quiet_sections()
        # A graphic is drawn where its first block is shown. When that block isn't shown — its
        # section is quiet (say the cover's title section, on a page shown as a picture), or it
        # is joined into the paragraph before it — the graphic is drawn at the first of its
        # blocks that is; a graphic with no cut-out, or none of whose blocks is shown, leaves its
        # blocks as text: never hidden with nothing in their place.
        listed = {b["id"] for sid, bl in story.document_order(schema, story.document_layout(schema, {}), in_graphic).items()
                  if sid not in quiet for b in bl}
        page_of_block = {b["id"]: (b.get("source") or {}).get("page") for x in sections for b in x["blocks"]}
        for first_id, rid in list(region_at.items()):
            members = region_members.get(rid, [first_id])
            at = next((bid for bid in members if bid in listed), None) if rid in crops else None
            if at == first_id:
                continue
            del region_at[first_id]
            crops.pop(first_id, None)
            if at is not None:
                region_at[at] = rid
                crops[at] = crops[rid]
            else:
                in_graphic.difference_update(bid for bid in members if page_of_block.get(bid) not in picture_pages)
        quiet = quiet_sections()
        # The words laid over the cut-outs each text page shows (a chart or a graphic cut from the
        # page without its text, its words set on it): a heading whose words are among them is on
        # the page already, where it is printed, and is never shown a second time. A section with
        # nothing else to show is left out (its anchors stay); one with more keeps its heading for
        # screen readers and the page outline only (overlaid_heads), as a page shown as a picture
        # does (hidden_heading).
        drawn_crops = set(region_at) | {b["id"] for x in sections for b in x["blocks"]
                                        if b["type"] == "chart" and b["id"] not in in_graphic and crops.get(b["id"])}
        overlaid: dict[int, str] = {}
        drawn_ids = set(region_at.values()) | drawn_crops
        cut_boxes = {pg: [box for cid, box in bx if cid in drawn_ids] for pg, bx in vis_boxes.items()}
        for x in sections:
            for b in x["blocks"]:
                if b["id"] in drawn_crops and (b.get("source") or {}).get("page"):
                    pg = b["source"]["page"]
                    overlaid[pg] = (overlaid.get(pg, "") + " | " + overlay_words(
                        f'<div class="rf-vis-t">{crops[b["id"]].get("html") or ""}</div>')).strip(" |")
        overlaid_heads: set[str] = set()
        overlay_quiet: set[str] = set()       # left out whole: no screen-reader heading either
        overlaid_subs: set[str] = set()
        from app.extraction.page_titles import key as _key_of
        for x in sections:
            pg = (x.get("source") or {}).get("page")
            if x["id"] in quiet or not x.get("heading") or not on_overlay(
                    x.get("heading_text") or "", overlaid.get(pg, ""), (x.get("source") or {}).get("bbox"), cut_boxes.get(pg, [])):
                continue
            if all(b["id"] in in_graphic and b["id"] not in region_at for b in x["blocks"]):
                quiet.add(x["id"])
                overlay_quiet.add(x["id"])
            else:
                overlaid_heads.add(x["id"])
                # its subheading, set with it, laid over the same cut-out: read there, never a second time
                sub_words = set(_key_of(x.get("subheading_text") or "").split())
                if sub_words and sub_words <= set(overlaid.get(pg, "").replace(" | ", " ").split()):
                    overlaid_subs.add(x["id"])
        # "#p12" links (from the PDF's own links) land on where page 12's content starts.
        anchors: dict[str, list[int]] = {}
        for pg, sid in sorted(first.items()):
            anchors.setdefault(sid, []).append(pg)
        # A page shown only as its picture (no section's content is from it) is anchored at
        # that picture, so "#p30" still lands on page 30.
        picture_anchors = {p["n"] for ps in pictures.values() for p in ps if p["n"] not in first}
        # Each page's own title: the heading of the section that opens on it.
        opening_title: dict[int, str] = {}
        opening_sub: dict[int, str] = {}
        for x in sections:
            pg = (x.get("source") or {}).get("page")
            if pg and x.get("heading_text") and pg not in opening_title:
                opening_title[pg] = x["heading_text"]
                opening_sub[pg] = x.get("subheading_text") or ""
        # Picture-led pages as web sections, not as pictures of the page.
        if reuse:
            ai_pages, ai_crops = dict(reuse["web_pages"]), dict(reuse["web_crops"])
            ai_titled: set[int] = set(reuse["ai_titled"])
            title_only: set[int] = set(reuse.get("title_only") or [])
            ai_overlays: dict[int, list] = {int(k): v for k, v in (reuse.get("ai_overlays") or {}).items()}
        else:
            ai_titled, title_only, ai_overlays = set(), set(), {}
            ai_pages, ai_crops = _web_pages(schema, pdf_bytes, [p["n"] for ps in pictures.values() for p in ps], layouts, base, art,
                                            titles=opening_title, titled=ai_titled, title_only=title_only,
                                            subtitles=opening_sub,
                                            tops={p["n"]: p["c0"] for p in page_list if "c0" in p}, doc=open_pdf,
                                            overlays=ai_overlays)
            if key:
                memo["artwork"] = (key, {**drawn, "web_pages": dict(ai_pages), "web_crops": dict(ai_crops),
                                         "ai_titled": sorted(ai_titled), "title_only": sorted(title_only),
                                         "ai_overlays": dict(ai_overlays)})
        if open_pdf is not None:
            open_pdf.close()
        files.update({base.lstrip("/") + k: v for k, v in ai_crops.items()})
        for n in ai_pages:
            # the page's pictures now ship as their own per-element crops, so the whole-page
            # and full-page printed images aren't referenced — drop them from the bundle
            files.pop(f"{base.lstrip('/')}pages/p{n:04d}.webp", None)
            files.pop(f"{base.lstrip('/')}pages/p{n:04d}-print.webp", None)
        qparts = {x["id"]: story.question_parts(schema, x) for x in sections}
        front = sections[0] if sections and not sections[0].get("heading") else None
        front_blocks = [b for b in story.document_order(schema, story.document_layout(schema, {}), in_graphic).get(front["id"], [])
                        if (b.get("source") or {}).get("page") not in picture_pages and b["id"] not in in_graphic] \
            if front else []
        doclayout = story.document_layout(schema, {})
        # (A graphic whose first block isn't shown was already moved to the first of its blocks
        # that is, above: it is never drawn at a block joined into another paragraph or kept quiet.)
        doc_order = story.document_order(schema, doclayout, in_graphic)
        # A paragraph carried over a page break holds the next page's anchor where that page's
        # words start: on its web page, that page's anchor is there, not again at its section.
        inline = story.inline_anchors(doc_order, quiet)
        page_anchors = {sid: [n for n in ns if n not in inline] for sid, ns in anchors.items()}
        css_all = Markup(css + pages_mod.fonts_css(href) + WEB_CSS)
        og = {"href": href(page_list[0]["bg"])} if page_list else None
        # Context shared by every web page of the report (the single page, or — for a long report
        # with a contents page — the home page and one page per section).
        cover_art = cover_art_boxes(pdf_bytes, schema, cover["n"]) if cover else []
        web_ctx = dict(
            **{**common, "css": css_all}, qparts=qparts, faq=story.is_faq(schema), front=front,
            front_blocks=front_blocks, first_q=next((x for x in sections if qparts[x["id"]]), None),
            doclayout=doclayout, doc_order=doc_order,
            heading_ids=heading_ids, heading_sub=story.heading_nested(schema, heading_ids), index_links=index_links, crops=crops,
            graphic_start=set(region_at), in_graphic=in_graphic, cover=cover, quiet=quiet,
            # the cover's own lines of text (its date, its tagline) as text in the cover band:
            # the cover picture alone would carry them only in its artwork
            # (a line whose words are laid over the cover picture is there already, as text)
            # (but not lettering OCR read off a picture placed on the cover: cover_art_boxes)
            cover_text=[b for x in sections for b in x["blocks"] if cover and b["type"] == "paragraph"
                        and (b.get("source") or {}).get("page") == cover["n"] and not laid_over(b, cover.get("html") or "")
                        and not _on_art(b, cover_art)],
            # the cover's own title, as printed ("Announcing Strategic Acquisition of Century Pulp &
            # Paper Undertaking (CPP)"): the hero's heading, over the report's period and kind
            # the company's name over the hero only where the PDF's first page prints it: the web
            # page adds no word its page doesn't have (the site's header names the company anyway)
            company_shown=company_printed(pdf_bytes, 1, m.get("company")),
            cover_title=_cover_title(sections, cover, m, heading_sizes(
                pdf_bytes, [x for x in sections if cover and x.get("heading")
                            and (x.get("source") or {}).get("page") == cover["n"]])[0],
                printed=printed_text(pdf_bytes, cover["n"]) if cover else None),
            # (and with no title of its own on the cover, the hero names the report by its period
            # and kind only where its first page prints them: label_printed)
            label_shown=label_printed(m, printed_text(pdf_bytes, cover["n"] if cover else 1)),
            # (a first page whose own heading is the company's name shows that name itself: the
            # hero's name is then for screen readers only, never the same title twice on the page)
            company_heads_page=company_heads_page(sections, cover, m, printed_text(pdf_bytes, cover["n"] if cover else 1)),
            ai_pages=ai_pages, pictures=pictures, anchors=page_anchors, og_cover=og, picture_anchors=picture_anchors,
            inline_anchors=set(inline),
            # a page shown as a picture carries its small charts' combined values under it
            page_series={pg: [b for b in bl if b.get("series_table")] for pg, bl in page_blocks.items()
                         if pg in picture_pages and any(b.get("series_table") for b in bl)},
            # a page rebuilt as web sections keeps its source lines and footnotes: the ones its
            # layout doesn't show (set in the footer band it leaves out) follow it as small notes
            page_notes={pg: [b for b in bl if b.get("footnote") and not _shown_in(b, ai_pages[pg])]
                        for pg, bl in page_blocks.items() if pg in ai_pages},
            titled_starts=set(), entry_heads=set(), entry_subs=set(), overlaid_heads=overlaid_heads, overlaid_subs=overlaid_subs,
            # a section kept quiet because its page is shown as a picture still has its heading,
            # for screen readers, search and the page outline (the picture shows it to the eye);
            # a page rebuilt as web sections carries its title as its own heading instead, unless
            # the title is only inside one of its pictures
            # (a heading laid over a cut-out where it is printed is there already, as text: no second
            # copy for screen readers, which would read it twice and stack headings in a row)
            hidden_heading={x["id"] for x in sections if x["id"] in quiet and x.get("heading")
                            and (x.get("source") or {}).get("page") not in ai_titled and x["id"] not in overlay_quiet},
            # (the cover's title is in the hero: no hidden heading of its own on the page)
            cover_heads={x["id"] for x in sections if cover and (x.get("source") or {}).get("page") == cover["n"]})
        tmpl = _ENV.get_template("web.html")
        sections_by_id = {s["id"]: s for s in sections}
        # The intro lead and, on a true cover, the page-1 title section stay on the home page
        # (the hero already shows the title) rather than starting a chapter of their own.
        skip_ids = {front["id"]} if front else set()
        if p1_cover and owner_of(1):
            skip_ids.add(owner_of(1))

        # The PDF's own contents page is left out on purpose (the sidebar is the contents). Its
        # entries can read as headings ("Performance Highlights"): never a chapter start, and a
        # section that is only that page doesn't join the first chapter with the rest.
        def pages_of(x: dict) -> set[int]:
            return ({b["source"]["page"] for b in x["blocks"] if (b.get("source") or {}).get("page")}
                    | ({x["source"]["page"]} if (x.get("source") or {}).get("page") else set()))
        on_contents = {x["id"] for x in sections if pages_of(x) and pages_of(x) <= skip}
        chapters = report_chapters(sections, pdf_bytes, index_links, skip_ids | on_contents, bool(contents_pages),
                                   page_count, ai_starts=schema.get("chapters"))
        # the contents page's entries read as headings: on the web they are the sidebar's links
        web_ctx["entry_heads"] = on_contents
        # (and the line set under such a heading as its subheading, the titles over the list's first
        # entries: part of the list it heads, never a line of its own above the page's photos)
        web_ctx["entry_subs"] = on_contents
        if chapters:
            chapters = _drop_empty_chapters(chapters, sections_by_id, pictures, quiet, in_graphic,
                                            set(region_at), crops, web_ctx["doc_order"])
            heights = {pi["page"]: pi.get("height") for pi in schema.get("pages", [])}
            chapters = split_long_chapters(fold_dividers(chapters, sections_by_id, cover["n"] if cover else None, heights),
                                           sections_by_id)
            # The slide's title once on its web page, as the chapter's visible <h1>: the page
            # rebuilt as web sections under it doesn't repeat it (and its subheading shows under
            # the <h1>); a page that is nothing but its title isn't drawn at all.
            for c in chapters:
                st = sections_by_id[c["start_id"]]
                n = (st.get("source") or {}).get("page")
                if n not in ai_pages:
                    # a text page whose title is laid over one of its cut-outs: the <h1> is for
                    # screen readers and the outline only
                    if st["id"] in overlaid_heads or (st["id"] in quiet and on_overlay(
                            st.get("heading_text") or "", overlaid.get(n, ""), (st.get("source") or {}).get("bbox"), cut_boxes.get(n, []))):
                        web_ctx["titled_starts"].add(st["id"])
                    continue
                if not (n in title_only and first.get(n) == st["id"]) and on_overlay(
                        st.get("heading_text") or "", overlay_words(ai_pages[n]), (st.get("source") or {}).get("bbox"), ai_overlays.get(n, [])):
                    # the page's title is laid over one of its pictures as text, where the PDF prints
                    # it (a divider's name on its panel): shown there, the <h1> is for screen readers
                    # and the outline only
                    web_ctx["titled_starts"].add(st["id"])
                if n in title_only and first.get(n) == st["id"]:
                    for sid in pictures:
                        pictures[sid] = [p for p in pictures[sid] if p["n"] != n]
                    quiet.discard(st["id"])
                elif n in ai_titled:
                    rest = _without_title(ai_pages[n], st.get("heading_text") or "", st.get("subheading_text") or "")
                    if rest is not None:
                        ai_pages[n] = rest
                        # its subheading shows under the <h1>, unless the rebuilt page still has it
                        if st.get("subheading") and not _shown_in({"runs": st["subheading"]}, rest):
                            quiet.discard(st["id"])
                        if not re.sub(r"<[^>]+>|\s", "", str(rest)) and "<img" not in str(rest) and first.get(n) == st["id"]:
                            for sid in pictures:
                                pictures[sid] = [p for p in pictures[sid] if p["n"] != n]
        # a table carried over to the next PDF page is one table (its continuation's rows join it)
        chapter_of = None
        if chapters:
            chapter_of = {sid: i for i, c in enumerate(chapters) for sid in c["section_ids"]}
            chapter_of.update({("start", c["start_id"]): True for c in chapters})
        joins = join_continued_tables(sections, web_ctx["doc_order"], schema["figures"], anchors, quiet=quiet,
                                      hidden=in_graphic, pictures=pictures, chapter_of=chapter_of,
                                      skip=frozenset({front["id"]}) if front else frozenset(),
                                      silent=lambda b: (b["id"] in in_graphic and b["id"] not in region_at) or (
                                          b["type"] == "chart" and not crops.get(b["id"]) and not b.get("stats")
                                          and not b.get("series_table") and not b.get("extracted") and not b.get("texts")))
        # (a section left with nothing but its running title, already shown above the table, shows none)
        web_ctx["entry_heads"] = web_ctx["entry_heads"] | joins["emptied"]
        row_anchor_hidden = in_graphic | joins["moved"]

        def with_row_anchors(c: dict, ca: dict) -> dict:
            """A chapter's anchors without the pages a joined table's row already anchors."""
            here = {n for n, sid in joins["rows"].items() if sid in c["section_ids"]}
            return {sid: [n for n in ns if n not in here] for sid, ns in ca.items()}
        if page_map_sink is not None:
            page_map_sink.extend(page_map(schema, sections, chapters, first=first, owner_of=owner_of, left_out=skip,
                                          cover=cover["n"] if cover else None, pictures=pictures, ai_pages=ai_pages,
                                          hidden_heading=web_ctx["hidden_heading"], page_count=total_pages,
                                          quiet=quiet, ai_titled=ai_titled))
        if chapters:
            # One page per chapter, with a sidebar navigator. The report opens on its first
            # chapter (no separate contents page): the sidebar is the contents. The intro (the
            # lead with no heading) heads that first page.
            first_c = chapters[0]
            if front and front["id"] not in first_c["section_ids"]:
                first_c["section_ids"] = [front["id"]] + first_c["section_ids"]
            c_href = {c["slug"]: href(c["slug"] + "/") for c in chapters}
            c_href[first_c["slug"]] = href("")
            nav = [{"slug": c["slug"], "title": c["title"], "href": c_href[c["slug"]]} for c in chapters]
            # a contents-table entry (any member section's slug) links to the chapter page holding it
            sec_href = {sections_by_id[sid]["slug"]: c_href[c["slug"]]
                        for c in chapters for sid in c["section_ids"] if sid in sections_by_id}
            # each key figure links to the chapter page that shows its PDF page, at that page's anchor
            shown_at: dict[int, str] = {}
            for c in chapters:
                ca = with_row_anchors(c, chapter_anchors(c, sections_by_id, anchors, pictures, picture_anchors, row_anchor_hidden))
                for n, sid in joins["rows"].items():
                    if sid in c["section_ids"]:
                        shown_at.setdefault(n, f"{c_href[c['slug']]}#p{n}")
                for sid in c["section_ids"]:
                    for n in ca.get(sid, []):
                        shown_at.setdefault(n, f"{c_href[c['slug']]}#p{n}")
                    for p in pictures.get(sid, []):
                        if p["n"] in picture_anchors:
                            shown_at.setdefault(p["n"], f"{c_href[c['slug']]}#p{p['n']}")
            if cover:
                shown_at[cover["n"]] = f"{c_href[first_c['slug']]}#p{cover['n']}"
            web_ctx["key_figures"] = linked_key_figures(key_figs, shown_at, sections)
            ctx = dict(**web_ctx, sections_by_id=sections_by_id)
            for i, c in enumerate(chapters):
                c_anchors = with_row_anchors(c, chapter_anchors(c, sections_by_id, anchors, pictures, picture_anchors,
                                                                row_anchor_hidden, inline))
                c_repeats = repeated_heads(c, sections_by_id)
                # (a rebuilt page whose section repeats the heading over it shows that heading once)
                c_ai = dict(ctx["ai_pages"])
                for sid in c_repeats:
                    pg = ((sections_by_id.get(sid) or {}).get("source") or {}).get("page")
                    if pg in c_ai:
                        c_ai[pg] = Markup(unrepeated_title(str(c_ai[pg]), sections_by_id[sid].get("heading_text") or ""))
                # digit-safe meta description: plain_excerpt is digit-free, prefix is metadata only
                ex = story.plain_excerpt(sections_by_id[c["start_id"]])
                sdesc = (f"{m['company']} {m['period_label']} {type_label}" + (f": {ex}" if ex else ""))[:300]
                is_first = i == 0
                path = "index.html" if is_first else c["slug"] + "/index.html"
                files[base.lstrip("/") + path] = page_links_elsewhere(tmpl.render(
                    **{**ctx, "anchors": c_anchors, "entry_heads": ctx["entry_heads"] | c_repeats, "ai_pages": c_ai},
                    mode="section", nav=nav, current=c, sec_href=sec_href, is_home=is_first,
                    start_href="#start" if is_first else None,
                    prev=(nav[i - 1] if i > 0 else None), next=(nav[i + 1] if i + 1 < len(chapters) else None),
                    page_title=(title if is_first else f"{c['title']} · {title}"),
                    canonical_path=(base if is_first else base + c["slug"] + "/"),
                    description=(desc if is_first else sdesc),
                    jsonld=(Markup(_jsonld(schema, base)) if is_first else None)), shown_at).encode()
        else:
            shown_at = {n: f"#p{n}" for ns in anchors.values() for n in ns} | {n: f"#p{n}" for n in joins["rows"]}
            shown_at |= {p["n"]: f"#p{p['n']}" for ps in pictures.values() for p in ps if p["n"] in picture_anchors}
            if cover:
                shown_at[cover["n"]] = f"#p{cover['n']}"
            web_ctx["key_figures"] = linked_key_figures(key_figs, shown_at, sections)
            files[base.lstrip("/") + "index.html"] = tmpl.render(
                **web_ctx, mode="full", nav=None, current=None, sec_href=None, start_href=None,
                prev=None, next=None, page_title=title, canonical_path=base, description=desc,
                jsonld=Markup(_jsonld(schema, base))).encode()
    else:
        qparts = {s["id"]: story.question_parts(schema, s) for s in sections}
        page_count = (m.get("source_pdf") or {}).get("page_count")
        front = sections[0] if sections and not sections[0].get("heading") else None
        doclayout = story.document_layout(schema, {})
        files[base.lstrip("/") + "index.html"] = _ENV.get_template("report.html").render(
            **common, page_title=title, canonical_path=base, jsonld=Markup(_jsonld(schema, base)), description=desc,
            visuals={}, qparts=qparts, faq=story.is_faq(schema), front=front,
            first_q=next((s for s in sections if qparts[s["id"]]), None),
            doclayout=doclayout, doc_order=story.document_order(schema, doclayout),
            heading_ids=(hl := story.heading_like(schema)), heading_sub=story.heading_nested(schema, hl),
            index_links=story.index_links(schema, page_count)).encode()
    for k in [k for k in files if k.endswith(".html")]:
        files[k] = _with_emphasis_css(files[k], theme)
    if exports:
        files[base.lstrip("/") + "report.md"] = render_markdown(schema, base).encode()
        js, cs = figures_exports(schema, base)
        files[base.lstrip("/") + "figures.json"] = js.encode()
        files[base.lstrip("/") + "figures.csv"] = cs.encode()
    return files


def has_value(f: dict) -> bool:
    """A figure shown as <data value>: a number with a value. A dash or blank set for "nil"
    ("–" in a table cell or a title) has none, so it is text (a span), never an empty <data>."""
    return f["kind"] in ("number", "percent", "bps", "multiple") and f.get("value") not in (None, "")


def _runs_html(runs: list[dict], figures: dict) -> str:
    """Runs as inline HTML; figures keep their exact PDF string and data-fig."""
    out = []
    for r in runs:
        if "f" not in r:
            out.append(html.escape(r["t"]))
            continue
        f = figures[r["f"]]
        if f.get("sub"):                    # digits set lowered into a word ("tCO" + "2"): as printed, lowered;
            # the <sub> is the figure itself, so the word reads whole ("CO2"), never a word and a number
            out.append(f'<sub data-fig="{f["id"]}">{html.escape(f["raw"])}</sub>')
        elif has_value(f):
            out.append(f'<data value="{html.escape(str(f.get("value") or ""))}" data-fig="{f["id"]}">{html.escape(f["raw"])}</data>')
        elif f.get("sup"):                  # a note's reference number set raised: as printed, raised
            out.append(f'<sup class="fn-ref"><span data-fig="{f["id"]}">{html.escape(f["raw"])}</span></sup>')
        else:
            out.append(f'<span data-fig="{f["id"]}">{html.escape(f["raw"])}</span>')
    return "".join(out).strip()


def _plain_heading(s: dict) -> str:
    """Heading text without figure tokens — for places that can't carry figure markup
    (e.g. <title>, JSON-LD names)."""
    return story._WRAP_HYPHEN.sub("-", " ".join(r["t"].strip() for r in s["heading"] if "t" in r and r["t"].strip())).strip(" -–·,.:") \
        if s.get("heading") else ""


def _jsonld(schema: dict, base: str) -> str:
    m = schema["metadata"]
    type_label = REPORT_TYPE_LABEL[m["report_type"]]
    datasets = []
    for s in schema["sections"]:
        for b in s["blocks"]:
            if b["type"] == "table":
                name = _plain_heading(s) or SECTION_TYPE_LABEL.get(s["type"], "Table")
                datasets.append({
                    "@type": "Dataset", "name": f"{m['company']} {m['period_label']} {name}",
                    "description": f"Table from the {type_label} PDF, figures unchanged.",
                    "url": f"{ORIGIN_PLACEHOLDER}{base}#{b['id']}",
                    "isBasedOn": f"{ORIGIN_PLACEHOLDER}{base}source.pdf",
                    "distribution": [{"@type": "DataDownload", "encodingFormat": "text/csv",
                                      "contentUrl": f"{ORIGIN_PLACEHOLDER}{base}figures.csv"},
                                     {"@type": "DataDownload", "encodingFormat": "application/json",
                                      "contentUrl": f"{ORIGIN_PLACEHOLDER}{base}figures.json"}],
                })
    doc = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "Organization", "@id": f"{ORIGIN_PLACEHOLDER}/#org", "name": m["company"],
             "url": f"{ORIGIN_PLACEHOLDER}/"},
            {"@type": "Report", "@id": f"{ORIGIN_PLACEHOLDER}{base}#report",
             "name": f"{m['company']} {m['period_label']} {REPORT_TYPE_TITLE[m['report_type']]}",
             "url": f"{ORIGIN_PLACEHOLDER}{base}", "inLanguage": "en",
             "publisher": {"@id": f"{ORIGIN_PLACEHOLDER}/#org"}, "about": {"@id": f"{ORIGIN_PLACEHOLDER}/#org"},
             "isBasedOn": f"{ORIGIN_PLACEHOLDER}{base}source.pdf",
             "encoding": [{"@type": "MediaObject", "encodingFormat": "application/pdf",
                           "contentUrl": f"{ORIGIN_PLACEHOLDER}{base}source.pdf"}]},
            *datasets,
        ],
    }
    return json.dumps(doc, ensure_ascii=False).replace("</", "<\\/")


# ------------------------------------------------------------------ markdown / json / csv


def _md_runs(runs: list[dict], figures: dict) -> str:
    # (a note's reference number set raised stays raised: Markdown passes <sup> through)
    def fig(f: dict) -> str:
        return f"<sub>{f['raw']}</sub>" if f.get("sub") else f"<sup>{f['raw']}</sup>" if f.get("sup") else f["raw"]
    return "".join(fig(figures[r["f"]]) if "f" in r else r["t"] for r in runs).replace("|", "\\|")


def render_markdown(schema: dict, base: str) -> str:
    m = schema["metadata"]
    f = schema["figures"]
    type_label = REPORT_TYPE_LABEL[m["report_type"]]
    out = [f"# {m['company']}: {m['period_label']} {REPORT_TYPE_TITLE[m['report_type']]}", "",
           f"> The PDF filing is the official document: [original PDF]({ORIGIN_PLACEHOLDER}{base}source.pdf). "
           "Figures below are copied from it unchanged.", ""]
    for s in schema["sections"]:
        heading = _md_runs(s["heading"], f) or SECTION_TYPE_LABEL.get(s["type"], "Section")
        out += [f"## {heading}", ""]
        if s.get("subheading"):
            out += [_md_runs(s["subheading"], f), ""]
        for b in s["blocks"]:
            if b["type"] == "paragraph":
                out += [_md_runs(b["runs"], f), ""]
            elif b["type"] == "table":
                ncols = len(b["columns"])
                head = [""] + ([_md_runs(c["runs"], f).replace("\n", " ") for c in _expand(b["header_rows"][-1])]
                               if b["header_rows"] else [""] * ncols)
                head = (head + [""] * (ncols + 1))[: ncols + 1]
                grouped = bool(b.get("row_groups"))       # a column of row groups before the row names
                if grouped:
                    head, ncols = [""] + head, ncols + 1
                if b.get("caption"):
                    out += [f"_{_md_runs(b['caption'], f)}_", ""]
                out += [f"Unit: {UNIT_LABEL.get(b['unit'], b['unit'])}" + (f" · Currency: {b['currency']}" if b.get("currency") else ""), ""]
                out.append("| " + " | ".join(head) + " |")
                out.append("|" + "---|" * (ncols + 1))
                group = ""
                for r in b["rows"]:
                    cells = [_md_runs(c["runs"], f) for c in r["cells"]]
                    if r.get("group"):
                        group = _md_runs(r["group"]["runs"], f)
                    lead = ([group if r.get("group") or r.get("in_group") else ""] if grouped else [])
                    out.append("| " + " | ".join(lead + [_md_runs(r["label"], f)] + cells) + " |")
                out.append("")
            elif b["type"] == "stat":
                out += [f"**{_md_runs(b['label'], f)}:** {_md_runs(b['value'], f)}", ""]
            elif b["type"] == "chart":
                for ln in b.get("texts") or []:          # the words set on the chart or picture
                    out += [_md_runs(ln, f), ""]
                if b.get("stats"):
                    for t in b["stats"]:
                        chg = f" · {_md_runs(t['change'], f)}" if t.get("change") else ""
                        out += [f"**{_md_runs(t['label'], f)}:** {_md_runs(t['value'], f)}{chg}", ""]
                elif b.get("extracted") and b.get("points"):
                    # (only values the page names: schema_builder lists no value with a guessed name)
                    out += ["Chart data (from the chart's data labels):", "", "| Label | Value |", "|---|---|"]
                    for p in b["points"]:
                        out.append(f"| {_md_runs(p['label'], f)} | {_md_runs(p['value'], f)} |")
                    out.append("")
                elif not b.get("extracted") and not b.get("drawing"):
                    out += ["_Chart shown as an image in the PDF; values not reproduced._", ""]
    return "\n".join(out) + "\n"


def _expand(header_row: list[dict]) -> list[dict]:
    out = []
    for c in header_row:
        out.extend([c] * max(1, c.get("colspan", 1)))
    return out


EXPORT_KINDS = ("number", "percent", "bps", "multiple", "nil", "date")
CSV_FIELDS = ["id", "section", "table_id", "row_label", "col_label", "period", "raw", "value", "kind", "unit",
              "currency", "source_page", "source_bbox", "method", "confidence"]


def figures_exports(schema: dict, base: str) -> tuple[str, str]:
    m = schema["metadata"]
    sections = {s["id"]: s for s in schema["sections"]}
    rows = []
    for f in schema["figures"].values():
        if f.get("status") != "active" or f["kind"] not in EXPORT_KINDS or f.get("role") not in ("cell", "text", "chart_label"):
            continue
        sec = sections.get(f["section_id"])
        rows.append({
            "id": f["id"], "section": sec["slug"] if sec else None, "table_id": f.get("table_id"),
            "row_label": f.get("row_label"), "col_label": f.get("col_label"),
            "period": (f.get("period") or {}).get("raw"), "raw": f["raw"],
            "value": f.get("value") if f["kind"] != "date" else f.get("iso"), "kind": f["kind"],
            "unit": f.get("unit"), "currency": f.get("currency"), "source_page": f["source"]["page"],
            "source_bbox": f["source"]["bbox"], "method": f["method"], "confidence": f["confidence"],
        })
    js = json.dumps({
        "report": {"company": m["company"], "report_type": m["report_type"], "fiscal_year": m["fiscal_year"],
                   "period": m["period"], "period_label": m["period_label"], "currency": m["currency"],
                   "reporting_unit": m["reporting_unit"]},
        "source_pdf": {"url": f"{ORIGIN_PLACEHOLDER}{base}source.pdf", "sha256": m["source_pdf"]["sha256"]},
        "note": "raw = exactly as printed in the PDF; value = normalised decimal string. The PDF is the official source.",
        "figures": rows,
    }, ensure_ascii=False, indent=1)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_FIELDS)
    w.writeheader()
    for r in rows:
        w.writerow({**r, "source_bbox": " ".join(str(x) for x in r["source_bbox"])})
    return js, buf.getvalue()


# ------------------------------------------------------------------ tenant site index


def _site_index_common(company: str, theme: dict, disclaimer: str | None, logo_src: str | None,
                       extra_css: str = "") -> dict:
    return dict(theme=theme, css=Markup(page_css(theme) + extra_css), company=company, origin=ORIGIN_PLACEHOLDER,
                disclaimer_html=Markup(disclaimer_html(disclaimer)), logo_src=logo_src, pdf_href=None,
                powered_by=powered_by_html(theme),
                fonts_href=theming.google_fonts_href(theme), alternates=None, downloads=None, jsonld=None,
                m={"company": company})


# A report's previews show the archive as it will read once the report is published: the report
# marked in its place, a way back to it, and a line when nothing else has been published yet.
PREVIEW_ARCHIVE_CSS = (".archive-back{margin:0 0 .8em}.archive-back a{font-weight:600}"
                       ".archive-note{display:block;margin-top:4px;color:var(--c-muted);font-weight:400;font-size:.88em}"
                       ".archive-more{color:var(--c-muted)}")


def preview_archive_page(archive: dict, *, theme: dict, disclaimer: str | None, logo_src: str | None,
                         back_href: str) -> str:
    """The archive page for a report's preview (see reports.preview_archive): the live site's
    archive page, with this report marked and a link back to it."""
    company = archive["company"]
    return _ENV.get_template("index.html").render(
        **_site_index_common(company, theme, disclaimer, logo_src, PREVIEW_ARCHIVE_CSS),
        heading=f"{company}: report archive", latest=None, reports=archive["reports"], back_href=back_href,
        more_note=archive["more_note"], page_title=f"Report archive \u00b7 {company}",
        description=f"All reports published by {company}.", canonical_path="/archive/")


def preview_archive_overlay(archive: dict, *, theme: dict) -> str:
    """The same archive, for the design preview, which runs no scripts: a section of the previewed
    page, placed before its footer, that the Archive link (#ppdf-archive) shows in place of the
    report — between the site's header and footer, as on the real archive page, with the header
    kept in view — and "Back to the report" or "Latest results" (#) hides again."""
    page = preview_archive_page(archive, theme=theme, disclaimer=None, logo_src=None, back_href="#")
    body = page.split('<main id="main">', 1)[1].rsplit("</main>", 1)[0]       # base.html's <main>
    return ("<style>" + PREVIEW_ARCHIVE_CSS + ".ppdf-archive{display:none;scroll-margin-top:100vh}.ppdf-archive:target{display:block}"
            "body:has(.ppdf-archive:target) main{display:none}</style>"
            f'<section id="ppdf-archive" class="ppdf-archive" aria-label="Archive">{body}</section>')


def render_site_index(company: str, reports: list[dict], *, theme: dict, disclaimer: str | None,
                      robots_policy: str, logo_src: str | None = None) -> dict[str, bytes]:
    """Tenant-level pages: home, /archive/, /latest/ (served dynamically), sitemap,
    robots.txt, llms.txt. `reports` = live reports, newest first, each
    {path, period_label, type_label, sections: [slug...], lastmod}."""
    common = _site_index_common(company, theme, disclaimer, logo_src)
    for r in reports:
        r["path"] = f"{ORIGIN_PLACEHOLDER}{r['base']}"
    latest = reports[0] if reports else None
    files = {
        "index.html": _ENV.get_template("index.html").render(
            **common, heading=company, latest=latest, reports=reports, page_title=f"{company} · Investor reports",
            description=f"Reports published by {company}, readable on the web with figures taken unchanged from the PDF.",
            canonical_path="/").encode(),
        "archive/index.html": _ENV.get_template("index.html").render(
            **common, heading=f"{company}: report archive", latest=None, reports=reports,
            page_title=f"Report archive · {company}", description=f"All reports published by {company}.",
            canonical_path="/archive/").encode(),
        "sitemap.xml": _sitemap(reports).encode(),
        "robots.txt": robots_txt(robots_policy).encode(),
        "llms.txt": _llms_txt(company, reports).encode(),
    }
    return files


def _sitemap(reports: list[dict]) -> str:
    """The site's web pages. The home, latest and archive pages change whenever a report is
    published, so they carry the newest date. A report's Markdown copy (report.md) is listed in
    llms.txt for AI tools, not here: it is the same text as the report's page."""
    newest = max((r["lastmod"] for r in reports if r.get("lastmod")), default=None)
    urls = [("/", newest), ("/latest/", newest), ("/archive/", newest)]
    for r in reports:
        urls.append((r["base"], r["lastmod"]))
        if r.get("has_landing"):
            urls.append((f"{r['base']}overview/", r["lastmod"]))
        for sp in r.get("section_pages") or []:          # a split report's per-section pages
            urls.append((sp, r["lastmod"]))
    body = "".join(
        f"<url><loc>{ORIGIN_PLACEHOLDER}{html.escape(u)}</loc>{f'<lastmod>{lm}</lastmod>' if lm else ''}</url>"
        for u, lm in urls)
    return f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>\n'


def _llms_txt(company: str, reports: list[dict]) -> str:
    lines = [f"# {company}", "",
             f"> Investor reports from {company}. Each report page is a readable companion to the official PDF; "
             "every figure is copied unchanged from the PDF and each page links to it.", "", "## Reports", ""]
    for r in reports:
        lines.append(f"- [{r['period_label']} {r['type_label']}]({ORIGIN_PLACEHOLDER}{r['base']}): "
                     f"Markdown: {ORIGIN_PLACEHOLDER}{r['base']}report.md · Figures: {ORIGIN_PLACEHOLDER}{r['base']}figures.json")
    lines += ["", "## Optional", "", f"- [Archive]({ORIGIN_PLACEHOLDER}/archive/)",
              f"- [Sitemap]({ORIGIN_PLACEHOLDER}/sitemap.xml)"]
    return "\n".join(lines) + "\n"


# PLAN D9 presets. Retrieval/answer bots vs training crawlers.
AI_TRAINING_BOTS = ["GPTBot", "ClaudeBot", "CCBot", "Google-Extended", "Applebot-Extended", "Bytespider",
                    "meta-externalagent", "Amazonbot", "cohere-training-data-crawler"]
AI_ANSWER_BOTS = ["OAI-SearchBot", "ChatGPT-User", "Claude-SearchBot", "Claude-User", "PerplexityBot",
                  "Perplexity-User", "DuckAssistBot", "MistralAI-User"]


def robots_txt(policy: str, *, preview: bool = False) -> str:
    if preview:
        return "User-agent: *\nDisallow: /\n"
    sm = f"Sitemap: {ORIGIN_PLACEHOLDER}/sitemap.xml\n"
    if policy == "allow_all":
        return "User-agent: *\nAllow: /\n\n" + sm
    blocked = AI_TRAINING_BOTS if policy == "search_and_answer" else AI_TRAINING_BOTS + AI_ANSWER_BOTS
    rules = "".join(f"User-agent: {b}\nDisallow: /\n\n" for b in blocked)
    return rules + "User-agent: *\nAllow: /\n\n" + sm


CONTENT_TYPES = ((".html", "text/html; charset=utf-8"), (".md", "text/markdown; charset=utf-8"),
                 (".json", "application/json"), (".csv", "text/csv; charset=utf-8"), (".xml", "application/xml"),
                 (".txt", "text/plain; charset=utf-8"), (".png", "image/png"), (".webp", "image/webp"),
                 (".jpg", "image/jpeg"), (".jpeg", "image/jpeg"),
                 (".woff2", "font/woff2"), (".pdf", "application/pdf"))


def content_type(name: str) -> str:
    return next((ct for ext, ct in CONTENT_TYPES if name.endswith(ext)), "application/octet-stream")


def bundle_sha256(files: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for k in sorted(files):
        h.update(k.encode() + b"\0" + hashlib.sha256(files[k]).digest())
    return h.hexdigest()


def render_report_v2(doc: dict, **kw) -> dict[str, bytes]:
    """The v2 web edition of a v2 report document (sections of typed blocks, charts as data):
    see site_v2.render_report_v2."""
    from app.render import site_v2
    return site_v2.render_report_v2(doc, **kw)

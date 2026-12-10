"""Charts drawn as SVG from a v2 chart block's own data — never a cropped picture.

A chart block (v2 report document, see ~/Desktop/pp/v2/SPEC.md) gives its kind, title, unit,
series and points; every point's value is a figure (its exact printed string, `raw`, and its
normalised `value`). This module turns that into:

  - an inline <svg> (role="img", <title> and <desc> from the chart's own title and values) whose
    bar lengths, slice angles and line heights come from the figures' values, and whose every
    value label is the figure's printed string, unchanged;
  - the legend and the values table the template prints beside it (for crawlers, screen readers
    and anyone who wants the numbers).

Nothing is invented: no axis ticks or gridline numbers (they would be numbers the PDF doesn't
print), no totals, no percentages of a pie. Labels come from the data.

Layout. The SVG has no viewBox: it is as wide as its column (width="100%") and a fixed number of
pixels high, horizontal positions are percentages of its width and vertical ones pixels. So the
geometry stretches with the column while the text stays the same, readable size on a phone and on
a desktop. Lines and areas sit in a nested, stretched layer (preserveAspectRatio="none", strokes
that don't scale); markers and text stay in the outer layer so they never distort. Text is laid
out (wrapped, shrunk or turned) for the narrowest column a chart is shown in (MIN_W).

Colours are the theme's, through CSS variables (site_v2.V2_CSS: --ch-0 … --ch-7 built from
--c-primary and --c-secondary): a mark carries a class (s0 … s7), never a colour of its own.
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass, field

from markupsafe import Markup

# The kinds drawn from data. The rare kinds (map, pyramid, funnel, waterfall, scatter, other_chart)
# are shown as the PDF's own picture of the chart (when there is one) and the values table.
DRAWN_KINDS = ("bar_vertical", "bar_horizontal", "bar_grouped", "bar_stacked", "line", "area", "pie", "donut",
               "combo_bar_line")
KIND_NAME = {"bar_vertical": "Bar chart", "bar_horizontal": "Horizontal bar chart", "bar_grouped": "Grouped bar chart",
             "bar_stacked": "Stacked bar chart", "line": "Line chart", "area": "Area chart", "pie": "Pie chart",
             "donut": "Donut chart", "combo_bar_line": "Bar and line chart", "waterfall": "Waterfall chart",
             "scatter": "Scatter chart", "map": "Map", "pyramid": "Pyramid chart", "funnel": "Funnel chart",
             "other_chart": "Chart"}

SLOTS = 8                 # series colours (site_v2.V2_CSS --ch-0 … --ch-7), in a fixed order
MIN_W = 340               # px: the narrowest column a chart is shown in (a phone, less its gutters)
FONT = 12                 # px: value and category labels
SMALL = 10                # px: value labels where 12px ones would run into their neighbours
CHAR = 0.58               # average glyph width, in em, used to estimate a label's width
LINE_H = 14               # px between wrapped label lines
PLOT_H = 200              # px: the height of a bar or line plot
LINE_PANEL_H = 84         # px: the line panel over the bars of a bar-and-line chart
ROW_BAR = 16              # px: one bar of a horizontal bar chart
PIE_R = 92                # px: a pie's largest radius
NARROW = 560              # px: a column up to this wide is narrow (site_v2.V2_CSS's container query)
LABEL_GAP = 4             # px kept clear between two value labels side by side


# ------------------------------------------------------------------ the chart's data


def plain(runs, figures: dict) -> str:
    """Runs as plain text, each figure as printed."""
    if runs is None:
        return ""
    if isinstance(runs, str):
        return " ".join(runs.split())
    out = []
    for r in runs:
        if "f" in r:
            f = figures.get(r["f"])
            out.append(f["raw"] if f else "")
        else:
            out.append(r.get("t", ""))
    return " ".join("".join(out).split())


def as_runs(x) -> list[dict]:
    """The runs of a label: runs; an element {"runs", "ids"} (text from the PDF's pieces); an entry
    the model read off the picture {"name", "model_runs"}; or (leniently) a plain string."""
    if x is None:
        return []
    if isinstance(x, str):
        return [{"t": x}] if x else []
    if isinstance(x, dict):
        for k in ("runs", "model_runs"):
            if x.get(k):
                return list(x[k])
        return as_runs(x.get("name"))
    return list(x)


@dataclass
class Cell:
    raw: str                    # the value exactly as printed
    num: float | None           # its normalised value (None: a dash, a word, nothing to draw)
    picture: bool               # read from the chart's picture, not printed as text in the PDF
    runs: list = field(default_factory=list)
    fid: str | None = None      # the figure printing it, when its runs are that one figure


def wordy(text: str) -> str:
    """Text with every word holding a digit left out: for places that can't mark a number as the
    document's figure (an SVG <title> or <desc>, alt text, a description)."""
    return " ".join(w for w in str(text or "").split() if not any(ch.isdigit() for ch in w))


@dataclass
class Model:
    kind: str
    title: str
    unit: str
    cats: list[dict]            # [{"name": plain, "runs": runs}] in the order the points give them
    series: list[dict]          # [{"name": plain, "runs": runs, "kind": "bar" | "line"}]
    cells: dict                 # (category index, series index) -> Cell

    def nums(self, sis=None) -> list[float]:
        return [c.num for (ci, si), c in self.cells.items() if c.num is not None and (sis is None or si in sis)]


def _value(runs, figures: dict) -> tuple[str, float | None]:
    raw = plain(runs, figures)
    for r in runs or []:
        f = figures.get(r["f"]) if isinstance(r, dict) and "f" in r else None
        if f and f.get("value") not in (None, ""):
            try:
                return raw, float(f["value"])
            except (TypeError, ValueError):
                pass
    return raw, None


def _fig_map(runs, figures: dict) -> dict:
    """{printed string: figure id} of a label's figures."""
    return {figures[r["f"]]["raw"]: r["f"] for r in runs or [] if isinstance(r, dict) and "f" in r and r["f"] in figures}


def _num(raw: str) -> float | None:
    try:
        v = raw.replace(",", "").replace("−", "-").strip().rstrip("%")
        neg = v.startswith("(") and v.endswith(")")
        v = float(v.strip("()"))
        return -v if neg else v
    except ValueError:
        return None


def model(b: dict, figures: dict) -> Model:
    """The chart block as categories x series of printed values.

    A point names its category by index into `categories` ("category") or by its label ("label"),
    its series by index into `series` or by name; its value is its figure ("figure": the value
    exactly as printed), else its value runs, else (leniently) its printed string."""
    kind = b.get("chart_kind") or "other_chart"
    series = []
    for s in b.get("series") or []:
        sk = (s.get("kind") if isinstance(s, dict) else None) or "bar"
        series.append({"runs": as_runs(s), "name": plain(as_runs(s), figures), "kind": sk, "figs": _fig_map(as_runs(s), figures)})
    if kind == "combo_bar_line" and len(series) > 1 and not any(s["kind"] == "line" for s in series):
        # (a bar-and-line chart that doesn't say which series is the line: the last one, as drawn
        # over the bars in a legend's usual order)
        series[-1]["kind"] = "line"
    by_name = {s["name"]: i for i, s in enumerate(series)}
    cats: list[dict] = [{"name": plain(as_runs(c), figures), "runs": as_runs(c), "figs": _fig_map(as_runs(c), figures)}
                        for c in b.get("categories") or []]
    at: dict[str, int] = {c["name"]: i for i, c in enumerate(cats)}
    cells: dict = {}
    for p in b.get("points") or []:
        ci = p.get("category")
        if not isinstance(ci, int) or isinstance(ci, bool) or not 0 <= ci < len(cats):
            lab = as_runs(p.get("label"))
            name = plain(lab, figures)
            if name not in at:
                at[name] = len(cats)
                cats.append({"name": name, "runs": lab, "figs": _fig_map(lab, figures)})
            ci = at[name]
        si = p.get("series")
        if isinstance(si, bool) or si is None:
            si = 0
            if (ci, si) in cells and not any(s["name"] for s in series):
                # (a second value where the chart names no series: never one value over another —
                # a point with no category name is the next point along, its own row; a named
                # category's next value is its next series, as a bar and a line read without names)
                if not cats[ci]["name"]:
                    cats.append({"name": "", "runs": [], "figs": {}})
                    ci = len(cats) - 1
                else:
                    while (ci, si) in cells:
                        si += 1
        elif not isinstance(si, int):
            key = plain(as_runs(si), figures)
            if key not in by_name:
                by_name[key] = len(series)
                series.append({"runs": as_runs(si), "name": key, "kind": "bar", "figs": _fig_map(as_runs(si), figures)})
            si = by_name[key]
        while si >= len(series):
            series.append({"runs": [], "name": "", "kind": "bar", "figs": {}})
        f = figures.get(p["figure"]) if p.get("figure") else None
        val = p.get("value")
        if f:
            vruns = [{"f": p["figure"]}]
            raw = f["raw"]
            num = None
            if f.get("value") not in (None, ""):
                try:
                    num = float(f["value"])
                except (TypeError, ValueError):
                    num = None
        elif isinstance(val, list):
            vruns = list(val)
            raw, num = _value(vruns, figures)
        else:
            vruns = as_runs(p.get("runs") or p.get("model_runs") or (str(val) if val not in (None, "") else None))
            raw, num = _value(vruns, figures)
            if num is None and vruns and not any("f" in r for r in vruns):
                num = _num(raw)
        one = [r["f"] for r in vruns if "f" in r]
        fid = one[0] if len(one) == 1 and figures.get(one[0], {}).get("raw") == raw else None
        cells[(ci, si)] = Cell(raw, num, (p.get("source") or "text_layer") == "picture", vruns, fid)
    if not series:
        series = [{"runs": [], "name": "", "kind": "bar", "figs": {}}]
    return Model(kind, plain(as_runs(b.get("title")), figures), plain(as_runs(b.get("unit")), figures),
                 cats, series, cells)


# ------------------------------------------------------------------ SVG helpers


def _e(s: str) -> str:
    return html.escape(s, quote=True)


def _p(x: float) -> str:
    """A percentage of the chart's width."""
    return f"{x:.3f}".rstrip("0").rstrip(".") + "%"


def _n(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".") or "0"


def text_w(s: str, size: float = FONT) -> float:
    return len(s) * size * CHAR


def wrap(s: str, width_px: float, size: float = FONT, max_lines: int = 3) -> list[str]:
    """A label's words in lines of at most width_px (estimated); never cut, never dropped: a
    word longer than the line stands on its own line, and past max_lines the rest joins the last."""
    per = max(3, int(width_px // (size * CHAR)))
    lines: list[str] = []
    cur = ""
    for w in [x for x in s.split(" ") if x]:   # (only plain spaces part words: a figure's own stay)
        if not cur:
            cur = w
        elif len(cur) + 1 + len(w) <= per:
            cur += " " + w
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[: max_lines - 1] + [" ".join(lines[max_lines - 1:])]
    return lines or [""]


def _marked(line: str, figs: dict | None) -> str:
    """A label's line with each of its figures (a word, or words: "Q2 FY25") marked as that figure."""
    line = line.replace(NBSP, " ")
    if not figs:
        return _e(line)
    spans: list[tuple[int, int, str]] = []
    for raw, fid in sorted(figs.items(), key=lambda kv: -len(kv[0])):
        at = line.find(raw)
        while at >= 0:
            end = at + len(raw)
            free = not any(a < end and at < b for a, b, _ in spans)
            edge = (at == 0 or not line[at - 1].isalnum()) and (end == len(line) or not line[end].isalnum())
            if free and edge:
                spans.append((at, end, fid))
            at = line.find(raw, at + 1)
    out, at = [], 0
    for a, b, fid in sorted(spans):
        out.append(_e(line[at:a]) + f'<tspan data-fig="{_e(fid)}">{_e(line[a:b])}</tspan>')
        at = b
    return "".join(out) + _e(line[at:])


NBSP = "\u00a0"


def _unbroken(name: str, figs: dict | None) -> str:
    """A label with each figure of several words held together, so wrapping never parts it."""
    for raw in sorted(figs or {}, key=len, reverse=True):
        if " " in raw:
            name = name.replace(raw, raw.replace(" ", NBSP))
    return name


def _lines_text(lines: list[str], x: str, y: float, cls: str, anchor: str = "middle", figs: dict | None = None) -> str:
    if len(lines) == 1:
        return f'<text class="{cls}" x="{x}" y="{_n(y)}" text-anchor="{anchor}">{_marked(lines[0], figs)}</text>'
    spans = "".join(f'<tspan x="{x}" dy="{0 if i == 0 else LINE_H}">{_marked(t, figs)}</tspan>' for i, t in enumerate(lines))
    return f'<text class="{cls}" x="{x}" y="{_n(y)}" text-anchor="{anchor}">{spans}</text>'


def _val_cls(c: Cell, extra: str = "") -> str:
    return "val" + (" pic" if c.picture else "") + (f" {extra}" if extra else "")


def _fa(c: Cell) -> str:
    """A value label's figure: data-fig (its text is exactly the figure's printed string)."""
    return f' data-fig="{_e(c.fid)}"' if c.fid else ""


def _tip(m: Model, ci: int, si: int, c: Cell) -> str:
    """(No tooltip: a number in an SVG <title> can't be marked as the document's figure; the value
    is printed on the chart and in its table.)"""
    return ""


def _scale(lo: float, hi: float, top: float, height: float):
    lo, hi = min(lo, 0.0), max(hi, 0.0)
    if hi == lo:
        hi = lo + 1.0
    return lambda v: top + (hi - v) / (hi - lo) * height


# ------------------------------------------------------------------ bars (vertical), lines, areas


def _value_label_fit(raws: list[str], bw: float) -> str:
    """How value labels sit over bars bw% of the chart's width: "fit" (12px everywhere), "small"
    (12px, 10px in a narrow column), "both" (12px across in a wide column, turned along the bar in a
    narrow one) or "turned" (always turned). Narrow = a column up to NARROW px (site_v2.V2_CSS)."""
    widest = max((len(r) for r in raws), default=0)
    need = lambda size: widest * size * CHAR + LABEL_GAP  # noqa: E731
    if need(FONT) <= MIN_W * bw / 100:
        return "fit"
    wide_ok = need(FONT) <= NARROW * bw / 100
    if need(SMALL) <= MIN_W * bw / 100:
        return "small" if wide_ok else "turned"
    return "both" if wide_ok else "turned"


def _category_axis(m: Model, slot: float, y: float) -> tuple[list[str], float]:
    """Category labels under the plot, centred under their slots and wrapped to the slot's width
    in the narrowest column: at 12px, 10px in a narrow column when that is what fits ("sm"), or
    turned 40° when even a 10px word is wider than its slot there."""
    slot_px = MIN_W * slot / 100 - 4
    words = [w for c in m.cats for w in c["name"].split()]
    size = FONT if all(text_w(w) <= slot_px for w in words) else SMALL
    turned = any(text_w(w, SMALL) > slot_px for w in words)
    out = []
    if turned:
        longest = max((text_w(c["name"]) for c in m.cats), default=0)
        for ci, c in enumerate(m.cats):
            x = 1 + slot * (ci + 0.5)
            out.append(f'<svg x="{_p(x)}" y="{_n(y)}" overflow="visible"><text class="cat" transform="rotate(-40)" '
                       f'text-anchor="end" dy=".7em">{_marked(c["name"], c.get("figs"))}</text></svg>')
        return out, longest * 0.66 + 14
    nl = 1
    for ci, c in enumerate(m.cats):
        lines = wrap(_unbroken(c["name"], c.get("figs")), slot_px, size)
        nl = max(nl, len(lines))
        out.append(_lines_text(lines, _p(1 + slot * (ci + 0.5)), y + FONT, "cat sm" if size == SMALL else "cat", figs=c.get("figs")))
    return out, nl * LINE_H + 6


def _line_marks(m: Model, sis: list[int], x_of, y_of, height: float, area: bool, label_all: bool) -> tuple[list[str], list[str]]:
    """(stretched-layer paths, outer-layer markers and labels) for the line series `sis`."""
    paths, marks = [], []
    for si in sis:
        pts = [(ci, m.cells.get((ci, si))) for ci in range(len(m.cats))]
        pts = [(ci, c) for ci, c in pts if c is not None and c.num is not None]
        if not pts:
            continue
        slot = si % SLOTS
        # a gap in the series (a category with no value) breaks the line
        runs_: list[list[tuple[int, Cell]]] = [[]]
        for k, (ci, c) in enumerate(pts):
            if k and ci != pts[k - 1][0] + 1:
                runs_.append([])
            runs_[-1].append((ci, c))
        for seg in runs_:
            d = " ".join(f"{'M' if k == 0 else 'L'}{_n(x_of(ci) * 10)},{_n(y_of(c.num))}" for k, (ci, c) in enumerate(seg))
            if area:
                z = y_of(0.0)
                a = f"M{_n(x_of(seg[0][0]) * 10)},{_n(z)} " + d.replace("M", "L", 1) + f" L{_n(x_of(seg[-1][0]) * 10)},{_n(z)} Z"
                paths.append(f'<path class="ar s{slot}" d="{a}"/>')
            if len(seg) > 1:
                paths.append(f'<path class="ln s{slot}" d="{d}" vector-effect="non-scaling-stroke"/>')
        for k, (ci, c) in enumerate(pts):
            x, y = x_of(ci), y_of(c.num)
            marks.append(f'<circle class="mk s{slot}" cx="{_p(x)}" cy="{_n(y)}" r="4">{_tip(m, ci, si, c)}</circle>')
            if label_all or k == len(pts) - 1:
                below = c.num < 0
                marks.append(f'<text class="{_val_cls(c)}"{_fa(c)} x="{_p(x)}" y="{_n(y + 16 if below else y - 9)}" '
                             f'text-anchor="middle">{_e(c.raw)}</text>')
    return paths, marks


def _columns(m: Model, uid: str) -> tuple[list[str], float]:
    """Vertical bars (single, grouped, stacked) with, for a bar-and-line chart, the line series in
    a panel of their own over the bars (each panel its own scale: never two scales on one plot)."""
    kind = m.kind
    C = max(1, len(m.cats))
    slot = 98.0 / C
    line_sis = [i for i, s in enumerate(m.series) if s["kind"] == "line"] if kind == "combo_bar_line" else []
    if kind in ("line", "area"):
        line_sis = list(range(len(m.series)))
    bar_sis = [i for i in range(len(m.series)) if i not in line_sis]
    stacked = kind == "bar_stacked"
    nb = 1 if stacked else max(1, len(bar_sis))
    group = slot * (0.6 if nb == 1 else 0.8)
    bw = group / nb
    body: list[str] = []
    y = 0.0
    labels_all = len(line_sis) <= 2 and C <= 12

    if line_sis:
        lv = m.nums(set(line_sis))
        panel = LINE_PANEL_H if bar_sis else PLOT_H
        top = 22.0
        if lv:
            lo, hi = min(lv), max(lv)
            if bar_sis:
                # (a line in its own panel over the bars is scaled to its own range, not from zero:
                # its shape is what the panel shows; the values are printed at its points)
                span = (hi - lo) or abs(hi) or 1.0
                y_of = lambda v: top + (hi - v) / span * panel  # noqa: E731
            else:
                y_of = _scale(lo, hi, top, panel)
            x_of = lambda ci: 1 + slot * (ci + 0.5)  # noqa: E731
            neg_pad = 18 if (not bar_sis and min(lv) < 0) else 0
            h = top + panel + 12 + neg_pad
            paths, marks = _line_marks(m, line_sis, x_of, y_of, h, kind == "area", labels_all)
            if not bar_sis:
                z = y_of(0.0)
                body.append(f'<line class="base" x1="1%" x2="99%" y1="{_n(z)}" y2="{_n(z)}"/>')
            body.append(f'<svg class="layer" x="0" y="0" width="100%" height="{_n(h)}" viewBox="0 0 1000 {_n(h)}" '
                        f'preserveAspectRatio="none">{"".join(paths)}</svg>')
            body += marks
            y = h
        if bar_sis:
            body.append(f'<line class="sep" x1="1%" x2="99%" y1="{_n(y + 4)}" y2="{_n(y + 4)}"/>')
            y += 10

    if bar_sis:
        cells = {k: c for k, c in m.cells.items() if k[1] in bar_sis and c.num is not None}
        if stacked:
            ups = [sum(c.num for (ci, si), c in cells.items() if ci == k and c.num > 0) for k in range(C)]
            downs = [sum(c.num for (ci, si), c in cells.items() if ci == k and c.num < 0) for k in range(C)]
            hi, lo = max(ups + [0.0]), min(downs + [0.0])
        else:
            vals = [c.num for c in cells.values()]
            hi, lo = max(vals + [0.0]), min(vals + [0.0])
        fit = "fit" if stacked else _value_label_fit([c.raw for c in cells.values()], bw)
        turned = fit in ("both", "turned")
        size = FONT if fit == "fit" else SMALL
        tall = lambda sel: max((text_w(c.raw, SMALL) for c in cells.values() if sel(c)), default=0) + 8  # noqa: E731
        top = y + max(FONT + 10, tall(lambda c: c.num >= 0) if turned else 0)
        bottom_pad = 0.0
        if lo < 0:
            bottom_pad = max(FONT + 8, tall(lambda c: c.num < 0) if turned else 0)
        y_of = _scale(lo, hi, top, PLOT_H)
        z = y_of(0.0)
        acc_up = [0.0] * C
        acc_dn = [0.0] * C
        for (ci, si), c in sorted(cells.items(), key=lambda kv: (kv[0][0], bar_sis.index(kv[0][1]))):
            k = 0 if stacked else bar_sis.index(si)
            x = 1 + slot * ci + (slot - group) / 2 + bw * k
            if stacked:
                base = acc_up[ci] if c.num >= 0 else acc_dn[ci]
                end = base + c.num
                if c.num >= 0:
                    acc_up[ci] = end
                else:
                    acc_dn[ci] = end
                y0, y1 = sorted((y_of(base), y_of(end)))
            else:
                y0, y1 = sorted((y_of(c.num), z))
            h = max(y1 - y0, 0.75)
            if y1 - y0 < 0.75 and c.num <= 0:
                y0 = z
            slot_c = (si if len(bar_sis) > 1 else bar_sis[0]) % SLOTS
            body.append(f'<rect class="bar s{slot_c}" x="{_p(x)}" y="{_n(y0)}" width="{_p(bw)}" height="{_n(h)}" rx="2">'
                        f'{_tip(m, ci, si, c)}</rect>')
            cx = x + bw / 2
            if stacked:
                if h >= size + 4:
                    body.append(f'<text class="{_val_cls(c, f"in k{slot_c}")}"{_fa(c)} x="{_p(cx)}" y="{_n((y0 + y1) / 2 + size * 0.35)}" '
                                f'text-anchor="middle">{_e(c.raw)}</text>')
                continue
            vcls = _val_cls(c)
            if fit in ("fit", "small", "both"):
                ty = y0 - 5 if c.num >= 0 else y1 + FONT + 3
                body.append(f'<text class="{vcls}{" sm" if fit == "small" else " wd" if fit == "both" else ""}"{_fa(c)} '
                            f'x="{_p(cx)}" y="{_n(ty)}" text-anchor="middle">{_e(c.raw)}</text>')
            if turned:
                # (a narrow column: the value turned along its bar, over its end)
                up = c.num >= 0
                body.append(f'<svg class="{"tn" if fit == "both" else "tu"}" x="{_p(cx)}" y="{_n(y0 - 4 if up else y1 + 4)}" '
                            f'overflow="visible"><text class="{vcls}"{_fa(c)} transform="rotate(-90)" text-anchor="{"start" if up else "end"}" '
                            f'dy=".35em" style="font-size:{SMALL}px">{_e(c.raw)}</text></svg>')
        if stacked:
            # a segment too short for its value inside it has the value in the table and its tooltip
            pass
        body.append(f'<line class="base" x1="1%" x2="99%" y1="{_n(z)}" y2="{_n(z)}"/>')
        y = top + PLOT_H + bottom_pad
    elif line_sis:
        y += 4
    cats, h = _category_axis(m, slot, y + 4)
    body += cats
    return body, y + 4 + h


# ------------------------------------------------------------------ bars (horizontal)


def _rows(m: Model) -> tuple[list[str], float]:
    sis = list(range(len(m.series)))
    S = max(1, len(sis))
    cells = {k: c for k, c in m.cells.items() if c.num is not None}
    vals = [c.num for c in cells.values()]
    hi, lo = max(vals + [0.0]), min(vals + [0.0])
    if hi == lo:
        hi = lo + 1.0
    # the names column: as narrow as lets every name stand in two lines at most (at the narrowest
    # column), between a fifth and two fifths of the width
    lab_w = 20.0
    while lab_w < 40 and any(len(wrap(c["name"], MIN_W * lab_w / 100 - 4, FONT, 99)) > 2 for c in m.cats):
        lab_w += 2
    pos_room = max((text_w(c.raw) for c in cells.values() if c.num >= 0), default=0) + 8
    neg_room = max((text_w(c.raw) for c in cells.values() if c.num < 0), default=0) + 8 if lo < 0 else 0
    a0 = lab_w + 2 + 100 * neg_room / MIN_W
    a1 = 100 - 100 * pos_room / MIN_W
    if a1 - a0 < 20:                                         # (very long values: give the bars a fair share)
        a1 = a0 + 20
    x_of = lambda v: a0 + (v - lo) / (hi - lo) * (a1 - a0)  # noqa: E731
    zx = x_of(0.0)
    body: list[str] = []
    y = 6.0
    for ci, c in enumerate(m.cats):
        lines = wrap(_unbroken(c["name"], c.get("figs")), MIN_W * lab_w / 100 - 4)
        row_h = max(S * (ROW_BAR + 3) + 8, len(lines) * LINE_H + 8)
        bars_h = S * (ROW_BAR + 3) - 3
        by = y + (row_h - bars_h) / 2
        ty = y + row_h / 2 - (len(lines) - 1) * LINE_H / 2 + FONT * 0.35
        body.append(_lines_text(lines, "0", ty, "cat", "start", figs=c.get("figs")))
        for k, si in enumerate(sis):
            cell = cells.get((ci, si))
            if cell is None:
                continue
            x0, x1 = sorted((x_of(cell.num), zx))
            yy = by + k * (ROW_BAR + 3)
            body.append(f'<rect class="bar s{si % SLOTS}" x="{_p(x0)}" y="{_n(yy)}" width="{_p(max(x1 - x0, 0.2))}" '
                        f'height="{ROW_BAR}" rx="2">{_tip(m, ci, si, cell)}</rect>')
            if cell.num >= 0:
                body.append(f'<svg x="{_p(x1)}" y="{_n(yy + ROW_BAR / 2)}" overflow="visible"><text class="{_val_cls(cell)}"{_fa(cell)} '
                            f'x="5" dy=".35em" text-anchor="start">{_e(cell.raw)}</text></svg>')
            else:
                body.append(f'<svg x="{_p(x0)}" y="{_n(yy + ROW_BAR / 2)}" overflow="visible"><text class="{_val_cls(cell)}"{_fa(cell)} '
                            f'x="-5" dy=".35em" text-anchor="end">{_e(cell.raw)}</text></svg>')
        y += row_h
    body.append(f'<line class="base" x1="{_p(zx)}" x2="{_p(zx)}" y1="2" y2="{_n(y)}"/>')
    return body, y + 6


# ------------------------------------------------------------------ pies and donuts


def _arc(r: float, ri: float, a0: float, a1: float) -> str:
    def pt(rad, a):
        return f"{_n(rad * math.sin(a))},{_n(-rad * math.cos(a))}"
    large = 1 if a1 - a0 > math.pi else 0
    if a1 - a0 >= 2 * math.pi - 1e-9:                        # one slice is the whole pie: two half arcs
        mid = a0 + math.pi
        if ri > 0:
            return (f"M{pt(r, a0)} A{_n(r)},{_n(r)} 0 1 1 {pt(r, mid)} A{_n(r)},{_n(r)} 0 1 1 {pt(r, a0)} Z "
                    f"M{pt(ri, a0)} A{_n(ri)},{_n(ri)} 0 1 0 {pt(ri, mid)} A{_n(ri)},{_n(ri)} 0 1 0 {pt(ri, a0)} Z")
        return f"M{pt(r, a0)} A{_n(r)},{_n(r)} 0 1 1 {pt(r, mid)} A{_n(r)},{_n(r)} 0 1 1 {pt(r, a0)} Z"
    if ri > 0:
        return (f"M{pt(r, a0)} A{_n(r)},{_n(r)} 0 {large} 1 {pt(r, a1)} L{pt(ri, a1)} "
                f"A{_n(ri)},{_n(ri)} 0 {large} 0 {pt(ri, a0)} Z")
    return f"M0,0 L{pt(r, a0)} A{_n(r)},{_n(r)} 0 {large} 1 {pt(r, a1)} Z"


def _pies(m: Model) -> tuple[list[str], float] | None:
    sis = [si for si in range(len(m.series)) if any(k[1] == si and c.num is not None and c.num > 0 for k, c in m.cells.items())]
    if not sis:
        return None
    n = len(sis)
    per_row = 1 if n == 1 else 2
    r = min(PIE_R, MIN_W / per_row / 2 - 46)
    if r < 56:                                              # too small side by side: one pie a row
        per_row, r = 1, PIE_R
    ri = r * 0.58 if m.kind == "donut" else 0.0
    body: list[str] = []
    named = any(m.series[si]["name"] for si in sis) and n > 1
    cell_h = 2 * r + 44 + (LINE_H + 4 if named else 0)
    rows = math.ceil(n / per_row)
    for k, si in enumerate(sis):
        row, col = divmod(k, per_row)
        cx = (col + 0.5) / per_row * 100
        cy = row * cell_h + r + 22
        slices = [(ci, m.cells[(ci, si)]) for ci in range(len(m.cats))
                  if (ci, si) in m.cells and m.cells[(ci, si)].num is not None and m.cells[(ci, si)].num > 0]
        total = sum(c.num for _, c in slices)
        parts, labels = [], []
        a = 0.0
        for ci, c in slices:
            sweep = 2 * math.pi * c.num / total
            parts.append(f'<path class="sl s{ci % SLOTS}" d="{_arc(r, ri, a, a + sweep)}">{_tip(m, ci, si, c)}</path>')
            mid = a + sweep / 2
            labels.append([mid, c])
            a += sweep
        # value labels outside the ring, each side kept apart (at least a line's height between)
        out = []
        for side in (1, -1):
            sl = sorted([lb for lb in labels if (math.sin(lb[0]) >= 0) == (side == 1)], key=lambda lb: -math.cos(lb[0]))
            last = -1e9
            for mid, c in sl:
                ly = -(r + 12) * math.cos(mid)
                ly = max(ly, last + LINE_H)
                last = ly
                lx = (r + 12) * math.sin(mid)
                ex, ey = (r + 2) * math.sin(mid), -(r + 2) * math.cos(mid)
                tx = lx + (6 if side == 1 else -6)
                out.append(f'<path class="lead" d="M{_n(ex)},{_n(ey)} L{_n(lx)},{_n(ly)} L{_n(tx - (2 if side == 1 else -2))},{_n(ly)}"/>')
                out.append(f'<text class="{_val_cls(c)}"{_fa(c)} x="{_n(tx)}" y="{_n(ly + FONT * 0.35)}" '
                           f'text-anchor="{"start" if side == 1 else "end"}">{_e(c.raw)}</text>')
        name = ""
        if named:
            name = (f'<text class="cat ser" x="0" y="{_n(r + 34)}" text-anchor="middle">{_marked(m.series[si]["name"], m.series[si].get("figs"))}</text>')
        body.append(f'<svg x="{_p(cx)}" y="{_n(cy)}" overflow="visible">{"".join(parts)}{"".join(out)}{name}</svg>')
    return body, rows * cell_h + 4


# ------------------------------------------------------------------ the chart


def describe(m: Model) -> str:
    """The chart in words for <desc>: its kind, title and categories, digit-free (a number there
    couldn't be marked as the document's figure); the values are printed on it and in its table."""
    kind = KIND_NAME.get(m.kind, "Chart")
    title = wordy(m.title)
    # (a name that loses a word to a number is left out whole: "2010-19 average" isn't "average")
    cats = [c["name"] for c in m.cats if c["name"] and wordy(c["name"]) == " ".join(c["name"].split())]
    series = [s["name"] for s in m.series if s["name"] and wordy(s["name"]) == " ".join(s["name"].split())]
    out = kind + (f": {title}" if title else "") + "."
    if series and len(m.series) > 1:
        out += " Series: " + ", ".join(series) + "."
    if cats:
        out += " " + ("Parts" if m.kind in ("pie", "donut") else "Categories") + ": " + ", ".join(cats) + "."
    out += " The values are in the table under the chart"
    if any(c.picture for c in m.cells.values()):
        out += "; those marked were read from the chart image"
    return out + "."


def chart_svg(b: dict, figures: dict, uid: str | None = None) -> Markup | None:
    """The chart drawn as SVG, or None when its kind isn't drawn or it has nothing to draw."""
    m = model(b, figures)
    if m.kind not in DRAWN_KINDS or not m.cats or not m.nums():
        return None
    uid = uid or str(b.get("id") or "chart")
    if m.kind in ("pie", "donut"):
        got = _pies(m)
        if got is None:
            return None
        body, h = got
    elif m.kind == "bar_horizontal":
        body, h = _rows(m)
    else:
        body, h = _columns(m, uid)
    title = wordy(m.title + (f" ({m.unit})" if m.unit and m.unit not in m.title else ""))
    axis_id = f" {_e(b['id'])}-axis" if b.get("axis_caption") else ""
    return Markup(
        f'<svg xmlns="http://www.w3.org/2000/svg" class="v2c v2c-{m.kind}" width="100%" height="{_n(h)}" role="img" '
        f'aria-labelledby="{_e(uid)}-t{axis_id} {_e(uid)}-d" focusable="false">'
        f'<title id="{_e(uid)}-t">{_e(title or KIND_NAME.get(m.kind, "Chart"))}</title>'
        f'<desc id="{_e(uid)}-d">{_e(describe(m))}</desc>'
        + "".join(body) + "</svg>")


def legend(b: dict, figures: dict) -> list[dict]:
    """[{"slot": n, "runs": runs, "line": bool}] for the HTML legend: the series of a chart with
    two or more (a single series is named by the chart's title), the categories of a pie."""
    m = model(b, figures)
    if m.kind in ("pie", "donut"):
        return [{"slot": ci % SLOTS, "runs": c["runs"], "line": False} for ci, c in enumerate(m.cats)]
    named = [(si, s) for si, s in enumerate(m.series) if s["runs"]]
    if len(m.series) < 2 or not named:
        return []
    return [{"slot": si % SLOTS, "runs": s["runs"], "line": s["kind"] == "line" or m.kind in ("line", "area")} for si, s in named]


def values_table(b: dict, figures: dict) -> dict:
    """The values as a table: a row per category, a column per series, each cell the point's
    value runs (its figure) and whether it was read from the picture."""
    m = model(b, figures)
    cols = [s["runs"] for s in m.series]
    rows = []
    for ci, c in enumerate(m.cats):
        cells = []
        for si in range(len(m.series)):
            cell = m.cells.get((ci, si))
            cells.append({"runs": cell.runs if cell else [], "picture": bool(cell and cell.picture and cell.runs)})
        if any(x["runs"] for x in cells):          # (a category with no value read is no row of values)
            rows.append({"label": c["runs"], "cells": cells})
    # A series the chart names no header for: its column is read as "Value", the word a
    # single unnamed series already shows (no header text the page doesn't have).
    reader_headers = [s["name"] or "Value" for s in m.series]
    return {"columns": cols, "reader_headers": reader_headers, "rows": rows, "multi": len(m.series) > 1,
            "picture": any(c.picture for c in m.cells.values())}

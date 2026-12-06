"""What each PDF page holds beyond its text layer (charts with their points, tables, diagrams, page
titles), from a model's reading of the page. Used as the reference the web page is checked against.

Two input formats are read:
  - the content inventory (itc-qa/inventory/out/<pdf>.json, or the per-page run
    out-perpage-q2.json): pages[].blocks[] with category/kind/title/data/rows/cols/n_nodes;
  - the v2 labelled pages (SPEC "Labelled page"): one JSON per page or a list, blocks[] with
    type/chart_kind/points/header_rows/rows/nodes.
The result is {page: {"title", "charts": [{kind, title, points: [{label, series, value}]}],
"tables": [{rows, cols}], "diagrams": [{kind, nodes}]}}. It is a model's reading, not ground truth:
the checks say so where they use it.
"""
import json
from pathlib import Path

INVENTORY = Path("/Users/diyavirmani/Desktop/pp/itc-qa/inventory")


def default_ref(pdf_stem: str) -> Path | None:
    per_page = {"ITC-Quarterly-Result-Presentation-Q2-FY2027-p001-030": INVENTORY / "out-perpage-q2.json"}
    for p in (per_page.get(pdf_stem), INVENTORY / "out" / f"{pdf_stem}.json"):
        if p and p.exists():
            return p
    return None


def _pages(raw) -> list[dict]:
    if isinstance(raw, list):
        out = []
        for x in raw:
            out += _pages(x)
        return out
    if isinstance(raw, dict) and "pages" in raw:
        return _pages(raw["pages"])
    if isinstance(raw, dict) and "blocks" in raw and "page" in raw:
        return [raw]
    if isinstance(raw, dict) and all(k.isdigit() for k in raw):      # per-page run: {"4": {"pages": [...]}}
        out = []
        for k in sorted(raw, key=int):
            out += _pages(raw[k])
        return out
    return []


def _norm_block(b: dict) -> tuple[str, dict] | None:
    if "category" in b:                                   # inventory
        cat, kind = b.get("category"), b.get("kind")
        if cat == "chart":
            return "charts", {"kind": kind, "title": b.get("title") or "",
                              "points": [{"label": d.get("label", ""), "series": d.get("series", ""), "value": str(d.get("value", ""))}
                                         for d in b.get("data") or []]}
        if cat == "table":
            return "tables", {"rows": b.get("rows") or 0, "cols": b.get("cols") or len(b.get("data") or []), "title": b.get("title") or ""}
        if cat == "diagram":
            return "diagrams", {"kind": kind, "nodes": b.get("n_nodes") or 0, "title": b.get("title") or ""}
        return None
    t = b.get("type")                                    # v2 labelled page
    if t == "chart":
        return "charts", {"kind": b.get("chart_kind"), "title": b.get("title") or "",
                          "points": [{"label": p.get("label", ""), "series": p.get("series", ""), "value": str(p.get("value", ""))}
                                     for p in b.get("points") or []]}
    if t == "table":
        rows = b.get("rows") or []
        return "tables", {"rows": len(rows) + len(b.get("header_rows") or []), "cols": max((len(r) for r in rows), default=0), "title": ""}
    if t == "diagram":
        return "diagrams", {"kind": b.get("diagram_kind"), "nodes": len(b.get("nodes") or []), "title": ""}
    return None


def load(path: Path | None) -> dict[int, dict]:
    if path is None:
        return {}
    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    out: dict[int, dict] = {}
    for f in files:
        for p in _pages(json.loads(f.read_text())):
            n = int(p["page"])
            e = out.setdefault(n, {"title": p.get("page_title") or "", "charts": [], "tables": [], "diagrams": []})
            for b in p.get("blocks") or []:
                nb = _norm_block(b)
                if nb:
                    e[nb[0]].append(nb[1])
    return out

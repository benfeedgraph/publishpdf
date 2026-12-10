"""What each PDF page holds beyond its text layer (charts with their points, tables, diagrams, page
titles), from a model's reading of the page. Used as the reference the web page is checked against.

Two input formats are read:
  - the content inventory (itc-qa/inventory/out/<pdf>.json, or the per-page run
    out-perpage-q2.json): pages[].blocks[] with category/kind/title/data/rows/cols/n_nodes;
  - the v2 labelled pages (SPEC "Labelled page"): one JSON per page or a list, blocks[] with
    type/chart_kind/points/header_rows/rows/nodes.
Reviewed source PDFs may also have measured areas and values in figure_references/<sha256>.json.
The result is {page: {"title", "charts": [{kind, title, points: [{label, series, value}]}],
"tables": [{rows, cols}], "diagrams": [{kind, nodes}]}}. It is a model's reading, not ground truth:
the checks say so where they use it.
"""
import json
import re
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


# ------------------------------------------------------------------ chart / diagram areas
ASSEMBLED = Path("/Users/diyavirmani/Desktop/pp/v2/assembled")


def default_areas(pdf_stem: str, run_dir: Path | None = None) -> Path | None:
    """The v2 report document of this PDF, when one exists: its chart and diagram blocks carry
    the page and the area (PDF points) they cover, and the chart points. The assembled one in
    ~/Desktop/pp/v2/assembled first (the same areas for every build of a Phase-1 PDF), else the
    report document the build itself saved (run_app.py's schema.json) when it is a v2 one."""
    p = ASSEMBLED / pdf_stem / "document.json"
    if p.exists():
        return p
    if run_dir is not None and (run_dir / "schema.json").exists():
        q = run_dir / "schema.json"
        if load_areas(q):
            return q
    return None


def _runs_text(x) -> str:
    if isinstance(x, str):
        return x
    if isinstance(x, dict):
        return " ".join(r.get("t", "") for r in x.get("runs") or [] if isinstance(r, dict))
    return ""


def load_areas(path: Path | None) -> dict[int, dict]:
    """{page: {"charts": [{kind, title, bbox, points: [{value}]}], "diagrams": [{kind, title, bbox, nodes}]}}"""
    if path is None:
        return {}
    d = json.loads(path.read_text())
    out: dict[int, dict] = {}
    for s in d.get("sections") or []:
        for b in s.get("blocks") or []:
            src = b.get("source") or {}
            if b.get("type") not in ("chart", "diagram") or not src.get("bbox"):
                continue
            e = out.setdefault(int(src["page"]), {"charts": [], "diagrams": []})
            if b["type"] == "chart":
                e["charts"].append({"kind": b.get("chart_kind"), "title": _runs_text(b.get("title")), "bbox": src["bbox"],
                                    "points": [{"value": str(p.get("value", ""))} for p in b.get("points") or []], "id": b.get("id")})
            else:
                e["diagrams"].append({"kind": b.get("diagram_kind"), "title": _runs_text(b.get("title")), "bbox": src["bbox"],
                                      "nodes": len(b.get("nodes") or []), "id": b.get("id")})
    # Hand-reviewed PDF geometry is independent of a particular build's inferred ownership.
    # Other pages and figure types retain their usual assembled references.
    digest = ((d.get("metadata") or {}).get("source_pdf") or {}).get("sha256", "")
    if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
        reviewed = Path(__file__).with_name("figure_references") / (digest + ".json")
        if reviewed.is_file():
            for n, types in json.loads(reviewed.read_text())["pages"].items():
                out.setdefault(int(n), {"charts": [], "diagrams": []}).update(types)
    return out

"""Run v2 steps 1 and 2 on a PDF: read its pieces, label every page, write the results.

usage: python -m app.v2.run_label <pdf> --out <dir> [--cache <dir>] [--pages 1,4-6]
env:   V2_PROVIDER (gmi, the default when GMI_API_KEY is set; or gemini), GMI_API_KEY, GMI_BASE_URL,
       GMI_MODEL / GEMINI_API_KEY, V2_GEMINI_MODEL (keys never printed), V2_CACHE_DIR

Writes <out>/<pdf-stem>/:
  p{NN}.json     the labelled page (spec format) plus `width`, `height`, `pieces` (the page's
                 text lines, images and drawn shapes; each image with `file`, its path here) and
                 `meta` (seconds, tokens, coverage); written as soon as the page is labelled
  images/        the PDF's own image files, one per stored image
  summary.json   per-page records and the totals
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

from app.v2 import label as lb
from app.v2 import pieces as pc


def _pages(spec: str | None, n: int) -> list[int]:
    if not spec:
        return list(range(1, n + 1))
    out: list[int] = []
    for part in spec.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return [p for p in out if 1 <= p <= n]


def _write(path: str, data) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def page_record(labelled: dict, page: dict) -> dict:
    """What a labelled page holds, counted: blocks by type, charts and their points, images."""
    blocks = labelled["blocks"]
    image_ids = {im["id"] for im in page["images"]}
    where: dict[str, str] = {}
    for b in blocks:
        for i in lb.block_ids(b):
            if i in image_ids:
                where[i] = b["type"]
    charts = [b for b in blocks if b["type"] == "chart"]
    points = [p for b in charts for p in b.get("points") or ()]
    m = labelled.get("meta", {})
    cov = m.get("coverage", {})
    types: dict[str, int] = {}
    for b in blocks:
        types[b["type"]] = types.get(b["type"], 0) + 1
    return {
        "page": labelled["page"], "page_title": labelled.get("page_title", ""), "page_role": labelled.get("page_role"),
        "seconds": m.get("seconds"), "cached": m.get("cached"), "error": m.get("error"),
        "provider": m.get("provider"), "review": m.get("review") or [],
        "read_from_picture": bool(labelled.get("read_from_picture")),
        "tokens_in": m.get("tokens_in", 0), "tokens_out": m.get("tokens_out", 0),
        "tokens_thinking": m.get("tokens_thinking", 0),
        "pieces": cov.get("total", 0), "assigned_once": cov.get("assigned_once", 0),
        "unassigned": cov.get("unassigned", 0), "first_pass": cov.get("first_pass"), "repair": cov.get("repair"),
        "blocks": types,
        "charts": len(charts), "points": len(points),
        "points_value_id": sum(1 for p in points if p.get("value_id")),
        "points_picture": sum(1 for p in points if not p.get("value_id") and (p.get("value") or "").strip()),
        "points_no_value": sum(1 for p in points if not (p.get("value") or "").strip()),
        "points_confirmed": sum(1 for p in points if p.get("confirmed_by_second_read")),
        "points_review": sum(1 for p in points if p.get("review") or (not p.get("value_id") and (p.get("value") or "").strip()
                             and not p.get("confirmed_by_second_read"))),
        "charts_zero_points": sum(1 for b in charts if not b.get("points")),
        "charts_flagged": sum(1 for b in charts if not (b.get("check") or {}).get("ok", True)),
        "chart_calls": (m.get("charts") or {}).get("calls", 0),
        "tables": sum(1 for b in blocks if b["type"] == "table"),
        "diagrams": sum(1 for b in blocks if b["type"] == "diagram"),
        "figure_text_far": (m.get("figures") or {}).get("text_far", 0),
        "figure_text_in_other": (m.get("figures") or {}).get("text_in_other_figure", 0),
        "captions_misplaced": (m.get("figures") or {}).get("captions_misplaced", 0),
        "table_cells_over_bands_before": (m.get("tables") or {}).get("cells_over_bands_before", 0),
        "table_cells_over_bands_after": (m.get("tables") or {}).get("cells_over_bands_after", 0),
        "images_in_pdf": len(page["images"]),
        "image_blocks": sum(1 for b in blocks if b["type"] == "image"),
        "images_as_image": sum(1 for t in where.values() if t == "image"),
        "images_in_figures": sum(1 for t in where.values() if t in ("chart", "diagram", "table", "kpi_tiles")),
        "images_decoration": sum(1 for t in where.values() if t == "decoration"),
        "images_other": sum(1 for t in where.values() if t not in ("image", "chart", "diagram", "table", "kpi_tiles", "decoration")),
    }


def totals(records: list[dict]) -> dict:
    keys = ["pieces", "assigned_once", "unassigned", "tokens_in", "tokens_out", "tokens_thinking", "charts", "points",
            "points_value_id", "points_picture", "points_no_value", "points_confirmed", "points_review", "charts_zero_points", "charts_flagged", "chart_calls",
            "tables", "table_cells_over_bands_before", "table_cells_over_bands_after", "diagrams",
            "figure_text_far", "figure_text_in_other", "captions_misplaced",
            "images_in_pdf", "image_blocks", "images_as_image",
            "images_in_figures", "images_decoration", "images_other"]
    out = {k: sum(r.get(k) or 0 for r in records) for k in keys}
    out["repaired_pages"] = sum(1 for r in records if r.get("repair"))
    out["pages_for_review"] = [r["page"] for r in records if r.get("review")]
    out["pages_read_from_picture"] = [r["page"] for r in records if r.get("read_from_picture")]
    out["failed_pages"] = [r["page"] for r in records if r.get("error")]
    secs = sorted(r["seconds"] or 0 for r in records if not r.get("cached"))
    out["page_seconds_median"] = secs[len(secs) // 2] if secs else None
    out["page_seconds_max"] = secs[-1] if secs else None
    return out


def run(pdf_path: str, out_dir: str, cache_dir: str | None, pages: str | None = None) -> dict:
    stem = os.path.splitext(os.path.basename(pdf_path))[0]
    dest = os.path.join(out_dir, stem)
    os.makedirs(os.path.join(dest, "images"), exist_ok=True)
    with open(pdf_path, "rb") as f:
        data = f.read()

    t0 = time.time()
    all_pages = pc.pieces(data)
    read_s = time.time() - t0
    for page in all_pages:
        for im in page["images"]:
            if im["data"] is not None:
                path = os.path.join(dest, "images", im["name"])
                if not os.path.exists(path):
                    with open(path, "wb") as f:
                        f.write(im["data"])
    chosen = _pages(pages, len(all_pages))
    todo = [all_pages[n - 1] for n in chosen]
    by_page = {p["page"]: p for p in all_pages}
    print(f"{stem}: read {len(all_pages)} pages in {read_s:.1f}s; labelling {len(todo)}", flush=True)

    def done(labelled: dict) -> None:
        page = by_page[labelled["page"]]
        shown = pc.without_data(page)
        for im in shown["images"]:
            im["file"] = f"images/{im['name']}" if im.get("name") else None
        out = {**{k: v for k, v in labelled.items() if k != "meta"}, "width": page["width"], "height": page["height"],
               "pieces": {k: shown[k] for k in ("text", "images", "drawings")}, "meta": labelled.get("meta", {})}
        _write(os.path.join(dest, f"p{labelled['page']:02d}.json"), out)
        r = page_record(labelled, page)
        print(f"  p{r['page']:02d} {r['seconds']}s{' cached' if r['cached'] else ''} pieces {r['pieces']} "
              f"once {r['assigned_once']} unassigned {r['unassigned']} charts {r['charts']} points {r['points']} "
              f"flagged {r['charts_flagged']} "
              f"tok {r['tokens_in']}/{r['tokens_out']}/{r['tokens_thinking']}"
              f"{' ERROR ' + r['error'][:80] if r['error'] else ''}", flush=True)

    t1 = time.time()
    labelled = lb.label(data, todo, n_pages=len(all_pages), cache_dir=cache_dir, progress=done, all_pieces=all_pages)
    label_s = time.time() - t1
    # (every page labelled in the folder, also those of an earlier run when only some were asked)
    done_pages = {lp["page"]: lp for lp in labelled}
    for f in sorted(os.listdir(dest)):
        m = re.fullmatch(r"p(\d+)\.json", f)
        if m and int(m.group(1)) not in done_pages and int(m.group(1)) in by_page:
            with open(os.path.join(dest, f)) as fh:
                done_pages[int(m.group(1))] = json.load(fh)
    records = [page_record(done_pages[n], by_page[n]) for n in sorted(done_pages)]
    summary = {"pdf": os.path.basename(pdf_path), "pages_in_pdf": len(all_pages), "pages_asked": len(todo),
               "pages_labelled": sum(1 for r in records if not r.get("error")),
               "prompt_versions": sorted({(done_pages[r["page"]].get("meta") or {}).get("prompt_version") or "" for r in records}),
               "model": labelled[0]["meta"].get("model") if labelled else None, "prompt_version": lb.PROMPT_VERSION,
               "read_seconds": round(read_s, 1), "label_seconds": round(label_s, 1),
               "wall_seconds": round(time.time() - t0, 1),
               "image_files": len(os.listdir(os.path.join(dest, "images"))),
               "totals": totals(records), "pages": records}
    _write(os.path.join(dest, "summary.json"), summary)
    t = summary["totals"]
    print(f"{stem}: labelled {summary['pages_labelled']}/{len(all_pages)} (this run: {len(todo)}) | pieces once {t['assigned_once']}/{t['pieces']} "
          f"unassigned {t['unassigned']} | charts {t['charts']} (0 points {t['charts_zero_points']}, flagged "
          f"{t['charts_flagged']}) points {t['points']} (value_id {t['points_value_id']}, "
          f"picture {t['points_picture']} [second read: confirmed {t['points_confirmed']}, review {t['points_review']}], "
          f"no value {t['points_no_value']}) | images in pdf {t['images_in_pdf']}, "
          f"as image {t['images_as_image']}, in figures {t['images_in_figures']}, decoration {t['images_decoration']} | "
          f"tables {t['tables']} (cells over two columns: {t['table_cells_over_bands_before']} -> "
          f"{t['table_cells_over_bands_after']}) | figure text far {t['figure_text_far']}, in another figure "
          f"{t['figure_text_in_other']}, captions misplaced {t['captions_misplaced']} | for review {t['pages_for_review']} (from picture {t['pages_read_from_picture']}) | "
          f"read {read_s:.1f}s label {label_s:.1f}s | tokens {t['tokens_in']}/{t['tokens_out']} thinking {t['tokens_thinking']}",
          flush=True)
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("pdf", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--cache", default=os.environ.get("V2_CACHE_DIR"))
    ap.add_argument("--pages", default=None)
    a = ap.parse_args(argv)
    provider = lb.provider_from_env()
    if not provider.key:
        print(f"no key for provider {provider.name}", file=sys.stderr)
        return 2
    print(f"provider {provider.name}, model {provider.model}, {provider.in_flight} calls in flight", flush=True)
    for pdf in a.pdf:
        run(pdf, a.out, a.cache, a.pages)
    return 0


if __name__ == "__main__":
    sys.exit(main())

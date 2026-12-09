"""Assemble and verify a PDF's labelled pages (v2 steps 3 and 4).

usage: python -m app.v2.run_assemble <pdf> [<pdf> ...] [--labelled DIR] [--out DIR] [--no-reread] [--no-figure-checks]

Reads <labelled>/<pdf-stem>/p{NN}.json (the read agent's labelled pages, each with the page's own
`pieces`), gives every text piece its words' exact boxes from the PDF's text layer, assembles the
v2 document and runs the checks. Writes <out>/<pdf-stem>/:
  document.json   the v2 report document
  verify.json     the checks, machine-readable
  verify.md       their short summary
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import logging
import sys
import time

log = logging.getLogger(__name__)

V2_ROOT = os.environ.get("V2_ROOT", "v2-work")          # (a developer tool: V2_ROOT is its working folder)


def load_labelled(folder: str) -> tuple[list[dict], list[dict]]:
    """(pieces per page, labelled pages) from a folder of p{NN}.json. A file that can't be read is
    skipped (its page is then read from the PDF and flagged, see pieces_for_missing)."""
    import re
    pieces, labels = [], []
    for path in sorted(glob.glob(os.path.join(folder, "p[0-9]*.json"))):
        try:
            with open(path) as f:
                lp = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(lp, dict):
            continue
        if not lp.get("page"):
            m = re.search(r"p(\d+)\.json$", path)
            lp["page"] = int(m.group(1)) if m else None
        if not lp.get("page"):
            continue
        pc = lp.get("pieces") or {}
        pieces.append({"page": lp["page"], "width": lp.get("width"), "height": lp.get("height"),
                       "text": pc.get("text") or [], "images": pc.get("images") or [], "drawings": pc.get("drawings") or []})
        labels.append({k: v for k, v in lp.items() if k != "pieces"})
    return pieces, labels


def pieces_for_missing(pdf_bytes: bytes, pieces: list[dict], n_pages: int) -> list[int]:
    """Pages of the PDF with no labelled page: read into pieces here (app/v2/pieces.py), so their
    words are kept (unlabelled, flagged for review) and the document still has every page."""
    from app.extraction import pdf as px
    from app.v2 import pieces as pc
    have = {pg["page"] for pg in pieces}
    missing = [n for n in range(1, n_pages + 1) if n not in have]
    if not missing:
        return []
    doc = px.open_pdf(pdf_bytes)
    try:
        files: dict = {}
        for n in missing:
            try:
                pieces.append(pc.without_data(pc.page_pieces(doc[n - 1], files)))
            except Exception:  # noqa: BLE001 - an unreadable page stays empty; verify reports it
                pieces.append({"page": n, "width": 0, "height": 0, "text": [], "images": [], "drawings": []})
    finally:
        doc.close()
    pieces.sort(key=lambda pg: pg["page"])
    return missing


def attach_words(pdf_bytes: bytes, pieces: list[dict]) -> tuple[int, int]:
    """Each text piece's words with their exact boxes and styles, from the PDF's own text layer:
    every visible word goes to the text piece whose box holds its centre and whose text holds it.
    A piece keeps them only when they spell its text exactly (else its words are cut from its
    line's box). Each page also gets its direction marks (`marks`: the arrows and triangles printed
    by its numbers, marks.find). Returns (pieces given words, text pieces)."""
    from app.extraction import pdf as px
    from app.v2 import marks
    from app.v2.assemble import inside, squash
    doc = px.open_pdf(pdf_bytes)
    got = total = 0
    try:
        # the words as pieces.pieces reads them: every page's words, then a symbol font's list marks
        # read as the marks they are (a bullet the text layer calls "z" is the piece's "•")
        read: dict[int, list] = {}
        for i in range(doc.page_count):
            try:
                read[i + 1] = px.text_layer_words(doc[i], turned_numbers=True)[0]
            except Exception:  # noqa: BLE001 - that page's words are cut from their lines' boxes instead
                pass
        try:
            px.font_marks([px.PageData(n, doc[n - 1].rect.width, doc[n - 1].rect.height, "text_layer", ws, "")
                           for n, ws in read.items()])
        except Exception:  # noqa: BLE001 - the words as the text layer has them
            pass
        for pg in pieces:
            texts = pg["text"]
            total += len(texts)
            if not texts or pg["page"] not in read:
                continue
            words = read[pg["page"]]
            # the arrows and triangles printed by its numbers, which way each points (marks.py)
            try:
                pg["marks"] = marks.find(doc[pg["page"] - 1], pg, words)
            except Exception:  # noqa: BLE001 - no marks read: its numbers keep their printed signs
                log.exception("v2: direction marks of page %s", pg["page"])
            buckets: dict[str, list] = {p["id"]: [] for p in texts}
            for w in words:
                c = (w.xc, w.yc)
                cands = [p for p in texts if p.get("bbox") and len(p["bbox"]) == 4 and inside(c, p["bbox"], 0.5)
                         and w.text in (p.get("text") or "")]
                if cands:
                    best = min(cands, key=lambda p: (p["bbox"][2] - p["bbox"][0]) * (p["bbox"][3] - p["bbox"][1]))
                    buckets[best["id"]].append(w)
            for p in texts:
                ws = buckets.get(p["id"]) or []
                if ws and squash("".join(w.text for w in ws)) == squash(p.get("text") or ""):
                    p["words"] = ws
                    got += 1
    finally:
        doc.close()
    return got, total


def metadata_for(pdf_bytes: bytes, filename: str, page_count: int) -> dict:
    from app.extraction.detect import detect_metadata
    try:
        found = detect_metadata(pdf_bytes, filename=filename)
    except Exception as e:  # noqa: BLE001 - suggestions only
        found = {"error": str(e)[:200]}
    return {"company": found.get("company_name") or "", "report_type": found.get("report_type") or "other",
            "fiscal_year": found.get("fiscal_year"), "fiscal_year_label": found.get("fiscal_year_label"),
            "period": found.get("period"), "currency": found.get("currency") or None,
            "reporting_unit": found.get("reporting_unit") or "",
            "source_pdf": {"sha256": hashlib.sha256(pdf_bytes).hexdigest(), "filename": filename, "page_count": page_count},
            "detected": {k: v for k, v in found.items() if k != "page_count"}}


def _write(path: str, data) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        if isinstance(data, str):
            f.write(data)
        else:
            json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def run(pdf_path: str, labelled_root: str, out_root: str, *, reextract: bool = True, figure_checks: bool = True) -> dict:
    import pymupdf

    from app.v2.assemble import assemble
    from app.v2.verify import markdown, verify
    stem = os.path.splitext(os.path.basename(pdf_path))[0]
    with open(pdf_path, "rb") as f:
        data = f.read()
    t0 = time.time()
    pieces, labels = load_labelled(os.path.join(labelled_root, stem))
    if not labels:
        print(f"{stem}: no labelled pages in {os.path.join(labelled_root, stem)}: every page read and kept unlabelled",
              flush=True)
    with pymupdf.open(stream=data, filetype="pdf") as d:
        n_pages = d.page_count
    unlabelled = pieces_for_missing(data, pieces, n_pages)
    worded, n_text = attach_words(data, pieces)
    meta = metadata_for(data, os.path.basename(pdf_path), n_pages)
    doc = assemble(pieces, labels, meta)
    t1 = time.time()
    report = verify(doc, pieces, labels, pdf_bytes=data, figure_checks=figure_checks, reextract=reextract)
    t2 = time.time()
    report["timing"] = {"assemble_seconds": round(t1 - t0, 1), "verify_seconds": round(t2 - t1, 1)}
    report["word_boxes"] = {"exact": worded, "text_pieces": n_text}
    report["pages_without_labels"] = unlabelled
    dest = os.path.join(out_root, stem)
    os.makedirs(dest, exist_ok=True)
    _write(os.path.join(dest, "document.json"), doc)
    _write(os.path.join(dest, "verify.json"), report)
    md = markdown(report)
    if unlabelled:
        md += f"\nPages with no labelled page (read from the PDF, kept unlabelled, for review): {unlabelled}.\n"
    md += f"\nWord boxes from the PDF's text layer: {worded} of {n_text} text pieces (the rest cut from their line's box).\n"
    md += f"Assemble {report['timing']['assemble_seconds']}s, verify {report['timing']['verify_seconds']}s.\n"
    _write(os.path.join(dest, "verify.md"), md)
    line = " | ".join(f"{c['n']} {c['key']} {'pass' if c['pass'] else 'FAIL'} {c['failed']}/{c['total']}" for c in report["checks"])
    print(f"{stem}: {len(doc['pages'])} pages, {len(doc['sections'])} sections, {len(doc['figures'])} figures | {line}", flush=True)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("pdf", nargs="+")
    ap.add_argument("--labelled", default=os.path.join(V2_ROOT, "labelled"))
    ap.add_argument("--out", default=os.path.join(V2_ROOT, "assembled"))
    ap.add_argument("--no-reread", action="store_true", help="skip the OCR re-read of every figure")
    ap.add_argument("--no-figure-checks", action="store_true")
    a = ap.parse_args(argv)
    failed = 0
    for pdf in a.pdf:
        try:
            run(pdf, a.labelled, a.out, reextract=not a.no_reread, figure_checks=not a.no_figure_checks)
        except Exception as e:  # noqa: BLE001 - one PDF's failure never stops the batch; it is written down
            failed += 1
            import traceback
            stem = os.path.splitext(os.path.basename(pdf))[0]
            dest = os.path.join(a.out, stem)
            os.makedirs(dest, exist_ok=True)
            _write(os.path.join(dest, "error.txt"), traceback.format_exc())
            print(f"{stem}: FAILED {type(e).__name__}: {str(e)[:200]}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

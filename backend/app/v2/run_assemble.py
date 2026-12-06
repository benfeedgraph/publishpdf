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
import sys
import time

V2_ROOT = os.environ.get("V2_ROOT", "/Users/diyavirmani/Desktop/pp/v2")


def load_labelled(folder: str) -> tuple[list[dict], list[dict]]:
    """(pieces per page, labelled pages) from a folder of p{NN}.json."""
    pieces, labels = [], []
    for path in sorted(glob.glob(os.path.join(folder, "p[0-9]*.json"))):
        with open(path) as f:
            lp = json.load(f)
        pc = lp.get("pieces") or {}
        pieces.append({"page": lp["page"], "width": lp.get("width"), "height": lp.get("height"),
                       "text": pc.get("text") or [], "images": pc.get("images") or [], "drawings": pc.get("drawings") or []})
        labels.append({k: v for k, v in lp.items() if k != "pieces"})
    return pieces, labels


def attach_words(pdf_bytes: bytes, pieces: list[dict]) -> tuple[int, int]:
    """Each text piece's words with their exact boxes and styles, from the PDF's own text layer:
    every visible word goes to the text piece whose box holds its centre and whose text holds it.
    A piece keeps them only when they spell its text exactly (else its words are cut from its
    line's box). Returns (pieces given words, text pieces)."""
    from app.extraction import pdf as px
    from app.v2.assemble import inside, squash
    doc = px.open_pdf(pdf_bytes)
    got = total = 0
    try:
        for pg in pieces:
            texts = pg["text"]
            total += len(texts)
            if not texts or pg["page"] > doc.page_count:
                continue
            words = px.text_layer_words(doc[pg["page"] - 1])[0]
            buckets: dict[str, list] = {p["id"]: [] for p in texts}
            for w in words:
                c = (w.xc, w.yc)
                cands = [p for p in texts if inside(c, p["bbox"], 0.5) and w.text in p["text"]]
                if cands:
                    best = min(cands, key=lambda p: (p["bbox"][2] - p["bbox"][0]) * (p["bbox"][3] - p["bbox"][1]))
                    buckets[best["id"]].append(w)
            for p in texts:
                ws = buckets[p["id"]]
                if ws and squash("".join(w.text for w in ws)) == squash(p["text"]):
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
        raise SystemExit(f"{stem}: no labelled pages in {os.path.join(labelled_root, stem)}")
    with pymupdf.open(stream=data, filetype="pdf") as d:
        n_pages = d.page_count
    worded, n_text = attach_words(data, pieces)
    meta = metadata_for(data, os.path.basename(pdf_path), n_pages)
    doc = assemble(pieces, labels, meta)
    t1 = time.time()
    report = verify(doc, pieces, labels, pdf_bytes=data, figure_checks=figure_checks, reextract=reextract)
    t2 = time.time()
    report["timing"] = {"assemble_seconds": round(t1 - t0, 1), "verify_seconds": round(t2 - t1, 1)}
    report["word_boxes"] = {"exact": worded, "text_pieces": n_text}
    dest = os.path.join(out_root, stem)
    os.makedirs(dest, exist_ok=True)
    _write(os.path.join(dest, "document.json"), doc)
    _write(os.path.join(dest, "verify.json"), report)
    md = markdown(report)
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
    for pdf in a.pdf:
        run(pdf, a.labelled, a.out, reextract=not a.no_reread, figure_checks=not a.no_figure_checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())

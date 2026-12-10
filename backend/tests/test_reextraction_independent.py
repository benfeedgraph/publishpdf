"""The OCR re-reading reads each figure's crop on its own: one Tesseract call still reads many crops
(its start-up costs more than a crop's reading), but each crop is a page of its own, so a figure's
reading is the one it gets alone, whichever figures share its call. Moving text elsewhere on a page,
or adding a figure, can no longer add or remove another figure's finding; a figure a shared sheet
read right only among its neighbours is still read right (by the batched readings under a guide
line of reference figures, or as sparse text); and a text layer that says one thing over a print
that says another still blocks."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from app import validation
from app.extraction import ocr

CORPUS = Path(__file__).resolve().parents[2] / "corpus" / "synthetic"
FIX = Path(__file__).parent / "fixtures" / "v2" / "reread"

# numbers as a report prints them, in a few typefaces and sizes: among them, crops whose reading on
# one shared sheet changed with the crops stacked round them
NUMBERS = ["11", "525", "25,508", "55", "94%", "1.48", "(12.30)", "7", "2,537", "5,951", "46.20", "100%", "13.98", "289.20"]
FACES = [("helv", 6), ("tiro", 7), ("cour", 8), ("hebo", 9), ("tibo", 11)]


def _printed() -> tuple[pymupdf.Document, list[dict]]:
    doc = pymupdf.open()
    figs, k = [], 0
    for p, (face, size) in enumerate(FACES, start=1):
        page = doc.new_page(width=600, height=800)
        for r, raw in enumerate(NUMBERS):
            k += 1
            y = 30 + r * 2.4 * size
            page.insert_text((100, y + size), raw, fontsize=size, fontname=face)
            w = pymupdf.get_text_length(raw, fontname=face, fontsize=size)
            figs.append({"id": f"p{p}f{k}", "kind": "percent" if raw.endswith("%") else "number", "raw": raw,
                         "status": "active", "method": "text_layer",
                         "source": {"page": p, "bbox": [100.0, y + 0.1 * size, 100.0 + w, y + 1.15 * size]}})
    return doc, figs


def _crops(doc: pymupdf.Document, figs: list[dict]) -> list:
    out = []
    for f in figs:
        x0, y0, x1, y1 = f["source"]["bbox"]
        page = doc[f["source"]["page"] - 1]
        out.append(ocr.dark_on_light(ocr.render(page, ocr.CROP_DPI, pymupdf.Rect(x0 - 3, y0 - 1, x1 + 3, y1 + 1))))
    return out


def test_each_crop_reads_as_it_reads_alone_whichever_crops_share_its_call():
    doc, figs = _printed()
    crops = _crops(doc, figs)
    n = len(crops)
    alone = [ocr.read_batch([c])[0] for c in crops]
    for order in (list(range(n)), list(reversed(range(n))), [k for s in range(3) for k in range(s, n, 3)]):
        for size in (40, 17):
            for g in range(0, n, size):
                part = order[g:g + size]
                got = ocr.read_batch([crops[k] for k in part])
                assert [alone[k] for k in part] == got
    # (and read the other batched ways: under the guide line, or as sparse text)
    for how in ({"guide": ocr.reference_line(ocr.CROP_DPI)}, {"psm": 11}):
        alone = [ocr.read_batch([c], **how)[0] for c in crops]
        order = list(reversed(range(n)))
        for g in range(0, n, 17):
            part = order[g:g + 17]
            assert [alone[k] for k in part] == ocr.read_batch([crops[k] for k in part], **how)


# crops of printed figures (cut out by the re-reading at ocr.CROP_DPI) that a shared sheet read right among
# their neighbours and that a lone block reading, and each single reading, misreads: a figure set large under
# a heading (the heading's letters, whitelisted away, leave noise the block reading takes for the line), a
# figure in a light, thin face ("3,575" read "3,975"), a date written with its month's name
READ_ALONE = [("large_figure_under_a_heading.png", "29", "number"), ("light_figure.png", "3,575", "number"),
              ("date.png", "16-Oct-2028", "date")]


def test_a_figure_read_right_only_among_neighbours_is_still_read_right_alone():
    from PIL import Image
    doc = pymupdf.open()
    figs = []
    for k, (name, raw, kind) in enumerate(READ_ALONE, start=1):
        im = Image.open(FIX / name)
        w, h = im.width * 72 / ocr.CROP_DPI, im.height * 72 / ocr.CROP_DPI     # (at its own size: rendered back pixel for pixel)
        page = doc.new_page(width=w + 200, height=h + 200)
        box = pymupdf.Rect(100, 100, 100 + w, 100 + h)
        page.insert_image(box, filename=str(FIX / name))
        figs.append({"id": f"p{k}f1", "kind": kind, "raw": raw, "status": "active", "method": "text_layer",
                     "source": {"page": k, "bbox": [box.x0, box.y0, box.x1, box.y1]}})
    reads = validation.reextraction_reads(figs, doc, 2)
    for f in figs:
        assert any(validation.reextraction_matches(f["raw"], r, f["kind"]) for r in reads[f["id"]]), (f["raw"], reads[f["id"]])


def test_a_figures_finding_does_not_change_with_the_other_figures_of_its_report():
    doc, figs = _printed()
    whole = {i.fid: (i.severity, i.message) for i in validation.check_reextraction(
        {"figures": {f["id"]: f for f in figs}}, doc, workers=2)}
    # (the same figures, every other one left out: what each is checked with changes, its finding doesn't)
    for start in (0, 1):
        some = figs[start::2]
        got = {i.fid: (i.severity, i.message) for i in validation.check_reextraction(
            {"figures": {f["id"]: f for f in some}}, doc, workers=2)}
        assert got == {fid: v for fid, v in whole.items() if fid in {f["id"] for f in some}}


def test_a_hidden_text_layer_over_a_different_print_still_blocks():
    # (the corpus's broken text layer: the text layer, so both PDF parsers, say 46.20 where the page
    # prints 48.20; read by real OCR, crop by crop, it blocks)
    data = (CORPUS / "acme_q2fy26_broken_text_layer.pdf").read_bytes()
    doc = pymupdf.open(stream=data, filetype="pdf")
    hits = [(p.number + 1, w) for p in doc for w in p.get_text("words") if w[4] == "46.20"]
    assert hits
    figs = {f"p{pg}f{k}": {"id": f"p{pg}f{k}", "kind": "number", "raw": "46.20", "status": "active", "method": "text_layer",
                           "source": {"page": pg, "bbox": list(w[:4])}} for k, (pg, w) in enumerate(hits)}
    for tiebreak in (None, lambda crops: {f["id"]: "48.20" for f, _png in crops}):
        issues = validation.check_reextraction({"figures": figs}, doc, workers=2, text_confirmed=set(figs), tiebreak=tiebreak)
        assert sorted(i.fid for i in issues if i.severity == "blocking") == sorted(figs)
        assert all("48.2" in i.actual for i in issues)


def test_a_failed_batch_falls_back_to_single_reads(monkeypatch):
    """One Tesseract call that fails or times out costs its crops their batched readings, not the
    whole check: they are read one by one like any other unconfirmed figure."""
    doc, figs = _printed()
    figs = figs[:6]

    def broken(*a, **k):
        raise TimeoutError("tesseract timed out")

    monkeypatch.setattr(ocr, "read_batch", broken)
    reads = validation.reextraction_reads(figs, doc, workers=2)
    assert all(any(validation.reextraction_matches(f["raw"], r, f["kind"]) for r in reads[f["id"]]) for f in figs)

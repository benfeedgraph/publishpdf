"""The OCR re-reading gives the same result for the same document, whichever way it runs: through
the process pool on a large report, or in one process when the pool is skipped or fails. Both cut
the same batches: even a batch reader whose reading of a figure depended on its batch's neighbours
(as Tesseract's did on a shared sheet of crops) reads alike both ways."""

from __future__ import annotations

import pymupdf
import pytest

from app import validation
from app.extraction import ocr


def _doc_and_schema(n: int) -> tuple[bytes, dict]:
    doc = pymupdf.open()
    figures, k = {}, 0
    for p in range(1, 4):
        page = doc.new_page(width=600, height=800)
        for r in range(n):
            k += 1
            y = 40 + 12 * r
            page.insert_text((300, y + 8), str(10 + k), fontsize=8)
            figures[f"p{p}f{k}"] = {"id": f"p{p}f{k}", "kind": "number", "raw": str(10 + k), "status": "active",
                                    "method": "text_layer", "source": {"page": p, "bbox": [298.0, y, 320.0, y + 10]}}
    return doc.tobytes(), {"figures": figures, "sections": [], "metadata": {}}


@pytest.fixture
def fake_ocr(monkeypatch):
    # each figure's reading depends on its batch's neighbours, as Tesseract's did on a shared sheet: in the first
    # pass (the first crop size seen) a batch misreads its first crop; in the second pass (another
    # resolution) a batch reads right only when it holds an even number of crops; single reads fail
    first: list[int] = []

    def read_batch(images, **how):
        if not first:
            first.append(images[0].height)
        if images[0].height == first[0]:
            return ["x"] + ["ok"] * (len(images) - 1)
        return ["x" if len(images) % 2 else "ok"] * len(images)
    monkeypatch.setattr(ocr, "read_batch", read_batch)
    monkeypatch.setattr(ocr, "ocr_image", lambda img, psm=7, upscale=1: ("", 0.0))
    monkeypatch.setattr(validation, "reextraction_matches", lambda raw, read, kind: read == "ok")
    monkeypatch.setattr(validation, "BATCH", 4)
    monkeypatch.setattr(validation, "PARALLEL_REREAD_MIN", 10)
    monkeypatch.setattr(validation, "REREAD_CHUNKS", 3)


def _blocking(issues) -> list[str]:
    return sorted(i.fid for i in issues if i.severity == "blocking")


def test_the_reextraction_check_reads_alike_with_or_without_its_pool(fake_ocr):
    from concurrent.futures import ThreadPoolExecutor
    data, schema = _doc_and_schema(9)
    doc = pymupdf.open(stream=data, filetype="pdf")
    with ThreadPoolExecutor(max_workers=2) as pool:
        pooled = validation.reextraction_reads_parallel(schema, data, pool=pool)     # (through the pool)
    in_process = _blocking(validation.check_reextraction(schema, doc, workers=2))  # (pool skipped: in this process)
    from_pool = _blocking(validation.check_reextraction(schema, doc, workers=2, reads=pooled))
    assert from_pool and in_process == from_pool
    # and again: the same document, the same readings
    assert _blocking(validation.check_reextraction(schema, doc, workers=2)) == in_process

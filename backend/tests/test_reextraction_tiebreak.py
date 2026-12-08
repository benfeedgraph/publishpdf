"""The re-read's tie-break: a text-layer value both PDF parsers confirm but most OCR readings
contradict (a typeface whose 5 OCR takes for a 9: BRSR p7's 5,951 read 9,951) gets one more
reading of the printed figure. That reading giving the value makes the finding a warning; any
other answer, no answer, or values the PDF parsers don't both confirm leave it blocking, so a
hidden text layer that says one thing over a print that says another still blocks."""

from __future__ import annotations

import io

import pymupdf
from PIL import Image

from app import validation
from app.extraction import ocr


def _fig(fid: str, raw: str, box: list[float], page: int = 1) -> dict:
    return {"id": fid, "kind": "number", "raw": raw, "status": "active", "method": "text_layer",
            "source": {"page": page, "bbox": box}}


def _printed(values: list[tuple[str, list[float]]]) -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    for text, box in values:
        page.insert_text((box[0], box[3] - 2), text, fontsize=10)
    return doc


def _check(schema, doc, reads, confirmed, tiebreak):
    return validation.check_reextraction(schema, doc, reads=reads, text_confirmed=confirmed, tiebreak=tiebreak)


def test_a_value_ocr_outvotes_is_a_warning_when_the_printed_figure_reads_as_it():
    box = [100.0, 100.0, 130.0, 112.0]
    doc = _printed([("5,951", box)])
    schema = {"figures": {"p1f1": _fig("p1f1", "5,951", box)}}
    asked = []

    def reader(crops):
        asked.extend(crops)
        return {f["id"]: "5,951" for f, _png in crops}
    issues = _check(schema, doc, {"p1f1": ["9,951", "5,991", "9,951", "0,951", "9,951"]}, {"p1f1"}, reader)
    (i,) = issues
    assert i.severity == "warning" and "text layer" in i.message and "5,951" in i.actual and "9,951" in i.actual
    (f, png), = asked
    assert f["id"] == "p1f1" and png[:8] == b"\x89PNG\r\n\x1a\n"


def test_a_value_ocr_outvotes_stays_blocking_when_the_printed_figure_reads_as_the_ocr_does():
    box = [100.0, 100.0, 130.0, 112.0]
    schema = {"figures": {"p1f1": _fig("p1f1", "5,951", box)}}
    reads = {"p1f1": ["9,951", "9,951", "9,951"]}
    for answer in ({"p1f1": "9,951"}, {"p1f1": ""}, {"p1f1": None}, {}):
        (i,) = _check(schema, _printed([("5,951", box)]), reads, {"p1f1"}, lambda crops, a=answer: a)
        assert i.severity == "blocking"

    def down(crops):
        raise RuntimeError("no provider answered")
    (i,) = _check(schema, _printed([("5,951", box)]), reads, {"p1f1"}, down)
    assert i.severity == "blocking"


def test_a_value_only_one_pdf_parser_confirms_is_never_asked_about():
    box = [100.0, 100.0, 130.0, 112.0]
    schema = {"figures": {"p1f1": _fig("p1f1", "5,951", box)}}
    asked = []
    (i,) = _check(schema, _printed([("5,951", box)]), {"p1f1": ["9,951"] * 3}, set(),
                  lambda crops: asked.extend(crops) or {})
    assert i.severity == "blocking" and asked == []


def test_a_hidden_text_layer_over_a_different_print_stays_blocking():
    # (the guard the rule keeps: the text layer, so both PDF parsers, say 46.20; the page prints
    # 48.20, as a picture; one more reading of the print gives 48.20, not the value)
    box = [100.0, 100.0, 140.0, 114.0]
    src = pymupdf.open()
    sp = src.new_page(width=600, height=800)
    sp.insert_text((box[0], box[3] - 2), "48.20", fontsize=11)
    pix = sp.get_pixmap(dpi=300, clip=pymupdf.Rect(box))
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    page.insert_image(pymupdf.Rect(box), stream=pix.tobytes("png"))
    page.insert_text((box[0], box[3] - 2), "46.20", fontsize=11, render_mode=3)      # (invisible text)
    assert "46.20" in page.get_text() and "48.20" not in page.get_text()
    schema = {"figures": {"p1f1": _fig("p1f1", "46.20", box)}}
    seen = []

    def reader(crops):                                  # (reads the printed picture, as a person would)
        out = {}
        for f, png in crops:
            text, _conf = ocr.ocr_image(Image.open(io.BytesIO(png)).convert("L"), psm=7)
            seen.append(text)
            out[f["id"]] = text
        return out
    (i,) = _check(schema, doc, {"p1f1": ["48.20", "48.20", "48.20"]}, {"p1f1"}, reader)
    assert i.severity == "blocking"
    assert seen and "46.20" not in seen[0]


def test_at_most_tiebreak_max_values_a_report_are_asked_about():
    n = validation.TIEBREAK_MAX + 3
    boxes = [[100.0, 20.0 + 14 * k, 130.0, 32.0 + 14 * k] for k in range(n)]
    doc = _printed([("5,951", b) for b in boxes])
    figs = {f"p1f{k:02d}": _fig(f"p1f{k:02d}", "5,951", b) for k, b in enumerate(boxes)}
    asked = []

    def reader(crops):
        asked.extend(f["id"] for f, _png in crops)
        return {f["id"]: "5,951" for f, _png in crops}
    issues = _check({"figures": figs}, doc, {k: ["9,951"] * 3 for k in figs}, set(figs), reader)
    assert len(asked) == validation.TIEBREAK_MAX and asked == sorted(figs)[:validation.TIEBREAK_MAX]
    assert sum(i.severity == "warning" for i in issues) == validation.TIEBREAK_MAX
    assert sorted(i.fid for i in issues if i.severity == "blocking") == sorted(figs)[validation.TIEBREAK_MAX:]


def test_a_value_ocr_misreads_now_and_then_is_still_a_warning_without_asking():
    # (fewer than half the readings contradict it: the rule as it was, no reading asked for)
    box = [100.0, 100.0, 130.0, 112.0]
    schema = {"figures": {"p1f1": _fig("p1f1", "5,951", box)}}
    asked = []
    (i,) = _check(schema, _printed([("5,951", box)]), {"p1f1": ["15,951", "5,9511", "9,951"]}, {"p1f1"},
                  lambda crops: asked.extend(crops) or {})
    assert i.severity == "warning" and asked == []


def test_the_figure_reading_sends_the_picture_only_and_keeps_its_answer_by_the_crop(tmp_path):
    from app.v2 import label as lb
    sent = []

    def call(parts, schema, *, provider):
        sent.append(parts)
        return {"candidates": [{"content": {"parts": [{"text": '{"value": "5,951"}'}]}}]}
    provider = lb.Provider("gmi", "google/" + lb.DEFAULT_MODEL, "k", "https://example.test", 2)
    f = _fig("p7f145", "5,951", [100.0, 100.0, 130.0, 112.0], page=7)
    png = _printed([("5,951", [100.0, 100.0, 130.0, 112.0])])[0].get_pixmap(dpi=144).tobytes("png")
    got, stats = lb.read_figures([(f, png)], sha="ab" * 32, provider=provider, cache_dir=str(tmp_path), call=call)
    assert got == {"p7f145": "5,951"} and stats["calls"] == 1 and stats["cached"] == 0
    (parts,) = sent
    words = " ".join(p.get("text", "") for p in parts)
    assert "5,951" not in words and "5951" not in words and any("inline_data" in p for p in parts)
    again, stats2 = lb.read_figures([(f, png)], sha="ab" * 32, provider=provider, cache_dir=str(tmp_path), call=call)
    assert again == got and stats2["cached"] == 1 and stats2["calls"] == 0 and len(sent) == 1

    def fails(parts, schema, *, provider):
        raise lb.LabelError("HTTP 503")
    other = _printed([("2,576", [100.0, 100.0, 130.0, 112.0])])[0].get_pixmap(dpi=144).tobytes("png")
    none, stats3 = lb.read_figures([(f, other)], sha="ab" * 32, provider=provider, cache_dir=str(tmp_path), call=fails)
    assert none == {"p7f145": None} and stats3["failed"] == 1


def test_a_date_ocr_outvotes_is_read_and_compared_as_a_date():
    # (Ten Years at a Glance p1: "1st July 2017", most OCR readings with other digits; read as a
    # number it was "1")
    box = [283.0, 369.7, 322.4, 378.8]
    f = _fig("p1f143", "1st July 2017", box)
    f["kind"] = "date"
    schema = {"figures": {"p1f143": f}}
    reads = {"p1f143": ["7 1s 2011", "1 Jly 2011", "11 2011"]}
    for answer, severity in (("1st July 2017", "warning"), ("01-07-2017", "warning"), ("1 July 2017", "warning"),
                             ("1", "blocking"), ("1st June 2017", "blocking"), ("", "blocking")):
        (i,) = _check(schema, _printed([("1st July 2017", box)]), reads, {"p1f143"}, lambda crops, a=answer: {"p1f143": a})
        assert i.severity == severity, answer


def test_a_date_is_asked_for_as_a_date_and_a_number_as_a_number(tmp_path):
    from app.v2 import label as lb
    sent = []

    def call(parts, schema, *, provider):
        sent.append(parts[0]["text"])
        return {"candidates": [{"content": {"parts": [{"text": '{"value": "x"}'}]}}]}
    provider = lb.Provider("gmi", "google/" + lb.DEFAULT_MODEL, "k", "https://example.test", 2)
    png = _printed([("1st July 2017", [100.0, 100.0, 160.0, 112.0])])[0].get_pixmap(dpi=144).tobytes("png")
    day = _fig("p1f1", "1st July 2017", [100.0, 100.0, 160.0, 112.0])
    day["kind"] = "date"
    lb.read_figures([(day, png)], sha="cd" * 32, provider=provider, cache_dir=str(tmp_path), call=call)
    lb.read_figures([(_fig("p1f2", "5,951", [100.0, 100.0, 160.0, 112.0]), png)], sha="cd" * 32, provider=provider,
                    cache_dir=str(tmp_path), call=call)
    assert sent == [lb.FIGURE_DATE_PROMPT, lb.FIGURE_PROMPT] and "date" in sent[0] and "1st July 2017" not in sent[0]


def test_a_value_printed_over_two_lines_is_read_from_its_parts():
    # (the financial statements' p16: "31st March, / 2026" wrapped under a column head; the crop
    # holds both parts side by side, as the OCR reads it)
    doc = _printed([("31st March,", [100.0, 100.0, 150.0, 112.0]), ("2026", [100.0, 114.0, 125.0, 126.0])])
    f = _fig("p1f3", "31st March, 2026", [100.0, 100.0, 150.0, 126.0])
    f["kind"] = "date"
    f["source"]["parts"] = [[100.0, 100.0, 150.0, 112.0], [100.0, 114.0, 125.0, 126.0]]
    png = validation.tiebreak_crop(doc, f)
    im = Image.open(io.BytesIO(png))
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and im.width > im.height * 3
    asked = []
    (i,) = _check({"figures": {"p1f3": f}}, doc, {"p1f3": ["3s, 2026", "3s, 2026", "ss, 2005"]}, {"p1f3"},
                  lambda crops: asked.extend(crops) or {"p1f3": "31st March, 2026"})
    assert i.severity == "warning" and len(asked) == 1

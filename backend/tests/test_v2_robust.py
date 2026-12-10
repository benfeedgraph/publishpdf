"""v2 on odd PDFs: the robustness run's findings, one test each."""

from app import validation
from app.v2.verify import same_text


def test_a_title_with_a_zero_width_space_in_the_pdf_is_the_same_title():
    # the PDF sets "Ltd.​" (a zero-width space after it); the model types the title without it
    assert same_text("Procter & Gamble Hygiene and Health Care Ltd.", "Procter & Gamble Hygiene and Health Care Ltd.​")
    assert same_text("Annual Re­port", "Annual Report")          # a soft hyphen
    assert not same_text("Annual Report", "Annual Reports")


def test_a_title_in_full_width_or_compatibility_characters_is_the_same_title():
    # a Japanese PDF prints full-width digits and brackets and a Kangxi radical; the model types
    # the ordinary forms
    assert same_text("2026年3月期第2四半期決算", "2026年３月期第２四半期決算")
    assert same_text("所在地別営業利益（６ヶ月累計）", "所在地別営業利益(６ヶ月累計)")
    assert same_text("中国事業/金融セグメント", "中国事業/\u2fa6融セグメント")
    assert not same_text("2026年3月期", "2026年4月期")


def test_a_note_mark_set_against_a_word_is_found_at_its_place():
    # the text layer reads "years1" as one word; the figure is the raised "1" at its end, with
    # the box of that one character (09_, 11_, 13_: "months5", "Ertragslage1", "CO2-Emissionen")
    words = [("years1", [427.2, 124.0, 459.0, 139.5]), ("the", [435.7, 109.6, 452.9, 125.1])]
    found = validation._words_in(words, [454.7, 124.69, 459.03, 135.06])
    assert found == ["years1"] and "1" in " ".join(found)
    # a figure in its own word is found as before, and a place with no word holds nothing
    assert validation._words_in([("956", [311.2, 73.8, 338.0, 91.4])], [311.2, 73.8, 338.0, 91.4]) == ["956"]
    assert validation._words_in(words, [600, 600, 610, 610]) == []
    # a currency sign set a hair lower than its number (another font) is still on the same line,
    # before it (01_ p13: "₹ 956" was read as "956 ₹")
    assert validation._words_in([("956", [311.2, 73.8, 338.0, 91.4]), ("₹", [298.7, 74.04, 306.6, 91.5])],
                                [298.67, 73.8, 337.97, 91.49]) == ["₹", "956"]
    # a figure wrapped onto the next line reads top line first
    assert validation._words_in([("2026", [50, 112, 75, 122]), ("30th", [50, 100, 70, 110]),
                                 ("September", [72, 100, 120, 110])], [50, 100, 120, 122]) == ["30th", "September", "2026"]


# ------------------------------------------------------------------ a comma as the decimal mark

def test_a_document_that_prints_decimal_commas_is_read_so():
    from app.extraction.numbers import decimal_comma, decimal_mark, try_parse_number
    german = ["Umsatz 16.039 Mio. €", "-3,2 %", "EBITDA 1.234,5", "Marge 10,1 %", "Q3 2025", "30.09.2025"]
    assert decimal_mark(german) == ","
    with decimal_comma():
        assert try_parse_number("1.234,5").value_str == "1234.5"
        assert try_parse_number("-3,2").value_str == "-3.2"
        assert try_parse_number("16.039").value_str == "16039"
        assert try_parse_number("(0,4)").negative
        assert try_parse_number("1.234,5").raw == "1.234,5"          # the raw text as printed
    # outside the block nothing changes
    assert try_parse_number("1,234.5").value_str == "1234.5" and try_parse_number("-3,2") is None


def test_a_document_that_prints_decimal_points_keeps_them():
    from app.extraction.numbers import decimal_mark
    assert decimal_mark(["Revenue 1,23,456.78", "12.5%", "1,234", "EPS 3.2", "30.09.2025"]) == "."
    assert decimal_mark(["No numbers here", "Q3 FY26"]) == "."


def test_a_mixed_document_goes_by_most_of_its_numbers():
    from app.extraction.numbers import decimal_mark
    # mostly point style, with one comma-decimal line (a quoted foreign figure): still a point
    assert decimal_mark(["1,234.5", "12.5%", "3,2", "45.6", "7,890"]) == "."
    # a single odd number is no style: "1,2024" (a note mark against a year)
    assert decimal_mark(["1,2024", "2026.06.16"]) == "."
    # mostly comma style, with one point-decimal number: a comma
    assert decimal_mark(["1.234,5", "-3,2 %", "10,1", "12.5", "4.567"]) == ","


def test_assemble_reads_a_decimal_comma_document_in_its_own_style():
    from app.v2.assemble import assemble
    lines = ["Umsatz 1.234,5 Mio. €", "Marge -3,2 % und 10,1 %", "Mitarbeiter 16.039"]
    pieces = [{"page": 1, "width": 600, "height": 800, "pieces": [
        {"id": f"p1-t{k}", "text": t, "bbox": [50, 40 + 20 * k, 50 + 6 * len(t), 52 + 20 * k], "size": 10}
        for k, t in enumerate(lines, 1)]}]
    labels = [{"page": 1, "page_title": "", "title_ids": [],
               "blocks": [{"type": "paragraph", "ids": [f"p1-t{k}"]} for k in range(1, 4)]}]
    meta = {"company": "Test Company", "report_type": "other", "fiscal_year": 2025, "period": "q3",
            "period_label": "Q3 FY2025", "currency": "EUR", "reporting_unit": "million",
            "source_pdf": {"sha256": "0" * 64, "filename": "x.pdf", "page_count": 1}, "version": 1}
    doc = assemble(pieces, labels, meta)
    figs = list(doc["figures"].values())
    value = {f["raw"].split(" ")[0]: f.get("value") for f in figs}
    assert value["1.234,5"] == "1234.5" and value["16.039"] == "16039" and value["-3,2"] == "-3.2"
    assert value["10,1"] == "10.1" and not any(f.get("unparsed_numeric") for f in figs)


# ------------------------------------------------------------------ exact word boxes on bullet lines

def test_a_bullet_line_keeps_its_words_exact_boxes(monkeypatch):
    # A symbol font draws the bullet under "z"; pieces reads it as "•" (pdf.font_marks), so the
    # piece says "• 98 PPPs". The words must be matched the same way, or the line's words are cut
    # from its box by share of characters and the figure "98" lands 3 pt off its real place
    # (sustainability report p14: the re-read then saw "9").
    import pymupdf

    from app.extraction import pdf as px
    from app.v2.run_assemble import attach_words

    doc = pymupdf.open()
    doc.new_page(width=600, height=800)
    data = doc.tobytes()
    words = [px.Word("z", (303.3, 609.9, 310.1, 619.9)), px.Word("98", (314.7, 609.8, 325.8, 620.0)),
             px.Word("PPPs", (328.0, 609.8, 352.0, 620.0))]
    monkeypatch.setattr(px, "text_layer_words", lambda page, **kw: (list(words), len(words), 0))

    def marks(pages):
        for pd in pages:
            pd.words[:] = [px.Word("•", w.bbox) if w.text == "z" else w for w in pd.words]
    monkeypatch.setattr(px, "font_marks", marks)
    pieces = [{"page": 1, "text": [{"id": "p1-t1", "text": "• 98 PPPs", "bbox": [303.3, 609.8, 352.0, 620.0]}]}]
    assert attach_words(data, pieces) == (1, 1)
    got = {w.text: w.bbox for w in pieces[0]["text"][0]["words"]}
    assert got["98"] == (314.7, 609.8, 325.8, 620.0)


# ------------------------------------------------------------------ a printed range of two numbers

def test_a_range_printed_in_the_text_layer_is_not_an_unreadable_number():
    from app import validation
    assert validation.printed_range("8-10") and validation.printed_range("30-60")
    assert validation.printed_range("(0.618-0.829)") and validation.printed_range("3–25")
    assert not validation.printed_range("55-00") and not validation.printed_range("10-10")
    assert not validation.printed_range("1,2,3") and not validation.printed_range("12-")
    figs = {k: {"id": k, "raw": raw, "method": method, "unparsed_numeric": True, "kind": "identifier",
                "status": "active", "confidence": 1.0, "source": {"page": 1, "bbox": [0, 0, 1, 1]}}
            for k, raw, method in (("f1", "8-10", "text_layer"), ("f2", "55-00", "text_layer"),
                                   ("f3", "45-55", "ocr"))}
    flagged = {i.fid for i in validation.check_low_confidence({"figures": figs}, 0.95)}
    assert flagged == {"f2", "f3"}          # a misread stays flagged; an OCR read stays flagged


# ------------------------------------------------------------------ the image re-read's wider crops

def test_the_re_read_tries_a_wider_crop_before_disagreeing(monkeypatch):
    # A thin "1" at the edge of the tight crop is lost ("17" read "7": AR narrative p3, in a
    # display face); a crop reaching a little to either side reads it. The match stays exact.
    import pymupdf
    from PIL import Image

    from app import validation
    from app.extraction import ocr

    doc = pymupdf.open()
    doc.new_page(width=600, height=800)
    fig = {"id": "f1", "raw": "17", "kind": "number", "method": "text_layer", "status": "active",
           "source": {"page": 1, "bbox": [100.0, 105.0, 111.0, 125.0]}}
    # each crop as an image 10 px per point of its width, so the reader can tell a wide one
    monkeypatch.setattr(ocr, "render", lambda page, dpi, clip=None: Image.new("L", (int(clip.width * 10), 50), 255))
    monkeypatch.setattr(ocr, "dark_on_light", lambda im: im)
    tight = (11 + 2 * 3) * 10
    monkeypatch.setattr(ocr, "read_batch", lambda ims, **how: ["7"] * len(ims))
    monkeypatch.setattr(ocr, "ocr_image", lambda im, psm=7, upscale=1: ("17" if im.width > tight + 5 else "7", 0.9))
    reads = validation.reextraction_reads([fig], doc, 1)["f1"]
    assert reads[-1] == "17" and all(r == "7" for r in reads[:-1])      # only the wide crop read it
    assert validation.reextraction_matches("17", reads[-1], "number")
    # a figure the wider crop still reads otherwise keeps its disagreement
    monkeypatch.setattr(ocr, "ocr_image", lambda im, psm=7, upscale=1: ("18" if im.width > tight + 5 else "7", 0.9))
    reads = validation.reextraction_reads([fig], doc, 1)["f1"]
    assert not any(validation.reextraction_matches("17", r, "number") for r in reads)

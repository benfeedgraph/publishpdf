"""Numbers printed up or down the page (a bar's value set along its bar) are read as text when the v2
reader asks for them, carry the way their line runs, and the figure checks read them that way too."""

import pymupdf

from app.extraction import pdf as px
from app.v2 import pieces as pc
from app import validation


def _pdf(with_word: bool = False) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((40, 40), "Revenue by quarter", fontsize=14)
    # a bar's value printed along the bar, reading upward
    page.insert_text((200, 220), "6,967", fontsize=12, rotate=90)
    if with_word:
        page.insert_text((300, 220), "Standalone", fontsize=10, rotate=90)
    data = doc.tobytes()
    doc.close()
    return data


def _page(data: bytes):
    return pymupdf.open(stream=data, filetype="pdf")


def test_default_reader_leaves_turned_numbers_to_the_picture():
    doc = _page(_pdf())
    words, _, _ = px.text_layer_words(doc[0])
    assert all(not any(c.isdigit() for c in w.text) for w in words if w.turned)
    assert "6,967" not in [w.text for w in words]


def test_turned_numbers_are_read_with_their_direction():
    doc = _page(_pdf())
    words, _, _ = px.text_layer_words(doc[0], turned_numbers=True)
    got = [w for w in words if w.text == "6,967"]
    assert len(got) == 1 and got[0].turned
    dx, dy = got[0].turn_dir
    assert abs(dx) < 0.1 and abs(dy) > 0.9
    # the words read across the page are exactly the ones the default reader gives
    plain, _, _ = px.text_layer_words(doc[0])
    assert [w.text for w in words if not w.turned] == [w.text for w in plain if not w.turned]


def test_turned_words_without_digits_are_unchanged():
    doc = _page(_pdf(with_word=True))
    a = [w.text for w in px.text_layer_words(doc[0])[0] if w.turned]
    b = [w.text for w in px.text_layer_words(doc[0], turned_numbers=True)[0] if w.turned and not any(c.isdigit() for c in w.text)]
    assert a == b == ["Standalone"]


def test_pieces_hold_the_turned_value_once_with_its_direction():
    pages = pc.pieces(_pdf())
    turned = [p for p in pages[0]["text"] if p.get("turned")]
    assert [p["text"] for p in turned] == ["6,967"]
    assert len(turned[0]["dir"]) == 2 and abs(turned[0]["dir"][1]) > 0.9
    texts = [p["text"] for p in pages[0]["text"]]
    assert texts.count("6,967") == 1


def _figure(bbox, turn):
    return {"id": "p1f1", "kind": "number", "raw": "6,967", "value": "6967", "status": "active",
            "method": "text_layer", "source": {"page": 1, "bbox": bbox, **({"turn": turn} if turn else {})}}


def test_traceability_finds_a_turned_value_at_its_place():
    data = _pdf()
    doc = _page(data)
    w = next(w for w in px.text_layer_words(doc[0], turned_numbers=True)[0] if w.text == "6,967")
    schema = {"figures": {"p1f1": _figure(list(w.bbox), list(w.turn_dir))}}
    artifact = {"pages": [{"page": 1, "method": "text_layer"}]}
    assert validation.check_traceability(schema, doc, artifact) == []


def test_traceability_reads_turned_numbers_only_on_pages_that_have_one(monkeypatch):
    # every other page is read the way the completeness check reads it, so one memo serves both
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page(width=400, height=300)
    asked = []
    real = px.text_layer_words

    def spy(page, **kw):
        asked.append((page.number + 1, kw.get("turned_numbers", False)))
        return real(page, **kw)
    monkeypatch.setattr(px, "text_layer_words", spy)
    figs = {"p2f1": {**_figure([195, 180, 210, 225], [0.0, -1.0]), "id": "p2f1"}}
    figs["p2f1"]["source"] = {**figs["p2f1"]["source"], "page": 2}
    artifact = {"pages": [{"page": n, "method": "text_layer"} for n in (1, 2, 3)]}
    validation.check_traceability({"figures": figs}, doc, artifact)
    assert asked == [(1, False), (2, True), (3, False)]


def test_second_parser_reads_a_turned_value_char_by_char_in_line_order():
    f = _figure([195, 180, 210, 225], [0.0, -1.0])
    # upward line: its first character is the lowest on the page
    chars = [("6", [198, 218, 208, 224]), (",", [198, 213, 208, 218]), ("9", [198, 206, 208, 212]),
             ("6", [198, 199, 208, 205]), ("7", [198, 192, 208, 198])]
    assert validation._turned_reads(f, {1: chars})
    # the same digits in another order are not the value
    wrong = [(t, b) for (t, _), b in zip(reversed(chars), [c[1] for c in chars])]
    assert not validation._turned_reads(f, {1: wrong})
    # a figure read across the page never takes this path
    assert not validation._turned_reads(_figure([195, 180, 210, 225], None), {1: chars})

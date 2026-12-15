"""A font that draws a sign on another character's key: the PDF's text layer says "`" where the page
shows "₹" (a rupee font typed on the grave-accent key). The words say what a reader sees, read from
the font program itself; the second parser reads the page the same way, so figures still match.
Also: a tab in the text layer is spacing, not an unreadable character."""

from __future__ import annotations

import struct
from pathlib import Path

import pymupdf

from app import validation
from app.extraction import glyphs
from app.extraction.pdf import _bad_char, text_layer_words

ARIMO = Path(glyphs.__file__).resolve().parents[1] / "render" / "assets" / "fonts" / "Arimo-Regular.ttf"


def _with_cmap(font: bytes, mapping: dict[int, int]) -> bytes:
    """The TrueType font with its character map replaced by `mapping` (code point -> glyph id)."""
    n = struct.unpack(">H", font[4:6])[0]
    tables = {}
    for i in range(n):
        tag, _, off, length = struct.unpack(">4sIII", font[12 + 16 * i: 28 + 16 * i])
        tables[tag] = font[off: off + length]
    groups = sorted(mapping.items())
    sub = struct.pack(">HHIII", 12, 0, 16 + 12 * len(groups), 0, len(groups)) + b"".join(
        struct.pack(">III", cp, cp, gid) for cp, gid in groups)
    tables[b"cmap"] = struct.pack(">HHHHI", 0, 1, 3, 10, 12) + sub
    head = struct.pack(">IHHHH", 0x00010000, len(tables), 0, 0, 0)
    offset = 12 + 16 * len(tables)
    records, body = b"", b""
    for tag in sorted(tables):
        data = tables[tag]
        records += struct.pack(">4sIII", tag, 0, offset + len(body), len(data))
        body += data + b"\0" * (-len(data) % 4)
    return head + records + body


FONTS = ARIMO.parent


def _sign_on_key(sign: str, key: str, face_file: Path = ARIMO) -> bytes:
    """A font like the rupee fonts used in Indian financial statements: its `key` draws `sign`."""
    face = pymupdf.Font(fontfile=str(face_file))
    mapping = {cp: face.has_glyph(cp) for cp in face.valid_codepoints()}
    mapping[ord(key)] = face.has_glyph(ord(sign))
    return _with_cmap(face_file.read_bytes(), mapping)


def _rupee_on_grave_key() -> bytes:
    return _sign_on_key("₹", "`")


def _pdf(text: str, font: bytes | None = None) -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=200)
    if font is None:
        page.insert_text((40, 80), text, fontsize=12, fontname="F0", fontfile=str(ARIMO))
    else:
        page.insert_font(fontname="F1", fontbuffer=font)
        page.insert_text((40, 80), text, fontsize=12, fontname="F1")
    doc = pymupdf.open("pdf", doc.tobytes())
    if font is not None:
        # as in the real files, the text layer (ToUnicode) names the key ("`"), not the sign ("₹")
        xref = doc[0].get_fonts()[0][0]
        kind, cmap = doc.xref_get_key(xref, "ToUnicode")
        if kind == "xref":
            # a fresh map: each glyph drawn names the character typed (the key for the sign)
            face = pymupdf.Font(fontbuffer=font)
            pairs = sorted({(face.has_glyph(ord(c)), ord(c)) for c in text if not c.isspace()} | {(face.has_glyph(32), 32)})
            body = "".join(f"<{g:04X}> <{u:04X}>\n" for g, u in pairs)
            doc.update_stream(int(cmap.split()[0]), (
                "/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CIDSystemInfo << /Registry (Adobe) "
                "/Ordering (UCS) /Supplement 0 >> def /CMapName /Adobe-Identity-UCS def /CMapType 2 def\n"
                f"1 begincodespacerange <0000> <FFFF> endcodespacerange\n{len(pairs)} beginbfchar\n{body}endbfchar\n"
                "endcmap CMapName currentdict /CMap defineresource pop end end\n").encode())
        doc = pymupdf.open("pdf", doc.tobytes())
    return doc


def test_the_text_layer_names_the_key_but_the_page_shows_the_sign():
    doc = _pdf("(` in Crores) `1,234", _rupee_on_grave_key())
    assert "`" in doc[0].get_text()          # what the text layer itself says
    words, _, _ = text_layer_words(doc[0])
    assert [w.text for w in words] == ["(₹", "in", "Crores)", "₹1,234"]


def test_another_face_and_another_sign_are_read_the_same_way():
    # Poppins (not the site face) with its yen sign on the "^" key: the page's own letters, set in
    # Poppins, calibrate how close a Poppins glyph comes to the site face's
    font = _sign_on_key("¥", "^", FONTS / "Poppins-Regular.ttf")
    doc = _pdf("Dividend ^120 per share in Tokyo", font)
    assert "^120" in doc[0].get_text()
    assert [w.text for w in text_layer_words(doc[0])[0]][:2] == ["Dividend", "¥120"]


def test_a_sign_drawn_too_differently_to_be_sure_of_stays_as_the_text_layer_says():
    # Libre Bodoni's rupee looks more like a "T" than like the site face's rupee: no evidence, no change
    font = _sign_on_key("₹", "`", FONTS / "LibreBodoni.ttf")
    doc = _pdf("Revenue in Crores `1,234 and more words here", font)
    assert "`1,234" in [w.text for w in text_layer_words(doc[0])[0]]


def test_an_ordinary_font_keeps_its_characters():
    doc = _pdf("(` in Crores) $5 € 10% * # @ ^ ~ |")
    words, _, _ = text_layer_words(doc[0])
    assert " ".join(w.text for w in words) == "(` in Crores) $5 € 10% * # @ ^ ~ |"


def test_letters_and_digits_are_never_re_read():
    assert not glyphs.candidate("a") and not glyphs.candidate("7") and not glyphs.candidate(" ")
    assert glyphs.candidate("`") and glyphs.candidate("%")


def test_the_second_parser_reads_the_sign_as_drawn_so_the_figure_still_matches():
    doc = _pdf("Revenue `1,234", _rupee_on_grave_key())
    words = text_layer_words(doc[0])[0]
    fig = next(w for w in words if "1,234" in w.text)
    assert fig.text == "₹1,234"
    schema = {"figures": {"f1": {"id": "f1", "raw": fig.text, "kind": "number", "status": "active",
                                 "source": {"page": 1, "bbox": list(fig.bbox)}}}}
    artifact = {"pages": [{"page": 1, "method": "text_layer"}]}
    assert validation.check_second_parser(schema, doc.tobytes(), artifact) == []
    assert validation.check_traceability(schema, doc, artifact) == []


class _Page:
    """Just what text_layer_words reads: one line of characters, 5 pt apart."""

    def __init__(self, text: str):
        self.text = text

    def get_text(self, kind, flags=0):
        chars = [{"c": c, "bbox": (10 + 5 * i, 100, 15 + 5 * i, 110)} for i, c in enumerate(self.text)]
        return {"blocks": [{"type": 0, "lines": [{"dir": (1.0, 0.0), "spans": [
            {"size": 10.0, "flags": 0, "font": "Helvetica", "chars": chars}]}]}]}


def test_a_tab_is_spacing_not_an_unreadable_character():
    assert not _bad_char("\t") and not _bad_char(" ")
    assert _bad_char("\x07") and _bad_char("\ufffd") and _bad_char("\ue001")
    # tabbed line items ("(a)<tab>Property, Plant and Equipment"): words split at the tab, and the
    # tabs don't count towards the "text layer unusable" share that sends a page to OCR; a control
    # character ("\x08") does count, and is never printed, so it is no word (test_statement_tables)
    words, total, bad = text_layer_words(_Page("(a)\tProperty, Plant\t\x08"))
    assert [w.text for w in words] == ["(a)", "Property,", "Plant"]
    assert total == 21 and bad == 1


def test_a_sign_set_with_its_bracket_in_the_symbol_font_is_read_as_signs():
    """"(₹" set in the rupee font, "cr.)" in the text face: the rupee font's span holds the sign and
    the bracket round it, so the web page sets it as text ("(₹ cr.)"), never leaving it in pixels."""
    from app.render import pages
    doc = _pdf("Revenue in Crores and more words here\n(`", _rupee_on_grave_key())
    raw = pages.read_as_drawn(doc[0], doc[0].get_text("rawdict"))
    spans = {"".join(c["c"] for c in s["chars"]).strip(): s for b in raw["blocks"] for ln in b.get("lines", ())
             for s in ln["spans"]}
    assert spans["(₹"].get("signs") and not spans["Revenue in Crores and more words here"].get("signs")


def test_a_rupee_font_is_read_as_rupees_by_its_name_where_its_glyphs_cant_be_compared():
    """Its glyph can't always be drawn to compare (a Type 3 or unembedded font, a page with too few
    letters to calibrate on): a font named for the rupee still says "₹" for its backtick, and
    another font's backtick stays a backtick."""
    doc = pymupdf.open()
    page = doc.new_page()
    got = glyphs.page_rereads(page, {"Rupee_Foradian": {"`", "1", ","}, "ABCDEF+RupeeForadian": {"`"},
                                     "Arial": {"`", "1"}})
    assert got == {"Rupee_Foradian": {"`": "₹"}, "ABCDEF+RupeeForadian": {"`": "₹"}}

"""A font that draws a sign on another character's key: the PDF's text layer says "`" where the page
shows "₹" (a rupee font typed on the grave-accent key). The words say what a reader sees, read from
the font program itself; the second parser reads the page the same way, so figures still match.
Also: a tab in the text layer is spacing, not an unreadable character."""

from __future__ import annotations

import re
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


def _rupee_on_grave_key() -> bytes:
    """A font like the rupee fonts used in Indian financial statements: its "`" draws "₹"."""
    face = pymupdf.Font(fontfile=str(ARIMO))
    mapping = {cp: face.has_glyph(cp) for cp in face.valid_codepoints()}
    mapping[ord("`")] = face.has_glyph(0x20B9)
    return _with_cmap(ARIMO.read_bytes(), mapping)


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
        # as in the real files, the text layer (ToUnicode) names the key: "`", not "₹"
        xref = doc[0].get_fonts()[0][0]
        kind, cmap = doc.xref_get_key(xref, "ToUnicode")
        if kind == "xref":
            cm = int(cmap.split()[0])
            doc.update_stream(cm, re.sub(rb"<20[bB]9>", b"<0060>", doc.xref_stream(cm)))
        doc = pymupdf.open("pdf", doc.tobytes())
    return doc


def test_the_text_layer_names_the_key_but_the_page_shows_the_sign():
    doc = _pdf("(` in Crores) `1,234", _rupee_on_grave_key())
    assert "`" in doc[0].get_text()          # what the text layer itself says
    words, _, _ = text_layer_words(doc[0])
    assert [w.text for w in words] == ["(₹", "in", "Crores)", "₹1,234"]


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
    # tabs don't count towards the "text layer unusable" share that sends a page to OCR
    words, total, bad = text_layer_words(_Page("(a)\tProperty, Plant\t\x08"))
    assert [w.text for w in words] == ["(a)", "Property,", "Plant", "\x08"]
    assert total == 21 and bad == 1

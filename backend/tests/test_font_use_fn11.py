"""Which fonts a document draws symbols in, not text, is read from the document itself — how it
uses each font and what the font's own program maps — never from the font's name
(app/extraction/pdf.py, symbol_fonts). A digit set in such a font is an icon, never a number
(noise.icon_font_words); its glyphs stay in the page's artwork, never re-set in the site's text
face (render/pages.py page_pieces), except direction marks that read as themselves.

A font that draws a sign on another character's key (a rupee font: "`" drawn as "₹") is a text
face whose key is read as drawn (extraction.glyphs): its sign is shown as text.

Synthetic PDFs: the site face, Arimo, with its character map rewritten."""

from __future__ import annotations

import struct

import pymupdf

from app.extraction import noise
from app.extraction.pdf import lone_glyph_fonts, read_pages, symbol_fonts
from app.render import pages
from tests.test_drawn_glyphs import ARIMO, FONTS, _sign_on_key, _with_cmap

BOLD = FONTS / "Arimo-Bold.ttf"


def _symbol_map(font: bytes) -> bytes:
    """The font with its one character map subtable relabelled as a symbol map, (3, 0): its glyphs
    are filed under codes of its own, as an icon font's are, not under Unicode."""
    out = bytearray(font)
    for i in range(struct.unpack(">H", font[4:6])[0]):
        tag, _, off, _ = struct.unpack(">4sIII", font[12 + 16 * i: 28 + 16 * i])
        if tag == b"cmap":
            assert struct.unpack(">HH", font[off + 4: off + 8]) == (3, 10)
            out[off + 6: off + 8] = struct.pack(">H", 0)
    return bytes(out)


def _icon_font() -> tuple[bytes, dict[str, int]]:
    """A pictogram font as word processors embed one: its glyphs (here a few of Arimo's shapes)
    under private-use codes U+F0xx. Returns the font with a Unicode map (so text can be set in it)
    and {private-use character: glyph id}."""
    face = pymupdf.Font(fontfile=str(ARIMO))
    shapes = {0xF028: "@", 0xF038: "#", 0xF0E0: "&", 0xF061: "a", 0xF062: "b"}
    mapping = {cp: face.has_glyph(ord(c)) for cp, c in shapes.items()}
    return _with_cmap(ARIMO.read_bytes(), mapping), {chr(cp): g for cp, g in mapping.items()}


def _to_unicode(doc: pymupdf.Document, xref: int, pairs: dict[int, str]) -> None:
    """Rewrite a composite font's ToUnicode: each glyph id names the character given."""
    kind, cmap = doc.xref_get_key(xref, "ToUnicode")
    assert kind == "xref"
    body = "".join(f"<{g:04X}> <{''.join(f'{ord(c):04X}' for c in u)}>\n" for g, u in sorted(pairs.items()))
    doc.update_stream(int(cmap.split()[0]), (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CIDSystemInfo << /Registry (Adobe) "
        "/Ordering (UCS) /Supplement 0 >> def /CMapName /Adobe-Identity-UCS def /CMapType 2 def\n"
        f"1 begincodespacerange <0000> <FFFF> endcodespacerange\n{len(pairs)} beginbfchar\n{body}endbfchar\n"
        "endcmap CMapName currentdict /CMap defineresource pop end end\n").encode())


def _font_file(doc: pymupdf.Document, xref: int) -> int:
    """The xref of a composite font's embedded program."""
    desc = int(doc.xref_get_key(xref, "DescendantFonts")[1].strip("[] ").split()[0])
    fd = int(doc.xref_get_key(desc, "FontDescriptor")[1].split()[0])
    return int(doc.xref_get_key(fd, "FontFile2")[1].split()[0])


def _icon_pdf(lines: list[tuple[str, str]], names: dict[str, str] | None = None,
              symbol_map: bool = True) -> pymupdf.Document:
    """A page of `lines`, each (icon glyphs, text after them): the icons in the pictogram font, the
    text in Arimo Bold. `names`: what the text layer (ToUnicode) names each icon glyph — "8" for
    the glyph a word processor files under U+F038, as when an icon is typed on the "8" key; by
    default its private-use code. `symbol_map`: the embedded program keeps its glyphs under a
    symbol map, as the icon fonts in real files do."""
    icon, gids = _icon_font()
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_font(fontname="F0", fontbuffer=BOLD.read_bytes())
    page.insert_font(fontname="F1", fontbuffer=icon)
    page.insert_text((40, 40), "Contact the company secretary for more details", fontsize=11, fontname="F0")
    for i, (glyphs_, text) in enumerate(lines):
        y = 80 + 30 * i
        if glyphs_:
            page.insert_text((40, y), glyphs_, fontsize=11, fontname="F1")
        page.insert_text((62, y), text, fontsize=11, fontname="F0")
    doc = pymupdf.open("pdf", doc.tobytes())
    xref = next(f[0] for f in doc[0].get_fonts(full=True) if f[4] == "F1")
    _to_unicode(doc, xref, {g: (names or {}).get(c, c) for c, g in gids.items()} | {3: " "})
    if symbol_map:
        doc.update_stream(_font_file(doc, xref), _symbol_map(icon))
    return pymupdf.open("pdf", doc.tobytes())


def _font_of(doc: pymupdf.Document, text: str) -> str:
    raw = doc[0].get_text("rawdict")
    return next(sp["font"] for b in raw["blocks"] for ln in b.get("lines", ()) for sp in ln["spans"]
                if "".join(c["c"] for c in sp["chars"]).strip() == text)


def _pieces(doc: pymupdf.Document) -> list[str]:
    return [p.text for p in pages.page_pieces(doc[0], {"figures": {}}, 1)]


# ------------------------------------------------------------------ icon fonts


def test_a_digit_typed_in_an_icon_font_is_an_icon_never_a_number():
    # a phone glyph filed under U+F038, which the text layer names "8" (the key it was typed on)
    doc = _icon_pdf([("\uf038", "Call 1800 425 0019"), ("\uf028", "Write to us")], names={"\uf038": "8", "\uf028": "("})
    icon = _font_of(doc, "8")
    assert symbol_fonts(doc) == frozenset({icon})
    pd = read_pages(doc)[0]
    assert pd.symbol_fonts == frozenset({icon})
    found = noise.noise_words([pd])[1]
    reasons = {w.text: found[id(w)] for w in pd.words if id(w) in found}
    assert reasons.get("8") == "icon_font"
    assert all(reasons.get(t) != "icon_font" for t in ("1800", "425", "0019"))
    # the icons stay in the page's artwork; the words beside them are set as text
    shown = " ".join(_pieces(doc))
    assert "(" not in shown and "Write to us" in shown


def test_an_icon_font_named_by_its_private_use_codes_is_a_symbol_font():
    doc = _icon_pdf([("\uf0e0", "investors@example.com")])
    assert symbol_fonts(doc) == frozenset({_font_of(doc, "\uf0e0")})


def test_an_icon_font_with_no_symbol_map_is_read_by_the_codes_it_draws():
    # the same glyphs under Unicode private-use codes (the program draws exactly what is named):
    # a private-use code is an icon's own code whatever the map
    doc = _icon_pdf([("\uf0e0", "investors@example.com")], symbol_map=False)
    assert symbol_fonts(doc) == frozenset({_font_of(doc, "\uf0e0")})


def test_a_symbol_fonts_arrow_that_reads_as_itself_is_set_as_text():
    doc = _icon_pdf([("\uf028", "Revenue up")], names={"\uf028": "→"})
    assert symbol_fonts(doc) == frozenset({_font_of(doc, "→")})
    assert "→" in _pieces(doc)


def test_a_font_that_sets_a_word_is_a_text_face():
    # the same font sets "ab" somewhere in the document: it sets words, so it is a text face
    doc = _icon_pdf([("\uf038", "Call us"), ("\uf061\uf062", "and more")],
                    names={"\uf038": "8", "\uf061": "a", "\uf062": "b"})
    assert symbol_fonts(doc) == frozenset()
    pd = read_pages(doc)[0]
    assert "icon_font" not in noise.noise_words([pd])[1].values()


# ------------------------------------------------------------------ text faces


def test_a_text_face_used_only_for_a_bullet_and_a_lone_digit_is_a_text_face():
    # Arimo sets nothing but "•" and "3" here, Arimo Bold the words: Arimo draws both under their
    # own codes, so its "3" is a number
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=200)
    page.insert_font(fontname="F0", fontbuffer=BOLD.read_bytes())
    page.insert_font(fontname="F1", fontbuffer=ARIMO.read_bytes())
    page.insert_text((40, 40), "Stores opened this quarter", fontsize=11, fontname="F0")
    page.insert_text((40, 80), "•", fontsize=11, fontname="F1")
    page.insert_text((60, 80), "New markets entered", fontsize=11, fontname="F0")
    page.insert_text((200, 80), "3", fontsize=11, fontname="F1")
    page.insert_text((240, 80), "+", fontsize=11, fontname="F1")
    doc = pymupdf.open("pdf", doc.tobytes())
    assert symbol_fonts(doc) == frozenset()
    pd = read_pages(doc)[0]
    assert "icon_font" not in noise.noise_words([pd])[1].values()
    # (its "+", a sign set alone, is read as the very "+" it draws: set as text)
    shown = _pieces(doc)
    assert "•" in " ".join(shown) and "+" in shown


def _rupee_pdf(lines: list[tuple[str, str, str]], heading: str = "Revenue from operations for the quarter") -> pymupdf.Document:
    """A page of lines (text before, the part set in the rupee font, text after): a rupee font
    (Arimo with the rupee sign's glyph on the grave-accent key), the rest — and the `heading` —
    in Arimo Bold."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_font(fontname="F0", fontbuffer=BOLD.read_bytes())
    page.insert_font(fontname="F1", fontbuffer=_sign_on_key("₹", "`"))
    if heading:
        page.insert_text((40, 40), heading, fontsize=11, fontname="F0")
    for i, (before, rupee, after) in enumerate(lines):
        y, x = 80 + 30 * i, 40.0
        for text, f in ((before, "F0"), (rupee, "F1"), (after, "F0")):
            if text:
                page.insert_text((x, y), text, fontsize=11, fontname=f)
                x += pymupdf.Font(fontbuffer=BOLD.read_bytes()).text_length(text, 11) + 8
    doc = pymupdf.open("pdf", doc.tobytes())
    # as in the real files, the text layer (ToUnicode) names the key ("`"), not the sign ("₹")
    xref = next(f[0] for f in doc[0].get_fonts(full=True) if f[4] == "F1")
    face = pymupdf.Font(fontbuffer=_sign_on_key("₹", "`"))
    keys = {c for _, r, _ in lines for c in r} | {" "}
    _to_unicode(doc, xref, {face.has_glyph(ord(c)): c for c in keys})
    return pymupdf.open("pdf", doc.tobytes())


def test_a_rupee_font_is_a_text_face_whose_key_reads_as_the_sign_it_draws():
    doc = _rupee_pdf([("Total", "`", "1,234 crore")])
    assert _font_of(doc, "`")
    # it draws the character it is named for under that character's own code: no symbol font,
    # and the sign it draws there is shown as text, read as drawn
    assert symbol_fonts(doc) == frozenset()
    assert "₹" in _pieces(doc)
    pd = read_pages(doc)[0]
    assert "₹" in [w.text for w in pd.words]
    assert "icon_font" not in noise.noise_words([pd])[1].values()


def test_a_unit_set_wholly_in_the_rupee_font_is_shown_as_text():
    # "(₹ cr.)" set wholly in the rupee font: its letters are letters, its key reads as the sign
    doc = _rupee_pdf([("Net Revenue", "(` cr.)", "")])
    assert symbol_fonts(doc) == frozenset()
    assert any("(₹ cr.)" in t for t in _pieces(doc))


def test_a_rupee_key_nobody_can_read_stays_in_the_artwork():
    # a page holding nothing but the rupee font's "`": no letters to calibrate how its glyph
    # compares with the site face, so it is read neither as "₹" nor as "`" — it stays in the
    # page's artwork, never set as the grave accent the text layer names
    doc = _rupee_pdf([("", "`", "")], heading="")
    rupee = _font_of(doc, "`")
    assert lone_glyph_fonts(doc) == frozenset({rupee}) and symbol_fonts(doc) == frozenset()
    raw = pages.read_as_drawn(doc[0], doc[0].get_text("rawdict"))
    span = next(sp for b in raw["blocks"] for ln in b.get("lines", ()) for sp in ln["spans"] if sp["font"] == rupee)
    assert span["unread"] and not span.get("signs")
    assert not any("`" in t or "₹" in t for t in _pieces(doc))
    # with text on the page to calibrate the reading, the same glyph is read as the sign it draws
    doc = _rupee_pdf([("", "`", "")])
    assert "₹" in _pieces(doc)

"""Characters a font draws differently from what its text layer says.

A PDF's text layer says which character each glyph stands for, but the font program decides the
shape a reader sees. Fonts made to type one sign on an ordinary keyboard key put that sign's shape
on a punctuation key: the text layer then says "`" (the key) where the page shows "₹" (the sign),
and the web page would print "(` in Crores)". The font program itself is the evidence: its glyph
for that character is drawn, and compared with the same character, and with every symbol, as the
site's own text face draws them. When the glyph is clearly not the character the text layer names
and clearly is one particular symbol, the words say that symbol.

Only characters that are neither letters nor digits are re-read, and only into symbols (Unicode
category S*: currency signs, arrows, ticks): words, numbers and their digits are never changed."""

from __future__ import annotations

import io
import unicodedata
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

# The site's own text face (render/pages.py FACES "sans"): the character must look on the web page
# as it does in the PDF, so it is what the PDF's glyph is compared with.
_FACES = [Path(__file__).resolve().parents[1] / "render" / "assets" / "fonts" / f
          for f in ("Arimo-Regular.ttf", "Arimo-Bold.ttf")]
EM = 48                 # px per em for the comparison; plenty for shapes this different
# Ink overlap (shared ink / all ink, 0..1) of two drawings in the same em frame. Measured on real
# fonts against the site face: a font's own punctuation and letters overlap their counterpart by
# 0.34 or more (Calibri, Times and Bodoni included); a sign put on another key overlaps that key's
# character by under 0.1 ("`" in a rupee font: 0.09) and its own sign by about 0.6 (next best,
# "T", 0.5).
NOT_THE_CHARACTER = 0.2     # the glyph overlaps the character the text layer names less than this
IS_THE_SYMBOL = 0.5         # ... and overlaps one symbol at least this much
CLEAR_LEAD = 0.08           # ... ahead of the next-best character of any kind by at least this


def _ink(font: ImageFont.FreeTypeFont, ch: str) -> np.ndarray | None:
    """The glyph's ink in a fixed em frame: standing on the baseline, centred across, slightly
    blurred so two designs of one character overlap even where their strokes differ a little."""
    try:
        x0, y0, x1, y1 = font.getbbox(ch, anchor="ls")
    except Exception:  # noqa: BLE001 - a font FreeType can't lay out: no evidence
        return None
    if x1 <= x0 or y1 <= y0:
        return None
    im = Image.new("L", (2 * EM, int(1.6 * EM)), 0)
    ImageDraw.Draw(im).text((EM - (x0 + x1) / 2, 1.2 * EM), ch, font=font, fill=255, anchor="ls")
    a = np.asarray(im.filter(ImageFilter.GaussianBlur(EM / 24)), dtype=np.float32) / 255
    return a if a.sum() > 0 else None


def _overlap(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.minimum(a, b).sum() / max(float(np.maximum(a, b).sum()), 1e-9))


@lru_cache(maxsize=1)
def _reference() -> tuple[dict[str, list[np.ndarray]], dict[str, list[np.ndarray]]]:
    """(every character, the symbols) the site face draws, as em-frame ink (regular and bold)."""
    import pymupdf

    every: dict[str, list[np.ndarray]] = {}
    for path in _FACES:
        face = ImageFont.truetype(str(path), EM)
        for cp in pymupdf.Font(fontfile=str(path)).valid_codepoints():
            ch = chr(cp)
            if ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf", "Co"):
                continue
            ink = _ink(face, ch)
            if ink is not None:
                every.setdefault(ch, []).append(ink)
    symbols = {ch: v for ch, v in every.items() if unicodedata.category(ch).startswith("S")}
    return every, symbols


def candidate(ch: str) -> bool:
    """Characters worth a look: not a letter, digit, space or icon (private-use) glyph."""
    return not ch.isalnum() and not ch.isspace() and unicodedata.category(ch) not in ("Cc", "Cf", "Co")


def drawn_as(font_program: bytes, chars: set[str]) -> dict[str, str]:
    """{character the text layer names: what the font program draws for it} for those of `chars`
    the font has a glyph for: the character itself, or the one symbol it clearly is instead.
    (A glyph that is neither is left out: no evidence either way.)"""
    try:
        import pymupdf

        has = pymupdf.Font(fontbuffer=font_program).has_glyph
        font = ImageFont.truetype(io.BytesIO(font_program), EM)
    except Exception:  # noqa: BLE001 - a font program FreeType can't open: no evidence
        return {}
    every, symbols = _reference()
    out = {}
    for ch in chars:
        # the glyph the font program has for this character, compared with the site face's
        if ch not in every or not has(ord(ch)):
            continue
        ink = _ink(font, ch)
        if ink is None:
            continue
        if max(_overlap(ink, r) for r in every[ch]) >= NOT_THE_CHARACTER:
            out[ch] = ch            # it is the character the text layer names
            continue
        # it must look most like one symbol, clearly more than like any other character (a long
        # hyphen that looks like a dash is no symbol, and stays as it is)
        scores = sorted(((max(_overlap(ink, r) for r in refs), c) for c, refs in every.items()), reverse=True)
        if scores and scores[0][1] in symbols and scores[0][0] >= IS_THE_SYMBOL \
                and (len(scores) < 2 or scores[0][0] - scores[1][0] >= CLEAR_LEAD):
            out[ch] = scores[0][1]
    return out


def _key(font_name: str) -> str:
    """A font's name without its subset tag, spaces or hyphens: the text layer reports the font
    program's own name ("Arimo-Regular") where the page's font list has the PDF's ("ABCDEF+Arimo Regular")."""
    return "".join(c for c in font_name.split("+", 1)[-1].lower() if c.isalnum())


def page_rereads(page, used: dict[str, set[str]]) -> dict[str, dict[str, str]]:
    """{font name as the text layer reports it: {character: symbol drawn}} for a page, given the
    characters each font is used for there. A name several embedded fonts share (two subsets of
    one face) is re-read only where all of them that have the glyph draw the same symbol."""
    want = {f: {c for c in cs if candidate(c)} for f, cs in used.items()}
    want = {f: cs for f, cs in want.items() if cs}
    if not want:
        return {}
    try:
        fonts = page.get_fonts(full=True)
        doc = page.parent
    except Exception:  # noqa: BLE001 - not a real page (tests), or a broken font table
        return {}
    by_name: dict[str, list[int]] = {}
    for f in fonts:
        by_name.setdefault(_key(str(f[3])), []).append(f[0])
    out: dict[str, dict[str, str]] = {}
    for name, chars in want.items():
        reads: list[dict[str, str]] = []
        for xref in by_name.get(_key(name), []):
            try:
                program = doc.extract_font(xref)[3]
            except Exception:  # noqa: BLE001
                program = b""
            if program:
                reads.append(drawn_as(program, chars))
        agreed = {}
        for c in chars:
            seen = {r[c] for r in reads if c in r}
            if len(seen) == 1 and (s := seen.pop()) != c:
                agreed[c] = s
        if agreed:
            out[name] = agreed
    return out


def drawn_characters(page) -> dict[str, str]:
    """{character the text layer names: symbol drawn} over all fonts of a page, for a second
    reader of the same text layer (validation's independent parser) to read the page the same way."""
    try:
        raw = page.get_text("rawdict")
    except Exception:  # noqa: BLE001
        return {}
    used: dict[str, set[str]] = {}
    for block in raw["blocks"]:
        for line in block.get("lines", ()):
            for span in line["spans"]:
                used.setdefault(span["font"], set()).update(ch["c"] for ch in span["chars"])
    out: dict[str, str] = {}
    for reads in page_rereads(page, used).values():
        out.update(reads)
    return out

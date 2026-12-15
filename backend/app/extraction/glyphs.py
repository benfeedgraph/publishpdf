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

import hashlib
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
# Ink overlap (shared ink / all ink, 0..1) of two drawings in the same em frame. How well a PDF
# font agrees with the site face depends on the font (Helvetica letters ~0.83, Calibri ~0.66,
# italics ~0.55), so the decision is read off the page itself (see _drawn_as):
#  - the glyph is its character when it agrees with it as well as the page's letters and digits
#    agree with theirs (`agreement`, their median); otherwise
#  - it is not the character the text layer names when that character ranks in the bottom half of
#    all characters for it (it looks less like its name than a typical other character);
#  - it is a symbol when that symbol is its best match of all characters, at least half as close
#    as the page's letters come to theirs (a floor against faint, accidental matches), and
#  - clearly ahead of the runner-up, by CLEAR_LEAD: an overlap gap no wrongly-matched glyph reached
#    when the currency signs of six other faces (Poppins x4, Libre Bodoni x2: 42 glyphs) were matched
#    against the site face (wrong best matches led by 0.06 at most, right ones by up to 0.2; the
#    rupee fonts in the ITC files lead by 0.13). A design further from the site face's is left as
#    the text layer says: the rule fails towards no change.
CLEAR_LEAD = 0.08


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


@lru_cache(maxsize=1)
def _stacked() -> tuple[np.ndarray, list[str]]:
    every, _ = _reference()
    names = [c for c, refs in every.items() for _ in refs]
    return np.stack([r for refs in every.values() for r in refs]), names


def _scores(ink: np.ndarray) -> list[tuple[float, str]]:
    """Every character of the site face by how much the glyph overlaps it, best first."""
    refs, names = _stacked()
    ov = np.minimum(refs, ink).sum(axis=(1, 2)) / np.maximum(np.maximum(refs, ink).sum(axis=(1, 2)), 1e-9)
    best: dict[str, float] = {}
    for c, v in zip(names, ov.tolist()):
        best[c] = max(best.get(c, 0.0), v)
    return sorted(((v, c) for c, v in best.items()), reverse=True)


_SEEN: dict[tuple, object] = {}       # (font program digest, character...) -> result, across calls


def _remember(key: tuple, make):
    """The pipeline reads a page's text layer several times; a font's glyphs are judged once."""
    if key not in _SEEN:
        if len(_SEEN) > 20000:
            _SEEN.clear()
        _SEEN[key] = make()
    return _SEEN[key]


def _digest(program: bytes) -> str:
    return hashlib.sha1(program).hexdigest()


def agreement(fonts: list[tuple[bytes, set[str]]]) -> float | None:
    """How well this page's fonts agree with the site face: the median overlap of the letters and
    digits each font sets on the page with the same characters in the site face (8 at least)."""
    vals: list[float] = []
    for program, chars in fonts:
        vals += _remember(("letters", _digest(program), frozenset(c for c in chars if c.isalnum())),
                          lambda program=program, chars=chars: _letter_overlaps(program, chars))
    return float(np.median(vals)) if len(vals) >= 8 else None


def _letter_overlaps(program: bytes, chars: set[str]) -> list[float]:
    every, _ = _reference()
    try:
        import pymupdf

        has = pymupdf.Font(fontbuffer=program).has_glyph
        font = ImageFont.truetype(io.BytesIO(program), EM)
    except Exception:  # noqa: BLE001
        return []
    vals: list[float] = []
    for c in chars:
        if c.isalnum() and c in every and has(ord(c)):
            ink = _ink(font, c)
            if ink is not None:
                vals.append(max(_overlap(ink, r) for r in every[c]))
    return vals


def drawn_as(font_program: bytes, chars: set[str], level=None) -> dict[str, str]:
    """See _drawn_as; remembered per font program, characters and page level."""
    if callable(level):
        level = level()
    return _remember(("drawn", _digest(font_program), frozenset(chars), level),
                     lambda: _drawn_as(font_program, chars, level))


def _drawn_as(font_program: bytes, chars: set[str], level=None) -> dict[str, str]:
    """{character the text layer names: what the font program draws for it} for those of `chars`
    the font has a glyph for: the character itself, or the one symbol it clearly is instead.
    (A glyph that is neither is left out: no evidence either way.) `level`: the page's
    `agreement`, or a callable giving it (worked out only when a glyph needs it)."""
    try:
        import pymupdf

        has = pymupdf.Font(fontbuffer=font_program).has_glyph
        font = ImageFont.truetype(io.BytesIO(font_program), EM)
    except Exception:  # noqa: BLE001 - a font program FreeType can't open: no evidence
        return {}
    every, symbols = _reference()
    out = {}
    lvl: list[float | None] = []
    for ch in chars:
        # the glyph the font program has for this character, compared with the site face's
        if ch not in every or not has(ord(ch)):
            continue
        ink = _ink(font, ch)
        if ink is None:
            continue
        if not lvl:
            lvl.append(level() if callable(level) else level)
        if lvl[0] is None:
            continue                # nothing on the page to calibrate with: no evidence
        if max(_overlap(ink, r) for r in every[ch]) >= lvl[0]:
            out[ch] = ch            # as like its character as the page's letters are like theirs
            continue
        scores = _scores(ink)
        rank = next(i for i, (_, c) in enumerate(scores) if c == ch)
        if rank < len(scores) / 2:
            out[ch] = ch            # it is (or may be) the character the text layer names
            continue
        # it must look most like one symbol, clearly more than like any other character (a long
        # hyphen that looks like a dash is no symbol, and stays as it is), and as much like it as
        # the page's own letters look like theirs
        best, sym = scores[0]
        if sym in symbols and best >= lvl[0] / 2 \
                and (len(scores) < 2 or best - scores[1][0] >= CLEAR_LEAD):
            out[ch] = sym
    return out


def font_key(font_name: str) -> str:
    """A font's name without its subset tag, spaces or hyphens: the text layer reports the font
    program's own name ("Arimo-Regular") where the page's font list has the PDF's ("ABCDEF+Arimo Regular")."""
    return "".join(c for c in font_name.split("+", 1)[-1].lower() if c.isalnum())


def page_rereads(page, used: dict[str, set[str]]) -> dict[str, dict[str, str]]:
    """{font name as the text layer reports it: {character: symbol drawn}} for a page, given the
    characters each font is used for there. A name several embedded fonts share (two subsets of
    one face) is re-read only where all of them that have the glyph draw the same symbol."""
    out = {}
    for name, reads in page_reads(page, used).items():
        signs = {c: s for c, s in reads.items() if s != c}
        if signs:
            out[name] = signs
    # A rupee font ("Rupee Foradian", "Rupee"), made before ₹ had a key, draws ₹ on the backtick
    # key: said by its name, also where its glyph can't be compared (a Type 3 or unembedded font,
    # a page with too few letters to calibrate on), so the web page never prints "` 1,234".
    for name, chars in used.items():
        if "`" in chars and "rupee" in font_key(name):
            out.setdefault(name, {})["`"] = "₹"
    return out


def page_reads(page, used: dict[str, set[str]]) -> dict[str, dict[str, str]]:
    """{font name: {character: what its glyph draws}} for the characters of a page worth a look
    (candidate) that could be read either way: the character itself, or the symbol drawn on its
    key (page_rereads). A character left out could not be read: its font has no glyph for it the
    site face can be compared with, or nothing on the page calibrates the comparison."""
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
        by_name.setdefault(font_key(str(f[3])), []).append(f[0])
    programs: dict[int, bytes] = {}

    def program_of(xref: int) -> bytes:
        if xref not in programs:
            try:
                programs[xref] = doc.extract_font(xref)[3] or b""
            except Exception:  # noqa: BLE001
                programs[xref] = b""
        return programs[xref]

    level: list[float | None] = []

    def page_level() -> float | None:
        if not level:
            level.append(agreement([(pr, used.get(n, set())) for n in used for x in by_name.get(font_key(n), [])
                                    if (pr := program_of(x))]))
        return level[0]

    out: dict[str, dict[str, str]] = {}
    for name, chars in want.items():
        reads: list[dict[str, str]] = []
        for xref in by_name.get(font_key(name), []):
            program = program_of(xref)
            if program:
                reads.append(drawn_as(program, chars, page_level))
        agreed = {}
        for c in chars:
            seen = {r[c] for r in reads if c in r}
            if len(seen) == 1:
                agreed[c] = seen.pop()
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

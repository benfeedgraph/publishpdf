"""Round 11 (dk11c): a tile's headline in words, set in the ink of the page's figures over their
labels, stays over its label as one tile (acquisition p4: "Consistently in the Top League")."""
from app.render.elements import _split_type_runs

NAVY, BLACK = 0x002060, 0x000000


def _line(text, x, y, size, color, bold=True):
    w = 0.5 * size * len(text)
    sp = {"text": text, "size": size, "flags": 16 if bold else 0, "font": "Calibri-Bold" if bold else "Calibri",
          "color": color, "bbox": (x, y, x + w, y + size)}
    return {"bbox": (x, y, x + w, y + size), "spans": [sp]}


def _block(*lines):
    return {"type": 0, "lines": list(lines), "bbox": (min(ln["bbox"][0] for ln in lines), min(ln["bbox"][1] for ln in lines),
                                                     max(ln["bbox"][2] for ln in lines), max(ln["bbox"][3] for ln in lines))}


def _is_bold(sp):
    return bool(sp["flags"] & 16)


def _figures():
    return [_block(_line("69,446 cr.", 118, 115, 28, NAVY), _line("FY24 Gross Revenue", 118, 147, 20, BLACK)),
            _block(_line("25+", 113, 261, 28, NAVY), _line("World-class", 113, 293, 20, BLACK),
                   _line("Mother Brands in FMCG", 113, 317, 20, BLACK))]


def _words_tile():
    return _block(_line("Consistently in the", 442, 265, 24, NAVY), _line("Top League", 442, 294, 24, NAVY),
                  _line("Profits | Market Cap", 442, 322, 20, BLACK))


def test_a_words_headline_in_the_figures_ink_stays_one_tile():
    out = _split_type_runs(_figures() + [_words_tile()], _is_bold)
    assert len(out) == 3                                    # nothing split
    assert [_ for _ in out if len(_["lines"]) == 3 and _["lines"][0]["spans"][0]["text"] == "Consistently in the"]


def test_without_a_set_of_figure_tiles_a_title_over_its_phrase_is_split_as_before():
    # one figure over its label is no set of tiles: the title in navy over a black phrase is split
    out = _split_type_runs(_figures()[:1] + [_words_tile()], _is_bold)
    assert len(out) == 3
    # tiles whose figures are in another ink leave a navy title alone too
    teal = [_block(_line("69,446 cr.", 118, 115, 28, 0x008080), _line("FY24 Gross Revenue", 118, 147, 20, BLACK)),
            _block(_line("25+", 113, 261, 28, 0x008080), _line("Mother Brands", 113, 293, 20, BLACK))]
    assert len(_split_type_runs(teal + [_words_tile()], _is_bold)) == 4

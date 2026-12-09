"""Round 11 regression fix (rg2): a tile's name set beside its one-line caption on the bar drawn
under its photo (the sustainability report's contents spread, p2: "Social" / "Stewardship" beside
"136-237" on the bar under the third photo) is read with that caption, right after the photo
(layout._beside_captions in _order): never left for the page's rows to put after the text set
beside the tiles (the left column's last group, the QR note). Captions on no such bar keep their
order. Pure-function tests on word boxes."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word


def _words(x0, y, text, size=9.0):
    ws, x = [], x0
    for t in text.split():
        ws.append(Word(t, (x, y, x + 0.5 * size * len(t), y + size), size=size))
        x += 0.5 * size * len(t) + 3
    return ws


def _el(x0, y, *lines, size=9.0):
    return layout.TextEl("paragraph", [_words(x0, y + k * (size + 2), ln, size) for k, ln in enumerate(lines)], size)


def _photo(box):
    return layout.ChartEl(box, extracted=False, labels=[], axis=[], from_image=True)


def _text(e) -> str:
    return "PHOTO" if isinstance(e, layout.ChartEl) else " ".join(w.text for w in e.words)


BAR = (905, 738, 1151, 791)        # the coloured bar under the photo, holding its name and number


def _spread():
    photo = _photo((904, 567, 1152, 738))
    number = _el(1034, 745, "136-237", size=20)                  # one line: the photo's caption
    name = _el(915, 745, "Social", "Stewardship", size=14)        # two lines, level with it
    # text beside the tiles, its rows between the photo's top and the strip under it
    beside = [_el(311, 584, "68-135", size=18), _el(311, 607, "Environmental Stewardship", size=14),
              _el(655, 646, "To know more", "about ITC, scan this", size=7)]
    return photo, number, name, beside


def test_a_name_level_with_the_caption_reads_with_the_photo():
    photo, number, name, beside = _spread()
    got = [_text(e) for e in layout._order([photo, *beside, number, name], boxes=[BAR])]
    k = got.index("PHOTO")
    assert got[k:k + 3] == ["PHOTO", "Social Stewardship", "136-237"]
    assert sorted(got) == sorted(["PHOTO", "Social Stewardship", "136-237", "68-135", "Environmental Stewardship",
                                  "To know more about ITC, scan this"])


def test_without_a_caption_beside_it_a_name_keeps_its_row():
    photo, _number, name, beside = _spread()
    got = [_text(e) for e in layout._order([photo, *beside, name], boxes=[BAR])]
    assert got[-1] == "Social Stewardship"                          # read where its rows put it, as before


def test_on_no_bar_the_two_keep_their_order():
    # (captions in a row under pictures, or a caption's second line beside another: no bar holds them)
    photo, number, name, beside = _spread()
    assert [_text(e) for e in layout._order([photo, *beside, number, name])][-1] == "Social Stewardship"
    # a bar holding more text than the two, or one the photo's width does not hold, takes nothing
    more = _el(915, 770, "Another line", size=7)
    got = [_text(e) for e in layout._order([photo, *beside, number, name, more], boxes=[BAR])]
    assert got[got.index("PHOTO") + 1] == "136-237" and got.index("Social Stewardship") > got.index("68-135")
    wide = (300, 738, 1151, 791)
    got = [_text(e) for e in layout._order([photo, *beside, number, name], boxes=[wide])]
    assert got[-1] == "Social Stewardship"


def test_text_not_level_with_the_caption_is_not_taken():
    photo, number, _name, beside = _spread()
    lower = _el(915, 800, "A passage set further down", "under the strip", size=9)
    got = [_text(e) for e in layout._order([photo, *beside, number, lower], boxes=[BAR])]
    assert got[-1] == "A passage set further down under the strip"
    assert got[got.index("PHOTO") + 1] == "136-237"

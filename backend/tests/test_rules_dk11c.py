"""Round 11 (dk11c): the regressions and last items of the CMD, Jefferies and acquisition decks."""
from app.render.elements import corner_mark


# ---------------------------------------------------------------------------------------------
# a key is drawn across the picture it explains; a small badge under a photo is still the mark

def test_a_key_spans_its_picture_and_a_badge_under_a_photo_stays_the_corner_mark():
    W, H = 960, 540
    the_map = (1, 121, 305, 466)
    key = (26, 492, 257, 520)                    # the colour scale along the map's foot (Q2 p6)
    assert not corner_mark(key, W, H, [the_map, key])
    A4W, A4H = 595.0, 842.0
    badge, photo = (479, 745, 521, 770), (300, 560, 560, 740)
    assert corner_mark(badge, A4W, A4H, [badge, photo])   # a sixth of the photo's width: no key
    # as wide as half the photo, set under it in its span: its key
    wide = (428, 745, 560, 770)
    assert corner_mark(wide, A4W, A4H, [wide]) and not corner_mark(wide, A4W, A4H, [wide, photo])

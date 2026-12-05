"""A strip of packs drawn as many images, over one line naming them all, is one picture with that
line as its caption: a line reaching across several of the strip's photos is the strip's caption,
never one photo's (which would part the strip into pieces)."""
from app.render.elements import _collages


def test_a_line_under_a_strip_of_packs_reaching_across_them_is_the_strips_caption():
    packs = [(39, 610, 111, 652), (117, 633, 279, 677), (118, 601, 275, 640), (268, 591, 374, 647),
             (273, 638, 355, 673), (351, 634, 571, 673), (363, 599, 452, 642), (447, 599, 520, 637)]
    line = (148, 681, 463, 695)            # "Chips, bridges, namkeens, nacho-style chips, ..."
    assert _collages(packs, [line], set()) == [(39, 591, 571, 677)]


def test_photos_each_over_a_caption_of_their_own_stay_a_gallery():
    photos = [(40, 100, 180, 200), (190, 100, 330, 200), (340, 100, 480, 200)]
    captions = [(60, 203, 160, 213), (210, 203, 310, 213), (360, 203, 460, 213)]
    assert _collages(photos, captions, set()) == photos

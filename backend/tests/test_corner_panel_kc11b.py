"""A small picture in a corner of the slide but inside a drawn panel among other pictures is content."""
from app.render import elements as E


def test_a_brand_in_a_panels_corner_is_no_template_mark():
    W, H = 960.0, 540.0
    savlon = (34, 441, 93, 508)                  # low in the bottom-left corner band
    others = [(45, 131, 155, 175), (56, 242, 135, 290), (51, 347, 142, 390), savlon]
    assert E.corner_mark(savlon, W, H, others)   # judged as before, with no frames
    panel = (10, 85, 213, 520)                   # the panel drawn round the column of brands
    assert not E.corner_mark(savlon, W, H, others, [panel])
    # a frame round the mark alone holds no other picture: the mark is still the template's
    assert E.corner_mark(savlon, W, H, others, [(30, 437, 97, 512)])

"""A drawing's boxes of text are all its own (elements._callouts_into): a filled box of text that runs
over the edge of a drawing, filled like a box lying wholly on it, is taken into the drawing, so its
words are laid over it with its siblings'. A box of another colour, or one clear of the drawing, is
not taken in."""
from __future__ import annotations

from app.render.elements import _callouts_into

NAVY, GREY = "#001f61", "#d9d9d9"
DRAWING = (68, 139, 747, 512)
BLOCKS = [{"bbox": (333, 107, 580, 138)}, {"bbox": (176, 252, 370, 282)}, {"bbox": (110, 330, 300, 375)},
          {"bbox": (760, 120, 900, 135)}, {"bbox": (100, 520, 300, 530)}]


def test_a_box_over_the_drawings_edge_filled_like_its_own_boxes_is_taken_in():
    fills = [((326, 100, 592, 142), NAVY),     # over the top edge
             ((167, 244, 378, 288), NAVY),     # wholly on the drawing: one of its callouts
             ((101, 323, 313, 382), NAVY)]
    got = _callouts_into([DRAWING], fills, BLOCKS)
    assert got == {DRAWING: (68, 100, 747, 512)}


def test_a_box_of_another_colour_or_clear_of_the_drawing_is_left_alone():
    fills = [((326, 100, 592, 142), GREY),     # over the edge, but filled unlike the drawing's boxes
             ((167, 244, 378, 288), NAVY),
             ((755, 115, 905, 140), NAVY),     # clear of the drawing
             ((95, 515, 305, 535), NAVY)]      # touches nothing of it either
    assert _callouts_into([DRAWING], fills, BLOCKS) == {}

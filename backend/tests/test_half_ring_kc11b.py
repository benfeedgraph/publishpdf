"""Segments set round half a circle (a half wheel over its flat side) are one drawing."""
from app.render import elements as E


def test_four_segments_round_a_half_disc_are_one_half_wheel():
    segs = [(160, 216, 341, 412), (258, 128, 473, 292), (485, 128, 700, 292), (617, 216, 798, 412)]
    got = []
    assert E._rings(segs, got) == [(160, 128, 798, 412)]
    assert sorted(got) == sorted(segs)


def test_a_row_or_a_grid_of_boxes_is_no_half_wheel():
    # (boxes set close, a seam apart, as a half wheel's wedges are)
    row = [(100, 100, 280, 200), (285, 100, 465, 200), (470, 100, 650, 200), (655, 100, 835, 200)]
    assert E._half_rings(row) == []
    grid = [(100, 100, 280, 200), (285, 100, 465, 200), (100, 205, 280, 305), (285, 205, 465, 305)]
    assert E._half_rings(grid) == []

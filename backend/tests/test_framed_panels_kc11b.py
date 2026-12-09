"""Pictures each in a border of its own are panels side by side, never one drawing cut into pieces."""
from app.render import elements as E


def test_four_panels_each_in_its_own_frame_stay_four_pictures():
    # four chart panels set edge to edge in a 2x2 grid, words on each (their values)
    panels = [(138, 70, 472, 291), (476, 71, 813, 291), (138, 293, 473, 514), (478, 294, 812, 515)]
    words = [(200 + 340 * (k % 2), 150 + 220 * (k // 2), 230 + 340 * (k % 2), 160 + 220 * (k // 2)) for k in range(4)]
    # with no frames the pieces tile one drawing (a wheel cut into quadrants)
    assert len(E._abutting(panels, words)) == 1
    # each panel in its own border: four pictures
    frames = [(145, 73, 470, 285), (485, 73, 811, 285), (145, 295, 471, 507), (484, 296, 810, 508)]
    assert sorted(E._abutting(panels, words, frames)) == sorted(panels)


def test_two_panels_stacked_each_in_its_frame_are_no_slices_of_one_picture():
    top, bottom = (138, 70, 472, 291), (138, 293, 473, 514)
    assert len(E._slices([top, bottom])) == 1          # edge to edge, same width: one picture's slices
    frames = [(145, 73, 470, 285), (145, 295, 471, 507)]
    assert sorted(E._slices([top, bottom], frozenset(), frames)) == [top, bottom]


def test_a_reflection_under_a_framed_picture_is_in_no_border_of_its_own():
    ad, shine = (25, 313, 320, 483), (50, 483, 308, 540)   # a framed picture and its reflection under it
    assert not E._own_frames(ad, shine, [(24, 312, 322, 485)])
    assert E._own_frames((138, 70, 472, 291), (138, 293, 473, 514), [(145, 73, 470, 285), (145, 295, 471, 507)])

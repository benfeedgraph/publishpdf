"""Round 11 (sr11b): a group of tiles filled in one go as one L-shaped outline (the sustainability
report's "Triple Bottomline Performance" tiles, app/render/elements.py):

  - the outline's own shape, not its box, decides what it holds: a text set in the notch of the
    L (another group's tile, the page's title) is not in it;
  - a rectangle, or an outline that fills its box, is its box, as before.
Pure-function tests on a drawn page: no database."""

from __future__ import annotations

import pymupdf

from app.render.elements import _fill_outlines, _in_outline, _panel_at, _panel_for


def _page(points=None, rect=None):
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    sh = page.new_shape()
    if points:
        sh.draw_polyline(points)
    if rect:
        sh.draw_rect(rect)
    sh.finish(fill=(0, 0.6, 0.4), color=None, closePath=True)
    sh.commit()
    return pymupdf.open("pdf", doc.tobytes())[0]


# an L: a top arm from x 200 to 500 (y 100–200), then the full width 50–500 (y 200–350)
L = [(200, 100), (500, 100), (500, 350), (50, 350), (50, 200), (200, 200), (200, 100)]


def test_an_l_shaped_outline_holds_only_what_its_shape_covers():
    outlines = _fill_outlines(_page(L))
    assert len(outlines) == 1
    box = (50, 100, 500, 350)
    assert _in_outline(300, 150, box, outlines)            # in the top arm
    assert _in_outline(100, 300, box, outlines)            # in the foot
    assert not _in_outline(100, 150, box, outlines)        # in the notch: beside the arm, not in it
    panels = [(0, box, "#009966")]
    assert _panel_at((80, 130, 160, 170), panels, outlines) is None             # a title in the notch
    assert _panel_at((260, 130, 340, 170), panels, outlines) == (0, "#009966")
    assert _panel_at((80, 130, 160, 170), panels) == (0, "#009966")            # (by its box alone: held)
    # nor is a large title standing in the notch set "on" the shape as on a label bar
    title = (60, 105, 190, 195)
    assert _panel_for(title, [(box, "#009966")]) is not None                     # (by its box alone: on it)
    assert _panel_for(title, [(box, "#009966")], outlines) is None


def test_a_rectangle_is_its_box():
    page = _page(rect=pymupdf.Rect(50, 100, 500, 350))
    outlines = _fill_outlines(page)
    assert outlines == {}
    assert _in_outline(100, 150, (50, 100, 500, 350), outlines)

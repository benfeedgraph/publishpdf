"""A chart drawn with shapes never takes the shapes of another drawn panel."""
from app.render import elements as E


def _bars(top):
    return [((x, top, x + 20, top + 80), "#1f4e79", 1) for x in (100, 130, 160)]


def test_bars_in_two_panels_are_two_charts():
    paths = _bars(100) + _bars(190)              # two charts, one over the other, 10pt apart
    region = (0, 0, 960, 540)
    assert len(E._drawn_charts(region, paths, [], [], 960, 540)) == 1
    frames = [(90, 90, 190, 185), (90, 186, 190, 280)]
    got = E._drawn_charts(region, paths, [], [], 960, 540, frames=frames)
    assert sorted(got) == [(100, 100, 180, 180), (100, 190, 180, 270)]


def test_a_shape_outside_the_panel_never_joins_its_chart():
    # a grey shape just outside the chart's panel (a funnel drawn between two panels)
    paths = _bars(100) + [((191, 120, 206, 200), "#808080", 1)]
    region = (0, 0, 960, 540)
    assert E._drawn_charts(region, paths, [], [], 960, 540) == [(100, 100, 206, 200)]
    got = E._drawn_charts(region, paths, [], [], 960, 540, frames=[(90, 90, 190, 185)])
    assert got == [(100, 100, 180, 180)]

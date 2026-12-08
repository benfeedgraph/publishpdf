"""Fix round 3: a chart title printed inside its own chart picture is on its graphic (check 8)."""

from __future__ import annotations


def test_a_chart_title_printed_inside_its_own_picture_is_on_its_graphic():
    from app.v2.assemble import title_within
    assert title_within((310, 105, 360, 118), (300, 100, 480, 300))      # "Noodles" in its picture's top band
    assert not title_within((310, 80, 360, 95), (300, 100, 480, 300))    # over it: title_over's case
    assert not title_within((500, 105, 560, 118), (300, 100, 480, 300))

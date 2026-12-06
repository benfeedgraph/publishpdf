"""Round 11 (sr11b): a short line followed by a chart is that chart's title only when it is set over
it or set apart in bold (app/render/story.py heading_like). A colour key in the running text's
plain type under the page's last chart ("Environment / Social Governance" at the foot of the
sustainability report's material topics) names no chart: it is no heading.
Pure-function tests on a schema: no PDF, no database."""

from __future__ import annotations

from app.render import story


def _schema(line_bbox, chart_bbox, bold=False):
    para = {"id": "b1", "type": "paragraph", "runs": [{"t": "Social Governance", **({"b": True} if bold else {})}],
            "source": {"page": 1, "bbox": line_bbox}}
    chart = {"id": "b2", "type": "chart", "points": [], "source": {"page": 1, "bbox": chart_bbox}}
    return {"sections": [{"id": "s1", "heading": [], "heading_text": "", "blocks": [para, chart]}], "figures": {}}


def test_a_plain_line_under_the_chart_it_comes_before_is_no_title():
    assert "b1" not in story.heading_like(_schema((735, 763, 840, 773), (646, 100, 1150, 300)))


def test_a_line_over_its_chart_or_a_bold_line_is_still_a_title():
    assert "b1" in story.heading_like(_schema((646, 100, 760, 112), (646, 120, 1150, 300)))
    assert "b1" in story.heading_like(_schema((735, 763, 840, 773), (646, 100, 1150, 300), bold=True))

"""An image of a chart's own bars running a few points past the drawn chart is the chart's."""
from app.render import elements as E


def test_an_image_lying_nearly_all_on_a_drawn_chart_is_the_charts():
    chart = (339, 306, 618, 483)                 # the drawn chart with its labels
    bars = (341, 363, 624, 446)                  # the bars' image, 6pt wider on the right
    assert E._on_chart(bars, chart)
    # a picture inside the chart is handled as before (it is dropped into the chart); a photo
    # beside the chart overlapping it a little, or a backdrop reaching well over its top (a panel's
    # photo above a chart whose box grew up into it), is no part of it
    assert not E._on_chart((350, 320, 400, 360), chart)
    assert not E._on_chart((600, 300, 800, 480), chart)
    assert not E._on_chart((338, 272, 610, 470), chart)

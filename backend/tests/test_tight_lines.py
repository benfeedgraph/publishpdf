"""Lines of one paragraph set tight — a face whose line box is taller than the line spacing, so each
line's box overlaps the next — are one paragraph, read top to bottom: a three-line caption stored as
three one-line texts is never read as its first and last lines with the middle one left over
(the annual report's 'Right Shift: Jaggery cookies / made with zero palm oil / and no maida')."""
from app.render.elements import Element, _captions_under, _join_wrapped, _wraps


def _line(i, x0, y0, x1, text, h=11.8):
    return Element(f"t{i}", "text", (x0, y0, x1, y0 + h), text=text, html=text, size=7.0, color="#212020")


def test_three_tight_lines_join_in_order():
    # (measured on the page: 7 pt type, line boxes 11.8 pt tall, 7.2 pt apart top to top)
    lines = [_line(1, 69.0, 489.3, 168.0, "Right Shift: Jaggery cookies"),
             _line(2, 75.6, 496.5, 161.4, "made with zero palm oil"),
             _line(3, 92.7, 503.5, 142.5, "and no maida")]
    out = _join_wrapped(lines)
    assert len(out) == 1
    assert out[0].text == "Right Shift: Jaggery cookies made with zero palm oil and no maida"


def test_a_tight_second_line_joins_its_caption_line():
    a = _line(1, 80.0, 550.0, 517.0, "ITC's sustainable fibre value chain has greened 14 lakh acres, leading to carbon sequestration")
    b = _line(2, 244.0, 557.0, 353.0, "and livelihood creation at scale")
    assert _wraps(a, b)


def test_a_line_set_over_another_is_no_next_line():
    # (a second text starting a point under the first one's top is the same line drawn twice, or a
    # label over it: never the line after it)
    a = _line(1, 80.0, 550.0, 300.0, "Some words set once")
    b = _line(2, 82.0, 551.0, 298.0, "Some words set again")
    assert not _wraps(a, b)


def test_lines_with_ordinary_leading_still_join():
    a = _line(1, 50.0, 100.0, 300.0, "A paragraph whose first line runs on", h=8.4)
    b = _line(2, 50.0, 109.0, 280.0, "into its second line here", h=8.4)
    assert _wraps(a, b)


def test_three_tight_lines_under_a_photo_are_its_caption_whole():
    photo = (75.0, 417.0, 147.0, 487.0)
    lines = [_line(1, 69.0, 489.3, 168.0, "Right Shift: Jaggery cookies"),
             _line(2, 75.6, 496.5, 161.4, "made with zero palm oil"),
             _line(3, 92.7, 503.5, 142.5, "and no maida")]
    texts = _join_wrapped(lines)
    caps = _captions_under([photo], texts, [], set())
    assert [c.text for c in caps.get(0, [])] == ["Right Shift: Jaggery cookies made with zero palm oil and no maida"]

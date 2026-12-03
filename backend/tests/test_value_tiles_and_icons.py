"""A value set over its label stays one block, the value larger above the label; a grid of
one-ink icons beside their own text is left out of the web page (photos and logos in colour stay)."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pymupdf
from PIL import Image, ImageDraw

from app.render import elements


def _piece(text, size, baseline, x0=100.0):
    return SimpleNamespace(text=text, size=size, baseline=baseline, x0=x0, x1=x0 + len(text) * size * 0.5,
                           fid=None, chars=[])


def test_a_larger_line_over_smaller_lines_is_a_value_over_its_label():
    top, rest, ratio = elements._value_over_label(
        [_piece("69,446 cr.", 28, 130), _piece("FY24 Gross", 20, 160), _piece("Revenue", 20, 160, 220)])
    assert [p.text for p in top] == ["69,446 cr."] and [p.text for p in rest] == ["FY24 Gross", "Revenue"]
    assert round(ratio, 2) == 1.4
    # two larger lines over one ("Consistently in the" / "Top League" / "Profits | Market Cap")
    top, rest, _ = elements._value_over_label(
        [_piece("Consistently in the", 24, 280), _piece("Top League", 24, 309), _piece("Profits | Market Cap", 20.1, 337)])
    assert len(top) == 2 and len(rest) == 1


def test_one_size_or_a_bigger_line_lower_down_is_left_as_it_is():
    assert elements._value_over_label([_piece("World-class", 24, 440), _piece("Talent", 24, 469)]) is None
    assert elements._value_over_label([_piece("Label", 20, 100), _piece("1,234", 28, 130)]) is None
    assert elements._value_over_label([_piece("Only line", 28, 100)]) is None
    # a long paragraph under a bigger first line is not a tile
    lines = [_piece("Heading", 28, 100)] + [_piece(f"line {k}", 12, 130 + 16 * k) for k in range(5)]
    assert elements._value_over_label(lines) is None


def _png(draw) -> bytes:
    im = Image.new("RGB", (120, 120), "white")
    draw(ImageDraw.Draw(im))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


ICON = _png(lambda d: (d.ellipse((15, 15, 105, 105), outline="black", width=6), d.line((40, 60, 80, 60), fill="black", width=6)))
PHOTO = _png(lambda d: [d.rectangle((0, 40 * k, 120, 40 * k + 40), fill=c) for k, c in enumerate(("red", "green", "blue"))])


def _page(pictures: list[tuple[bytes, tuple]], texts: list[tuple[tuple, str]]):
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    for data, box in pictures:
        page.insert_image(pymupdf.Rect(*box), stream=data)
    for (x, y), t in texts:
        page.insert_text((x, y), t, fontsize=20)
    return doc, page


def _blocks(page):
    return [b for b in page.get_text("rawdict")["blocks"] if b.get("type") == 0]


def test_a_grid_of_one_ink_icons_beside_their_text_is_left_out():
    boxes = [(30, 100, 97, 167), (350, 100, 417, 167), (670, 100, 737, 167)]
    doc, page = _page([(ICON, b) for b in boxes], [((b[2] + 18, 140), f"{k}2 cr. Revenue") for k, b in enumerate(boxes)])
    assert all(elements._one_ink(page, b) for b in boxes)
    assert elements._icon_grid(page, [list(b) for b in boxes], _blocks(page)) == set(boxes)


def test_pictures_in_colour_two_icons_or_icons_with_no_text_stay():
    boxes = [(30, 100, 97, 167), (350, 100, 417, 167), (670, 100, 737, 167)]
    texts = [((b[2] + 18, 140), "Label") for b in boxes]
    doc, page = _page([(PHOTO, b) for b in boxes], texts)
    assert not elements._one_ink(page, boxes[0])
    assert elements._icon_grid(page, [list(b) for b in boxes], _blocks(page)) == set()
    doc, page = _page([(ICON, b) for b in boxes[:2]], texts[:2])          # two are a pair, not a grid
    assert elements._icon_grid(page, [list(b) for b in boxes[:2]], _blocks(page)) == set()
    doc, page = _page([(ICON, b) for b in boxes], [((40, 400), "A caption far away")])   # no text of their own
    assert elements._icon_grid(page, [list(b) for b in boxes], _blocks(page)) == set()
    # a grid where some pictures are in colour is a grid of logos: a one-ink wordmark among them stays
    doc, page = _page([(ICON, boxes[0]), (PHOTO, boxes[1]), (ICON, boxes[2])], texts)
    assert elements._icon_grid(page, [list(b) for b in boxes], _blocks(page)) == set()

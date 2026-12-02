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


def _tile(i, x, y, text="12 Future-ready Businesses"):
    from app.render.elements import Element
    return Element(f"t{i}", "text", (x, y, x + 200, y + 60), text=text, html=text, size=20.0, lines=3, safe=True)


def test_a_grid_of_text_tiles_reads_row_by_row_under_the_tagline():
    from app.render import web_layout
    tag = _tile(0, 489, 22, "Responsible Competitiveness | Enduring Value")
    tag.bbox, tag.lines = (489, 22, 870, 46), 1
    tiles = [_tile(1 + 3 * r + c, x, y) for r, y in enumerate((100, 259, 420)) for c, x in enumerate((113, 442, 752))]
    head, rows = web_layout.tile_grid([tag] + tiles[::-1])
    assert head == [tag] and [[e.id for e in r] for r in rows] == [["t1", "t2", "t3"], ["t4", "t5", "t6"], ["t7", "t8", "t9"]]
    secs, _ = web_layout.auto_layout([tag] + tiles)
    stats = [s for s in secs if s["type"] == "stats"][0]
    assert stats["cols"] == 3 and [i[0] for i in stats["items"]] == [f"t{k}" for k in range(1, 10)]


def test_prose_columns_pictures_or_two_blocks_in_a_cell_are_no_tile_grid():
    from app.render import web_layout
    from app.render.elements import Element
    col = [_tile(k, 60, 100 + 40 * k) for k in range(5)]                 # one column of lines
    assert web_layout.tile_grid(col) is None
    grid = [_tile(1 + 2 * r + c, x, y) for r, y in enumerate((100, 300)) for c, x in enumerate((60, 500))]
    assert web_layout.tile_grid(grid) is not None
    pic = Element("p1", "picture", (60, 420, 300, 520))
    assert web_layout.tile_grid(grid + [pic]) is None                     # a page with a picture
    crowded = grid + [_tile(9, 70, 105)]                                  # two blocks in one cell
    assert web_layout.tile_grid(crowded) is None


def test_columns_of_running_text_are_no_tile_grid():
    from app.render import web_layout
    # two columns of paragraphs, each filling its rows down to the next one
    paras = [_tile(1 + 2 * r + c, x, y) for r, y in enumerate((100, 300)) for c, x in enumerate((60, 500))]
    for e in paras:
        e.bbox = (e.bbox[0], e.bbox[1], e.bbox[2], e.bbox[1] + 190)
        e.lines = 12
    assert web_layout.tile_grid(paras) is None

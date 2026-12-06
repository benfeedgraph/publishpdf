"""Round 11 (dk11c): an icon drawn in vectors in a cell of an icon grid of image icons is that
item's icon (acquisition p4: "World-class Talent" beside its line-art people)."""
import pymupdf

from app.render.elements import _grid_cell_marks, _icon_grid


def _icon_png() -> bytes:
    # a black ring on white: line art in one ink
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 60), False)
    pix.clear_with(255)
    for x in range(60):
        for y in range(60):
            if 22 ** 2 <= (x - 30) ** 2 + (y - 30) ** 2 <= 27 ** 2:
                pix.set_pixel(x, y, (0, 0, 0))
    return pix.tobytes("png")


def _grid_page(vector_cell=(363, 420), loose=False):
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    png = _icon_png()
    cells = [(31, 105), (352, 101), (676, 102), (31, 269), (355, 260), (677, 260), (31, 417), (678, 411)]
    for x, y in cells:
        page.insert_image(pymupdf.Rect(x, y, x + 67, y + 67), stream=png)
        page.insert_text((x + 82, y + 30), "Label", fontsize=20)
    # the ninth cell's icon drawn as vector line art (three heads and shoulders), its words beside it
    x, y = vector_cell
    sh = page.new_shape()
    for k in range(3):
        sh.draw_circle((x + 12 + 24 * k, y + 14), 8)
        sh.draw_rect(pymupdf.Rect(x + 3 + 24 * k, y + 26, x + 21 + 24 * k, y + 52))
    sh.finish(color=(0, 0, 0), fill=(0, 0, 0), width=1.5)
    sh.commit()
    if not loose:
        page.insert_text((x + 88, y + 30), "World-class Talent", fontsize=24)
    return doc, page


def _found(page):
    raw = page.get_text("rawdict")
    blocks = [b for b in raw["blocks"] if b.get("type") == 0]
    for b in blocks:
        for ln in b["lines"]:
            for sp in ln["spans"]:
                sp["text"] = "".join(c["c"] for c in sp.get("chars", []))
    boxes = [list(i["bbox"]) for i in page.get_image_info()]
    icons = _icon_grid(page, boxes, blocks)
    return icons, _grid_cell_marks(page, icons, boxes, blocks)


def test_a_vector_icon_in_a_cell_of_an_icon_grid_is_one_of_its_icons():
    _doc, page = _grid_page()
    icons, marks = _found(page)
    assert len(icons) == 8
    assert len(marks) == 1
    (m,) = marks
    assert 360 <= m[0] <= 370 and 415 <= m[1] <= 430


def test_a_mark_off_the_grid_or_with_no_words_of_its_own_is_left_alone():
    _doc, page = _grid_page(vector_cell=(520, 180))       # between the columns and rows
    assert not _found(page)[1]
    _doc, page = _grid_page(loose=True)                     # no words beside it
    assert not _found(page)[1]

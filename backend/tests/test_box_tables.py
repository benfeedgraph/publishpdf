"""A table drawn as boxes is one real table (layout.box_tables): boxes each holding one short
text, lined up in rows and columns, with a row of column names over them and a tall box beside
several rows naming them (a row group, shown with rowspan). A grid of photos with captions and
a row or grid of KPI tiles (a label and its value in one box) stay as they are."""
from __future__ import annotations

import pymupdf

from app.extraction import layout
from app.extraction.pdf import read_pages
from app.extraction.schema_builder import extract

META = {"company_name": "Acme Ltd", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "fy", "currency": "INR", "reporting_unit": "₹ crore"}
NAVY, PALE, ARROW = (0.1, 0.2, 0.4), (0.93, 0.95, 0.98), (0.73, 0.8, 0.9)

GROUPS = [("Reach of", "Products", [("Brands", "4", "25"), ("Packs", "<90", "1,500+")]),
          ("Size of", "Network", [("Depots", "7", "30"), ("Towns", "12K", "2 Lakh+"), ("Shops", "0.5 Mn", "3 Mn+")])]


def _text(page, rect, text, *, size=12, color=(0, 0, 0)):
    """`text` centred in `rect`."""
    w = pymupdf.get_text_length(text, fontsize=size)
    page.insert_text(((rect.x0 + rect.x1 - w) / 2, (rect.y0 + rect.y1) / 2 + size / 3), text, fontsize=size, color=color)


def _box_table_page() -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((30, 40), "Business Transformation", fontsize=24)
    for x0, t in ((320, "2009-10"), (640, "2024-25")):         # the column names, on dark boxes
        r = pymupdf.Rect(x0, 80, x0 + 110, 115)
        page.draw_rect(r, color=None, fill=NAVY)
        _text(page, r, t, color=(1, 1, 1))
    y = 130
    for g1, g2, rows in GROUPS:
        top = y
        band = pymupdf.Rect(305, y - 6, 765, y + 40 * len(rows) - 4)
        page.draw_rect(band, color=None, fill=PALE)                # the pale band under the group's rows
        for name, a, b in rows:
            left, right = pymupdf.Rect(320, y, 430, y + 28), pymupdf.Rect(640, y, 750, y + 28)
            page.draw_rect(left, color=(0, 0, 0), width=0.7)
            page.draw_rect(right, color=(0, 0, 0), width=0.7)
            _text(page, left, a)
            _text(page, right, b)
            # the measure on an arrow pointing from the old value to the new one
            sh = page.new_shape()
            sh.draw_polyline([(465, y), (590, y), (590, y - 3), (607, y + 14), (590, y + 31), (590, y + 28),
                              (465, y + 28), (465, y)])
            sh.finish(color=None, fill=ARROW, closePath=True)
            sh.commit()
            _text(page, pymupdf.Rect(465, y, 590, y + 28), name)
            y += 40
        grp = pymupdf.Rect(180, top - 6, 300, y - 4)              # the group's own box, beside its rows
        page.draw_rect(grp, color=(0.5, 0.5, 0.5), fill=(0.9, 0.9, 0.95), width=0.7)
        _text(page, pymupdf.Rect(grp.x0, grp.y0, grp.x1, (grp.y0 + grp.y1) / 2 + 2), g1)
        _text(page, pymupdf.Rect(grp.x0, (grp.y0 + grp.y1) / 2 - 2, grp.x1, grp.y1), g2)
        y += 20
    return doc


def test_boxes_in_rows_and_columns_are_one_table_with_row_groups():
    p = read_pages(_box_table_page(), [0])[0]
    els = layout.analyse_page(p, set(), 12.0)
    tables = [e for e in els if isinstance(e, layout.TableEl)]
    assert len(tables) == 1 and not any(isinstance(e, layout.ChartEl) for e in els), els
    t = tables[0]
    txt = lambda ws: " ".join(w.text for w in ws or [])            # noqa: E731
    assert [txt(c.words) for c in t.header_rows[0]] == ["2009-10", "2024-25"]
    names = [txt(lab) for lab, _ in t.rows]
    assert names == [r[0] for _g1, _g2, rows in GROUPS for r in rows]          # the arrows' words name the rows
    assert [[txt(c) for c in cells] for _, cells in t.rows] == [[r[1], r[2]] for _g1, _g2, rows in GROUPS for r in rows]
    assert [(s, n, txt(ws)) for s, n, ws in t.row_groups] == [(0, 2, "Reach of Products"), (2, 3, "Size of Network")]
    # every word of the table is in it once: none left over as page text
    rest = " ".join(txt(e.words) for e in els if isinstance(e, layout.TextEl))
    assert rest == "Business Transformation"


def test_box_table_reaches_the_web_page_as_one_table_with_rowspan():
    schema, _art = extract(_box_table_page().tobytes(), dict(META))
    tables = [b for s in schema["sections"] for b in s["blocks"] if b["type"] == "table"]
    assert len(tables) == 1
    b = tables[0]
    assert b.get("row_groups") and b["rows"][0]["group"]["rowspan"] == 2 and b["rows"][2]["group"]["rowspan"] == 3
    assert b["rows"][1].get("in_group") and not b["rows"][1].get("group")
    # its values are checked figures
    assert all("f" in r for row in b["rows"] for c in row["cells"] for r in c["runs"][:1])
    from app.render import site
    src = '{% from "_macros.html" import table with context %}{{ table(b, figures, sec, m) }}'
    html = site._ENV.from_string(src).render(b=b, figures=schema["figures"], sec={"id": "s1", "heading": None, "type": "other"}, m={})
    assert html.count('scope="rowgroup"') == 2 and 'rowspan="2"' in html and 'rowspan="3"' in html
    assert html.count("<tr") == 1 + 5                               # the header row and one row a measure


def _photo_grid_page() -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.set_rect(pix.irect, (120, 160, 90))
    for i, cap in enumerate(["Hotels", "Paper", "Foods", "Agri", "Packs", "Retail", "Water", "Solar", "Wind"]):
        r = pymupdf.Rect(100 + 260 * (i % 3), 60 + 150 * (i // 3), 330 + 260 * (i % 3), 190 + 150 * (i // 3))
        page.insert_image(r, pixmap=pix)
        _text(page, pymupdf.Rect(r.x0, r.y1 - 30, r.x1, r.y1), cap, color=(1, 1, 1))
    return doc


def test_photo_grid_is_no_table():
    p = read_pages(_photo_grid_page(), [0])[0]
    assert layout.box_tables(p.words, p.boxes) == []
    assert not any(isinstance(e, layout.TableEl) for e in layout.analyse_page(p, set(), 12.0))


def test_kpi_tiles_are_no_table():
    """A row of KPI tiles, and a grid of them: each tile holds a label and its value together."""
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    for row in range(3):
        for col, (label, value) in enumerate([("Revenue", "1,234"), ("EBITDA", "456"), ("Margin", "37%"), ("PAT", "321")]):
            r = pymupdf.Rect(60 + 220 * col, 80 + 140 * row, 260 + 220 * col, 200 + 140 * row)
            page.draw_rect(r, color=None, fill=PALE)
            _text(page, pymupdf.Rect(r.x0, r.y0, r.x1, r.y0 + 50), label)
            _text(page, pymupdf.Rect(r.x0, r.y0 + 50, r.x1, r.y1), value, size=20)
    p = read_pages(doc, [0])[0]
    assert layout.box_tables(p.words, p.boxes) == []


def test_numbered_boxed_list_beside_a_picture_is_no_table():
    """A numbered list of boxed items (a marker box and an item box per line) beside a tall box:
    two columns of boxes, not a table."""
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    tall = pymupdf.Rect(60, 100, 260, 300)
    page.draw_rect(tall, color=None, fill=NAVY)
    _text(page, pymupdf.Rect(tall.x0, tall.y0, tall.x1, tall.y0 + 40), "Consumer Goods", color=(1, 1, 1))
    for k, item in enumerate(["Packaged Foods", "Stationery Products", "Personal Care", "Safety Matches"]):
        y = 110 + 45 * k
        mark, pill = pymupdf.Rect(280, y, 304, y + 24), pymupdf.Rect(312, y, 520, y + 24)
        page.draw_oval(mark, color=None, fill=NAVY)
        _text(page, mark, str(k + 1), color=(1, 1, 1))
        page.draw_rect(pill, color=(0, 0, 0), width=0.7, radius=0.5)
        _text(page, pill, item)
    p = read_pages(doc, [0])[0]
    assert layout.box_tables(p.words, p.boxes) == []


def test_group_box_drawn_as_a_picture_is_no_backdrop_picture():
    """The group boxes drawn as images (a picture of a box, large enough to be a page picture):
    cells of the table, not photos shown again under it."""
    doc = _box_table_page()
    page = doc[0]
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 60), False)
    for x in range(60):                                          # a photo-like texture, not a flat fill
        for y in range(60):
            pix.set_pixel(x, y, ((x * 37 + y * 11) % 256, (x * 5 + y * 23) % 256, (x * y) % 256))
    page.insert_image(pymupdf.Rect(180, 124, 300, 280), pixmap=pix, overlay=False)
    schema, _art = extract(doc.tobytes(), dict(META))
    blocks = [b for s in schema["sections"] for b in s["blocks"]]
    assert [b["type"] for b in blocks if b["type"] in ("table", "chart")] == ["table"], blocks

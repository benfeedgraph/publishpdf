"""Fix round 3, arrows: an arrow or triangle printed by a number is that number's sign (marks.py), read
from the mark's own ink (which way it points), never from its colour; a KPI tile carrying such marks is
cut as printed, its faded backdrop photo inside the cut (never an empty picture of its own)."""

from __future__ import annotations

import io
import re

import pymupdf
import pytest

from app.render import cutouts, site_v2
from app.render import theme as theming
from app.v2 import build as bd
from app.v2 import marks, records
from app.v2.assemble import assemble
from app.v2.run_assemble import attach_words

THEME = theming.validate({})
P = cutouts.Piece

def _rows(shape: str, n: int = 20) -> list[list[bool]]:
    """A mark's ink as rows of pixels: a triangle pointing down or up, a disc, a box, a sideways one."""
    rows = []
    for y in range(n):
        if shape == "down":
            w = n - y
        elif shape == "up":
            w = y + 1
        elif shape == "box":
            w = n
        elif shape == "disc":
            r = n / 2
            w = int(2 * (r * r - (y + 0.5 - r) ** 2) ** 0.5)
        elif shape == "right":                  # ► : widest across its middle row, a point at its right
            w = n - abs(2 * y - n)
        elif shape == "arrow_up":               # ↑ : a head over a shaft
            w = 2 * y + 2 if y < n // 3 else n // 4
        elif shape == "arrow_down":             # ↓ : a shaft over a head
            w = n // 4 if y < n - n // 3 else 2 * (n - y) + 1
        elif shape == "thin_arrow_down":        # ↓ set in text: a long thin shaft over a small head
            w = 3 if y < n - 6 else 2 * (n - y) + 1
        rows.append([abs(x - n / 2) < w / 2 for x in range(n)])
    return rows


@pytest.mark.parametrize("shape,want", [("down", "down"), ("up", "up"), ("arrow_up", "up"), ("arrow_down", "down"),
                                        ("thin_arrow_down", "down"),
                                        ("box", None), ("disc", None), ("right", None)])
def test_which_way_a_mark_points_is_read_from_its_own_ink(shape, want):
    assert marks.pointing(_rows(shape)) == want


def test_a_mark_too_small_to_read_says_nothing():
    assert marks.pointing(_rows("down", n=4)) is None


# ------------------------------------------------------------------ a page with drawn marks

def _tri(pg, box, down: bool, fill) -> None:
    x0, y0, x1, y1 = box
    pts = [(x0, y0), (x1, y0), ((x0 + x1) / 2, y1)] if down else [(x0, y1), (x1, y1), ((x0 + x1) / 2, y0)]
    sh = pg.new_shape()
    sh.draw_polyline(pts + [pts[0]])
    sh.finish(color=None, fill=fill, closePath=True)
    sh.commit()


def _tiles_pdf() -> bytes:
    """A KPI panel: "Revenue 8082 cr. ▼17%" (a red triangle drawn pointing down), "Profit 354 cr. ▲18%"
    (drawn in the SAME red, pointing up: the colour says nothing), a number "4" in a box (a tag holding
    it, no mark), a line of prose with a percent and no mark."""
    d = pymupdf.open()
    pg = d.new_page(width=600, height=400)
    pg.insert_text((40, 60), "Revenue", fontsize=16)
    pg.insert_text((40, 100), "8082 cr.", fontsize=22)
    _tri(pg, (150, 84, 166, 100), True, (1, 0, 0))
    pg.insert_text((170, 100), "17%", fontsize=22)
    pg.insert_text((40, 160), "Profit", fontsize=16)
    pg.insert_text((40, 200), "354 cr.", fontsize=22)
    _tri(pg, (140, 184, 156, 200), False, (1, 0, 0))
    pg.insert_text((160, 200), "18%", fontsize=22)
    pg.draw_rect(pymupdf.Rect(400, 80, 430, 108), color=None, fill=(0.5, 0.1, 0.4))
    pg.insert_text((409, 100), "4", fontsize=18, color=(1, 1, 1))
    pg.insert_text((40, 300), "Margins rose 12% in the year.", fontsize=11)
    return d.tobytes()


def _pieces(data: bytes) -> list[dict]:
    from app.v2 import pieces as pc
    pages = pc.pieces(data)
    return [bd._for_assemble(pg) for pg in pages]


def test_marks_drawn_by_numbers_are_found_and_a_tag_holding_one_is_not():
    data = _tiles_pdf()
    shown = _pieces(data)
    attach_words(data, shown)
    got = sorted((m["points"], round(m["bbox"][0])) for m in shown[0]["marks"])
    assert got == [("down", 150), ("up", 140)]          # the box holding "4" is no mark


def _with(shown: list[dict], *words: str) -> list[str]:
    """The ids of the page's text pieces holding any of these words (however the page groups its lines)."""
    return [t["id"] for t in shown[0]["text"] if any(w in t["text"] for w in words)]


def _assembled(data: bytes):
    shown = _pieces(data)
    attach_words(data, shown)
    ids = {t["text"]: t["id"] for t in shown[0]["text"]}
    dr = {round(d["bbox"][0]): d["id"] for d in shown[0]["drawings"]}
    labels = [{"page": 1, "page_title": "", "title_ids": [], "page_role": "content", "blocks": [
        {"type": "kpi_tiles", "tiles": [
            {"value_ids": _with(shown, "8082", "17%") + [dr[150]], "label_ids": [ids["Revenue"]]},
            {"value_ids": _with(shown, "354", "18%") + [dr[140]], "label_ids": [ids["Profit"]]}], "ids": []},
        {"type": "label", "ids": [ids["4"]]},
        {"type": "paragraph", "ids": [ids["Margins rose 12% in the year."]]},
        {"type": "decoration", "ids": [dr[400]]}]}]
    doc = assemble(shown, labels, bd.metadata({"company_name": "Sample Co", "report_type": "annual_report",
                                               "fiscal_year": 2026, "period": "fy", "currency": "INR",
                                               "reporting_unit": "crore"}, "0" * 64, 1))
    return shown, labels, doc


def test_a_down_mark_makes_its_number_a_fall_and_an_up_mark_keeps_it_a_rise():
    _, _, doc = _assembled(_tiles_pdf())
    by_raw = {f["raw"]: f for f in doc["figures"].values()}
    assert by_raw["17%"]["value"] == "-17" and by_raw["17%"]["negative"] and by_raw["17%"]["direction"] == "down"
    assert by_raw["18%"]["value"] == "18" and by_raw["18%"]["direction"] == "up"
    assert by_raw["8082"]["value"] == "8082" and "direction" not in by_raw["8082"]   # the mark is the change's
    assert "direction" not in by_raw["12%"] and by_raw["12%"]["value"] == "12"
    assert "direction" not in by_raw["4"]
    rows = {r["raw"]: r for r in records.export_rows(doc)}
    assert (rows["17%"]["value"], rows["17%"]["direction"], rows["17%"]["row_label"]) == ("-17", "down", "Revenue")
    assert (rows["18%"]["value"], rows["18%"]["direction"]) == ("18", "up")
    assert "direction" in records.EXPORT_FIELDS


def test_a_typed_glyph_mark_signs_the_number_after_it():
    doc = {"figures": {"a": {"raw": "17%", "kind": "percent", "value": "17", "source": {"page": 1, "bbox": [50, 10, 80, 22]}},
                       "b": {"raw": "3%", "kind": "percent", "value": "3", "source": {"page": 1, "bbox": [150, 10, 172, 22]}}}}
    pages = [{"page": 1, "marks": [{"id": "p1-w1", "bbox": [36, 10, 47, 22], "points": "down", "glyph": "▼"},
                                   {"id": "p1-w3", "bbox": [136, 10, 147, 22], "points": "up", "glyph": "▲"}]}]
    assert marks.signs(doc, pages) == 1
    assert doc["figures"]["a"]["value"] == "-17" and doc["figures"]["b"]["value"] == "3"
    assert "mark_drawn" not in doc["figures"]["a"]           # a typed glyph is in the text already


def test_a_mark_with_another_word_between_it_and_the_number_signs_nothing():
    doc = {"figures": {"a": {"raw": "17%", "kind": "percent", "value": "17", "source": {"page": 1, "bbox": [90, 10, 120, 22]}}}}
    pages = [{"page": 1, "marks": [{"id": "p1-d1", "bbox": [36, 10, 47, 22], "points": "down"}]}]
    assert marks.signs(doc, pages, {1: [(50, 10, 85, 22)]}) == 0
    assert doc["figures"]["a"]["value"] == "17"


def test_tiles_shown_as_text_print_the_drawn_mark_and_the_signed_value():
    shown, labels, doc = _assembled(_tiles_pdf())
    files = site_v2.render_report_v2(doc, theme=THEME)          # (no PDF: no cut, the tiles as text)
    page = files["fy2026/annual-report/index.html"].decode()
    fid = next(k for k, f in doc["figures"].items() if f["raw"] == "17%")
    assert re.search(r'<span class="dir" data-pc="#ff0000">▼</span>&nbsp;<data value="-17" data-fig="%s" class="neg">17%%</data>' % fid, page)
    up = next(k for k, f in doc["figures"].items() if f["raw"] == "18%")
    assert re.search(r'▲</span>&nbsp;<data value="18" data-fig="%s">18%%</data>' % up, page)
    md = files["fy2026/annual-report/report.md"].decode()
    assert "▼ 17%" in md and "▲ 18%" in md


def test_a_cut_text_layer_carries_the_signed_value_of_a_marked_figure():
    figures = {"f1": {"raw": "17%", "value": "-17", "direction": "down"}, "f2": {"raw": "8082", "value": "8082"}}
    svg = '<text><tspan data-fig="f2">8082</tspan> cr. <tspan data-fig="f1">17%</tspan></text>'
    out = site_v2.signed_layer(svg, figures)
    assert '<tspan data-fig="f1" data-value="-17">17%</tspan>' in out and '<tspan data-fig="f2">8082</tspan>' in out


# ------------------------------------------------------------------ the tile and its backdrop: one cut

def _photo(size=(240, 210)) -> bytes:
    from PIL import Image
    import random
    im = Image.new("RGB", size, (220, 230, 200))
    px = im.load()
    rnd = random.Random(5)
    for x in range(size[0]):
        for y in range(size[1]):
            v = rnd.randint(190, 240)
            px[x, y] = (v, v + 10 if v < 245 else v, v - 20)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_a_tile_on_a_faded_photo_is_cut_whole_with_its_marks_and_the_photo_once():
    d = pymupdf.open()
    pg = d.new_page(width=600, height=400)
    pg.insert_image(pymupdf.Rect(20, 30, 260, 240), stream=_photo())
    pg.insert_text((40, 60), "Revenue", fontsize=16)
    pg.insert_text((40, 100), "8082 cr.", fontsize=22)
    _tri(pg, (150, 84, 166, 100), True, (1, 0, 0))
    pg.insert_text((170, 100), "17%", fontsize=22)
    pg.insert_text((40, 160), "Profit", fontsize=16)
    pg.insert_text((40, 200), "354 cr.", fontsize=22)
    _tri(pg, (140, 184, 156, 200), True, (1, 0, 0))
    pg.insert_text((160, 200), "18%", fontsize=22)
    pg.insert_text((300, 100), "Exports grew in the quarter.", fontsize=12)
    data = d.tobytes()
    shown = _pieces(data)
    attach_words(data, shown)
    ids = {t["text"]: t["id"] for t in shown[0]["text"]}
    tri = [x["id"] for x in shown[0]["drawings"]]
    photo = shown[0]["images"][0]["id"]
    labels = [{"page": 1, "page_title": "", "title_ids": [], "page_role": "content", "blocks": [
        {"type": "kpi_tiles", "tiles": [
            {"value_ids": _with(shown, "8082", "17%") + [tri[0]], "label_ids": [ids["Revenue"]]},
            {"value_ids": _with(shown, "354", "18%") + [tri[1]], "label_ids": [ids["Profit"]]}], "ids": []},
        {"type": "image", "image_kind": "photo", "description": "backdrop", "ids": [photo], "caption_ids": []},
        {"type": "paragraph", "ids": [ids["Exports grew in the quarter."]]}]}]
    doc = assemble(shown, labels, bd.metadata({"company_name": "Sample Co", "report_type": "annual_report",
                                               "fiscal_year": 2026, "period": "fy", "currency": "INR",
                                               "reporting_unit": "crore"}, "0" * 64, 1))
    images = {im["name"]: im["data"] for pg_ in __import__("app.v2.pieces", fromlist=["pieces"]).pieces(data)
              for im in pg_["images"] if im.get("name")}
    lp = [{**labels[0], "width": 600, "height": 400, "pieces": {k: shown[0][k] for k in ("text", "images", "drawings")}}]
    files = site_v2.render_report_v2(doc, theme=THEME, pdf_bytes=data, pieces=lp,
                                     images={k: images.get(k.rsplit("/", 1)[-1]) for k in bd.picture_keys(doc)
                                             if images.get(k.rsplit("/", 1)[-1])})
    page = files["fy2026/annual-report/index.html"].decode()
    main = page[page.index("<main"):page.index("</main>")]
    tiles = next(b for s in doc["sections"] for b in s["blocks"] if b["type"] == "kpi_tiles")
    assert re.search(r'id="%s"[^>]*>.*?<svg' % tiles["id"], main, re.S), "the tiles are one cut, as printed"
    assert '<ul class="v2-kpis"' not in main                     # not as text cards
    assert main.count("<img") == 0 or "backdrop" not in main     # the photo is not shown on its own beside the cut
    f17 = next(k for k, f in doc["figures"].items() if f["raw"] == "17%")
    assert f'<tspan data-fig="{f17}" data-value="-17">17%</tspan>' in main


def test_a_mark_set_over_its_number_signs_it_and_one_by_a_drivers_name_is_found():
    doc = {"figures": {"a": {"raw": "9%", "kind": "percent", "value": "9", "source": {"page": 1, "bbox": [722, 263, 735, 275]}},
                       "b": {"raw": "422", "kind": "number", "value": "422", "source": {"page": 1, "bbox": [653, 253, 686, 275]}}}}
    pages = [{"page": 1, "marks": [{"id": "p1-d14", "bbox": [718, 251, 729, 259], "points": "down", "colour": "#ff0000"}]}]
    assert marks.signs(doc, pages) == 1
    assert doc["figures"]["a"]["value"] == "-9" and doc["figures"]["b"]["value"] == "422"
    assert marks._by_words((484, 463, 507, 489), [(377, 469, 468, 486)])          # "S. Acid Price" then its arrow
    assert not marks._by_words((484, 300, 507, 326), [(377, 469, 468, 486)])      # (not on its line)


def test_a_table_of_a_row_or_two_is_set_out_as_tiles():
    one = {"type": "table", "page_groups": [{"header_rows": [[{"runs": [{"t": "Revenue"}]}]], "rows": [[{"runs": [{"t": "58,203"}]}]]}]}
    many = {"type": "table", "page_groups": [{"header_rows": [[{}]], "rows": [[{}], [{}], [{}]]}]}
    assert site_v2._tile_table(one) and not site_v2._tile_table(many)


def test_tile_tables_are_cut_to_their_words_and_marks_and_a_caption_set_in_anothers_tiles_is_its():
    from tests.test_v2_fix3_panels import P, _txt
    pieces = [_txt("p1-t7", (63, 197, 126, 219), "66,058"), _txt("p1-t12", (139, 207, 158, 219), "13%"),
              _txt("p1-t10", (66, 303, 103, 316), "58,203"), _txt("p1-t2", (66, 239, 128, 256), "Revenue"),
              P("p1-d7", "drawing", (138, 195, 149, 203), {"fill": "#00b050"}),
              P("p1-d2", "drawing", (42, 41, 881, 42), {"stroke": "#d9d9d9"}),
              _txt("p1-t45", (534, 403, 596, 425), "25,494"), _txt("p1-t50", (609, 413, 628, 425), "10%"),
              _txt("p1-t48", (536, 481, 569, 492), "23,135"), P("p1-d19", "drawing", (608, 401, 619, 409), {"fill": "#00933a"})]
    one = {"id": "s1b1", "type": "table", "ids": ["p1-t7", "p1-t12", "p1-t10", "p1-d2", "p1-d7"], "source": {"page": 1},
           "page_groups": [{"header_rows": [[{"ids": ["p1-t7"]}]], "rows": [{"cells": [{"ids": ["p1-t10"]}]}]}]}
    three = {"id": "s1b3", "type": "table", "ids": ["p1-t45", "p1-t50", "p1-t48", "p1-t2"], "source": {"page": 1},
             "page_groups": [{"caption": {"ids": ["p1-t2"]}, "header_rows": [[{"ids": ["p1-t45"]}]],
                              "rows": [{"cells": [{"ids": ["p1-t48"]}]}]}]}
    marks_of = {1: [{"id": "p1-d7", "bbox": [138, 195, 149, 203], "points": "up"},
                    {"id": "p1-d19", "bbox": [608, 401, 619, 409], "points": "up"}]}
    crops, released = site_v2._tile_crops([one, three], {1: pieces}, marks_of)
    assert crops["s1b1"] == (63, 195, 158, 316)               # its words and its mark, not the long rule
    assert crops["s1b3"][0] >= 534                             # not stretched back to the caption
    assert released == {"p1-t2"}                               # the tile name printed in the first table's tiles

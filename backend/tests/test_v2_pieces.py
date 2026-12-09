"""v2 step 1: the PDF read into pieces with page-scoped ids (app/v2/pieces.py).

  - ids are page-scoped (p{page}-t/i/d{k}) and the same PDF always gives the same pieces;
  - text lines keep their styles, are cut at wide gaps (columns) but never after a list mark, and
    text nobody sees is left out as the current extractor leaves it out;
  - every placed image is a piece with the PDF's own picture file (decoded when the browser can't
    show it as stored);
  - drawn shapes are read through the streaming callback only, and a chart's bars are one piece.
"""

from __future__ import annotations

import io

import pymupdf
import pytest
from PIL import Image

from app.v2 import pieces as pc


def _png(colour=(200, 30, 30), size=(40, 30)) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, *size), False)
    pix.set_rect(pix.irect, colour)
    return pix.tobytes("png")


def _deck() -> bytes:
    doc = pymupdf.open()
    p1 = doc.new_page(width=600, height=400)
    p1.insert_text((40, 40), "Quarterly results", fontname="hebo", fontsize=20, color=(0.1, 0.2, 0.6))
    p1.insert_text((40, 80), "Revenue", fontname="helv", fontsize=10)
    p1.insert_text((300, 80), "1,234", fontname="helv", fontsize=10)        # a column far to the right
    p1.insert_text((40, 110), "•", fontname="helv", fontsize=10)       # a list mark set at its indent...
    p1.insert_text((70, 110), "Growth in every segment", fontname="helv", fontsize=10)   # ...and its item
    p1.insert_text((40, 130), "too small to read", fontname="helv", fontsize=1.5)
    p1.insert_image(pymupdf.Rect(400, 150, 560, 270), stream=_png())
    for k in range(8):                                                       # a chart's bars
        p1.draw_rect(pymupdf.Rect(60 + 30 * k, 360 - 20 * (k + 1), 80 + 30 * k, 360), color=None, fill=(0.2, 0.4, 0.8))
    p2 = doc.new_page(width=600, height=400)
    p2.insert_text((40, 40), "Second page", fontname="helv", fontsize=14)
    p2.insert_image(pymupdf.Rect(40, 60, 120, 120), stream=_png((20, 160, 20)))
    p2.draw_line((40, 200), (560, 200), color=(0, 0, 0), width=1)
    return doc.tobytes()


def test_ids_are_page_scoped_and_the_read_is_deterministic():
    data = _deck()
    a, b = pc.pieces(data), pc.pieces(data)
    assert [pc.without_data(p) for p in a] == [pc.without_data(p) for p in b]
    assert [p["page"] for p in a] == [1, 2]
    for page in a:
        n = page["page"]
        ids = pc.all_ids(page)
        assert len(ids) == len(set(ids))
        for kind, tag in (("text", "t"), ("images", "i"), ("drawings", "d")):
            assert [x["id"] for x in page[kind]] == [f"p{n}-{tag}{k}" for k in range(1, len(page[kind]) + 1)]
    assert (a[0]["width"], a[0]["height"]) == (600, 400)


def test_text_lines_keep_their_style_are_cut_at_columns_and_hide_nothing_seen():
    page = pc.pieces(_deck())[0]
    texts = [t["text"] for t in page["text"]]
    assert texts[:3] == ["Quarterly results", "Revenue", "1,234"] and len(texts) == 4
    mark, item = texts[3].split(" ", 1)                       # the mark set alone at its indent joins its item
    assert len(mark) == 1 and item == "Growth in every segment"
    title = page["text"][0]
    assert title["bold"] and not title["italic"] and title["size"] == 20
    assert title["colour"] == "#1a3399"
    assert title["bbox"][0] == pytest.approx(40, abs=1)
    assert "too small to read" not in " ".join(texts)          # under pdf.MIN_VISIBLE_PT: nobody reads it


def test_a_tables_nil_dashes_in_two_columns_are_two_pieces():
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=400)
    p.insert_text((40, 60), "Government Stock 2030", fontname="helv", fontsize=8.5)
    p.insert_text((300, 60), "–", fontname="helv", fontsize=8.5)          # nil, nil, a value, a column each
    p.insert_text((360, 60), "–", fontname="helv", fontsize=8.5)
    p.insert_text((420, 60), "1,234", fontname="helv", fontsize=8.5)
    texts = [t["text"] for t in pc.pieces(doc.tobytes())[0]["text"]]
    assert len(texts) == 4 and texts[0] == "Government Stock 2030" and texts[3] == "1,234"
    assert len(texts[1]) == 1 and texts[1] == texts[2]                       # (helv reads the dash back as "·")


def test_white_text_on_the_white_page_is_left_out():
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=400)
    for k in range(6):
        p.insert_text((40, 40 + 20 * k), f"A visible line of text number {k}", fontname="helv", fontsize=10)
    p.insert_text((40, 300), "hidden leftover", fontname="helv", fontsize=10, color=(1, 1, 1))
    texts = [t["text"] for t in pc.pieces(doc.tobytes())[0]["text"]]
    assert "hidden leftover" not in texts and len(texts) == 6


def test_every_placed_image_is_a_piece_with_the_pdfs_own_file():
    pages = pc.pieces(_deck())
    im = pages[0]["images"][0]
    assert im["bbox"] == [400, 150, 560, 270]
    assert im["xref"] > 0 and im["pixels"] == [40, 30]
    assert im["format"] in ("png", "jpeg") and im["name"] == f"x{im['xref']}.{im['format']}"
    with Image.open(io.BytesIO(im["data"])) as got:
        assert got.size == (40, 30)
        assert got.convert("RGB").getpixel((5, 5)) == (200, 30, 30)
    green = pages[1]["images"][0]
    with Image.open(io.BytesIO(green["data"])) as got:
        assert got.convert("RGB").getpixel((5, 5)) == (20, 160, 20)
    assert "data" not in pc.without_data(pages[0])["images"][0]


def test_a_cmyk_picture_is_given_as_rgb():
    pix = pymupdf.Pixmap(pymupdf.csCMYK, pymupdf.IRect(0, 0, 20, 20), False)
    pix.set_rect(pix.irect, (0, 255, 255, 0))                  # full magenta + yellow: red
    doc = pymupdf.open()
    doc.new_page(width=200, height=200).insert_image(pymupdf.Rect(10, 10, 90, 90), pixmap=pix)
    im = pc.pieces(doc.tobytes())[0]["images"][0]
    with Image.open(io.BytesIO(im["data"])) as got:
        assert got.mode in ("RGB", "RGBA", "L", "P")
        r, g, b = got.convert("RGB").getpixel((5, 5))
        assert r > 200 and g < 80 and b < 80


def test_drawings_are_read_with_the_callback_only_and_a_charts_bars_are_one_piece(monkeypatch):
    calls = []
    real = pymupdf.Page.get_cdrawings

    def cdrawings(self, *a, **kw):
        calls.append(kw.get("callback") is not None)
        return real(self, *a, **kw)

    def never(self, *a, **kw):
        raise AssertionError("page.get_drawings builds every path at once")
    monkeypatch.setattr(pymupdf.Page, "get_cdrawings", cdrawings)
    monkeypatch.setattr(pymupdf.Page, "get_drawings", never)
    pages = pc.pieces(_deck())
    assert calls and all(calls)
    bars = [d for d in pages[0]["drawings"] if d["fill"] == "#3366cc"]
    assert len(bars) == 1 and bars[0]["paths"] == 8
    assert bars[0]["bbox"] == [60, 200, 290, 360]
    rule = pages[1]["drawings"]
    assert len(rule) == 1 and rule[0]["stroke"] == "#000000" and rule[0]["fill"] is None
    assert rule[0]["bbox"][1] < 200 < rule[0]["bbox"][3]          # (a line's box holds its ink)


def test_many_small_shapes_are_cut_into_a_bounded_number_of_pieces():
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=400)
    for k in range(400):                                       # a scatter of shapes in many colours
        x, y = 20 + (k * 37) % 560, 20 + (k * 53) % 360
        p.draw_rect(pymupdf.Rect(x, y, x + 3, y + 3), color=None, fill=((k % 7) / 7, (k % 5) / 5, (k % 3) / 3))
    p.draw_rect(pymupdf.Rect(0, 0, 600, 400), color=None, fill=(0.95, 0.95, 0.95))   # a page-sized backdrop
    page = pc.pieces(doc.tobytes())[0]
    assert len(page["drawings"]) <= pc.MAX_DRAWINGS
    assert sum(d["paths"] for d in page["drawings"]) == 401
    assert any(d["bbox"] == [0, 0, 600, 400] and d["paths"] == 1 for d in page["drawings"])


def test_a_picture_covered_whole_by_pictures_drawn_over_it_is_marked_hidden():
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=400)
    p.insert_image(pymupdf.Rect(40, 40, 140, 120), stream=_png((10, 10, 200)))       # a copy...
    p.insert_image(pymupdf.Rect(40, 40, 140, 120), stream=_png((200, 10, 10)))       # ...covered by this one
    p.insert_image(pymupdf.Rect(300, 40, 400, 120), stream=_png((10, 200, 10)))      # partly under the next
    p.insert_image(pymupdf.Rect(350, 40, 450, 120), stream=_png((90, 90, 90)))
    ims = pc.pieces(doc.tobytes())[0]["images"]
    assert [im.get("hidden", False) for im in ims] == [True, False, False, False]      # (marked, still a piece)
    with Image.open(io.BytesIO(ims[1]["data"])) as got:
        assert got.convert("RGB").getpixel((5, 5)) == (200, 10, 10)                 # the one on top


def test_a_symbol_fonts_bullets_are_read_as_the_list_marks_they_are():
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=400)
    for k, item in enumerate(["First point of the list", "Second point", "Third point"]):
        y = 60 + 20 * k
        p.insert_text((40, y), "z", fontname="Zapfdingbats", fontsize=8)          # drawn as a bullet
        p.insert_text((52, y), item, fontname="helv", fontsize=10)
    texts = [t["text"] for t in pc.pieces(doc.tobytes())[0]["text"]]
    assert texts == ["\u2022 First point of the list", "\u2022 Second point", "\u2022 Third point"]


def test_a_flat_or_smooth_picture_is_marked_plain():
    noisy = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    for x in range(40):
        for y in range(40):
            noisy.set_pixel(x, y, ((x * 97 + y * 31) % 256, (x * 13 + y * 101) % 256, (x * y) % 256))
    ramp = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 40), False)
    for x in range(200):
        for y in range(40):
            ramp.set_pixel(x, y, (x, x, x))                                  # a smooth gradient
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=400)
    p.insert_image(pymupdf.Rect(40, 40, 140, 140), stream=_png((30, 60, 200), (40, 40)))   # one flat colour
    p.insert_image(pymupdf.Rect(200, 40, 300, 140), pixmap=noisy)
    p.insert_image(pymupdf.Rect(320, 40, 520, 80), pixmap=ramp)
    ims = pc.pieces(doc.tobytes())[0]["images"]
    assert [im.get("plain", False) for im in ims] == [True, False, True]


def test_a_picture_with_a_soft_mask_keeps_it():
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), True)       # with alpha: stored with an SMask
    pix.set_rect(pix.irect, (200, 30, 30, 255))
    pix.set_rect(pymupdf.IRect(0, 0, 10, 20), (0, 0, 0, 0))                     # left half see-through
    doc = pymupdf.open()
    doc.new_page(width=200, height=200).insert_image(pymupdf.Rect(10, 10, 90, 90), pixmap=pix)
    im = pc.pieces(doc.tobytes())[0]["images"][0]
    with Image.open(io.BytesIO(im["data"])) as got:
        assert got.mode == "RGBA"
        assert got.getpixel((2, 10))[3] == 0 and got.getpixel((15, 10))[3] == 255
        assert got.getpixel((15, 10))[:3] == (200, 30, 30)


def test_a_picture_under_an_opaque_panel_or_its_own_copy_is_hidden():
    png_alpha = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), True)
    png_alpha.set_rect(png_alpha.irect, (10, 120, 10, 255))
    png_alpha.set_rect(pymupdf.IRect(0, 0, 5, 5), (0, 0, 0, 0))
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=400)
    p.insert_image(pymupdf.Rect(40, 40, 120, 120), pixmap=png_alpha)        # a see-through logo...
    p.insert_image(pymupdf.Rect(40, 40, 120, 120), pixmap=png_alpha)        # ...and its copy over it
    p.insert_image(pymupdf.Rect(300, 40, 380, 120), stream=_png((200, 200, 0), (20, 20)))
    p.draw_rect(pymupdf.Rect(290, 30, 390, 130), color=None, fill=(1, 1, 1))  # an opaque panel painted over it
    ims = pc.pieces(doc.tobytes())[0]["images"]
    assert [im.get("hidden", False) for im in ims] == [True, False, True]


def test_a_symbol_fonts_bullet_glued_to_its_word_is_read_as_a_bullet():
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=400)
    for k, item in enumerate(["Build capacity", "Create value", "Grow together"]):
        y = 60 + 20 * k
        tw = pymupdf.TextWriter(p.rect)
        tw.append((40, y), "z", font=pymupdf.Font("zadb"), fontsize=8)       # the mark, set right against...
        tw.append((46, y), item, font=pymupdf.Font("helv"), fontsize=10)    # ...its item's first word
        tw.write_text(p)
    texts = [t["text"] for t in pc.pieces(doc.tobytes())[0]["text"]]
    assert texts == ["\u2022 Build capacity", "\u2022 Create value", "\u2022 Grow together"]


def test_a_picture_drawn_again_over_itself_a_little_shifted_shows_once():
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=400)
    x = p.insert_image(pymupdf.Rect(40, 40, 120, 100), stream=_png((200, 30, 30), (20, 20)))
    p.insert_image(pymupdf.Rect(56, 38, 136, 98), xref=x)                    # the same picture, shifted, over it
    p.insert_image(pymupdf.Rect(300, 40, 380, 100), xref=x)                  # ...and once more, apart
    ims = pc.pieces(doc.tobytes())[0]["images"]
    assert [im.get("hidden", False) for im in ims] == [True, False, False]


def _logo(colour) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    pix.set_rect(pix.irect, (255, 255, 255))
    for k in range(0, 20, 4):                                                # (stripes: a picture, not a flat colour)
        pix.set_rect(pymupdf.IRect(k, 0, k + 2, 20), colour)
    return pix.tobytes("png")


def test_a_copy_of_a_picture_under_other_pictures_is_hidden_when_another_copy_shows():
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=400)
    logo = p.insert_image(pymupdf.Rect(40, 40, 120, 100), stream=_logo((200, 30, 30)))             # an older layer...
    p.insert_image(pymupdf.Rect(30, 30, 130, 80), stream=_logo((30, 30, 200)))                     # ...mostly under another logo
    p.insert_image(pymupdf.Rect(300, 40, 380, 100), xref=logo)                                     # the copy that shows
    p.insert_image(pymupdf.Rect(40, 200, 120, 260), stream=_logo((30, 200, 30)))                   # one picture,
    p.insert_image(pymupdf.Rect(300, 200, 380, 260), stream=_logo((90, 90, 90)))                   # each shown once
    ims = pc.pieces(doc.tobytes())[0]["images"]
    assert [im.get("covered_copy", False) for im in ims] == [True, False, False, False, False]
    assert not any(im.get("hidden") for im in ims)                           # (hidden only after labelling)

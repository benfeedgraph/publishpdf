"""Content pictures are never dropped for their shape or place: a small product shot that stands tall,
a brand logo set in a grid that reaches into the margin band, a logo drawn in vectors beside the
others of its grid. And a cut-out as wide as the column keeps its laid-over words readable."""
import re

import pymupdf

from app.extraction import pdf
from app.render import site
from app.render.elements import _drawn_charts, _keys_under, _label_bar, corner_mark, in_a_set

W, H = 960.0, 540.0


def _pix(rgb=(200, 30, 40)):
    p = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 8, 8), 0)
    p.set_rect(p.irect, rgb)
    return p


def test_a_small_picture_standing_tall_is_still_a_small_picture():
    # a bottle shot 72 x 123pt on a 960 x 540 slide: under 3% of the page (no picture region),
    # taller than a fifth of it — it was in neither list, and the page lost it
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    p.insert_image(pymupdf.Rect(108, 115, 180, 238), pixmap=_pix())
    p.insert_image(pymupdf.Rect(0, 0, 20, H), pixmap=_pix((0, 0, 90)))      # the slide's edge strip
    regions = pdf._logo_regions(p)
    assert [tuple(round(v) for v in r) for r in regions] == [(108, 115, 180, 238)]


def test_a_corner_logo_alone_is_the_templates_mark_but_one_of_a_grid_is_content():
    A4W, A4H = 595.0, 842.0
    mark = (479, 745, 521, 770)                      # a small picture in the bottom-right band
    assert corner_mark(mark, A4W, A4H)
    assert corner_mark(mark, A4W, A4H, [mark])        # (itself is no neighbour)
    # ...set right under another logo of its size (a grid of brand logos): one of the set
    above = (481, 708, 522, 736)
    assert in_a_set(mark, [above]) and not corner_mark(mark, A4W, A4H, [mark, above])
    # a big photo nearby, or a logo far off, makes no set
    assert corner_mark(mark, A4W, A4H, [mark, (300, 560, 560, 740)])
    assert not in_a_set(mark, [(300, 560, 560, 740)])
    assert not in_a_set(mark, [(100, 745, 142, 770)])
    # pictures that all sit in the corner (a few packs drawn there) are judged as before
    assert corner_mark(mark, A4W, A4H, [mark, (479, 790, 521, 815)])


def test_a_row_of_pictures_under_a_strip_is_the_next_row_not_a_key():
    strip = (303, 0, 956, 177)                       # a collage's first row, read as one strip
    ad = (303, 181, 462, 358)                        # the first ad of its second row: as tall as it
    assert sorted(_keys_under([strip, ad], set())) == sorted([strip, ad])
    # a legend strip under a map is part of it
    legend = (320, 182, 500, 230)
    assert _keys_under([strip, legend], set()) == [(303, 0, 956, 230)]


def _line_block(x0, y0, x1, y1, text):
    return {"bbox": (x0, y0, x1, y1), "lines": [{"bbox": (x0, y0, x1, y1), "spans": [{"text": text}]}]}


def test_a_heading_bar_drawn_over_the_photo_it_names_is_its_caption_bar():
    photo = (42, 108, 864, 511)
    bar = (41, 60, 769, 105)
    words = [_line_block(110, 72, 700, 92, "Notebooks, Pens, Pencils, Art Stationery, Geometry Boxes")]
    assert _label_bar(bar, words, [photo])
    # (a bar far above the photo is no caption bar of it)
    assert not _label_bar((41, 10, 769, 40), [_line_block(110, 15, 700, 35, "Notebooks, Pens")], [photo])


def test_a_logo_drawn_in_vectors_beside_a_grid_of_them_stays_with_the_grid():
    # five marks drawn close together (kept as one drawing) and, a little above, two small
    # logos of a few shapes each: they are part of the drawing, never cut off and lost
    paths = [((314 + 30 * k, 745, 340 + 30 * k, 790), "#c0202a", 2) for k in range(5)]
    paths += [((262, 708, 318, 738), "#c0202a", 2), ((355, 703, 395, 740), "#d04010", 1)]
    (box,) = _drawn_charts((257, 679, 481, 822), paths, [], [], 595.0, 842.0)
    assert box[0] <= 262 and box[1] <= 703 and box[2] >= 460 and box[3] >= 790
    # a small cluster far from the drawing is not pulled in
    far = [((314 + 30 * k, 745, 340 + 30 * k, 790), "#c0202a", 2) for k in range(5)] + [((40, 100, 70, 120), "#c0202a", 2)]
    (box,) = _drawn_charts((0, 0, 595, 842), far, [], [], 595.0, 842.0)
    assert box[0] >= 300


def _crop(sizes, w=1161.65):
    words = " ".join(f'<span class="w" style="--x:1;--y:2;--s:{s}">w{i}</span>' for i, s in enumerate(sizes))
    return {"w": w, "h": 658.7, "img_w": 100, "left": 0, "top": 0, "bg": "p8.webp", "html": words}


def test_a_full_column_cut_out_keeps_its_laid_over_words_readable():
    t = site._ENV.from_string('{% import "_document.html" as d %}{{ d.vis_crop(c) }}')
    # a spread 1162pt wide (1859px natural) whose smallest word is 0.775% of it: shown at the
    # body's 1040px that word is 8px; it needs 1162px
    html = t.render(c=_crop([0.775, 1.2]), base_path="/")
    assert 'style="--vw:1859px;--mw:1162px"' in html and 'tabindex="0"' in html
    # (a cut-out that fits the body takes no focus; one without words carries no --mw)
    assert 'tabindex' not in t.render(c=_crop([2.0], w=400), base_path="/")
    assert "--mw" not in t.render(c=_crop([]), base_path="/")
    # it scrolls inside its own frame rather than shrink its words (never the page; phones apart)
    css = site.WEB_CSS
    rule = re.search(r'@media \(min-width:641px\)\{\.web-vis\[style\*="--mw"\]\{overflow-x:auto\}'
                     r'\.web-vis\[style\*="--mw"\]>\.rf-vis\{min-width:var\(--mw\)\}\}', css)
    assert rule


def _photo(seed=7, n=64):
    """A picture with detail (random pixels): a photo, in many inks."""
    import random
    rnd = random.Random(seed)
    return pymupdf.Pixmap(pymupdf.csRGB, n, n, bytes(rnd.randrange(256) for _ in range(n * n * 3)), False)


def _gradient(w=256, h=16, rgb=(200, 200, 210)):
    """A bar shaded top to bottom (a little detail, far less than a photo's)."""
    data = bytearray()
    for y in range(h):
        k = 1.0 - 0.4 * y / max(1, h - 1)
        data += bytes(int(c * k) for c in rgb) * w
    return pymupdf.Pixmap(pymupdf.csRGB, w, h, bytes(data), False)


def test_many_small_logos_are_kept_unless_they_tile_the_page():
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    for k in range(24):                                   # a brand table and a strip of logos
        x, y = 60 + (k % 6) * 80, 480 + (k // 6) * 60
        p.insert_image(pymupdf.Rect(x, y, x + 50, y + 22), pixmap=_pix((20 * k % 255, 40, 90)))
    assert len(pdf._logo_regions(p)) == 24
    q = doc.new_page(width=200, height=200)               # a scan cut into 25 tiles
    for k in range(25):
        x, y = (k % 5) * 40, (k // 5) * 40
        q.insert_image(pymupdf.Rect(x, y, x + 40, y + 40), pixmap=_pix((k * 9, 9, 9)))
    assert pdf._logo_regions(q) == []


def test_a_round_photo_set_on_a_text_banner_is_kept_when_the_banner_is_its_texts_ground():
    from app.render.elements import page_elements
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    p.insert_image(pymupdf.Rect(84, 122, 895, 216), pixmap=_gradient(rgb=(20, 110, 40)))     # the banner
    p.insert_image(pymupdf.Rect(42, 123, 135, 211), pixmap=_photo())                          # the photo on its end
    p.insert_text((170, 150), "Deliver sustainable competitive advantage to the businesses of the group",
                  fontname="helv", fontsize=12)
    p.insert_text((170, 175), "with high quality and cost competitive sourcing across the country", fontname="helv",
                  fontsize=12)
    pics = [e.bbox for e in page_elements(p, {"figures": {}, "sections": []}, 1, []) if e.kind == "picture"]
    assert any(abs(b[0] - 42) <= 2 and abs(b[2] - 135) <= 2 for b in pics)


def test_a_shaded_heading_bar_over_a_photo_is_its_words_ground_not_a_picture():
    from app.render.elements import page_elements
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    p.insert_image(pymupdf.Rect(41, 60, 769, 105), pixmap=_gradient())                        # the bar
    p.insert_image(pymupdf.Rect(42, 108, 864, 511), pixmap=_photo(9))                         # the range's photo
    p.insert_text((110, 88), "Notebooks, Pens, Pencils, Art Stationery, Geometry Boxes", fontname="helv", fontsize=14)
    els = page_elements(p, {"figures": {}, "sections": []}, 1, [])
    pics = [e.bbox for e in els if e.kind == "picture"]
    assert not any(abs(b[1] - 60) <= 2 and b[3] <= 106 for b in pics)
    assert any("Notebooks" in e.text for e in els if e.kind == "text")


def test_a_row_of_brand_marks_drawn_in_vectors_on_a_card_is_one_picture():
    # a card of words, and on it three marks in a row, each drawn in two inks (logos, not icons)
    paths = [((44, 262, 538, 410), "#e8e1dc", 1)]
    for x0 in (225, 330, 437):
        paths += [((x0, 320, x0 + 15, 337), "#2c3868", 3), ((x0 + 18, 321, x0 + 66, 330), "#009dd9", 4)]
    words = [{"bbox": (60, 270, 300, 290), "lines": [{"bbox": (60, 270, 300, 290), "spans": [{"text": "Full-stack platforms:"}]}]}]
    (box,) = _drawn_charts((215, 290, 516, 367), paths, [], words, 595.0, 842.0)
    assert box[0] <= 225 and box[2] >= 503 and 318 <= box[1] and box[3] <= 340
    # three icons in one ink each are no logo strip
    icons = [((44, 262, 538, 410), "#e8e1dc", 1)] + [((x0, 320, x0 + 30, 337), "#2c3868", 3) for x0 in (225, 330, 437)]
    assert _drawn_charts((215, 290, 516, 367), icons, [], words, 595.0, 842.0) == []


def test_a_passage_on_a_coloured_panel_is_a_box_of_text_not_a_pill():
    from app.render import ai_layout
    from app.render.elements import Element
    long = Element("t1", "text", (100, 100, 300, 160), text=" ".join(["word"] * 30), html=" ".join(["word"] * 30),
                   size=9.0, safe=True, lines=5, meta={"bg": "#a3326b"})
    short = Element("t2", "text", (100, 40, 300, 60), text="Enablers", html="Enablers", size=12.0, safe=True, lines=1,
                    meta={"bg": "#a3326b"})
    html = ai_layout.render([{"type": "paragraph", "ids": ["t2"]}, {"type": "paragraph", "ids": ["t1"]}], [short, long],
                            crop_url=lambda e: "x", W=W, H=H)
    assert 'ai-lbl ai-lbl-box' in html and re.search(r'class="[^"]*\bai-lbl"[^>]*>Enablers', html)
    assert ".ai-lbl.ai-lbl-box{" in site.WEB_CSS


def test_a_wheel_of_labelled_segments_is_one_drawing():
    from app.render.elements import _interlocked
    # five wedges of a pentagon round an empty hub: their boxes overlap a little, none holds the middle
    wheel = [(59, 251, 151, 396), (69, 151, 191, 262), (123, 349, 269, 428), (199, 151, 321, 262), (239, 251, 331, 396)]
    assert _interlocked(wheel) == [(59, 151, 331, 428)]
    # a row of tabs overlapping each other is no wheel
    tabs = [(100 + 90 * k, 100, 200 + 90 * k, 140) for k in range(5)]
    assert _interlocked(tabs) == []


def test_a_photo_filling_the_page_under_panels_of_words_is_the_pages_picture():
    from app.render.elements import page_elements
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    p.insert_image(pymupdf.Rect(0, 0, W, H), pixmap=_photo(3, 96))                  # the wind farm
    p.insert_image(pymupdf.Rect(374, 11, 648, 148), pixmap=_pix((255, 255, 255)))  # white panels on it
    p.insert_image(pymupdf.Rect(645, 21, 924, 298), pixmap=_pix((250, 250, 250)))
    p.insert_text((390, 60), "41.2% of the energy is from renewable sources", fontname="helv", fontsize=12)
    p.insert_text((660, 120), "Renewable Energy Mix", fontname="helv", fontsize=12)
    pics = [e.bbox for e in page_elements(p, {"figures": {}, "sections": []}, 1, []) if e.kind == "picture"]
    assert any(b[0] <= 1 and b[2] >= W - 1 for b in pics)
    # words running over the photo itself keep it the page's background
    q = doc.new_page(width=W, height=H)
    q.insert_image(pymupdf.Rect(0, 0, W, H), pixmap=_photo(4, 96))
    q.insert_image(pymupdf.Rect(700, 400, 900, 500), pixmap=_pix((255, 255, 255)))
    for k in range(6):
        q.insert_text((60, 80 + 40 * k), "a line of the page's own text set over its background photo", fontname="helv",
                      fontsize=12)
    pics = [e.bbox for e in page_elements(q, {"figures": {}, "sections": []}, 1, []) if e.kind == "picture"]
    assert not any(b[0] <= 1 and b[2] >= W - 1 for b in pics)


def test_a_heading_between_two_runs_of_logos_keeps_them_two_pictures():
    from types import SimpleNamespace

    from app.extraction.pdf import Word
    from app.extraction.schema_builder import _logo_pictures
    column = [(84, 485 + 40 * k, 152, 515 + 40 * k) for k in range(5)]            # a brand table's logo column
    strip = [(81 + 70 * k, 711, 141 + 70 * k, 740) for k in range(6)]             # "Other Key Brands:" strip
    heading = [Word("Other", (78, 697, 110, 709)), Word("Key", (112, 697, 130, 709)), Word("Brands:", (132, 697, 169, 709))]
    p = SimpleNamespace(method="text_layer", logo_regions=column + strip, width=595.0, height=842.0, words=heading)
    boxes = sorted(tuple(round(v) for v in e.bbox) for e in _logo_pictures(p, [], []))
    assert boxes == [(81, 711, 491, 740), (84, 485, 152, 675)]


def test_a_thin_plain_rule_drawn_as_an_image_is_no_logo():
    from app.extraction.schema_builder import _no_logos
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    rule, logo = (629, 186, 908, 199), (100, 100, 160, 130)
    p.insert_image(pymupdf.Rect(rule), pixmap=_pix((60, 90, 200)))
    p.insert_image(pymupdf.Rect(logo), pixmap=_photo(5))
    assert _no_logos(p, [rule, logo], [list(rule), list(logo)]) == {rule}


def test_a_shaded_banner_hugging_its_words_is_no_photo_behind_a_passage():
    from app.extraction.pdf import Word
    from app.extraction.schema_builder import _hugs_its_words
    words = [Word("Create", (60, 108, 120, 126)), Word("value", (125, 108, 700, 126)), Word("&", (300, 132, 320, 150)),
             Word("foster", (325, 132, 640, 150))]
    assert _hugs_its_words((14, 98, 947, 171), words)               # a two-line banner
    assert not _hugs_its_words((0, 0, 960, 540), words)              # a photo with room round its words
    assert not _hugs_its_words((14, 98, 947, 171), [])


def test_a_logo_drawn_in_vectors_beside_its_row_of_packs_is_kept():
    from app.render.elements import _drawn_charts
    # one mark in three inks, no chart round it: handed back for the caller to set beside its packs
    paths = [((51, 236, 90, 263), "#c0202a", 2), ((88, 240, 110, 262), "#f0c020", 1), ((108, 238, 129, 260), "#1040a0", 1)]
    logos: list = []
    assert _drawn_charts((33, 148, 557, 293), paths, [], [], 595.0, 842.0, logos) == []
    assert logos == [(51, 236, 129, 263)]


def test_a_row_of_seals_running_into_the_corner_is_content_link_by_link():
    from app.render.elements import corner_marks
    seals = [(633, 442, 696, 512), (702, 442, 764, 512), (770, 445, 833, 510)]     # the last two in the corner
    assert corner_marks(seals, W, H) == set()
    assert corner_marks([(885, 470, 940, 520)], W, H) == {(885, 470, 940, 520)}     # a mark alone stays one

"""Round 11 (dk) rules, each decided from the PDF's own structure:

- a blank bar dropped from a page goes as a picture, not only as an id among its texts;
- a box drawn as a plain or graded image to hold words is no photo behind a passage, even where it
  lies on the slide's full-page template photo;
- an image its clip hides entirely is not on the page;
- the page's top row of title-sized type holds its title when a panel's name lower down is set only
  a little larger;
- a pie drawn with shapes (slices meeting at one middle) is one chart with its labels;
- a card's two-piece icon makes no chart of three marks;
- a list is read whole, a picture beside it after its last point;
- a pie's slices make one chart; framed columns are read whole; bullet points set in columns are
  read down each column."""
from __future__ import annotations

import io

import pymupdf
from PIL import Image

from app.extraction import layout, page_titles
from app.extraction.layout import ChartEl, TextEl
from app.extraction.pdf import Word


# ---------------------------------------------------------------------------------------------
# a blank bar's picture section goes, its words stay as text

def test_dropping_a_bar_drops_its_picture_and_keeps_its_caption_as_text():
    from app.render.site import drop_pictures
    secs = [{"type": "picture", "picture": "p2", "caption": ["t3"]},
            {"type": "picture", "picture": "p1", "caption": []},
            {"type": "paragraph", "ids": ["t4"]}]
    out = drop_pictures(secs, ["p2"])
    assert out == [{"type": "paragraph", "ids": ["t3"]}, {"type": "picture", "picture": "p1", "caption": []},
                   {"type": "paragraph", "ids": ["t4"]}]
    assert drop_pictures(secs, []) == secs


# ---------------------------------------------------------------------------------------------
# pictures drawn as images

def _png(w: int, h: int, noisy: bool) -> bytes:
    import random
    rnd = random.Random(7)
    img = Image.new("RGB", (w, h), (200, 220, 245))
    if noisy:
        px = img.load()
        for x in range(w):
            for y in range(h):
                px[x, y] = (rnd.randrange(256), rnd.randrange(256), rnd.randrange(256))
    else:
        px = img.load()
        for y in range(h):                                   # a soft vertical shading
            for x in range(w):
                px[x, y] = (200 - y // 4, 220 - y // 4, 245)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_a_graded_box_drawn_as_an_image_on_the_template_photo_is_no_backdrop():
    from app.extraction.schema_builder import _plain_image_at
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_image(pymupdf.Rect(0, 0, 960, 540), stream=_png(96, 54, noisy=True), keep_proportion=False)      # the slide's template photo
    page.insert_image(pymupdf.Rect(134, 424, 843, 511), stream=_png(120, 40, noisy=False), keep_proportion=False)  # the box under the closing lines
    page.insert_image(pymupdf.Rect(100, 100, 300, 250), stream=_png(60, 45, noisy=True), keep_proportion=False)    # a real photo
    assert _plain_image_at((134, 424, 843, 511), page)
    assert not _plain_image_at((100, 100, 300, 250), page)           # a photo stays a photo
    assert not _plain_image_at((400, 100, 600, 250), page)           # no image placed there: as before


def _clipped_image_page() -> pymupdf.Page:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_image(pymupdf.Rect(304, 372, 377, 410), stream=_png(40, 20, noisy=True), keep_proportion=False)
    page.insert_image(pymupdf.Rect(243, 370, 322, 408), stream=_png(40, 20, noisy=True), keep_proportion=False)
    names = [im[7] for im in page.get_images(full=True)]
    # redraw the page: the first image as placed, the second clipped by a box that misses it
    cs = (f"q 73 0 0 38 304 {540 - 410} cm /{names[0]} Do Q\n"
          f"q 610 {540 - 520} 600 100 re W n 79 0 0 38 243 {540 - 408} cm /{names[1]} Do Q\n").encode()
    xref = page.get_contents()[0]
    doc.update_stream(xref, cs)
    for x in page.get_contents()[1:]:
        doc.update_stream(x, b"")
    return page


def test_an_image_its_clip_hides_entirely_is_not_on_the_page():
    from app.render.elements import visible_boxes
    page = _clipped_image_page()
    infos = page.get_image_info(hashes=True)
    assert len(infos) == 2
    shown = visible_boxes(page, infos)
    assert shown[1] is None
    assert shown[0] is not None and abs(shown[0][0] - 304) < 1


# ---------------------------------------------------------------------------------------------
# the page's title: its top row, unless a line is set clearly larger

def _phrase(text: str, x: float, top: float, size: float) -> list[Word]:
    out = []
    for t in text.split():
        w = 0.5 * size * len(t)
        out.append(Word(t, (x, top, x + w, top + size), 1.0, size, True))
        x += w + 0.3 * size
    return out


def _el(text: str, x: float, top: float, size: float, kind: str = "heading") -> TextEl:
    return TextEl(kind, [_phrase(text, x, top, size)], size)


def test_the_title_bar_names_the_page_over_column_heads_set_a_little_larger():
    title = _el("ESG KEY FOCUS AREAS", 355, 39, 23)
    heads = [_el("Environment", 94, 121, 24), _el("Social", 450, 121, 24), _el("Governance", 732, 125, 24)]
    body = [_el("Climate Resilience and more words here", 57, 186, 15.6, "paragraph")]
    assert page_titles.title_element([title] + heads + body, 15.0, 540) is title
    # a line set clearly larger (the title step) still names the page
    big = _el("A Much Larger Banner Line", 100, 150, 30)
    assert page_titles.title_element([title, big] + body, 15.0, 540) is big


# ---------------------------------------------------------------------------------------------
# a pie drawn with shapes

def _pie_page(fills) -> pymupdf.Page:
    """Three slices as a slide draws them: a side from the middle, the arc (curves of 90° at most),
    the other side back to the middle."""
    import math
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    mid, r = pymupdf.Point(716, 261), 105.0

    def at(a: float) -> pymupdf.Point:
        return mid + (r * math.cos(a), r * math.sin(a))
    a0 = 0.0
    for share, fill in zip((0.73, 0.22, 0.05), fills):
        a1 = a0 + 2 * math.pi * share
        sh = page.new_shape()
        sh.draw_line(mid, at(a0))
        a = a0
        while a < a1 - 1e-9:
            b = min(a + math.pi / 2, a1)
            k = 4 / 3 * math.tan((b - a) / 4) * r
            sh.draw_bezier(at(a), at(a) + (-k * math.sin(a), k * math.cos(a)),
                           at(b) - (-k * math.sin(b), k * math.cos(b)), at(b))
            a = b
        sh.draw_line(at(a1), mid)
        sh.finish(fill=fill, color=None, closePath=False)
        sh.commit()
        a0 = a1
    return page


def test_slices_meeting_at_one_middle_are_one_pie():
    from app.render.elements import _pie_charts, _pies
    page = _pie_page([(1, 0.85, 0.4), (0.56, 0.67, 0.86), (0.66, 0.82, 0.56)])
    pies = _pies(page)
    assert len(pies) == 1
    x0, y0, x1, y1 = pies[0]
    assert abs((x0 + x1) / 2 - 716) < 12 and abs((y0 + y1) / 2 - 261) < 12 and 190 < x1 - x0 < 215
    # with the label set half outside its thin slice, inside the extractor's chart region
    label = {"bbox": (795, 336, 852, 363), "lines": []}
    got = _pie_charts((500, 100, 900, 450), pies, [label])
    assert len(got) == 1 and got[0][2] >= 852
    assert _pie_charts((0, 0, 400, 300), pies, [label]) == []         # not in that region
    # one colour throughout: shapes, not a pie's slices
    assert _pies(_pie_page([(0.5, 0.5, 0.5)] * 3)) == []


# ---------------------------------------------------------------------------------------------
# a card's icon is no chart mark

def test_a_card_with_a_two_piece_icon_is_no_chart_but_bars_are():
    from app.extraction.pdf import _chart_regions
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.draw_rect(pymupdf.Rect(65, 126, 300, 443), color=None, fill=(0.85, 0.89, 0.95))     # the card
    page.draw_rect(pymupdf.Rect(171, 167, 195, 190), color=None, fill=(0, 0, 0))             # its icon...
    page.draw_rect(pymupdf.Rect(173, 191, 192, 195), color=None, fill=(0, 0, 0))             # ...in two pieces
    page.insert_text((76, 260), "Continue to premiumise the", fontsize=14)
    page.insert_text((76, 280), "portfolio and scale up", fontsize=14)
    assert _chart_regions(page) == []
    for k in range(3):                                                                         # a bar chart
        page.draw_rect(pymupdf.Rect(500 + 40 * k, 400 - 60 * k, 525 + 40 * k, 450), color=None, fill=(0.2, 0.4, 0.8))
    assert len(_chart_regions(page)) == 1


def test_bars_on_a_light_panel_with_their_labels_stay_a_chart():
    # a bar chart drawn on a light panel that holds its labels (the panel a "card" by its lines of
    # words): its bars are three marks or more, never the panel's icon
    from app.extraction.pdf import _chart_regions
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.draw_rect(pymupdf.Rect(92, 119, 555, 276), color=None, fill=(0.85, 0.92, 0.97))     # the panel
    page.insert_text((105, 140), "Gross Sales Value", fontsize=9)
    page.insert_text((105, 260), "FY14", fontsize=9)
    for k in range(4):                                                                         # its bars
        page.draw_rect(pymupdf.Rect(105 + 110 * k, 160 + 5 * k, 135 + 110 * k, 241), color=None, fill=(0.1, 0.5, 0.6))
    assert len(_chart_regions(page)) == 1


# ---------------------------------------------------------------------------------------------
# a list is read whole

def _item(text: str, x: float, top: float, x1: float, level: int = 0) -> TextEl:
    words = _phrase(text, x, top, 16)
    words[-1] = Word(words[-1].text, (words[-1].bbox[0], top, x1, top + 16), 1.0, 16, True)
    return TextEl("paragraph", [words], 16, list_level=level)


def test_photos_beside_a_list_are_read_after_its_last_point():
    items = [_item("Embed sustainability", 78, 164, 467), _item("Low Carbon footprint", 114, 200, 570, 1),
             _item("Deepen engagement in catchments", 78, 247, 731), _item("Build capability", 78, 475, 733)]
    photos = ChartEl((721, 172, 927, 505), extracted=False, labels=[], axis=[], from_image=True)
    order = [items[0], photos] + items[1:]
    assert layout._lists_whole(order) == items + [photos]
    # an icon level with one point only stays where it is
    icon = ChartEl((40, 247, 70, 270), extracted=False, labels=[], axis=[], from_image=True)
    order = items[:2] + [icon] + items[2:]
    assert layout._lists_whole(order) == order
    # a picture across the list's text (a chart under a point) is no picture beside it
    across = ChartEl((100, 210, 600, 460), extracted=False, labels=[], axis=[], from_image=True)
    order = items[:2] + [across] + items[2:]
    assert layout._lists_whole(order) == order


# ---------------------------------------------------------------------------------------------
# a title bar drawn as a picture over a text line set only a little larger

def test_a_title_bar_picture_above_names_the_page_over_a_slightly_larger_column_head():
    on_bar = _phrase("ESG KEY FOCUS AREAS", 355, 39, 23)
    bar = ChartEl((0, 20, 960, 99), extracted=False, labels=[], axis=on_bar)
    head = _el("Environment", 94, 121, 24)
    body = [_el("Climate Resilience and more words here", 57, 186, 15.6, "paragraph")]
    got = page_titles.picture_title_above([bar, head] + body, 15.0, 540, head)
    assert got is not None and " ".join(w.text for w in got) == "ESG KEY FOCUS AREAS"
    # a text title set clearly larger than the bar's line keeps the page
    big = _el("A Much Larger Banner Line", 100, 121, 30)
    assert page_titles.picture_title_above([bar, big] + body, 15.0, 540, big) is None


# ---------------------------------------------------------------------------------------------
# a framed column is read whole

def _e(eid: str, box: tuple, frame: tuple | None, whole: bool = True) -> "object":
    from app.render.elements import Element
    meta = {"panel_frame": frame, "frame_whole": True} if frame and whole else {"panel_frame": frame} if frame else {}
    return Element(eid, "text", box, text=eid, meta=meta)


def test_a_cut_across_the_page_never_runs_through_a_framed_column():
    from app.render.web_layout import _panels_whole
    left = (9, 85, 453, 502)
    top_r, bottom_r = (471, 85, 948, 308), (471, 365, 948, 502)
    a, b = _e("a", (19, 90, 435, 264), left), _e("b", (19, 349, 445, 489), left)
    c, d = _e("c", (480, 90, 940, 300), top_r), _e("d", (480, 370, 940, 490), bottom_r)
    merged = _panels_whole([[a, c], [b, d]])
    assert len(merged) == 1                                   # the row cut at y≈320 would cross the left frame
    # a frame whose box reaches over what it doesn't hold on the page (a chevron's box) keeps nothing together
    a2, b2 = _e("a", (19, 90, 435, 264), left, whole=False), _e("b", (19, 349, 445, 489), left, whole=False)
    assert len(_panels_whole([[a2, c], [b2, d]])) == 2


# ---------------------------------------------------------------------------------------------
# bullet points set in columns are read down each column

def test_bullet_points_in_columns_read_down_each_column_and_a_grid_of_figures_across():
    from app.render.elements import Element, reading_order

    def t(eid, text, box):
        return Element(eid, "text", box, text=text, size=14.0, bold=True)
    pts = [t("a", "▪ Gold Flake", (454, 148, 529, 164)), t("b", "▪ Bristol", (608, 148, 661, 164)),
           t("c", "▪ Scissors", (763, 148, 823, 164)), t("d", "▪ Classic", (454, 166, 507, 182)),
           t("e", "▪ Players & Wave", (608, 166, 713, 182)), t("f", "▪ Flake Special", (763, 166, 852, 182))]
    assert [e.id for e in reading_order(pts)] == ["a", "d", "b", "e", "c", "f"]
    # the same grid of figures (no marks) is a table's rows: read across, as before
    cells = [t(e.id, e.text[2:], e.bbox) for e in pts]
    assert [e.id for e in reading_order(cells)] == ["a", "b", "c", "d", "e", "f"]


# ---------------------------------------------------------------------------------------------
# a box's one-line items set a line apart are separate paragraphs

def test_one_line_items_in_a_box_two_lines_apart_are_two_paragraphs():
    from app.render.elements import Element, _wraps
    box = {"set_in": (470, 135, 760, 260)}
    a = Element("a", "text", (487, 151, 775, 169), text="Well-established player in the Industry", size=18.0, meta=dict(box))
    b = Element("b", "text", (487, 194, 742, 212), text="Installed Capacity: 4.8 lakh MT p.a.", size=18.0, meta=dict(box))
    assert not _wraps(a, b)
    # the next line of a wrapped phrase (set 1.2 sizes down, top to top) still runs on
    c = Element("c", "text", (487, 172.6, 700, 190.6), text="with a strong base", size=18.0, meta=dict(box))
    assert _wraps(a, c)


# ---------------------------------------------------------------------------------------------
# a key set right under a picture in the page's corner band is that picture's, no corner mark

def test_a_key_right_under_a_map_is_no_corner_mark():
    from app.render.elements import corner_mark
    W, H = 960, 540
    key, the_map = (26, 492, 257, 520), (1, 121, 305, 466)
    assert corner_mark(key, W, H, [key])                         # alone in the corner: the template's mark
    assert not corner_mark(key, W, H, [the_map, key])            # under the map, in its span: its key
    assert corner_mark(key, W, H, [(400, 121, 700, 466), key])   # a picture beside it, not over it: still a mark


# ---------------------------------------------------------------------------------------------
# an icon font's bullet glyphs (private-use codes) opening the points of lists are their marks

class _Traced:
    """A page as glyph_marks reads it: its text trace only."""
    rotation = 0

    def __init__(self, trace: list):
        self._trace = trace

    def get_texttrace(self) -> list:
        return self._trace


def _glyph(code: int, x: float, top: float, size: float = 20.0, font: str = "Wingdings") -> dict:
    return {"size": size, "font": font, "chars": [(code, 1, (x, top + size), (x, top, x + 0.6 * size, top + size))]}


def test_an_icon_glyph_alone_at_a_line_head_is_a_word_for_font_marks_to_judge():
    from app.extraction.pdf import glyph_marks
    words = _phrase("Focus on the chosen portfolio", 58, 98, 20) + _phrase("Mail us", 600, 400, 20)
    got = glyph_marks(_Traced([_glyph(0xF0A7, 31, 95), _glyph(0xF02A, 575, 397, font="Webdings")]), words)
    assert [(g.text, round(g.bbox[0]), g.font) for g in got] == [("", 31, "Wingdings"), ("", 575, "Webdings")]


def test_a_font_set_only_in_icon_glyphs_opening_lines_marks_points_and_a_lone_icon_goes():
    from app.extraction.pdf import LIST_BULLET, PageData, font_marks

    def mark(code: int, x: float, top: float, font: str) -> Word:
        return Word(chr(code), (x, top, x + 10, top + 20), 1.0, 20.0, False, font=font)
    one = PageData(1, 960.0, 540.0, "text_layer",
                   [mark(0xF0A7, 31, 98, "Wingdings")] + _phrase("Focus on the chosen portfolio", 58, 98, 20)
                   + [mark(0xF0A7, 31, 215, "Wingdings")] + _phrase("Blend diverse competencies", 58, 215, 20)
                   + [mark(0xF02A, 575, 400, "Webdings")] + _phrase("Mail us", 600, 400, 20), "")
    two = PageData(2, 960.0, 540.0, "text_layer",
                   [mark(0xF0D8, 31, 98, "Wingdings")] + _phrase("Leading FMCG marketer", 58, 98, 20), "")
    font_marks([one, two])
    # the symbol face's square and arrow bullets mark their points; the lone envelope is left out
    assert [w.text for w in one.words if w.bbox[0] < 40] == [LIST_BULLET, LIST_BULLET]
    assert [w.text for w in two.words if w.bbox[0] < 40] == [LIST_BULLET]
    assert not any(w.font == "Webdings" for w in one.words)

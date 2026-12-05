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



"""Photos in the slots of a grid are each shown as the page clips them (one never runs under the
next row's photo, so neither is cut), a photo the extractor read as a chart from its own caption is
a photo with that caption, and a caption may run to a fourth line within its picture's width."""
import random

import pymupdf

from app.render.elements import Element, _captions_under, _page_words_only, visible_boxes

W, H = 595.0, 842.0


def _photo(seed=1, w=48, h=32):
    rnd = random.Random(seed)
    p = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), 0)
    for y in range(h):
        for x in range(w):
            p.set_pixel(x, y, (rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)))
    return p


def _clip_image(page, place, clip, pix):
    """An image placed at `place` (points, top-down) and clipped to `clip`."""
    page.insert_image(pymupdf.Rect(place), pixmap=pix, keep_proportion=False)
    xref = page.get_contents()[-1]
    doc = page.parent
    data = doc.xref_stream(xref)
    x0, y0, x1, y1 = clip
    rect = f"{x0} {page.rect.height - y1} {x1 - x0} {y1 - y0} re W n\n".encode()
    at = data.rfind(b"q\n")                     # the image just placed: the last group drawn
    doc.update_stream(xref, data[:at] + b"q\n" + rect + data[at + 2:])


def test_a_photo_clipped_to_its_slot_does_not_run_under_the_photo_below():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    # the poster's placement runs 66pt below its slot, under the next row's photo; no word there
    _clip_image(p, (295, 324, 434, 559), (295, 324, 433, 493), _photo(2))
    _clip_image(p, (360, 505, 543, 608), (360, 505, 543, 603), _photo(3))
    boxes = visible_boxes(p, p.get_image_info())
    assert boxes[0][3] <= 494
    # pieces cut to their outlines and set edge to edge (a strip of packs) keep their placements
    doc = pymupdf.open()
    q = doc.new_page(width=W, height=H)
    for x, cut in ((328, (354, 328, 404, 362)), (373, (405, 306, 452, 382)), (401, (453, 303, 538, 383))):
        _clip_image(q, (x, 300, x + 210, 383), cut, _photo(x))
    assert [b[0] for b in visible_boxes(q, q.get_image_info())] == [328, 373, 401]


def test_a_chart_read_from_a_photo_whose_only_words_are_its_caption_is_the_photo():
    blocks = [{"bbox": (342, 286, 513, 314), "lines": [{"spans": [{"text": "Sunfeast Bounce of Joy – School Contact"}]}]}]
    placed = [((308, 136, 545, 294), (309, 163, 544, 283))]
    b = {"type": "chart", "extracted": True, "from_image": True, "points": [],
         "texts": [[{"t": "Sunfeast Bounce of Joy –"}]], "source": {"page": 1, "bbox": [307.9, 135.9, 544.8, 293.8]}}
    assert _page_words_only(b, placed, blocks)
    # words read from the picture's own pixels, values read, or an unclipped photo: a chart as before
    assert not _page_words_only({**b, "texts": [[{"t": "Gross Sales Value"}]]}, placed, blocks)
    assert not _page_words_only({**b, "points": [{"label": "FY24"}]}, placed, blocks)
    assert not _page_words_only(b, [((308, 136, 545, 294), (308, 136, 545, 294))], blocks)


def _t(i, box, text, lines=1, **meta):
    return Element(i, "text", box, text=text, html=text, size=7.0, lines=lines, safe=True, meta=meta)


def test_a_four_line_caption_within_its_photos_width_is_its_caption():
    photo = (360, 505, 543, 606)
    cap = _t("t1", (382, 607, 521, 642), "Savlon Swasth India Mission – 'The Doc's Pod' podcast to highlight the "
             "significance of preventive hygiene and disinfection in an evolving environment", lines=4)
    assert _captions_under([photo], [cap], [], set()) == {0: [cap]}
    # four lines running wider than the photo are a passage, not its caption
    wide = _t("t2", (330, 607, 580, 642), cap.text, lines=4)
    assert _captions_under([photo], [wide], [], set()) == {}
    # ...nor a figure set over its label (a KPI tile under the photo), nor a block under a strip
    tile = _t("t3", (382, 607, 521, 642), "61 Units with Zero On-site Lost Time Accident Performance", lines=4, sized=True)
    assert _captions_under([photo], [tile], [], set()) == {}
    assert _captions_under([(360, 590, 543, 606)], [cap], [], set()) == {}

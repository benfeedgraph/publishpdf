"""A chart stays one unit with its name, values, axis and caption (render/elements.page_elements):

  - a chart drawn inside a frame of its own takes the title set at the frame's top, even where
    the title starts left of the chart's picture;
  - a label bar drawn across a picture's foot is that picture's caption, so two pictures side by
    side, each over its own caption bar, stay two figures;
  - a chart takes the label bar set right under it as its caption;
  - a chart drawn over a picture (a trend arrow drawn on a chart's image, with the chart's name)
    is one figure with that picture, never two overlapping pictures that part the name from the
    values.
"""

from __future__ import annotations

import pymupdf

from app.render.elements import page_elements

W, H = 960.0, 540.0


def _pic(page, rect, rgb=(200, 210, 240)):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 16), 0)
    pix.set_rect(pix.irect, rgb)
    page.insert_image(pymupdf.Rect(*rect), pixmap=pix)


def _els(page, chart_boxes=()):
    return page_elements(page, {"figures": {}, "sections": []}, 1, [list(b) for b in chart_boxes])


def test_a_framed_charts_title_at_the_frames_top_left_is_its_title():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    for x, name in ((26, "Gross Sales Value"), (261, "PBT")):
        p.draw_rect(pymupdf.Rect(x, 101, x + 215, 308), color=(0.5, 0.5, 0.5), width=0.7)     # the panel's frame
        p.insert_text((x + 11, 125), name, fontname="hebo", fontsize=10)
        _pic(p, (x + 40, 129, x + 176, 302))                                                 # the chart, right of the title's start
    p.insert_text((40, 40), "Performance Track Record", fontname="hebo", fontsize=24)
    els = _els(p)
    titles = sorted(e.meta["title"].text for e in els if e.kind == "picture" and e.meta.get("title") is not None)
    assert titles == ["Gross Sales Value", "PBT"]
    assert not [e for e in els if e.kind == "text" and e.text in ("Gross Sales Value", "PBT")]


def test_pictures_side_by_side_each_over_its_own_caption_bar_stay_two_figures():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    # two pictures that touch, each with a caption bar drawn across its foot
    _pic(p, (0, 48, 321, 274))
    _pic(p, (299, 55, 676, 282), (220, 200, 180))
    for (x0, x1), cap in (((14, 297), "Median age among the lowest"), ((322, 646), "Increasing affluence")):
        p.draw_rect(pymupdf.Rect(x0, 264, x1, 292), color=None, fill=(0.86, 0.9, 0.95))
        p.insert_text((x0 + 30, 283), cap, fontname="hebo", fontsize=10)
    p.insert_text((40, 36), "Structural Drivers of Growth", fontname="hebo", fontsize=24)
    els = _els(p)
    pics = [e for e in els if e.kind == "picture"]
    assert len(pics) == 2
    assert sorted(c.text for e in pics for c in e.meta.get("caption") or []) == ["Increasing affluence", "Median age among the lowest"]


def _bars(page, x0, top=300, foot=480):
    for k, h in enumerate((40, 70, 100, 130)):
        x = x0 + 40 * k
        page.draw_rect(pymupdf.Rect(x, foot - h, x + 28, foot), color=None, fill=(0.75, 0.3, 0.3))
        page.insert_text((x + 4, foot - h - 4), str(20 + 10 * k) + "%", fontname="helv", fontsize=9)


def test_a_chart_takes_the_caption_bar_set_under_it():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    _bars(p, 150)
    p.draw_rect(pymupdf.Rect(122, 492, 422, 511), color=None, fill=(0.86, 0.9, 0.95))
    p.insert_text((190, 506), "Rapidly urbanising population", fontname="hebo", fontsize=10)
    p.insert_text((40, 40), "Structural Drivers of Growth", fontname="hebo", fontsize=24)
    els = _els(p, [(130, 250, 420, 490)])
    (chart,) = [e for e in els if e.kind == "picture"]
    assert [c.text for c in chart.meta.get("caption") or []] == ["Rapidly urbanising population"]


def test_a_chart_drawn_over_its_picture_is_one_figure_with_its_name():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    _pic(p, (18, 129, 267, 268))                                       # the chart's image
    p.insert_text((28, 138), "Snacks", fontname="hebo", fontsize=11)   # its name, at its top-left
    for k in range(4):                                                 # the trend arrow's pieces drawn on it
        p.draw_rect(pymupdf.Rect(40 + 45 * k, 210 - 20 * k, 70 + 45 * k, 222 - 20 * k), color=None, fill=(0.2, 0.2, 0.6))
    for k, v in enumerate(("32000", "56000", "100000", "143000")):
        p.insert_text((43 + 55 * k, 240 - 30 * k), v, fontname="helv", fontsize=8)
    els = _els(p, [(0, 0, W, H)])
    pics = [e for e in els if e.kind == "picture"]
    assert len(pics) == 1
    words = " ".join(lb.text for lb in pics[0].meta.get("labels") or [])
    assert "Snacks" in words and "143000" in words


def test_a_charts_own_words_are_listed_under_it_when_no_cut_out_carries_them():
    # words of a chart the extractor read (in_chart) ride on its cut-out; with none to lay them
    # on, they are listed under the picture, each value with its proven category
    from app.render import ai_layout
    from app.render.elements import Element

    def lab(i, box, text):
        e = Element(i, "text", box, text=text, html=text, size=10.0, safe=True, lines=1)
        e.meta["in_chart"] = True
        return e
    labels = [lab("l1", (40, 60, 60, 70), "120"), lab("l2", (100, 50, 120, 60), "135"),
              lab("l3", (38, 150, 62, 160), "FY22"), lab("l4", (98, 150, 122, 160), "FY23"), lab("l5", (30, 20, 120, 32), "Revenue")]
    pic = Element("p1", "picture", (20, 10, 200, 170), meta={"labels": labels})
    html = ai_layout.render([{"type": "picture", "picture": "p1", "caption": []}], [pic],
                            crop_url=lambda e: f"crop/{e.id}", W=W, H=H)
    assert "<dt>FY22</dt><dd>120</dd>" in html and "<dt>FY23</dt><dd>135</dd>" in html
    assert '<p class="ai-pic-words">Revenue</p>' in html and 'alt="' in html


def test_a_bar_across_a_pictures_foot_that_heads_text_is_no_caption():
    # "Paperboards and Packaging" on its bar over the photo's foot, its points right under it:
    # the bar heads the points, it is no caption, and no point is taken into one
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    p.insert_text((40, 36), "Spanning Agriculture and Services", fontname="hebo", fontsize=24)
    _pic(p, (330, 60, 560, 210))
    p.draw_rect(pymupdf.Rect(330, 200, 520, 220), color=None, fill=(0.1, 0.5, 0.6))
    p.insert_text((340, 214), "Paperboards and Packaging", fontname="hebo", fontsize=10)
    for k, line in enumerate(("• Market leader in value-added paperboards", "• Largest integrated paper plant")):
        p.insert_text((345, 236 + 14 * k), line, fontname="helv", fontsize=9)
    els = _els(p)
    (pic,) = [e for e in els if e.kind == "picture"]
    assert not pic.meta.get("caption")
    assert [e.text for e in els if e.kind == "text" and "Paperboards and Packaging" in e.text]

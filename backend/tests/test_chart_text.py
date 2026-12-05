"""Charts, maps and numbers drawn over pictures carry their words as web text.

  - highlight figures set on a photo ("Segment Revenue" over "3016 cr. 35.9%") are read as
    tiles — label, value, change — not as a chart whose numbers get guessed labels;
  - a chart's data labels (set smaller than its name, several to a row) stay a chart.
"""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import PageData, Word
from app.extraction.schema_builder import Builder

W, H = 960.0, 540.0
BODY = 16.0
META = {"company_name": "Acme Ltd", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore", "reporting_unit_canonical": "crore"}


def line(text, x, y, size=BODY) -> list[Word]:
    out, cx = [], x
    for t in text.split():
        w = Word(t, (cx, y, cx + 0.55 * size * len(t), y + size), 1.0, size, False)
        out.append(w)
        cx = w.bbox[2] + 0.3 * size
    return out


def chart_block(words, region):
    p = PageData(1, W, H, "text_layer", words, "test", image_regions=[region])
    (el,) = [e for e in layout.analyse_page(p, set(), BODY) if isinstance(e, layout.ChartEl)]
    b = Builder(META, [p])
    return b, b.chart_block(el, 1, "s1", "b1")


def test_highlight_figures_on_a_photo_are_tiles_label_value_change():
    ws = (line("Segment Revenue", 46, 116, 24) + line("3016 cr.", 52, 148, 32) + line("35.9%", 188, 157, 20)
          + line("Segment Results", 53, 220, 24) + line("282 cr.", 57, 254, 32) + line("47.6%", 176, 263, 20))
    b, blk = chart_block(ws, (16, 70, 265, 330))
    assert blk["points"] == [] and len(blk["stats"]) == 2
    text = lambda runs: "".join(b.figures[r["f"]]["raw"] if "f" in r else r["t"] for r in runs)  # noqa: E731
    assert [(t["label_text"], text(t["value"]), text(t["change"])) for t in blk["stats"]] == \
        [("Segment Revenue", "3016 cr.", "35.9%"), ("Segment Results", "282 cr.", "47.6%")]
    # each number is a figure named by its own label
    fig = next(b.figures[r["f"]] for r in blk["stats"][1]["value"] if "f" in r)
    assert fig["raw"] == "282" and fig["row_label"] == "Segment Results"


def test_a_charts_data_labels_under_its_name_stay_a_chart():
    ws = line("Revenue", 40, 100, 16) + line("120", 50, 130, 10) + line("135", 120, 130, 10) + line("150", 190, 130, 10)
    b, blk = chart_block(ws, (30, 110, 260, 300))
    # not tiles; no category names its values, so none is listed under a guessed name: they stay
    # the chart's words (test_chart_pairs_proven)
    assert "stats" not in blk and blk["points"] == []
    said = ["".join(b.figures[r["f"]]["raw"] if "f" in r else r["t"] for r in ln) for ln in blk["texts"]]
    assert "120 135 150" in " ".join(said)


def test_two_tiles_side_by_side_are_not_read_as_a_value_and_its_change():
    ws = line("Revenue", 40, 100, 16) + line("Margin", 300, 100, 16) + line("100 cr.", 40, 122, 24) + line("25%", 300, 122, 24)
    _b, blk = chart_block(ws, (30, 90, 420, 200))
    assert "stats" not in blk


# ------------------------------------------------------------------ design-led pages (web elements)

import pymupdf  # noqa: E402

from app.render import ai_layout  # noqa: E402
from app.render.elements import Element, _merge_rows, page_elements  # noqa: E402


def _pic(doc_page, rect):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 16), 0)
    pix.set_rect(pix.irect, (200, 210, 240))
    doc_page.insert_image(pymupdf.Rect(*rect), pixmap=pix)


def _render(els, secs):
    return ai_layout.render(secs, els, crop_url=lambda e: f"crop/{e.id}", W=W, H=H)


def test_a_map_and_a_chart_each_under_its_own_title_stay_two_figures():
    # side by side, nearly touching, the chart about half the map's height: a row of packs
    # would join; each has its own title line over it, so each is its own figure
    assert len(_merge_rows([(1, 120, 305, 466), (333, 105, 617, 275)], [True, True])) == 2
    assert len(_merge_rows([(1, 120, 305, 466), (333, 105, 617, 275)])) == 1


def test_titles_over_pictures_are_found_on_the_page():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    _pic(p, (1, 120, 305, 466))
    _pic(p, (333, 105, 617, 275))
    p.insert_text((15, 104), "State-wise rainfall", fontname="helv", fontsize=12)
    p.insert_text((340, 100), "Sharp rise in inflation", fontname="helv", fontsize=12)
    els = page_elements(p, {"figures": {}, "sections": []}, 1, [])
    pics = [e for e in els if e.kind == "picture"]
    assert len(pics) == 2
    html = _render(els, [{"type": "picture", "picture": e.id, "caption": []} for e in pics])
    # what each picture shows is its alt text: the title set over it
    assert 'alt="State-wise rainfall"' in html and 'alt="Sharp rise in inflation"' in html


def test_a_callout_box_drawn_as_a_picture_is_text():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    _pic(p, (674, 260, 918, 325))
    p.insert_text((703, 300), "Agri Output | Inflation", fontname="hebo", fontsize=20)
    els = page_elements(p, {"figures": {}, "sections": []}, 1, [])
    (pic,) = [e for e in els if e.kind == "picture"]
    assert not [e for e in els if e.kind == "text"]           # its words are the picture's own
    assert [lb.text for lb in pic.meta["labels"]] == ["Agri Output | Inflation"]
    html = _render(els, [{"type": "picture", "picture": pic.id, "caption": []}])
    # the PDF sets it in Helvetica-Bold, so it is bold on the web page too
    assert '<p class="ai-callout"><strong>Agri Output | Inflation</strong></p>' in html and "<img" not in html


def _label(id_, box, text, size=10.0):
    return Element(id_, "text", box, text=text, html=text, size=size, safe=True, lines=1)


def test_a_charts_words_are_listed_under_it_each_value_with_its_category():
    labels = [_label("l1", (40, 60, 60, 70), "11.4"), _label("l2", (100, 80, 120, 90), "7.7"),
              _label("l3", (35, 150, 70, 160), "Sep-25"), _label("l4", (95, 150, 130, 160), "Sep-26"),
              _label("l5", (30, 20, 140, 32), "CPI WPI")]
    pic = Element("p1", "picture", (20, 10, 200, 170), meta={"labels": labels})
    html = _render([pic], [{"type": "picture", "picture": "p1", "caption": []}])
    assert "<img" in html                                   # the chart stays a picture
    assert '<p class="ai-pic-words">CPI WPI</p>' in html
    assert "<dt>Sep-25</dt><dd>11.4</dd>" in html and "<dt>Sep-26</dt><dd>7.7</dd>" in html


def test_highlight_figures_on_a_photo_become_tiles_and_unverified_numbers_stay_in_the_picture():
    tiles = [_label("l1", (46, 116, 225, 140), "Segment Revenue", 24), _label("l2", (52, 145, 238, 181), "3016 cr.", 32),
             _label("l3", (53, 220, 217, 244), "Segment Results", 24), _label("l4", (57, 251, 226, 287), "282 cr.", 32)]
    pic = Element("p1", "picture", (16, 70, 265, 330), meta={"labels": tiles})
    html = _render([pic], [{"type": "picture", "picture": "p1", "caption": []}])
    assert html.count('class="ai-stat"') == 2 and "<img" not in html
    assert '<span class="ai-stat-l">Segment Revenue</span> 3016 cr.' in html
    unverified = _label("l5", (60, 300, 90, 310), "4.2")
    unverified.safe = False
    pic.meta["labels"] = tiles + [unverified]
    html = _render([pic], [{"type": "picture", "picture": "p1", "caption": []}])
    assert "4.2" not in html and "<img" in html


def test_tiles_in_the_markdown_edition_pass_the_number_check():
    from app import validation
    from app.render import site
    ws = (line("Segment Revenue", 46, 116, 24) + line("3016 cr.", 52, 148, 32) + line("35.9%", 188, 157, 20)
          + line("Segment Results", 53, 220, 24) + line("282 cr.", 57, 254, 32) + line("47.6%", 176, 263, 20))
    b, blk = chart_block(ws, (16, 70, 265, 330))
    schema = {"metadata": {"company": "Acme Ltd", "period_label": "Q2 FY2026", "report_type": "investor_presentation"},
              "figures": b.figures, "sections": [{"heading": [{"t": "Paper"}], "type": "other", "blocks": [blk]}]}
    md = site.render_markdown(schema, "/r/")
    assert "**Segment Revenue:** 3016 cr. · 35.9%" in md
    assert validation.check_markdown(schema, md) == []


def test_a_photo_with_its_caption_set_on_it_is_not_a_callout():
    caption = _label("l1", (12, 345, 130, 375), "New Growth Vectors", 14)
    caption.lines = 2
    pic = Element("p1", "picture", (0, 340, 310, 450), meta={"labels": [caption]})
    html = _render([pic], [{"type": "picture", "picture": "p1", "caption": []}])
    assert "<img" in html and "ai-callout" not in html and "New Growth Vectors" in html


# ------------------------------------------------------------------ round 2: every picture and every word

from app.extraction import pdf as pdf_mod  # noqa: E402
from app.extraction.schema_builder import _logo_pictures, _running_logos  # noqa: E402
from app.render.elements import _drawn_charts  # noqa: E402


def test_a_collage_of_pictures_covering_the_slide_keeps_its_pictures():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    for k, (x0, y0) in enumerate(((15, 120), (400, 120), (585, 120), (767, 120), (15, 317), (400, 345), (768, 344))):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 16), 0)
        pix.set_rect(pix.irect, (30 * k, 210, 240))                     # each creative its own image
        p.insert_image(pymupdf.Rect(x0, y0, x0 + 176, y0 + 190), pixmap=pix)
    p.insert_text((20, 60), "Clutter-breaking Communication campaigns across the portfolio this quarter", fontname="helv", fontsize=14)
    _w, method, _reason, regions, _h = pdf_mod._classify(p)
    assert method == "text_layer" and len(regions) == 7


def test_every_word_a_chart_takes_is_kept_and_its_numbers_are_figures():
    # a coloured panel read as a chart: its KPI line "+78%" is not a data label (it has a sign)
    ws = line("Gross Revenue: +78%", 69, 389, 18) + line("-21%", 183, 420, 18) + line("-27%", 162, 450, 18)
    p = PageData(1, W, H, "text_layer", ws, "test", chart_regions=[(0, 380, 300, 480)])
    (el,) = [e for e in layout.analyse_page(p, set(), BODY) if isinstance(e, layout.ChartEl)]
    b = Builder(META, [p])
    blk = b.chart_block(el, 1, "s1", "b1")
    kept = [b.figures[r["f"]]["raw"] for ln in blk.get("texts", []) for r in ln if "f" in r]
    shown = [b.figures[r["f"]]["raw"] for pt in blk["points"] for r in pt["value"] if "f" in r]
    assert "+78%" in kept and sorted(shown + kept) == sorted(["+78%", "-21%", "-27%"])


def test_a_two_line_axis_label_is_a_figure_per_line():
    ws = line("221", 50, 100, 12) + line("Q2", 52, 130, 12) + line("FY20", 48, 144, 12) \
        + line("403", 120, 100, 12) + line("Q2", 122, 130, 12) + line("FY22", 118, 144, 12)
    p = PageData(1, W, H, "text_layer", ws, "test", chart_regions=[(30, 80, 200, 170)])
    (el,) = [e for e in layout.analyse_page(p, set(), BODY) if isinstance(e, layout.ChartEl)]
    b = Builder(META, [p])
    blk = b.chart_block(el, 1, "s1", "b1")
    figs = [b.figures[r["f"]] for pt in blk["points"] for r in pt["label"] if "f" in r]
    assert figs and all("parts" not in f["source"] for f in figs)


def test_a_row_of_small_logos_is_one_picture_and_the_template_logo_is_not():
    template = (885.0, -13.0, 962.0, 74.0)
    row = [(315, 407, 412, 480), (423, 411, 521, 483), (529, 413, 610, 474)]
    pages = [PageData(n, W, H, "text_layer", [], "t", logo_regions=[template] + (row if n == 1 else [])) for n in (1, 2, 3)]
    running = _running_logos(pages)
    (pic,) = _logo_pictures(pages[0], [], running.get(1, []))
    assert pic.bbox == (315, 407, 610, 483)


def test_photos_each_over_their_own_caption_are_figures_in_their_rows_not_a_logo_strip():
    from app.extraction.schema_builder import _LogoEl
    # two rows of product photos, a photo's width apart, each with its name right under it;
    # the first item is two photos over one name
    photos = [(40, 120, 100, 200), (105, 120, 160, 200), (220, 120, 300, 200), (360, 120, 440, 200),
              (40, 300, 120, 380), (220, 300, 300, 380)]
    ws = (line("Choco Fills", 60, 210, 10) + line("Juice Pack", 230, 210, 10) + line("Noodles", 370, 210, 10)
          + line("Ruby Bar", 50, 390, 10) + line("Soap Duo", 230, 390, 10))
    p = PageData(1, W, H, "text_layer", ws, "t", logo_regions=photos)
    pics = _logo_pictures(p, [], [])
    assert not any(isinstance(e, _LogoEl) for e in pics)
    assert sorted(e.bbox for e in pics) == sorted([(40, 120, 160, 200), (220, 120, 300, 200), (360, 120, 440, 200),
                                                   (40, 300, 120, 380), (220, 300, 300, 380)])


def test_a_row_of_logos_without_captions_stays_one_logo_strip():
    from app.extraction.schema_builder import _LogoEl
    row = [(315, 407, 412, 480), (423, 411, 521, 483), (529, 413, 610, 474)]
    p = PageData(1, W, H, "text_layer", line("Our brands", 300, 100, 20), "t", logo_regions=row)
    (pic,) = _logo_pictures(p, [], [])
    assert isinstance(pic, _LogoEl) and pic.bbox == (315, 407, 610, 483)


def _shapes_page():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    for k, hgt in enumerate((40, 60, 90)):                       # three bars, a bar's width apart
        x = 300 + 70 * k
        p.draw_rect(pymupdf.Rect(x, 400 - hgt, x + 40, 400), color=None, fill=(0.7, 0.78, 0.9))
        p.insert_text((x + 8, 395 - hgt), str(100 + 50 * k), fontname="helv", fontsize=10)
        p.insert_text((x + 6, 415), f"FY{22 + k}", fontname="helv", fontsize=10)
    p.draw_rect(pymupdf.Rect(620, 300, 790, 400), color=None, fill=(0.96, 0.97, 0.99))    # a card of words
    p.draw_rect(pymupdf.Rect(650, 310, 690, 345), color=None, fill=(0.0, 0.13, 0.38))     # with an icon
    p.draw_rect(pymupdf.Rect(655, 315, 670, 330), color=None, fill=(0.85, 0.89, 0.95))
    p.draw_rect(pymupdf.Rect(672, 332, 686, 342), color=None, fill=(0.0, 0.13, 0.38))
    p.insert_text((630, 370), "South & West", fontname="helv", fontsize=14)
    return p


def test_a_chart_drawn_with_shapes_is_its_bars_with_the_words_round_them_not_its_region():
    from app.render.elements import _filled_paths, _split_columns
    p = _shapes_page()
    raw = p.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP)
    tb = _split_columns([b for b in raw["blocks"] if b.get("type") == 0])
    (box,) = _drawn_charts((0, 250, 960, 540), _filled_paths(p), [], tb, W, H)
    assert box[0] <= 300 and box[2] >= 480 and box[3] >= 415           # bars, values and axis
    assert box[2] < 620                                                 # not the card with its icon


def test_a_charts_own_title_stays_over_it_and_two_charts_never_share_a_card():
    title = _label("p1t", (40, 84, 170, 97), "Heightened Uncertainty", 11)
    a = Element("p1", "picture", (32, 101, 316, 271), meta={"title": title})
    b = Element("p2", "picture", (33, 324, 317, 494), meta={"title": _label("p2t", (39, 303, 239, 318), "US Yield", 11)})
    html = _render([a, b], [{"type": "cards", "cards": [{"title": [], "body": [], "picture": None,
                                                         "flow": [{"type": "picture", "picture": "p1", "caption": []},
                                                                  {"type": "picture", "picture": "p2", "caption": []}]}]}])
    assert html.index('class="ai-chart-t"') < html.index("<img") and 'alt="Heightened Uncertainty"' in html
    assert html.count('class="ai-card"') == 2


# ------------------------------------------------------------------ round 3: furniture, captions, words on pictures

from app.render.elements import _furniture, _titles_over, corner_mark  # noqa: E402


def test_a_logo_in_a_corner_of_the_margin_band_is_the_templates_mark():
    assert corner_mark((30, 40, 90, 100), 595, 842)              # top-left, even on a one-page document
    assert corner_mark((505, 60, 560, 115), 595, 842)            # top-right
    assert not corner_mark((26, 82, 122, 130), W, H)             # a brand logo in the slide's content
    assert not corner_mark((250, 30, 350, 90), 595, 842)         # centred: a cover's own logo


def test_a_slide_frame_or_a_logo_panel_repeated_at_one_place_is_page_furniture():
    doc = pymupdf.open()
    frame = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 64), 0)
    frame.set_rect(frame.irect, (120, 70, 20))
    photo = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 16), 0)
    photo.set_rect(photo.irect, (10, 200, 30))
    panel = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 16), 0)
    panel.set_rect(panel.irect, (0, 21, 62))
    for k in range(3):
        p = doc.new_page(width=W, height=H)
        p.insert_image(pymupdf.Rect(0, 0, 20, H), pixmap=frame)                       # the left frame strip
        p.insert_image(pymupdf.Rect(300 + 40 * k, 200, 500 + 40 * k, 350), pixmap=photo)  # a photo, placed anew
        p.insert_image(pymupdf.Rect(80, 39, 226, 205), pixmap=panel)                  # a divider's logo panel
    digests, _drawn_f = _furniture(doc)
    frame_d, photo_d, panel_d = [i["digest"].hex() for i in doc[0].get_image_info(hashes=True)]
    assert frame_d in digests and panel_d in digests and photo_d not in digests


def test_a_caption_between_two_photos_is_the_upper_ones_not_the_lower_ones_title():
    cap = _label("t1", (559, 292, 776, 322), "30 Platinum rated Green Buildings", 11)
    cap.lines = 2
    upper, lower = (476, 115, 857, 274), (490, 339, 844, 467)
    assert _titles_over([upper, lower], [cap]) == {}


def test_a_picture_with_its_words_is_drawn_without_them_and_the_words_laid_over_it():
    caps = [_label("l1", (220, 188, 322, 202), "Sunfeast Farmlite"), _label("l2", (470, 190, 515, 204), "Sunrise")]
    pic = Element("p1", "picture", (178, 78, 600, 221), meta={"labels": caps})
    html = ai_layout.render([{"type": "picture", "picture": "p1", "caption": []}], [pic], crop_url=lambda e: f"crop/{e.id}",
                            W=W, H=H, overlay=lambda e: ("clean/p1", '<span class="w">Sunfeast Farmlite</span>', e.bbox))
    assert 'src="clean/p1"' in html and 'class="rf-vis-t"><span class="w">Sunfeast Farmlite</span>' in html
    assert "ai-pic-words" not in html and "crop/p1" not in html


def _photo_pix(seed=7):
    import random
    rnd = random.Random(seed)
    data = bytes(rnd.randrange(256) for _ in range(64 * 64 * 3))
    return pymupdf.Pixmap(pymupdf.csRGB, 64, 64, data, False)


def test_a_photo_with_a_passage_on_it_stays_a_picture_and_the_passage_stays_text():
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    p.insert_image(pymupdf.Rect(36, 83, 283, 777), pixmap=_photo_pix())                # a photo
    box = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 16), 0)
    box.set_rect(box.irect, (230, 240, 250))
    p.insert_image(pymupdf.Rect(300, 83, 560, 300), pixmap=box)                       # a plain text box
    text = ("Our farm programmes reach thousands of villages across the country and help growers "
            "raise their yields while protecting the soil and water they depend on")
    for k, x in enumerate((50, 310)):
        p.insert_textbox(pymupdf.Rect(x, 100, x + 220, 260), text, fontname="helv", fontsize=10)
    els = page_elements(p, {"figures": {}, "sections": []}, 1, [])
    pics = [e for e in els if e.kind == "picture"]
    assert len(pics) == 1 and pics[0].meta.get("backdrop") and not pics[0].meta.get("labels")
    assert sum(1 for e in els if e.kind == "text" and "farm programmes" in e.text) == 2


def test_a_callout_box_is_drawn_as_printed_with_its_words_laid_over_it_when_it_can_be_cut():
    lb = _label("l1", (703, 282, 889, 302), "Agri Output | Inflation", 20)
    pic = Element("p1", "picture", (674, 260, 918, 325), meta={"labels": [lb]})
    html = ai_layout.render([{"type": "picture", "picture": "p1", "caption": []}], [pic], crop_url=lambda e: f"crop/{e.id}",
                            W=W, H=H, overlay=lambda e: ("clean/p1", '<span class="w">Agri Output | Inflation</span>', e.bbox))
    assert 'src="clean/p1"' in html and ">Agri Output | Inflation</span>" in html and 'class="ai-callout"' not in html


def test_highlight_lines_stay_one_each_and_are_shown_as_tiles():
    from app.render.elements import kpi_line
    assert kpi_line("Gross Revenue: +78%") and kpi_line("Results: -27%") and not kpi_line("Robust growth of 19% YoY")
    a = _label("t1", (69, 389, 229, 407), "Gross Revenue: +78%", 14)
    b = _label("t2", (78, 420, 220, 437), "Net Revenue: -21%", 14)
    html = _render([a, b], [{"type": "paragraph", "ids": ["t1", "t2"]}])
    assert html.count('class="ai-stat"') == 2


def test_a_maps_legend_set_under_it_is_part_of_it_and_a_row_reads_left_to_right():
    from app.render.elements import _keys_under, _reading_order
    assert _keys_under([(1, 121, 305, 466), (26, 492, 257, 520)], set()) == [(1, 121, 305, 520)]
    map_ = Element("p1", "picture", (1, 121, 305, 466), meta={"title": _label("a", (15, 93, 255, 106), "State-wise rainfall")})
    wpi = Element("p2", "picture", (333, 105, 617, 275), meta={"title": _label("b", (340, 87, 603, 100), "Sharp rise in WPI")})
    assert [e.id for e in _reading_order([wpi, map_])] == ["p1", "p2"]


def test_a_line_of_periods_under_a_chart_picture_is_its_axis():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    _pic(p, (18, 333, 242, 482))
    p.insert_text((40, 505), "Q2 FY22    Q2 FY25    Q2 FY27", fontname="helv", fontsize=11)
    els = page_elements(p, {"figures": {}, "sections": []}, 1, [])
    (pic,) = [e for e in els if e.kind == "picture"]
    assert not [e for e in els if e.kind == "text"] and "FY22" in " ".join(lb.text for lb in pic.meta["labels"])


def test_a_diagram_on_a_photo_whose_words_sit_in_boxes_drawn_for_them_keeps_its_words_on_it():
    """Boxes round a hub, set over a photo collage: the words are the diagram's own (its
    labels, laid over its text-free artwork in place), not a passage on a backdrop."""
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    p.insert_image(pymupdf.Rect(80, 60, 870, 520), pixmap=_photo_pix())                # the photo collage
    box = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 16), 0)
    box.set_rect(box.irect, (210, 230, 250))
    nodes = [((400, 260, 560, 350), "Centre of the whole programme", 20),
             ((420, 70, 560, 160), "Brand building capability for every category", 13),
             ((620, 290, 760, 380), "Sourcing expertise from the farms we work with", 13),
             ((420, 420, 560, 510), "Packaging knowhow built over many long years", 13),
             ((220, 290, 360, 380), "Consumer engagement of a high quality everywhere", 13)]
    for (x0, y0, x1, y1), text, size in nodes:
        p.insert_image(pymupdf.Rect(x0, y0, x1, y1), pixmap=box)
        p.insert_textbox(pymupdf.Rect(x0 + 8, y0 + 8, x1 - 8, y1 - 8), text, fontname="helv", fontsize=size)
    els = page_elements(p, {"figures": {}, "sections": []}, 1, [])
    pics = [e for e in els if e.kind == "picture"]
    assert len(pics) == 1 and not pics[0].meta.get("backdrop")
    assert not [e for e in els if e.kind == "text"]
    # (a box too small for its words gets none: the words checked are those the page holds)
    words = " ".join(lb.text for lb in pics[0].meta["labels"])
    assert len(words.split()) >= 10 and sorted(words.split()) == sorted(p.get_text().split())


def test_a_hub_diagrams_words_are_its_heading_and_a_list_each_word_once():
    from types import SimpleNamespace as NS

    from app.render.site import hub_html
    hub = _label("l1", (440, 290, 520, 325), "Foods", 26)
    rest = [_label("l2", (440, 88, 510, 139), "Brand", 13), _label("l3", (250, 316, 340, 367), "Consumer", 13),
            _label("l4", (615, 315, 710, 349), "Sourcing", 13), _label("l5", (360, 450, 430, 486), "Cuisine", 13)]
    labels = [rest[0], rest[1], hub, rest[2], rest[3]]
    pieces = [NS(text=lb.text, x0=lb.bbox[0], x1=lb.bbox[2], baseline=lb.bbox[3] - 2, size=lb.size) for lb in labels]
    out = hub_html(pieces, labels, lambda ps: " ".join(f'<span class="w">{q.text}</span>' for q in ps))
    assert out.startswith('<h4><span class="w">Foods</span></h4>')
    assert "<ul><li>" in out and out.count("<li>") == 4
    assert all(out.count(f">{lb.text}<") == 1 for lb in labels)
    # no hub (all the same size): the words as they are, no structure invented
    flat = [_label(lb.id, lb.bbox, lb.text, 13) for lb in labels]
    assert "<h4>" not in hub_html(pieces, flat, lambda ps: " ".join(q.text for q in ps))
    # nor when the middle block is set larger by a rounding only (a bar chart's values, 15.3 pt
    # beside 15.2 pt): the same type, no heading made of one value and a list of the others
    near = [_label(lb.id, lb.bbox, lb.text, 15.3 if lb is hub else 15.2) for lb in labels]
    assert "<h4>" not in hub_html(pieces, near, lambda ps: " ".join(q.text for q in ps))


def test_a_read_charts_own_words_are_not_listed_again_under_its_picture():
    # a rebuilt (rearranged) page shows no "Chart values" table: a read chart's name, axis and
    # values ride on its cut-out (laid over it), or — with no cut-out to carry them — are listed
    # under it once, never only in pixels and never twice; a line outside the chart shows too
    labels = [_label("l1", (40, 60, 60, 70), "11.4"), _label("l3", (35, 150, 70, 160), "Sep-25"),
              _label("l5", (30, 20, 140, 32), "PBT")]
    for lb in labels:
        lb.meta["in_chart"] = True
    pic = Element("p1", "picture", (20, 10, 200, 170), meta={"labels": labels})
    html = ai_layout.render([{"type": "picture", "picture": "p1", "caption": []}], [pic],
                            crop_url=lambda e: f"crop/{e.id}", W=W, H=H)
    assert "crop/p1" in html and html.count(">11.4<") == 1 and html.count(">Sep-25<") == 1
    outside = _label("l9", (30, 0, 190, 9), "Ranking amongst listed companies")
    pic.meta["labels"] = [outside] + labels
    html = ai_layout.render([{"type": "picture", "picture": "p1", "caption": []}], [pic],
                            crop_url=lambda e: f"crop/{e.id}", W=W, H=H)
    assert "Ranking amongst listed companies" in html and html.count(">11.4<") == 1


def test_the_names_of_bars_drawn_across_the_page_stay_with_the_chart():
    # a horizontal bar chart, a name left of each bar on its row: the names are the chart's
    from app.render.elements import _filled_paths, _split_columns
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    for k, (name, length) in enumerate((("Facewash", 90), ("Handwash", 70), ("Juices", 30))):
        y = 300 + 22 * k
        p.draw_rect(pymupdf.Rect(540, y, 540 + length, y + 16), color=None, fill=(0.7, 0.78, 0.9))
        p.insert_text((536 - pymupdf.get_text_length(name, "helv", 9), y + 12), name, fontname="helv", fontsize=9)
        p.insert_text((545 + length, y + 12), str(length), fontname="helv", fontsize=9)
    p.insert_text((100, 330), "A passage of the page far from the chart.", fontname="helv", fontsize=9)
    raw = p.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP)
    tb = _split_columns([b for b in raw["blocks"] if b.get("type") == 0])
    (box,) = _drawn_charts((300, 250, 960, 540), _filled_paths(p), [], tb, W, H)
    assert box[0] <= 536 - pymupdf.get_text_length("Facewash", "helv", 9) + 1 and box[0] > 300   # names, not the passage


def _row_block(words, x0, y, step, h=14.0, w=28.0):
    """A block of lines set side by side on one row (a line per label), as design tools store
    a chart's category row: rawdict-shaped."""
    lines = [{"bbox": (x0 + k * step, y, x0 + k * step + w, y + h), "spans": [{"text": t}]} for k, t in enumerate(words)]
    return {"bbox": (x0, y, x0 + (len(words) - 1) * step + w, y + h), "lines": lines}


def test_a_drawn_column_chart_takes_its_row_of_categories_but_not_the_caption_bar_under_it():
    # six bars, the years under them stored as one block of six lines on one row, the names of
    # the categories likewise; a caption set on its own label bar under the chart is page text
    bars = [((150 + 45 * k, 260 - 20 * k, 180 + 45 * k, 360), "#4f81bd", 1) for k in range(6)]
    caption_bar = ((120, 394, 420, 413), "#dce6f2", 1)
    years = _row_block(["2000", "2010", "2020", "2030", "2040", "2050"], 151, 372, 45)
    names = _row_block(["India", "Indonesia", "China", "Philippines"], 145, 372, 60, w=40)
    caption = {"bbox": (187, 397, 365, 411), "lines": [{"bbox": (187, 397, 365, 411), "spans": [{"text": "Rapidly urbanising population"}]}]}
    for row in (years, names):
        (box,) = _drawn_charts((100, 150, 500, 420), bars + [caption_bar], [], [row, caption], W, H)
        assert box[3] >= row["bbox"][3] - 0.5 and box[3] < caption["bbox"][1]   # the row is the chart's; the caption is not


def test_pieces_of_one_drawing_meeting_edge_to_edge_are_one_picture():
    """A wheel cut into four quadrant images (seams of a point or three) is one picture, so no
    column cut or row of pictures can split it down the middle; callout boxes that only overlap
    its rim, and a small picture touching a large one, stay pictures of their own."""
    from app.render.elements import _abutting, _merge

    quads = [[265, 107, 424, 262], [425, 105, 584, 262], [427, 264, 586, 420], [265, 263, 424, 419]]
    callouts = [[56, 88, 299, 224], [562, 76, 825, 249], [56, 331, 321, 440], [537, 334, 826, 422]]
    words = [[q[0] + 40, q[1] + 60, q[2] - 40, q[3] - 60] for q in quads + callouts]
    out = _merge(_abutting(_merge(quads + callouts), words))
    # the same tiles with no words on them (photos packed edge to edge) are left to _collages
    assert len(_abutting(quads)) == 4
    assert (265, 105, 586, 420) in out
    assert len(out) == 5 and all(tuple(c) in out for c in callouts)
    # a small picture set against a large one shares no whole side with it: kept apart
    assert len(_abutting([[0, 0, 100, 100], [101, 40, 130, 60]], [[40, 40, 60, 60], [110, 45, 120, 55]])) == 2
    # two photos side by side with a gutter between them are two photos
    assert len(_abutting([[0, 0, 100, 100], [112, 0, 212, 100]], [[40, 40, 60, 60], [150, 40, 170, 60]])) == 2


def test_a_drawing_of_pieces_meeting_edge_to_edge_keeps_their_names_on_it_once():
    """A wheel cut into four photo quadrants (seams of a point or two), a name set on each: the
    pieces are one picture and the names are its labels (laid over its text-free artwork in
    place), never a passage on a backdrop listed apart from an empty wheel, never also loose
    text. A callout box beside it, its sentence on it, shows that sentence once."""
    from app.render.elements import _area, _inside
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    quads = [((265, 107, 424, 262), "Research and new ideas"), ((425, 105, 584, 262), "Consumer connect"),
             ((265, 263, 424, 419), "Shared strengths"), ((427, 264, 586, 420), "Quick supply chain")]
    for (x0, y0, x1, y1), text in quads:
        p.insert_image(pymupdf.Rect(x0, y0, x1, y1), pixmap=_photo_pix())
        p.insert_textbox(pymupdf.Rect(x0 + 30, y0 + 60, x1 - 30, y1 - 50), text, fontname="helv", fontsize=12)
    callout = "Drive growth together for securing an advantage over the long run"
    p.insert_image(pymupdf.Rect(56, 331, 321, 440), pixmap=_photo_pix())
    p.insert_textbox(pymupdf.Rect(77, 365, 292, 410), callout, fontname="helv", fontsize=10)
    els = page_elements(p, {"figures": {}, "sections": []}, 1, [])
    pics = [e for e in els if e.kind == "picture"]
    (wheel,) = [e for e in pics if _inside((265, 105, 586, 420), e.bbox, pad=3) and _area(e.bbox) > 0.9 * 321 * 315]
    assert not wheel.meta.get("backdrop")
    assert [lb.text for lb in wheel.meta["labels"]] == [t for _b, t in quads]
    loose = " ".join(e.text for e in els if e.kind == "text")
    assert not any(t in loose for _b, t in quads)
    on_pics = " ".join(lb.text for e in pics for lb in e.meta.get("labels") or [])
    assert (loose + " " + on_pics).count("Drive growth") == 1

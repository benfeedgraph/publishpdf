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
    _b, blk = chart_block(ws, (30, 110, 260, 300))
    assert "stats" not in blk and len(blk["points"]) == 3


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
    assert '<p class="ai-callout">Agri Output | Inflation</p>' in html and "<img" not in html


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

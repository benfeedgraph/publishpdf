"""Round 11 (dk11c): a line set alone on a colour bar over its column is that column's label."""


# ---------------------------------------------------------------------------------------------
# a line set alone on a colour bar, over the column it heads, is that column's label (a heading)

def _bar_page(bar_fill=(0.0, 0.12, 0.37), body_under=True, second_line=False, label_size=20,
             picture_over=False, figure_under=False, bar_under=False,
             note_under=False, under_size=18):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.draw_rect(pymupdf.Rect(17, 79, 468, 110), color=None, fill=bar_fill, width=0)
    page.insert_text((25, 101), "India markets" if second_line else "India one of the fastest growing markets",
                     fontsize=label_size, color=(1, 1, 1) if bar_fill else (0, 0, 0))
    if second_line:
        page.insert_text((330, 101), "Units sold", fontsize=20, color=(1, 1, 1))
    if picture_over:                  # a photo whose foot the bar hangs at: its caption bar
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 60), False)
        for x in range(120):
            for y in range(60):
                pix.set_pixel(x, y, ((x * 37 + y * 11) % 256, (x * 7 + y * 53) % 256, (x * y) % 256))
        page.insert_image(pymupdf.Rect(17, 20, 468, 80), pixmap=pix, keep_proportion=False)
    if bar_under:                     # a second bar right under it: a diagram's base bars
        page.draw_rect(pymupdf.Rect(17, 118, 468, 149), color=None, fill=bar_fill, width=0)
        page.insert_text((25, 140), "World class talent", fontsize=20, color=(1, 1, 1))
        body_under = False
    if note_under:                    # a footnote set small under a banner at the page's foot
        page.insert_text((26, 140), "* Total Productive Management", fontsize=10, color=(0, 0, 0))
        body_under = False
    if figure_under:                  # a diagram's node over the share its arrow carries
        page.insert_text((200, 140), "100%", fontsize=18, color=(0, 0, 0))
        body_under = False
    if body_under:
        for k, line in enumerate(("Domestic industry size estimated at 23 mln. MT p.a.",
                                  "Industry revenue of Rs. 80,000 cr. annually, growing every year.")):
            page.insert_text((26, 145 + 30 * k), line, fontsize=under_size, color=(0, 0, 0))
    return doc


def _kinds(doc):
    from app.extraction import layout
    from app.extraction.pdf import read_pages
    p = read_pages(doc, [0])[0]
    return {" ".join(w.text for w in e.words): e.kind for e in layout.analyse_page(p, set(), 18.0)
            if isinstance(e, layout.TextEl)}


def test_a_line_alone_on_a_colour_bar_over_its_column_is_a_heading():
    kinds = _kinds(_bar_page())
    assert kinds["India one of the fastest growing markets"] == "heading", kinds
    # the same line on no bar (set in black) is text, as before (20 pt over an 18 pt body, not bold)
    assert _kinds(_bar_page(bar_fill=None))["India one of the fastest growing markets"] != "heading"


def test_a_bar_heading_nothing_or_holding_more_than_the_line_is_no_label():
    # a bar at the foot of what it would head (nothing under it): no label
    assert _kinds(_bar_page(body_under=False))["India one of the fastest growing markets"] != "heading"
    # a bar holding other words beside the line (a row of cells): no label
    kinds = _kinds(_bar_page(second_line=True))
    assert all(v != "heading" for k, v in kinds.items() if "India" in k), kinds


def test_a_tag_set_smaller_than_the_text_under_its_bar_names_a_box_not_a_section():
    # a step's name on a pill over its box's text, set smaller than that text (a process diagram)
    kinds = _kinds(_bar_page(label_size=16))
    assert kinds["India one of the fastest growing markets"] != "heading", kinds


def test_a_caption_bar_at_a_pictures_foot_or_a_node_over_a_figure_is_no_label():
    assert _kinds(_bar_page(picture_over=True))["India one of the fastest growing markets"] != "heading"
    assert _kinds(_bar_page(figure_under=True))["India one of the fastest growing markets"] != "heading"
    # a bar whose only text under it is another bar's label: stacked bars of a diagram
    kinds = _kinds(_bar_page(bar_under=True))
    assert all(v != "heading" for k, v in kinds.items() if "India" in k), kinds
    # a footnote set small under a bar is no text the bar heads; a chart's title a little smaller
    # than the body is (16 pt under an 18 pt body)
    assert _kinds(_bar_page(note_under=True))["India one of the fastest growing markets"] != "heading"
    assert _kinds(_bar_page(under_size=16))["India one of the fastest growing markets"] == "heading"

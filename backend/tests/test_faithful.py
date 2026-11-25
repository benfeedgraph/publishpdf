"""The last check on a page's web content against the PDF page's own text (render/faithful.py)."""

import pymupdf

from app.render import faithful


def _page(lines, size=(600, 400)):
    """A synthetic PDF page: (x, y, text) lines; lines 14pt apart read as one block, far apart as two."""
    doc = pymupdf.open()
    page = doc.new_page(width=size[0], height=size[1])
    for x, y, text in lines:
        page.insert_text((x, y), text, fontsize=11)
    return doc, page


def test_a_dropped_word_goes_back_after_its_neighbour_not_at_the_end():
    doc, page = _page([(40, 60, "Net revenue grew strongly this quarter"), (40, 300, "Outlook remains stable")])
    pdf = faithful.pdf_page(page)
    html = "<div><p>Net revenue grew this quarter</p><p>Outlook remains stable</p></div>"
    out, rep = faithful.check_and_repair(html, pdf)
    assert '<p>Net revenue grew <span class="pf-add">strongly</span> this quarter</p>' in out
    assert out.endswith("<p>Outlook remains stable</p></div>")
    assert rep.restored == 1 and rep.as_dict()["restored"] == ["strongly"]
    doc.close()


def test_a_block_shown_nowhere_goes_in_after_the_block_before_it():
    doc, page = _page([(40, 60, "First block of text"), (40, 200, "Second block lost entirely"),
                       (40, 340, "Third block of text")])
    pdf = faithful.pdf_page(page)
    out, _ = faithful.check_and_repair("<p>First block of text</p><p>Third block of text</p>", pdf)
    assert out == ('<p>First block of text</p><p class="pf-add">Second block lost entirely</p>'
                   '<p>Third block of text</p>')
    doc.close()


def test_a_word_inside_a_data_element_is_followed_after_the_element():
    doc, page = _page([(40, 60, "Revenue 3,016 crore")])
    pdf = faithful.pdf_page(page)
    out, _ = faithful.check_and_repair('<p>Revenue <data value="3016">3,016</data></p>', pdf)
    assert out == '<p>Revenue <data value="3016">3,016</data> <span class="pf-add">crore</span></p>'
    doc.close()


def test_a_line_shown_twice_keeps_one_copy():
    doc, page = _page([(40, 60, "Robust growth across all segments"), (40, 300, "Another line here")])
    pdf = faithful.pdf_page(page)
    html = ("<figure><img src='a.webp' alt=''><figcaption>Robust growth across all segments</figcaption></figure>"
            "<p>Robust growth across all segments</p><p>Another line here</p>")
    out, rep = faithful.check_and_repair(html, pdf)
    assert out.count("Robust growth across all segments") == 1
    assert rep.duplicates
    doc.close()


def test_a_passage_the_pdf_prints_twice_may_show_twice():
    doc, page = _page([(40, 60, "Robust growth across all segments"), (40, 300, "Robust growth across all segments")])
    pdf = faithful.pdf_page(page)
    html = "<p>Robust growth across all segments</p><p>Robust growth across all segments</p>"
    out, rep = faithful.check_and_repair(html, pdf)
    assert out == html and not rep.duplicates
    doc.close()


def test_a_number_parted_from_its_label_is_reported_and_kept_together_is_not():
    doc, page = _page([(40, 60, "Segment Revenue"), (40, 74, "3016 cr"), (300, 300, "Other unrelated words here")])
    pdf = faithful.pdf_page(page)
    apart = '<div class="ai-stat"><p>Segment Revenue</p></div><p>Other unrelated words here</p><p>3016 cr</p>'
    _, rep = faithful.check_and_repair(apart, pdf)
    assert rep.separated and rep.separated[0].startswith("3016")
    together = '<div class="ai-stat"><p>3016 cr</p><p>Segment Revenue</p></div><p>Other unrelated words here</p>'
    _, rep = faithful.check_and_repair(together, pdf)
    assert not rep.separated
    doc.close()


def test_words_not_on_the_page_are_reported_as_invented():
    doc, page = _page([(40, 60, "Quarterly results summary")])
    pdf = faithful.pdf_page(page)
    _, rep = faithful.check_and_repair("<p>Quarterly results summary unit percent</p>", pdf)
    assert rep.invented == ["percent", "unit"]
    doc.close()


def test_the_running_band_is_furniture():
    doc, page = _page([(40, 20, "Company Running Header"), (40, 200, "Body text of the page")])
    pdf = faithful.pdf_page(page, (40.0, 380.0))
    out, rep = faithful.check_and_repair("<p>Body text of the page</p>", pdf)
    assert out == "<p>Body text of the page</p>" and not rep.as_dict()
    doc.close()


def test_a_word_only_in_a_pictures_alt_counts_as_shown_and_a_held_number_is_not_typed():
    doc, page = _page([(40, 60, "Market share map"), (40, 200, "Growth 12.5")])
    pdf = faithful.pdf_page(page)
    held_box = (30, 180, 300, 210)
    out, rep = faithful.check_and_repair('<img src="m.webp" alt="Market share map"><p>Growth</p>', pdf,
                                         held_boxes=[held_box])
    assert "12.5" not in out and rep.held == ["12.5"]
    doc.close()


def test_an_ai_page_that_parts_a_number_from_its_label_falls_back_to_the_built_in_layout():
    doc, page = _page([(40, 60, "Segment Revenue"), (40, 74, "3016 cr"), (300, 300, "Other unrelated words here")])
    apart = '<div class="ai-stat"><p>Segment Revenue</p></div><p>Other unrelated words here</p><p>3016 cr</p>'
    built = '<p>Segment Revenue 3016 cr</p><p>Other unrelated words here</p>'
    out, note, fell = faithful.finish_rebuilt_page(apart, page, None, [], fallback=lambda: (built, [], True))
    assert out == built and fell is True and note == {"fell_back_to_built_in_layout": True}
    # the built-in layout itself is never replaced
    out, note, fell = faithful.finish_rebuilt_page(apart, page, None, [], fallback=None)
    assert out == apart and fell is None and note["separated"]
    doc.close()


def test_a_text_page_region_gets_its_words_back_but_never_a_bare_number():
    doc = pymupdf.open()
    for lines in ([(40, 60, "Opening paragraph about results"), (40, 200, "Margin rose 120 bps")],
                  [(40, 60, "Second page words")]):
        p = doc.new_page(width=600, height=400)
        for x, y, t in lines:
            p.insert_text((x, y), t, fontsize=11)
    html = ('<main><span class="pa" id="p1"></span><p>Opening paragraph about results</p><p>Margin rose</p>'
            '<span class="pa" id="p2"></span><p>Second page words</p></main><p class="doc-note">web edition</p>')
    notes: dict = {}
    out = faithful.finish_site_page(html, doc, {}, set(), notes)
    assert out == html                     # "120 bps": a number on a text page is reported, not typed
    assert notes == {1: {"missing": ["120 bps"]}}
    html2 = html.replace("<p>Margin rose</p>", "<p>rose 120 bps</p>")
    out = faithful.finish_site_page(html2, doc, {}, set(), notes := {})
    assert '<span class="pf-add">Margin</span> rose 120 bps' in out
    doc.close()


def test_a_rebuilt_page_never_types_a_lost_number_and_prefers_the_layout_that_keeps_it():
    doc, page = _page([(40, 60, "Growth of 12.5 percent this year")])
    lost = "<p>Growth of percent this year</p>"
    kept = "<p>Growth of 12.5 percent this year</p>"
    out, note, fell = faithful.finish_rebuilt_page(lost, page, None, [], fallback=None)
    assert out == lost and note == {"missing": ["12.5"]}
    out, note, fell = faithful.finish_rebuilt_page(lost, page, None, [], fallback=lambda: (kept, [], False))
    assert out == kept and fell is False
    doc.close()


def test_the_site_pages_title_above_its_first_anchor_is_not_put_back_twice():
    doc = pymupdf.open()
    for lines in ([(40, 60, "Cover words here")], [(40, 60, "Forward Looking Statements"), (40, 200, "Body of the notice")]):
        p = doc.new_page(width=600, height=400)
        for x, y, t in lines:
            p.insert_text((x, y), t, fontsize=11)
    html = ('<h2 class="web-sec-title">Forward Looking Statements</h2><span class="pa" id="p1"></span>'
            '<span class="pa" id="p2"></span><p>Body of the notice</p><nav data-nocheck="nav">Next</nav>')
    out = faithful.finish_site_page(html, doc, {}, {1}, notes := {})
    assert out == html and not notes
    doc.close()

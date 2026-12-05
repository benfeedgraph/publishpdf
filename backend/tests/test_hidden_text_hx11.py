"""Round 11 (hx): the text screen readers and search engines read on a page kept as designed.

  - a part of a page cut out with its words laid over it (a contents list) keeps the PDF's own links
    on it, placed on the cut-out; on a report split into chapter pages, a link to a page shown on
    another chapter page goes there;
  - a subheading laid over a cut-out where it is printed is not repeated for screen readers;
  - a short line before a chart titles it only when set over it, not when the chart is a picture
    beside it (a box's last line next to a slide's photo).
"""

from __future__ import annotations

import pymupdf

from app.render import pages, site, story


def _linked_page() -> pymupdf.Page:
    doc = pymupdf.open()
    for _ in range(4):
        doc.new_page(width=600, height=800)
    page = doc[0]
    page.insert_text((60, 210), "Board of Directors", fontname="helv", fontsize=11)
    page.insert_link({"kind": pymupdf.LINK_GOTO, "page": 2, "from": pymupdf.Rect(50, 200, 300, 215)})
    page.insert_link({"kind": pymupdf.LINK_GOTO, "page": 3, "from": pymupdf.Rect(50, 600, 300, 615)})
    return pymupdf.open("pdf", doc.tobytes())[0]


def test_a_cut_out_keeps_the_links_printed_on_it():
    page = _linked_page()
    # the cut-out (x 40-340, y 150-350) holds the first link only, placed on it
    got = pages.links_html(page, 300, 200, 4, 150, 350, {1, 2, 3, 4}, (40, 150, 340, 350))
    assert got.count('class="pl"') == 1 and 'href="#p3"' in got
    assert "--x:3.333;" in got and "--y:25;" in got          # (50 - 40) / 300, (200 - 150) / 200
    # a link to a page the web edition leaves out is none
    assert pages.links_html(page, 300, 200, 4, 150, 350, {1, 2, 4}, (40, 150, 340, 350)) == ""


def test_a_page_link_to_another_chapter_page_goes_there():
    html = '<span class="pa" id="p2"></span><a class="pl" href="#p2"></a><a class="pl" href="#p3"></a><a href="#p9">x</a>'
    got = site.page_links_elsewhere(html, {2: "/r/a/#p2", 3: "/r/b/#p3"})
    assert 'href="#p2"' in got                     # on this page: stays
    assert 'href="/r/b/#p3"' in got                # on another chapter page: goes there
    assert 'href="#p9"' in got                     # a page shown nowhere: unchanged


def test_a_subheading_laid_over_its_cut_out_is_not_repeated():
    t = site._ENV.from_string('{% from "_document.html" import doc_section with context %}{{ doc_section(s, figures) }}')
    s = {"id": "s5", "slug": "contents", "type": "other", "heading": [{"t": "Contents"}], "blocks": [],
         "subheading": [{"t": "Contents are hyper-linked to the relevant pages of the report"}]}
    ctx = {"figures": {}, "qparts": {}, "doc_order": {}, "overlaid_heads": {"s5"}}
    shown = t.render(s=s, overlaid_subs=set(), **ctx)
    assert shown.count("hyper-linked") == 1 and "doc-sub" in shown
    # laid over the cut-out where it is printed: read there only
    assert "hyper-linked" not in t.render(s=s, overlaid_subs={"s5"}, **ctx)


def _slide(chart_box):
    blocks = [{"id": "b13", "type": "paragraph", "runs": [{"t": "Digital First Brand", "b": True}],
               "source": {"page": 2, "bbox": [473, 361, 591, 377]}},
              {"id": "b14", "type": "paragraph", "runs": [{"t": "Strong Digital Marketing Capabilities", "i": True}],
               "source": {"page": 2, "bbox": [443, 394, 621, 406]}},
              {"id": "b15", "type": "chart", "source": {"page": 2, "bbox": chart_box}}]
    return {"sections": [{"id": "s2", "blocks": blocks}], "figures": {}, "pages": [{"page": 2, "width": 960, "height": 540}]}


def test_a_line_titles_the_chart_set_under_it_not_a_picture_beside_it():
    assert "b14" not in story.heading_like(_slide([649, 132, 934, 490]))       # the photo to its right
    assert "b14" in story.heading_like(_slide([443, 412, 640, 520]))           # a chart under it

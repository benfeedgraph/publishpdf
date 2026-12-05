"""Words never shown twice on a web page, and the hero's title:

  - a heading whose words are laid over a cut-out on its page, where it is printed (a chart
    panel's name), is not shown again as a heading;
  - a labelled pill inside a photo strip whose words are laid over the strip is shown by it,
    not a second time on its own;
  - a cover whose title is set below where pages carry their titles is titled, in the hero, by
    its heading in the largest type.
"""

from __future__ import annotations

from app.render import site


def test_a_heading_is_found_on_an_overlay_only_as_one_whole_phrase():
    words = site.overlay_words('<p>x</p><div class="rf-vis-t"><span class="w">Segment</span> <span class="w">Revenue</span>'
                               ' <span class="w">12505</span></div><div class="rf-vis-t">Segment EBITDA</div>')
    assert site.on_overlay("Segment Revenue", words)
    assert site.on_overlay("Segment EBITDA", words)
    assert not site.on_overlay("Revenue Segment", words)
    assert not site.on_overlay("Segment Rev", words)                 # a whole word only
    assert not site.on_overlay("Revenue 12505 Segment EBITDA", words)  # never across two overlays
    assert not site.on_overlay("", words)
    assert site.overlay_words("<p>Segment Revenue</p>") == ""        # text outside a picture is no overlay
    # given where things are: the heading must be printed inside the cut-out its words are laid over
    # (a table's row label "Segment Revenue" under the page's title "Segment Revenue" is another line)
    cut = [(30.0, 90.0, 500.0, 300.0)]
    assert site.on_overlay("Segment Revenue", words, (100.0, 95.0, 220.0, 112.0), cut)
    assert not site.on_overlay("Segment Revenue", words, (20.0, 30.0, 180.0, 55.0), cut)    # the title bar, above it
    assert not site.on_overlay("Segment Revenue", words, None, cut)
    assert not site.on_overlay("Segment Revenue", words, (100.0, 95.0, 220.0, 112.0), [])
    # a heading reaching a few points past the cut-out's side, its middle on it, is laid over it
    # as the overlay itself takes words (by their middle): never shown a second time under it
    assert site.on_overlay("Segment Revenue", words, (380.0, 95.0, 505.0, 112.0), cut)
    assert not site.on_overlay("Segment Revenue", words, (470.0, 95.0, 590.0, 112.0), cut)  # mostly beside it


def _pic(eid, bbox, *labels):
    from app.render.elements import Element
    return Element(eid, "picture", bbox, meta={"labels": [Element(f"{eid}-{k}", "text", b, text=t) for k, (t, b) in enumerate(labels)]})


def test_a_labelled_pill_inside_a_photo_strip_with_the_same_words_is_shown_once():
    # the strip's own word is WATER; the overlay lays every word inside its box over it
    strip = _pic("p1", (20.0, 135.0, 525.0, 250.0), ("WATER", (60.0, 262.0, 115.0, 274.0)))
    pill = _pic("p2", (205.0, 258.0, 335.0, 279.0), ("AFFORESTATION", (215.0, 262.0, 330.0, 274.0)))
    other = _pic("p3", (205.0, 300.0, 335.0, 330.0), ("AFFORESTATION", (215.0, 305.0, 330.0, 318.0)))   # below the strip
    wide = _pic("p4", (400.0, 255.0, 560.0, 280.0), ("BIODIVERSITY", (500.0, 262.0, 555.0, 274.0)))   # word past its edge
    bare = _pic("p5", (30.0, 140.0, 100.0, 200.0))                                                      # no words
    assert site.inner_pictures([strip, pill, other, wide, bare]) == ["p2"]
    # only where the strip is cut out with its words laid over it
    assert site.inner_pictures([strip, pill], lambda o: False) == []
    assert site.inner_pictures([strip, pill], lambda o: o.id == "p1") == ["p2"]


def _cover(*heads):
    return [{"id": f"s{k}", "heading": [{"t": h}], "heading_text": h, "source": {"page": 1}, "blocks": []}
            for k, h in enumerate(heads, 1)]


META_SITE = {"company": "Acme", "period_label": "Q2 FY24", "report_type": "investor_presentation"}


def test_a_cover_without_a_page_title_is_titled_by_its_largest_heading():
    secs = _cover("Investor Meet", "Creating Value Through Responsible Growth", "Acme")
    got = site._cover_title(secs, {"n": 1}, META_SITE, {"s1": 14.0, "s2": 36.0, "s3": 40.0})
    assert got and got["runs"][0]["t"] == "Creating Value Through Responsible Growth"   # the company's name is no title
    assert site._cover_title(secs, {"n": 1}, META_SITE) is None                          # sizes unknown: as before
    assert site._cover_title(_cover("Acme"), {"n": 1}, META_SITE, {"s1": 40.0}) is None
    assert site._cover_title(_cover("Acme Limited"), {"n": 1}, META_SITE, {"s1": 40.0}) is None   # with its legal form
    assert site._cover_title(_cover("Shaping", "Annual Meet"), {"n": 1}, META_SITE,
                             {"s1": 40.0, "s2": 12.0})["runs"][0]["t"] == "Annual Meet"   # a lone word is no title

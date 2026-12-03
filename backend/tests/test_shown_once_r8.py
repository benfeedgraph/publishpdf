"""Round 8 follow-ups to the words-shown-once rules (pages that got worse on the merged build):

  - a heading or card title holding lines set in other type (another size, weight or colour) or
    side by side is the title and then text, never one heading run together;
  - a picture's alt text never repeats words the page shows as text;
  - the subheading set over the title ("ITC Hotels" over "Poised for Next Horizon of Growth")
    is found with it, so the title shows once;
  - a cover line laid over the cover picture is not repeated in the hero.
"""

from __future__ import annotations

from app.render import site, web_layout
from app.render.elements import Element


def _t(eid, text, bbox, size=20.0, bold=True, color="#ffffff"):
    return Element(eid, "text", bbox, text=text, html=text, size=size, bold=bold, color=color)


def test_a_card_title_in_two_types_is_the_title_then_text():
    a = _t("t1", "Addressable Market Expansion Potential :", (40, 100, 400, 122))
    b = _t("t2", "Amongst the highest in Indian FMCG space", (40, 126, 420, 148), color="#ffff00")
    c = _t("t3", "Branded Packaged Foods Businesses", (40, 200, 400, 222), size=14, bold=False, color="#000000")
    secs = [{"type": "cards", "cards": [{"title": ["t1", "t2"], "body": ["t3"], "picture": None}]}]
    card = web_layout.checked_headings(secs, [a, b, c])[0]["cards"][0]
    assert card["title"] == ["t1"] and card["body"] == ["t2", "t3"]


def test_a_heading_wrapped_over_two_lines_in_one_type_stays_one_heading():
    a = _t("t1", "Leading FMCG Marketer and", (40, 100, 400, 122))
    b = _t("t2", "Paperboards Leader", (40, 126, 300, 148))
    secs = [{"type": "heading", "level": 2, "ids": ["t1", "t2"]}, {"type": "paragraph", "ids": ["t3"]}]
    body = _t("t3", "Some words of the page set under the heading", (40, 160, 400, 175), size=12, bold=False, color="#000000")
    out = web_layout.checked_headings(secs, [a, b, body])
    assert out[0] == {"type": "heading", "level": 2, "ids": ["t1", "t2"]}


def test_two_headings_side_by_side_are_not_one_heading():
    a = _t("t1", "Leading FMCG Marketer", (40, 100, 260, 122))
    b = _t("t2", "Branded Packaged Foods", (300, 100, 520, 122))
    body = _t("t3", "Some words of the page set under the heading", (40, 160, 400, 175), size=12, bold=False, color="#000000")
    out = web_layout.checked_headings([{"type": "heading", "level": 3, "ids": ["t1", "t2"]},
                                       {"type": "paragraph", "ids": ["t3"]}], [a, b, body])
    assert out[:2] == [{"type": "heading", "level": 3, "ids": ["t1"]}, {"type": "paragraph", "ids": ["t2"]}]


def test_an_alt_never_repeats_words_shown_on_the_page():
    page = ('<figure><div class="rf-vis"><img src="a.webp" alt="ITC’s Sustainability Vision"><div class="rf-vis-t">'
            '<span class="w">ITC’s</span> <span class="w">Sustainability</span> <span class="w">Vision</span></div></div></figure>'
            '<img src="b.webp" alt="Median age among the lowest in Asia urban households">'
            '<p>Median age among the lowest</p>')
    out = site.alts_unrepeated(page)
    assert 'alt="ITC' not in out and out.count('alt=""') == 1
    assert 'alt="in Asia urban households"' in out               # only the words the page doesn't show
    assert site.alts_unrepeated('<img alt="Water Security">', "Addressing Water Security") == '<img alt="">'
    assert site.alts_unrepeated('<img alt="">') == '<img alt="">'


def test_a_heading_with_the_subheading_set_over_the_title_is_the_title():
    els = [_t("t1", "ITC Hotels Poised for Next Horizon of Growth", (300, 230, 700, 260))]
    assert site._title_line(els, "Poised for Next Horizon of Growth", "ITC Hotels") is els[0]
    page = '<section><h4 class="ai-h">ITC Hotels Poised for Next Horizon of Growth</h4><p>x</p></section>'
    out = site._without_title(page, "Poised for Next Horizon of Growth", "ITC Hotels")
    assert out is not None and "Poised" not in str(out)


def test_a_cover_line_laid_over_the_cover_picture_is_not_repeated():
    date = {"runs": [{"f": "p1f2", "i": True}]}
    words = {"runs": [{"t": "Morgan Stanley Annual India Summit"}]}
    cover = '<span class="w" data-fig="p1f1">Q1 FY27</span> <time class="w" data-fig="p1f2">31st July, 2026</time>'
    assert site.laid_over(date, cover)
    assert not site.laid_over(words, cover)
    assert not site.laid_over({"runs": [{"f": "p1f9"}]}, cover)
    assert not site.laid_over({"runs": []}, cover)


def _pic(eid, bbox, *labels, **meta):
    return Element(eid, "picture", bbox, meta={"labels": [_t(f"{eid}-{k}", t, b, size=10) for k, (t, b) in enumerate(labels)], **meta})


def test_a_caption_inside_an_overlaid_picture_is_not_shown_again_under_it():
    pic = _pic("p1", (300, 200, 500, 320), ("Skin Care", (320, 210, 380, 222)), ("Charmis", (320, 300, 360, 312)))
    cap = _t("t1", "Charmis Facewash, Face Serum & Hand Cream", (320, 300, 495, 318), size=10, bold=False)
    below = _t("t2", "Bio Cellulose Face Masks", (320, 330, 450, 342), size=10, bold=False)
    assert site.inner_pictures([pic, cap, below]) == ["t1"]
    assert site.inner_pictures([pic, cap, below], lambda o: False) == []          # not overlaid: shown as text
    photo = _pic("p2", (300, 200, 500, 320), ("Skin Care", (320, 210, 380, 222)), backdrop=True)
    assert site.inner_pictures([photo, cap]) == []                                # a photo behind a passage


def test_a_pictures_own_caption_inside_its_overlaid_cut_out_is_not_repeated_under_it():
    cap = _t("c1", "Charmis Facewash, Face Serum & Hand Cream", (410, 240, 610, 262), size=10, bold=False)
    under = _t("c2", "Dermafique Bio Cellulose Face Masks", (410, 280, 610, 292), size=10, bold=False)
    pic = _pic("p1", (397, 81, 623, 266), ("Skin Care", (471, 91, 540, 109)), caption=[cap, under])
    site.captions_laid_over([pic], lambda o: True)
    assert [c.id for c in pic.meta["caption"]] == ["c2"]
    pic2 = _pic("p2", (397, 81, 623, 266), ("Skin Care", (471, 91, 540, 109)), caption=[cap])
    site.captions_laid_over([pic2], lambda o: False)
    assert [c.id for c in pic2.meta["caption"]] == ["c1"]


def test_a_heading_over_two_lines_beside_another_column_is_found_on_its_overlay():
    # an overlay reads row by row: the two columns' lines come out interleaved
    words = site.overlay_words('<div class="rf-vis-t">Well-established player in One stop shop packaging '
                               'Paperboards &amp; Specialty Papers solutions provider</div>')
    cut = [(30.0, 60.0, 900.0, 400.0)]
    head = "Well-established player in Paperboards & Specialty Papers"
    assert site.on_overlay(head, words, (60.0, 200.0, 300.0, 240.0), cut)
    assert not site.on_overlay(head + " Limited", words, (60.0, 200.0, 300.0, 240.0), cut)   # a word not laid over
    assert not site.on_overlay(head, words, (60.0, 20.0, 300.0, 50.0), cut)                    # printed outside it

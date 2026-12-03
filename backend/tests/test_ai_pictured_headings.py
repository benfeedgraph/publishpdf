"""Words a picture already draws (its labels, its title) are not drawn again as a heading, and a
heading with nothing under it is not drawn as a heading — every word shown once."""
from app.render import ai_layout
from app.render.elements import Element


def _t(i, text, box, size=12.0):
    return Element(i, "text", box, text=text, html=text, size=size)


def _page():
    title = _t("t1", "Scale and profitability", (20, 10, 600, 40), 28)
    lab_a = _t("l1.1", "Segment Revenue", (60, 60, 200, 76))
    lab_b = _t("l2.1", "Segment EBITDA", (360, 60, 500, 76))
    tab_a = Element("p1", "picture", (40, 50, 300, 300), meta={"labels": [lab_a]})
    tab_b = Element("p2", "picture", (340, 50, 600, 300), meta={"labels": [lab_b]})
    # the same words, printed at the same place, read again as page text
    again = _t("t9", "Segment EBITDA", (361, 61, 499, 75))
    note = _t("t3", "Figures on a comparable basis", (40, 310, 300, 324))
    return [title, tab_a, tab_b, again, note]


def _render(secs, els):
    return ai_layout.render(secs, els, crop_url=lambda e, *a, **k: "/x.webp", W=640, H=360)


def test_a_heading_naming_a_pictures_own_label_is_dropped():
    els = _page()
    secs = ai_layout.validate({"sections": [
        {"type": "heading", "level": 1, "ids": ["t1"]},
        {"type": "picture", "picture": "p1"}, {"type": "picture", "picture": "p2"},
        {"type": "paragraph", "ids": ["t3"]},
        {"type": "heading", "level": 2, "ids": ["t9"]},          # the label's words, once more
        {"type": "heading", "level": 2, "ids": ["l1.1"]},        # the label itself
    ]}, els)
    ids = [i for s in secs for i in s.get("ids", [])]
    assert "t9" not in ids and "l1.1" not in ids
    assert [s["type"] for s in secs].count("heading") == 1
    html = _render(secs, els)
    assert "<h3" not in html and "<h4" not in html


def test_an_empty_trailing_heading_is_not_drawn_as_a_heading_and_keeps_its_words():
    els = _page() + [_t("t4", "Outlook", (40, 330, 120, 344), 18)]
    secs = ai_layout.validate({"sections": [
        {"type": "heading", "level": 1, "ids": ["t1"]},
        {"type": "picture", "picture": "p1"}, {"type": "picture", "picture": "p2"},
        {"type": "paragraph", "ids": ["t3"]},
        {"type": "heading", "level": 2, "ids": ["t4"]},          # nothing under it
    ]}, els)
    last = secs[-1]
    assert last == {"type": "paragraph", "ids": ["t4"]}
    html = _render(secs, els)
    assert "Outlook" in html and "<h3" not in html


def test_a_heading_with_content_under_it_is_kept():
    els = _page() + [_t("t4", "Outlook", (40, 330, 120, 344), 18),
                     _t("t5", "Demand stays strong across the portfolio", (40, 350, 400, 364))]
    secs = ai_layout.validate({"sections": [
        {"type": "heading", "level": 1, "ids": ["t1"]},
        {"type": "picture", "picture": "p1"}, {"type": "picture", "picture": "p2"},
        {"type": "paragraph", "ids": ["t3"]},
        {"type": "heading", "level": 2, "ids": ["t4"]},
        {"type": "paragraph", "ids": ["t5"]},
    ]}, els)
    assert {"type": "heading", "level": 2, "ids": ["t4"]} in secs
    assert {"type": "heading", "level": 1, "ids": ["t1"]} in secs


def test_a_page_of_headings_only_keeps_them():
    els = [_t("t1", "Fresh Food", (20, 100, 600, 140), 32), _t("t2", "Building a new business", (20, 150, 600, 170), 18)]
    secs = ai_layout.validate({"sections": [
        {"type": "heading", "level": 1, "ids": ["t1"]}, {"type": "heading", "level": 2, "ids": ["t2"]}]}, els)
    assert [s["type"] for s in secs] == ["heading", "heading"]

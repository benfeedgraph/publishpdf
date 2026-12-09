"""A picture-beside-text section whose text column is empty shows the picture alone, full width."""
from app.render import ai_layout
from app.render.elements import Element


def test_a_media_section_with_nothing_beside_the_picture_is_a_full_width_figure():
    pic = Element("p1", "picture", (0, 0, 600, 400))
    html = ai_layout.render([{"type": "media", "picture": "p1", "side": "right", "body": []}], [pic],
                            crop_url=lambda e, *a, **k: "/x.webp", W=800, H=450)
    assert "ai-media" not in html and 'class="ai-figure"' in html


def test_text_beside_a_picture_on_its_right_comes_first_in_the_page():
    # the PDF reads the text column on the left before the photo on the right: the page's HTML
    # (what crawlers and screen readers read) does too; the stylesheet still sets the photo right
    from app.render.web_layout import _section_ids
    pic = Element("p1", "picture", (434, 106, 933, 424))
    txt = Element("t1", "text", (40, 100, 400, 140), text="Leading Agri Business player", html="Leading Agri Business player")
    sec = {"type": "media", "picture": "p1", "side": "right", "body": [{"type": "paragraph", "ids": ["t1"]}]}
    html = ai_layout.render([sec], [pic, txt], crop_url=lambda e, *a, **k: "/x.webp", W=960, H=540)
    assert html.index("Leading Agri") < html.index("/x.webp")
    assert _section_ids(sec) == ["t1", "p1"]
    # a picture on the left stays first
    left = {**sec, "side": "left"}
    html = ai_layout.render([left], [pic, txt], crop_url=lambda e, *a, **k: "/x.webp", W=960, H=540)
    assert html.index("/x.webp") < html.index("Leading Agri")
    assert _section_ids(left) == ["p1", "t1"]

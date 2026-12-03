"""A picture-beside-text section whose text column is empty shows the picture alone, full width."""
from app.render import ai_layout
from app.render.elements import Element


def test_a_media_section_with_nothing_beside_the_picture_is_a_full_width_figure():
    pic = Element("p1", "picture", (0, 0, 600, 400))
    html = ai_layout.render([{"type": "media", "picture": "p1", "side": "right", "body": []}], [pic],
                            crop_url=lambda e, *a, **k: "/x.webp", W=800, H=450)
    assert "ai-media" not in html and 'class="ai-figure"' in html

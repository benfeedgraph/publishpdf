"""Two titles set level side by side under one picture head the boxes under it, so neither is the
picture's caption ("Foundation" | "Management System" under the sustainability report's photo, p24);
a single line under a picture is still its caption (app/render/elements.py, _captions_under).

Pure-function tests: no PDF, no database."""

from __future__ import annotations

from app.render.elements import Element, _captions_under

PHOTO = (250.0, 157.0, 545.0, 366.0)


def _t(id, box, text, size=12.0, bold=True) -> Element:
    return Element(id, "text", box, text=text, html=text, size=size, bold=bold, color="#ffffff",
                   safe=True, lines=1, meta={})


def test_two_level_titles_under_one_picture_are_no_caption():
    foundation = _t("f", (262, 373, 345, 391), "Foundation")
    management = _t("m", (411, 373, 520, 391), "Management System")
    texts = [foundation, management]
    assert _captions_under([PHOTO], texts, [], set(), 0.0, texts) == {}


def test_one_line_under_a_picture_is_its_caption():
    caption = _t("c", (300, 372, 480, 384), "Farmers at a demonstration plot", size=8.0, bold=False)
    texts = [caption]
    assert [e.id for e in _captions_under([PHOTO], texts, [], set(), 0.0, texts).get(0, [])] == ["c"]


def test_a_caption_beside_a_body_line_of_another_style_stays_a_caption():
    caption = _t("c", (300, 372, 480, 384), "Farmers at a demonstration plot", size=8.0, bold=False)
    other = _t("o", (560, 372, 700, 384), "Elsewhere on the page", size=10.0, bold=False)
    texts = [caption, other]
    assert [e.id for e in _captions_under([PHOTO], texts, [], set(), 0.0, texts).get(0, [])] == ["c"]

"""A caption is judged against its picture as the crop will show it (_trim): a pack shot whose box
runs a few points into the first line of its caption, a caption whose edge runs a few points under
the neighbouring photo's box, and a name pill set on a photo's foot are each that picture's
caption (an annual report's "Dermafique: …", "Fiama: …" and "Paddy crop"). A line set well inside a
picture, and a passage running on under the next picture, still are not."""
from __future__ import annotations

from app.render.elements import Element, _captions_under


def _t(i: str, box: tuple, text: str, lines: int = 1, size: float = 7.0, meta: dict | None = None) -> Element:
    return Element(i, "text", box, text=text, html=text, size=size, lines=lines, meta=meta or {})


def _caps(pictures: list[tuple], texts: list[Element]) -> dict[int, list[str]]:
    return {k: [c.id for c in cs] for k, cs in _captions_under(pictures, texts, [], set(), 22.0, texts).items()}


def test_box_running_into_the_first_line_of_its_caption():
    pack = (60, 511, 189, 587)
    cap = _t("c", (70, 581, 176, 607), "Dermafique: Science-backed skincare designed for Indian skin", lines=3)
    assert _caps([pack], [cap]) == {0: ["c"]}


def test_caption_clipping_the_neighbours_box_is_its_own_pictures():
    engage, fiama = (209, 522, 412, 582), (415, 528, 496, 579)
    cap = _t("c", (408, 581, 518, 609), "Fiama: Personal wash range with Japanese Hokkaido Milk", lines=3)
    assert _caps([engage, fiama], [cap]) == {1: ["c"]}


def test_name_pill_on_a_photos_foot():
    photo = (122, 534, 291, 626)
    pill = _t("c", (220, 611, 249, 620), "Paddy crop", size=5.0, meta={"bg": "#1f7a3a", "bg_box": (217, 610, 255, 620)})
    assert _caps([photo], [pill]) == {0: ["c"]}


def test_line_well_inside_a_picture_is_no_caption():
    photo = (0, 0, 200, 200)
    line = _t("c", (50, 100, 150, 110), "Inside the picture")
    assert _caps([photo], [line]) == {}


def test_passage_running_on_under_the_next_picture_is_no_caption():
    a, b = (40, 100, 200, 200), (210, 100, 370, 200)
    passage = _t("c", (60, 203, 330, 215), "A passage that runs on under both pictures of the row")
    assert _caps([a, b], [passage]) == {}

"""A label on a bar laid across a photo's top, inside the photo's box ("Sustainable crops like paddy"
on the photo of paddy), is that photo's own label: never the caption of the photo above it. A
caption bar under a photo, on the paper, still is."""
from __future__ import annotations

from app.render.elements import Element, _captions_under

COFFEE = (140, 553, 287, 662)     # its box as the caption step sees it: past its own foot label
PADDY = (87, 669, 286, 777)


def _bar(i: str, box: tuple, bar: tuple, text: str) -> Element:
    return Element(i, "text", box, text=text, html=text, size=4.4, lines=1, meta={"bg": "#2e7d32", "bg_box": bar})


def _caps(pictures, texts) -> dict[int, list[str]]:
    return {k: [c.id for c in cs] for k, cs in _captions_under(pictures, texts, [], set(), 22.0, texts).items()}


def test_ribbon_on_the_photo_below_is_no_caption_of_the_photo_above():
    ribbon = _bar("r", (179, 674, 244, 681), (163, 673, 265, 682), "Sustainable crops like paddy")
    assert _caps([COFFEE, PADDY], [ribbon]) == {}


def test_caption_bar_on_the_paper_under_a_photo_stays_its_caption():
    photo = (140, 553, 287, 651)
    cap = _bar("c", (179, 655, 244, 662), (163, 654, 265, 663), "Certified crops like coffee")
    assert _caps([photo], [cap]) == {0: ["c"]}

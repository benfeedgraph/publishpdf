"""A coloured panel behind a composed spread of pictures (photos with badges set over their edges,
names on ribbons laid on the photos: the annual report's "Developing Adjacencies" panel) is one
picture, its names laid on it as text. A panel that holds a passage, or pictures merely set side by
side, keeps its pieces."""
from __future__ import annotations

from app.render.elements import Element, _picture_panels

W, H = 595.0, 842.0
PANEL = ((43, 537, 536, 797), "#ccc7b3")


def _pic(i: str, box: tuple, caption: list | None = None) -> Element:
    return Element(i, "picture", box, meta={"caption": caption} if caption else {})


def _txt(i: str, box: tuple, text: str, lines: int = 1, bar: tuple | None = None) -> Element:
    meta = {"bg": "#2e7d32", "bg_box": bar} if bar else {}
    return Element(i, "text", box, text=text, html=text, size=4.4, lines=lines, meta=meta)


def _page(extra: list | None = None, badge: bool = True) -> list[Element]:
    coffee_cap = _txt("p6c1", (185, 652, 242, 660), "Certified crops like coffee", bar=(165, 651, 267, 661))
    out = [_txt("t1", (42, 489, 518, 530), "ITC is developing adjacencies in the Agri Business", lines=3),
           _pic("p6", (140, 553, 287, 651), [coffee_cap]),
           _pic("p10", (297, 553, 442, 651)),
           _txt("t9", (179, 674, 244, 681), "Sustainable crops like paddy", bar=(163, 673, 265, 682)),
           _pic("p9", (87, 682, 286, 777))]
    if badge:
        out.append(_pic("p14", (100, 718, 170, 801)))      # a badge laid over the paddy photo's corner
    return out + (extra or [])


def test_composed_panel_is_one_picture_with_its_names_on_it():
    out = _picture_panels(_page(), [PANEL], W, H)
    pics = [e for e in out if e.kind == "picture"]
    assert len(pics) == 1
    p = pics[0]
    assert p.bbox[0] <= 43 and p.bbox[2] >= 536 and p.bbox[3] >= 801
    assert sorted(lb.text for lb in p.meta["labels"]) == ["Certified crops like coffee", "Sustainable crops like paddy"]
    assert [e.id for e in out if e.kind == "text"] == ["t1"]        # the passage above the panel stays


def test_panel_holding_a_passage_keeps_its_pieces():
    passage = _txt("t5", (452, 600, 530, 640), "A passage of the page's own words set beside the photos", lines=4)
    out = _picture_panels(_page([passage]), [PANEL], W, H)
    assert len([e for e in out if e.kind == "picture"]) == 4


def test_pictures_merely_side_by_side_keep_their_pieces():
    out = _picture_panels(_page(badge=False), [PANEL], W, H)
    assert len([e for e in out if e.kind == "picture"]) == 3


def test_a_white_panel_is_no_such_panel():
    out = _picture_panels(_page(), [((43, 537, 536, 797), "#ffffff")], W, H)
    assert len([e for e in out if e.kind == "picture"]) == 4


def test_band_of_a_logo_on_its_tint_beside_its_photos_is_one_picture():
    # "Premium North Indian" under a brand's logo on the band's tint, the band's photos beside:
    # the band is one picture, its name laid on it (no crop cut through the tint at the logo's edge)
    name = _txt("p7c1", (70, 324, 151, 336), "Premium North Indian")
    band = [_pic("p7", (75, 252, 144, 320), [name]), _pic("p2", (166, 228, 521, 358))]
    out = _picture_panels(band, [((47, 226, 526, 361), "#c8ac59")], W, H)
    assert len(out) == 1 and out[0].bbox == (47, 226, 526, 361)
    assert [lb.text for lb in out[0].meta["labels"]] == ["Premium North Indian"]


def test_a_few_items_apart_on_a_panel_keep_their_pieces():
    # small pack shots with captions on a large tinted panel (a grid of products): items, not a spread
    items = [_pic(f"p{k}", (60 + 160 * k, 420, 140 + 160 * k, 480), [_txt(f"p{k}c1", (60 + 160 * k, 482, 140 + 160 * k, 500), "A pack")])
             for k in range(3)]
    out = _picture_panels(items, [((40, 400, 540, 620), "#e0dcf0")], W, H)
    assert len(out) == 3

"""Deck pages as printed, without losing what a reader needs: a card's own columns keep their order,
headings named by a frame drop one level only, a one-colour logo is a picture (never a plain shape),
a pale text box shows its words as text, cards never shrink the tiles and tables in them, and a
heading printed inside a panel's cut is still a heading of the page."""

from __future__ import annotations

import io

from PIL import Image, ImageDraw

from app.render import cutouts, site, site_v2
from app.v2 import pieces as pieces_mod

P = cutouts.Piece


def _png(im: Image.Image) -> bytes:
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _wordmark(colour=(20, 60, 160, 255)) -> Image.Image:
    """Letters of one colour on a see-through ground (a logo such as a brand's wordmark)."""
    im = Image.new("RGBA", (256, 96), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for k in range(9):
        x = 12 + k * 26
        d.rectangle((x, 20, x + 6, 76), fill=colour)
        d.rectangle((x, 20, x + 18, 26), fill=colour)
        d.rectangle((x, 46, x + 14, 52), fill=colour)
    return im


def _band() -> Image.Image:
    """One flat colour with a soft see-through edge (a bar behind a heading)."""
    im = Image.new("RGBA", (300, 60), (240, 140, 0, 0))
    px = im.load()
    for y in range(60):
        for x in range(300):
            edge = min(x, y, 299 - x, 59 - y)
            px[x, y] = (240, 140, 0, min(120, edge * 12))
    return im


def test_a_one_colour_logo_on_a_see_through_ground_is_a_picture_not_a_plain_shape():
    logo = _png(_wordmark())
    assert pieces_mod.cut_out(_wordmark())
    assert not pieces_mod._plain(logo, {}, "logo")
    assert not site_v2.plain_picture(logo)
    # a black wordmark (its letters the same colour as an empty ground read without its mask)
    assert not pieces_mod._plain(_png(_wordmark((0, 0, 0, 255))), {}, "black")
    # a band of one colour with a soft edge is still a plain shape
    band = _png(_band())
    assert pieces_mod._plain(band, {}, "band")
    assert not pieces_mod.cut_out(_band())
    flat = _png(Image.new("RGBA", (200, 50), (90, 90, 90, 255)))
    assert site_v2.plain_picture(flat)


def test_a_cards_own_columns_keep_their_reading_order():
    # a card with two columns of its own: goal A, its status and its tile; goal B beside it, its
    # status and its tile. Sorting by height alone would read A, B, A's status, B's status...
    boxes = {"photo": (0, 0, 400, 100),
             "goalA": (0, 110, 190, 140), "statusA": (0, 145, 190, 155), "tileA": (0, 160, 190, 220),
             "goalB": (210, 110, 400, 150), "statusB": (210, 155, 400, 165), "tileB": (210, 170, 400, 230)}
    reading = ["photo", "goalA", "statusA", "tileA", "goalB", "statusB", "tileB"]
    blocks = [{"id": i} for i in reading]
    got = [b["id"] for b in site_v2._column_order(blocks, lambda b: boxes[b["id"]])]
    assert got == reading
    # a block read before what is printed above it in its own column still moves up
    late = ["goalA", "photo", "statusA", "tileA", "goalB", "statusB", "tileB"]
    got = [b["id"] for b in site_v2._column_order([{"id": i} for i in late], lambda b: boxes[b["id"]])]
    assert got.index("photo") < got.index("goalA") and got.index("goalA") < got.index("statusA")
    assert got.index("tileA") < got.index("goalB")


def test_cards_whose_cuts_would_shrink_are_read_down_the_column():
    # two printed pages' columns side by side (a spread): each column's tiles are a cut nearly its
    # column's width; as two cards, each tile would show at about half its size
    tiles = {"id": "t", "cutout": {"w": 508.0, "share": 85.4}}
    assert site_v2._cards_shrink_cuts([{"b": tiles}], 1009.0)
    # a deck's three panels, each its card's whole width: the row keeps its cards
    panel = {"id": "p", "cutout": {"w": 280.0, "share": 29.2}}
    assert not site_v2._cards_shrink_cuts([{"b": panel}], 860.0)
    # pictures (no cut) never stop a row of cards
    assert not site_v2._cards_shrink_cuts([{"b": {"id": "logo"}}], 1000.0)


def test_a_pale_text_box_shows_its_words_as_text():
    card = Image.new("RGBA", (400, 160), (225, 235, 248, 255))
    images = {"images/box.png": _png(card)}
    box = P("p1-i1", "image", (600, 100, 900, 200), {"xref": 9, "file": "images/box.png"})
    lines = [P(f"p1-t{k}", "text", (610, 110 + 22 * k, 880, 126 + 22 * k), {"text": "Marketing command centres operational in two cities"})
             for k in range(3)]
    para = {"id": "s1b2", "type": "paragraph", "ids": [p.id for p in lines], "source": {"page": 1},
            "runs": [{"t": "Marketing command centres operational in two cities"}]}
    img = {"id": "s1b1", "type": "image", "image_kind": "other_image", "ids": ["p1-i1"], "source": {"page": 1}}
    page = [box, *lines]
    assert site_v2._text_card(img, page, [img, para], images)
    # a short label on the card (a tag, a step's name) keeps the card cut as printed
    short = {**para, "runs": [{"t": "Step one"}]}
    assert not site_v2._text_card(img, page, [img, short], images)
    # a photo under words is no text box
    photo = Image.effect_noise((400, 160), 90).convert("RGBA")
    assert not site_v2._text_card(img, page, [img, para], {"images/box.png": _png(photo)})


def test_two_headings_naming_one_row_of_cards_drop_it_one_level_only():
    from tests.test_v2_deck_cards import _doc, _head, _img, _pic, _txt  # noqa: PLC0415
    frame = P("p1-d1", "drawing", (20, 80, 940, 500), {"stroke": "#000000"})
    a, b = _txt("p1-t2", (40, 90, 300, 110), "Strategy Refresh"), _txt("p1-t3", (40, 115, 300, 135), "Pivot")
    heads = [_txt(f"p1-t{k}", (40 + (k - 4) * 300, 200, 200 + (k - 4) * 300, 220), f"Card {k}") for k in (4, 5, 6)]
    pics = [_pic(f"p1-i{k}", (40 + (k - 4) * 300, 230, 280 + (k - 4) * 300, 400)) for k in (4, 5, 6)]
    blocks = [_head("s1b1", a.id, "Strategy Refresh"), _head("s1b2", b.id, "Pivot")]
    for k in range(3):
        blocks += [_head(f"s1b{3 + 2 * k}", heads[k].id, f"Card {k}"), _img(f"s1b{4 + 2 * k}", [pics[k]])]
    doc = _doc(blocks)
    site_v2.card_groups(doc, {1: [frame, a, b, *heads, *pics]}, {})
    levels = {bl["id"]: bl.get("level") for bl in doc["sections"][0]["blocks"] if bl["type"] == "heading"}
    named = [levels[f"s1b{3 + 2 * k}"] for k in range(3)]
    assert named == [3, 3, 3], levels       # (not 4: the second heading in the frame names them again)


def test_a_heading_printed_inside_a_panels_cut_is_a_heading_of_the_page():
    unit = {"id": "s1b3", "type": "image",
            "_cut_headings": [{"id": "s1b2", "type": "heading", "level": 2, "runs": [{"t": "Building the New Core"}]}],
            "cutout": {"svg": "<svg></svg>", "share": 30, "w": 280, "h": 400, "page": 1, "bbox": "0,0,1,1",
                       "title": "Building the New Core", "alt": "Building the New Core"}}
    html = str(site._ENV.get_template("_document.html").module.v2_unit(unit, {}, 2))
    assert '<h3 class="v2-h sr-only">Building the New Core</h3>' in html


def test_every_heading_printed_inside_a_cut_stays_a_heading():
    heads = [{"id": f"s1b{k}", "type": "heading", "level": 2, "runs": [{"t": name}]}
             for k, name in ((2, "Branded Packaged Foods"), (3, "Personal Care Products"))]
    unit = {"id": "s1b4", "type": "image", "_cut_headings": heads,
            "cutout": {"svg": "<svg></svg>", "share": 98, "w": 940, "h": 230, "page": 1, "bbox": "0,0,1,1",
                       "title": "ITC FMCG", "alt": "ITC FMCG"}}
    html = str(site._ENV.get_template("_document.html").module.v2_unit(unit, {}, 1))
    assert '<h2 class="v2-h sr-only">Branded Packaged Foods</h2>' in html
    assert '<h2 class="v2-h sr-only">Personal Care Products</h2>' in html
    assert html.index("Branded Packaged Foods") < html.index("Personal Care Products") < html.index("<figure")
    md = site_v2._md_block({"id": "s1b4", "type": "image", "files": [{"alt": "ITC FMCG", "file": "a.png"}], "alt": "ITC FMCG",
                            "caption": [], "overlay": [], "_cut_headings": heads}, {}, "/")
    assert md[:4] == ["### Branded Packaged Foods", "", "### Personal Care Products", ""], md


def test_a_lone_picture_in_a_picture_card_fills_its_card():
    # (photos printed the same size in a row are shown the same size, whatever their pixel sizes)
    assert ".v2-card-fig .v2-img:not(.v2-img-many)>img{width:min(100%,var(--pw,100%))" in site_v2.V2_CSS

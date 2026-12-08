"""A row of logos printed as one band — the brands' picture files and the logos drawn as shapes among
them — is cut as-is, every drawn logo inside the cut (a row of picture files would show holes where the
drawn logos are); a drawn logo the label gave a block printed away from the row is the row's."""

from __future__ import annotations

from app.render import cutouts, site_v2

P = cutouts.Piece


def _doc(blocks: list[dict], page=(595.0, 842.0), hf=()) -> dict:
    return {"pages": [{"page": 1, "width": page[0], "height": page[1], "header_footer_ids": list(hf)}],
            "sections": [{"id": "s1", "heading_ids": ["p1-t1"], "blocks": blocks}], "figures": {}}


def _blk(bid, typ, ids, **kw):
    return {"id": bid, "type": typ, "ids": ids, "source": {"page": 1, "bbox": [0, 0, 1, 1]}, **kw}


def _pic(pid, box):
    return P(pid, "image", box, {"xref": 1})


def _txt(pid, box, text):
    return P(pid, "text", box, {"text": text})


# ------------------------------------------------------------------ a row of logos with logos drawn as shapes

def _logo_page(drawn: bool = True):
    """Signature cuisine brands: two rows of logos the labels split into two blocks; one brand's logo
    drawn as shapes (nobody's), another's drawn logo given by the label to the photo below."""
    pics = [_pic("p1-i1", (60, 550, 130, 575)), _pic("p1-i2", (145, 552, 200, 580)), _pic("p1-i3", (380, 555, 465, 578)),
            _pic("p1-i4", (480, 556, 530, 576)), _pic("p1-i5", (215, 590, 310, 650))]
    row2 = [_pic("p1-i6", (280, 550, 315, 590)), _pic("p1-i7", (305, 598, 365, 636))]
    shapes = [P("p1-d1", "drawing", (100, 600, 137, 622), {"fill": "#cd572d"}), P("p1-d2", "drawing", (100, 623, 137, 625), {"fill": "#684d57"}),
              P("p1-d3", "drawing", (334, 558, 364, 577), {"fill": "#2e1818"})] if drawn else []
    photo = _pic("p1-i8", (30, 680, 257, 790))
    pieces = [_txt("p1-t1", (40, 40, 400, 60), "Hotels"), _txt("p1-t2", (168, 523, 422, 539), "Food & Beverage Brands")] \
        + pics + row2 + shapes + [_txt("p1-t3", (149, 660, 429, 676), "Responsible Luxury"), photo,
                                  _txt("p1-t4", (275, 700, 527, 715), "Awarded at the travel awards")]
    blocks = [_blk("s1b1", "heading", ["p1-t2"], level=2),
              _blk("s1b2", "image", [p.id for p in pics], image_kind="logo"),
              _blk("s1b3", "image", [p.id for p in row2], image_kind="logo"),
              _blk("s1b4", "heading", ["p1-t3"], level=2),
              _blk("s1b5", "image", ["p1-i8"] + (["p1-d3"] if drawn else []), image_kind="photo"),
              _blk("s1b6", "paragraph", ["p1-t4"], role="paragraph")]
    return pieces, blocks


def test_a_row_of_logos_with_logos_drawn_as_shapes_is_one_cut_with_them():
    pieces, blocks = _logo_page()
    units: dict = {}
    site_v2.plan_collages(_doc(blocks), {1: pieces}, units, set())
    assert list(units) == ["s1b2"] and units["s1b2"]["region"] == "logos"
    assert [b.get("taken_into") for b in blocks] == [None, None, "s1b2", None, None, None]
    own = {p.id for p in units["s1b2"]["own"]}
    assert {"p1-d1", "p1-d2", "p1-d3", "p1-i6", "p1-i7"} <= own and "p1-i8" not in own
    # (the drawn logo the label gave the photo is the row's now, shown once)
    assert blocks[4]["ids"] == ["p1-i8"]


def test_a_row_of_logos_with_no_drawn_logo_is_no_logo_row():
    pieces, blocks = _logo_page(drawn=False)
    assert site_v2._logo_rows(blocks, pieces, 595.0 * 842.0) == []
    units: dict = {}
    site_v2.plan_collages(_doc(blocks), {1: pieces}, units, set())
    assert all(u["region"] != "logos" for u in units.values())

"""A tiles block cut as a panel leaves its stray lines out of its cut (site_v2._stray_words: a line of another
tile the labels gave it): each is still shown, never lost. The ITC sustainability report's p25 as Google read
it: the right-hand rainwater tile's "Achieved" tag was given to a left-hand tile, the left-hand tiles were cut
as a panel, the right-hand ones were not, and the word was on no web page (publishing blocked)."""

from __future__ import annotations

import json
from pathlib import Path

from app.render import cutouts, site_v2

FIXTURE = Path(__file__).parent / "fixtures" / "v2" / "sust_p25_stray.json"


def _planned():
    data = json.loads(FIXTURE.read_text())
    doc = data["doc"]
    pp = cutouts.page_pieces([data["page"]])
    return doc, pp, site_v2.plan_units(doc, pp)


def _shown(doc: dict, units: dict) -> set[str]:
    """The words a reader gets: those a cut shows (its own, and the others in its area not taken out of
    it) and those of the blocks shown as themselves (not cut)."""
    out = set()
    for u in units.values():
        area = cutouts.area_of(u["own"], (0, 0, 1e9, 1e9))
        gone = set(u["content"]) | {p.id for p in u["others"]} | set(u["hidden"])
        out |= {p.id for p in u["own"] if p.kind == "text"}
        out |= {p.id for p in u["pieces"] if p.kind == "text" and cutouts._inside(p.bbox, area) and p.id not in gone}
    for s in doc["sections"]:
        for b in s["blocks"]:
            if b["id"] not in units and b.get("taken_into") not in units:
                out |= set(b.get("ids") or [])
    return out


def test_a_tiles_stray_line_its_cut_leaves_out_shows_with_the_tiles_it_is_printed_among():
    doc, _pp, units = _planned()
    blocks = {b["id"]: b for s in doc["sections"] for b in s["blocks"]}
    # (the left-hand tiles are cut as a panel; the right-hand tile's tag is theirs, printed across the spread)
    assert "s15b471" in units and "p25-t1" in blocks["s15b471"]["ids"]
    words = {i for b in blocks.values() for i in b.get("ids") or [] if "-t" in i}
    assert words - _shown(doc, units) == set()
    # (shown where it is printed: with the right-hand tiles, a tile of its own after their tile nearest it)
    home = [(b["id"], k) for b in blocks.values() if b["id"] not in units and not b.get("taken_into")
            for k, t in enumerate(b.get("tiles") or []) if (t.get("label") or {}).get("ids") == ["p25-t1"]]
    assert home == [("s15b483", 7)]
    assert blocks["s15b483"]["tiles"][7]["label"]["runs"] == [{"t": "Achieved", "b": True}]
    # (the other blocks' stray lines printed inside the left-hand cut show there, once: never again as text)
    assert not any(b.get("far_text") for b in blocks.values())


def _word(i: str, text: str, box, bold=False) -> cutouts.Piece:
    return cutouts.Piece(i, "text", tuple(box), {"id": i, "text": text, "bbox": list(box), "bold": bold})


def test_a_stray_line_inside_a_panel_cut_before_its_own_block_shows_in_that_panel():
    # (the right-hand panel was cut first: the stray, then the left-hand block's word, was taken out of it)
    w = _word("p1-t9", "Achieved", (657, 364, 693, 373))
    a, b = _word("p1-t1", "50%", (60, 364, 90, 380)), _word("p1-t2", "5X", (706, 380, 726, 397))
    left = {"id": "L", "type": "kpi_tiles", "ids": ["p1-t1", "p1-t9"], "source": {"page": 1}}
    right = {"id": "R", "type": "kpi_tiles", "ids": ["p1-t2"], "source": {"page": 1}}
    pp = {1: [w, a, b]}
    units = {"R": {"page": 1, "own": [b, cutouts.Piece("p1-d1", "drawing", (646, 300, 1150, 600), {})],
                   "others": [w], "pieces": pp[1], "content": {"p1-t9", "p1-t1"}, "hidden": set()},
             "L": {"page": 1, "own": [a], "others": [], "pieces": pp[1], "content": {"p1-t2"}, "hidden": set()}}
    site_v2.show_strays([right, left], pp, units, {"L": {"p1-t9"}}, {}, [{"page": 1, "width": 1200, "height": 660}])
    assert "p1-t9" not in units["R"]["content"] and w not in units["R"]["others"]
    assert "far_text" not in left and right["ids"] == ["p1-t2"]


def test_a_stray_line_no_cut_holds_and_no_tiles_show_is_text_beside_its_own_cut():
    # (the tiles it is printed among are cut, their cut doesn't reach it: beside its own block's cut, as text,
    # its figure as that figure)
    w = _word("p1-t9", "2030", (657, 364, 693, 373), bold=True)
    a, b = _word("p1-t1", "50%", (60, 364, 90, 380)), _word("p1-t2", "5X", (706, 380, 726, 397))
    left = {"id": "L", "type": "kpi_tiles", "ids": ["p1-t1", "p1-t9"], "source": {"page": 1}}
    right = {"id": "R", "type": "kpi_tiles", "ids": ["p1-t2"], "source": {"page": 1}}
    pp = {1: [w, a, b]}
    units = {"R": {"page": 1, "own": [b], "others": [w], "pieces": pp[1], "content": {"p1-t9"}, "hidden": set()},
             "L": {"page": 1, "own": [a], "others": [], "pieces": pp[1], "content": {"p1-t2"}, "hidden": set()}}
    figures = {"p1f7": {"raw": "2030", "kind": "year", "source": {"page": 1, "bbox": [658, 365, 692, 372]}}}
    site_v2.show_strays([left, right], pp, units, {"L": {"p1-t9"}}, figures, [{"page": 1, "width": 1200, "height": 660}])
    assert left["far_text"] == {"before": [], "after": [[{"f": "p1f7", "b": True}]]}
    assert "p1-t9" in units["R"]["content"]


def test_a_page_background_or_plain_photo_does_not_claim_a_stray_word_printed_outside_the_panel():
    w = _word("w", "Checked", (650, 360, 690, 373), bold=True)
    a = _word("a", "50%", (60, 364, 90, 380))
    b = _word("b", "200", (706, 380, 726, 397))
    ground = cutouts.Piece("ground", "drawing", (0, 0, 1200, 660), {"fill": True})
    photo = cutouts.Piece("photo", "image", (640, 310, 740, 400), {"file": "photo.png"})
    left = {"id": "L", "type": "kpi_tiles", "ids": ["a", "w"], "source": {"page": 1}}
    right = {"id": "R", "type": "kpi_tiles", "ids": ["b"], "source": {"page": 1},
             "tiles": [{"label": {"ids": ["b"]}}]}
    other = {"id": "Photo", "type": "image", "source": {"page": 1}, "ids": ["photo"]}
    pieces = {1: [w, a, b, ground, photo]}
    units = {"L": {"page": 1, "own": [a, ground], "others": [], "content": set(), "hidden": set()},
             "Photo": {"page": 1, "own": [photo], "others": [], "content": set(), "hidden": set()}}
    site_v2.show_strays([left, right, other], pieces, units, {"L": {"w"}}, {},
                        [{"page": 1, "width": 1200, "height": 660}])
    assert [tile["label"]["ids"] for tile in right["tiles"]] == [["b"], ["w"]]

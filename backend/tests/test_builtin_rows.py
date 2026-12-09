"""The built-in layout reads pictures that stand side by side as one row, left to right, even when
their tops (or their titles) are set a little apart; pictures one above another stay in rows."""

from __future__ import annotations

from app.render import web_layout
from app.render.elements import Element


def _titled(pid: str, box: tuple, title: str, ty: float) -> Element:
    p = Element(pid, "picture", box)
    p.meta["title"] = Element(f"{pid}t", "text", (box[0], ty, box[0] + 80, ty + 10), text=title, size=10)
    return p


def test_a_row_of_titled_pictures_set_unevenly_reads_left_to_right():
    """A product row: "Personal Care" is set 8 pt higher over a taller pack than "Foods" beside
    it; the row still reads Foods, Personal Care, Education."""
    foods = _titled("p1", (40, 100, 200, 180), "Foods", 86)
    care = _titled("p2", (220, 92, 330, 200), "Personal Care", 78)
    edu = _titled("p3", (350, 102, 520, 170), "Education & Stationery", 88)
    assert [p.id for p in sorted([foods, care, edu], key=web_layout._reading)][0] == "p2"     # the old 6 pt rows
    assert [p.id for p in web_layout._in_rows([care, edu, foods])] == ["p1", "p2", "p3"]


def test_pictures_one_above_another_keep_their_rows():
    top_l = Element("a", "picture", (40, 100, 200, 180))
    top_r = Element("b", "picture", (220, 104, 400, 176))
    low_l = Element("c", "picture", (40, 200, 200, 280))
    low_r = Element("d", "picture", (220, 196, 400, 290))
    assert [p.id for p in web_layout._in_rows([low_r, top_r, low_l, top_l])] == ["a", "b", "c", "d"]


def test_the_built_in_layout_shows_such_a_row_in_the_pdfs_order():
    foods = _titled("p1", (40, 100, 200, 180), "Foods", 86)
    care = _titled("p2", (220, 92, 330, 200), "Personal Care", 78)
    edu = _titled("p3", (350, 102, 520, 170), "Education & Stationery", 88)
    secs, _ = web_layout.auto_layout([care, foods, edu])
    pics = [it["picture"] for s in secs if s["type"] == "gallery" for it in s["items"]]
    assert pics == ["p1", "p2", "p3"]


def test_a_tall_picture_beside_two_rows_does_not_merge_them():
    """A collage: two pictures stacked at the left, a tall one in the middle, two stacked at the
    right. The upper row reads before the lower one; the lower-left picture never comes first."""
    ul = Element("ul", "picture", (18, 119, 381, 215))
    ll = Element("ll", "picture", (17, 233, 368, 311))
    mid = Element("mid", "picture", (382, 115, 598, 304))
    ur = Element("ur", "picture", (605, 124, 943, 205))
    lr = Element("lr", "picture", (605, 228, 947, 300))
    assert [p.id for p in web_layout._in_rows([ll, lr, mid, ur, ul])] == ["ul", "mid", "ur", "ll", "lr"]


def test_columns_whose_rows_line_up_read_across_others_column_by_column():
    """A grid of photos (two rows of three, the rows level across the columns) reads row by row; a
    column of stacked strips beside a column of photos and banners reads one column, then the
    other — reading across would interleave them."""
    grid = [[Element(f"r{r}c{c}", "picture", (40 + 200 * c, 100 + 150 * r + 3 * c, 220 + 200 * c, 230 + 150 * r))
             for r in range(2)] for c in range(3)]
    assert [p.id for p in web_layout._pictures_in_order(grid)] == ["r0c0", "r0c1", "r0c2", "r1c0", "r1c1", "r1c2"]
    left = [Element("l1", "picture", (55, 109, 397, 178)), Element("l2", "picture", (54, 179, 396, 214)),
            Element("l3", "picture", (53, 220, 396, 257)), Element("l4", "picture", (33, 313, 481, 502))]
    right = [Element("r1", "picture", (511, 95, 879, 128)), Element("r2", "picture", (528, 129, 622, 263)),
             Element("r3", "picture", (626, 131, 710, 265)), Element("r4", "picture", (566, 271, 908, 308)),
             Element("r5", "picture", (504, 353, 814, 448))]
    assert [p.id for p in web_layout._pictures_in_order([left, right])] == \
        ["l1", "l2", "l3", "l4", "r1", "r2", "r3", "r4", "r5"]


def _card(pid: str, box: tuple, words: str) -> Element:
    p = Element(pid, "picture", box)
    p.meta["labels"] = [Element(f"{pid}l", "text", (box[0] + 90, box[1] + 20, box[2] - 20, box[1] + 40), text=words, size=12)]
    return p


def test_a_photo_beside_a_column_of_cards_stays_beside_it():
    """A photo on the left, four framed cards with their words on them stacked on the right: the
    photo beside its column of cards (a picture beside its stack), never one gallery of five."""
    photo = Element("p1", "picture", (9, 70, 568, 456))
    cards = [_card(f"p{k + 2}", (569, y, 950, y + 85), f"Card {k + 1} words") for k, y in enumerate((86, 177, 274, 368))]
    secs, _ = web_layout.auto_layout([photo] + cards)
    assert [s["type"] for s in secs] == ["media"]
    media = secs[0]
    assert media["picture"] == "p1" and media["side"] == "left"
    assert [s["picture"] for s in media["body"] if s["type"] == "picture"] == ["p2", "p3", "p4", "p5"]
    # side by side in a row (no stack) they stay a gallery
    row = [_card(f"q{k}", (20 + 230 * k, 100, 230 * k + 230, 200), f"Card {k} words") for k in range(4)]
    secs, _ = web_layout.auto_layout(row)
    assert [s["type"] for s in secs] == ["gallery"]

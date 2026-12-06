"""Round 11 (dk11c): a captioned pack set a little lower than its row's other packs, level with each
of them, is read in its place in that row (CMD p28: "Sunfeast A2 Cow Milk Biscuits")."""
from app.render import ai_layout
from app.render.elements import Element


def _t(i, bbox, text):
    return Element(i, "text", bbox, text=text, html=text, size=14.0)


def _row(boxes):
    caps = {k: _t(f"p{k}c1", (0, 0, 1, 1), f"Pack {k}") for k in boxes}
    pics = {f"p{k}": Element(f"p{k}", "picture", b, meta={"caption": [caps[k]]}) for k, b in boxes.items()}
    by_id = {**pics, **{c.id: c for c in caps.values()}}
    secs = [{"type": "picture", "picture": f"p{k}", "caption": []} for k in boxes]
    return [[it["picture"] for it in s["items"]] for s in ai_layout.caption_rows(secs, by_id)]


def test_a_flat_pack_set_lower_on_its_row_is_read_in_its_place():
    # CMD p28's second row: noodles, biscuits, a flat biscuit pack set lower, chips
    boxes = {1: (44, 304, 154, 422), 2: (170, 295, 406, 434), 3: (479, 334, 636, 406), 4: (723, 297, 906, 440)}
    assert _row(boxes) == [["p1", "p2", "p3", "p4"]]


def test_a_picture_level_with_only_part_of_a_row_starts_the_next_row():
    # a tall picture beside two rows of small ones: the second small row is level with the tall one
    # but not with the small one over it, so it stays a row of its own
    boxes = {1: (40, 100, 200, 400), 2: (240, 100, 400, 180), 3: (240, 300, 400, 380)}
    assert _row(boxes) == [["p1", "p2"], ["p3"]]
    # two rows of pictures one under another stay two rows
    boxes = {1: (40, 100, 200, 200), 2: (240, 100, 400, 200), 3: (40, 230, 200, 330), 4: (240, 240, 400, 330)}
    assert _row(boxes) == [["p1", "p2"], ["p3", "p4"]]

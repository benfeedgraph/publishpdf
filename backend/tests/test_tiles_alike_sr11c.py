"""Round 11 (sr11c): a grid of tiles alike (one size, one colour), each with its label in white: a tile
whose label is a single short line ("Digital", "Sustainability 2.0") is that label's bar like its
peers' tiles, though a one-line label is too short for the tile to pass as a bar of its own
(app/render/elements.py _alike_bar). Pure-function tests: no PDF."""

from __future__ import annotations

from app.render import elements as E

PURPLE = "#6a317f"
TILES = [((57, 362, 213, 432), PURPLE), ((224, 362, 379, 432), PURPLE),
         ((57, 479, 213, 549), PURPLE), ((224, 479, 379, 549), PURPLE)]


def _blk(bb):
    return {"bbox": bb}


def test_a_one_line_label_on_a_tile_like_its_peers_is_on_its_bar():
    two_lines = (68, 371, 152, 397)              # "Multiple Drivers / of Growth"
    one_line = (235, 488, 268, 500)              # "Digital"
    blocks = [_blk(two_lines), _blk(one_line)]
    assert E._panel_for(two_lines, TILES) == TILES[0]
    assert E._panel_for(one_line, TILES) is None             # too short for the tile alone
    bars = [E._panel_for(two_lines, TILES)]
    assert E._alike_bar(one_line, TILES, bars, blocks) == TILES[3]


def test_no_peer_or_another_text_on_the_tile_leaves_it_plain():
    one_line = (235, 488, 268, 500)
    # no bar like it on the page
    assert E._alike_bar(one_line, TILES, [], [_blk(one_line)]) is None
    # a peer of another colour
    assert E._alike_bar(one_line, TILES, [((57, 362, 213, 432), "#00a361")], [_blk(one_line)]) is None
    # the tile holds a passage too: a card, not a label's tile
    bars = [TILES[0]]
    blocks = [_blk(one_line), _blk((235, 510, 370, 540))]
    assert E._alike_bar(one_line, TILES, bars, blocks) is None

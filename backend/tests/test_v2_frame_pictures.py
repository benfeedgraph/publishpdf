"""A frame the PDF draws round each photo of a row (one picture file, a plate or a ring, placed once per
photo) is shown with every photo it holds, not only with the one photo a label gave a copy to."""

from __future__ import annotations

from app.render import cutouts, site_v2

P = cutouts.Piece


def _row(frames=4):
    ring = {"xref": 277, "file": "images/x277.png"}
    pieces, blocks = [], []
    for k in range(4):
        x = 30 + 220 * k
        f = P(f"p1-i{2 * k + 1}", "image", (x, 310, x + 214, 524), {**ring, "covered_copy": k != 2})
        q = P(f"p1-i{2 * k + 2}", "image", (x + 23, 334, x + 186, 497), {"xref": 300 + k, "file": f"images/x{300 + k}.jpeg"})
        pieces += ([f] if k < frames else []) + [q]
        own = [f, q] if k == 2 and k < frames else [q]
        blocks.append({"id": f"s1b{k + 1}", "type": "image", "image_kind": "photo", "ids": [p.id for p in own],
                       "source": {"page": 1, "bbox": list(own[0].bbox)},
                       "files": [{"file": p.data["file"], "key": p.data["file"], "alt": "", "bbox": list(p.bbox)} for p in own]})
    return {"sections": [{"id": "s1", "blocks": blocks}]}, {1: pieces}


def test_each_photo_of_a_row_is_shown_in_its_frame():
    doc, pp = _row()
    site_v2.frame_pictures(doc, pp, {"images/x277.png": b"png"})
    blocks = doc["sections"][0]["blocks"]
    for b in blocks:
        assert [f["key"] for f in b["files"]][0] == "images/x277.png" and len(b["files"]) == 2
    # (the frame first, under its photo)
    assert blocks[0]["files"][0]["bbox"] == [30, 310, 244, 524]


def test_a_picture_round_one_photo_only_is_no_row_of_frames():
    doc, pp = _row(frames=1)
    site_v2.frame_pictures(doc, pp, {"images/x277.png": b"png"})
    assert all(len(b["files"]) == 1 for b in doc["sections"][0]["blocks"])


def test_a_frame_whose_file_the_bundle_lacks_is_left_out():
    doc, pp = _row()
    site_v2.frame_pictures(doc, pp, {})
    assert [len(b["files"]) for b in doc["sections"][0]["blocks"]] == [1, 1, 2, 1]

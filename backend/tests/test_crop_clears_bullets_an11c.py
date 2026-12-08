"""A photo whose box reaches under the drawn bullets of a list set beside it (the annual report's
paddy photo beside "Maize: … / Paddy: … / Fruits & Vegetables: …"): its crop stops short of the
bullets, so they never show as specks on the photo's edge. Each point reaches back to its bullet."""
from __future__ import annotations

import pymupdf

from app.render.elements import page_elements

PHOTO = (122, 534, 291, 626)


def _page() -> pymupdf.Page:
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 80), False)
    for x in range(120):
        for y in range(80):
            pix.set_pixel(x, y, ((x * 7) % 256, (y * 11) % 256, ((x + y) * 5) % 256))
    p.insert_image(pymupdf.Rect(*PHOTO), pixmap=pix)
    for k, line in enumerate(["Maize: Growing high-starch maize for ethanol manufacturing",
                              "Paddy: EU food quality-compliant fine grade rice for export",
                              "Fruits: Production of tomato with optimum ripening"]):
        y = 548 + 16 * k
        p.draw_rect(pymupdf.Rect(276, y - 5, 280, y - 1), color=None, fill=(0.14, 0.49, 0.27))
        p.insert_text((283, y), line, fontname="helv", fontsize=8)
    return p


def test_crop_stops_short_of_the_bullets():
    els = page_elements(_page(), {"figures": {}, "sections": []}, 1, [])
    pics = [e for e in els if e.kind == "picture"]
    assert pics, [(e.kind, e.bbox) for e in els]
    assert all(e.bbox[2] < 276 for e in pics if e.bbox[0] < 200), [e.bbox for e in pics]
    points = [e for e in els if e.kind == "text" and e.meta.get("mark_box")]
    assert points and all(e.meta["mark_box"][0] >= 275 for e in points)

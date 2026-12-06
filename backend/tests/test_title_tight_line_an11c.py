"""A page title set large with the first line of its intro tight under it (the line's middle inside
the title's box, which reaches down to the title's descent): the title's words are the title's
alone. The intro's first line was taken into the title as a tiny second line ("Agri Business:
Expanding to New Horizons" over "To create future-forward categories, …" at a third of its size)."""
from __future__ import annotations

import pymupdf

from app.render.elements import page_elements

TITLE = "Agri Business: Expanding to New Horizons"


def _page() -> pymupdf.Page:
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    p.insert_text((42, 112.1), TITLE, fontname="helv", fontsize=22)
    p.insert_text((46, 128.2), "To create future-forward categories, the business is going beyond", fontname="helv", fontsize=8)
    p.insert_text((46, 139.2), "commodities to create higher value-addition crops.", fontname="helv", fontsize=8)
    return p


def test_title_holds_only_its_own_words():
    els = page_elements(_page(), {"figures": {}, "sections": []}, 1, [])
    title = [e for e in els if e.kind == "text" and TITLE in e.text]
    assert title, [e.text for e in els]
    assert all("To create" not in e.html for e in title), [e.html for e in title]
    assert any("To create" in e.html for e in els if e not in title)

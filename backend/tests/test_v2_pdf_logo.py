"""The site header's logo for a v2 report: the workspace's uploaded logo when it has one; otherwise
the logo the PDF itself carries (a picture labelled a logo standing alone at the top of its page, or
the same picture set at the top of page after page); with neither, the company's name as text."""

from __future__ import annotations

import io

from app.render import site_v2
from app.render import theme as theming

THEME = theming.validate({})
BASE = "fy2026/annual-report/"
W, H = 612.0, 792.0


def _png(colour=(30, 60, 140), size=(60, 60), noise=True) -> bytes:
    from PIL import Image
    im = Image.new("RGB", size, colour)
    if noise:
        import random
        rnd = random.Random(5)
        px = im.load()
        for x in range(size[0]):
            for y in range(size[1]):
                v = rnd.randint(0, 255)
                px[x, y] = (v, 255 - v, (v * 3) % 255)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _meta(pages: int) -> dict:
    return {"company": "Sample Co", "report_type": "annual_report", "fiscal_year": 2026, "period": "fy",
            "period_label": "FY2026", "currency": "INR", "reporting_unit": "crore",
            "source_pdf": {"sha256": "6" * 64, "page_count": pages}, "extraction": {}, "version": 1}


def _para(n: int, text: str) -> dict:
    return {"type": "paragraph", "role": "paragraph", "runs": [{"t": text}], "ids": [f"p{n}-t9"],
            "source": {"page": n, "bbox": [60, 300, 500, 320]}}


def _picture(n: int, kind: str, file: str, bbox: list, caption: str = "") -> dict:
    b = {"type": "image", "image_kind": kind, "ids": [f"p{n}-i1"], "alt": "",
         "images": [{"id": f"p{n}-i1", "file": file, "bbox": bbox, "xref": 7}],
         "source": {"page": n, "bbox": bbox}}
    if caption:
        b["caption"] = {"ids": [f"p{n}-t8"], "runs": [{"t": caption}]}
    return b


def _doc(pages: int, blocks_by_page: dict[int, list[dict]]) -> dict:
    return {"schema_version": "2.0", "metadata": _meta(pages), "figures": {},
            "pages": [{"page": n, "width": W, "height": H} for n in range(1, pages + 1)],
            "sections": [{"id": "s1", "heading": [{"t": "Results"}], "pages": list(range(1, pages + 1)),
                          "blocks": [b for n in range(1, pages + 1)
                                     for b in [_para(n, f"Words of page {n}."), *blocks_by_page.get(n, [])]]}]}


def _labelled(pages: int, images_by_page: dict[int, list[dict]]) -> list[dict]:
    """Labelled pages carrying their pieces, as the extract stage keeps them."""
    return [{"page": n, "width": W, "height": H, "blocks": [],
             "pieces": {"text": [], "drawings": [], "images": images_by_page.get(n, [])}}
            for n in range(1, pages + 1)]


def _header(files: dict) -> str:
    page = files[BASE + "index.html"].decode()
    start = page.index('<header class="site-header">')
    return page[start:page.index("</header>", start)]


def test_a_picture_labelled_a_logo_at_the_top_of_its_page_heads_the_site():
    logo = _png()
    doc = _doc(2, {1: [_picture(1, "logo", "images/x41.png", [279, 32, 332, 81], caption="Sample Co")]})
    assert site_v2.pdf_logo(doc) == {"key": "images/x41.png", "xref": 7}
    files = site_v2.render_report_v2(doc, theme=THEME, images={"images/x41.png": logo})
    head = _header(files)
    assert f'<img src="__PPDF_ORIGIN__/{BASE}images/x41.png"' in head
    assert files[BASE + "images/x41.png"] == logo
    # the theme's "show the company's name" still adds the name beside it
    assert 'class="brand-name">Sample Co<' in head


def test_the_same_picture_at_the_top_of_many_pages_heads_the_site_though_no_block_holds_it():
    mark = _png((120, 20, 20))
    # a running mark: the pages' furniture, in no block (labelled header_footer), on four pages
    pieces = _labelled(4, {n: [{"id": f"p{n}-i2", "bbox": [40, 20, 110, 50], "file": f"images/x{50 + n}.png",
                                "sha1": "same-picture", "xref": 50 + n}] for n in range(1, 5)})
    doc = _doc(4, {})
    found = site_v2.pdf_logo(doc, pieces)
    assert found and found["key"].startswith("images/x5")
    files = site_v2.render_report_v2(doc, theme=THEME, pieces=pieces, images={found["key"]: mark})
    assert f'<img src="__PPDF_ORIGIN__/{BASE}{found["key"]}"' in _header(files)
    assert files[BASE + found["key"]] == mark
    # the same picture placed lower on the page (not as a header) is no running mark
    low = _labelled(4, {n: [{"id": f"p{n}-i2", "bbox": [40, 400, 110, 430], "file": "images/x9.png", "sha1": "s"}]
                        for n in range(1, 5)})
    assert site_v2.pdf_logo(_doc(4, {}), low) is None


def test_the_workspaces_uploaded_logo_wins_over_the_pdfs_own():
    doc = _doc(1, {1: [_picture(1, "logo", "images/x41.png", [279, 32, 332, 81])]})
    files = site_v2.render_report_v2(doc, theme=THEME, logo_src="__PPDF_ORIGIN__/assets/brand.png",
                                     images={"images/x41.png": _png()})
    head = _header(files)
    assert '<img src="__PPDF_ORIGIN__/assets/brand.png"' in head
    assert "x41.png" not in head


def test_with_no_logo_of_its_own_the_header_shows_the_name_as_text():
    def no_logo(doc, images, pieces=None):
        assert site_v2.pdf_logo(doc, pieces) is None
        head = _header(site_v2.render_report_v2(doc, theme=THEME, images=images, pieces=pieces))
        assert "<img" not in head and 'class="brand-name">Sample Co<' in head

    pic = {"images/x41.png": _png()}
    # a photo at the top of the page: content, not a logo
    no_logo(_doc(1, {1: [_picture(1, "photo", "images/x41.png", [279, 32, 332, 81])]}), pic)
    # a logo set low on its page (a brand in the report's content)
    no_logo(_doc(1, {1: [_picture(1, "logo", "images/x41.png", [279, 500, 332, 560])]}), pic)
    # several logos on one page: a set of brands, none of them the report's own mark
    two = _picture(1, "logo", "images/x42.png", [400, 32, 450, 81])
    no_logo(_doc(1, {1: [_picture(1, "logo", "images/x41.png", [279, 32, 332, 81]), two]}),
            {**pic, "images/x42.png": _png((10, 120, 40))})
    # a picture across the top of every page: a banner, not a mark
    banner = _labelled(3, {n: [{"id": f"p{n}-i2", "bbox": [0, 0, W, 60], "file": "images/x9.png", "sha1": "b"}]
                           for n in range(1, 4)})
    no_logo(_doc(3, {}), {"images/x9.png": _png()}, banner)
    # a logo that is one flat colour (a plain box): no picture to show
    flat = _doc(1, {1: [_picture(1, "logo", "images/x41.png", [279, 32, 332, 81])]})
    head = _header(site_v2.render_report_v2(flat, theme=THEME, images={"images/x41.png": _png(noise=False)}))
    assert "<img" not in head and 'class="brand-name">Sample Co<' in head

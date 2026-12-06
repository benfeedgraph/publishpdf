"""Round 11 (sr11c): the PDF's contents page is left out of the web edition less its own content
(059c52a): with its two columns of entries read as tables of their own (_paired_lists), the titles
that head them are left out with them — the line set under the page's title as its subheading
(the first group's titles) and a group's title set right under its page range ("22-61" over
"Approach to Value") — while a photo tile's label beside its range and a note stay.
The PDF is built in the test."""
from __future__ import annotations

import re

import pymupdf

from app.extraction import schema_builder
from app.render import site
from app.render import theme as theming

META = {"company_name": "Acme Industries", "report_type": "annual_report", "fiscal_year": 2026,
        "period": "fy", "currency": "INR", "reporting_unit": "₹ crore"}
TEXT = "Our business grew across every region this year, led by strong demand from our customers."
LEFT = [("Chairman's Message", 3), ("About this Report", 4), ("About Acme", 5), ("Value Creation Model", 6)]
RIGHT = [("Product Stewardship", 3), ("Nutrition and Health", 4), ("Workforce Skills", 5), ("Human Rights", 6)]


def _right(p, x1, y, text, size, font="helv"):
    w = pymupdf.get_text_length(text, fontname=font, fontsize=size)
    p.insert_text((x1 - w, y), text, fontname=font, fontsize=size)


def _report() -> bytes:
    doc = pymupdf.open()
    for n in range(1, 8):
        p = doc.new_page(width=842, height=595)
        if n == 1:
            p.insert_text((72, 300), "Sustainability Report 2026", fontname="hebo", fontsize=30)
        elif n == 2:
            p.insert_text((40, 90), "Contents", fontname="hebo", fontsize=30)
            for x0, x1, rng, title, entries in ((250, 420, "3-6", "Introduction", LEFT),
                                                (460, 630, "3-6", "Social Stewardship", RIGHT)):
                p.insert_text((x0, 80), rng, fontname="helv", fontsize=14)
                p.insert_text((x0, 100), title, fontname="hebo", fontsize=12)
                for k, (name, pg) in enumerate(entries):
                    p.insert_text((x0, 122 + 14 * k), name, fontname="helv", fontsize=8)
                    _right(p, x1, 122 + 14 * k, str(pg), 8)
            # a group with no entries: its page range, its title right under it
            p.insert_text((250, 220), "62-67", fontname="helv", fontsize=14)
            p.insert_text((250, 238), "Approach to Value", fontname="hebo", fontsize=12)
            # a photo tile's label, its range set beside it
            p.draw_rect(pymupdf.Rect(680, 260, 830, 360), color=(0.2, 0.4, 0.6), fill=(0.2, 0.4, 0.6))
            p.insert_text((680, 376), "Green Energy", fontname="hebo", fontsize=10)
            p.insert_text((680, 388), "Stewardship", fontname="hebo", fontsize=10)
            _right(p, 830, 388, "68-70", 22)
            p.insert_text((460, 300), "To know more about Acme, scan this", fontname="helv", fontsize=8)
        else:
            p.insert_text((72, 100), f"Chapter {n}", fontname="hebo", fontsize=28)
            p.insert_textbox(pymupdf.Rect(72, 130, 760, 500), f"{TEXT} " * 4, fontname="helv", fontsize=11)
    return doc.tobytes()


def _page2(files: dict) -> str:
    for name, data in files.items():
        if not name.endswith(".html"):
            continue
        page = data.decode()
        i = page.find('id="p2"')
        if i >= 0:
            j = page.find('id="p3"', i)
            return page[i:j if j > 0 else len(page)]
    return ""


def test_a_contents_pages_list_and_its_titles_are_left_out_cleanly():
    pdf = _report()
    schema, _ = schema_builder.extract(pdf, META)
    assert 2 in site.left_out_pages(schema, pdf)
    # the two columns are two tables of their own, every entry with its page
    tables = [b for x in schema["sections"] for b in x["blocks"]
              if b["type"] == "table" and (b.get("source") or {}).get("page") == 2]
    assert sorted(len(t["rows"]) for t in tables) == [4, 4]
    p2 = _page2(site.render_report(schema, theme=theming.validate({}), disclaimer=None, pdf_bytes=pdf))
    text = re.sub(r"<[^>]+>", " ", p2)
    for gone in ("Chairman", "Nutrition", "Introduction", "Social Stewardship", "Approach to Value"):
        assert gone not in text, gone
    assert "doc-sub" not in p2
    assert "Green Energy" in text and "scan this" in text


def test_a_block_set_right_under_another_at_its_edge():
    blk = lambda x0, y0, x1, y1: {"source": {"bbox": [x0, y0, x1, y1]}}  # noqa: E731
    rng = blk(311, 484, 371, 509)
    assert site._set_under(rng, blk(311, 508, 446, 544))          # a group's title under its range
    assert not site._set_under(rng, blk(915, 508, 1018, 544))     # a label elsewhere
    assert not site._set_under(rng, blk(311, 560, 446, 590))      # a block further down
    assert not site._set_under(blk(1059, 262, 1140, 296), blk(915, 262, 1048, 298))   # beside it, level

"""Fix round 5, titles: a running header of two lines, or of two elements set side by side (BRSR: the report's
name on two lines at one side, "REPORT AND ACCOUNTS 2026" at the other), is recognised as the running header
it is, never kept as a page's own title; a title printed below the header stays the page's."""

from __future__ import annotations

from app.v2 import label as lb


def _t(i, box, text, size=9.0):
    return {"id": i, "bbox": list(box), "text": text, "size": size}


def _page(n, odd):
    head = [_t(f"p{n}-t1", (50 if odd else 422, 42, 173 if odd else 545, 53), "REPORT AND ACCOUNTS 2026"),
            _t(f"p{n}-t2", (428 if odd else 50, 26, 545 if odd else 168, 40), "Business Responsibility", 11.0),
            _t(f"p{n}-t3", (421 if odd else 50, 39, 545 if odd else 174, 54), "and Sustainability Report", 11.0)]
    body = [_t(f"p{n}-t5", (51, 68, 544, 80), "4. Provide the following details related to water discharged:", 9.5),
            _t(f"p{n}-t6", (51, 90, 544, 102), "The figures are for the year.")]
    return {"page": n, "width": 595.28, "height": 841.89, "text": head + body, "images": [], "drawings": []}


def test_a_two_line_running_header_is_counted_where_both_its_lines_are_printed():
    pages = [_page(n, n % 2) for n in range(1, 9)]
    assert lb.pages_printing(pages[3], ["p4-t2", "p4-t3"], pages) == 8
    assert lb.pages_printing(pages[3], ["p4-t5"], pages) == 8 and lb.pages_printing(pages[3], [], pages) == 0


def test_the_top_band_holds_a_running_headers_elements_set_beside_its_second_line_not_the_title_below():
    page = _page(13, 1)
    assert lb.in_top_band(page, ["p13-t1"])            # (beside the header's second line)
    assert lb.in_top_band(page, ["p13-t2", "p13-t3"])
    assert not lb.in_top_band(page, ["p13-t5"])        # (the page's own title, below the header)

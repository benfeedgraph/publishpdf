"""The web page's layout fits its column: no picture, row, grid or list squeezes its neighbour below
a readable width or runs wider than the content column (at desktop and phone widths)."""
import re

from app.render import site

CSS = site.BASE_CSS + site.WEB_CSS


def _rules(css: str) -> list[tuple[str, str]]:
    """(selector, body) of every top-level rule (rules inside @media are left out)."""
    out, depth, start, sel = [], 0, 0, ""
    for i, ch in enumerate(css):
        if ch == "{":
            if depth == 0:
                sel = css[start:i].strip()
                start = i + 1
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                if not sel.startswith("@"):
                    out.append((re.sub(r"/\*.*?\*/", "", sel, flags=re.S).strip(), css[start:i]))
                start = i + 1
    return out


def _last(selector: str, prop: str) -> str:
    """The value the last top-level rule naming `selector` gives `prop`."""
    val = None
    for sel, body in _rules(CSS):
        if selector in [s.strip() for s in sel.split(",")]:
            for m in re.finditer(r"(?:^|;)\s*" + re.escape(prop) + r":([^;]+)", body):
                val = m.group(1).strip()
    assert val is not None, (selector, prop)
    return val


def test_whole_page_pieces_and_visuals_are_never_wider_than_the_column():
    # a rebuilt page, a page shown as designed and a visual fill the content column at most:
    # wider, they ran over the contents rail and made the page scroll sideways
    assert _last(".ai-page", "--ww") == "100%"
    assert _last(".web-page", "--ww") == "100%"
    assert _last(".web-vis", "--ww") == "min(var(--vw),100%)"


def test_no_grid_track_or_tile_has_a_minimum_wider_than_its_box():
    # a track's minimum in px is capped at the box's width, or a narrow box overflows
    for sel, body in _rules(CSS):
        if not sel.startswith(".ai-") or "grid-template-columns" not in body:
            continue
        for m in re.finditer(r"minmax\(", body):
            depth, i = 0, m.end()
            while depth or body[i] != ",":            # the first argument, nested brackets and all
                depth += {"(": 1, ")": -1}.get(body[i], 0)
                i += 1
            low = body[m.end():i]
            assert low.strip() in ("0", "auto") or "100%" in low, (sel, low)
    assert _last(".stat-tile", "min-width") == "min(190px,100%)"


def test_grid_items_never_force_their_track_wider():
    # a 1086px picture in a grid cell used to take the whole row and leave the text 35px
    assert any(".ai-media>*" in sel and "min-width:0" in body for sel, body in _rules(CSS))
    assert _last(".ai-media", "grid-template-columns") == "minmax(0,1fr) minmax(0,1fr)"


def test_a_gallery_wraps_instead_of_shrinking_its_tiles():
    cols = _last(".ai-gallery", "grid-template-columns")
    assert cols.startswith("repeat(auto-fill,") and "max(9em," in cols and "var(--cols,3)" in cols


def test_points_in_two_columns_fall_to_one_in_a_narrow_box():
    assert _last(".ai-list[data-cols]", "columns") == "14em 2"


def test_a_picture_beside_text_inside_a_card_or_beside_a_picture_stacks():
    assert _last(".ai-card .ai-media", "grid-template-columns") == "minmax(0,1fr)"
    assert _last(".ai-media-body .ai-media", "grid-template-columns") == "minmax(0,1fr)"


def test_a_single_page_report_column_holds_its_widest_visual_and_its_text_keeps_the_measure():
    # visuals there run up to 1040px: the column (with its 24px sides) is that wide, so they no
    # longer stick out of it, while the text sections stay 780px wide
    assert _last(".web-body", "max-width") == "1088px"
    assert _last(".web-body>:not(.ai-page):not(.web-page):not(.doc-note)", "max-width") == "780px"
    assert _last(".web-body .web-vis:not(.kpi-photo)", "--ww").startswith("min(var(--vw),1040px,")


def test_a_table_row_label_keeps_a_readable_width():
    # numbers never wrap (td nowrap), so without a minimum the row labels took what was left
    assert _last("tbody th", "min-width") == "9em"


def test_a_row_of_equal_cards_stays_one_row_or_wraps_evenly_and_cards_keep_their_height():
    # 4 cards in the 933px column were cut 3 + 1 by a 240px minimum; now N cards stay one row while
    # each is 180px wide (180 x N + 18px gaps), else 2 + 2 / 3 + 3, else one column
    css = site.WEB_CSS
    assert _last(".ai-cards", "grid-template-columns") == "minmax(0,1fr)"
    assert _last(".ai-cards", "align-items") == "start"
    for width, cols, picks in ((378, 2, ":has(>:nth-child(2))"), (576, 3, ":has(>:nth-child(3):last-child)"),
                               (774, 4, ":has(>:nth-child(4):last-child)")):
        rule = re.search(r"@container \(min-width:%dpx\)\{([^}]*)\}" % width, css).group(1)
        assert picks in rule and f"repeat({cols},minmax(0,1fr))" in rule and ":not(:has(.ai-chart))" in rule
        n = cols
        assert width == 180 * n + 18 * (n - 1)
    assert _last(".ai-card", "container-type") == "inline-size"


def test_the_back_to_top_button_keeps_out_of_the_content_column():
    # the button is 44px wide, 20px from the edge: from tablet width up the column leaves 76px
    css = site.WEB_CSS
    assert ".to-top{position:fixed;right:20px;bottom:20px;width:44px" in css
    m = re.search(r"@media \(min-width:641px\)\{\.web-shell\{padding-right:max\(24px,calc\(76px - ", css)
    assert m and ".web-body{padding-right:max(24px,calc(76px - max(0px,(100% - 1088px) / 2)))}" in css


def test_a_wide_table_uses_the_visual_width_and_scrolls_in_its_own_box_with_its_names_in_view():
    # a statement with seven columns of figures from a portrait page is not squeezed into the 780px
    # text measure: its section runs as wide as visuals (1040px), its text keeps the measure, and the
    # table is as wide as its columns need (never narrower than the text, never wider than the column)
    sec = ".web .web-body>.doc-sec:has(.table-wrap):not(.ai-page)"
    assert _last(sec, "max-width") == "1040px"
    text = ".web .web-body>.doc-sec:has(.table-wrap)>.doc-body>:not(.table-wrap):not(.web-vis):not(.web-page):not(:has(.table-wrap))"
    assert _last(text, "max-width") == "780px"
    # (also when the table sits in a block inside the section's body, with text round it)
    assert _last(".web .web-body>.doc-sec:has(.table-wrap)>.doc-body>:has(>.table-wrap)>:not(.table-wrap):not(.web-vis)"
                 ":not(.web-page):not(:has(.table-wrap))", "max-width") == "780px"
    wrap = ".web .web-body>.doc-sec .table-wrap"
    assert _last(wrap, "width") == "fit-content"
    assert _last(wrap, "min-width") == "min(100%,780px)" and _last(wrap, "max-width") == "100%"
    assert _last(".table-wrap", "overflow-x") == "auto"
    # past that it scrolls inside its box, the row names stuck to its left edge on their own background
    sticky = re.search(r"\.table-wrap table:not\(:has\(\.rgroup\)\) :is\(tbody th,thead th\.corner\)\{([^}]*)\}", CSS)
    assert sticky and "position:sticky" in sticky.group(1) and "left:0" in sticky.group(1)
    assert _last(".table-wrap table:not(:has(.rgroup)) tbody th", "background") == "var(--c-background)"
    # figures stay right-aligned on one line
    assert _last("td", "text-align") == "right" and _last("td", "white-space") == "nowrap"


def test_nothing_floats_over_content_a_many_column_table_fits_and_the_top_button_keeps_clear():
    # a table of nine columns or more has tighter cell sides, so a fifteen-column summary fits the
    # 1040px column instead of running on, scrolled out of view, under the back-to-top button
    assert re.search(r"\.table-wrap table:has\(tr>:nth-child\(9\)\) :is\(th,td\)\{padding-left:6px;padding-right:6px\}", CSS)
    # a column's name keeps its printed lines and wraps; it never widens its column to one long line
    assert "white-space:pre-line" in re.search(r"(?<![\w.-])thead th\{[^}]*\}", site.BASE_CSS).group(0)
    # on a phone there is no gutter for the button: it is not fixed over the content there
    m = re.search(r"@media \(max-width:640px\)\{\.to-top\{([^}]*)\}\}", CSS)
    assert m and "position:static" in m.group(1)
    # from 641px up it is fixed in a gutter at least as wide as it and its margin (20 + 44 + 12 px)
    assert ".web-body{padding-right:max(24px,calc(76px - " in CSS and ".to-top{position:fixed;right:20px;bottom:20px;width:44px" in CSS


def test_a_table_is_shown_whole_every_row_and_up_to_eight_columns_without_sideways_scroll():
    # every row shows: no "Show all rows" switch folding a statement after its tenth row
    rows = [{"label": [{"t": f"Row {k}"}], "label_text": f"Row {k}", "cells": [{"runs": [{"t": str(k)}]}]} for k in range(40)]
    b = {"id": "b1", "type": "table", "header_rows": [], "columns": [{"label": ""}], "unit": None, "caption": None, "rows": rows}
    src = '{% from "_macros.html" import table with context %}{{ table(b, figures, sec, m) }}'
    html = site._ENV.from_string(src).render(b=b, figures={}, sec={"id": "s1", "heading": None, "type": "other"}, m={})
    assert html.count("<tr") == 40 + 1 and "rows-toggle" not in html and "Show all rows" not in html and "extra" not in html
    assert "rows-toggle" not in CSS and "tr.extra" not in CSS
    # column names as printed, not spaced capitals that widen every column
    assert _last(".table-wrap thead th", "text-transform") == "none" and _last(".table-wrap thead th", "letter-spacing") == "0"
    # the more columns, the tighter the cells and the smaller the type, step by step (a row of 6, 8, 9, 11 cells)
    steps = [(6, None, "10px"), (8, ".88em", "8px"), (9, ".84em", "6px"), (11, ".8em", None)]
    for n, size, pad in steps:
        sel = f".table-wrap table:has(tr>:nth-child({n}))"
        if size:
            assert _last(sel, "font-size") == size
        if pad:
            assert re.search(re.escape(sel) + r" :is\(th,td\)\{padding-left:" + pad + ";padding-right:" + pad + r"\}", CSS)
    assert _last(".table-wrap table:has(tr>:nth-child(9)) tbody th", "min-width") == "7em"     # names may wrap

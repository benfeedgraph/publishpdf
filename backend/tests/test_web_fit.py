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

"""A cover's own title: a title set over two lines whose first line stops mid-phrase is one title,
and the hero's heading is the title the cover prints, over the report's period and kind."""
from __future__ import annotations

from app.extraction import layout
from app.extraction.page_titles import title_lead
from app.extraction.pdf import Word
from app.render import site


def _line(kind: str, text: str, y: float, size: float = 24.0, bold: bool = True, centre: float = 480.0) -> layout.TextEl:
    width = sum(0.55 * size * len(t) for t in text.split()) + 0.3 * size * (len(text.split()) - 1)
    x, ws = centre - width / 2, []
    for t in text.split():
        w = 0.55 * size * len(t)
        ws.append(Word(t, (x, y, x + w, y + size), 1.0, size, bold))
        x += w + 0.3 * size
    return layout.TextEl(kind, [ws], size)


def test_a_title_whose_first_line_stops_mid_phrase_starts_on_that_line():
    first = _line("paragraph", "Announcing Strategic Acquisition of", 84)
    title = _line("heading", "Century Pulp & Paper Undertaking (CPP)", 130)
    body = _line("paragraph", "Some body text further down the page", 300, size=18, bold=False)
    assert title_lead([first, title, body], title) == [first]


def test_a_line_above_that_is_a_title_of_its_own_or_set_apart_is_not_joined():
    title = _line("heading", "Century Pulp & Paper Undertaking (CPP)", 130)
    whole = _line("heading", "Key Highlights for the Quarter", 84)                 # stands alone as a title
    assert title_lead([whole, title], title) == []
    smaller = _line("paragraph", "Announcing Strategic Acquisition of", 98, size=16)  # other type
    assert title_lead([smaller, title], title) == []
    far = _line("paragraph", "Announcing Strategic Acquisition of", 40)            # more than a line apart
    assert title_lead([far, title], title) == []
    aside = _line("paragraph", "Announcing Strategic Acquisition of", 84, centre=150)  # not one block
    assert title_lead([aside, title], title) == []


def _sections(heading: str, page_title: bool = True):
    return [{"id": "s1", "heading": [{"t": heading}], "heading_text": heading, "page_title": page_title,
             "source": {"page": 1}, "blocks": []}]


META = {"company": "ITC", "period_label": "Q2 FY24", "report_type": "investor_presentation"}


def test_the_hero_heading_is_the_title_the_cover_prints():
    secs = _sections("Announcing Strategic Acquisition of Century Pulp & Paper Undertaking (CPP)")
    got = site._cover_title(secs, {"n": 1}, META)
    assert got and got["runs"][0]["t"].startswith("Announcing") and got["kind_shown"] is True


def test_no_cover_title_when_the_cover_has_none_or_only_the_company_name():
    assert site._cover_title(_sections("ITC"), {"n": 1}, META) is None                   # the company
    assert site._cover_title(_sections("A heading", page_title=False), {"n": 1}, META) is None
    assert site._cover_title(_sections("Anything"), None, META) is None                  # no cover


def test_the_period_and_kind_line_is_hidden_when_the_title_already_says_it():
    meta = {"company": "ITC", "period_label": "Q2 FY27", "report_type": "quarterly_results"}
    got = site._cover_title(_sections("Q2 FY27 Results"), {"n": 1}, meta)
    assert got and got["kind_shown"] is False


def test_a_centred_title_block_is_one_title_flush_left_items_are_not():
    from app.extraction.page_titles import title_continuation
    a = _line("heading", "ITC :", 161, size=32, bold=False, centre=825)
    b = _line("paragraph", "Leading ESG", 199, size=32, bold=False, centre=825)
    c = _line("paragraph", "Performance", 238, size=32, bold=False, centre=821)
    far = _line("paragraph", "ESG Conference", 463, size=32, bold=False, centre=821)
    title = layout.TextEl("heading", a.lines + b.lines, 32)
    assert title_continuation([title, c, far], title) == [c]
    # the same lines set flush left (one under the other: maybe separate items) join only if the title runs on
    def left(text, y):
        ws, x = [], 100.0
        for t in text.split():
            ws.append(Word(t, (x, y, x + 17.6 * len(t), y + 32), 1.0, 32.0, False)); x += 17.6 * len(t) + 9.6
        return layout.TextEl("paragraph", [ws], 32)
    t1, t2 = left("Leading ESG", 199), left("Performance Highlights", 238)
    assert title_continuation([t1, t2], t1) == []


def test_a_centred_line_in_a_colour_of_its_own_is_the_titles_tagline_not_part_of_it():
    from dataclasses import replace
    from app.extraction.page_titles import title_continuation
    title = _line("heading", "RESPONSIBLE COMPETITIVENESS", 28, size=23)
    tag = _line("paragraph", "CHAMPIONING TRIPLE BOTTOM LINE PERFORMANCE", 53, size=23)
    tag = layout.TextEl(tag.kind, [[replace(w, style=(True, False, 0xFFFF00)) for w in tag.lines[0]]], tag.size)
    assert title_continuation([title, tag], title) == []


def test_the_cover_title_is_the_section_the_covers_title_opens_not_a_later_line():
    secs = _sections("ITC : Leading ESG Performance") + [
        {"id": "s2", "heading": [{"t": "ESG Conference"}], "heading_text": "ESG Conference", "source": {"page": 1},
         "blocks": [{"type": "paragraph", "source": {"page": 1}, "runs": [{"t": "24th August 2021"}]}]}]
    got = site._cover_title(secs, {"n": 1}, META)
    assert got and got["runs"][0]["t"] == "ITC : Leading ESG Performance"

"""Round 11 (sr11c): two stacks of text side by side inside one drawn panel (the sustainability report's
p16 Civil Society card: "Consultation Mechanism", its points, "Key Issues", its points | "Select
Stakeholder Engagements Conducted during FY 2025-26", its passage) are its columns, read stack by
stack, though no gutter of running text qualifies between them (app/extraction/layout.py
_stack_gutter). Pure-function tests on word boxes."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word


def _el(x0, y, *lines, size=7.5, pitch=11):
    out = []
    for k, text in enumerate(lines):
        ws, x = [], x0
        for t in text.split():
            ws.append(Word(t, (x, y + pitch * k, x + 3.6 * len(t), y + pitch * k + size + 1), size=size))
            x += 3.6 * len(t) + 2
        out.append(ws)
    return layout.TextEl("paragraph", out, size)


def _card():
    left = [_el(49, 227, "Consultation Mechanism", size=9),
            _el(49, 244, "• Partnerships for implementation of CSR", "programmes under Mission Sunehra Kal"),
            _el(49, 271, "• Discussions on community issues with civil", "society organisations"),
            _el(49, 314, "Key Issues", size=9),
            _el(49, 331, "• Financial and programmatic support for", "community development programmes"),
            _el(49, 358, "• Responsible corporate citizenship")]
    right = [_el(297, 230, "Select Stakeholder Engagements", size=9), _el(297, 242, "Conducted during FY 2025-26", size=9),
             _el(297, 259, "ITC has established CSR partnerships with over 110", "reputed implementation organisations for",
                 "executing projects across India.")]
    return left, right


def test_two_stacks_in_a_panel_are_read_stack_by_stack():
    left, right = _card()
    g = layout._stack_gutter(left + right)
    assert len(g) == 1 and g[0][0] < 297 and g[0][2] == 297
    order = layout._read_order(left + right, None, {id(e): (round(e.bbox[1] / 6), e.bbox[0], 0) for e in left + right},
                               lambda e: (round(e.bbox[1] / 6), e.bbox[0]), g)
    assert [layout._text(e)[:12] for e in order] == [layout._text(e)[:12] for e in left + right]


def test_names_beside_their_descriptions_are_rows_not_stacks():
    # a name level with each description (a definition list in a card): read row by row
    names = [_el(49, 230 + 40 * k, n) for k, n in enumerate(["Agri Business", "Paperboards", "Hotels"])]
    descs = [_el(200, 230 + 40 * k, f"What the {n} segment does across", "the country and abroad")
             for k, n in enumerate(["agri", "paper", "hotel"])]
    assert layout._stack_gutter(names + descs) == []


def test_a_stack_of_short_lines_only_is_no_column():
    left, _right = _card()
    short = [_el(297, 230, "Ongoing", size=9), _el(297, 300, "Need-based", size=9)]
    assert layout._stack_gutter(left + short) == []


def test_a_card_header_row_over_the_left_stack_still_parts_the_stacks():
    # the Media card (p15): the right stack starts a line above the card's header row
    # ("Frequency of Engagement | Ongoing"), the left stack's points under it
    left = [_el(48, 539, "Frequency of Engagement"), _el(231, 538, "Ongoing"),
            _el(50, 566, "Consultation Mechanism", size=9), _el(50, 583, "• Leadership Interviews"),
            _el(50, 598, "• Press briefings by Senior Leadership"), _el(50, 686, "Key Issues", size=9),
            _el(50, 703, "• Transparent and accurate disclosure to", "stakeholders")]
    right = [_el(298, 515, "Select Stakeholder Engagements", size=9), _el(298, 527, "Conducted during FY 2025-26", size=9),
             _el(298, 544, "• Chairman, Executive Directors, Members of the", "Corporate Management Committee, Business",
                 "Heads and some heads of Corporate Functions")]
    g = layout._stack_gutter(left + right)
    assert len(g) == 1 and g[0][2] == 298

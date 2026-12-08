"""A table of words under a bold row of column names is a table, every row in order:
"Name of the entity | Committee | Position", then "Russell Credit Limited | Audit Committee |
Chairperson", "CSR Committee | Chairperson", a committee's name wrapped over three lines one cell.
A page's two columns, parted by a line drawn down between them, are read one at a time, so the
table never takes the other column's words. Two columns of running text under bold headings are
no table (their lines are a passage's, not names)."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import PageData, Word

W, H = 595.0, 842.0
S = 9.5


def line(text, x, y, *, size=S, bold=False) -> list[Word]:
    out, cx = [], x
    for t in text.split():
        w = 0.42 * size * len(t)
        out.append(Word(t, (cx, y, cx + w, y + size), 1.0, size, bold))
        cx += w + 0.3 * size
    return out


def tables(els):
    return [e for e in els if isinstance(e, layout.TableEl)]


def committee_page():
    ws = line("Committee Membership of other entities", 34, 120, bold=True)
    ws += line("Name of the entity", 34, 144, bold=True) + line("Committee", 139, 144, bold=True) + \
        line("Position", 221, 144, bold=True)
    body = [(164, "Russell Credit Limited", "Audit Committee", "Chairperson"), (183, None, "CSR Committee", "Chairperson"),
            (202, None, "Nomination and", "Member"), (213, None, "Remuneration", None), (224, None, "Committee", None),
            (243, "ITC Infotech India", "Audit Committee", "Chairperson"), (254, "Limited", None, None),
            (273, None, "Nomination and", "Member"), (284, None, "Remuneration", None), (295, None, "Committee", None)]
    for y, a, b, c in body:
        ws += (line(a, 34, y) if a else []) + (line(b, 139, y) if b else []) + (line(c, 221, y) if c else [])
    # the page's other column, beyond the line drawn down at x=289: a bio set level with the table
    for k in range(12):
        ws += line("Sumant has held several roles across the businesses", 303, 150 + 13 * k)
    ws += line("H. Malik", 40, 330, bold=True)
    for k in range(3):
        ws += line("Hemant Malik was appointed a Wholetime Director", 34, 350 + 13 * k)
    # the rules drawn cell by cell between its entities' rows
    rules = [(34, y, 139) for y in (238, 306)] + [(139, y, 221) for y in (238, 306)] + [(221, y, 275) for y in (238, 306)]
    return PageData(1, W, H, "text_layer", ws, "test", dividers=[(289, 125, 289, 772)], rules=rules)


def test_a_table_of_words_under_bold_column_names_is_one_table_in_order():
    els = layout.analyse_page(committee_page(), set(), S)
    [t] = tables(els)
    rows = [(" ".join(w.text for w in lab), [" ".join(w.text for w in c) if c else "" for c in cells]) for lab, cells in t.rows]
    assert rows == [("Russell Credit Limited", ["Audit Committee", "Chairperson"]), ("", ["CSR Committee", "Chairperson"]),
                    ("", ["Nomination and Remuneration Committee", "Member"]),
                    ("ITC Infotech India Limited", ["Audit Committee", "Chairperson"]),
                    ("", ["Nomination and Remuneration Committee", "Member"])]
    assert [" ".join(w.text for w in c.words) for c in t.header_rows[0]] == ["Committee", "Position"]
    assert " ".join(w.text for w in t.corner_words) == "Name of the entity"
    texts = [" ".join(w.text for ln in e.lines for w in ln) for e in els if isinstance(e, layout.TextEl)]
    assert any(x.startswith("Sumant has held") for x in texts) and not any("Sumant" in " ".join(
        w.text for lab, cs in t.rows for w in lab + [w for c in cs if c for w in c]) for _ in [0])


def test_without_a_rule_or_a_band_the_same_lines_are_no_table():
    """Card titles over columns of short lines, with nothing drawn as a table's (no band behind
    the names, no rule among the rows), are cards, not a table."""
    p = committee_page()
    assert not tables(layout.analyse_page(PageData(1, W, H, "text_layer", p.words, "test", dividers=p.dividers), set(), S))


def test_two_columns_of_running_text_under_bold_headings_are_no_table():
    ws = line("Shareholders", 34, 100, bold=True) + line("Employees", 300, 100, bold=True)
    for k in range(6):
        ws += line("We engage with them through meetings and surveys every year", 34, 118 + 13 * k)
        ws += line("Our people are consulted through forums and town halls", 300, 118 + 13 * k)
    els = layout.analyse_page(PageData(1, W, H, "text_layer", ws, "test"), set(), S)
    assert not tables(els)


def test_a_name_spanning_its_rows_heads_them_as_one_group():
    """"Foods Division" set once, between the lines of its four managers' rows, the rules between
    those rows stopping short of the first column: one group of four rows under that name, the
    name never a row of its own. A designation wrapped over two lines ("… - Biscuits" / "&
    Confections") is one cell."""
    ws = line("Business Divisions", 666, 202, bold=True) + line("Name", 806, 202, bold=True) + \
        line("Designation", 931, 202, bold=True)
    spec = [(222, "India Tobacco Division", "Mr. Devraj Lahiri", "Divisional Chief Executive"),
            (247, None, "Mr. Hemant Malik", "Divisional Chief Executive"),
            (273, None, "Ms. Kavita Chaturvedi", "Chief Executive - Biscuits"), (284, None, None, "& Confections"),
            (296, "Foods Division", None, None),
            (309, None, "Mr. Anuj Rustagi", "Chief Executive - Staples"),
            (335, None, "Mr. Ali Shere", "Chief Executive - Snacks"),
            (361, "Fresh Food Business", "Mr. Rohit Bhalla", "SBU Chief Executive"),
            (387, "Personal Care Division", "Mr. Sameer Satpathy", "Divisional Chief Executive")]
    for y, a, b, c in spec:
        ws += (line(a, 666, y, size=8) if a else []) + (line(b, 806, y, size=8) if b else []) + \
            (line(c, 931, y, size=8) if c else [])
    rules = [(651, 189, 1151)]
    for y in (239, 353, 378, 404):                           # across the first column: a name's rows begin
        rules += [(662, y, 802), (802, y, 927), (927, y, 1137)]
    for y in (265, 301, 326):                                # between rows under one name: from the second column
        rules += [(803, y, 927), (927, y, 1137)]
    els = layout.analyse_page(PageData(1, 1191, 842, "text_layer", ws, "test", rules=rules), set(), 8.0)
    [t] = tables(els)
    groups = [(s, n, " ".join(w.text for w in g)) for s, n, g in t.row_groups]
    assert groups == [(0, 1, "India Tobacco Division"), (1, 4, "Foods Division"), (5, 1, "Fresh Food Business"),
                      (6, 1, "Personal Care Division")]
    names = [" ".join(w.text for w in lab) for lab, _c in t.rows]
    assert names[:5] == ["Mr. Devraj Lahiri", "Mr. Hemant Malik", "Ms. Kavita Chaturvedi", "Mr. Anuj Rustagi", "Mr. Ali Shere"]
    assert " ".join(w.text for w in t.rows[2][1][0]) == "Chief Executive - Biscuits & Confections"
    assert " ".join(w.text for w in t.group_corner_words) == "Business Divisions"


def committees_page():
    """Three committees side by side, each a title bar with its members and their roles under it;
    a list of names in two columns (no roles) under a fourth bar."""
    ws, boxes = [], []
    for x, title, members in ((50, "Audit Committee", [("H Bhargava", "Chairman"), ("A M Bharucha", "Member"),
                                                          ("C K Mishra", "Member"), ("R K Singhi", "Secretary")]),
                              (224, "CSR Committee", [("S Puri", "Chairman"), ("N Agarwal", "Member"), ("A Kant", "Member")]),
                              (407, "Nomination Committee", [("A Nayak", "Chairman"), ("S Puri", "Member"),
                                                             ("A K Seth", "Member"), ("P Subrahmanyam", "Member")])):
        boxes.append((x - 6, 243, x + 154, 259))
        ws += line(title, x, 246)
        for k, (name, role) in enumerate(members):
            ws += line(name, x + 1, 264 + 13.5 * k, size=8) + line(role, x + 100, 264 + 13.5 * k, size=8)
    boxes.append((267, 113, 561, 129))
    ws += line("Non-Executive Directors", 273, 116)
    for k, (a, b) in enumerate([("Navin Agarwal", "Shyamal Mukherjee"), ("Hemant Bhargava", "Anand Nayak"),
                                ("Amitabh Kant", "Sunil Panray"), ("Siddhartha Mohanty", "Atul Singh")]):
        ws += line(a, 273, 134 + 13.5 * k, size=8) + line(b, 407, 134 + 13.5 * k, size=8)
    return PageData(1, W, H, "text_layer", ws, "test", boxes=boxes)


def test_lists_of_members_under_title_bars_are_one_table_each():
    els = layout.analyse_page(committees_page(), set(), 8.0)
    ts = tables(els)
    caps = [" ".join(w.text for w in t.caption_words) for t in ts]
    assert caps == ["Audit Committee", "CSR Committee", "Nomination Committee"]
    rows = [(" ".join(w.text for w in lab), " ".join(w.text for w in cs[0])) for lab, cs in ts[2].rows]
    assert rows == [("A Nayak", "Chairman"), ("S Puri", "Member"), ("A K Seth", "Member"), ("P Subrahmanyam", "Member")]
    texts = [" ".join(w.text for ln in e.lines for w in ln) for e in els if isinstance(e, layout.TextEl)]
    assert any("Navin Agarwal" in x for x in texts)          # two columns of names: no table


def _people_table(x, y, rows, frame_right):
    """A "Name | Designation" table in its frame: bold column names on a band, a rule under each row."""
    ws = line("Name", x, y, bold=True) + line("Designation", x + 100, y, bold=True)
    rules, yy = [], y + 14
    for name, role in rows:
        ws += line(name, x, yy) + line(role, x + 100, yy)
        rules += [(x - 4, yy + S + 1, x + 96), (x + 96, yy + S + 1, frame_right - 10)]
        yy += 13
    box = (x - 20, y - 50, frame_right, yy + 30)
    return ws, rules, box


def test_a_table_beside_another_and_a_name_set_close_to_its_role_stay_whole():
    """A spread: a table on the right page found first never makes the finder skip the left
    page's tables set level with it; each is bounded by the frame round it (the facing page's
    lines are no rows of it); and a long name set close up to its role ("Ms. Pushpa
    Subrahmanyam" two points from "Independent Director") is still two cells."""
    right, r_rules, _ = _people_table(670, 200, [(f"Mr. Person Right{k}", "Divisional Chief Executive") for k in range(14)], 1130)
    rows = [(f"Mr. Name Left{k}", "Independent Director") for k in range(6)]
    left, l_rules, box = _people_table(318, 268, rows, 544)
    # the last row's name runs up close to the role column
    last = line("Ms. Pushpa Subrahmanyamx", 318, 268 + 14 + 13 * 6)
    gap = 318 + 100 - last[-1].bbox[2]
    assert 0.3 * S < gap < 0.8 * S         # wider than a word space, narrower than a column gap
    left += last + line("Independent Director", 418, 268 + 14 + 13 * 6)
    l_rules += [(314, 268 + 14 + 13 * 6 + S + 1, 414), (414, 268 + 14 + 13 * 6 + S + 1, 534)]
    second, s_rules, box2 = _people_table(318, 594, [("Mr. Sanjiv Puri", "Chairman & Managing Director"),
                                                     ("Mr. Anil Rajput", "President, Corporate Affairs"),
                                                     ("Mr. Hemant Malik", "Executive Director")], 544)
    note = line("Note: Reference to Division includes Strategic Business Unit", 662, 640)
    bands = [(666, 196, 1130, 211), (314, 264, 534, 280), (314, 590, 534, 606)]
    page = PageData(1, 1190, 842, "text_layer", right + left + second + note, "test",
                    rules=r_rules + l_rules + s_rules, boxes=bands + [box, box2])
    found = sorted(layout.text_tables(page.words, page.dividers, page.rules, page.boxes), key=lambda t: (t[0].bbox[0], t[0].bbox[1]))
    names = [[" ".join(w.text for w in lab) for lab, _ in t.rows] for t, _ in found]
    assert len(found) == 3
    assert names[0][-1] == "Ms. Pushpa Subrahmanyamx" and len(names[0]) == 7
    assert names[1] == ["Mr. Sanjiv Puri", "Mr. Anil Rajput", "Mr. Hemant Malik"]
    assert found[0][0].rows[-1][1][0] is not None and " ".join(w.text for w in found[0][0].rows[-1][1][0]) == "Independent Director"


def test_a_list_of_members_under_a_large_title_with_no_bar_is_one_table_read_from_its_title():
    """"Corporate Management" / "Committee" set large over "S Puri  Chairman", "S Dutta  Member" …
    with no bar behind it: the same titled list as under a bar — a table captioned by the title,
    read where its title stands, before the column of addresses set beside it."""
    ws = line("Corporate Management", 51, 564, size=16) + line("Committee", 51, 584, size=16)
    names = ["S Puri", "S Dutta", "S Kaul", "H Malik", "A K Rajput", "R K Singhi"]
    roles = ["Chairman", "Member", "Member", "Member", "Member", "Secretary"]
    for k, (n, r) in enumerate(zip(names, roles)):
        ws += line(n, 51, 609 + 14 * k, size=9) + line(r, 150, 609 + 14 * k, size=9)
    ws += line("Executive Vice President & Company Secretary", 302, 566, size=10, bold=True)
    ws += line("Rajendra Kumar Singhi", 302, 578, size=9)
    els = layout.analyse_page(PageData(1, W, H, "text_layer", ws, "test"), set(), 9)
    [t] = tables(els)
    assert [(" ".join(w.text for w in lab), " ".join(w.text for w in cs[0])) for lab, cs in t.rows] == list(zip(names, roles))
    assert " ".join(w.text for w in t.caption_words) == "Corporate Management Committee"
    assert els.index(t) < next(i for i, e in enumerate(els) if isinstance(e, layout.TextEl) and layout._text(e).startswith("Executive"))
    # (a title set no larger than the list is no title over it: no table)
    small = [Word(w.text, w.bbox, 1.0, 9.0, False) for w in ws]
    assert not tables(layout.analyse_page(PageData(1, W, H, "text_layer", small, "test"), set(), 9))

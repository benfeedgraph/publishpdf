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

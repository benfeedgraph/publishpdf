"""A results table set on a slide beside a column of bullets is one table, every row in order:

  - the bullets set level with its rows, past the line that closes the drawn table on the right,
    are the page's text, not the table's (they never become its column names or cells);
  - a header band drawn behind all the column names, with the table's column lines drawn down
    through it, gives each name its own cell ("YoY growth" over the growth column only);
  - a row name wrapped round its values' line ("Gross Revenue from sale of products and" /
    values / "services") keeps its last line, even as the table's last line;
  - a note on a line of its own between two rows, wholly right of the values ("Strong
    performance by Group entities"), doesn't cut the table in two.
"""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import PageData, Word

W, H = 960.0, 540.0
S = 15.0


def line(text, x, y, *, size=S, bold=False, right=None) -> list[Word]:
    widths = [0.5 * size * len(t) for t in text.split()]
    gap = 0.3 * size
    if right is not None:
        x = right - sum(widths) - gap * (len(widths) - 1)
    out, cx = [], x
    for t, w in zip(text.split(), widths):
        out.append(Word(t, (cx, y, cx + w, y + size), 1.0, size, bold))
        cx += w + gap
    return out


def page(words, rules=(), dividers=(), boxes=()) -> PageData:
    return PageData(1, W, H, "text_layer", words, "test", rules=list(rules), dividers=list(dividers), boxes=list(boxes))


def tables(els):
    return [e for e in els if isinstance(e, layout.TableEl)]


def names(t):
    return [" ".join(w.text for w in lab) for lab, _ in t.rows]


def cells(t):
    return {" ".join(w.text for w in lab): [" ".join(w.text for w in c) if c else "" for c in cs] for lab, cs in t.rows}


def heads(t):
    return [[" ".join(w.text for w in c.words) for c in hr] for hr in t.header_rows]


def texts(els):
    return [" / ".join(" ".join(w.text for w in ln) for ln in e.lines) for e in els if isinstance(e, layout.TextEl)]


SPEC = [("a) FMCG - Cigarettes", "15384", "8520", "81%", "- Strong rebound in Notebooks sales"),
        ("- Others", "6482", "5787", "12%", "- Atta: Transient issues such as Heat wave"),
        ("Total FMCG", "21866", "14307", "53%", "wheat prices"),
        ("b) Agri Business", "8082", "9685", "-17%", None),
        ("c) Paperboards", "2307", "2116", "9%", "• Agri Business"),
        ("d) Others", "97", "69", "41%", "- Underlying Revenue up 9% (adjusting for timing)"),
        ("Total", "32352", "26177", "24%", "& West Asia disruptions)")]


def segment_slide():
    """The segment-revenue slide: a drawn table (column lines at 279/355/431/506, rules ending at
    506) with bullets level with its rows from x=537."""
    ws = line("Q1", 384, 137, bold=True)
    ws += line("YoY", 455, 152, bold=True) + line("• FMCG Others", 516, 152)
    ws += line("Rs. cr.", 123, 167, bold=True) + line("FY27", 0, 167, right=332, bold=True) + \
        line("FY26", 0, 167, right=408, bold=True)
    ws += line("growth", 443, 176, bold=True) + line("- Revenue up 16% (ex-Staples)", 537, 176)
    y = 217
    for name, a, b, c, note in SPEC:
        ws += line(name, 26, y) + line(a, 0, y, right=332) + line(b, 0, y, right=408) + line(c, 0, y, right=481)
        if note:
            ws += line(note, 537, y)
        y += 21
    ws += line("Gross Revenue from sale of products and", 10, y + 2, bold=True)
    ws += line("26794", 0, y + 12, right=336) + line("20922", 0, y + 12, right=412) + line("28%", 0, y + 12, right=481)
    ws += line("services", 10, y + 21, bold=True) + line("• Paperboards, Paper & Packaging", 516, y + 21)
    bottom = y + 38
    rules = [(279, 133, 507), (8, 153, 507), (8, 194, 507), (8, bottom, 507)]
    dividers = [(279, 133, 279, bottom), (506, 133, 507, bottom), (8, 153, 8, bottom),
                (355, 154, 355, bottom), (431, 154, 431, bottom)]
    boxes = [(279, 133, 507, 154), (7, 153, 507, 194)]
    return page(ws, rules, dividers, boxes)


def test_bullets_beside_a_drawn_table_stay_the_pages_text_and_every_row_stays_in_the_table():
    els = layout.analyse_page(segment_slide(), set(), S)
    [t] = tables(els)
    assert layout.table_problems(t) == [] and not any(isinstance(e, layout.ChartEl) for e in els)
    assert names(t) == [n for n, *_ in SPEC] + ["Gross Revenue from sale of products and services"]
    assert cells(t)["d) Others"] == ["97", "69", "41%"]
    assert cells(t)["Gross Revenue from sale of products and services"] == ["26794", "20922", "28%"]
    flat = " ".join(w.text for lab, cs in t.rows for w in lab + [w for c in cs if c for w in c])
    assert "Notebooks" not in flat and "FMCG Others" not in " ".join(sum(heads(t), []))
    shown = " ".join(texts(els))
    assert "Strong rebound in Notebooks sales" in shown and "• FMCG Others" in shown and "& West Asia disruptions)" in shown


def test_a_header_band_cut_by_the_column_lines_gives_each_name_its_own_cell():
    t = tables(layout.analyse_page(segment_slide(), set(), S))[0]
    assert heads(t)[-1] == ["FY27", "FY26", "YoY growth"]
    assert [c.colspan for c in t.header_rows[-1]] == [1, 1, 1]


def test_a_note_on_its_own_line_between_two_rows_does_not_cut_the_table():
    ws = line("Rs. Cr.", 278, 96, bold=True) + line("Q1 FY27", 0, 96, right=441, bold=True) + \
        line("Q1 FY26", 0, 96, right=519, bold=True) + line("GOLY", 0, 96, right=595, bold=True)
    y = 132
    for name, a, b, c in [("Gross Revenue", "29410", "23007", "27.8%"), ("EBITDA", "5181", "6816", "-24.0%"),
                          ("PAT (bei)", "4103", "5343", "-23.2%")]:
        ws += line(name, 234, y) + line(a, 0, y, right=441) + line(b, 0, y, right=519) + line(c, 0, y, right=598)
        y += 33
    ws += line("Strong performance by Group entities", 643, y - 5)
    ws += line("Exceptional Items", 234, y + 4) + line("406", 0, y + 4, right=432) + line("-", 0, y + 4, right=501)
    ws += line("ITC Infotech, SNPL and others", 639, y + 34)
    ws += line("PBT", 234, y + 41) + line("5861", 0, y + 41, right=437) + line("7128", 0, y + 41, right=514) + \
        line("-17.8%", 0, y + 41, right=598)
    els = layout.analyse_page(page(ws), set(), S)
    [t] = tables(els)
    assert names(t) == ["Gross Revenue", "EBITDA", "PAT (bei)", "Exceptional Items", "PBT"]
    assert heads(t) == [["Q1 FY27", "Q1 FY26", "GOLY"]]
    assert "Strong performance by Group entities" in texts(els) and "ITC Infotech, SNPL and others" in texts(els)

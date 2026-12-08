"""Reading order and lists, round 10 second pass ("order wrong", "list flattened"):

  - a sentence carried from the left column to the right is read band by band even under a
    heading set over the left column, but only when a real break (a line high or more) closes
    the band; columns whose paragraphs merely part at one height read column by column
    (layout._column_order carried);
  - a picture or panel whose edge only grazes a column gutter doesn't end the gutter, and a
    picture in the band above doesn't stop the columns being read one by one (layout._extend,
    _column_order);
  - boxes filled in the paper's white on bare paper frame nothing (pdf._blank_boxes,
    layout.seen_boxes): two signatories' stacks are read block by block;
  - a line opened by a reference mark set smaller than its words starts a note of its own
    (layout._small_mark); a note set as a paragraph wraps with spaces (note_separators);
  - a dash in the point's text column going on in lower case carries the point's sentence on
    (layout._dash_carries_on);
  - a step's number badge is read before the line it stands level with (layout._order);
  - a sentence's rest at the head of a page goes back to the point it breaks off, past the
    notes and footer the page before prints at its foot (story._fragment_home);
  - stat lines are told apart in rawdict blocks too (elements._figure_led);
  - on the web page, a small picture set across the gap between two columns of text doesn't make
    them read row by row (web_layout._cols_past_pictures).

Pure-function tests on word boxes, blocks and web elements: no PDF, no database."""

from __future__ import annotations

from app.extraction import layout, schema_builder
from app.extraction.pdf import PageData, Word
from app.render import elements as E
from app.render import story, web_layout
from app.render.elements import Element

BODY = 9.0


def word(text, x, y, *, size=BODY):
    return Word(text, (x, y, x + 0.5 * size * len(text), y + size), 1.0, size, False)


def line(text, x, y, *, size=BODY):
    out, cx = [], x
    for t in text.split():
        out.append(word(t, cx, y, size=size))
        cx += 0.5 * size * len(t) + 0.3 * size
    return out


def para(lines, x, y, *, size=BODY, gap=12):
    return layout.TextEl("paragraph", [line(t, x, y + gap * i, size=size) for i, t in enumerate(lines)], size)


def texts(order):
    return [layout._text(e)[:12] for e in order]


RULE = [(289.0, 100.0, 289.5, 400.0)]     # a rule drawn down the page between the two columns


def test_a_carried_sentence_under_a_heading_reads_band_by_band():
    head = para(["Company Information"], 34, 110)
    a = para(["ITC Limited is a public limited company listed on", "the stock exchanges. The Company is a diversified"], 34, 125)
    b = para(["conglomerate with businesses spanning FMCG and", "Hotels, Paper and Packaging and Agri Business."], 303, 125)
    c = para(["Statement of Compliance applies to these financial", "statements prepared under the Act in full."], 34, 200)
    d = para(["Operating Cycle: all assets and liabilities are", "classified as current or non-current here."], 303, 200)
    got = texts(layout._order([head, a, b, c, d], RULE))
    assert got.index("Company Info") < got.index("ITC Limited ") < got.index("conglomerate") < got.index("Statement of")


def test_columns_parting_at_one_height_still_read_column_by_column():
    a = para(["Freehold land is not depreciated and the useful", "lives are those disclosed for these assets."], 34, 125)
    h = para(["Impairment of Assets"], 34, 150)
    c = para(["Impairment loss is provided to the extent the", "carrying amount exceeds the recoverable amount."], 34, 163)
    b = para(["of monetary items are recognised in the Statement", "of Profit and Loss as they arise each year."], 303, 125)
    d = para(["Derivatives are initially recognised at fair value", "and remeasured at the end of each period."], 303, 163)
    got = texts(layout._order([a, h, b, c, d], RULE))
    # (the band ends where both columns part by a paragraph's gap only: no carried sentence)
    assert got.index("Impairment l") < got.index("of monetary ")


def test_a_gutter_runs_past_a_picture_grazing_it():
    left = [w for i in range(6) for w in line("left column words set here", 40, 200 + 12 * i)]
    right = [w for i in range(16) for w in line("right column words set here too", 231, 60 + 12 * i)]
    # a card picture over the left column, its frame reaching a point past the gutter's far edge
    card = (19.0, 40.0, 232.0, 190.0)
    gutters = layout.column_gutters(left + right, [card])
    assert any(g[0] < 220 < g[2] and g[1] <= 60 for g in gutters)


def _page(boxes, blank):
    return PageData(1, 600, 800, "text_layer", [], "", boxes=boxes, blank_boxes=blank)


def test_boxes_filled_white_on_bare_paper_are_no_panels():
    white = (279.7, 387.2, 538.6, 404.9)
    seen = (40.0, 40.0, 200.0, 100.0)
    assert layout.seen_boxes(_page([white, seen], [white])) == [seen]
    assert layout.seen_boxes(_page([white, seen], [])) == [white, seen]


def test_a_mark_set_smaller_than_its_words_opens_a_note():
    ln = [word("&", 34, 565, size=6.6), *line("includes Nil relating to discontinued operations.", 40, 565, size=7.6)]
    assert layout._small_mark(ln)
    same = [word("&", 34, 565, size=7.6), *line("Sustainability Report", 40, 565, size=7.6)]
    assert not layout._small_mark(same)


def test_a_note_set_as_a_paragraph_wraps_with_spaces():
    lines = [line("Impairment testing for goodwill has been carried out considering the value-in-use", 34, 700),
             line("based on management projections made for a period of five years or longer as", 34, 709),
             line("applicable and consider various factors such as market scenario and growth", 34, 718),
             line("rates specific to the business.", 34, 727)]
    # (justified lines: the first three run to the note's right edge)
    right = max(w.bbox[2] for ln in lines for w in ln)
    for ln in lines[:3]:
        last = ln[-1]
        ln[-1] = Word(last.text, (last.bbox[0], last.bbox[1], right, last.bbox[3]), 1.0, BODY, False)
    assert schema_builder.note_separators(lines, BODY) == ["", " ", " ", " "]
    stacked = [line("*Financial Year: Apr-Mar runs here", 34, 700), line("Source: IMF WEO", 34, 709)]
    assert schema_builder.note_separators(stacked, BODY) == ["", "\n"]


def test_a_lower_case_dash_in_the_points_text_column_carries_it_on():
    point = layout.TextEl("paragraph", [[word("-", 81, 95), *line("Direct sourcing from FPOs through ITCMAARS (Rural Services)", 99, 95)]], BODY)
    nxt = line("– a crop-agnostic platform, has now scaled up to about 40% of the wheat", 99, 108)
    seg = layout.Segment(nxt)
    assert layout._dash_carries_on(point, seg, BODY)
    child = line("– Network expansion continues in all markets", 99, 108)
    assert not layout._dash_carries_on(point, layout.Segment(child), BODY)


def test_a_badge_number_is_read_before_its_line():
    badge = layout.TextEl("paragraph", [[Word("1", (41.5, 87.6, 50.0, 99.0), 1.0, 12.0, False)]], 12.0)
    head = layout.TextEl("paragraph", [line("Hotels Business has matured over the years", 76, 83, size=13.0)], 13.0)
    sub = para(["- Asset Right strategy to accelerate growth"], 76, 110)
    assert texts(layout._order([head, badge, sub])) == ["1", "Hotels Busin", "- Asset Righ"]


def _blk(i, page, bbox, text, lst=None, fn=False):
    b = {"id": i, "type": "paragraph", "runs": [{"t": text}], "source": {"page": page, "bbox": list(bbox)}}
    if lst is not None:
        b["list"] = lst
    if fn:
        b["footnote"] = True
    return b


def test_a_sentence_rest_goes_back_past_the_page_foot_notes():
    p1 = [_blk("a", 1, (64, 600, 541, 640), "• FMCG Segment delivers robust performance", 0),
          _blk("b", 1, (100, 716, 539, 741), "▪ Sharp cost increase; ongoing impact being proactively", 2),
          _blk("m", 1, (63, 782, 67, 788), "1"),
          _blk("n", 1, (69, 783, 147, 792), "Standalone financials"),
          _blk("f", 1, (113, 798, 492, 808), "Visit us at the website", fn=True)]
    p2 = [_blk("c", 2, (118, 53, 539, 76), "mitigated through focused cost management"),
          _blk("d", 2, (81, 81, 516, 92), "- Robust momentum continues", 1)]
    schema = {"sections": [{"id": "s1", "heading": "Highlights", "blocks": p1}, {"id": "s2", "blocks": p2}]}
    out = story.document_order(schema, {})
    s1 = out["s1"]
    assert [b["id"] for b in s1] == ["a", "b", "m", "n", "f"]
    assert "".join(r.get("t", "") for r in s1[1]["runs"]).endswith("proactively mitigated through focused cost management")
    assert [b["id"] for b in out["s2"]] == ["d"]
    # (a rest set in another column, or after a point that ends its sentence, stays where it is)
    p1[1] = _blk("b", 1, (100, 716, 539, 741), "▪ Sharp cost increase; the impact was offset.", 2)
    out = story.document_order({"sections": [{"id": "s1", "heading": "Highlights", "blocks": p1},
                                             {"id": "s2", "blocks": p2}]}, {})
    assert [b["id"] for b in out["s2"]][0] == "c"


def test_stat_lines_are_told_apart_in_rawdict_blocks():
    def span(text, size, x):
        return {"size": size, "chars": [{"c": ch, "bbox": (x + 5 * k, 0, x + 5 * k + 5, size)} for k, ch in enumerate(text)]}
    ln = {"spans": [span("400+", 18.8, 62), span(" scientists", 10.7, 100)], "bbox": (62, 247, 165, 279)}
    assert E._figure_led(ln)
    plain = {"spans": [span("16 pilot plants", 10.7, 62)], "bbox": (62, 315, 165, 347)}
    assert not E._figure_led(plain)


def test_a_logo_across_two_columns_of_points_keeps_them_columns():
    def t(i, x, y, text, w=150):
        return Element(i, "text", (x, y, x + w, y + 12), text=text, html=text, size=9.0)
    left = [t(f"l{k}", 64, 245 + 30 * k, f"Physical point {k}", w=200) for k in range(5)]
    right = [t(f"r{k}", 300, 245 + 30 * k, f"Digital point {k}", w=200) for k in range(5)]
    # (the logo between them, reaching into both: its middle nearer the left column)
    logo = Element("p1", "picture", (245.0, 240.0, 315.0, 300.0))
    cut = web_layout._cols_past_pictures(left + right + [logo])
    assert cut is not None and [sorted(e.id for e in c) for c in cut] == \
        [sorted([e.id for e in left] + ["p1"]), sorted(e.id for e in right)]
    # a banner across both columns is no such picture
    banner = Element("p2", "picture", (64.0, 240.0, 500.0, 300.0))
    assert web_layout._cols_past_pictures(left + right + [banner]) is None


def test_drawn_bullet_dots_cut_a_block_into_points():
    def ln(text, y):
        return {"bbox": (455.0, y, 455.0 + 6 * len(text), y + 11), "spans": [{"text": text, "size": 8.0}]}
    block = {"lines": [ln("FoodiesOnly", 428), ln("Happy Tummy", 439), ln("Once Upon a Time", 450), ln("by Candyman", 458),
                       ln("Sunfeast -", 491), ln("Family-like Friends", 499)], "bbox": (455.0, 428.0, 569.0, 510.0)}
    dots = [((448.3, y, 451.9, y + 3.6), "#a3cdcd") for y in (431.8, 443.2, 454.1, 494.9)]
    pts = E._drawn_mark_cuts([block], dots)
    assert [[E._line_text(l) for l in p["lines"]] for p in pts] == \
        [["FoodiesOnly"], ["Happy Tummy"], ["Once Upon a Time", "by Candyman"], ["Sunfeast -", "Family-like Friends"]]
    assert all(p["_bullet"] == "#a3cdcd" for p in pts)
    # one dot before a block's first line only: left whole (a single point)
    assert E._drawn_mark_cuts([block], dots[:1]) == [block]

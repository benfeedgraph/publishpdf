"""Text panels on slides (a framed box beside a photo, a dark panel over a photo) read as the PDF
sets them:

  - a list whose bullets are small pictures (a red dot, a chevron) is a list, nested by the
    indent of each picture bullet, never a run of headings and loose labels;
  - a point's second line set back under its picture bullet belongs to that point;
  - lines centred over each other in one frame, set alike, are one statement ("BUSINESS" /
    "CANNOT" / "SUCCEED"), and a label on a bar is one phrase ("RESPONSIBLE" / "COMPETITIVENESS"),
    never cut in two; lines in different boxes stay apart;
  - a statement alone in its frame, with nothing under it, is text, not a heading over nothing;
  - a list's points, however short, are never taken for a graphic's loose labels.
"""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import PageData, Word

W, H = 960.0, 540.0
BODY = 18.0


def word(text, x, y, *, size=BODY, bold=False, w=None):
    w = w if w is not None else 0.55 * size * len(text)
    return Word(text, (x, y, x + w, y + 1.05 * size), 1.0, size, bold)


def line(text, x, y, *, size=BODY, bold=False):
    out, cx = [], x
    for t in text.split():
        out.append(word(t, cx, y, size=size, bold=bold))
        cx += 0.55 * size * len(t) + 0.3 * size
    return out


def centred(text, mid, y, **kw):
    size = kw.get("size", BODY)
    width = sum(0.55 * size * len(t) for t in text.split()) + 0.3 * size * (len(text.split()) - 1)
    return line(text, mid - width / 2, y, **kw)


def page(words, *, logos=(), boxes=(), images=()):
    return PageData(1, W, H, "text_layer", words, "usable text layer", image_regions=list(images),
                    logo_regions=list(logos), boxes=list(boxes))


def texts(els):
    return [(e.kind, layout._text(e), e.list_level) for e in els if isinstance(e, layout.TextEl)]


def test_picture_bullets_make_a_nested_list():
    ws = line("Greening over many acres", 7, 25, size=28)
    rows = [(14, 37, 81, 24, "Social Contribution"), (50, 72, 121, 20, "Providing Livelihoods to poor Tribals"),
            (122, 147, 181, 20, "Creating jobs for many"), (14, 37, 244, 24, "Environmental Impact"),
            (122, 142, 285, 20, "Carbon Sequestration"), (122, 142, 321, 20, "Augmenting Green Cover"),
            (14, 37, 432, 24, "Economic Benefit")]
    logos = []
    sizes = {14: 16, 50: 15, 122: 13}
    for mark_x, text_x, y, size, text in rows:
        ws += line(text, text_x, y, size=size)
        s = sizes[mark_x]
        logos.append((mark_x, y + 4, mark_x + s, y + 4 + s - 1))
    # the second line of "Creating jobs" sits under its bullet, not under its text
    ws += line("person days of work", 122, 205, size=20)
    els = layout.analyse_page(page(ws, logos=logos, boxes=[(7, 75, 374, 526)]), set(), BODY)
    got = texts(els)
    assert got[0][0] == "heading" and got[0][1] == "Greening over many acres"
    items = [(t.lstrip("• "), lv) for k, t, lv in got[1:]]
    assert items == [("Social Contribution", 0), ("Providing Livelihoods to poor Tribals", 1),
                     ("Creating jobs for many person days of work", 2), ("Environmental Impact", 0),
                     ("Carbon Sequestration", 2), ("Augmenting Green Cover", 2), ("Economic Benefit", 0)]
    assert all(k == "paragraph" for k, _, _ in got[1:])


def test_a_logo_beside_a_name_is_no_bullet():
    # a logo taller than the text beside it, and a lone small picture, mark no list
    ws = line("Brand One", 80, 100) + line("Brand Two", 80, 200)
    logos = [(40, 90, 76, 130), (40, 196, 56, 212)]
    assert layout.picture_marks(logos, ws) == []


def test_centred_lines_in_one_frame_are_one_statement():
    frame_l, frame_r, bar = (36, 111, 212, 438), (711, 63, 901, 477), (690, 198, 922, 263)
    ws = centred("NEW PARADIGM", 806, 96, size=24, bold=True) + centred("NEEDED", 806, 125, size=24, bold=True)
    for k, t in enumerate(["BUSINESS", "CANNOT", "SUCCEED", "IN SOCIETIES", "THAT FAIL"]):
        ws += centred(t, 124, 173 + 29 * k, size=24, bold=True)
    ws += centred("RESPONSIBLE", 806, 201, size=24, bold=True) + centred("COMPETITIVENESS", 806, 230, size=24, bold=True)
    for k, t in enumerate(["✓ COMPETITIVE", "✓ INCLUSIVE", "✓ SUSTAINABLE"]):
        ws += line(t, 718, 298 + 57 * k, size=24, bold=True)
    els = layout.analyse_page(page(ws, boxes=[frame_l, frame_r, bar], images=[(249, 63, 653, 487)]), set(), BODY)
    got = {t: (k, lv) for k, t, lv in texts(els)}
    assert got["NEW PARADIGM NEEDED"][0] == "heading"
    # the framed statement on the left: one paragraph, never a heading over nothing
    assert got["BUSINESS CANNOT SUCCEED IN SOCIETIES THAT FAIL"] == ("paragraph", None)
    # the bar's label is kept whole
    assert "RESPONSIBLE COMPETITIVENESS" in got and "COMPETITIVENESS" not in got
    assert [lv for t, (k, lv) in got.items() if t.startswith("✓")] == [0, 0, 0]


def test_centred_lines_in_different_boxes_stay_apart():
    # two labels centred on one axis, one in a bar and one in the frame under it
    ws = centred("Revenue", 300, 100, size=24) + centred("Growth", 300, 128, size=24)
    els = layout.analyse_page(page(ws, boxes=[(200, 95, 400, 126), (180, 60, 420, 300)]), set(), BODY)
    assert [t for _, t, _ in texts(els)] == ["Revenue", "Growth"]


def test_centred_lines_with_no_box_or_another_colour_stay_apart():
    # a company name centred over a statement's title, no box round them
    ws = centred("ACME LIMITED", 480, 40, size=24, bold=True) + centred("Segment Revenue and Results", 480, 68, size=24, bold=True)
    els = layout.analyse_page(page(ws), set(), BODY)
    assert [t for _, t, _ in texts(els)] == ["ACME LIMITED", "Segment Revenue and Results"]
    # a title over its subtitle in another colour, in one banner
    ws = centred("RESPONSIBLE GROWTH", 480, 28, size=23, bold=True) + centred("CHAMPIONING THREE GOALS", 480, 54, size=23, bold=True)
    for w in ws[2:]:
        w.style = (True, False, 0xFFFF00)
    els = layout.analyse_page(page(ws, boxes=[(15, 13, 945, 100)]), set(), BODY)
    assert [t for _, t, _ in texts(els)] == ["RESPONSIBLE GROWTH", "CHAMPIONING THREE GOALS"]


def test_list_points_are_not_graphic_labels():
    from app.render import site
    paras = [{"type": "paragraph", "runs": [{"t": t}], **({"list": lv} if lv is not None else {})}
             for t, lv in [("Carbon Sequestration", 1), ("Top Soil Retention", 1), ("Ghee & RTE", None)]]
    assert [b["runs"][0]["t"] for b in site.graphic_labels(paras)] == ["Ghee & RTE"]


def test_a_card_title_at_the_top_left_of_its_tile_stays_a_heading():
    tile = (500, 110, 650, 240)
    ws = line("Page title here", 30, 20, size=24)
    ws += line("Agile, Resilient", 510, 120, size=20, bold=True) + line("and Efficient", 510, 142, size=20, bold=True) \
        + line("Supply Chains", 510, 164, size=20, bold=True)
    els = layout.analyse_page(page(ws, boxes=[tile]), set(), BODY)
    assert ("heading", "Agile, Resilient and Efficient Supply Chains", None) in texts(els)


def test_a_framed_label_centred_with_its_trailing_space_is_kept_whole():
    # "PIONEERING" / "GREEN" / "BUILDINGS": the last line sits a few points off the others' centre
    frame = (176, 414, 374, 507)
    ws = centred("PIONEERING", 278, 421, size=23, bold=True) + centred("GREEN", 274.5, 446, size=23, bold=True) \
        + centred("BUILDINGS", 278, 471, size=23, bold=True)
    els = layout.analyse_page(page(ws, boxes=[frame]), set(), BODY)
    assert [t for _, t, _ in texts(els)] == ["PIONEERING GREEN BUILDINGS"]

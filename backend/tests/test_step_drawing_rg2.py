"""Round 11 regression fix (rg2): a diagram of numbered steps drawn as boxes of text (the
sustainability report's p17) keeps its steps as the page's text, read in number order
(layout._step_diagram, _steps_in_turn), and its drawing is shown too: one picture over the
regions and every step's card (layout.DrawingEl), set right before the first step, a "drawing"
chart block that takes none of the words (schema_builder), cut out once with the paragraphs on it
laid over it in the page's order and not repeated as text (site.drawing_parts,
pages.in_text_order). Pure-function tests."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word
from app.extraction.schema_builder import Builder
from app.render import pages, site


def _el(x0, y, text, size=7.5):
    ws, x = [], x0
    for t in text.split():
        ws.append(Word(t, (x, y, x + 3.6 * len(t), y + size + 1), size=size))
        x += 3.6 * len(t) + 2
    return layout.TextEl("paragraph", [ws], size)


def _step(n, x, y):
    badge = _el(x, y + 4, str(n), size=10)
    title = _el(x + 20, y + 2, f"Step title {n}")
    body = _el(x + 2, y + 40, f"What happens in step {n} of the process")
    card = (x - 10, y + 12, x + 230, y + 120)
    return badge, title, body, card


# (a cycle: 1 left top, 5 right top, 4 right middle, 2 left bottom, 3 right bottom)
SPOTS = {1: (660, 300), 5: (920, 230), 4: (920, 400), 2: (660, 530), 3: (920, 620)}


def _drawing(box):
    return layout.DrawingEl(box, extracted=False, labels=[], axis=[])


def _page(numbers=(1, 2, 3, 4, 5)):
    parts = {n: _step(n, *SPOTS[n]) for n in numbers}
    # (the drawn regions the steps are set on: one over steps 1, 5, 4 and the top of 2, one over 3)
    upper, lower = _drawing((598, 184, 1170, 584)), _drawing((877, 586, 1145, 720))
    order = [upper] + [e for n in (1, 5, 4, 2) if n in parts for e in parts[n][:3]] + [lower] + \
        [e for n in (3,) if n in parts for e in parts[n][:3]]
    return order, [parts[n][3] for n in numbers], (upper, lower)


def test_the_drawing_is_one_picture_set_before_the_steps():
    order, boxes, (upper, lower) = _page()
    got = layout._steps_in_turn(order, boxes)
    drawings = [e for e in got if isinstance(e, layout.DrawingEl)]
    assert len(drawings) == 1
    d = drawings[0]
    assert got[0] is d                                             # right before step 1
    # over both regions and every step's card
    cards = [_step(n, *SPOTS[n])[3] for n in SPOTS]
    assert d.bbox[0] <= min(c[0] for c in cards + [upper.bbox]) and d.bbox[2] >= max(c[2] for c in cards + [upper.bbox])
    assert d.bbox[1] <= min(c[1] for c in cards + [upper.bbox]) and d.bbox[3] >= max(c[3] for c in cards + [lower.bbox])
    # the steps still read in number order, each whole
    texts = [" ".join(w.text for w in e.words) for e in got if isinstance(e, layout.TextEl)]
    assert texts == [x for n in range(1, 6) for x in (str(n), f"Step title {n}", f"What happens in step {n} of the process")]
    # it takes none of the words
    assert not d.labels and not d.axis and not d.title and not d.extracted


def test_no_run_of_steps_leaves_the_drawings_where_they_are():
    order, boxes, (upper, lower) = _page(numbers=(1, 2, 4, 5))       # step 3 missing: no run
    assert layout._steps_in_turn(order, boxes) == order


def test_the_drawing_is_a_chart_block_that_takes_no_words():
    blk = Builder({}, []).chart_block(_drawing((598, 184, 1170, 720)), 17, "s1", "b9")
    assert blk["type"] == "chart" and blk["drawing"] and not blk["extracted"]
    assert "texts" not in blk and "points" not in blk and blk["source"] == {"page": 17, "bbox": [598, 184, 1170, 720]}


def _blk(bid, kind, box, **kw):
    return {"id": bid, "type": kind, "source": {"page": 17, "bbox": list(box)}, **kw}


def test_the_paragraphs_on_a_drawing_are_its_own():
    bl = [_blk("b1", "paragraph", (40, 100, 480, 200)),                     # the facing page's text
          _blk("b2", "chart", (598, 184, 1170, 720), drawing=True, extracted=False),
          _blk("b3", "paragraph", (665, 311, 674, 328)),                      # "1"
          _blk("b4", "paragraph", (665, 346, 866, 488)),                      # step 1's points
          _blk("b5", "paragraph", (924, 700, 1180, 730)),                     # reaches past its edge
          _blk("b6", "chart", (1021, 0, 1157, 81), extracted=False)]         # a logo: not the drawing's
    (did, box, ids), = site.drawing_parts(bl)
    assert did == "b2" and ids == ["b2", "b3", "b4", "b5"]
    assert box == (598, 184, 1180, 730)                                     # grown to the whole of b5
    assert site.drawing_parts([b for b in bl if b["id"] != "b2"]) == []


def _q(x0, baseline, text, size=9.0):
    return pages.Piece(x0=x0, x1=x0 + 4.5 * len(text), baseline=baseline, size=size, color=0, stem="s", weight=400,
                       italic=False, family="f", text=text)


def test_words_on_a_drawing_read_in_the_page_order():
    schema = {"sections": [
        {"source": {"page": 17, "bbox": [100, 80, 400, 100]}, "heading": [{"t": "Title"}],
         "blocks": [_blk("b1", "chart", (600, 180, 1170, 720), drawing=True),
                    _blk("b2", "paragraph", (660, 300, 860, 330)),               # step 1 (left, lower)
                    _blk("b3", "paragraph", (920, 230, 1120, 260))]},           # step 2 (right, higher)
        {"source": {"page": 17, "bbox": [660, 400, 800, 412]}, "heading": [{"t": "Sub"}],
         "blocks": [_blk("b4", "paragraph", (660, 420, 860, 440))]},
        {"source": {"page": 18, "bbox": [660, 300, 860, 330]}, "heading": [{"t": "Other page"}], "blocks": []}]}
    boxes = pages.text_order(schema, 17, (600, 180, 1170, 720))
    # the heading over the drawing and the other page's blocks are not its text
    assert boxes == [(660, 300, 860, 330), (920, 230, 1120, 260), (660, 400, 800, 412), (660, 420, 860, 440)]
    ps = [_q(925, 245, "Second"), _q(665, 315, "First"), _q(665, 428, "body"), _q(662, 410, "Sub"),
          _q(300, 700, "loose")]
    assert [q.text for q in pages.in_text_order(ps, boxes)] == ["First", "Second", "Sub", "body", "loose"]


def test_a_badge_before_its_two_line_title_opens_it():
    # "3" centred on its two-line title, read with it as one block: the badge first, then the lines
    ps = [_q(943, 628, "Develop"), _q(990, 628, "Matrix"), _q(924, 636, "3", size=11), _q(943, 640, "&"),
          _q(953, 640, "Identify")]
    got = [q.text for q in pages.in_text_order(ps, [(920, 615, 1080, 645)])]
    assert got == ["3", "Develop", "Matrix", "&", "Identify"]
    # a plain block's first word, with a line under it starting as far left, is no badge
    ps = [_q(665, 300, "One"), _q(700, 300, "line"), _q(665, 312, "two"), _q(690, 312, "lines")]
    assert [q.text for q in pages.in_text_order(ps, [(660, 290, 860, 320)])] == ["One", "line", "two", "lines"]

"""Round 11 (sr11c): a drawn diagram of numbered steps (the sustainability report's p17: a cycle laid
out round the page, 1 at the left, 5 at the top right, 4 under it, 2 under 1, 3 at the foot) is read
in number order, each step whole — its number, its title, its card's contents — never as laid out
(app/extraction/layout.py _steps_in_turn). Only where the numbers are one run 1..N with no gap and
no number twice, and each title heads a drawn card. Pure-function tests on word boxes."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word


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


# (laid out as a cycle: 1 left top, 5 right top, 4 right middle, 2 left bottom, 3 right bottom)
SPOTS = {1: (660, 300), 5: (920, 230), 4: (920, 400), 2: (660, 530), 3: (920, 620)}


def _page(numbers=(1, 2, 3, 4, 5), cards=True):
    parts = {n: _step(n, *SPOTS[n]) for n in numbers}
    order = [e for n in (1, 5, 4, 2, 3) if n in parts for e in parts[n][:3]]
    boxes = [parts[n][3] for n in numbers] if cards else []
    return order, boxes


def test_numbered_steps_read_in_number_order():
    order, boxes = _page()
    got = [layout._text(e) for e in layout._steps_in_turn(order, boxes)]
    assert got == [x for n in range(1, 6) for x in (str(n), f"Step title {n}", f"What happens in step {n} of the process")]


def test_a_gap_a_repeat_or_no_cards_leaves_the_order_as_laid_out():
    for numbers in ((1, 2, 4, 5), (1, 2, 3, 4, 5, 3)):
        order, boxes = _page(tuple(n for n in numbers if n in SPOTS))
        if numbers == (1, 2, 3, 4, 5, 3):
            extra = _step(3, 660, 700)
            order += list(extra[:3])
            boxes.append(extra[3])
        assert layout._steps_in_turn(order, boxes) == order
    order, boxes = _page(cards=False)
    assert layout._steps_in_turn(order, boxes) == order


def test_a_badge_read_with_its_title_as_one_block_counts():
    order, boxes = _page()
    # step 5's number and title read as one block ("5  Step title 5")
    k = next(i for i, e in enumerate(order) if layout._text(e) == "5")
    title = order[k + 1]
    merged = layout.TextEl("paragraph", [order[k].lines[0] + title.lines[0]], 7.5)
    order[k:k + 2] = [merged]
    got = [layout._text(e) for e in layout._steps_in_turn(order, boxes)]
    assert got[-2:] == ["5 Step title 5", "What happens in step 5 of the process"]
    assert got[:3] == ["1", "Step title 1", "What happens in step 1 of the process"]

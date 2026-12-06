"""Items set one a line in a block stay one a line, even where the next line's first two words
would not have fitted on the line above (elements._one_a_line, used by _split_short)."""
from app.render import elements as E


def _ln(text, x, y, size=16.0, centre=None):
    """A rawdict line whose characters are each half the type size wide (centred on `centre`)."""
    w = 0.5 * size * len(text)
    if centre is not None:
        x = centre - w / 2
    chars, cx = [], x
    for ch in text:
        chars.append({"c": ch, "bbox": (cx, y, cx + 0.5 * size, y + size)})
        cx += 0.5 * size
    return {"bbox": (x, y, cx, y + size), "spans": [{"text": text, "size": size, "chars": chars}]}


def _blk(texts, **kw):
    return {"type": 0, "bbox": (0, 0, 0, 0), "lines": [_ln(t, 530, 410 + 19 * k, **kw) for k, t in enumerate(texts)]}


def _pieces(b):
    return [[E._line_text(ln) for ln in p["lines"]] for p in E._split_short(b)]


def test_a_column_of_short_items_is_one_item_a_line():
    # "Brand campaigns" would not fit in the room "Consumer insights" leaves, but "Sales
    # operations enablement" is longer than "Brand campaigns" by more than "Sales": a break the PDF
    # made; every line opens with a capital: four items
    items = ["Consumer insights", "Brand campaigns", "Sales operations enablement", "E-commerce"]
    assert _pieces(_blk(items)) == [[t] for t in items]
    # centred on one axis, the same
    b = {"type": 0, "bbox": (0, 0, 0, 0),
         "lines": [_ln(t, 0, 410 + 19 * k, centre=600) for k, t in enumerate(items)]}
    assert _pieces(b) == [[t] for t in items]


def test_a_paragraph_going_on_in_lower_case_stays_one_block():
    lines = ["Robust growth in the packaging", "and paperboards drove the", "segment results this year"]
    assert len(E._split_short(_blk(lines))) == 1


def test_one_short_line_is_no_proof_of_a_list():
    # the widest line first, one line with room for the next word under it (a balancing layout's
    # carried word) and no line longer than the one above: not proof of a list
    lines = ["Hospitality Industry Poised", "For Strong Growth", "Momentum Ahead"]
    assert len(E._split_short(_blk(lines))) == 1


def test_lines_ending_where_the_next_word_no_longer_fits_stay_together():
    # each line ends short by less than the next line's first word: a wrap, capitals or not
    lines = ["Board Meeting Held Today", "Approved Results For", "Quarter Ended June"]
    assert len(E._split_short(_blk(lines))) == 1


def test_a_line_left_unfinished_goes_on():
    items = ["Consumer insights", "Brand campaigns &", "Sales operations enablement", "E-commerce"]
    assert len(E._split_short(_blk(items))) < len(items)


def _piece(i, text, y, size=16.0, centre=600.0):
    w = 0.5 * size * len(text)
    return E.Element(f"t{i}", "text", (centre - w / 2, y, centre + w / 2, y + size), text=text, html=text, size=size)


def test_items_set_as_separate_lines_are_not_joined_back():
    # each line its own piece (a centred column of sentence-case items, no first word fitting)
    items = ["Consumer insights", "Brand campaigns", "Sales operations enablement", "E-commerce"]
    got = E._join_wrapped([_piece(k, t, 410 + 19 * k) for k, t in enumerate(items)])
    assert [e.text for e in got] == items
    # an item broken over two lines on a connector stays one item
    items2 = ["Consumer insights", "Brand campaigns", "Sales operations enablement &", "Trade marketing", "E-commerce"]
    got = E._join_wrapped([_piece(k, t, 410 + 19 * k) for k, t in enumerate(items2)])
    assert [e.text for e in got] == ["Consumer insights", "Brand campaigns", "Sales operations enablement & Trade marketing",
                                     "E-commerce"]
    # Title Case pieces with nothing to show their spacing are left to the line-by-line test
    title = ["Spend on Indigenous", "Procurement of Raw", "Materials Stores Supplies"]
    assert len(E._join_wrapped([_piece(k, t, 410 + 19 * k) for k, t in enumerate(title)])) == 1


def test_a_wrapped_paragraph_in_pieces_is_joined():
    lines = ["Robust growth in the packaging", "and paperboards drove the", "segment results this year"]
    got = E._join_wrapped([_piece(k, t, 100 + 19 * k, centre=300.0) for k, t in enumerate(lines)])
    assert len(got) == 1


def _col(texts, pitch, size=16.0, centre=200.0, wrap_after=()):
    lines, y = [], 334.0
    for k, t in enumerate(texts):
        lines.append(_ln(t, 0, y, size=size, centre=centre))
        y += 19.2 if k in wrap_after else pitch
    return {"type": 0, "bbox": (0, 0, 0, 0), "lines": lines}


def test_title_case_items_set_wider_apart_than_the_pages_wraps_are_items():
    # the page wraps a 16pt paragraph at a 19.2pt pitch; the column's items stand 25.2pt apart,
    # the item broken over two lines keeps the wrap's pitch
    items = ["Water Stewardship", "Afforestation", "Climate Smart Villages", "Renewable Energy", "Green Buildings",
             "Benchmarked Energy &", "Water Consumption"]
    b = _col(items, 25.2, wrap_after=(5,))
    pitches = E._wrap_pitches([b])
    assert round(pitches[16], 1) == 19.2
    assert _pieces_with(b, pitches) == [[t] for t in items[:5]] + [items[5:]]
    # the same lines at the wrap's pitch: a label wrapped over lines, kept whole
    tight = _col(["Spend on Indigenous", "Procurement of Raw", "Materials, Stores & Supplies"], 19.2)
    assert len(E._split_short(tight, E._wrap_pitches([tight]))) == 1
    # Title Case lines with nothing to show their spacing: kept whole
    assert len(E._split_short(_col(items[:5], 25.2))) == 1


def _pieces_with(b, pitches):
    return [[E._line_text(ln) for ln in p["lines"]] for p in E._split_short(b, pitches)]


def test_names_with_their_notes_in_brackets_are_one_a_line():
    names = ["WH Bhubaneswar (2021)", "WH Guntur (2021)", "ITC Pune (2022)", "ITC Ratnadipa (WIP)"]
    # (no two words fit in the room above a line; "ITC" fits twice: two breaks shown)
    b = {"type": 0, "bbox": (0, 0, 0, 0), "lines": [_ln(t, 810, 283 + 16.8 * k, size=14.0) for k, t in enumerate(names)]}
    assert _pieces(b) == [[t] for t in names]


def _stack(texts, x_centre, pitches, top=334.0, base=0):
    out, y = [], top
    for k, t in enumerate(texts):
        out.append(_piece(base + k, t, y, centre=x_centre))
        y += pitches[k] if k < len(pitches) else pitches[-1]
    return out


def test_title_case_pieces_set_apart_are_one_item_a_line():
    # each line its own piece, the items 25.2pt apart, the item broken over two lines 19.2pt apart
    # (the page's wrap): the items stay apart, the broken one is joined
    items = ["Water Stewardship", "Afforestation", "Climate Smart Villages", "Renewable Energy", "Green Buildings",
             "Benchmarked Energy &", "Water Consumption"]
    got = E._join_wrapped(_stack(items, 200.0, [25.2] * 5 + [19.2]))
    assert [e.text for e in got] == items[:5] + ["Benchmarked Energy & Water Consumption"]


def test_a_column_spaced_wider_than_the_pages_wraps_is_one_item_a_line():
    # beside the column above, a column whose items all stand 25.2pt apart (the page wraps its
    # 16pt lines at 19.2pt): Title Case items, one a line
    left = ["Water Stewardship", "Afforestation", "Climate Smart Villages", "Renewable Energy", "Green Buildings",
            "Benchmarked Energy &", "Water Consumption"]
    # ("Women Empowerment" is longer than "Forestry" above it by more than "Women": a break the PDF made)
    mid = ["Robust Agri-Value Chains", "Forestry", "Women Empowerment", "Primary Education",
           "Vocational Education", "Livestock Development"]
    pieces = _stack(left, 200.0, [25.2] * 5 + [19.2]) + _stack(mid, 480.0, [25.2], top=344.4, base=20)
    got = [e.text for e in E._join_wrapped(pieces)]
    assert all(t in got for t in mid)
    # alone on its page (no wrap to compare with), the column's spacing proves nothing
    assert len(E._join_wrapped(_stack(mid, 480.0, [25.2], top=344.4, base=20))) == 1


def test_the_first_item_of_a_column_under_a_bar_is_no_caption():
    items = ["Water Stewardship", "Afforestation", "Climate Smart Villages", "Renewable Energy", "Green Buildings"]
    texts = E._join_wrapped(_stack(items, 200.0, [25.2]) + _stack(["Forestry", "Women Empowerment", "Primary Education",
                                                                   "Vocational Education"], 480.0, [19.2], base=20))
    bar = (96.0, 317.0, 297.0, 333.0)            # a strip drawn over the column, right above its first item
    assert E._captions_under([bar], texts, [], set()) == {}
    # a short name under a photo, with nothing set one a line under it, is still its caption
    photo = (96.0, 200.0, 297.0, 333.0)
    name = _piece(40, "Water Stewardship", 334.0, centre=200.0)
    got = E._captions_under([photo], [name], [], set())
    assert got and got[0][0] is name


def test_a_column_of_items_reads_where_the_whole_column_stands():
    # quadrants side by side: a column of items (its first line a little lower than the block
    # beside it starts) is read before the block on its right, as the whole column stands level with it
    col = [_piece(k, t, 410 + 19.2 * k, centre=600.0) for k, t in enumerate(
        ["Consumer insights", "Brand campaigns", "Sales operations enablement", "E-commerce"])]
    for e in col[1:]:
        e.meta["after_break"] = e.meta["item"] = True     # (as _join_wrapped marks a column's next items)
    right = E.Element("r", "text", (762.0, 400.0, 941.0, 488.0), text="Structural Cost Advantage Reduced distance",
                      html="x", size=16.0, lines=5)
    got = [e.id for e in E.reading_order([right] + col)]
    assert got == ["t0", "t1", "t2", "t3", "r"]

"""On the web page, the items of a column set one a line stay one paragraph each."""
from app.render import elements as E
from app.render import web_layout


def _piece(i, text, y, item=False):
    w = 8.0 * len(text)
    e = E.Element(f"t{i}", "text", (600 - w / 2, y, 600 + w / 2, y + 16), text=text, html=text, size=16.0)
    if item:
        e.meta["after_break"] = e.meta["item"] = True
    return e


def test_items_of_a_column_are_runs_of_their_own():
    items = ["Consumer insights", "Brand campaigns", "Sales operations enablement", "E-commerce"]
    els = [_piece(k, t, 410 + 19.2 * k, item=k > 0) for k, t in enumerate(items)]
    b = web_layout._Builder(els)
    assert [[e.id for e in r] for r in b.runs(els)] == [["t0"], ["t1"], ["t2"], ["t3"]]
    # a paragraph's wrapped lines, each its own block, are still one run
    lines = [_piece(10 + k, t, 410 + 19.2 * k) for k, t in enumerate(["Robust growth in the", "packaging business", "drove the results"])]
    assert len(web_layout._Builder(lines).runs(lines)) == 1

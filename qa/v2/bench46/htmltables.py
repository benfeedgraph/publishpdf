"""Stdlib-only HTML reader for the 46-figure benchmark: visible text, page sections, tables as grids.

    tables(html) -> [Table]: each table with caption, grid rows (colspan/rowspan expanded), the
    text just before it, the data-page of the cell's nearest page marker.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

SKIP = {"script", "style", "noscript", "template"}
VOID = {"br", "img", "hr", "meta", "link", "input", "wbr", "source", "col", "area", "base", "embed", "param", "track"}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent", "text")

    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent, self.children, self.text = tag, dict(attrs), parent, [], None

    def iter(self):
        yield self
        for c in self.children:
            if isinstance(c, Node):
                yield from c.iter()

    def text_content(self, sep=" ") -> str:
        out = []

        def walk(n):
            for c in n.children:
                if isinstance(c, str):
                    out.append(c)
                elif c.tag not in SKIP:
                    if c.tag in ("br", "p", "div", "li", "tr", "td", "th", "tspan", "text"):
                        out.append(" ")
                    walk(c)
        walk(self)
        return re.sub(r"\s+", " ", sep.join(out) if sep != " " else "".join(out)).strip()


class Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", [], None)
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        n = Node(tag, attrs, self.cur)
        self.cur.children.append(n)
        if tag not in VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def parse(html: str) -> Node:
    t = Tree()
    t.feed(html)
    return t.root


def grid(table: Node) -> list[list[dict]]:
    """Rows of cells {text, th, row_index}; colspans repeat the cell, rowspans carry it down."""
    rows = []
    for tr in table.iter():
        if tr.tag != "tr":
            continue
        # skip rows of a nested table
        p = tr.parent
        while p is not None and p.tag != "table":
            p = p.parent
        if p is not table:
            continue
        rows.append([c for c in tr.children if isinstance(c, Node) and c.tag in ("td", "th")])
    out: list[list[dict]] = []
    carry: dict[int, tuple[dict, int]] = {}
    for r in rows:
        line: list[dict] = []
        col = 0
        cells = list(r)
        while cells or any(k >= col for k in carry):
            if col in carry:
                cell, left = carry[col]
                line.append(cell)
                if left <= 1:
                    del carry[col]
                else:
                    carry[col] = (cell, left - 1)
                col += 1
                continue
            if not cells:
                break
            c = cells.pop(0)
            span = int(c.attrs.get("colspan") or 1)
            rspan = int(c.attrs.get("rowspan") or 1)
            cell = {"text": c.text_content(), "th": c.tag == "th", "node": c}
            for k in range(span):
                line.append(cell)
                if rspan > 1:
                    carry[col] = (cell, rspan - 1)
                col += 1
        out.append(line)
    return out

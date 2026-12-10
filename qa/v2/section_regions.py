"""Read a physical page's text when it continues into another published HTML section."""
from collections import defaultdict
from html.parser import HTMLParser
import re


class SectionText(HTMLParser):
    VOID = set("area base br col embed hr img input link meta param source track wbr".split())
    SKIP = {"script", "style", "noscript", "template", "nav", "footer"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.section = self.page = None
        self.allowed = set()
        self.section_depth = self.skip_depth = self.marker_depth = 0
        self.parts = defaultdict(list)
        self.heading_depth = 0
        self.heading = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag not in self.VOID:
            self.stack.append(tag)
        depth = len(self.stack)
        if not self.section and not self.skip_depth:
            if tag == "h1" and "web-sec-title" in (a.get("class") or "").split() and "main" in self.stack:
                self.heading, self.heading_depth = [], depth
            elif not self.heading_depth and tag != "section":
                self.heading = []
        if tag == "section" and a.get("data-section") and "main" in self.stack:
            pages = (a.get("data-pages") or "").split()
            if pages and all(n.isdecimal() for n in pages):
                self.allowed = {int(n) for n in pages}
                self.section, self.section_depth, self.page = a["data-section"], depth, int(pages[0])
                for n in self.allowed:
                    self.parts[(n, self.section)]
                self.parts[(self.page, self.section)].extend(self.heading)
                self.heading = []
        if not self.section or self.skip_depth:
            return
        anchor = re.fullmatch(r"p(\d+)", a.get("id") or "")
        if anchor:
            self.page = int(anchor[1]) if int(anchor[1]) in self.allowed else None
        if tag == "tbody" and (a.get("data-page") or "").isdecimal():
            self.page = int(a["data-page"]) if int(a["data-page"]) in self.allowed else None
        if tag == "p" and "v2-pm" in (a.get("class") or "").split() and a.get("data-nocheck") == "page":
            self.marker_depth = depth
        if tag not in self.VOID and (tag in self.SKIP or "data-nocheck" in a):
            self.skip_depth = depth

    def handle_endtag(self, tag):
        if tag not in self.stack:
            return
        while self.stack.pop() != tag:
            pass
        if len(self.stack) < self.heading_depth:
            self.heading_depth = 0
        if len(self.stack) < self.section_depth:
            self.section = self.page = None
            self.section_depth = 0
        if len(self.stack) < self.skip_depth:
            self.skip_depth = 0
        if len(self.stack) < self.marker_depth:
            self.marker_depth = 0

    def handle_data(self, data):
        if self.heading_depth and not self.skip_depth and data.strip():
            self.heading.append(data)
        if self.marker_depth and len(self.stack) == self.marker_depth:
            marker = re.match(r"^\s*Page\s+(\d+)\b", data)
            if marker:
                self.page = int(marker[1]) if int(marker[1]) in self.allowed else None
        if self.section and self.page and not self.skip_depth and data.strip():
            self.parts[(self.page, self.section)].append(data)


def split_page_text(statics):
    """Only pages explicitly represented by multiple distinct source sections. Aliases count once."""
    owners = defaultdict(set)
    for parsed in statics.values():
        for section, pages in parsed.section_pages.items():
            for n in pages:
                owners[n].add(section)
    split = {page for page, sections in owners.items() if len(sections) > 1}
    if not split:
        return {}
    parts = defaultdict(dict)
    for path in sorted(statics, key=lambda p: p == ""):
        html = statics[path].raw
        if not any(split.intersection(pages) for pages in statics[path].section_pages.values()):
            continue
        reader = SectionText()
        reader.feed(html)
        reader.close()
        for (page, section), words in reader.parts.items():
            parts[page].setdefault(section, " ".join(words))
    return {page: " ".join(sections.values()) for page, sections in parts.items() if len(sections) > 1}

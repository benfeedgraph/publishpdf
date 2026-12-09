"""A section whose page prints no title (assemble's "new_topic" join: the untitled-page check found a topic of its
own) is named by its page, "Page N": on its web page that name is page furniture, like the page marker
(data-nocheck), and the page's machine-readable copies (<title>, og:title) may carry its number."""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.render import site_v2
from app.render import theme as theming
from app.v2 import build as v2build
from app.v2.verify import v1_view

FIX = Path(__file__).parent / "fixtures" / "v2"


def _issues(doc: dict) -> tuple[dict, list]:
    files = site_v2.render_report_v2(doc, theme=theming.validate({}))
    shown = {**v1_view(doc, {}), "metadata": doc["metadata"], "figures": doc["figures"]}
    visible, machine = v2build.web_page_check(shown, files)
    return files, sorted(str(i.actual) for i in visible + machine)


def test_a_section_with_no_printed_title_is_named_by_its_page_and_passes_the_web_checks():
    doc = json.loads((FIX / "deck.json").read_text())
    for p in doc["pages"]:
        p.setdefault("method", "text_layer")
    _, titled = _issues(doc)
    s = next(x for x in doc["sections"] if x["heading_text"] == "Macro environment")
    page = s["pages"][0]
    s["heading"], s["heading_ids"], s["heading_text"] = [], [], ""
    files, untitled = _issues(doc)
    html = next(v.decode() for k, v in files.items() if k.endswith(f"/page-{page}/index.html") or
                (k.endswith(".html") and f">Page {page}</h1>" in v.decode()))
    assert re.search(rf'<h1 class="web-sec-title" id="[^"]+" data-nocheck="page">Page {page}</h1>', html)
    assert re.search(rf"<title>Page {page} ", html)
    assert untitled == titled                   # (no finding of its own: the page's number is its name)

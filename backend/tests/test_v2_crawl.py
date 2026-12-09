"""What crawlers read on the v2 web edition beyond its text (app/render/crawl_v2.py): meta
descriptions from each page's own words, alt text on every picture, JSON-LD with a Dataset for every
chart and table (its address an element of its page, what it measures, its values as CSV), and no
number outside a figure element. Pure rendering on the hand-made fixtures (tests/fixtures/v2)."""

from __future__ import annotations

import copy
import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from app import validation
from app.render import crawl_v2, site, site_v2
from app.render import theme as theming

FIX = Path(__file__).parent / "fixtures" / "v2"
THEME = theming.validate({})
O = site.ORIGIN_PLACEHOLDER


def load(name: str) -> dict:
    return json.loads((FIX / name).read_text())


def pictures() -> dict[str, bytes]:
    return {f"images/{p.name}": p.read_bytes() for p in (FIX / "images").glob("*.png")}


class Page(HTMLParser):
    """A page as a crawler without JavaScript reads it."""

    def __init__(self):
        super().__init__()
        self.skip, self.text, self.ids, self.imgs, self.desc, self.ld, self.h1 = 0, [], set(), [], [], [], 0
        self._ld = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids.add(a["id"])
        if tag in ("script", "style"):
            self.skip += 1
            if a.get("type") == "application/ld+json":
                self._ld = []
        if tag == "img":
            self.imgs.append(a)
        if tag == "meta" and a.get("name") == "description":
            self.desc.append(a.get("content") or "")
        if tag == "h1":
            self.h1 += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip -= 1
            if self._ld is not None:
                self.ld.append(json.loads("".join(self._ld).replace("<\\/", "</")))
                self._ld = None

    def handle_data(self, data):
        if self._ld is not None:
            self._ld.append(data)
        elif not self.skip:
            self.text.append(data)


def pages(files: dict) -> dict[str, Page]:
    out = {}
    for k, v in files.items():
        if k.endswith(".html"):
            p = Page()
            p.feed(v.decode())
            out[k] = p
    return out


def words(s: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", s.lower()))


@pytest.fixture(scope="module", params=["deck.json", "statements.json", "assembled_demo.json"])
def built(request):
    doc = load(request.param)
    return doc, site_v2.render_report_v2(doc, theme=THEME, images=pictures())


# ------------------------------------------------------------------ words without numbers


def test_labels_are_the_reports_own_number_words_and_its_section_titles():
    doc = {"metadata": {"company": "Acme", "period_label": "Q2 FY27", "fiscal_year": 2027},
           "sections": [{"heading_text": "Results for (FY2026)"}, {"heading_text": "Outlook"}]}
    assert crawl_v2.labels(doc) == {"Q2", "FY27", "2027", "FY2026"}


def test_words_leave_numbers_out_but_keep_report_labels():
    allowed = {"Q2", "FY27"}
    assert crawl_v2.safe("Sunfeast 25gm Protein Bar", allowed) == "Sunfeast Protein Bar"
    assert crawl_v2.safe("Q2 FY27 results grew 8.2%", allowed) == "Q2 FY27 results grew"
    assert crawl_v2.whole("2010-19 average", allowed) == ""          # a name missing a word isn't the name
    assert crawl_v2.whole("Q2 FY27 revenue", allowed) == "Q2 FY27 revenue"
    assert crawl_v2.tidy("▪ Classic • Gold Flake") == "Classic Gold Flake"


def test_a_sentence_gives_its_words_up_to_its_first_number():
    figures = {"f1": {"raw": "8.2%"}, "f2": {"raw": "21,256"}}
    runs = [{"t": "Net revenue grew strongly across all the segments by "}, {"f": "f1"}, {"t": " to "}, {"f": "f2"},
            {"t": " crore. Demand improved in rural markets."}]
    assert crawl_v2.sentences(runs, figures, set()) == ["Net revenue grew strongly across all the segments by …",
                                                        "Demand improved in rural markets."]
    assert crawl_v2.lead(runs, figures, set()) == "Net revenue grew strongly across all the segments by"


def test_a_cut_description_keeps_a_label_a_word_of_its_own():
    text = "word " * 40 + "FY27 more words here"
    out = crawl_v2._cap(text, 155)
    assert len(out) <= 155 and out.endswith("…")
    assert not re.search(r"\d…", crawl_v2._cap("x" * 150 + " FY27 tail end", 155))


# ------------------------------------------------------------------ descriptions


def test_a_description_is_the_sections_own_words_without_numbers():
    doc = site_v2.normalise(load("deck.json"))
    allowed = crawl_v2.labels(doc)
    for s in doc["sections"]:
        d = crawl_v2.describe([s], doc)
        assert d and len(d) <= crawl_v2.DESCRIPTION_MAX
        assert not [t for t in re.findall(r"\S*\d\S*", d) if t.strip(",.;:()") not in allowed], d


def test_a_section_of_tables_is_described_by_its_row_names():
    doc = site_v2.normalise(load("statements.json"))
    s = next(s for s in doc["sections"] if any(b["type"] == "table" for b in s["blocks"]))
    t = next(b for b in s["blocks"] if b["type"] == "table")
    rows = crawl_v2._row_names(t, doc["figures"], crawl_v2.labels(doc))
    d = crawl_v2.describe([s], doc)
    assert rows and rows[0] in d


def test_descriptions_are_never_repeated_across_pages():
    doc = site_v2.normalise(load("deck.json"))
    twin = copy.deepcopy(doc["sections"][1])
    used: set[str] = set()
    a = crawl_v2.describe([doc["sections"][1]], doc, used)
    b = crawl_v2.describe([twin], doc, used)
    assert a != b and b.startswith(twin["heading_plain"])


def test_a_home_page_is_described_by_what_it_shows():
    doc = site_v2.normalise(load("deck.json"))
    d = crawl_v2.describe([], doc, more=["Highlights", "Segment Revenue", "Margin bridge"])
    assert d.startswith("Highlights, Segment Revenue, Margin bridge")


# ------------------------------------------------------------------ alt text


def test_every_picture_gets_alt_text_from_its_pages_words_without_numbers():
    doc = load("deck.json")
    s = doc["sections"][-1]
    s["blocks"].insert(1, {"id": "hx", "type": "heading", "level": 2, "runs": [{"t": "Our brands"}],
                           "source": {"page": 14}})
    logo = next(b for b in s["blocks"] if b.get("image_kind") == "logo")
    logo["alt"] = ""                                              # no alt: the heading printed before it
    photo = next(b for b in s["blocks"] if b.get("image_kind") == "photo")
    photo["alt"] = "Farmers at 25 collection centres"             # a number: left out
    doc = site_v2.normalise(doc)
    crawl_v2.fill_alt(doc)
    logo = next(b for b in doc["sections"][-1]["blocks"] if b["id"] == logo["id"])
    photo = next(b for b in doc["sections"][-1]["blocks"] if b["id"] == photo["id"])
    assert logo["alt"] == "Our brands"
    assert photo["alt"] == "Farmers at collection centres"


def test_a_picture_inside_a_tile_takes_the_tiles_label():
    doc = {"metadata": {"company": "Acme", "period_label": "Q2 FY27"}, "figures": {"f1": {"raw": "12%"}},
           "pages": [{"page": 2, "title": "Highlights"}],
           "sections": [{"id": "s1", "heading_plain": "Highlights", "blocks": [
               {"type": "kpi_tiles", "source": {"page": 2}, "tiles": [
                   {"value": [{"f": "f1"}], "label": [{"t": "Revenue growth"}],
                    "pics": [{"file": "images/a.png", "key": "a.png", "alt": ""}]}]}]}]}
    crawl_v2.fill_alt(doc)
    assert doc["sections"][0]["blocks"][0]["tiles"][0]["pics"][0]["alt"] == "Revenue growth"


# ------------------------------------------------------------------ the rendered pages


def test_every_web_page_has_one_h1_one_own_words_description_and_canonical(built):
    doc, files = built
    seen = set()
    for k, p in pages(files).items():
        assert p.h1 == 1, k
        assert len(p.desc) == 1 and p.desc[0], k
        d = p.desc[0]
        assert d not in seen, (k, d)
        seen.add(d)
        own = words(" ".join(p.text) + " " + " ".join(i.get("alt") or "" for i in p.imgs))
        meta = words(" ".join(str(v) for v in doc["metadata"].values() if isinstance(v, str)))
        dw = [w for w in words(d) if w not in meta]
        assert not dw or sum(w in own for w in dw) >= 0.9 * len(dw), (k, d)


def test_every_image_has_alt_text_from_the_page(built):
    _, files = built
    n = 0
    for k, p in pages(files).items():
        for im in p.imgs:
            if im.get("aria-hidden") == "true" or im.get("role") == "presentation":
                continue
            n += 1
            assert (im.get("alt") or "").strip(), (k, im.get("src"))
    assert n or built[0]["metadata"]["company"]


def test_every_chart_and_table_has_a_dataset_with_its_anchor_variables_and_values(built):
    doc, files = built
    doc = site_v2.normalise(doc)
    want = {b["id"] for s in doc["sections"] for b in s["blocks"] if b["type"] in ("chart", "table")}
    got = set()
    ps = pages(files)
    for k, p in ps.items():
        for g in p.ld:
            types = {n["@type"] for n in g["@graph"]}
            assert {"WebPage", "Report"} <= types, k
            for d in (n for n in g["@graph"] if n["@type"] == "Dataset"):
                path, frag = d["url"][len(O) + 1:].split("#")
                assert path + "index.html" == k and frag in p.ids, (k, d["url"])
                assert d["variableMeasured"] and all(v["name"] for v in d["variableMeasured"]), d["name"]
                assert len(d["description"]) >= 50
                for x in d["distribution"]:
                    assert x["contentUrl"][len(O) + 1:] in files
                got.add(frag)
    assert got == want


def test_the_crawl_layer_adds_no_number_validation_would_block(built):
    doc, files = built
    issues = validation.check_bundle(doc, files)
    assert not issues, [(i.message, i.actual) for i in issues[:8]]


# ------------------------------------------------------------------ after rendering


def test_a_dataset_whose_block_isnt_on_its_page_points_at_the_pages_anchor_or_goes():
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "WebPage", "@id": f"{O}/r/a/#webpage"},
        {"@type": "Dataset", "@id": f"{O}/r/a/#b1", "url": f"{O}/r/a/#b1", "isBasedOn": f"{O}/r/source.pdf#page=3",
         "distribution": [{"contentUrl": f"{O}/r/data/b1.csv"}]},
        {"@type": "Dataset", "@id": f"{O}/r/a/#b2", "url": f"{O}/r/a/#b2", "isBasedOn": f"{O}/r/source.pdf#page=9",
         "distribution": [{"contentUrl": f"{O}/r/data/b2.csv"}]},
        {"@type": "Dataset", "@id": f"{O}/r/a/#b3", "url": f"{O}/r/a/#b3", "isBasedOn": f"{O}/r/source.pdf#page=3",
         "distribution": [{"contentUrl": f"{O}/r/data/missing.csv"}]},
    ]}
    html = ('<p id="p3"></p><figure id="b3"></figure><script type="application/ld+json">'
            + json.dumps(ld) + "</script>")
    files = {"r/a/index.html": html.encode(), "r/data/b1.csv": b"x", "r/data/b2.csv": b"x"}
    out = crawl_v2.finish(files, "/r/")
    g = json.loads(re.search(r'json">(.*?)</script>', out["r/a/index.html"].decode()).group(1))["@graph"]
    ds = {d.get("url"): d for d in g if d["@type"] == "Dataset"}
    assert f"{O}/r/a/#p3" in ds and "@id" not in ds[f"{O}/r/a/#p3"]     # b1: not on the page -> the page's anchor
    assert not any(u.endswith("#b2") or u.endswith("#p9") for u in ds)      # b2: nowhere to point -> left out
    assert "distribution" not in ds[f"{O}/r/a/#b3"]                         # b3: its file isn't in the bundle

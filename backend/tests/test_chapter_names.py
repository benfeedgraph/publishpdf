"""A chapter's name in the contents (and its web page's title and address) names something:

  - a heading that names nothing ("001", a roman numeral, none) is never a chapter's name;
  - the name written for it by the model (chapter_names, asked once per document) comes first;
  - without one, the chapter's first heading that names something;
  - the exact edition (every PDF page as printed) names its chapters the same way.
"""

from __future__ import annotations

import json

from app.render import site_exact, site_v2
from app.v2 import build as v2build
from app.v2 import label as lb


def test_a_heading_with_no_words_names_nothing():
    for weak in ("001", "02.", "IV", "iii", "", "•", "A1", "FY25"):
        assert site_v2.weak_name(weak), weak
    for good in ("Enduring Value", "Q4 FY2025", "CEO", "Page 3", "Our Businesses"):
        assert not site_v2.weak_name(good), good


def _sec(k: int, page: int, heading: str, blocks: list[dict]) -> dict:
    return {"id": f"s{k}", "slug": f"sec-{k}", "heading_plain": heading, "first_page": page, "pages": [page],
            "blocks": [{"id": f"s{k}m", "type": "page_marker"}] + blocks}


def _deck(names: dict | None = None) -> dict:
    doc = {"metadata": {"source_pdf": {"page_count": 30}}, "figures": {}, "sections": [
        _sec(1, 1, "Annual Report 2025", [{"id": "s1b1", "type": "paragraph"}]),
        _sec(2, 2, "001", []),                                                 # a divider: its number only
        _sec(3, 3, "Enduring Value", [{"id": "s3b1", "type": "paragraph"}]),
        _sec(4, 9, "002", [{"id": "s4b0", "type": "heading", "runs": [{"t": "Board's Report"}]},
                           {"id": "s4b1", "type": "paragraph"}]),
        _sec(5, 20, "003", [{"id": "s5b1", "type": "paragraph"}])]}
    if names is not None:
        doc["chapter_names"] = names
    return doc


def test_a_numbered_divider_is_named_by_its_chapter_s_first_real_heading():
    titles = [c["title"] for c in site_v2.chapters(_deck(), None)]
    # (a chapter with no heading that names anything keeps its page's number: nothing better is known)
    assert titles == ["Annual Report 2025", "Enduring Value", "Board's Report", "003"]


def test_the_written_name_comes_first_and_gives_the_web_page_its_address():
    names = {"s2": "Our Enduring Value", "s5": "Financial Statements"}
    titles = [c["title"] for c in site_v2.chapters(_deck(names), None)]
    assert titles == ["Annual Report 2025", "Our Enduring Value", "Board's Report", "Financial Statements"]
    # the address too, as normalise makes it (only for a heading that names nothing)
    doc = {"metadata": {}, "figures": {}, "chapter_names": {"s1": "Overview", "s2": "Ignored"},
           "sections": [{"id": "s1", "heading": [{"t": "001"}], "blocks": []},
                        {"id": "s2", "heading": [{"t": "Strategy"}], "blocks": []}]}
    assert [s["slug"] for s in site_v2.normalise(doc)["sections"]] == ["overview", "strategy"]


def test_the_exact_edition_names_an_outline_s_numbers_the_same_way():
    doc = _deck({"s5": "Financial Statements"})
    doc["pages"] = [{"page": 20, "title": "Standalone Balance Sheet"}]
    starts = [(1, "Cover"), (2, "001"), (9, "002"), (20, "003")]
    got = site_exact._named(doc, starts, 30)
    assert got == [(1, "Cover"), (2, "Enduring Value"), (9, "002"), (20, "Financial Statements")]


def test_the_model_names_only_the_chapters_that_need_it_once():
    schema = {"schema_version": "2.0", "figures": {},
              "metadata": {"company": "Acme", "report_type": "annual_report", "fiscal_year": 2025, "period": "fy",
                           "source_pdf": {"page_count": 30}},
              "pages": [{"page": 2}, {"page": 3}],
              "sections": [
                  {"id": "s1", "pages": [2], "heading": [{"t": "001"}], "heading_ids": ["p2-t1"], "blocks": []},
                  {"id": "s2", "pages": [3], "heading": [{"t": "Built to last"}], "heading_ids": ["p3-t1"], "blocks": [
                      {"id": "b1", "type": "paragraph", "runs": [{"t": "Our brands reach 250 million homes."}],
                       "ids": ["p3-t2"], "source": {"page": 3, "bbox": [0, 0, 1, 1]}}]},
                  {"id": "s3", "pages": [4], "heading": [{"t": "Strategy"}], "heading_ids": ["p4-t1"], "blocks": [
                      {"id": "b2", "type": "paragraph", "runs": [{"t": "Growth"}], "ids": ["p4-t2"],
                       "source": {"page": 4, "bbox": [0, 0, 1, 1]}}]}]}
    todo = v2build.chapters_to_name(schema)
    assert [c["id"] for c in todo] == ["s1"]
    assert "Built to last" in todo[0]["text"] and "250 million homes" in todo[0]["text"]
    asked = []

    def call(parts, sch, *, provider, **_):
        asked.append(parts[0]["text"])
        answer = {"names": [{"id": "s1", "title": "“Built to Last.”"}, {"id": "s3", "title": "Not asked"},
                            {"id": "s9", "title": "Unknown"}]}
        return {"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}],
                "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 9}}
    prov = lb.Provider("gemini", "test-model", "k", "", 1)
    names, usage = v2build.name_chapters(schema, "sha", provider=prov, cache_dir="", call=call)
    assert names == {"s1": "Built to Last"}
    assert usage["calls"] == 1 and usage["in"] == 120 and len(asked) == 1
    # a model that names nothing usefully: nothing kept
    def junk(parts, sch, *, provider, **_):
        return {"candidates": [{"content": {"parts": [{"text": json.dumps({"names": [{"id": "s1", "title": "01"}]})}]}}]}
    assert v2build.name_chapters(schema, "sha2", provider=prov, cache_dir="", call=junk)[0] == {}


def _bookmarked_pdf() -> bytes:
    """A 30-page PDF whose bookmarks are only numbers, as some annual reports have."""
    import pymupdf
    pdf = pymupdf.open()
    for n in range(1, 31):
        page = pdf.new_page()
        text = {1: "Enduring Value  Annual Report", 2: "ITC: Building a Future-Forward Enterprise for a Viksit Bharat",
                14: "Report of the Board of Directors and Management Discussion"}.get(n, f"Text of page {n}")
        page.insert_text((50, 80), text, fontsize=11)
    pdf.set_toc([[1, "001", 2], [1, "002", 14]])
    return pdf.tobytes()


def test_the_exact_edition_s_numbered_bookmarks_are_named_from_what_their_pages_print():
    pdf = _bookmarked_pdf()
    schema = {"schema_version": "2.0", "figures": {}, "sections": [],
              "metadata": {"company": "ITC", "report_type": "annual_report", "fiscal_year": 2026, "period": "fy",
                           "source_pdf": {"page_count": 30}}}
    todo = site_exact.chapters_to_name(schema, pdf, [])
    assert [c["id"] for c in todo] == ["page:2", "page:14"]
    assert "Viksit Bharat" in todo[0]["text"] and "Board of Directors" in todo[1]["text"]

    def call(parts, sch, *, provider, **_):
        answer = {"names": [{"id": "page:2", "title": "Building a Future-Forward Enterprise"},
                            {"id": "page:14", "title": "Board's Report"}]}
        return {"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}]}
    prov = lb.Provider("gemini", "test-model", "k", "", 1)
    names, _ = v2build.name_chapters(schema, "sha", provider=prov, cache_dir="", call=call, todo=todo)
    assert names == {"page:2": "Building a Future-Forward Enterprise", "page:14": "Board's Report"}

    named = {**schema, "chapter_names": {**names, site_exact.NAMED_MARK: ""}}
    starts, source = site_exact.chapter_starts(site_v2.normalise(named), pdf, [], 30)
    assert source == "outline"
    assert starts == [(2, "Building a Future-Forward Enterprise"), (14, "Board's Report")]
    chs = site_exact.chapters(site_v2.normalise(named), pdf, [], 30)
    assert [c["title"] for c in chs][1:] == ["Building a Future-Forward Enterprise", "Board's Report"]
    assert chs[2]["slug"] == "board-s-report" or chs[2]["slug"].startswith("board")

"""Round 11 (sr11c): a paragraph set right under a bullet joins it as the bullet's wrapped line only
when it starts right of the bullet's mark (under its text); a paragraph set at the list's edge,
flush with the marks, is a paragraph of its own (app/render/story.py mend_lists, _set_in_from): the
sustainability report's p17 "ESG topics to be contextualised …" no longer runs into "• Enterprise
Risk Management System", p13's "The engagement approach …" into "• Experts & Knowledge Partners",
p14's "Key Issues" into the point over it."""

from __future__ import annotations

from app.render import story


def _p(i, text, bbox):
    return {"id": i, "type": "paragraph", "runs": [{"t": text}], "source": {"page": 17, "bbox": list(bbox)}}


def test_a_paragraph_flush_with_the_marks_is_its_own():
    a = _p("a", "• Enterprise Risk Management System", (665, 435, 790, 445))
    b = _p("b", "ESG topics to be contextualised to ITC's business", (665, 454, 869, 488))
    assert [x["id"] for x in story.mend_lists([a, b])] == ["a", "b"]


def test_a_wrapped_line_under_the_bullets_text_still_joins():
    a = _p("a", "• FMCG-Others: revenue grew at a CAGR of 11% and Segment", (40, 100, 400, 110))
    b = _p("b", "Results grew at CAGR of 27%", (49, 111, 200, 121))
    out = story.mend_lists([a, b])
    assert [x["id"] for x in out] == ["a"] and out[0]["runs"][-1] == {"t": "Results grew at CAGR of 27%"}

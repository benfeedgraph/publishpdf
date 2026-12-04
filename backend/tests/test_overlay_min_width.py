"""A picture with words laid over it as HTML (.rf-vis-t, sized as a share of the picture's width) is
never shown so narrow that its smallest word drops under a readable size: it carries the width that
keeps that word at ai_layout.MIN_OVERLAY_PX (--mw, never past its natural width), and a row of cards,
tiles or a picture beside text holding it takes that width as its narrowest column (site.WEB_CSS)."""
import math
import re

from app.render import ai_layout, site
from app.render.elements import Element

W, H = 960.0, 540.0


def _word(text, s):
    return f'<span class="w" style="--x:10;--y:20;--s:{s};--ws:0.9;--k:0.95">{text}</span>'


def _label(id_, box, text):
    return Element(id_, "text", box, text=text, html=text, size=8.0, safe=True, lines=1)


def _chart(id_, x0, s=3.5):
    """A picture 276pt wide (441px natural) with two words on it, the smallest `s`% of its width."""
    labels = [_label(f"{id_}l1", (x0 + 20, 60, x0 + 40, 70), "48"), _label(f"{id_}l2", (x0 + 60, 60, x0 + 80, 70), "47")]
    return Element(id_, "picture", (x0, 50, x0 + 275.6, 132), meta={"labels": labels})


def _overlay(sizes):
    return lambda e: (f"clean/{e.id}", " ".join(_word(f"w{i}", s) for i, s in enumerate(sizes[e.id])), e.bbox)


def _style(html, cls):
    m = re.search(r'<div class="' + cls + r'"[^>]*style="([^"]*)"', html)
    return m.group(1) if m else ""


def test_the_smallest_word_sets_the_narrowest_width_never_past_the_natural_one():
    words = _word("Region", 4.3) + _word("India", 3.514)
    assert ai_layout.overlay_min_width(words, 441) == math.ceil(ai_layout.MIN_OVERLAY_PX * 100 / 3.514)
    # (word spacing, --ws, is not a size)
    assert ai_layout.overlay_min_width(_word("x", 5.0), 441) == 180
    # a word printed smaller than readable at the picture's own size: shown at its own size, not blown up
    assert ai_layout.overlay_min_width(_word("tiny", 1.0), 441) == 441
    assert ai_layout.overlay_min_width("", 441) == 0
    assert ai_layout.overlay_min_width('<span class="w">no size</span>', 441) == 0


def test_a_row_of_cards_with_words_on_their_pictures_carries_the_widest_minimum():
    a, b, c = _chart("p1", 20), _chart("p2", 330, s=3.6), _chart("p3", 640)
    secs = [{"type": "cards", "cards": [{"title": [], "body": [], "picture": e.id} for e in (a, b, c)]}]
    html = ai_layout.render(secs, [a, b, c], crop_url=lambda e: f"crop/{e.id}", W=W, H=H,
                            overlay=_overlay({"p1": [4.3, 3.5], "p2": [3.6], "p3": [3.9, 4.1]}))
    mws = [int(m) for m in re.findall(r'rf-vis" style="[^"]*--mw:(\d+)px', html)]
    assert mws == [258, 250, 231]                                     # 9px / smallest share of each
    assert "--mw:258px" in _style(html, "ai-cards")                   # the row: its widest


def test_a_picture_with_no_words_laid_over_it_sets_no_minimum():
    a = _chart("p1", 20)
    secs = [{"type": "cards", "cards": [{"title": [], "body": [], "picture": "p1"}]}]
    html = ai_layout.render(secs, [a], crop_url=lambda e: f"crop/{e.id}", W=W, H=H)
    assert "--mw" not in html


def test_a_gallery_and_a_picture_beside_text_carry_it_too():
    a, b = _chart("p1", 20), _chart("p2", 330)
    t = Element("t1", "text", (640, 60, 900, 80), text="Median age", html="Median age", size=12.0, safe=True, lines=1)
    over = _overlay({"p1": [3.0], "p2": [4.5]})
    gal = ai_layout.render([{"type": "gallery", "items": [{"picture": "p1", "caption": []}, {"picture": "p2", "caption": []}]}],
                           [a, b], crop_url=lambda e: f"crop/{e.id}", W=W, H=H, overlay=over)
    assert "--mw:300px" in _style(gal, "ai-gallery")
    med = ai_layout.render([{"type": "media", "picture": "p2", "side": "left", "body": [{"type": "paragraph", "ids": ["t1"]}]}],
                           [b, t], crop_url=lambda e: f"crop/{e.id}", W=W, H=H, overlay=over)
    assert 'class="ai-media ai-media-left" style="--mw:200px"' in med


def _block(css: str, at: str) -> str:
    """The @media block (or the top level) a rule starting at index `at` sits in."""
    depth, start = 0, None
    for i in range(at, -1, -1):
        ch = css[i]
        if ch == "}":
            depth += 1
        elif ch == "{":
            if depth == 0:
                start = css.rfind("\n", 0, i) + 1
                return css[start:i].strip()
            depth -= 1
    return ""


def test_the_web_css_makes_a_row_wrap_before_it_shrinks_such_a_picture():
    css = site.WEB_CSS
    # cards: the widest picture's minimum plus the card's own padding and border, capped at the column
    pad = re.search(r"\n\.ai-card\{padding:(\d+)px;border:(\d+)px", css)
    chrome = 2 * int(pad.group(1)) + 2 * int(pad.group(2))
    for sel in ('.ai-cards[style*="--mw"]{', '.ai-cards:has(.ai-chart)[style*="--mw"]{'):
        i = css.index(sel)
        rule = css[i:css.index("}", i)]
        assert f"var(--mw) + {chrome}px" in rule and ",100%)" in rule and "auto-fit" in rule
        assert _block(css, i).startswith("@media (min-width:761px)")   # phones keep one column
    i = css.index('.ai-gallery:not(.ai-pairs):has(.ai-chart)[style*="--mw"]{')
    assert "var(--mw)" in css[i:css.index("}", i)]
    assert '.ai-media:where([style*="--mw"]){grid-template-columns:repeat(auto-fit,minmax(min(var(--mw),100%),1fr))}' in css
    # the overlay words still scale with the picture (so --mw is what keeps them readable)
    assert "font-size:calc(var(--s)*1cqw)" in css

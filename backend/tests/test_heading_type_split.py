"""A heading and the phrase set with it in other type are two blocks of a rebuilt page, never one
heading run together (elements._split_type_runs): a line set under the heading in another size,
weight or colour, or a run of words beside it past a gap no word space leaves. A value over its
label, a sentence that runs on, and emphasis inside a line stay one block."""
from __future__ import annotations

from app.render.elements import _split_type_runs

WHITE, YELLOW, BLACK = 0xFFFFFF, 0xFFFF00, 0x000000


def span(text, x0, y0, size=19.0, bold=True, color=WHITE):
    return {"text": text, "size": size, "flags": 16 if bold else 0, "font": "F", "color": color,
            "bbox": (x0, y0, x0 + 0.5 * size * len(text), y0 + size)}


def line(*spans):
    return {"spans": list(spans), "bbox": (min(s["bbox"][0] for s in spans), min(s["bbox"][1] for s in spans),
                                           max(s["bbox"][2] for s in spans), max(s["bbox"][3] for s in spans)), "dir": (1, 0)}


def block(*lines):
    return {"type": 0, "lines": list(lines), "bbox": (min(ln["bbox"][0] for ln in lines), min(ln["bbox"][1] for ln in lines),
                                                      max(ln["bbox"][2] for ln in lines), max(ln["bbox"][3] for ln in lines))}


def bold(sp):
    return bool(sp["flags"] & 16)


def texts(blocks):
    return [" / ".join("".join(s["text"] for s in ln["spans"]) for ln in b["lines"]) for b in blocks]


def test_a_heading_over_a_line_in_another_colour_is_two_blocks():
    b = block(line(span("Addressable Market Expansion Potential :", 12, 21)),
              line(span("Amongst the highest in Indian FMCG space", 12, 43, color=YELLOW)))
    assert texts(_split_type_runs([b], bold)) == ["Addressable Market Expansion Potential :",
                                                  "Amongst the highest in Indian FMCG space"]


def test_a_title_and_its_tagline_on_one_line_past_a_gap_are_two_blocks():
    left = span("Global Growth moderating, divergences remain across Economies", 5, 30, size=16)
    right = span("India Remains Resilient", left["bbox"][2] + 28, 30, size=16, color=YELLOW)
    assert texts(_split_type_runs([block(line(left, right))], bold)) == [
        "Global Growth moderating, divergences remain across Economies", "India Remains Resilient"]


def test_emphasis_a_value_over_its_label_and_a_sentence_that_runs_on_stay_one_block():
    lead = span("Leading FMCG marketer ", 20, 90, size=16)
    rest = span("in India", lead["bbox"][2] + 2, 90, size=16, bold=False, color=BLACK)          # a word space apart
    value = block(line(span("8082 cr.", 40, 140, size=28)), line(span("Segment Revenue", 40, 172, size=16)))
    runs_on = block(line(span("Value Added Product", 470, 13, size=18)),
                    line(span("sustains robust growth trajectory", 470, 34, size=18, color=YELLOW)))
    wrapped = block(line(span("Strong growth in VAAP driven by Spices and", 20, 90, size=16)),
                    line(span("Fruits & Vegetables", 20, 110, size=16, bold=False, color=BLACK)))
    same = block(line(span("Branded Packaged Foods", 20, 90, size=16)), line(span("Businesses", 20, 110, size=16)))
    name = block(line(span("Fabelle", 20, 90, size=12)), line(span("India's first Ruby", 20, 104, size=12, bold=False, color=BLACK)))
    kpi = block(line(span("67 million+ kl", 20, 90, size=24)), line(span("Total Rainwater Harvesting Potential", 20, 118, size=11, bold=False)))
    blocks = [block(line(lead, rest)), value, runs_on, wrapped, same, name, kpi]
    assert len(_split_type_runs(blocks, bold)) == len(blocks)


def test_a_name_over_its_line_in_other_type_stays_one_label():
    brand = block(line(span("Sunrise", 20, 90, size=14)), line(span("Sattu Masala", 20, 108, size=10, bold=False, color=BLACK)))
    same_colour = block(line(span("Reporting Boundary", 20, 90, size=12)), line(span("Integrated reporting", 20, 106, size=12)))
    value = block(line(span("Network", 20, 90, size=14)), line(span("80+ kitchens", 20, 108, size=14, color=YELLOW)))
    assert len(_split_type_runs([brand, same_colour, value], bold)) == 3


def _pdf(text: str | None) -> bytes:
    import pymupdf
    doc = pymupdf.open()
    p = doc.new_page(width=960, height=540)
    p.insert_text((300, 300), "Q2 FY27 Results", fontname="hebo", fontsize=40)
    if text:
        p.insert_text((40, 500), text, fontname="helv", fontsize=12)
    return doc.tobytes()


def test_the_company_name_is_over_the_hero_only_when_the_first_page_prints_it():
    from app.render.site import company_printed
    assert company_printed(_pdf("ITC Limited, Virginia House, Kolkata"), 1, "ITC Limited")
    assert company_printed(_pdf("An ITC presentation"), 1, "ITC Limited")              # without its legal form
    assert not company_printed(_pdf(None), 1, "ITC Limited")                           # the logo only: no text
    assert not company_printed(_pdf("ITCs and others"), 1, "ITC Limited")              # whole words only
    assert company_printed(None, 1, "ITC Limited")                                     # no PDF: as before


def test_a_blank_bar_whose_words_are_text_elsewhere_is_not_a_picture():
    from app.render.elements import Element
    from app.render.site import bare_bars
    title = Element("t1", "text", (180, 70, 410, 85), text="ITC’s ranking amongst listed private sector cos.")
    bar = Element("p4", "picture", (135, 66, 630, 111), meta={"labels": [Element("l1", "text", (180, 70, 410, 85),
                                                                                    text="ITC’s ranking amongst listed")]})
    photo = Element("p5", "picture", (135, 120, 630, 300), meta={"labels": [Element("l2", "text", (180, 130, 260, 140), text="Clouds")]})
    backdrop = Element("p6", "picture", (0, 300, 960, 540), meta={"backdrop": True})
    empty = lambda e: ("u", "", e.bbox)                                                   # noqa: E731
    assert bare_bars([title, bar, photo, backdrop], empty, lambda e: e.id in ("p4", "p6")) == ["p4", "p6"]
    assert bare_bars([title, bar], lambda e: ("u", '<span class="w">ITC’s</span>', e.bbox), lambda e: True) == []
    assert bare_bars([title, bar, backdrop], empty, lambda e: False) == []                # a photo, not a flat bar


def test_a_shaded_bar_is_flat_and_a_photo_is_not():
    import random
    from PIL import Image
    from app.render.elements import flat_image
    bar = Image.new("RGB", (500, 45))
    for x in range(500):
        for y in range(45):
            g = 200 + int(40 * y / 45)                       # a grey bar shaded top to bottom
            bar.putpixel((x, y), (g, g, g) if 2 < y < 42 else (120, 120, 120))
    rng = random.Random(7)
    photo = Image.new("RGB", (200, 120))
    for x in range(200):
        for y in range(120):
            photo.putpixel((x, y), (rng.randrange(256), (x * 3) % 256, (y * 5 + x) % 256))
    assert flat_image(bar)
    assert not flat_image(photo)


def test_a_label_printed_over_the_same_label_in_another_colour_stays_one_block():
    """The same label set twice, one copy laid over the other in another colour and size (a white
    placeholder left under the slide's blue label), is no heading over its phrase: split, the
    two would show as two copies of one label. Set under the first line's baseline, or beside
    it, the second line is a phrase of its own."""
    blue = 0x002060

    def at(sp):
        sp["origin"] = (sp["bbox"][0], sp["bbox"][1] + 0.75 * sp["size"])      # baseline, as pymupdf gives it
        return sp

    under = at(span("DIY & Influencer led", 84, 93, size=20))
    over = at(span("DIY and Influencer led", 51, 102, size=24, color=blue))
    assert texts(_split_type_runs([block(line(under), line(over))], bold)) == ["DIY & Influencer led / DIY and Influencer led"]
    below = at(span("DIY and Influencer led", 51, 116, size=24, color=blue))
    assert texts(_split_type_runs([block(line(under), line(below))], bold)) == ["DIY & Influencer led", "DIY and Influencer led"]
    beside = at(span("Creating Brand Love", 382, 102, size=24, color=blue))
    assert texts(_split_type_runs([block(line(under), line(beside))], bold)) == ["DIY & Influencer led", "Creating Brand Love"]

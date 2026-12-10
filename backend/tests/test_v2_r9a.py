"""Round 9 (r9a): a legend's marks shown before their words."""

from __future__ import annotations

import re

import pymupdf

from app.render import site_v2
from app.render import theme as theming
from app.v2 import build as bd
from app.v2.assemble import assemble
from app.v2.run_assemble import attach_words

THEME = theming.validate({})
META = {"company_name": "Sample Co", "report_type": "annual_report", "fiscal_year": 2026, "period": "fy",
        "currency": "INR", "reporting_unit": "crore"}


def _pieces(data: bytes) -> list[dict]:
    from app.v2 import pieces as pc
    return [bd._for_assemble(pg) for pg in pc.pieces(data)]


def _legend_pdf() -> bytes:
    """A legend under the tiles, as sust p25 prints it: "(↗) Decline in KPI, (↘) Improvement in KPI", each
    mark a grey disc with a coloured arrow in it, and a footnote line opening with a plain dot (a bullet)."""
    d = pymupdf.open()
    pg = d.new_page(width=600, height=400)

    def mark(x, y, colour):
        sh = pg.new_shape()
        sh.draw_circle((x + 4, y + 4), 4)
        sh.finish(color=None, fill=(0.9, 0.9, 0.91))
        sh.draw_polyline([(x + 2, y + 6), (x + 6, y + 2), (x + 6, y + 5)])
        sh.finish(color=colour, fill=None, width=0.8, closePath=False)
        sh.commit()
    mark(40, 100, (0.92, 0.11, 0.18))
    pg.insert_text((50, 107.5), "Decline in KPI,", fontsize=8)
    mark(110, 100, (0.0, 0.6, 0.4))
    pg.insert_text((120, 107.5), "Improvement in KPI", fontsize=8)
    sh = pg.new_shape()
    sh.draw_circle((43, 126), 2)
    sh.finish(color=None, fill=(0.4, 0.4, 0.4))
    sh.commit()
    pg.insert_text((50, 129), "Goals cover the Company on a standalone basis.", fontsize=8)
    return d.tobytes()


def test_a_legends_marks_show_before_their_words_as_printed_and_a_bullet_does_not():
    # sust p25: the legend's marks were taken out of the tiles' cut (they go with the legend's words),
    # and the words were shown without them, "Decline in KPI, Improvement in KPI": the marks that say
    # which tile arrow is which were lost
    data = _legend_pdf()
    shown = _pieces(data)
    attach_words(data, shown)
    page = shown[0]
    ids = {t["text"]: t["id"] for t in page["text"]}
    # (each mark is one shape of two paths, the disc and its arrow, as the page's pieces group a mark
    # whose parts share a style; the bullet is one path)
    grey = [x for x in page["drawings"] if x["bbox"][3] <= 110]
    marks = []
    for x0 in (40, 110):
        parts = [x for x in grey if abs(x["bbox"][0] - x0) < 3]
        marks.append({"id": parts[0]["id"], "bbox": [min(p["bbox"][0] for p in parts), min(p["bbox"][1] for p in parts),
                                                     max(p["bbox"][2] for p in parts), max(p["bbox"][3] for p in parts)],
                      "fill": "#e6e7e8", "stroke": None, "paths": 2})
    bullet = next(x for x in page["drawings"] if x["bbox"][1] > 120)
    page["drawings"] = marks + [{**bullet, "paths": 1}]
    words = [i for t, i in ids.items() if "KPI" in t]
    note = next(i for t, i in ids.items() if t.startswith("Goals"))
    labels = [{"page": 1, "page_title": "", "title_ids": [], "page_role": "content", "blocks": [
        {"type": "paragraph", "ids": words}, {"type": "paragraph", "ids": [note]}]}]
    doc = assemble(shown, labels, bd.metadata(META, "0" * 64, 1))
    lp = [{**labels[0], "width": 600, "height": 400, "pieces": {k: page[k] for k in ("text", "images", "drawings")}}]
    files = site_v2.render_report_v2(doc, theme=THEME, pdf_bytes=data, pieces=lp)
    html = files["fy2026/annual-report/index.html"].decode()
    main = html[html.index("<main"):html.index("</main>")]
    legend = next(p for p in re.findall(r"<p>(.*?)</p>", main, re.S) if "Improvement" in p)
    got = re.findall(r'<span class="v2-mark-word"><svg[^>]*class="v2-mark"[^>]*>(.*?)</svg>([A-Za-z]+)</span> in KPI', legend, re.S)
    assert [w for _, w in got] == ["Decline", "Improvement"], legend
    for inner, _ in got:
        assert inner.count("<path") >= 2 and "<use" not in inner and "<image" not in inner   # (the mark alone)
    assert 'aria-hidden="true"' in legend
    assert "Decline in KPI," in re.sub(r"<[^>]+>", "", legend)                             # (the words as they were)
    foot = re.search(r"<p>([^<]*Goals cover.*?)</p>", main, re.S).group(1)
    assert "v2-mark" not in foot                     # (a one-path dot before words is a bullet: not shown)


def test_a_units_shape_behind_the_running_header_doesnt_stretch_its_cut():
    # sust p17: the step diagram owns a white shape of six paths: the glow behind its chevron and the
    # white pill under the running header ("Approach to Sustainability 2.0"); its box ran from the page's
    # top, so the cut did, with the header's dots and logo above the diagram
    from app.render import cutouts
    P = cutouts.Piece
    head = P("p17-t108", "text", (875.0, 34.8, 986.6, 43.8), {"text": "Approach to Sustainability 2.0"})
    white = P("p17-d8", "drawing", (626.5, 27.1, 1098.6, 329.4), {"fill": "#ffffff", "paths": 6})
    title = P("p17-t45", "text", (645.7, 142.4, 957.0, 167.3), {"text": "Step-by-step Approach for"})
    pic = P("p17-i1", "image", (648.0, 109.0, 882.0, 343.0), {})
    box = P("p17-d11", "drawing", (905.1, 631.6, 1150.3, 738.0), {"fill": "#efe5e8", "paths": 1})
    on_page = {p.id: p for p in (head, white, title, pic, box)}
    b = {"ids": ["p17-d8", "p17-t45", "p17-i1", "p17-d11"]}
    crop = (636.24, 109.0, 1150.31, 746.85)
    own = [white, title, pic, box]
    kept = site_v2._off_grounds(own, crop, b, on_page, [], ["p17-t108"])
    assert [p.id for p in kept] == ["p17-t45", "p17-i1", "p17-d11"]
    assert cutouts.area_of(kept, (0.0, 0.0, 1190.55, 841.89))[1] > 100      # (the cut starts at the diagram)
    assert site_v2._off_grounds(own, crop, b, on_page, [], []) == own           # (no header words on it: as it was)
    inside = P("p17-d8", "drawing", (640.0, 120.0, 900.0, 329.4), {"fill": "#ffffff", "paths": 6})
    assert site_v2._off_grounds([inside, title, pic, box], crop, b, on_page, [], ["p17-t108"]) == [inside, title, pic, box]


def test_a_regrouped_unit_keeps_the_running_headers_band_out_of_its_cut(monkeypatch):
    # sust p17: the step diagram is regrouped with its neighbours (regroup_units takes its pieces anew),
    # and the white shape under the running header came back with them: its cut still ran from the page's top
    from app.render import cutouts
    P = cutouts.Piece
    head = P("p17-t108", "text", (875.0, 34.8, 986.6, 43.8), {"text": "Approach to Sustainability 2.0"})
    white = P("p17-d8", "drawing", (626.5, 27.1, 1098.6, 329.4), {"fill": "#ffffff", "paths": 6})
    title = P("p17-t45", "text", (645.7, 142.4, 957.0, 167.3), {"text": "Step-by-step Approach for"})
    pic = P("p17-i1", "image", (648.0, 109.0, 882.0, 343.0), {})
    box = P("p17-d11", "drawing", (905.1, 631.6, 1150.3, 738.0), {"fill": "#efe5e8", "paths": 1})
    word = P("p17-t50", "text", (915.0, 650.0, 1100.0, 662.0), {"text": "Consolidate inputs from previous steps"})
    page = [head, white, title, pic, box, word]
    b = {"id": "s12b275", "type": "diagram", "ids": ["p17-d8", "p17-t45", "p17-i1", "p17-d11", "p17-t50"],
         "crop_bbox": [636.24, 109.0, 1150.31, 746.85], "source": {"page": 17}}
    doc = {"pages": [{"page": 17, "width": 1190.55, "height": 841.89, "header_footer_ids": ["p17-t108"], "title_ids": []}],
           "sections": [{"id": "s12", "blocks": [b]}]}
    real = site_v2.regroup_units

    def regrouped(*a, **k):
        out = real(*a, **k)
        out["s12b275"] = {"own": [white, title, pic, box, word], "far": [], "moved_out": {}}
        return out
    monkeypatch.setattr(site_v2, "regroup_units", regrouped)
    units = site_v2.plan_units(doc, {17: page})
    assert "s12b275" in units
    own = units["s12b275"]["own"]
    assert "p17-d8" not in {p.id for p in own}
    assert cutouts.area_of(own, (0.0, 0.0, 1190.55, 841.89))[1] > 100     # (the cut starts at the diagram)


def test_a_section_whose_content_is_a_cut_led_by_a_heading_is_a_web_page_of_its_own():
    # morgan p25: the page's tiles are cut as one panel led by its heading (the tiles taken into it);
    # the section counted as a divider (headings only) and p26's section was joined to its web page
    def sec(k, page, blocks):
        return {"id": f"s{k}", "slug": f"sec-{k}", "heading_plain": f"Section {k}", "first_page": page, "pages": [page],
                "blocks": [{"id": f"s{k}m", "type": "page_marker"}] + blocks}
    cut = {"id": "s2b2", "type": "heading", "cutout": {"kind": "svg", "svg": "<svg/>", "bbox": "0,0,9,9", "page": 2}}
    doc = {"metadata": {"source_pdf": {"page_count": 30}}, "sections": [
        sec(1, 1, [{"id": "s1b1", "type": "paragraph"}]),
        sec(2, 2, [{"id": "s2b1", "type": "heading"}, cut]),
        sec(3, 3, [{"id": "s3b1", "type": "diagram"}]),
        sec(4, 4, [{"id": "s4b1", "type": "heading"}]),            # (a divider: nothing under its title)
        sec(5, 5, [{"id": "s5b1", "type": "paragraph"}])]}
    got = [c["section_ids"] for c in site_v2.chapters(doc, None)]
    assert got == [["s1"], ["s2"], ["s3"], ["s4", "s5"]]


def test_a_headings_tab_at_the_top_of_a_picture_block_is_cut_on_its_own_so_the_columns_under_it_stand_in_a_row():
    # kotak p10: the labels gave the panel's tab ("Convenience & On-the-Go", printed on a dark tab
    # picture over both columns) to the first column's block; its cut, as wide as the panel, overlapped
    # the second column's ("Ready to Cook"), so the two never stood in one row
    from app.render import cutouts
    P = cutouts.Piece
    page = [P("p10-t12", "text", (714.7, 93.2, 888.4, 109.3), {"text": "Convenience & On-the-Go"}),
            P("p10-i19", "image", (697.1, 84.1, 905.8, 124.8), {}), P("p10-i20", "image", (661.1, 124.0, 736.2, 195.0), {}),
            P("p10-i21", "image", (720.2, 118.4, 799.0, 195.2), {}),
            P("p10-t13", "text", (699.8, 205.8, 774.0, 221.8), {"text": "Aashirvaad"}),
            P("p10-t14", "text", (687.6, 224.6, 786.3, 238.5), {"text": "On-the-Go Range"}),
            P("p10-i30", "image", (825.1, 118.3, 932.6, 197.9), {}),
            P("p10-t23", "text", (846.9, 202.5, 921.1, 218.6), {"text": "Aashirvaad"}),
            P("p10-t24", "text", (843.2, 221.3, 924.9, 235.3), {"text": "Ready to Cook"})]
    src = lambda: {"page": 10}  # noqa: E731
    img = lambda i: {"id": i, "file": f"images/{i}.png", "bbox": []}  # noqa: E731
    head = {"id": "s10b129", "type": "heading", "ids": ["p10-t12"], "source": src()}
    otg = {"id": "s10b130", "type": "image", "image_kind": "other_image", "source": src(),
           "images": [img("p10-i19"), img("p10-i20"), img("p10-i21")], "ids": ["p10-i19", "p10-i20", "p10-i21", "p10-t13", "p10-t14"]}
    rtc = {"id": "s10b131", "type": "image", "image_kind": "other_image", "source": src(),
           "images": [img("p10-i30")], "ids": ["p10-i30", "p10-t23", "p10-t24"]}
    doc = {"sections": [{"id": "s10", "blocks": [head, otg, rtc]}]}
    assert site_v2.split_tabs(doc, {10: page}, {})
    blocks = doc["sections"][0]["blocks"]
    assert [(b["id"], b["ids"]) for b in blocks] == [
        ("s10b129", ["p10-t12"]), ("s10b130t", ["p10-i19"]),
        ("s10b130", ["p10-i20", "p10-i21", "p10-t13", "p10-t14"]), ("s10b131", ["p10-i30", "p10-t23", "p10-t24"])]
    assert [im["id"] for im in blocks[1]["images"]] == ["p10-i19"] and [im["id"] for im in blocks[2]["images"]] == ["p10-i20", "p10-i21"]
    # (cut as printed, the two columns' cuts now stand side by side: one row)
    on = {p.id: p for p in page}

    def cut(b):
        u = cutouts.area_of([on[i] for i in b["ids"]], (0.0, 0.0, 960.0, 540.0))
        return {**b, "cutout": {"bbox": ",".join(f"{v:.2f}" for v in u), "page": 10}}
    s = {"plan": [{"b": cut(b)} for b in blocks[1:]]}
    site_v2._rows(s)
    assert [[m["id"] for m in it.get("row") or [it["b"]]] for it in s["plan"]] == [["s10b130t"], ["s10b130", "s10b131"]]
    # (a block whose top picture carries no heading's words is left whole)
    doc2 = {"sections": [{"id": "s10", "blocks": [{**otg, "ids": list(otg["ids"]), "images": list(otg["images"])}]}]}
    assert not site_v2.split_tabs(doc2, {10: [p for p in page if p.id != "p10-t12"]}, {})


def test_legend_mark_keeps_only_first_word_across_styles_figures_and_links():
    from app.render.story import linkify

    mark = {"t": "", "mk": "<svg></svg>"}
    runs = [mark, {"t": "En", "b": True}, {"t": "ergy target"}, mark,
            {"f": "rate"}, {"t": " ambition "}, mark, {"t": "www.example.org notes"}]
    assert linkify(runs, {"rate": {"raw": "S2.0"}}) == [
        mark, {"t": "En", "b": True}, {"t": "ergy", "mark_end": True}, {"t": " target"},
        mark, {"f": "rate", "mark_end": True}, {"t": " ambition "},
        mark, {"a": "https://www.example.org", "runs": [{"t": "www.example.org"}], "mark_end": True}, {"t": " notes"},
    ]


def test_a_repeated_printed_legend_recovers_only_the_same_vector_art():
    from app.render.cutouts import Piece

    pdf = pymupdf.open()
    page = pdf.new_page(width=350, height=250)
    pp = []
    blocks = []
    for i, case in enumerate(["known", "same", "bullet", "numeral", "recolour", "absent", "in_cut"]):
        x, y = 30, 14 + 30 * i
        if case in ("known", "same", "recolour", "in_cut"):
            color = (0, 0.5, 0) if case == "recolour" else (0.6, 0.2, 0.4)
            page.draw_circle((x + 4, y + 4), 4, color=None, fill=color)
            page.draw_circle((x + 4, y + 4), 2, color=None, fill=(1, 1, 1))
        elif case == "bullet":
            page.draw_circle((x + 4, y + 4), 4, color=None, fill=(0.6, 0.2, 0.4))
        elif case == "numeral":
            page.insert_text((x + 1, y + 7), "0", fontsize=8, color=(0.6, 0.2, 0.4))
        page.insert_text((x + 10, y + 7), "Goal for the year", fontsize=8)
        word = Piece("p1-t" + str(i), "text", (x + 10, y, x + 75, y + 9), {"text": "Goal for the year", "size": 8})
        pp.append(word)
        blocks.append({"id": case, "type": "paragraph", "source": {"page": 1}, "ids": [word.id],
                       "runs": [{"t": "Goal for the year"}]})
        if case == "known":
            pp.append(Piece("p1-d1", "drawing", (x, y, x + 8, y + 8), {"paths": 2}))
        if case == "in_cut":
            blocks.append({"id": "panel", "type": "diagram", "source": {"page": 1},
                           "cutout": {"page": 1, "bbox": f"{x-2},{y-2},{x+9},{y+9}"}})
    # The extractor grouped the remaining artwork into a larger piece, as on the printed spread.
    pp.append(Piece("p1-d2", "drawing", (28, 43, 80, 226), {"paths": 12}))
    doc = {"sections": [{"blocks": blocks}]}
    site_v2.inline_marks(doc, {1: pp}, {}, pdf.tobytes())
    pdf.close()
    marked = {block["id"] for block in blocks if any("mk" in run for run in block.get("runs", []))}
    assert marked == {"known", "same"}

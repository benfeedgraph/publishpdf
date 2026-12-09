"""A report's design read from its own PDF: the colours come from what the PDF draws (shapes,
text, pictures repeated on every page as its template), never from one-off photos; a report's
own PDF can be asked for without uploading it; and in a workspace that never saved a design
of its own, a new report starts in its PDF's design."""

from __future__ import annotations

import io

import pymupdf
import pytest
from PIL import Image

from app.render import analyze
from app.render import theme as theming
from tests.test_pipeline_e2e import admin_client, drain, upload  # noqa: F401

# These tests build reports with the old reader (or features on the schema it builds): PIPELINE_V2 off
# for them. Production builds only with v2 (tests/test_v2_only.py).
pytestmark = pytest.mark.usefixtures("old_reader")

BAR = (0.1, 0.3, 0.7)          # the deck's own title bar: a blue band on every page


def _png(colour: tuple[int, int, int], size=(400, 300)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, colour).save(buf, "PNG")
    return buf.getvalue()


def _deck(*, bar_as_picture: bool) -> bytes:
    """Four slides: a blue title bar with white text on white pages, and on two of them a big
    maroon product photo (a different photo each time) covering most of the slide."""
    doc = pymupdf.open()
    template = None
    if bar_as_picture:              # a slide master: white page with the blue bar, as one picture
        im = Image.new("RGB", (960, 540), (255, 255, 255))
        im.paste((26, 77, 178), (0, 0, 960, 70))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        template = buf.getvalue()
    for i in range(4):
        page = doc.new_page(width=960, height=540)
        if template:
            page.insert_image(page.rect, stream=template)
        else:
            page.draw_rect(pymupdf.Rect(0, 0, 960, 70), color=None, fill=BAR)
        page.insert_text((30, 45), f"Slide title {i}", fontsize=28, color=(1, 1, 1))
        page.insert_text((30, 120), "Body text about the quarter.", fontsize=14, color=(0.1, 0.1, 0.1))
        if i in (1, 2):
            page.insert_image(pymupdf.Rect(60, 140, 900, 520), stream=_png((150, 74, 70 + i)))
    return doc.tobytes()


def _is_blue(hex_: str) -> bool:
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    return b > r + 60 and b > g


def test_photos_dont_decide_the_colours_the_drawn_title_bar_does():
    p = analyze.analyze_pdf(_deck(bar_as_picture=False))
    c = p["theme"]["colors"]
    assert _is_blue(c["primary"]), c
    assert c["background"] == "#FFFFFF"
    assert theming.validate(p["theme"]) and p["source"] == "your PDF"


def test_a_picture_on_every_page_is_the_template_and_counts():
    c = analyze.analyze_pdf(_deck(bar_as_picture=True))["theme"]["colors"]
    assert _is_blue(c["primary"]), c
    assert c["background"] == "#FFFFFF"


def test_a_scan_falls_back_to_the_rendered_pages():
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=600, height=800)
        im = Image.new("RGB", (600, 800), (255, 255, 255))
        im.paste((20, 120, 60), (0, 0, 600, 200))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        page.insert_image(page.rect, stream=buf.getvalue())
    c = analyze.analyze_pdf(doc.tobytes())["theme"]["colors"]
    assert c["primary"] != analyze.FALLBACK_PRIMARY


def test_report_design_from_its_own_pdf_and_new_reports_start_in_it(admin_client):
    client, t, _ = admin_client
    up = upload(client, t, "acme_q2fy26_presentation.pdf")        # a deck with brand colours
    rid, vid = up["report_id"], up["version"]["id"]
    drain()
    r = client.post(f"/api/tenants/{t.id}/reports/{rid}/versions/{vid}/design/from-pdf")
    assert r.status_code == 200, r.text
    proposal = r.json()
    assert set(proposal) >= {"theme", "contrast", "logo_url", "fonts_seen", "source"}
    assert proposal["source"] == "your PDF"
    again = client.post(f"/api/tenants/{t.id}/reports/{rid}/versions/{vid}/design/from-pdf").json()
    assert again == proposal                                    # kept per PDF
    # The workspace never saved a design: the report was built in its PDF's design from the start.
    rep = client.get(f"/api/tenants/{t.id}/reports/{rid}").json()
    assert rep["design_source"] == "pdf"
    assert rep["theme_override"]["colors"] == proposal["theme"]["colors"]
    v = client.get(f"/api/tenants/{t.id}/reports/{rid}/versions/{vid}").json()
    assert v["design"]["state"] == "applied"                    # one build, already in that design
    # Choosing the workspace design is remembered as that.
    assert client.put(f"/api/tenants/{t.id}/reports/{rid}/theme", json={"theme_override": None}).status_code == 200
    assert client.get(f"/api/tenants/{t.id}/reports/{rid}").json()["design_source"] == "workspace"
    # A PDF with no brand colour of its own (black text only) keeps the workspace design.
    plain = upload(client, t, "acme_q2fy26_results.pdf", period="q3")
    drain()
    assert client.get(f"/api/tenants/{t.id}/reports/{plain['report_id']}").json()["design_source"] == "workspace"
    missing = client.post(f"/api/tenants/{t.id}/reports/{rid}/versions/00000000-0000-0000-0000-000000000000/design/from-pdf")
    assert missing.status_code == 404


def test_a_workspace_with_its_own_design_keeps_it_for_new_reports(admin_client):
    client, t, _ = admin_client
    saved = client.put(f"/api/tenants/{t.id}/theme", json={"mode": "custom", "theme": {"colors": {"primary": "#C2185B"}}})
    assert saved.status_code == 200, saved.text
    up = upload(client, t, "acme_q2fy26_results.pdf")
    drain()
    rep = client.get(f"/api/tenants/{t.id}/reports/{up['report_id']}").json()
    assert rep["theme_override"] is None and rep["design_source"] == "workspace"


def test_several_pictures_on_one_page_each_say_which_one_they_are():
    from app import validation

    def chart(i, bbox):
        return {"id": f"c{i}", "type": "chart", "extracted": False, "source": {"page": 3, "bbox": bbox}}
    schema = {"figures": {}, "pages": [{"page": 3, "width": 600, "height": 800}, {"page": 4, "width": 600, "height": 800}],
              "sections": [{"id": "s1", "blocks": [chart(1, [400, 600, 580, 780]), chart(2, [20, 20, 180, 180]),
                                                     {"id": "c3", "type": "chart", "extracted": False,
                                                      "source": {"page": 4, "bbox": [10, 10, 50, 50]}}]}]}
    found = [i for i in validation.check_completeness(schema, pymupdf.open(), {"pages": []}) if i.page in (3, 4)]
    on3 = [i.message for i in found if i.page == 3]
    assert len(on3) == 2 and len(set(on3)) == 2
    assert on3[0].startswith("Image 1 of 2 on this page (top left)") and on3[1].startswith("Image 2 of 2 on this page (bottom right)")
    assert [i.message for i in found if i.page == 4][0].startswith("An image on this page (a chart, photo or logo) isn't")

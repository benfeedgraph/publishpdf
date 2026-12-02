"""A page of a few pictures among many short labels (a spread of named icons and photos) is
design-led; a few labels round two charts stay that graphic's labels (built from blocks)."""
from app.render import site


def _page(n_charts: int, labels: list[str]) -> dict:
    blocks = [{"id": f"c{i}", "type": "chart", "source": {"page": 1, "bbox": [500 + 160 * i, 357, 650 + 160 * i, 492]}}
              for i in range(n_charts)]
    blocks += [{"id": f"p{i}", "type": "paragraph", "runs": [{"t": t}],
                "source": {"page": 1, "bbox": [20, 80 + 30 * i, 200, 95 + 30 * i]}} for i, t in enumerate(labels)]
    return {"pages": [{"page": 1, "width": 960, "height": 540}], "sections": [{"id": "s", "blocks": blocks}]}


def test_two_pictures_among_many_short_labels_make_a_design_led_page():
    labels = ["Corporate Brand reputation", "Robust Governance,", "High quality", "Systems & Processes",
              "Talent Pool", "Globally acclaimed", "Digital capabilities", "Sourcing quality products"]
    assert site.design_led_pages(_page(2, labels)) == {1}


def test_a_few_labels_round_two_charts_are_no_design_led_page():
    assert site.design_led_pages(_page(2, ["YoY growth", "FY24", "FY25"])) == set()


def test_a_page_with_a_sentence_among_its_labels_is_no_design_led_page():
    labels = ["Corporate Brand reputation", "Robust Governance,", "High quality", "Talent Pool", "Digital",
              "The business grew strongly across every segment this year, led by its newest hotels"]
    assert site.design_led_pages(_page(2, labels)) == set()

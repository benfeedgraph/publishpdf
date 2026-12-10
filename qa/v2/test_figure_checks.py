"""Source-based figure checks and controls for incomplete graphics and visible tiny text."""
import json
from pathlib import Path
import subprocess
import sys

import pymupdf

import checks
import reference


def check(items, boxes, *, kind="chart", located=None):
    cuts = [{"i": i, "kind": "svg", **({"declared": {"page": 1, "bbox": box}} if box else {})}
            for i, box in enumerate(boxes)]
    return [r["a"] for r in checks.check_figures(kind, items, {"cuts": cuts}, 1, located or {}, [])["items"]]


def test_whole_figures_in_any_order_and_partial_split_or_merged_figures():
    a, b = [0, 0, 100, 100], [110, 0, 210, 100]
    items = [{"bbox": a}, {"bbox": b}]
    assert all(r["pass"] for r in check(items, [b, a]))
    assert not any(r["pass"] for r in check(items, [[0, 0, 210, 100]]))
    incomplete = check(items, [[0, 0, 60, 100], b])
    assert incomplete[0]["cover"] == 0.6 and not incomplete[0]["pass"] and incomplete[1]["pass"]
    split = check(items, [[0, 0, 50, 100], [50, 0, 100, 100], b])
    assert not split[0]["pass"] and "split over" in split[0]["why"]
    oversized = check([{"bbox": a, "max_area_ratio": 1.25}], [[0, 0, 100, 150]])
    assert not oversized[0]["pass"]


def test_detached_source_logo_is_flagged_but_a_neighbouring_logo_passes():
    graphic, logo, adjacent = [0, 0, 100, 100], [20, 10, 40, 30], [110, 10, 130, 30]
    source = [{"bbox": graphic, "parts": [{"title": "Brand", "bbox": logo}]}]
    assert check(source, [graphic], kind="diagram")[0]["pass"]
    assert check(source, [graphic, None], kind="diagram", located={"p01-1": {"bbox": adjacent, "ncc": 0.96}})[0]["pass"]
    assert not check(source, [graphic, None], kind="diagram", located={"p01-1": {"bbox": logo, "ncc": 0.96}})[0]["pass"]


def test_reference_areas_are_specific_to_the_source_file_and_figure_type(tmp_path):
    digest = "ae5ebb7a7d2955729de521ed2b3286e909e877016088fec2c1ba6fd6cd770a4c"
    schema = {"metadata": {"source_pdf": {"sha256": digest}}, "sections": [{"blocks": [
        {"type": "diagram", "source": {"page": 6, "bbox": [1, 1, 2, 2]}},
        {"type": "chart", "source": {"page": 6, "bbox": [1, 1, 10, 10]}}]}]}
    f = tmp_path / "doc.json"
    f.write_text(json.dumps(schema))
    result = reference.load_areas(f)[6]
    assert [c["title"] for c in result["charts"]] == ["Q1", "Q2", "Q3", "Q4"]
    assert result["diagrams"][0]["bbox"] == [1, 1, 2, 2]
    schema["metadata"]["source_pdf"]["sha256"] = "f" * 64
    f.write_text(json.dumps(schema))
    assert reference.load_areas(f)[6]["charts"][0]["bbox"] == [1, 1, 10, 10]


def test_small_white_reference_text_must_have_no_visible_printed_pixels(tmp_path):
    pdf = tmp_path / "small-type.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=120, height=100)
        page.draw_rect(pymupdf.Rect(5, 35, 90, 48), color=None, fill=(0.2, 0.2, 0.2))
        page.insert_text((10, 20), "unpainted", fontsize=2, color=(1, 1, 1))
        page.insert_text((10, 42), "light on dark", fontsize=2, color=(1, 1, 1))
        page.insert_text((10, 68), "dark on white", fontsize=2, color=(0, 0, 0))
        doc.save(pdf)
    subprocess.run([sys.executable, str(Path(__file__).with_name("pdf_facts.py")), str(pdf), str(tmp_path)], check=True)
    lines = json.loads((tmp_path / "facts.json").read_text())["pages"][0]["lines"]
    assert [line["text"] for line in lines] == ["light on dark", "dark on white"]


def test_cmd_strategy_diagram_keeps_all_four_spokes_and_banner():
    item = {"kind": "hub_and_spoke", "bbox": [56.16, 76.32, 825.90, 510.96], "max_area_ratio": 1.25}
    assert check([item], [[54.16, 74.32, 827.9, 512.96]], kind="diagram")[0]["pass"]
    assert not check([item], [[56.16, 76.32, 825.9, 400]], kind="diagram")[0]["pass"]
    assert not check([item], [[0, 0, 960, 540]], kind="diagram")[0]["pass"]


def test_readable_source_multipliers_keep_their_units_and_the_base_case():
    values = [{"value": v} for v in ("X", "2X", "4X", "5x")]
    item = {"kind": "bar_vertical", "bbox": [0, 0, 10, 10], "points": values}
    def reading(text):
        cut = {"i": 0, "declared": {"bbox": item["bbox"], "page": 1}, "kind": "svg", "tableText": text}
        return checks.check_figures("chart", [item], {"cuts": [cut]}, 1, {}, [])["items"][0]["c"]
    assert reading("India X Indonesia 2X China 4 × Philippines 5x")["found"] == 4
    assert reading("Indonesia 2 X China 4 × Philippines 5x")["found"] == 3
    assert not reading("India X Indonesia 2 China 4 Philippines 5")["pass"]

"""A dash or blank set for "nil" ("–" in a table cell, an en dash in a title) has no value: it is
shown as text that still points at its figure (data-fig), never as an empty <data value="">. Only
real numbers are <data value>."""

from __future__ import annotations

from app.render import site
from app.render.site import _ENV, _runs_html

FIGS = {
    "n1": {"id": "n1", "raw": "–", "kind": "nil", "value": None, "status": "active"},
    "v1": {"id": "v1", "raw": "3,016", "kind": "number", "value": "3016", "status": "active"},
    "z1": {"id": "z1", "raw": "0", "kind": "number", "value": "0", "status": "active"},
}


def test_runs_show_a_nil_dash_as_text_and_numbers_as_data():
    out = _runs_html([{"t": "Revenue "}, {"f": "v1"}, {"t": " "}, {"f": "n1"}, {"t": " "}, {"f": "z1"}], FIGS)
    assert '<data value="3016" data-fig="v1">3,016</data>' in out
    assert '<data value="0" data-fig="z1">0</data>' in out
    assert '<span data-fig="n1">–</span>' in out
    assert 'value=""' not in out


def test_the_page_template_never_writes_an_empty_data_value():
    fig = _ENV.from_string('{% import "_macros.html" as m %}{{ m.fig(f) }}')
    assert 'value=""' not in fig.render(f=FIGS["n1"]) and 'data-fig="n1"' in fig.render(f=FIGS["n1"])
    assert fig.render(f=FIGS["v1"]).startswith('<data value="3016"')
    assert site.has_value(FIGS["z1"]) and not site.has_value(FIGS["n1"])

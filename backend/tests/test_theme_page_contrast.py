"""Every text-on-colour pair the published page draws reads (WCAG 4.5:1 text, 3:1 focus ring),
while the workspace's own colours stay as the accents."""
import re

import pytest

from app.render import site, theme as theming

THEMES = [
    {"colors": {"primary": "#C9DDFF", "secondary": "#6845AB"},
     "typography": {"heading_font": "Open Sans", "body_font": "Roboto", "base_size": 16}},
    {"colors": {"primary": "#E8473F", "secondary": "#B71C1C", "text": "#4A4A4A", "muted": "#8A8A8A"},
     "header": {"style": "solid", "show_company_name": True}},
    {"colors": {"primary": "#FFFF66", "secondary": "#FFE082", "background": "#101418", "surface": "#1B2026",
                "text": "#333333", "muted": "#444444", "header_bg": "#101418", "header_text": "#222222"}},
    {},
]


@pytest.mark.parametrize("raw", THEMES)
def test_every_pair_the_page_draws_reads(raw):
    used, _ = theming.enforce(theming.validate(raw))
    bad = [p for p in theming.page_contrast(used) if not p["ok"]]
    assert not bad, bad


@pytest.mark.parametrize("raw", THEMES)
def test_accent_colours_stay_as_chosen(raw):
    t = theming.validate(raw)
    used, changes = theming.enforce(t)
    for k in ("primary", "secondary", "background", "surface", "border", "header_bg"):
        assert used["colors"][k] == t["colors"][k]
    assert not {c["token"] for c in changes} & {"primary", "secondary"}


def test_light_primary_links_get_a_readable_shade_and_it_is_reported():
    used, changes = theming.enforce(theming.validate(THEMES[0]))
    link = next(c for c in changes if c["token"] == "link")
    assert link["from"] == "#C9DDFF" and theming.contrast(link["to"], "#F8F8FA") >= 4.5
    css = theming.css_variables(used)
    assert f"--c-link: {link['to']};" in css and "--c-primary: #C9DDFF;" in css


def test_a_readable_theme_is_left_alone():
    used, changes = theming.enforce(theming.validate({}))
    assert changes == [] and used == theming.validate({})


def test_page_css_draws_text_in_the_readable_shades():
    css = site.BASE_CSS + site.WEB_CSS
    # text is never drawn in the raw accent colour, nor in fixed white on it
    assert not re.search(r"(?<=[{;])color:var\(--c-primary\)", css)
    assert not re.search(r"(?<=[{;])color:var\(--c-secondary\)", css)
    for sel in (".btn-primary{", ".site-header nav a.nav-cta{", ".to-top{", ".header-solid .site-header a{"):
        rule = css[css.index(sel):css.index("}", css.index(sel))]
        assert "color:var(--c-on-primary)" in rule, sel
    assert "outline:3px solid var(--c-focus)" in css


def test_readable_moves_a_colour_by_lightness_only_as_far_as_needed():
    out = theming.readable("#C9DDFF", ["#FFFFFF"])
    assert 4.5 <= theming.contrast(out, "#FFFFFF") < 4.7
    assert theming.readable("#14151F", ["#FFFFFF"]) == "#14151F"


def test_a_bright_brand_colour_is_shown_as_given_not_darkened_into_the_hero():
    """A fluorescent cyan can't sit behind the hero's white text: it fills the hero's main button
    (dark text on it) and the rule over the title, exactly as given, and the hero is built from
    the deep brand colour (the pink) instead of turning the cyan into a muddy teal."""
    from app.render import analyze
    from app.render import theme as T
    t, _ = T.enforce(analyze.palette_proposal(["#D11F87", "#56EDEE", "#FFFFFF", "#111827"])["theme"])
    d = {k: v[0] for k, v in T.page_colors(t).items()}
    assert d["hero-btn"] == "#56EDEE" and d["hero-rule"] == "#56EDEE"
    assert d["secondary-ink"] == "#111827"                         # dark text on the cyan
    assert "#56EDEE" not in (d["hero-a"], d["hero-b"])
    hero = [r for r in T.page_contrast(t) if r["what"].startswith("Hero")]
    assert hero and all(r["ok"] for r in hero)
    assert f"--c-hero-btn: #56EDEE;" in T.css_variables(t)


def test_two_deep_brand_colours_keep_the_white_hero_button():
    from app.render import analyze
    from app.render import theme as T
    t, _ = T.enforce(analyze.palette_proposal(["#1F4FD1", "#0F766E", "#FFFFFF", "#111827"])["theme"])
    d = {k: v[0] for k, v in T.page_colors(t).items()}
    assert d["hero-btn"] == "#FFFFFF" and d["secondary-ink"] == "#0F766E"

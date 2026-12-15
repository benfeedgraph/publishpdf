"""Theme tokens: validation, contrast enforcement and CSS generation.

A theme is visual only. Every mode (match website / custom / reference) produces the
same token set; the renderer turns tokens into CSS variables and nothing else, so the
HTML structure and data are identical across themes.
"""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
FONT_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9 \-]{0,40}$")

SYSTEM_FONTS = {
    "system": 'ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif',
    "serif": 'Georgia, "Times New Roman", serif',
    "mono": 'ui-monospace, SFMono-Regular, Menlo, monospace',
}
GOOGLE_FONTS = {"Inter", "Roboto", "Open Sans", "Lato", "Montserrat", "Source Sans 3", "Noto Sans",
                "Merriweather", "Playfair Display", "Poppins", "IBM Plex Sans", "Work Sans", "Nunito Sans",
                "PT Serif", "Libre Franklin", "DM Sans", "Manrope", "Mulish", "Raleway", "Lora"}

# What each of the font choices above is like, so a PDF's own fonts can be matched to the
# closest one by their properties: its kind (serif, sans or mono) and how wide it sets text,
# as a ratio to Helvetica/Arial setting the same text (1.0 = as wide as Arial). The generic
# "system" and "serif" stacks are kept for when nothing is known about a PDF's fonts.
FONT_TRAITS: dict[str, tuple[str, float]] = {
    "Inter": ("sans", 1.06), "Roboto": ("sans", 1.0), "Open Sans": ("sans", 1.05), "Lato": ("sans", 0.96),
    "Montserrat": ("sans", 1.15), "Source Sans 3": ("sans", 0.91), "Noto Sans": ("sans", 1.04),
    "Poppins": ("sans", 1.13), "IBM Plex Sans": ("sans", 1.02), "Work Sans": ("sans", 1.08),
    "Nunito Sans": ("sans", 0.98), "Libre Franklin": ("sans", 1.03), "DM Sans": ("sans", 1.01),
    "Manrope": ("sans", 1.07), "Mulish": ("sans", 1.02), "Raleway": ("sans", 1.07),
    "Merriweather": ("serif", 1.12), "Playfair Display": ("serif", 1.0), "PT Serif": ("serif", 0.93),
    "Lora": ("serif", 0.98), "mono": ("mono", 1.2),
}


def closest_font(kind: str, width: float) -> str:
    """The font choice of this kind that sets text closest to this width (ratio to Arial)."""
    same = [(abs(w - width), name) for name, (k, w) in FONT_TRAITS.items() if k == kind]
    return min(same)[1] if same else "system"


DEFAULT_THEME: dict[str, Any] = {
    "colors": {
        # PublishPDF brand palette: the starting point for a workspace that hasn't set its own
        # design. Any saved theme overrides every token.
        "primary": "#3B37C8",       # links, accents (Ledger Indigo)
        "secondary": "#17153B",     # latest-period bar, highlight rule (Midnight)
        "text": "#14151F",
        "muted": "#5F6477",
        "background": "#FFFFFF",
        "surface": "#F8F8FA",
        "border": "#E4E6EC",
        "header_bg": "#FFFFFF",
        "header_text": "#14151F",
    },
    "typography": {"heading_font": "Manrope", "body_font": "IBM Plex Sans", "base_size": 16},
    "spacing": "normal",            # compact | normal | relaxed
    "header": {"style": "light", "show_company_name": True},   # light | solid | minimal
    "logo": None,                   # {"key": "...", "alt": "...", "sha": "..."}
    "footer": {"show_powered_by": False},
}


class ThemeError(ValueError):
    pass


def merge(base: dict, override: dict | None) -> dict:
    out = deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v)
        else:
            out[k] = v
    return out


def validate(theme: dict) -> dict:
    """Return a cleaned theme or raise ThemeError. Client input never reaches CSS
    except through these whitelisted shapes."""
    theme = {k: v for k, v in (theme or {}).items() if k != "layout"}   # retired option (one layout: the PDF's)
    t = merge(DEFAULT_THEME, theme)
    for k, v in t["colors"].items():
        if k not in DEFAULT_THEME["colors"]:
            raise ThemeError(f"unknown colour token {k!r}")
        if not isinstance(v, str) or not HEX.match(v):
            raise ThemeError(f"{k}: colours must be 6-digit hex like #1F4FD1")
        t["colors"][k] = v.upper()
    for k in ("heading_font", "body_font"):
        f = t["typography"][k]
        if f not in SYSTEM_FONTS and f not in GOOGLE_FONTS:
            raise ThemeError(f"{k}: choose a supported font")
    size = t["typography"]["base_size"]
    if not isinstance(size, int) or not 14 <= size <= 20:
        raise ThemeError("base_size must be 14–20")
    if t["spacing"] not in ("compact", "normal", "relaxed"):
        raise ThemeError("spacing must be compact, normal or relaxed")
    if t["header"].get("style") not in ("light", "solid", "minimal"):
        raise ThemeError("header style must be light, solid or minimal")
    t["header"]["show_company_name"] = bool(t["header"].get("show_company_name", True))
    extra = set(t) - set(DEFAULT_THEME)
    if extra:
        raise ThemeError(f"unknown theme fields: {sorted(extra)}")
    return t


# ------------------------------------------------------------------ contrast (WCAG 2.x)


def _lin(c: float) -> float:
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_: str) -> float:
    r, g, b = (int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _mix(hex_: str, toward: str, t: float) -> str:
    a = [int(hex_[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(toward[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(a, b))


def fix_contrast(fg: str, bg: str, target: float = 4.5) -> str:
    """Nudge `fg` toward black or white (whichever the background needs) until it
    reaches `target` contrast against `bg`."""
    if contrast(fg, bg) >= target:
        return fg
    toward = "#000000" if luminance(bg) > 0.5 else "#FFFFFF"
    for i in range(1, 101):
        cand = _mix(fg, toward, i / 100)
        if contrast(cand, bg) >= target:
            return cand
    return toward


PAIRS = [  # (foreground token, background token, minimum ratio, what)
    ("text", "background", 4.5, "Body text on the page background"),
    ("text", "surface", 4.5, "Body text on table/surface background"),
    ("muted", "background", 4.5, "Secondary text on the page background"),
    ("primary", "background", 4.5, "Links on the page background"),
    ("header_text", "header_bg", 4.5, "Header text on the header background"),
]


def contrast_report(theme: dict) -> list[dict]:
    """The workspace's own colours against each other, with a suggested shade for any pair
    that is too faint. The page never shows a failing pair: enforce() and page_colors()
    derive a readable shade for it (see page_contrast)."""
    c = theme["colors"]
    out = []
    for fg, bg, target, what in PAIRS:
        ratio = contrast(c[fg], c[bg])
        entry = {"pair": [fg, bg], "what": what, "ratio": round(ratio, 2), "required": target,
                 "ok": ratio >= target}
        if not entry["ok"]:
            entry["suggestion"] = {fg: fix_contrast(c[fg], c[bg], target)}
        out.append(entry)
    return out


# ------------------------------------------------------------------ colours the page draws
#
# The page sets text on more than the page background: on the surface (tables, footer, cards),
# on light tints of the primary colour (the document page, hovered rows, chips), on the primary
# colour itself (buttons, label bars, the solid header), on the hero's dark gradient. Every one
# of those pairs is worked out here from the theme's colours with the same WCAG maths, and each
# text colour is moved lighter or darker just far enough to read on all the backgrounds it is
# drawn on. The workspace's own colours stay as they are wherever they are an accent (a fill, a
# bar, a border); only the text drawn in or on them gets a readable shade.

NORMAL, LARGE_OR_UI = 4.5, 3.0
WHITE, BLACK, HERO_DARK = "#FFFFFF", "#000000", "#060814"
NAV_OPACITY = 0.85          # .site-header nav a{opacity:.85}
DOC_BODY_MIX = 0.88         # .doc-body: the text colour 88% over the background
HERO_SUB_ALPHA = 0.74       # .web-hero h1>span: white at 74%
HERO_BTN_TINT = 0.18        # .web-hero .btn:hover: white at 18% over the hero


def _over(fg: str, bg: str, alpha: float) -> str:
    """`fg` drawn at `alpha` opacity over `bg`, as the browser composites it."""
    return fg if alpha >= 1 else _mix(bg, fg, alpha)


def _worst(fg: str, bgs: list[str], alpha: float = 1.0) -> float:
    return min(contrast(_over(fg, b, alpha), b) for b in bgs)


def readable(fg: str, bgs: list[str], target: float = NORMAL, alpha: float = 1.0) -> str:
    """`fg`, or the closest lighter or darker shade of it, that reaches `target` contrast on
    every one of `bgs` (drawn at `alpha` opacity). Falls back to black or white, whichever reads
    better, when no shade of `fg` gets there."""
    if _worst(fg, bgs, alpha) >= target:
        return fg
    found = []
    for pole in (BLACK, WHITE):
        for i in range(1, 101):
            cand = _mix(fg, pole, i / 100)
            if _worst(cand, bgs, alpha) >= target:
                found.append((i, cand))
                break
    if found:
        return min(found)[1]
    return max((BLACK, WHITE), key=lambda p: _worst(p, bgs, alpha))


def _shade_behind(bg: str, reads) -> str:
    """`bg` moved toward near-black, just far enough that `reads(bg)` holds (for a background
    that is a derived shade, like the hero's gradient, not one of the workspace's colours)."""
    for i in range(0, 101):
        cand = _mix(bg, HERO_DARK, i / 100) if i else bg
        if reads(cand):
            return cand
    return HERO_DARK


def _hero_reads(bg: str) -> bool:
    # white headline, white at 74% for the subtitle, white on the frosted button
    return (contrast(WHITE, bg) >= NORMAL and contrast(_over(WHITE, bg, HERO_SUB_ALPHA), bg) >= NORMAL
            and contrast(WHITE, _over(WHITE, bg, HERO_BTN_TINT)) >= NORMAL)


def is_light_accent(colour: str, ink: str) -> bool:
    """A bright brand colour (a fluorescent cyan, a yellow, a lime): white text can't sit on it,
    but dark text reads on it as it is. Such a colour is shown as given, as a fill with dark text
    (the hero's main button, the rule above its title), never darkened into the hero behind white
    text, where it would turn into a muddy shade nobody chose."""
    return contrast(WHITE, colour) < LARGE_OR_UI and contrast(ink, colour) >= NORMAL


def hero_plan(c: dict) -> dict:
    """Which brand colours the hero is built from. The deep ones make its background (white text
    reads on them with little or no shading); a light one (is_light_accent) is its accent, shown
    exactly as given. With no deep brand colour the background is built from the text colour."""
    ink = c["text"] if luminance(c["text"]) < 0.2 else "#111111"     # dark text, for on a bright colour
    deep = [x for x in (c["secondary"], c["primary"]) if not is_light_accent(x, ink)]
    accent = next((x for x in (c["secondary"], c["primary"]) if is_light_accent(x, ink)), None)
    if len(deep) == 2:                                     # the two brand colours, as the hero always was
        a, b = _mix(deep[0], HERO_DARK, 0.22), _mix(deep[1], HERO_DARK, 0.40)
    elif deep:                                             # one deep colour: a gradient of its own shades
        a, b = _mix(deep[0], HERO_DARK, 0.55), _mix(deep[0], HERO_DARK, 0.12)
    else:                                                  # all light: a deep shade of the text colour
        base = c["text"] if luminance(c["text"]) < 0.2 else "#1B1D21"
        a, b = _mix(base, HERO_DARK, 0.30), _mix(base, c["primary"], 0.22)
    glow = c["primary"] if c["primary"] in deep else (deep[0] if deep else b)
    return {"a": a, "b": b, "glow": glow, "accent": accent, "ink": ink}


def page_surfaces(c: dict) -> list[str]:
    """Every background body text, links and secondary text sit on."""
    return [c["background"], c["surface"],
            _mix(c["background"], c["primary"], 0.09),     # --c-primary-soft (hovered rows, chips, current nav)
            _mix(c["surface"], c["primary"], 0.05)]        # the document page around the sheet


def page_colors(theme: dict) -> dict[str, tuple[str, str, str]]:
    """{css token: (colour drawn, the colour it starts from, what it is for)} for the text the
    page draws in or on the theme's accent colours. Pure function of the theme's colours."""
    c = theme["colors"]
    pages = page_surfaces(c)
    primary = c["primary"]
    start = WHITE if contrast(WHITE, primary) >= contrast(c["text"], primary) else c["text"]
    on_primary = readable(start, [primary], NORMAL, NAV_OPACITY)
    # hovered buttons shift 12% away from their text colour, so the hover never reads worse
    hover = _mix(primary, BLACK if luminance(on_primary) > luminance(primary) else WHITE, 0.12)
    deep = _mix(primary, BLACK, 0.18)                      # .doc thead th
    hero = hero_plan(c)
    hero_a, hero_b = hero["a"], hero["b"]                  # the hero's gradient (hero_plan)
    if hero["accent"]:     # a bright brand colour: the main button filled with it as given, dark text on it
        btn, btn_ink = hero["accent"], readable(hero["ink"], [hero["accent"]])
        rule = hero["accent"]
    else:                  # the white button, its text in the second brand colour
        btn, btn_ink = WHITE, readable(c["secondary"], [WHITE, _mix(WHITE, BLACK, 0.05)])
        rule = _mix(primary, WHITE, 0.70)
    out = {
        "link": (readable(primary, pages), primary, "Links and primary-coloured text on the page"),
        "focus": (readable(primary, pages, LARGE_OR_UI), primary, "Keyboard focus ring on the page"),
        "on-primary": (on_primary, start, "Text on primary-coloured buttons, label bars and the solid header"),
        "primary-hover": (hover, hover, "Hovered primary button"),
        "primary-deep": (deep, deep, "Table header band"),
        "on-primary-deep": (readable(WHITE, [deep]), WHITE, "Table header text on its band"),
        "secondary-ink": (btn_ink, c["secondary"] if btn == WHITE else hero["ink"], "Hero button text on its button"),
        "hero-btn": (btn, btn, "Hero's main button"),
        "hero-rule": (rule, rule, "Rule above the hero's title"),
        "negative": (readable("#B42318", pages), "#B42318", "Negative figures in tables"),
        "hero-a": (_shade_behind(hero_a, _hero_reads), hero_a, "Hero background behind white text"),
        "hero-b": (_shade_behind(hero_b, _hero_reads), hero_b, "Hero background behind white text"),
        "hero-glow": (_shade_behind(hero["glow"], _hero_reads), hero["glow"], "Hero glow behind white text"),
    }
    return out


def emphasis_colors(theme: dict, colours) -> dict[str, tuple[str, str, str]]:
    """{PDF colour: (shade on the page and its cards, shade on primary-coloured bars, shade on the
    table header band)} for words the PDF sets in a colour of their own ("19%" in blue): the
    closest shade of that colour that reads on every background it is drawn on, as body text
    must (4.5:1). Pure function of the theme's colours."""
    c = theme["colors"]
    d = {k: v[0] for k, v in page_colors(theme).items()}
    pages = page_surfaces(c)
    bars = [c["primary"], d["primary-hover"]]
    return {col: (readable(col, pages), readable(col, bars, NORMAL, NAV_OPACITY), readable(col, [d["primary-deep"]]))
            for col in colours}


def enforce(theme: dict) -> tuple[dict, list[dict]]:
    """Apply contrast fixes (the rendered page is always accessible). Returns the theme
    actually used and the list of adjustments made: text tokens moved to a readable shade,
    and the derived text shades the page draws in place of an accent colour (page_colors)."""
    t = deepcopy(theme)
    c = t["colors"]
    changes = []

    def fix(token: str, after: str, reason: str) -> None:
        if after != c[token]:
            changes.append({"token": token, "from": c[token], "to": after, "reason": reason})
            c[token] = after

    pages = page_surfaces(c)
    fix("text", readable(readable(c["text"], pages), [c["background"]], NORMAL, DOC_BODY_MIX),
        "Body text on the page background")
    fix("muted", readable(c["muted"], pages), "Secondary text on the page background")
    header = [c["header_bg"], _mix(c["background"], c["header_bg"], 0.82)]
    fix("header_text", readable(c["header_text"], header, NORMAL, NAV_OPACITY),
        "Header text on the header background")
    for token, (drawn, start, reason) in page_colors(t).items():
        if drawn != start:
            changes.append({"token": token, "from": start, "to": drawn, "reason": reason})
    return t, changes


def page_contrast(theme: dict) -> list[dict]:
    """Every text-on-colour pair the rendered page draws, as drawn: (what, fg, bg, ratio,
    required, ok). Used by the tests and to check a theme end to end."""
    c, d = theme["colors"], {k: v[0] for k, v in page_colors(theme).items()}
    pages = page_surfaces(c)
    hero = [d["hero-a"], d["hero-b"], d["hero-glow"]]
    rows = [("Body text", c["text"], pages, 1.0, NORMAL),
            ("Document body text", c["text"], [c["background"]], DOC_BODY_MIX, NORMAL),
            ("Secondary text", c["muted"], pages, 1.0, NORMAL),
            ("Header links", c["header_text"], [c["header_bg"]], NAV_OPACITY, NORMAL),
            ("Links", d["link"], pages, 1.0, NORMAL),
            ("Focus ring", d["focus"], pages, 1.0, LARGE_OR_UI),
            ("Primary button / label bar text", d["on-primary"], [c["primary"], d["primary-hover"]], NAV_OPACITY, NORMAL),
            ("Table header text", d["on-primary-deep"], [d["primary-deep"]], 1.0, NORMAL),
            ("Hero button text", d["secondary-ink"], [d["hero-btn"]], 1.0, NORMAL),
            ("Negative figures", d["negative"], pages, 1.0, NORMAL),
            ("Hero text", WHITE, hero, 1.0, NORMAL),
            ("Hero subtitle", WHITE, hero, HERO_SUB_ALPHA, NORMAL)]
    out = []
    for what, fg, bgs, alpha, need in rows:
        for bg in bgs:
            r = contrast(_over(fg, bg, alpha), bg)
            out.append({"what": what, "fg": fg, "bg": bg, "ratio": round(r, 2), "required": need, "ok": r >= need})
    return out


# ------------------------------------------------------------------ CSS


def font_stack(name: str) -> str:
    return SYSTEM_FONTS.get(name) or f'"{name}", {SYSTEM_FONTS["system"]}'


def google_fonts_href(theme: dict) -> str | None:
    fams = sorted({f for f in (theme["typography"]["heading_font"], theme["typography"]["body_font"]) if f in GOOGLE_FONTS})
    if not fams:
        return None
    q = "&".join(f"family={f.replace(' ', '+')}:wght@400;500;600;700;800" for f in fams)
    return f"https://fonts.googleapis.com/css2?{q}&display=swap"


SPACING = {"compact": "0.75", "normal": "1", "relaxed": "1.25"}


def css_variables(theme: dict) -> str:
    c = theme["colors"]
    lines = [f"--c-{k.replace('_', '-')}: {v};" for k, v in c.items()]
    # text drawn in or on the accent colours: readable shades of them (page_colors)
    lines += [f"--c-{k}: {v[0]};" for k, v in page_colors(theme).items()]
    lines.append(f"--font-heading: {font_stack(theme['typography']['heading_font'])};")
    lines.append(f"--font-body: {font_stack(theme['typography']['body_font'])};")
    lines.append(f"--base-size: {int(theme['typography']['base_size'])}px;")
    lines.append(f"--space: {SPACING[theme['spacing']]};")
    return ":root{" + "".join(lines) + "}"

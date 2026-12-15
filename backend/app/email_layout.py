"""How PublishPDF's emails look: one branded layout for every email, as HTML and as plain text.

Every email is the same few parts, so each one reads the same way: the logo; a card with a
coloured top edge (blue for information, green for done, amber for "look at this", red for
"this failed"); a heading; a short paragraph or two; at most one button; a sign-in or security
code set large; a few "label: value" facts; a small note; and a footer saying why the person got
it. The plain-text part says the same things in the same order (some mail apps show only that),
with the button's link written out in full; it is the only link before the footer, and a code
comes before anything else with digits.

The HTML is what mail apps can show: tables for layout, styles inline, no web fonts, no SVG, no
script, a PNG logo with its own alt text, and a light colour scheme declared so dark-mode apps
don't invert the brand colours. Everything a person or a workspace typed (a company name, an error
message) is escaped.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape

from app.config import get_settings

# The brand (brand/brand-tokens.css), as email apps need it: plain hex, system fonts.
INK = "#0B0E10"
TEXT = "#4F575C"
MUTED = "#66707A"
RULE = "#E5E7EB"
PAPER = "#F6F6F1"
WHITE = "#FFFFFF"
AZURE = "#0F6BD0"
AZURE_WASH = "#E8F1FC"
TONES = {"info": "#0F6BD0", "ok": "#007C8C", "warn": "#B45309", "bad": "#C8102E"}
TONE_WASH = {"info": "#E8F1FC", "ok": "#E3F5F7", "warn": "#FDF3E3", "bad": "#FDECEE"}
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
MONO = "'SFMono-Regular', Menlo, Consolas, 'Liberation Mono', monospace"


@dataclass
class Mail:
    subject: str
    text: str
    html: str


@dataclass
class Email:
    """One email's content. `button`: (label, url). `code`: a sign-in or security code, shown
    large. `facts`: (label, value) rows. `note`: small print under the rest (e.g. "Didn't ask for
    this? …"). `why`: the footer's reason the person got it."""
    subject: str
    heading: str
    paragraphs: list[str] = field(default_factory=list)
    tone: str = "info"
    preheader: str = ""
    button: tuple[str, str] | None = None
    code: str | None = None
    facts: list[tuple[str, str]] = field(default_factory=list)
    note: str | None = None
    why: str = "You're getting this email because of your PublishPDF account."


def compose(e: Email) -> Mail:
    return Mail(e.subject, _text(e), _html(e))


def _text(e: Email) -> str:
    out: list[str] = [e.heading, ""]
    if e.code:
        out += [f"    {e.code}", ""]
    for p in e.paragraphs:
        out += [p, ""]
    if e.button:
        out += [f"{e.button[0]}:", e.button[1], ""]
    for k, v in e.facts:
        out.append(f"{k}: {v}")
    if e.facts:
        out.append("")
    if e.note:
        out += [e.note, ""]
    out += ["--", "PublishPDF", e.why]
    return "\n".join(out).strip() + "\n"


def _html(e: Email) -> str:
    base = get_settings().dashboard_url
    tone = TONES.get(e.tone, TONES["info"])
    wash = TONE_WASH.get(e.tone, TONE_WASH["info"])
    p_style = f"margin:0 0 14px;font:15px/1.6 {FONT};color:{TEXT};"
    parts: list[str] = [
        f'<h1 style="margin:0 0 14px;font:700 22px/1.3 {FONT};color:{INK};letter-spacing:-0.2px;">{escape(e.heading)}</h1>'
    ]
    if e.code:
        parts.append(
            f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:6px 0 18px;"><tr>'
            f'<td style="background:{wash};border-radius:10px;padding:14px 22px;font:700 30px/1 {MONO};'
            f'color:{INK};letter-spacing:8px;">{escape(e.code)}</td></tr></table>')
    for p in e.paragraphs:
        parts.append(f'<p style="{p_style}">{escape(p)}</p>')
    if e.facts:
        rows = []
        for n, (k, v) in enumerate(e.facts):
            line = f"border-top:1px solid {RULE};" if n else ""      # (a rule between rows, none above the first)
            rows.append(
                f'<tr><td style="padding:9px 14px;{line}font:13px/1.4 {FONT};color:{MUTED};width:40%;">{escape(k)}</td>'
                f'<td style="padding:9px 14px;{line}font:600 14px/1.4 {FONT};color:{INK};">{escape(v)}</td></tr>')
        parts.append(
            f'<table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="margin:4px 0 18px;'
            f'border:1px solid {RULE};border-radius:10px;border-collapse:separate;">{"".join(rows)}</table>')
    if e.button:
        label, url = e.button
        parts.append(
            f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:8px 0 20px;"><tr>'
            f'<td style="border-radius:8px;background:{AZURE};">'
            f'<a href="{escape(url, quote=True)}" style="display:inline-block;padding:13px 26px;font:600 15px/1 {FONT};'
            f'color:{WHITE};text-decoration:none;border-radius:8px;">{escape(label)}</a></td></tr></table>'
            f'<p style="margin:0 0 16px;font:12px/1.5 {FONT};color:{MUTED};">If the button doesn\'t work, copy this '
            f'link into your browser:<br><a href="{escape(url, quote=True)}" style="color:{AZURE};word-break:break-all;">'
            f'{escape(url)}</a></p>')
    if e.note:
        parts.append(f'<p style="margin:16px 0 0;padding-top:16px;border-top:1px solid {RULE};font:13px/1.55 {FONT};'
                     f'color:{MUTED};">{escape(e.note)}</p>')
    preheader = escape(e.preheader or (e.paragraphs[0] if e.paragraphs else e.heading))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<meta name="supported-color-schemes" content="light">
<title>{escape(e.subject)}</title>
</head>
<body style="margin:0;padding:0;background:{PAPER};-webkit-text-size-adjust:100%;">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:{PAPER};">{preheader}&#8203;&nbsp;&#8203;&nbsp;&#8203;&nbsp;</div>
<table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="background:{PAPER};">
<tr><td align="center" style="padding:32px 16px;">
<table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="max-width:560px;">
<tr><td style="padding:0 4px 18px;">
<a href="{escape(base, quote=True)}" style="text-decoration:none;"><img src="{escape(base, quote=True)}/brand/publishpdf-logo-full-color@4x.png" width="148" height="32" alt="PublishPDF" style="display:block;border:0;height:32px;width:148px;font:700 18px {FONT};color:{INK};"></a>
</td></tr>
<tr><td style="background:{WHITE};border:1px solid {RULE};border-top:4px solid {tone};border-radius:16px;padding:30px 32px 28px;">
{"".join(parts)}
</td></tr>
<tr><td style="padding:18px 8px 0;font:12px/1.6 {FONT};color:{MUTED};text-align:center;">
{escape(e.why)}<br>
<a href="{escape(base, quote=True)}" style="color:{MUTED};">PublishPDF</a> &middot; Turn your PDFs into web pages people can read, search and share.
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>
"""

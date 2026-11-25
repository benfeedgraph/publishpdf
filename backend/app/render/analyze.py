"""Propose theme tokens from a client's website or reference images (brief §5, modes 1 & 3).

Fetching is SSRF-guarded: http(s) only, every hop's host must resolve to public
addresses, redirects are followed manually (max 3) and re-checked, responses are
size- and time-limited. The proposal is only a starting point; the client confirms
or edits it, and validate() + enforce() apply before anything is rendered.
"""

from __future__ import annotations


import colorsys
import io
import ipaddress
import re
import socket
from collections import Counter
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image

from app.render import theme as theming

MAX_BYTES = 2 * 1024 * 1024
TIMEOUT = 8.0
PDF_SAMPLE_PAGES = 8          # pages to read for colours/fonts, spread across the report
PDF_SAMPLE_DPI = 96           # render resolution: enough to pick up real brand colours and tints
UA = "PublishPDF-ThemeBot/1.0 (+theme proposal; one-off fetch requested by the site owner)"


class FetchError(Exception):
    pass


def _public_host(host: str) -> None:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise FetchError(f"Couldn't find {host}. Check the address.") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise FetchError("That address points to a private network and can't be fetched.")


def safe_get(url: str, *, accept: str = "text/html,text/css,*/*") -> tuple[str, bytes, str]:
    """Returns (final_url, body, content_type)."""
    for _ in range(4):
        u = urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise FetchError("Only http:// and https:// addresses can be used.")
        if u.port not in (None, 80, 443):
            raise FetchError("Only standard web ports are allowed.")
        _public_host(u.hostname)
        with httpx.Client(timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": UA, "Accept": accept}) as c:
            with c.stream("GET", url) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code >= 400:
                    raise FetchError(f"The site answered with an error ({r.status_code}).")
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf.extend(chunk)
                    if len(buf) > MAX_BYTES:
                        raise FetchError("The page is too large to analyse.")
                return url, bytes(buf), r.headers.get("content-type", "")
    raise FetchError("Too many redirects.")


class _Scan(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.theme_color: str | None = None
        self.icons: list[str] = []
        self.og_image: str | None = None
        self.logo_imgs: list[str] = []
        self.stylesheets: list[str] = []
        self.styles: list[str] = []
        self.inline: list[str] = []
        self.site_name: str | None = None
        self._in_style = False

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if a.get("style"):
            self.inline.append(a["style"])
        if tag == "meta":
            if a.get("name") == "theme-color":
                self.theme_color = a.get("content")
            if a.get("property") == "og:image":
                self.og_image = a.get("content")
            if a.get("property") == "og:site_name":
                self.site_name = a.get("content")
        elif tag == "link":
            rel = a.get("rel", "").lower()
            if "stylesheet" in rel and a.get("href"):
                self.stylesheets.append(a["href"])
            if "icon" in rel and a.get("href"):
                self.icons.append(a["href"])
        elif tag == "img":
            blob = " ".join([a.get("class", ""), a.get("id", ""), a.get("alt", ""), a.get("src", "")]).lower()
            if "logo" in blob and a.get("src"):
                self.logo_imgs.append(a["src"])
        elif tag == "style":
            self._in_style = True

    def handle_endtag(self, tag):
        if tag == "style":
            self._in_style = False

    def handle_data(self, data):
        if self._in_style:
            self.styles.append(data)


_HEX = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
_RGB = re.compile(r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})")
_FONT = re.compile(r"font-family\s*:\s*([^;}]+)", re.I)
_BODY_BG = re.compile(r"(?:body|html)\s*\{[^}]*background(?:-color)?\s*:\s*(#[0-9a-fA-F]{3,6})", re.I)


def _norm_hex(h: str) -> str:
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return "#" + h.upper()


def _colors(css: str) -> Counter[str]:
    c: Counter[str] = Counter()
    for m in _HEX.finditer(css):
        c[_norm_hex(m.group(0))] += 1
    for m in _RGB.finditer(css):
        r, g, b = (min(255, int(x)) for x in m.groups())
        c[f"#{r:02X}{g:02X}{b:02X}"] += 1
    return c


def _sat_light(hex_: str) -> tuple[float, float]:
    r, g, b = (int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5))
    h, lum, s = colorsys.rgb_to_hls(r, g, b)
    return s, lum


def _fonts(css: str) -> list[str]:
    out = []
    for m in _FONT.finditer(css):
        first = m.group(1).split(",")[0].strip().strip("'\"")
        if first and not first.startswith("var(") and first.lower() not in ("inherit", "initial"):
            out.append(first)
    return [f for f, _ in Counter(out).most_common(6)]


def _map_font(name: str | None) -> str:
    if not name:
        return "system"
    for g in theming.GOOGLE_FONTS:
        if g.lower() == name.lower():
            return g
    low = name.lower()
    if any(k in low for k in ("georgia", "times", "serif", "garamond", "merriweather")) and "sans" not in low:
        return "serif"
    return "system"


# Neutral fallbacks when a site has no usable brand colour. Deliberately NOT the PublishPDF
# default theme: a proposal built from the customer's website shouldn't come out in our brand.
FALLBACK_PRIMARY = "#1F4FD1"
FALLBACK_SECONDARY = "#0F766E"


def palette_from_counts(colors: Counter[str], *, background: str | None = None) -> dict:
    saturated = [c for c, _ in colors.most_common() if _sat_light(c)[0] > 0.25 and 0.15 < _sat_light(c)[1] < 0.85]
    darks = [c for c, _ in colors.most_common() if _sat_light(c)[1] < 0.25]
    primary = saturated[0] if saturated else FALLBACK_PRIMARY
    secondary = next((c for c in saturated[1:] if theming.contrast(c, primary) > 1.4), None) or FALLBACK_SECONDARY
    bg = background or "#FFFFFF"
    text = darks[0] if darks else "#1B1D21"
    return {"primary": primary, "secondary": secondary, "text": text, "background": bg,
            "header_bg": bg, "header_text": text}


def analyze_website(url: str) -> dict:
    final, body, ctype = safe_get(url)
    if "html" not in ctype and not body.lstrip().startswith(b"<"):
        raise FetchError("That address didn't return a web page.")
    html = body.decode("utf-8", errors="replace")
    scan = _Scan()
    scan.feed(html)
    css = "\n".join(scan.styles + scan.inline)
    for href in scan.stylesheets[:3]:
        try:
            _, data, _ = safe_get(urljoin(final, href), accept="text/css")
            css += "\n" + data.decode("utf-8", errors="replace")
        except FetchError:
            continue
    counts = _colors(css)
    if scan.theme_color and _HEX.fullmatch(scan.theme_color.strip()):
        counts[_norm_hex(scan.theme_color.strip())] += 50
    bgm = _BODY_BG.search(css)
    colors = palette_from_counts(counts, background=_norm_hex(bgm.group(1)) if bgm else None)
    fonts = _fonts(css)
    logo = scan.logo_imgs[0] if scan.logo_imgs else (scan.og_image or (scan.icons[-1] if scan.icons else None))
    return _proposal(colors, fonts, urljoin(final, logo) if logo else None, source=final)


def analyze_images(images: list[bytes]) -> dict:
    counts: Counter[str] = Counter()
    for data in images[:5]:
        try:
            im = Image.open(io.BytesIO(data)).convert("RGB")
        except Exception as e:  # noqa: BLE001
            raise FetchError("One of the files isn't an image we can read (use PNG or JPEG).") from e
        im.thumbnail((300, 300))
        q = im.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
        pal = q.getpalette() or []
        for count, idx in sorted(q.getcolors() or [], reverse=True):
            r, g, b = pal[idx * 3: idx * 3 + 3]
            counts[f"#{r:02X}{g:02X}{b:02X}"] += count
    lightest = max(counts, key=lambda c: _sat_light(c)[1]) if counts else "#FFFFFF"
    bg = lightest if _sat_light(lightest)[1] > 0.9 else "#FFFFFF"
    return _proposal(palette_from_counts(counts, background=bg), [], None, source="reference images")


def analyze_references(urls: list[str], images: list[bytes]) -> dict:
    proposals = [analyze_website(u) for u in urls[:3]]
    if images:
        proposals.append(analyze_images(images))
    if not proposals:
        raise FetchError("Add at least one reference URL or image.")
    base = proposals[0]
    base["sources"] = [p["source"] for p in proposals]
    return base


def _proposal(colors: dict, fonts: list[str], logo_url: str | None, *, source: str,
              typography: dict | None = None) -> dict:
    t = theming.validate({"colors": colors, "typography": typography or {
        "heading_font": _map_font(fonts[0] if fonts else None),
        "body_font": _map_font(fonts[1] if len(fonts) > 1 else (fonts[0] if fonts else None)),
        "base_size": 16}})
    return {"theme": t, "contrast": theming.contrast_report(t), "logo_url": logo_url,
            "fonts_seen": fonts, "source": source}


def fetch_logo(url: str) -> tuple[bytes, str]:
    _, data, ctype = safe_get(url, accept="image/png,image/jpeg,image/webp")
    return validate_logo(data, ctype)


LOGO_TYPES = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}


def validate_logo(data: bytes, ctype: str = "") -> tuple[bytes, str]:
    """Only raster images (no SVG: it can carry scripts). Re-encode to strip metadata."""
    if len(data) > 1024 * 1024:
        raise FetchError("The logo must be under 1 MB.")
    try:
        im = Image.open(io.BytesIO(data))
        fmt = im.format
        im.load()
    except Exception as e:  # noqa: BLE001
        raise FetchError("The logo must be a PNG, JPEG or WebP image.") from e
    if fmt not in LOGO_TYPES:
        raise FetchError("The logo must be a PNG, JPEG or WebP image.")
    im.thumbnail((800, 240))
    out = io.BytesIO()
    im.save(out, format="PNG")
    return out.getvalue(), "png"


# ------------------------------------------------------------------ palette and brand PDF


def palette_proposal(colors: list[str]) -> dict:
    """Turn a client's palette (1–8 hex colours) into theme tokens: first brand colour ->
    primary, second -> secondary, a very light one -> background, the darkest ->
    the text colour — keeping the order the client gave for brand colours. Contrast is
    reported (and enforced when rendered)."""
    cleaned = []
    for c in colors[:8]:
        c = c.strip()
        if not c.startswith("#"):
            c = "#" + c
        if not _HEX.fullmatch(c):
            raise FetchError(f"“{c}” isn't a hex colour like #1F4FD1.")
        cleaned.append(_norm_hex(c))
    if len(cleaned) < 1:
        raise FetchError("Add at least one colour.")
    lights = [c for c in cleaned if _sat_light(c)[1] > 0.9]
    darks = sorted(cleaned, key=lambda c: _sat_light(c)[1])
    # Brand colours in the order given (people list their main colour first).
    brand = [c for c in cleaned if c not in lights and not (c == darks[0] and _sat_light(c)[1] < 0.2)] or cleaned
    primary = brand[0]
    secondary = brand[1] if len(brand) > 1 else primary
    background = lights[0] if lights else "#FFFFFF"
    text = darks[0] if _sat_light(darks[0])[1] < 0.3 else "#1B1D21"
    colors_ = {"primary": primary, "secondary": secondary, "background": background, "text": text,
               "header_bg": background, "header_text": text}
    return _proposal(colors_, [], None, source="your palette")


def _sample_pages(page_count: int, want: int) -> list[int]:
    """Page indices to read: spread across the report (the cover and interior pages), so the
    palette reflects the whole document rather than just the first few pages."""
    if page_count <= want:
        return list(range(page_count))
    return sorted({round(i * (page_count - 1) / (want - 1)) for i in range(want)})


def _background_from_counts(counts: Counter[str]) -> str:
    """The page's own background colour: the colour that covers the most area, when it reads as
    a page background (light enough to carry dark text). A dark or missing dominant — where
    guessing the background would risk an unreadable page — falls back to white."""
    if not counts:
        return "#FFFFFF"
    top, _ = counts.most_common(1)[0]
    return top if _sat_light(top)[1] >= 0.6 else "#FFFFFF"


def _rgb_hex(c) -> str | None:
    """A drawing's colour (RGB floats 0-1, or grey / CMYK components) as #RRGGBB."""
    if c is None:
        return None
    c = tuple(c)
    if len(c) == 1:
        c = (c[0], c[0], c[0])
    elif len(c) == 4:
        k = c[3]
        c = tuple((1 - x) * (1 - k) for x in c[:3])
    elif len(c) != 3:
        return None
    r, g, b = (max(0, min(255, round(x * 255))) for x in c)
    return f"#{r:02X}{g:02X}{b:02X}"


def _bucket(hex_: str) -> tuple[int, int, int]:
    """Near-identical colours (anti-aliasing, rounding in the PDF's colour maths) count as one."""
    return tuple(int(hex_[i:i + 2], 16) // 12 for i in (1, 3, 5))


def _drawn_colours(page) -> tuple[Counter[str], str | None]:
    """What the page itself draws, by colour: the area of filled shapes (title bars, bands,
    boxes), a thin share for outlines, and text weighted by the area its glyphs cover — so
    larger text (titles) counts more than body text. Each weight is a share of the page's area.
    Raster images (photos, logos, scans) are not read at all. Also returns the page's own
    ground: the fill that covers most of the page, or None for unpainted (white) paper."""
    area = max(1.0, page.rect.width * page.rect.height)
    out: Counter[str] = Counter()
    ground, ground_area = None, 0.0
    # one path at a time (never all paths at once: a page of vector art can hold tens of thousands of
    # paths, see extraction.pdf.vector_paths); only what the colour count needs is kept
    import pymupdf
    drawings: list[dict] = []
    try:
        page.get_cdrawings(callback=lambda d: drawings.append(
            {"rect": pymupdf.Rect(d["rect"]), "fill": d.get("fill"), "fill_opacity": d.get("fill_opacity"),
             "color": d.get("color"), "width": d.get("width")}))
    except Exception:  # noqa: BLE001 - a page we can't trace adds nothing
        drawings = []
    for d in drawings:
        r = d.get("rect")
        if r is None:
            continue
        r = r & page.rect
        if r.is_empty:
            continue
        a = abs(r.width * r.height)
        fill = _rgb_hex(d.get("fill"))
        if fill and (d.get("fill_opacity") or 1) >= 0.3:
            share = a / area * (d.get("fill_opacity") or 1)
            out[fill] += share
            if a / area >= 0.6 and a > ground_area:
                ground, ground_area = fill, a
        stroke = _rgb_hex(d.get("color"))
        if stroke and (d.get("stroke_opacity") or 1) >= 0.3:
            w = d.get("width") or 1.0
            out[stroke] += min(a, (r.width + r.height) * 2 * w) / area
    try:
        blocks = page.get_text("dict")["blocks"]
    except Exception:  # noqa: BLE001
        blocks = []
    spans = [sp for b in blocks if b.get("type") == 0 for ln in b["lines"] for sp in ln["spans"] if sp["text"].strip()]
    for sp in spans:
        size = sp.get("size") or 0
        n = len(sp["text"].strip())
        out[f"#{sp['color'] & 0xFFFFFF:06X}"] += n * size * size * 0.5 / area
    return out, ground


def _template_images(doc, sampled: list[int]) -> dict:
    """Pictures placed on most of the sampled pages (the same image each time): the document's
    template — a slide master's background and title bar, a footer band, the logo. Maps each
    to its colours, as (hex, share of the picture's pixels), most common first."""
    on_pages: dict[int, set[int]] = {}
    for i in sampled:
        try:
            infos = doc[i].get_image_info(xrefs=True)
        except Exception:  # noqa: BLE001
            continue
        for info in infos:
            if info.get("xref"):
                on_pages.setdefault(info["xref"], set()).add(i)
    need = max(2, (len(sampled) + 1) // 2)
    out = {}
    for xref, pages in on_pages.items():
        if len(pages) < need:
            continue
        try:
            import pymupdf
            pix = pymupdf.Pixmap(doc, xref)
            if pix.alpha:
                pix = pymupdf.Pixmap(pix, 0)
            if pix.n != 3:
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
            im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        except Exception:  # noqa: BLE001 - a picture we can't decode adds nothing
            continue
        im.thumbnail((300, 300))
        q = im.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
        pal = q.getpalette() or []
        total = max(1, im.width * im.height)
        cols = sorted(((count / total, f"#{pal[idx * 3]:02X}{pal[idx * 3 + 1]:02X}{pal[idx * 3 + 2]:02X}")
                       for count, idx in q.getcolors() or []), reverse=True)
        out[xref] = [(h, share) for share, h in cols]
    return out


def _template_colours(doc, page, template: dict) -> list[tuple[str, float, bool]]:
    """(hex, share of the page's area, whether this picture is the page's ground) for each
    template picture on this page."""
    if not template:
        return []
    area = max(1.0, page.rect.width * page.rect.height)
    out = []
    for info in page.get_image_info(xrefs=True):
        cols = template.get(info.get("xref"))
        if not cols:
            continue
        import pymupdf
        r = pymupdf.Rect(info["bbox"]) & page.rect
        if r.is_empty:
            continue
        a = abs(r.width * r.height) / area
        for i, (h, share) in enumerate(cols):
            out.append((h, a * share, i == 0 and a >= 0.6 and share >= 0.5))
    return out


def _base_font(name: str) -> str:
    return re.sub(r"^[A-Z]{6}\+", "", name or "")


def _declared_kinds(doc, sampled: list[int]) -> dict[str, str]:
    """Each font's kind as the PDF declares it in the font's descriptor: /Flags bit 1 fixed
    pitch (mono), bit 2 serif, otherwise sans."""
    out: dict[str, str] = {}
    for i in sampled:
        for f in doc[i].get_fonts():
            xref, base = f[0], _base_font(f[3])
            if not xref or base in out:
                continue
            try:
                t, v = doc.xref_get_key(xref, "FontDescriptor")
                if t != "xref":
                    t2, v2 = doc.xref_get_key(xref, "DescendantFonts")
                    m = re.search(r"(\d+) 0 R", v2 or "")
                    if t2 == "array" and m:
                        t, v = doc.xref_get_key(int(m.group(1)), "FontDescriptor")
                if t != "xref":
                    continue
                ft, fv = doc.xref_get_key(int(v.split()[0]), "Flags")
                if ft != "int":
                    continue
                flags = int(fv)
            except Exception:  # noqa: BLE001
                continue
            out[base] = "mono" if flags & 1 else "serif" if flags & 2 else "sans"
    return out


def _pdf_typography(doc, sampled: list[int]) -> dict | None:
    """The PDF's heading and body fonts matched to the closest font choices by what the fonts
    are like, not by their names: serif, sans or mono (from the font's own flags) and how wide
    they set text (each span's printed width against the same text in Helvetica). Body text is
    the size most characters are set in; headings are text clearly larger than that. None when
    the PDF has no text to go by."""
    import pymupdf

    spans = []
    for i in sampled:
        try:
            blocks = doc[i].get_text("dict")["blocks"]
        except Exception:  # noqa: BLE001
            continue
        for b in blocks:
            if b.get("type") != 0:
                continue
            for ln in b["lines"]:
                for sp in ln["spans"]:
                    text = sp["text"].strip()
                    if len(text) >= 3 and sp.get("size", 0) >= 4 and sp["text"].isprintable():
                        spans.append(sp)
    if not spans:
        return None
    declared = _declared_kinds(doc, sampled)
    by_size: Counter[float] = Counter()
    for sp in spans:
        by_size[round(sp["size"])] += len(sp["text"].strip())
    body_size = by_size.most_common(1)[0][0]

    def pick(group: list[dict]) -> str | None:
        kinds: Counter[str] = Counter()      # as the PDF declares its fonts
        guessed: Counter[str] = Counter()    # as MuPDF read the font file (or its stand-in)
        widths, weights = 0.0, 0.0
        for sp in group:
            n = len(sp["text"])
            name = _base_font(sp.get("font", ""))
            kind = declared.get(name) or next((k for d, k in declared.items() if name and d.startswith(name)), None)
            if kind:
                kinds[kind] += n
            flags = sp.get("flags", 0)
            guessed["mono" if flags & 8 else "serif" if flags & 4 else "sans"] += n
            ref = pymupdf.get_text_length(sp["text"], fontname="helv", fontsize=sp["size"])
            real = sp["bbox"][2] - sp["bbox"][0]
            if ref > 0 and real > 0:
                widths += min(1.6, max(0.6, real / ref)) * n
                weights += n
        kinds = kinds or guessed
        if not kinds:
            return None
        return theming.closest_font(kinds.most_common(1)[0][0], widths / weights if weights else 1.0)

    body = pick([sp for sp in spans if round(sp["size"]) == body_size])
    heading = pick([sp for sp in spans if sp["size"] >= body_size * 1.3]) or body
    return {"heading_font": heading or "system", "body_font": body or "system", "base_size": 16}


def analyze_pdf(data: bytes) -> dict:
    """Colours from what the PDF itself draws, and fonts from the fonts it embeds.

    The colours come from the vector shapes on the sampled pages (title bars, bands, boxes:
    their area) and from the text (by the area of its glyphs, so titles count more), not from
    the pictures: a deck full of product photos would otherwise come out in the photos'
    colours. A colour that comes back on many pages (the deck's own title bar, footer band,
    heading colour) counts for more than one that appears once. A PDF that draws nothing but
    pictures (a scan) falls back to the colours of the rendered pages.

    A picture that is on most sampled pages is part of the document's template (a slide
    master's background with its title bar, a footer band, the logo), not a photo: its colours
    count, by the area it covers on each page. A picture on one page (a photo) never does."""
    import pymupdf

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as e:  # noqa: BLE001
        raise FetchError("That PDF can't be opened.") from e
    fonts = []
    sampled = _sample_pages(doc.page_count, PDF_SAMPLE_PAGES)
    weight: Counter[tuple] = Counter()       # colour bucket -> summed share of page area
    pages_with: Counter[tuple] = Counter()   # colour bucket -> sampled pages it is drawn on
    exact: dict[tuple, Counter[str]] = {}
    grounds: Counter[str] = Counter()
    template = _template_images(doc, sampled)
    for i in sampled:
        page = doc[i]
        drawn, ground = _drawn_colours(page)
        for hex_, share, covers in _template_colours(doc, page, template):
            drawn[hex_] += share
            if covers and ground is None:
                ground = hex_
        grounds[ground or "#FFFFFF"] += 1
        seen = set()
        for hex_, w in drawn.items():
            b = _bucket(hex_)
            weight[b] += w
            exact.setdefault(b, Counter())[hex_] += w
            seen.add(b)
        for b in seen:
            pages_with[b] += 1
        for f in page.get_fonts():
            name = re.sub(r"^[A-Z]{6}\+", "", f[3] or "")
            name = re.sub(r"[-,](Bold|Regular|Italic|Medium|Light|Semibold|SemiBold|Black|MT|PS).*$", "", name)
            name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).strip()
            if name:
                fonts.append(name)
    ranked = [f for f, _ in Counter(fonts).most_common(4)]
    n = max(1, len(sampled))
    counts: Counter[str] = Counter()
    for b, w in weight.items():
        # Repeated on many pages = the document's own look (its chrome); once = one picture-like page.
        counts[exact[b].most_common(1)[0][0]] += w * (pages_with[b] / n) ** 2
    if sum(counts.values()) < 0.005:              # nothing drawn but pictures: a scan
        return _analyze_pdf_pixels(doc, sampled, ranked)
    ground = grounds.most_common(1)[0][0]
    background = ground if _sat_light(ground)[1] >= 0.6 else "#FFFFFF"
    return _proposal(palette_from_counts(counts, background=background), ranked, None, source="your PDF",
                     typography=_pdf_typography(doc, sampled))


def _analyze_pdf_pixels(doc, sampled: list[int], ranked: list[str]) -> dict:
    """For a PDF that is only pictures (a scan): the colours of the rendered pages."""
    counts: Counter[str] = Counter()
    for i in sampled:
        png = doc[i].get_pixmap(dpi=PDF_SAMPLE_DPI).tobytes("png")
        im = Image.open(io.BytesIO(png)).convert("RGB")
        im.thumbnail((700, 700))                        # enough detail for colour, fast to quantize
        q = im.quantize(colors=12, method=Image.Quantize.MEDIANCUT)
        pal = q.getpalette() or []
        for count, idx in q.getcolors() or []:
            r, g, b = pal[idx * 3: idx * 3 + 3]
            counts[f"#{r:02X}{g:02X}{b:02X}"] += count
    return _proposal(palette_from_counts(counts, background=_background_from_counts(counts)), ranked, None,
                     source="your PDF")

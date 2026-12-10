"""Tesseract OCR wrapper (runs locally — no document leaves the server; PLAN D2).

Two entry points:
- `ocr_page`  — full-page OCR for scanned pages, word boxes + confidence.
- `ocr_crop`  — re-read one figure's region for the independent re-extraction check.
"""

from __future__ import annotations

import csv
import io
import math
import shutil
import subprocess
from dataclasses import dataclass

import numpy as np
import pymupdf
from PIL import Image, ImageFilter, ImageOps

from app.jobs import UserFacingError

OCR_DPI = 300
CROP_DPI = 400


@dataclass(frozen=True)
class OcrWord:
    text: str
    bbox: tuple[float, float, float, float]   # deskewed page space (for layout), PDF points
    conf: float                               # 0..1
    src: tuple[float, float, float, float]    # original page space (for tracing to the PDF)


def tesseract_bin() -> str:
    path = shutil.which("tesseract")
    if not path:
        raise UserFacingError("Scanned pages can't be read right now (OCR engine unavailable). "
                              "Our team has been notified.", retryable=True)
    return path


# Callers run many Tesseract processes side by side (one per core). Tesseract's own
# OpenMP threads on top of that oversubscribe the CPU and make every call slower.
_TESS_ENV = {**__import__("os").environ, "OMP_THREAD_LIMIT": "1"}


def _run(png: bytes, *args: str, timeout: int = 180) -> str:
    proc = subprocess.run([tesseract_bin(), "stdin", "stdout", *args], input=png,
                          capture_output=True, timeout=timeout, env=_TESS_ENV)
    if proc.returncode != 0:
        raise RuntimeError(f"tesseract failed: {proc.stderr.decode(errors='replace')[:500]}")
    return proc.stdout.decode("utf-8", errors="replace")


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def render(page: pymupdf.Page, dpi: int, clip: pymupdf.Rect | None = None) -> Image.Image:
    pix = page.get_pixmap(dpi=dpi, clip=clip, colorspace=pymupdf.csGRAY)
    return Image.frombytes("L", (pix.width, pix.height), pix.samples)


def dark_on_light(img: Image.Image) -> Image.Image:
    """Tesseract reads dark text on a light background. A figure printed light on a dark
    or coloured band (white '12' on teal) is read wrongly or not at all — often losing a
    thin '1' — so invert crops whose text is lighter than their background. The background
    is the crop's edge; the text is whichever side of it has more strongly differing pixels."""
    a = np.asarray(img, dtype=np.int16)
    if a.size == 0 or min(a.shape) < 3:
        return img
    edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    bg = int(np.median(edge))
    lighter, darker = int((a > bg + 50).sum()), int((a < bg - 50).sum())
    return ImageOps.invert(img) if lighter > darker else img


def _binary(img: Image.Image) -> np.ndarray:
    a = np.asarray(img, dtype=np.uint8)
    return a < 128


def estimate_skew(img: Image.Image) -> float:
    """Skew angle in degrees (projection-profile method), searched in +/-2 degrees."""
    small = img.copy()
    small.thumbnail((1000, 1000))
    best, best_score = 0.0, -1.0
    for tenth in range(-20, 21):
        ang = tenth / 10
        rot = small.rotate(ang, fillcolor=255, resample=Image.NEAREST)
        prof = _binary(rot).sum(axis=1).astype(np.float64)
        score = float(np.var(np.diff(prof)))
        if score > best_score:
            best, best_score = ang, score
    return best


def preprocess(img: Image.Image) -> tuple[Image.Image, float]:
    """Despeckle, deskew, binarise. Returns (image, angle applied in degrees)."""
    img = img.filter(ImageFilter.MedianFilter(3))
    img = ImageOps.autocontrast(img)
    angle = estimate_skew(img)
    if abs(angle) >= 0.1:
        img = img.rotate(angle, fillcolor=255, resample=Image.BICUBIC)
    img = img.point(lambda v: 255 if v > 160 else 0)
    return img, angle


# Characters OCR invents from specks at word edges; never part of a printed figure.
_EDGE_NOISE = "\"'`“”‘’~_|:;"
_NOISE_ONLY = set(".,:;_~`'\"‘’“”|^*")
# A lone character or two that Tesseract itself barely believes is texture in a photo or
# illustration (a flower read as '2' at 18%), not printed text.
SPECK_MAX_CONF = 0.3


def _clean(text: str) -> str:
    return text.strip(_EDGE_NOISE)


@dataclass(frozen=True)
class Prepared:
    png: bytes
    angle: float
    width: int
    height: int


def prepare_page(page: pymupdf.Page) -> Prepared:
    """Render + clean up a page for OCR. Uses PyMuPDF, so call it from one thread."""
    img, angle = preprocess(render(page, OCR_DPI))
    return Prepared(_png(img), angle, img.width, img.height)


def run_prepared(prep: Prepared) -> list[OcrWord]:
    """Run Tesseract on a prepared page. Thread-safe (subprocess), so pages OCR in parallel."""
    tsv = _run(prep.png, "--psm", "3", "-c", "preserve_interword_spaces=1", "tsv")
    scale = 72 / OCR_DPI
    cx, cy = prep.width / 2, prep.height / 2
    # PIL rotated the image counter-clockwise by `angle`; map boxes back to the original page.
    t = math.radians(prep.angle)
    cos, sin = math.cos(t), math.sin(t)

    def unrotate(x: float, y: float) -> tuple[float, float]:
        dx, dy = x - cx, y - cy
        return cx + dx * cos - dy * sin, cy + dx * sin + dy * cos

    words: list[OcrWord] = []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        text = (row.get("text") or "").strip()
        if not text or row.get("level") != "5":
            continue
        conf = max(0.0, float(row["conf"])) / 100
        text = _clean(text)
        if not text or set(text) <= _NOISE_ONLY or (len(text) == 1 and not text.isalnum() and conf < 0.5) \
                or (len(text) <= 2 and conf < SPECK_MAX_CONF):
            continue
        x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
        pts = [unrotate(x, y), unrotate(x + w, y), unrotate(x, y + h), unrotate(x + w, y + h)]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        straight = (x * scale, y * scale, (x + w) * scale, (y + h) * scale)
        src = (min(xs) * scale, min(ys) * scale, max(xs) * scale, max(ys) * scale)
        words.append(OcrWord(text, straight, conf, src))
    return words


def ocr_page(page: pymupdf.Page) -> list[OcrWord]:
    return run_prepared(prepare_page(page))


def read_batch(images: list[Image.Image], *, psm: int = 6, guide: Image.Image | None = None) -> list[str]:
    """Read many figure crops with ONE Tesseract call, each crop on a page of its own (one
    multi-page TIFF, each page the crop as it would be read alone: _page_alone). Tesseract
    reads each page by itself, so a crop's reading never depends on which crops share its call
    (stacked on one sheet, as before, the sheet's layout was found across all its crops, and a
    figure's reading changed with its neighbours). Tesseract's start-up dominates per-crop cost,
    so this is several times faster than a call per crop on reports with thousands of figures.
    A crop Tesseract finds nothing on comes back as ''.

    `psm`: how Tesseract finds the text on each page: 6, one block of lines; 11, sparse text,
    each word found by itself (a figure set large beside smaller words, which a block reading
    takes as one line and misreads). `guide`: under each crop, the same line of reference
    figures rendered at the crop resolution; only the crop's words are
    returned. A short line read on a page by itself is sometimes misread where the same line
    read among other lines of figures is not; the guide line is the same on every page and in
    every call, so a crop's reading still depends on nothing but the crop."""
    if not images:
        return []
    pages, ends = [], []
    for im in images:
        page = _page_alone(im)
        ends.append(page.height - 30)       # (halfway down the crop's bottom margin: its words lie above)
        if guide is not None:
            both = Image.new("L", (max(page.width, guide.width + 40), page.height + guide.height + 60), 255)
            both.paste(page, (0, 0))
            both.paste(guide, (20, page.height))
            page = both
        pages.append(page)
    buf = io.BytesIO()
    pages[0].save(buf, format="TIFF", save_all=True, append_images=pages[1:])
    tsv = _run(buf.getvalue(), "--psm", str(psm), "-c", f"tessedit_char_whitelist={CROP_WHITELIST}", "tsv", timeout=300)
    out: list[list[tuple[int, str]]] = [[] for _ in images]
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        t = (row.get("text") or "").strip()
        if not t or row.get("level") != "5":
            continue
        n = int(row["page_num"]) - 1
        if 0 <= n < len(out) and int(row["top"]) + int(row["height"]) / 2 < ends[n]:
            out[n].append((int(row["left"]), t))
    return [" ".join(t for _, t in sorted(parts)) for parts in out]


def _page_alone(im: Image.Image) -> Image.Image:
    """A crop as one page: contrast stretched, a white border round it, set with the margins a
    sheet of crops gave each one (20 px either side, 60 px over and under)."""
    im = ImageOps.expand(ImageOps.autocontrast(im), border=12, fill=255)
    page = Image.new("L", (im.width + 40, im.height + 120), 255)
    page.paste(im, (20, 60))
    return page


GUIDE_LINE = "12,345.67  (8,901)  23.4%  5,678"   # every digit, a thousands comma, decimals, brackets, a percentage


def reference_line(dpi: int) -> Image.Image:
    """GUIDE_LINE as a report prints figures (Helvetica, 9 pt), rendered at `dpi`."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=300, height=40)
        page.insert_text((10, 25), GUIDE_LINE, fontsize=9, fontname="helv")
        return render(page, dpi, pymupdf.Rect(5, 12, 200, 30))


CROP_WHITELIST = "0123456789.,()%-–—₹$€£xXbpsRs "


def ocr_image(img: Image.Image, *, psm: int = 7, upscale: int = 1) -> tuple[str, float]:
    """Read one figure crop. psm 7 = one line, 8 = one word, 10 = one character.
    Short, isolated numbers (page numbers, single digits) read far better upscaled
    in single-word mode. Returns (text, min word confidence)."""
    img = ImageOps.autocontrast(img)
    if upscale > 1:
        img = img.resize((img.width * upscale, img.height * upscale), Image.LANCZOS)
    img = ImageOps.expand(img, border=40 if upscale > 1 else 20, fill=255)   # tesseract reads badly at the edge
    tsv = _run(_png(img), "--psm", str(psm), "-c", f"tessedit_char_whitelist={CROP_WHITELIST}", "tsv", timeout=30)
    parts, confs = [], []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        t = (row.get("text") or "").strip()
        if t and row.get("level") == "5":
            parts.append(t)
            confs.append(max(0.0, float(row["conf"])) / 100)
    return " ".join(parts), (min(confs) if confs else 0.0)


def ocr_crop(page: pymupdf.Page, bbox: tuple[float, float, float, float], pad: float = 2.0) -> tuple[str, float]:
    """Read a single figure from the rendered page image."""
    x0, y0, x1, y1 = bbox
    clip = pymupdf.Rect(x0 - pad, y0 - pad, x1 + pad, y1 + pad) & page.rect
    return ocr_image(dark_on_light(render(page, CROP_DPI, clip)))



LOGO_MAX_PX = 700


def read_pictures(page: pymupdf.Page, rects: list[pymupdf.Rect], dpi: int = 150) -> str:
    """The words in some pictures on a page (logos): each rendered on its own, stacked into one
    image with white space between them, and read as sparse text in one Tesseract call (one
    call, not one per picture: starting Tesseract costs more than reading a logo)."""
    crops = [ImageOps.autocontrast(dark_on_light(render(page, dpi, r))) for r in rects]
    crops = [c for c in crops if c.width and c.height]
    for c in crops:
        c.thumbnail((LOGO_MAX_PX, LOGO_MAX_PX))       # a logo's letters are large: more pixels only cost time
    if not crops:
        return ""
    gap = 30
    sheet = Image.new("L", (max(c.width for c in crops) + 2 * gap, sum(c.height + gap for c in crops) + gap), 255)
    y = gap
    for c in crops:
        sheet.paste(c, (gap, y))
        y += c.height + gap
    tsv = _run(_png(sheet), "--psm", "11", "tsv", timeout=30)
    words = []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        t = _clean((row.get("text") or "").strip())
        if t and row.get("level") == "5" and float(row["conf"]) >= 50:
            words.append(t)
    return " ".join(words)

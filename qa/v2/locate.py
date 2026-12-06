"""Where on its PDF page each web cut (a chart or diagram picture / vector cut, as screenshotted
by shoot.mjs) comes from. Runs in the dev image (pymupdf, numpy, PIL):

    docker run --rm --memory 2g -v <pdf-dir>:/in:ro -v <run-dir>:/w -v <qa/v2>:/qa:ro \
        publishpdf-ninechecks-qa:base python /qa/locate.py /in/<file.pdf> /w/cuts-job.json /w/cuts.json

job = {"items": [{"key", "file" (path under /w), "page"}]}. For each item: normalised
cross-correlation of the screenshot against its own PDF page, over template widths from 30 pt to
the page width (the web shows a cut at any size), coarse at 0.5 px/pt, then refined at 1 px/pt.
Writes {"<key>": {"page", "bbox" (PDF points), "ncc"}}.
"""
import json
import sys

import numpy as np
import pymupdf
from PIL import Image

pdf, job_path, out_path = sys.argv[1:4]
doc = pymupdf.open(pdf)
job = json.load(open(job_path))
S0, S1 = 0.5, 1.0
_gray = {}


def gray(n, s):
    if (n, s) not in _gray:
        pix = doc[n - 1].get_pixmap(matrix=pymupdf.Matrix(s, s), colorspace=pymupdf.csGRAY, alpha=False)
        _gray[(n, s)] = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width).astype(np.float64)
    return _gray[(n, s)]


def fast(n: int) -> int:
    """The smallest m >= n whose prime factors are 2, 3 and 5."""
    while True:
        m = n
        for f in (2, 3, 5):
            while m % f == 0:
                m //= f
        if m == 1:
            return n
        n += 1


def ncc_max(P, T):
    th, tw = T.shape
    H, W = P.shape
    t = T - T.mean()
    tn = np.sqrt((t * t).sum())
    if tn < 1e-6:
        return -1.0, (0, 0)
    fh, fw = fast(H + th), fast(W + tw)     # FFT sizes with small prime factors only: much faster
    corr = np.fft.irfft2(np.fft.rfft2(P, (fh, fw)) * np.conj(np.fft.rfft2(t, (fh, fw))), (fh, fw))[:H - th + 1, :W - tw + 1]
    ii = np.pad(P, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    i2 = np.pad(P * P, ((1, 0), (1, 0))).cumsum(0).cumsum(1)

    def win(a):
        return a[th:, tw:] - a[:-th, tw:] - a[th:, :-tw] + a[:-th, :-tw]
    s1, s2 = win(ii), win(i2)
    var = np.maximum(s2 - s1 * s1 / (th * tw), 0)
    score = np.where(var > 1e-3, corr / (np.sqrt(var) * tn + 1e-9), -1)
    k = int(np.argmax(score))
    y, x = divmod(k, score.shape[1])
    return float(score[y, x]), (x, y)


def fit(I, P, s, w_pt):
    tw = max(3, round(w_pt * s))
    th = max(3, round(w_pt * I.height / I.width * s))
    if tw > P.shape[1] or th > P.shape[0]:
        return None
    T = np.asarray(I.resize((tw, th), Image.BILINEAR), np.float64)
    sc, (x, y) = ncc_max(P, T)
    return sc, [round(x / s, 1), round(y / s, 1), round((x + tw) / s, 1), round((y + th) / s, 1)]


out = {}
for it in job["items"]:
    n = it["page"]
    if not 1 <= n <= doc.page_count:
        continue
    try:
        I = Image.open(it["file"]).convert("L")
    except Exception as e:  # noqa: BLE001
        out[it["key"]] = {"error": str(e)[:80]}
        continue
    page_w = doc[n - 1].rect.width
    P0 = gray(n, S0)
    tried, w = [], 30.0
    while w <= page_w * 1.01:
        # a template under 12 px a side at the coarse scale matches noise anywhere: skipped
        if min(w, w * I.height / I.width) * S0 >= 12:
            r = fit(I, P0, S0, w)
            if r:
                tried.append((r[0], r[1], w))
        w *= 1.08
    # the largest fit close to the best one: a big picture also matches small patches of itself
    best = max(tried, key=lambda t: t[0]) if tried else None
    if best is not None:
        best = max((t for t in tried if t[0] >= best[0] - 0.06), key=lambda t: t[2])
    if it.get("debug"):
        print(it["key"], sorted(((round(t[0], 3), round(t[2])) for t in tried), reverse=True)[:8])
    if best is None:
        out[it["key"]] = {"error": "no fit"}
        continue
    P1 = gray(n, S1)
    fine = None
    for f in ((1.0,) if best[0] >= 0.95 else (0.96, 1.0, 1.04)):
        r = fit(I, P1, S1, best[2] * f)
        if r and (fine is None or r[0] > fine[0]):
            fine = r
    sc, bb = fine if fine and fine[0] >= best[0] - 0.05 else best[:2]
    out[it["key"]] = {"page": n, "bbox": bb, "ncc": round(sc, 3)}
json.dump(out, open(out_path, "w"))
print(f"located {len(out)} cut(s)")

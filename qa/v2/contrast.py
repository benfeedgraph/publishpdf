"""Text a reader can't see: drawn in about the colour of what is under it (white words on a
background fill the cut dropped). Runs in the dev image (PIL):

    docker run --rm --memory 2g -v <run-dir>:/w -v <qa/v2>:/qa:ro publishpdf-ninechecks-qa:base python /qa/contrast.py /w

For every text box shoot.mjs recorded (its node, box and colour), the 1440 px screenshot of the
page's region is sampled inside the box: the background is the most common colour there, and the
text's colour is compared with it (WCAG contrast ratio). A node whose boxes all fall under 1.35:1
is invisible. Writes <run-dir>/contrast.json = {page: {"low": [[node id, text, ratio]], "checked": n}}.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

from PIL import Image

Image.MAX_IMAGE_PIXELS = None
d = Path(sys.argv[1])
dom = json.loads((d / "dom.json").read_text())


def rgb(c: str):
    m = re.findall(r"[\d.]+", c or "")
    if len(m) < 3:
        return None
    if len(m) >= 4 and float(m[3]) <= 0.02:
        return None
    return tuple(int(float(x)) for x in m[:3])


def lum(c):
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = c
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def ratio(a, b):
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


out = {}
for n, R in dom["pages"].items():
    shot, clip = R.get("shot"), R.get("clip")
    if not shot or not clip or not (d / shot).exists():
        continue
    im = Image.open(d / shot).convert("RGB")
    W, H = im.size
    nodes = {i: (t, rgb(c)) for i, t, c in R.get("nodes") or []}
    per = {}
    for i, x, y, w, h in R.get("textRects") or []:
        t, col = nodes.get(i, ("", None))
        if col is None or w < 4 or h < 4:
            continue
        x0, y0 = max(0, x - clip["x"]), max(0, y - clip["y"])
        x1, y1 = min(W, x0 + w), min(H, y0 + h)
        if x1 - x0 < 3 or y1 - y0 < 3:
            continue
        box = im.crop((x0, y0, x1, y1)).resize((min(40, x1 - x0), min(16, y1 - y0)))
        px = list(box.getdata())
        bg = Counter((r // 16 * 16 + 8, g // 16 * 16 + 8, b // 16 * 16 + 8) for r, g, b in px).most_common(1)[0][0]
        per.setdefault(i, []).append(ratio(col, bg))
    low = [[i, nodes[i][0][:120], round(max(rs), 2)] for i, rs in per.items() if max(rs) < 1.35 and re.search(r"\w", nodes[i][0])]
    out[n] = {"low": low, "checked": len(per)}
(d / "contrast.json").write_text(json.dumps(out, ensure_ascii=False))
print(f"contrast: {sum(len(v['low']) for v in out.values())} invisible text node(s) over {len(out)} page(s)")

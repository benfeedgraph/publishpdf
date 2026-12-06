"""One PNG per PDF page: the PDF page on the left, its web region (1440 px screenshot) on the right,
with the page's failing checks in the header. Runs in the dev image (PIL):

    docker run --rm --memory 2g -v <run-dir>:/w -v <qa/v2>:/qa:ro publishpdf-ninechecks-qa:base python /qa/pairs.py /w

Writes <run-dir>/pairs/pair-NN.png.
"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

Image.MAX_IMAGE_PIXELS = None
d = Path(sys.argv[1])
c = json.loads((d / "checks.json").read_text())
(d / "pairs").mkdir(exist_ok=True)
W, HEAD, MAXH = 900, 54, 4200
CHECKS = ["present", "title", "order", "misplaced", "missing", "doubled", "charts", "diagrams", "tables", "crawl", "visual"]
n_out = 0
for n_s, r in c["pages"].items():
    n = int(n_s)
    nn = f"{n:02d}"
    pdf = Image.open(d / "pdf" / f"page-{nn}.png").convert("RGB")
    pdf = pdf.resize((W, max(1, int(pdf.height * W / pdf.width))))
    web = None
    if r.get("shot") and (d / r["shot"]).exists():
        web = Image.open(d / r["shot"]).convert("RGB")
        web = web.resize((W, max(1, int(web.height * W / web.width))))
        if web.height > MAXH:
            web = web.crop((0, 0, W, MAXH))
    h = max(pdf.height, web.height if web else 200) + HEAD
    img = Image.new("RGB", (W * 2 + 24, h), "white")
    img.paste(pdf, (0, HEAD))
    dr = ImageDraw.Draw(img)
    if web:
        img.paste(web, (W + 24, HEAD))
    else:
        dr.rectangle((W + 24, HEAD, W * 2 + 23, HEAD + 200), outline=(200, 0, 60), width=3)
        dr.text((W + 40, HEAD + 90), "Not found on the web", fill=(200, 0, 60))
    fails = [k for k in CHECKS if k in r and not r[k].get("pass") and not r[k].get("na")]
    dr.text((8, 8), f"PDF page {n}", fill="black")
    dr.text((W + 32, 8), f"Web, as the app shows it (1440 px): /{r['present'].get('html') or '-'}", fill="black")
    dr.text((8, 28), "FAIL: " + ", ".join(fails) if fails else "all checks pass", fill=(180, 0, 40) if fails else (20, 120, 60))
    img.save(d / "pairs" / f"pair-{nn}.png", optimize=True)
    n_out += 1
print(f"pairs: {n_out} in {d / 'pairs'}")

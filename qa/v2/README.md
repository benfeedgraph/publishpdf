# PublishPDF v2 test harness

Tests a build **through the real local app, as the user sees it**: the PDF is uploaded through the
same API calls the dashboard makes, the built site is read from the Step 3 Review preview (and the
published site when publishing is allowed), every PDF page's web region is screenshotted in Chrome,
and automatic checks compare the HTML with the PDF. No product code lives here.

## Run it

```sh
H=qa/v2; OUT=~/Desktop/pp/v2/harness/<run-name>
# 1. upload + build + save every site page (one PDF at a time, a fresh test workspace each)
~/Desktop/pp/itc-qa/scripts/slot.sh python3 -I $H/run_app.py --api http://127.0.0.1:<port> --out $OUT --publish <pdf>...
# 2. per PDF: PDF facts (dev image) -> screenshots + DOM facts (Chrome) -> checks -> gallery.html
for d in $OUT/*/; do python3 -I $H/gallery.py "$d"; done
# 3. one summary over all PDFs
python3 -I $H/gallery.py --index $OUT          # -> $OUT/summary.md, $OUT/index.html
```
`run_app.py --refetch` saves the site pages of earlier builds again (no new build).
`gallery.py --reshoot / --recheck` redo the screenshots / checks; `--ref` picks another reference
(for example the v2 labelled pages); `--mobile 1,4,9` picks the 390 px sample.

## Files

| File | What it does | Runs on |
|---|---|---|
| `run_app.py` | upload-url → inspect → create (the Confirm modal's values) → wait → save preview pages, report.md, figures.json; `--publish` tries Publish and saves `/sites/<slug>/` | host Python (stdlib) + `live-qa/scripts/qa_client.py` |
| `pdf_facts.py` | the PDF's own lines (text, box, size, bold, content and top-to-bottom order), running headers/footers, page images | dev image (pymupdf), via `slot.sh`, `--memory 2g` |
| `shoot.mjs` | per PDF page, the web region from anchor `#pN` to the next page's anchor: screenshot at 1440 px (and 390 px for a sample), visible text, screen-reader-only text, pictures, SVGs, tables, headings, text-over-text, white boxes | Chrome (playwright-core), one browser |
| `locate.py` | where on its PDF page each chart/diagram cut comes from (screenshot matching) | dev image |
| `checks.py` | the checks below → `checks.json`, `summary.md` | host Python (stdlib) |
| `reference.py` | charts (points), tables, diagrams, page titles from a model's reading of each page: the content inventory by default, or v2 labelled pages | — |
| `gallery.py` | runs the steps above when their output is missing and writes `gallery.html` (PDF left, web right, the page's pass/fail row) | host Python |
| `cases.json` | the user's earlier complaints as named test cases (PDF + pages + checks) | — |

## Checks (per PDF page)
present · title · order (DOM reading order vs the PDF's content, top-to-bottom and column order,
best of the three, ≥90%) · misplaced (a word only page N has, under another page) · missing (>2% of
words, or any 2+ digit number, absent from the HTML; screen-reader-only text counted apart as
"shown only as a picture") · doubled (a 4+ word PDF line shown more often than printed) · charts and diagrams, placed as they
are in the PDF (below) · tables (real
`<table>`, ≥95% of cells trace to the page) · crawl (≥95% of the page's numbers in the JavaScript-off
HTML) · visual (no text over text, no white box on a non-white page, at 1440 and 390 px).
Site (JavaScript off): numbers anywhere, one h1 per page, titles as headings, JSON-LD valid, Dataset
links resolve (page + anchor exist, or the file answers 200), canonical absolute, image alt filled.
Text repeated on most web pages and absent from the PDF (a footer note) is treated as site chrome.

### Charts and diagrams (placed as they are in the PDF)
A chart or diagram is shown as a **cut**: an `<img>` (the PDF's own picture or a cut of the page)
or an inline `<svg>` (a vector cut). The reference areas come from the v2 report document
(`~/Desktop/pp/v2/assembled/<pdf>/document.json`: page + bbox + points), else from the inventory
(no area). Each cut under a page is placed on that PDF page: from `data-page` / `data-bbox`
(PDF points) on the cut or an ancestor when the page declares it, else by matching its screenshot
against the page (`locate.py`, normalised cross-correlation, dev image). A chart passes when
(a) one cut covers ≥90% of its area and is at most 2.5× its size (else: split, partial, missing,
or inside a bigger picture); (b) that cut is under its own page; (c) its numbers are in the cut's
SVG `<text>` or in its values `<table>` (inside the `<figure>`, or a `<details>`/`<table>` right
after it); (d) none of the words printed inside its area show again elsewhere under the page.
Diagrams: the same, with (c) = its words readable in the cut's SVG text or its figure.
"Drawn as SVG" is reported as information only.

## Limits
- Charts, tables and titles are checked against a model's reading of the PDF (`reference.py`), not
  hand-made ground truth; a chart the reference misses is not checked.
- No OCR: words shown only inside a picture count as missing from the HTML (or as screen-reader
  only), and a picture of text shown next to the same HTML text is not caught as doubled.
- Order is the DOM order (what crawlers and screen readers read), not the visual order of a
  positioned overlay.
- A cut is placed by screenshot matching when the page doesn't declare its area: a picture that
  differs a lot from the PDF (recoloured, text replaced) may not be placed and then counts as missing.

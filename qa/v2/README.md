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
Or the whole thing for a list, two builds at a time, with regressions against earlier runs:
```sh
python3 -I $H/run_set.py --api http://127.0.0.1:<port> --out $OUT --pg-container <stack pg container> \
    --lanes 2 --baseline ~/Desktop/pp/v2/harness/baseline --prev <previous run dir> --commit <app commit> --list <pdfs.txt>
```
`run_set.py` writes `$OUT/progress.log` (one line per PDF), `results.jsonl`, `index.html`, `summary.md`,
`compare.md` (baseline → previous run → this run) and appends every regression (a page/check pair that
passed before and fails now, by owner) to `regressions.md` next to `$OUT`. `touch $OUT/HOLD` pauses new
uploads (builds in flight finish); `accepted.txt` (pdf|pN|check  # why) leaves judged items out of
the regression list; `$OUT/known.txt` lines show at the top of every gallery of the run.
`run_app.py --refetch` saves the site pages of earlier builds again (no new build).
`gallery.py --refacts / --reshoot / --recheck` redo the PDF facts / screenshots / checks; `--ref` picks
another reference (for example the v2 labelled pages), `--areas` another document for chart areas;
`--mobile 1,4,9` picks the 390 px sample. Each PDF also gets `pairs/pair-NN.png` (PDF left, web right).

PDF facts omit a white span of at most 3 pt only when its printed glyph area and surrounding
quarter-point margin are entirely white at eight pixels per PDF point. Small dark type and white
type on a contrasting background remain in the reader-visible reference. Regenerate existing
facts into a new directory before rechecking a gallery that shares baseline files.

## Files

| File | What it does | Runs on |
|---|---|---|
| `run_app.py` | upload-url → inspect → create (the Confirm modal's values) → wait → save preview pages, report.md, figures.json; `--publish` tries Publish and saves `/sites/<slug>/` | host Python (stdlib) + `live-qa/scripts/qa_client.py` |
| `pdf_facts.py` | the PDF's own lines (text, box, size, bold, content and top-to-bottom order), running headers/footers, page images | dev image (pymupdf), via `slot.sh`, `--memory 2g` |
| `shoot.mjs` | per PDF page, the web region from anchor `#pN` to the next page's anchor: screenshot at 1440 px (and 390 px for a sample), visible text, screen-reader-only text, pictures, SVGs, tables, headings, text-over-text, white boxes | Chrome (playwright-core), one browser |
| `locate.py` | where on its PDF page each chart/diagram cut comes from (screenshot matching) | dev image |
| `contrast.py` | text drawn in about the colour of what is under it (from the screenshot): unreadable, counted as missing | dev image (PIL) |
| `checks.py` | the checks below → `checks.json`, `summary.md` | host Python (stdlib) |
| `regress.py` | page/check pairs that passed in the previous run or the baseline and fail now, by owner (read, assemble, cuts, render, integration) | host Python |
| `run_set.py` | a list of PDFs through run_app + gallery + regress, two builds at a time, one browser | host Python |
| `pairs.py` | each page's PDF/web pair as its own PNG, failing checks in the header | dev image (PIL) |
| `reference.py` | charts (points), tables, diagrams, page titles from a model's reading of each page: the content inventory by default, or v2 labelled pages | — |
| `gallery.py` | runs the steps above when their output is missing and writes `gallery.html` (PDF left, web right, the page's pass/fail row) | host Python |
| `cases.json` | the user's earlier complaints as named test cases (PDF + pages + checks) | — |

## Checks (per PDF page)
present · title (only titles the page prints) · order (DOM reading order vs the best of eight
readings of the PDF page — content stream, top-to-bottom, cuts by widest gap/columns/rows, and the
same cuts over whole text blocks on pages of titled units — ≥90%) · misplaced (a word only page N has, under another page) · missing (>2% of
words, or any 2+ digit number, absent from the HTML; screen-reader-only text counted apart as
"shown only as a picture") · doubled (a 4+ word PDF line shown more often than printed) · charts and diagrams, placed as they
are in the PDF (below) · tables (real
`<table>`, ≥95% of cells trace to the page) · crawl (≥95% of the page's numbers in the JavaScript-off
HTML) · visual (no text over text, no white box on a non-white page, at 1440 and 390 px).
Site (JavaScript off): numbers anywhere, one h1 per page, titles as headings, JSON-LD valid, Dataset
links resolve (page + anchor exist, or the file answers 200), canonical absolute, image alt filled.
Text repeated on most web pages and absent from the PDF (a footer note, and its variants) is site
chrome. Both sides are normalised alike: a hyphen between letters is dropped with its line break, a
PDF text layer without spaces is matched letters-only, and a font used only for one letter at line
heads (a symbol font's bullet stored as "z") is read as a list mark. Text in a closed `<details>`,
screen-reader-only text and transparent SVG text are "in the HTML, not shown".

### Charts and diagrams (placed as they are in the PDF)
A chart or diagram is shown as a **cut**: an `<img>` (the PDF's own picture or a cut of the page)
or an inline `<svg>` (a vector cut). Independently measured PDF figure bounds and values live in
`figure_references/<source-pdf-sha256>.json`. A reviewed page and figure type use that reference
on every build of the same PDF. Other reference areas come from the v2 report document
(`~/Desktop/pp/v2/assembled/<pdf>/document.json`: page + bbox + points), else from the inventory
(no area). Each cut under a page is placed on that PDF page: from `data-page` / `data-bbox`
(PDF points) on the cut or an ancestor when the page declares it, else by matching its screenshot
against the page (`locate.py`, normalised cross-correlation, dev image). A chart passes when
(a) one cut covers ≥90% of its area and is at most 2.5× its size (else: split, partial, missing,
or inside a bigger picture). A measured figure may specify a tighter maximum size. A chart cut that also
covers a disjoint reference plot cannot represent both charts. A reviewed part with its own PDF
bounds is flagged if found again as a standalone cut. (b) that cut is under its own page; (c) its numbers are in the cut's
SVG `<text>` or in its values `<table>` (inside the `<figure>`, or a `<details>`/`<table>` right
after it); (d) none of the words printed inside its area show again elsewhere under the page.
Diagrams: the same, with (c) = its words readable in the cut's SVG text or its figure.
"Drawn as SVG" is reported as information only.

## Limits
- Except for reviewed figure bounds and values, charts, tables and titles use the available
  model reading of the PDF (`reference.py`). A chart absent from this reference is unchecked.
- No OCR: words shown only inside a picture count as missing from the HTML (or as screen-reader
  only), and a picture of text shown next to the same HTML text is not caught as doubled.
- Order is the DOM order (what crawlers and screen readers read), not the visual order of a
  positioned overlay.
- A cut is placed by screenshot matching when the page doesn't declare its area: a picture that
  differs a lot from the PDF (recoloured, text replaced) may not be placed and then counts as missing.

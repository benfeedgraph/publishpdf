"""PDF-vs-web gallery for one build, and the steps it needs.

    python3 -I qa/v2/gallery.py <run-dir> [--mobile 1,4,9] [--reshoot] [--recheck] [--ref <json>]
    python3 -I qa/v2/gallery.py --index <out-dir>          # one page + summary.md over every PDF in <out-dir>

For a run directory written by run_app.py it:
  1. reads the PDF's own pages (pdf_facts.py in the dev image, through slot.sh) unless pdf/facts.json exists;
  2. screenshots every PDF page's web region as the app shows it (shoot.mjs: headless Chrome,
     1440 px, and 390 px for a sample) unless dom.json exists (or --reshoot);
  3. runs the checks (checks.py) unless checks.json exists (or --recheck);
  4. writes gallery.html: per PDF page, the PDF page on the left, the web region on the right,
     and that page's pass/fail row.
"""
import argparse
import html
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOCKER = "/Applications/Docker.app/Contents/Resources/bin/docker"
SLOT = "/Users/diyavirmani/Desktop/pp/itc-qa/scripts/slot.sh"
IMAGE = "publishpdf-ninechecks-qa:base"
CHECKS = ["present", "title", "order", "misplaced", "missing", "doubled", "charts", "diagrams", "tables", "crawl", "visual"]
HELP = {
    "present": "the page has its anchor on the site, once",
    "title": "the page title (reference) is a heading of its region or its web section",
    "order": "the page's lines appear in PDF reading order in the web text (DOM order) >= 90%",
    "misplaced": "no word pair (or 3+ digit number) printed only on this PDF page shows under another page",
    "missing": "<=2% of the page's words and none of its numbers (2+ digits) absent from the HTML",
    "doubled": "no PDF line (4+ words) shown more often than the PDF prints it",
    "charts": "each chart placed as in the PDF: one cut covering its area, under its own page, its numbers in SVG text or its values table, none of its words repeated on the page",
    "diagrams": "each diagram placed as in the PDF: one cut covering its area, under its own page, its words readable in the cut or its figure, none repeated on the page",
    "tables": "a reference table is a real <table>; >=95% of its cells trace to the page's text",
    "crawl": ">=95% of the page's numbers in the JavaScript-off HTML",
    "visual": "no text over text and no white box on a non-white page (1440 and 390 px)",
}
CSS = """
:root{--bg:#f5f5f7;--card:#fff;--ink:#17171c;--muted:#5d5d6b;--line:#e2e2e8;--pass:#1f7a3f;--pass-bg:#e6f4ea;
--fail:#b3261e;--fail-bg:#fdeceb;--na:#6b6b78;--na-bg:#efeff3;--link:#3a35c4}
@media (prefers-color-scheme:dark){:root{--bg:#121216;--card:#1c1c22;--ink:#ececf1;--muted:#a3a3b1;--line:#30303a;
--pass:#7bd39a;--pass-bg:#173523;--fail:#ff9a90;--fail-bg:#3d1916;--na:#a3a3b1;--na-bg:#26262e;--link:#a9a6ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 -apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--link)}header{position:sticky;top:0;z-index:3;background:var(--card);border-bottom:1px solid var(--line);padding:10px 16px;
display:flex;gap:16px;align-items:center;flex-wrap:wrap}header h1{font-size:16px;margin:0}header label{color:var(--muted)}
.wrap{padding:16px;max-width:1700px;margin:0 auto}.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px;margin:0 0 16px}
table.sum{border-collapse:collapse;margin:6px 0 4px}table.sum td,table.sum th{border-bottom:1px solid var(--line);padding:4px 10px;text-align:left;vertical-align:top}
table.sum td.n{text-align:right;font-variant-numeric:tabular-nums}
.pass{color:var(--pass)}.fail{color:var(--fail)}.na{color:var(--na)}
.row h2{font-size:15px;margin:0 0 8px;display:flex;gap:10px;flex-wrap:wrap;align-items:baseline}.row h2 .muted{font-weight:400}
.muted{color:var(--muted);font-size:12px}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:14px}.pair figure{margin:0;min-width:0}.pair figcaption{font-size:12px;color:var(--muted);margin:0 0 4px}
.pair img{width:100%;display:block;border:1px solid var(--line);border-radius:6px;background:#fff}
.webbox{max-height:1500px;overflow:auto;border-radius:6px}.mob{display:flex;gap:12px;align-items:flex-start;margin-top:10px}
.mob img{width:195px;border:1px solid var(--line);border-radius:6px}
.miss{display:grid;place-items:center;min-height:200px;border:2px dashed var(--fail);border-radius:6px;color:var(--fail)}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0 4px}.chip{border-radius:999px;padding:2px 10px;font-size:12px;font-weight:600;cursor:help}
.chip.pass{background:var(--pass-bg)}.chip.fail{background:var(--fail-bg)}.chip.na{background:var(--na-bg)}
ul.why{margin:6px 0 0;padding-left:18px;color:var(--muted);font-size:12.5px}ul.why b{color:var(--ink)}
body.only-fail .row.ok{display:none}.row{scroll-margin-top:64px}
@media (max-width:760px){.pair{grid-template-columns:1fr}}
"""


def run(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd[:6]), "...", flush=True)
    subprocess.run(cmd, check=True, **kw)


def ensure_facts(d: Path, run_json: dict, force: bool = False) -> None:
    if (d / "pdf" / "facts.json").exists() and not force:
        return
    pdf = Path(run_json["pdf"])
    (d / "pdf").mkdir(parents=True, exist_ok=True)
    run([SLOT, DOCKER, "run", "--rm", "--memory", "2g", "-u", f"{os.getuid()}:{os.getgid()}",
         "-v", f"{pdf.parent}:/in:ro", "-v", f"{d / 'pdf'}:/out", "-v", f"{HERE}:/qa:ro",
         IMAGE, "python", "/qa/pdf_facts.py", f"/in/{pdf.name}", "/out"])


def ensure_cuts(d: Path, run_json: dict, areas: str | None) -> None:
    """Locate, on their own PDF page, the web cuts under pages that hold a reference chart or
    diagram (locate.py in the dev image). Writes cuts.json."""
    sys.path.insert(0, str(HERE))
    import reference
    stem = Path(run_json["pdf_name"]).stem
    ap = Path(areas) if areas else reference.default_areas(stem, d)
    pages = set(reference.load_areas(ap)) if ap else set()
    dom = json.loads((d / "dom.json").read_text())
    items = [{"key": f"p{int(n):02d}-{c['i']}", "file": f"/w/{c['shot']}", "page": int(n)}
             for n, R in dom["pages"].items() if int(n) in pages for c in R.get("cuts") or []
             if c.get("shot") and c["box"]["w"] >= 60 and c["box"]["h"] >= 40]
    (d / "cuts-job.json").write_text(json.dumps({"items": items}))
    if not items:
        (d / "cuts.json").write_text("{}")
        return
    pdf = Path(run_json["pdf"])
    run([SLOT, DOCKER, "run", "--rm", "--memory", "2g", "-u", f"{os.getuid()}:{os.getgid()}",
         "-v", f"{pdf.parent}:/in:ro", "-v", f"{d}:/w", "-v", f"{HERE}:/qa:ro",
         IMAGE, "python", "/qa/locate.py", f"/in/{pdf.name}", "/w/cuts-job.json", "/w/cuts.json"])


def chip(k: str, v: dict) -> str:
    cls = "na" if v.get("na") else ("pass" if v["pass"] else "fail")
    mark = "n/a" if cls == "na" else ("pass" if cls == "pass" else "FAIL")
    return f'<span class="chip {cls}" title="{html.escape(HELP.get(k, k))}">{k}: {mark}</span>'


def detail(k: str, v: dict) -> str | None:
    if v.get("na"):
        return None
    if k == "missing":
        s = f"{v['words_missing']}/{v['words']} words, {v['numbers_missing']}/{v['numbers']} numbers not in the HTML"
        if v.get("hidden_only_words") or v.get("hidden_only_numbers"):
            s += f"; only in screen-reader text (shown as a picture): {v['hidden_only_words']} words, {v['hidden_only_numbers']} numbers"
        if v.get("invisible_text"):
            s += "; invisible (text on a same-colour ground): " + " / ".join(html.escape(x) for x in v["invisible_text"][:4])
        if v.get("examples") or v.get("number_examples"):
            s += " — e.g. " + ", ".join((v.get("examples") or [])[:8] + (v.get("number_examples") or [])[:6])
        return s if not v["pass"] or v.get("hidden_only_words") or v.get("hidden_only_numbers") else None
    if k == "order":
        if v.get("score") is None:
            return None
        s = f"in order {v['score']:.0%} of {v['lines_found']} lines (best of PDF orders: {v['by']})"
        if v.get("out_of_order"):
            s += " — out of order: " + " / ".join(html.escape(x[:50]) for x in v["out_of_order"][:4])
        return s if not v["pass"] else (s + " (passes: up to 10% of lines may be out of order)" if v.get("out_of_order") else None)
    if k in ("charts", "diagrams"):
        parts = []
        for c in v.get("items") or []:
            a = c["a"]
            parts.append(f"{c['kind']} \u201c{html.escape(c['title'][:50])}\u201d: "
                         + ("whole" if a["pass"] and c["area_known"] else "present (area not checked)" if a["pass"] else html.escape(a.get("why") or "fail"))
                         + (f" ({a.get('cover', 0):.0%} covered)" if c["area_known"] and a.get("cover") is not None else "")
                         + (f", {c['drawn_as']}" if c.get("drawn_as") else "")
                         + (f", readable {c['c'].get('found')}/{c['c'].get('of')}" if c["c"].get("of") is not None else "")
                         + (f", shown again: {html.escape(', '.join(c['d']['dups'][:3]))}" if c["d"].get("dups") else "")
                         + ("" if c["pass"] else " \u2014 FAIL"))
        return "; ".join(parts) or None
    if k == "tables":
        s = (f"reference tables {v['ref']} (rows {v['ref_rows']}), web <table>s {v['web']} (rows {v['web_rows']}), "
             f"cells traced {v['cells_traced']}/{v['cells']}, page numbers in tables {v['page_numbers_in_tables']}")
        return s + (f" — {v['why']}" if v.get("why") else "")
    if k == "crawl":
        return None if v["pass"] else f"numbers in the JavaScript-off HTML: {v['numbers_in_static_html']}"
    if k == "visual":
        if v["pass"]:
            return None
        s = v["why"]
        ex = (v.get("overlaps") or v.get("overlaps_390") or [])[:2]
        if ex:
            s += " — e.g. " + "; ".join(f"“{html.escape(a)}” over “{html.escape(b)}”" for a, b, *_ in ex)
        return s
    if k == "title":
        return None if v["pass"] else f"title “{html.escape(v.get('ref', ''))}” not a heading; headings: {html.escape(' / '.join(v.get('headings') or []))}"
    return None if v["pass"] else html.escape(v.get("why") or "fail")


def known_html(d: Path) -> str:
    """Notes for every gallery of a run (known issues of the build), from <run>/known.txt."""
    f = d.parent / "known.txt"
    if not f.exists():
        return ""
    items = "".join(f"<li>{html.escape(l)}</li>" for l in f.read_text().splitlines() if l.strip())
    return f'<div class="card"><b>Known for this build</b><ul class="why">{items}</ul></div>' if items else ""


def build_html(d: Path) -> Path:
    run_json = json.loads((d / "run.json").read_text())
    c = json.loads((d / "checks.json").read_text())
    s, sc = c["summary"], c["site_checks"]
    head = [f'<tr><th>Check</th><th>Pass</th><th>Fail</th><th>n/a</th><th>What it means</th></tr>']
    for k in CHECKS:
        v = s[k]
        head.append(f'<tr><td>{k}</td><td class="n pass">{v["pass"]}</td><td class="n {"fail" if v["fail"] else ""}">{v["fail"]}</td>'
                    f'<td class="n na">{v["na"]}</td><td class="muted">{html.escape(HELP[k])}</td></tr>')
    site_rows = []
    for k, v in sc.items():
        if not isinstance(v, dict):
            continue
        info = {kk: vv for kk, vv in v.items() if kk not in ("pass", "bad")}
        bad = v.get("bad") or []
        site_rows.append(f'<tr><td>{k}</td><td class="{"pass" if v["pass"] else "fail"}">{"PASS" if v["pass"] else "FAIL"}</td>'
                         f'<td class="muted">{html.escape(json.dumps(info, ensure_ascii=False))[:300]}'
                         f'{("<br>" + html.escape("; ".join(map(str, bad[:3])))) if bad else ""}</td></tr>')
    case_rows = [f'<tr><td>{html.escape(x["id"])}</td><td>{html.escape(x["complaint"])}</td><td>{html.escape(str(x["pages"]))}</td>'
                 f'<td class="{"pass" if x["pass"] else "fail"}">{"PASS" if x["pass"] else "FAIL"}</td>'
                 f'<td class="muted">{html.escape("; ".join(x["fails"][:4]))}</td></tr>' for x in c["cases"]]
    cd, dd = s["charts_detail"], s["diagrams_detail"]
    rows = []
    for n_s, r in sorted(c["pages"].items(), key=lambda kv: int(kv[0])):
        n = int(n_s)
        nn = f"{n:02d}"
        ok = all(r[k]["pass"] or r[k].get("na") for k in CHECKS)
        web = r.get("shot")
        web_html = (f'<div class="webbox"><img loading="lazy" src="{web}" alt="Web region for PDF page {n}"></div>' if web and (d / web).exists()
                    else '<div class="miss">Not found on the web</div>')
        mob = r.get("shot_390")
        mob_html = (f'<div class="mob"><img loading="lazy" src="{mob}" alt="Web region for PDF page {n} at 390 px">'
                    f'<span class="muted">390 px (phone)</span></div>' if mob and (d / mob).exists() else "")
        whys = [(k, detail(k, r[k])) for k in CHECKS]
        whys = [f"<li><b>{k}</b>: {t}</li>" for k, t in whys if t]
        title = (r.get("title") or {}).get("ref") or ""
        sections = r["present"].get("sections") or [r["present"].get("html") or "—"]
        locations = " + ".join("/" + html.escape(path) for path in sections)
        rows.append(
            f'<section class="card row {"ok" if ok else "bad"}" id="p{n}"><h2>Page {n}'
            f'{(" — " + html.escape(title[:110])) if title else ""}'
            f'<span class="muted">web {"chapters" if len(sections) > 1 else "page"}: {locations}{" (cut at 7000 px)" if r.get("cut") else ""}</span></h2>'
            f'<div class="pair"><figure><figcaption>PDF page {n}</figcaption><img loading="lazy" src="pdf/page-{nn}.png" alt="PDF page {n}"></figure>'
            f'<figure><figcaption>Web, as the app shows it (1440 px)</figcaption>{web_html}</figure></div>{mob_html}'
            f'<div class="chips">{"".join(chip(k, r[k]) for k in CHECKS)}</div>'
            f'{("<ul class=why>" + "".join(whys) + "</ul>") if whys else ""}'
            + (f'<p class="muted">Reference diagrams: {html.escape(", ".join(r["diagrams_ref"]))}</p>' if r.get("diagrams_ref") else "")
            + "</section>")
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(Path(c['pdf']).stem)} gallery</title><style>{CSS}</style></head><body>
<header><h1>{html.escape(c['pdf'])}</h1><span class="muted">{html.escape(run_json['api'])} · status {html.escape(str(run_json.get('status')))} ·
build {run_json.get('build_s')} s · publish {html.escape(str(run_json.get('publish_status')))}{(': ' + html.escape(str(run_json.get('publish_detail')))) if run_json.get('publish_detail') else ''} · JS-off checks on the {c['site']} site</span>
<label><input type="checkbox" onchange="document.body.classList.toggle('only-fail',this.checked)"> failing pages only</label>
<a href="../index.html">all PDFs</a></header>
<div class="wrap">
{known_html(d)}
<div class="card"><table class="sum">{''.join(head)}</table>
<p class="muted">Charts placed as in the PDF: {cd['ref']} in the reference, whole {cd['whole']}, split {cd['split']},
inside a bigger picture {cd['inside_bigger_picture']}, missing {cd['missing']}, readable {cd['readable']}, no duplicate words {cd['no_duplicates']},
passing {cd['pass']} (shown as SVG {cd['as_svg']}, as picture {cd['as_picture']}). Diagrams: {dd['ref']}, whole {dd['whole']}, passing {dd['pass']}.
Areas from <code>{html.escape(c.get('areas') or 'none')}</code>; tables and titles from
<code>{html.escape(Path(c['reference']).name if c['reference'] else 'none')}</code> (a model's reading of the PDF, not ground truth).</p></div>
<div class="card"><b>Site checks (JavaScript off)</b><table class="sum">{''.join(site_rows)}</table></div>
{('<div class="card"><b>Test cases (earlier complaints)</b><table class="sum">' + ''.join(case_rows) + '</table></div>') if case_rows else ''}
{''.join(rows)}
</div></body></html>"""
    out = d / "gallery.html"
    out.write_text(page)
    return out


def build_index(root: Path) -> None:
    runs = sorted(p for p in root.iterdir() if (p / "checks.json").exists())
    lines = [f"# Harness summary: {root.name}", "",
             "Pass/fail counts per check (pages passing / pages checked; n/a pages left out).", "",
             "| PDF | " + " | ".join(CHECKS) + " | charts whole / ref | site: numbers | JSON-LD | Datasets | canonical | alt |",
             "|---" * (len(CHECKS) + 7) + "|"]
    cards, cases = [], []
    for d in runs:
        c = json.loads((d / "checks.json").read_text())
        s, sc = c["summary"], c["site_checks"]
        cells = [f"{s[k]['pass']}/{s[k]['pass'] + s[k]['fail']}" for k in CHECKS]
        cd = s["charts_detail"]
        na = sc["numbers_anywhere"]
        cd_txt = (f"{cd['whole']}/{cd['ref']} (split {cd['split']}, in bigger picture {cd['inside_bigger_picture']}, missing {cd['missing']})"
                  if cd["area_known"] else f"{cd['ref']} (no areas)")
        lines.append(f"| {Path(c['pdf']).stem} | " + " | ".join(cells) +
                     f" | {cd_txt} | {na['found']}/{na['of']} | "
                     f"{'PASS' if sc['jsonld']['pass'] else 'FAIL'} | {sc['datasets']['resolve']}/{sc['datasets']['count']} | "
                     f"{'PASS' if sc['canonical']['pass'] else 'FAIL'} | {sc['image_alt']['filled']}/{sc['image_alt']['of']} |")
        cards.append(f'<li><a href="{html.escape(d.name)}/gallery.html">{html.escape(d.name)}</a> — ' +
                     ", ".join(f"{k} {s[k]['pass']}/{s[k]['pass'] + s[k]['fail']}" for k in CHECKS) + "</li>")
        cases += [(Path(c["pdf"]).stem, x) for x in c["cases"]]
    if cases:
        lines += ["", "| Test case | PDF | Pages | Result | First failures |", "|---|---|---|---|---|"]
        for pdf, x in cases:
            lines.append(f"| {x['id']} | {pdf} | {x['pages']} | {'PASS' if x['pass'] else 'FAIL'} | {'; '.join(x['fails'][:2])[:200]} |")
    lines += ["", "Galleries: " + ", ".join(f"{d.name}/gallery.html" for d in runs)]
    (root / "summary.md").write_text("\n".join(lines) + "\n")
    (root / "index.html").write_text(f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Harness galleries</title>'
                                     f'<style>{CSS}</style></head><body><div class="wrap"><div class="card"><h1>Galleries: {html.escape(root.name)}</h1>'
                                     f'<ul>{"".join(cards)}</ul><p class="muted">Counts in summary.md.</p></div></div></body></html>')
    print(f"index: {root / 'index.html'}, {root / 'summary.md'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", nargs="?")
    ap.add_argument("--index")
    ap.add_argument("--mobile", default="")
    ap.add_argument("--site", default="preview")
    ap.add_argument("--refacts", action="store_true", help="read the PDF again (then the checks too)")
    ap.add_argument("--reshoot", action="store_true")
    ap.add_argument("--recheck", action="store_true")
    ap.add_argument("--ref")
    ap.add_argument("--areas", help="v2 report document with chart / diagram areas (default: the assembled one, if any)")
    a = ap.parse_args()
    if a.index:
        build_index(Path(a.index))
        return
    d = Path(a.run_dir).resolve()
    rj = json.loads((d / "run.json").read_text())
    if not rj.get("status_ok"):
        sys.exit(f"{d.name}: no build to look at ({rj.get('status')}: {rj.get('error')})")
    ensure_facts(d, rj, a.refacts)
    if a.refacts:
        a.recheck = True
    if a.reshoot or not (d / "dom.json").exists():
        mob = a.mobile or default_mobile(d, rj)
        run(["node", str(HERE / "shoot.mjs"), str(d), "--site", a.site] + (["--mobile", mob] if mob else []))
        a.recheck = True
    if not (d / "contrast.json").exists() or (d / "contrast.json").stat().st_mtime < (d / "dom.json").stat().st_mtime:
        run([SLOT, DOCKER, "run", "--rm", "--memory", "2g", "-u", f"{os.getuid()}:{os.getgid()}",
             "-v", f"{d}:/w", "-v", f"{HERE}:/qa:ro", IMAGE, "python", "/qa/contrast.py", "/w"])
        a.recheck = True
    if a.recheck or not (d / "cuts.json").exists() or (d / "cuts.json").stat().st_mtime < (d / "dom.json").stat().st_mtime:
        ensure_cuts(d, rj, a.areas)
        a.recheck = True
    if a.recheck or not (d / "checks.json").exists():
        run([sys.executable, "-I", str(HERE / "checks.py"), str(d)] + (["--ref", a.ref] if a.ref else []) + (["--areas", a.areas] if a.areas else []))
    print("gallery:", build_html(d))
    # the same pairs as separate PNG files (PDF page left, web region right), for reviewers
    run([SLOT, DOCKER, "run", "--rm", "--memory", "2g", "-u", f"{os.getuid()}:{os.getgid()}",
         "-v", f"{d}:/w", "-v", f"{HERE}:/qa:ro", IMAGE, "python", "/qa/pairs.py", "/w"])


def default_mobile(d: Path, rj: dict) -> str:
    """A phone-width sample: every 6th page plus the pages of the test cases for this PDF."""
    n = len(json.loads((d / "pdf" / "facts.json").read_text())["pages"])
    pages = set(range(1, n + 1, 6))
    for c in json.loads((HERE / "cases.json").read_text())["cases"]:
        if c["pdf"] == rj["pdf_name"] and c["pages"] != "all":
            pages |= {p for p in c["pages"] if p <= n}
    return ",".join(str(p) for p in sorted(pages))


if __name__ == "__main__":
    main()

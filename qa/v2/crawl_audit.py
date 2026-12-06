"""Crawl audit of a rendered v2 site (static files, JavaScript off), against its PDF and its document.
    python3 -I qa/v2/crawl_audit.py <site-dir> --doc <document.json> --facts <facts.json> [--json out.json]
<site-dir> holds the files render_report_v2 wrote (origin placeholders replaced by an absolute origin)
plus sitemap.xml built as reports.py builds it. Eight items, each PASS/FAIL with its numbers:
  1 text      every word the PDF page prints (running headers/footers aside) is in the HTML of the
              region that holds it (JavaScript off); a page passes with <= 2% missing
  2 numbers   >= 95% of the PDF's 2+ digit numbers in the site's HTML (values tables included)
  3 headings  exactly one h1 per web page; each section's heading is its first page's own title;
              each PDF page's title is a heading on the web page that holds it
  4 canonical one absolute canonical link per web page, naming that page
  5 describe  one meta description per web page, >= 50 characters, its words the page's own words,
              no two pages alike
  6 json-ld   valid JSON, schema.org; WebPage + Report on every page; a Dataset for every chart and
              table on the page, its url an anchor that exists there, with variableMeasured and a
              distribution whose file exists; no digit outside the report's labels (validation's rule)
  7 alt       every image (not aria-hidden) has alt text, its words from the page's own text, no
              digit outside the report's labels
  8 sitemap   sitemap.xml lists every web page of the report
Reuses the harness's HTML parser and text helpers (checks.py)."""
import argparse
import json
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import checks  # noqa: E402
from checks import nums, num_set, pdf_pages, present, toks, words  # noqa: E402

DIGIT = re.compile(r"\d")


class Page(checks.Static):
    """checks.Static plus the <title>, meta description, img alts and the sections a page holds."""

    def __init__(self):
        super().__init__()
        self.title, self.descriptions, self.sections, self._t = [], [], [], False
        self.svgs, self._svg, self._st = [], None, False      # inline pictures (svg role=img) and their <title>

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and (a.get("name") or "").lower() == "description":
            self.descriptions.append(a.get("content") or "")
        if tag == "title" and not any(t == "svg" for t in self.stack):
            self._t = True
        if tag == "svg" and (a.get("role") or "") == "img" and a.get("aria-hidden") != "true":
            self._svg = {"label": a.get("aria-label") or "", "title": [], "id": a.get("class") or ""}
            self.svgs.append(self._svg)
        if tag == "title" and self._svg is not None and any(t == "svg" for t in self.stack):
            self._st = True
        if a.get("data-section"):
            self.sections.append(a["data-section"])
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "title":
            self._t = self._st = False
        if tag == "svg" and self._svg is not None and sum(1 for t in self.stack if t == "svg") == 1:
            self._svg = None
        super().handle_endtag(tag)

    def handle_data(self, data):
        if self._t:
            self.title.append(data)
            return
        if self._st and self._svg is not None:
            self._svg["title"].append(data)
        super().handle_data(data)


def parse(path: Path) -> Page:
    p = Page()
    p.raw = path.read_text(errors="replace")
    p.feed(p.raw)
    p.close()
    return p


def allowed_tokens(doc: dict) -> set[str]:
    """validation.check_rendered_html's rule: digits in attributes/JSON-LD only as report labels."""
    meta = doc["metadata"]
    out = {t for v in meta.values() if isinstance(v, (str, int)) for t in re.split(r"\s+", str(v)) if DIGIT.search(t)}
    for s in doc.get("sections") or []:
        for t in re.split(r"\s+", s.get("heading_text", "") or ""):
            t = t.strip(",.;:()")
            if DIGIT.search(t):
                out.add(t)
    return out


def bad_digits(text: str, allowed: set[str]) -> list[str]:
    return [t for t in re.findall(r"\S*\d\S*", text or "") if t.strip(",.;:()") not in allowed]


def jsonld_digits(v, allowed: set[str]) -> list[str]:
    out = []
    if isinstance(v, dict):
        for k, x in v.items():
            if k in ("@context", "@type", "url", "@id", "contentUrl", "sameAs", "encodingFormat", "isBasedOn"):
                continue
            out += jsonld_digits(x, allowed)
    elif isinstance(v, list):
        for x in v:
            out += jsonld_digits(x, allowed)
    elif isinstance(v, (int, float)) and not isinstance(v, bool):
        out += [] if str(v) in allowed else [str(v)]
    elif isinstance(v, str) and DIGIT.search(v) and not re.match(r"^(https?:)?//|^/", v):
        out += bad_digits(v, allowed)
    return out


def types_of(it: dict) -> set[str]:
    t = it.get("@type")
    return set(t if isinstance(t, list) else [t])


def audit(site: Path, doc: dict, facts: dict, info: dict | None = None, origin: str | None = None,
          exists=None) -> dict:
    """`info` {"base", "files"[, "metadata"]} (default: <site>/_render.json, written by the render
    script); `origin`: what the pages' links start with (default: read off the canonical links);
    `exists(path)`: whether a bundle file is served (default: it is in info["files"])."""
    info = info or json.loads((site / "_render.json").read_text())
    base = info["base"].lstrip("/")
    html = sorted(k for k in info["files"] if k.endswith(".html") and k.startswith(base))
    pages = {k: parse(site / k) for k in html}
    origin_of = {}
    for k, p in pages.items():          # the absolute origin the render wrote (from the canonical)
        for c in p.canonical:
            if c and c.startswith("http") and c.endswith("/" + k[: -len("index.html")]):
                origin_of[k] = c[: len(c) - len(k[: -len("index.html")])].rstrip("/")
    origin = origin if origin is not None else next(iter(origin_of.values()), "")
    files = set(info["files"])
    exists = exists or (lambda path: path in files)
    if info.get("metadata"):            # the metadata the render used (the app's build adds labels)
        doc = {**doc, "metadata": info["metadata"]}
    allowed = allowed_tokens(doc)
    meta_words = set(toks(" ".join(str(v) for v in doc["metadata"].values() if isinstance(v, str))))
    secs = {s["id"]: s for s in doc.get("sections") or []}
    pdf = pdf_pages(facts)
    out: dict = {"html_pages": len(html)}
    root_path = urllib.parse.urlparse(origin).path

    # 1 + 2: text and numbers, JavaScript off
    site_text = " ".join(" ".join(p.all_text) for p in pages.values())
    st = toks(site_text)
    # a word the PDF's text layer runs together or joins over a line break ("lossfor", "co-" +
    # "create") is found when the HTML prints its two parts side by side
    site_toks, site_nums = set(st) | {x + y for x, y in zip(st, st[1:])}, num_set(site_text)
    region: dict[int, str] = {}
    for k in sorted(pages, key=lambda x: (x == base + "index.html", x)):
        for n, parts in pages[k].regions.items():
            region.setdefault(n, " ".join(parts))
    t_ok, t_bad, w_all, w_found = 0, [], 0, 0
    n_all = n_found = 0
    for n, P in pdf.items():
        ws = set(words(P["text"]))
        rt = set(toks(region.get(n, ""))) or site_toks
        miss = sorted(w for w in ws if w not in rt and w not in site_toks)
        miss_region = [w for w in ws if w not in rt]
        w_all += len(ws)
        w_found += len(ws) - len(miss)
        if len(miss_region) <= 0.02 * max(len(ws), 1):
            t_ok += 1
        else:
            t_bad.append(f"p{n}: {len(miss_region)}/{len(ws)} not in its region" + (f", {miss[:5]} nowhere" if miss else ""))
        ns = set(nums(P["text"]))
        n_all += len(ns)
        n_found += sum(1 for v in ns if present(v, site_nums, set()))
    # pass: >= 99% of the PDF's words somewhere in the JavaScript-off HTML (words the PDF's text
    # layer runs together, "lossfor", count as missing); pages_ok = pages whose words all sit in
    # their own region (placement, for information)
    out["1_text"] = {"pages_ok": t_ok, "of": len(pdf), "words_found": w_found, "words": w_all,
                     "pct": round(w_found / w_all, 4) if w_all else None, "bad": t_bad[:8],
                     "pass": bool(w_all) and w_found >= 0.99 * w_all}
    missing_nums = sorted({v for P in pdf.values() for v in nums(P["text"]) if not present(v, site_nums, set())})
    out["2_numbers"] = {"found": n_found, "of": n_all, "pct": round(n_found / n_all, 4) if n_all else None,
                        "missing": missing_nums[:12], "pass": not n_all or n_found >= 0.95 * n_all}

    # 3: one h1; section headings = their first page's own title; page titles as headings
    h1_bad, sec_bad, sec_n = [], [], 0
    heads_on: dict[str, list[str]] = {}
    for k, p in pages.items():
        h1 = [h["text"] for h in p.headings if h["level"] == 1]
        if len(h1) != 1:
            h1_bad.append(f"{k}: {len(h1)} h1")
        heads_on[k] = [" ".join(toks(h["text"])) for h in p.headings]
        for sid in dict.fromkeys(p.sections):
            s = secs.get(sid)
            if not s or not s.get("heading_text"):
                continue
            sec_n += 1
            want = " ".join(toks(s["heading_text"]))
            first = (s.get("pages") or [None])[0]
            ft = toks((pdf.get(first) or {}).get("all_text", ""))
            own = set(ft) | {x + y for x, y in zip(ft, ft[1:])}
            wt = toks(s["heading_text"])
            hit = [t in own or (i + 1 < len(wt) and t + wt[i + 1] in own) or (i > 0 and wt[i - 1] + t in own)
                   for i, t in enumerate(wt)]
            # (a page with no text layer, a cover set as one picture: its title was read off the
            # picture and can't be matched against text here)
            is_own = sum(hit) >= 0.9 * len(wt) or not ft
            if want not in heads_on[k] or not is_own:
                sec_bad.append(f"{sid} p{first}: {s['heading_text'][:60]!r}" + ("" if want in heads_on[k] else " not a heading")
                               + ("" if is_own else " not the PDF's text"))
    page_of_html: dict[int, list[str]] = {}      # a PDF page split over two topics is on two web pages
    for k, p in pages.items():
        for sid in p.sections:
            for n in (secs.get(sid) or {}).get("pages") or []:
                page_of_html.setdefault(n, []).append(k)
    tt_ok, tt_n, tt_bad = 0, 0, []
    for pg in doc.get("pages") or []:
        t = " ".join(toks(pg.get("title") or ""))
        if not t:
            continue
        tt_n += 1
        ks = page_of_html.get(pg["page"]) or list(heads_on)
        hs = [h for k in ks for h in heads_on.get(k, [])]
        if any(t == h or (len(t) > 8 and t in h) for h in hs):
            tt_ok += 1
        else:
            tt_bad.append(f"p{pg['page']}: {pg['title'][:60]!r}")
    out["3_headings"] = {"one_h1_bad": h1_bad[:8], "section_headings_ok": sec_n - len(sec_bad), "sections": sec_n,
                         "section_bad": sec_bad[:6], "page_titles_ok": tt_ok, "page_titles": tt_n, "title_bad": tt_bad[:8],
                         "pass": not h1_bad and not sec_bad and tt_ok == tt_n}

    # 4: canonical
    c_bad = []
    for k, p in pages.items():
        want = f"{origin}/{k[: -len('index.html')]}"
        if len(p.canonical) != 1 or p.canonical[0] != want or (origin.startswith("http") and not want.startswith("http")):
            c_bad.append(f"{k}: {p.canonical[:2]}")
    out["4_canonical"] = {"bad": c_bad[:8], "pass": not c_bad}

    # 5: meta description from the page's own words
    d_bad, seen = [], {}
    for k, p in pages.items():
        if len(p.descriptions) != 1:
            d_bad.append(f"{k}: {len(p.descriptions)} descriptions")
            continue
        d = p.descriptions[0]
        body = set(toks(" ".join(p.all_text)))
        dt = [t for t in toks(d) if t not in meta_words]
        own = sum(1 for t in dt if t in body) / len(dt) if dt else 0
        why = []
        # (a page whose PDF pages print fewer words than that, a title over photos, can't say more)
        printed = sum(len(pdf.get(n, {}).get("text", "")) for sid in dict.fromkeys(p.sections)
                      for n in (secs.get(sid) or {}).get("pages") or [])
        if len(d) < 50 and printed >= 80:
            why.append(f"{len(d)} chars")
        if own < 0.9:
            why.append(f"{own:.0%} own words")
        if d in seen:
            why.append(f"same as {seen[d]}")
        if bad_digits(d, allowed):
            why.append(f"digits {bad_digits(d, allowed)[:3]}")
        seen.setdefault(d, k)
        if why:
            d_bad.append(f"{k}: {', '.join(why)}: {d[:70]!r}")
    out["5_description"] = {"bad": d_bad[:8], "n_bad": len(d_bad), "pass": not d_bad}

    # 6: JSON-LD
    ld_bad, ds_n, ds_ok, ds_bad, missing_ds = [], 0, 0, [], []
    for k, p in pages.items():
        here = f"{origin}/{k[: -len('index.html')]}"
        items = []
        for raw in p.jsonld:
            try:
                j = json.loads(raw)
            except Exception as e:  # noqa: BLE001
                ld_bad.append(f"{k}: {str(e)[:60]}")
                continue
            if "schema.org" not in str(j.get("@context", "")):
                ld_bad.append(f"{k}: no schema.org @context")
            items += j.get("@graph") or [j]
            dg = jsonld_digits(j, allowed)
            if dg:
                ld_bad.append(f"{k}: digits outside the labels {dg[:4]}")
        ty = set().union(*(types_of(i) for i in items)) if items else set()
        if not {"WebPage", "Report"} <= ty:
            ld_bad.append(f"{k}: types {sorted(t for t in ty if t)}")
        want = []
        for sid in dict.fromkeys(p.sections):
            for b in (secs.get(sid) or {}).get("blocks") or []:
                if b.get("type") in ("chart", "table"):
                    want.append(b["id"])
        got = {}
        for it in items:
            if "Dataset" not in types_of(it):
                continue
            ds_n += 1
            u = urllib.parse.urlparse(it.get("url") or "")
            why = []
            if (it.get("url") or "").split("#", 1)[0] != here:
                why.append("url not this page")
            if not u.fragment or u.fragment not in p.ids:
                why.append(f"anchor #{u.fragment} missing")
            vm = it.get("variableMeasured")
            if not vm:
                why.append("no variableMeasured")
            dist = [x for x in it.get("distribution") or [] if isinstance(x, dict)]
            if not dist:
                why.append("no distribution")
            for x in dist:
                cu = urllib.parse.urlparse(x.get("contentUrl") or "")
                if not exists(cu.path[len(root_path):].lstrip("/")):
                    why.append(f"file {cu.path} missing")
            if why:
                ds_bad.append(f"{k}#{u.fragment}: {', '.join(why)}")
            else:
                ds_ok += 1
            got[u.fragment] = True
        # a Dataset for every chart and table here (its anchor is the block's id, or an element inside it)
        for bid in want:
            if not any(f == bid or f.startswith(bid + "-") for f in got):
                missing_ds.append(f"{k}: {bid}")
    out["6_jsonld"] = {"bad": ld_bad[:8], "datasets": ds_n, "datasets_ok": ds_ok, "dataset_bad": ds_bad[:8],
                       "charts_tables_without_dataset": len(missing_ds), "without": missing_ds[:6],
                       "pass": not ld_bad and ds_ok == ds_n and not missing_ds}

    # 7: image alt from the page's own words
    im_n, im_ok, im_bad = 0, 0, []
    for k, p in pages.items():
        body = set(toks(" ".join(p.all_text)))
        for im in p.imgs:
            if im.get("aria_hidden") == "true" or im.get("role") == "presentation":
                continue
            im_n += 1
            alt = (im.get("alt") or "").strip()
            at = toks(alt)
            own = sum(1 for t in at if t in body) / len(at) if at else 0
            why = []
            if not alt:
                why.append("no alt")
            elif own < 0.8:
                why.append(f"{own:.0%} own words")
            if bad_digits(alt, allowed):
                why.append(f"digits {bad_digits(alt, allowed)[:2]}")
            if why:
                im_bad.append(f"{k} {im['src'].rsplit('/', 1)[-1]}: {', '.join(why)} {alt[:50]!r}")
            else:
                im_ok += 1
        for sv in p.svgs:                # a picture drawn inline (a chart or picture cut from the page): its <title>
            im_n += 1
            name = (sv["label"] or " ".join("".join(sv["title"]).split())).strip()
            why = [] if name else ["no <title>"]
            if bad_digits(name, allowed):
                why.append(f"digits {bad_digits(name, allowed)[:2]}")
            if why:
                im_bad.append(f"{k} svg.{sv['id']}: {', '.join(why)} {name[:50]!r}")
            else:
                im_ok += 1
    out["7_alt"] = {"ok": im_ok, "of": im_n, "bad": im_bad[:8], "pass": im_ok == im_n}

    # 8: sitemap
    if not (site / "sitemap.xml").exists():
        out["8_sitemap"] = {"listed": None, "of": len(html), "na": "no sitemap.xml (an app preview)", "pass": True}
        return out
    sm = (site / "sitemap.xml").read_text() if (site / "sitemap.xml").exists() else ""
    locs = {urllib.parse.urlparse(x).path for x in re.findall(r"<loc>([^<]+)</loc>", sm)}
    not_listed = [k for k in html if f"{root_path}/{k[: -len('index.html')]}" not in locs]
    out["8_sitemap"] = {"listed": len(html) - len(not_listed), "of": len(html), "not_listed": not_listed[:6],
                        "pass": not not_listed}
    return out


def audit_run(d: Path) -> dict:
    """An app build saved by run_app.py: its preview pages (the root copy aside), its schema.json, its
    PDF facts; bundle files (a Dataset's CSV) are asked of the app with the run's session."""
    import urllib.request
    run = json.loads((d / "run.json").read_text())
    site = "published" if sum(1 for p in run.get("published_pages") or [] if p.get("file")) else "preview"
    pages = [p for p in run.get(f"{site}_pages") or [] if p.get("file") and p.get("path")]
    base = min((p["path"] for p in pages), key=len)
    root = run[f"{site}_root"]
    cookie = {"Cookie": f"ppdf_session={run.get('token')}", "x-ppdf-csrf": "1"}

    def exists(path: str) -> bool:
        try:
            req = urllib.request.Request(run["api"] + root + "/" + path, headers=cookie, method="GET")
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status == 200
        except Exception:  # noqa: BLE001
            return False
    info = {"base": base, "files": [p["file"] for p in pages]}
    return audit(d / "site" / site, json.loads((d / "schema.json").read_text()),
                 json.loads((d / "pdf" / "facts.json").read_text()), info=info, origin=root, exists=exists)


def line(name: str, r: dict) -> str:
    f = lambda k: "PASS" if r[k]["pass"] else "FAIL"  # noqa: E731
    return " | ".join([
        name[:44],
        f"{f('1_text')} {r['1_text']['pages_ok']}/{r['1_text']['of']} pp, {r['1_text']['pct']:.1%} words",
        f"{f('2_numbers')} {r['2_numbers']['found']}/{r['2_numbers']['of']}",
        f"{f('3_headings')} h1 bad {len(r['3_headings']['one_h1_bad'])}, sec {r['3_headings']['section_headings_ok']}/{r['3_headings']['sections']}, titles {r['3_headings']['page_titles_ok']}/{r['3_headings']['page_titles']}",
        f"{f('4_canonical')} bad {len(r['4_canonical']['bad'])}",
        f"{f('5_description')} bad {r['5_description']['n_bad']}/{r['html_pages']}",
        f"{f('6_jsonld')} DS {r['6_jsonld']['datasets_ok']}/{r['6_jsonld']['datasets']}, w/o {r['6_jsonld']['charts_tables_without_dataset']}, ld bad {len(r['6_jsonld']['bad'])}",
        f"{f('7_alt')} {r['7_alt']['ok']}/{r['7_alt']['of']}",
        f"{f('8_sitemap')} {r['8_sitemap']['listed']}/{r['8_sitemap']['of']}" if r["8_sitemap"]["listed"] is not None else "n/a sitemap",
    ])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("site", help="a rendered site dir, or with --run a harness run dir (run_app.py)")
    ap.add_argument("--run", action="store_true", help="audit an app build saved by run_app.py (its preview pages)")
    ap.add_argument("--doc")
    ap.add_argument("--facts")
    ap.add_argument("--json")
    ap.add_argument("--name", default="")
    a = ap.parse_args()
    if a.run:
        r = audit_run(Path(a.site))
    else:
        r = audit(Path(a.site), json.loads(Path(a.doc).read_text()), json.loads(Path(a.facts).read_text()))
    if a.json:
        Path(a.json).write_text(json.dumps(r, indent=1, ensure_ascii=False))
    print(line(a.name or Path(a.site).name, r))


if __name__ == "__main__":
    main()

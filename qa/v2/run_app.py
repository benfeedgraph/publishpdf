"""Upload PDFs through the app API exactly as the dashboard does, wait for the build, and save
every site page the app shows (Step 3 Review preview, and the published site when publishing works).

    python3 -I qa/v2/run_app.py --api http://127.0.0.1:18621 --out <dir> [--publish] <pdf> [<pdf> ...]

Per PDF it writes <out>/<pdf-stem>/:
  run.json      api, tenant/report/version ids, test workspace e-mail, session cookie, timings, status
  inspect.json  what the upload step detected (the Confirm modal's values)
  version.json  the version as the dashboard reads it after the build
  page-map.json where each PDF page sits on the web page (as the build recorded it)
  site/preview/<path>/index.html   every preview page, as served to the dashboard's iframe
  site/preview/_extra/*            report.md, figures.json, sitemap.xml, llms.txt, robots.txt when served
  site/published/<path>/index.html the published site (/sites/<slug>/...), only when publishing succeeded

Every PDF gets its own fresh test workspace (dev sign-in code), never the user's account.
One upload and one build at a time. A PDF whose run.json already says "built" is skipped
(use --again to rebuild it).
"""
import argparse
import importlib.util
import json
import os
import re
import sys
import time
import urllib.parse
import subprocess
import uuid
from pathlib import Path

QA_CLIENT = Path("/Users/diyavirmani/Desktop/pp/live-qa/scripts/qa_client.py")
SKIP_DIRS = ("archive/", "latest/")


def load_client(api: str):
    os.environ["QA_LOCAL"] = api            # qa_client reads it at import time
    spec = importlib.util.spec_from_file_location("qa_client", QA_CLIENT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def multipart(c, path: str, field: str, filename: str, data: bytes, mime="application/pdf"):
    """POST one file the way the browser's FormData does (the dashboard's local 'form' upload mode)."""
    import urllib.request
    import urllib.error
    b = "----v2harness" + uuid.uuid4().hex
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{b}--\r\n".encode()
    h = dict(c.h, **{"Content-Type": f"multipart/form-data; boundary={b}"})
    req = urllib.request.Request(c.base + path, data=body, method="POST", headers=h)
    try:
        with c.op.open(req, timeout=900) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"POST {path} -> {e.code} {e.read()[:300]!r}")


def session_token(c) -> str | None:
    tok = next((ck.value for ck in c.jar if ck.name == "ppdf_session"), None)
    if tok:
        return tok
    m = re.search(r"ppdf_session=([^;]+)", c.h.get("Cookie", ""))
    return m.group(1) if m else None


def create_body(ins: dict) -> dict:
    """The Confirm modal's values: what the PDF gave, and for a blank box the value a person types."""
    d = ins.get("detected") or {}
    bo = ins.get("build_options") or {"options": [], "default": None}
    opts = bo.get("options") or []
    mode = next((o["mode"] for o in opts if o["mode"] == bo.get("default") and o.get("available")), None) \
        or next((o["mode"] for o in opts if o.get("available")), None) or "full"
    rtype = d.get("report_type") or "investor_presentation"
    return {
        "source_file_id": ins["source_file_id"],
        "company_name": d.get("company_name") or "QA Company",
        "report_type": rtype,
        "fiscal_year": d.get("fiscal_year_label") or (str(d["fiscal_year"]) if d.get("fiscal_year") else "2026"),
        "period": "fy" if rtype == "annual_report" else (d.get("period") or "q2"),
        "currency": d.get("currency") or "INR",
        "reporting_unit": d.get("reporting_unit") or "₹ crore",
        "build_mode": mode,
        "credits_shown": next((o.get("max_credits", 0) for o in opts if o["mode"] == mode), 0),
        "landing": False,
    }


def links_under(html: str, prefix: str, hosts: set[str]) -> list[str]:
    """Site pages linked from a page (paths relative to the site root, ending in '/'). A link is the
    site's own when it starts with `prefix` (the preview), or is absolute on one of `hosts` (the
    published site links to its own origin, which locally isn't served: it is read via /sites/<slug>/)."""
    out = []
    for h in re.findall(r'href="([^"#?]+)', html):
        if h.startswith("http"):
            u = urllib.parse.urlparse(h)
            if u.netloc not in hosts:
                continue
            rel = u.path.lstrip("/")
        elif h.startswith(prefix):
            rel = h[len(prefix):].lstrip("/")
        else:
            continue
        if (rel == "" or rel.endswith("/")) and not rel.startswith(SKIP_DIRS):
            out.append(rel)
    return out


def crawl(c, root: str, out_dir: Path, hosts: set[str] = frozenset(), limit=80) -> list[dict]:
    """Fetch every HTML page of a site from its root path, following its own links."""
    todo, seen, pages = [""], set(), []
    while todo and len(seen) < limit:
        rel = todo.pop(0)
        if rel in seen:
            continue
        seen.add(rel)
        st, body, hd = c.raw("GET", root + ("/" + rel if rel else ""))
        if st != 200 or "html" not in hd.get("content-type", hd.get("Content-Type", "")):
            pages.append({"path": rel, "status": st})
            continue
        html = body.decode("utf-8", "replace")
        f = out_dir / (rel or "") / "index.html"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(html)
        pages.append({"path": rel, "status": st, "file": str(f.relative_to(out_dir)), "bytes": len(body)})
        for l in links_under(html, root + "/", hosts):
            if l not in seen:
                todo.append(l)
    return pages


def fetch_extras(c, root: str, pages: list[dict], out_dir: Path) -> list[str]:
    """The crawler-facing files next to the pages: report.md, figures.json, sitemap, llms.txt, robots.txt."""
    got = []
    bases = sorted({p["path"] for p in pages if p.get("file")} - {""}, key=len)[:1] + [""]
    for b in bases:
        for name in ("report.md", "figures.json", "sitemap.xml", "llms.txt", "robots.txt"):
            st, body, _ = c.raw("GET", f"{root}/{b}{name}")
            if st == 200 and body:
                f = out_dir / "_extra" / (b.replace("/", "_") + name)
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(body)
                got.append(str(f.relative_to(out_dir)))
    return got


def site_hosts(c, row) -> set[str]:
    """The published site's own origin host(s), read from its home page's links."""
    st, body, _ = c.raw("GET", f"/sites/{row['slug']}/")
    hosts = set()
    for h in re.findall(r'href="(https?://[^"/]+)/', body.decode("utf-8", "replace") if st == 200 else ""):
        host = urllib.parse.urlparse(h).netloc
        if row["slug"] in host:
            hosts.add(host)
    return hosts


def fetch_site(c, row: dict, d: Path) -> None:
    """Save the Step 3 Review preview (what the dashboard frames) and, once published, the published site."""
    V = f"/api/tenants/{row['tid']}/reports/{row['rid']}/versions/{row['vid']}"
    (d / "page-map.json").write_text(json.dumps(c.call("GET", f"{V}/page-map"), indent=1))
    root = f"{V}/preview"
    pv = crawl(c, root, d / "site" / "preview")
    row.update(preview_root=root, preview_pages=pv, preview_extras=fetch_extras(c, root, pv, d / "site" / "preview"))
    if row.get("publish_status") and row["publish_status"] < 400 and row.get("slug"):
        pub_root = f"/sites/{row['slug']}"
        hosts = site_hosts(c, row)
        pp = crawl(c, pub_root, d / "site" / "published", hosts)
        row.update(published_root=pub_root, published_hosts=sorted(hosts), published_pages=pp,
                   published_extras=fetch_extras(c, pub_root, pp, d / "site" / "published"))


def refetch(qa, out: Path, pdf: Path) -> None:
    """Fetch the site pages of an earlier build again (same test workspace, no new build)."""
    d = out / pdf.stem
    row = json.loads((d / "run.json").read_text())
    c = qa.Client("local", row["email"])
    fetch_site(c, row, d)
    (d / "run.json").write_text(json.dumps(row, indent=1))
    print(f"{pdf.name}: {sum(1 for p in row['preview_pages'] if p.get('file'))} preview, "
          f"{sum(1 for p in row.get('published_pages', []) if p.get('file'))} published page(s)")


TIMEOUT = 1800
PG_CONTAINER = None
DOCKER = "/Applications/Docker.app/Contents/Resources/bin/docker"


def save_build_records(c, row: dict, d: Path, V: str) -> None:
    """The build's own records: the report document (schema.json), its validation issues, and the
    pipeline's audit rows (v2 verify checks, stage times, model use) when the stack's database is known."""
    for name, path in (("schema.json", "/schema"), ("issues.json", "/issues")):
        st, b, _ = c.raw("GET", V + path)
        if st == 200:
            (d / name).write_bytes(b)
    try:
        iss = json.loads((d / "issues.json").read_text())
        by = {}
        for i in iss.get("issues") or []:
            k = f"{i.get('check')}/{i.get('severity')}"
            by[k] = by.get(k, 0) + 1
        row["issues_by"] = by
    except Exception:
        pass
    if PG_CONTAINER:
        q = ("select after from audit_log where action in ('pipeline.extracted','pipeline.v2_stopped','pipeline.validated') "
             f"and target_id = '{row['vid']}' order by at")
        out = subprocess.run([DOCKER, "exec", PG_CONTAINER, "psql", "-U", "postgres", "-d", "publishpdf", "-tAc", q],
                             capture_output=True, text=True).stdout
        (d / "audit.jsonl").write_text(out)
        for line in out.splitlines():
            try:
                a = json.loads(line)
            except Exception:
                continue
            if isinstance(a.get("v2"), dict):
                row["v2_checks"] = a["v2"].get("checks")
                row["v2_timing"] = a["v2"].get("timing")
                row["v2_usage"] = {k: (a["v2"].get("usage") or {}).get(k) for k in ("calls", "errors", "seconds", "tokens_in", "tokens_out")}
                row["v2_failed_pages"] = a["v2"].get("failed_pages")
            if "passed" in a and "blocking" in a:
                row["validation"] = {k: a.get(k) for k in ("passed", "blocking", "warnings", "figures_checked")}


def run_one(qa, api: str, pdf: Path, out: Path, publish: bool, again: bool) -> dict:
    d = out / pdf.stem
    d.mkdir(parents=True, exist_ok=True)
    prev = json.loads((d / "run.json").read_text()) if (d / "run.json").exists() else {}
    if prev.get("status_ok") and not again:
        print(f"skip {pdf.name} (built: {prev.get('status')})")
        return prev
    stamp = time.strftime("%Y%m%d%H%M%S")
    email = f"v2h-{stamp}-{uuid.uuid4().hex[:6]}@example.com"
    c = qa.Client("local", email)                     # fresh test workspace
    tenant = c.me["tenants"][0]
    tid = tenant["id"]
    R = f"/api/tenants/{tid}/reports"
    row = {"api": api, "pdf": str(pdf.resolve()), "pdf_name": pdf.name, "email": email, "tid": tid,
           "slug": tenant.get("slug"), "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    # 1. upload-url (the dashboard asks where to put the file; locally the answer is "form")
    dest = c.call("POST", f"{R}/upload-url", {"filename": pdf.name, "size_bytes": pdf.stat().st_size})
    row["upload_mode"] = dest.get("mode")
    if dest.get("mode") != "form":
        raise RuntimeError(f"upload mode {dest.get('mode')!r}: this harness only does the local form upload")
    # 2. inspect (the Confirm modal's detected values)
    t0 = time.time()
    ins = multipart(c, f"{R}/inspect", "file", pdf.name, pdf.read_bytes())
    row["inspect_s"] = round(time.time() - t0, 1)
    (d / "inspect.json").write_text(json.dumps(ins, indent=1))
    # 3. create (Start build)
    body = create_body(ins)
    row["create_body"] = {k: v for k, v in body.items() if k != "source_file_id"}
    t0 = time.time()
    cr = c.call("POST", f"{R}/create", body)
    rid, vid = cr["report_id"], cr["version"]["id"]
    row.update(rid=rid, vid=vid, token=session_token(c))
    (d / "run.json").write_text(json.dumps(row, indent=1))
    print(f"building {pdf.name} ({body['build_mode']}) report {rid}", flush=True)
    V = f"{R}/{rid}/versions/{vid}"
    # 4. wait for the build, as the dashboard's polling does; record each stage it reports
    misses, stages, last, stuck = 0, [], None, False
    while True:
        try:
            v = c.call("GET", V)
            misses = 0
        except Exception:
            misses += 1
            if misses > 20:
                raise
            time.sleep(10)
            continue
        st_ = (v.get("status"), v.get("stage"))
        if st_ != last:
            stages.append([round(time.time() - t0, 1), v.get("status"), v.get("stage")])
            last = st_
        # page images are drawn in the background for the dashboard: not part of the build
        busy = v.get("status") == "processing" or any(j.get("status") in ("queued", "running") and j.get("kind") != "pipeline.page_images"
                                                     for j in v.get("jobs") or [])
        if not busy:
            break
        if time.time() - t0 > TIMEOUT:
            stuck = True
            break
        time.sleep(2)
    row.update(status=v.get("status"), error=v.get("error"), open_blocking=v.get("open_blocking"), stages=stages,
               build_s=round(time.time() - t0, 1), stuck=stuck,
               status_ok=not stuck and v.get("status") not in ("failed", "processing"),
               jobs=[{k: j.get(k) for k in ("kind", "status", "started_at", "finished_at", "error")} for j in v.get("jobs") or []])
    (d / "version.json").write_text(json.dumps(v, indent=1))
    print(f"{pdf.name}: {'STUCK after ' if stuck else ''}{v.get('status')} in {row['build_s']}s", flush=True)
    if stuck or v.get("status") == "failed":
        if PG_CONTAINER:
            app = PG_CONTAINER.replace("-pg-", "-app-")
            tail = subprocess.run([DOCKER, "logs", "--tail", "60", app], capture_output=True, text=True)
            (d / "app-log-tail.txt").write_text(tail.stdout[-8000:] + tail.stderr[-8000:])
    else:
        save_build_records(c, row, d, V)
    if row["status_ok"]:
        if publish:     # only when the app allows it as a user would: no open blocking issue, disclaimer set
            st, b, _ = c.raw("POST", f"{V}/publish", {"confirm_reviewed": True})
            row["publish_status"] = st
            row["publish_detail"] = (json.loads(b).get("detail") if st >= 400 and b[:1] == b"{" else None)
        fetch_site(c, row, d)
    row["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    (d / "run.json").write_text(json.dumps(row, indent=1))
    n_html = sum(1 for p in row.get("preview_pages", []) if p.get("file"))
    print(f"  saved {n_html} preview page(s)" + (f"; publish -> {row.get('publish_status')} {row.get('publish_detail') or ''}"
                                                  if publish else ""), flush=True)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True, help="the app API base, e.g. http://127.0.0.1:18621")
    ap.add_argument("--out", required=True)
    ap.add_argument("--publish", action="store_true", help="also try to publish and save the published site")
    ap.add_argument("--again", action="store_true", help="rebuild PDFs that already have a build")
    ap.add_argument("--refetch", action="store_true", help="only fetch the site pages of the earlier builds again")
    ap.add_argument("--timeout", type=int, default=1800, help="seconds before a build counts as stuck")
    ap.add_argument("--pg-container", help="the stack's Postgres container, to read the pipeline's audit rows (v2 checks)")
    ap.add_argument("pdfs", nargs="+")
    a = ap.parse_args()
    global TIMEOUT, PG_CONTAINER
    TIMEOUT, PG_CONTAINER = a.timeout, a.pg_container
    qa = load_client(a.api.rstrip("/"))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for p in a.pdfs:                                  # one upload/build at a time
        try:
            if a.refetch:
                refetch(qa, out, Path(p))
                continue
            run_one(qa, a.api.rstrip("/"), Path(p), out, a.publish, a.again)
        except Exception as e:                        # keep going with the next PDF
            print(f"FAIL {Path(p).name}: {e}", flush=True)
            (out / Path(p).stem).mkdir(parents=True, exist_ok=True)
            (out / Path(p).stem / "error.txt").write_text(str(e))


if __name__ == "__main__":
    sys.exit(main())

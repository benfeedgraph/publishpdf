"""Run a set of PDFs through an app stack and the harness, two builds at a time.

    python3 -I qa/v2/run_set.py --api http://127.0.0.1:<port> --out <dir> [--pg-container <pg>]
        [--lanes 2] [--baseline <dir>] [--again] <pdf>...

Per PDF (in the order given): run_app.py (upload, build, publish, save pages and the build's
records, through slot.sh), then gallery.py (PDF facts, screenshots, cut placing, checks,
gallery.html; one at a time, so one browser). One line per PDF goes to <out>/progress.log and
<out>/results.jsonl. At the end: <out>/index.html, <out>/summary.md and, with --baseline,
<out>/compare.md (before / after per check).
"""
import argparse
import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SLOT = "/Users/diyavirmani/Desktop/pp/itc-qa/scripts/slot.sh"
CHECKS = ["present", "title", "order", "misplaced", "missing", "doubled", "charts", "diagrams", "tables", "crawl", "visual"]
browser = threading.Lock()
log_lock = threading.Lock()


def say(out: Path, line: str, rec: dict | None = None) -> None:
    with log_lock:
        with open(out / "progress.log", "a") as f:
            f.write(time.strftime("%H:%M:%S ") + line + "\n")
        if rec is not None:
            with open(out / "results.jsonl", "a") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(line, flush=True)


def one(a, pdf: Path, out: Path) -> None:
    d = out / pdf.stem
    d.mkdir(parents=True, exist_ok=True)
    say(out, f"START {pdf.name}")
    cmd = [SLOT, sys.executable, "-I", str(HERE / "run_app.py"), "--api", a.api, "--out", str(out), "--publish",
           "--timeout", str(a.timeout)] + (["--pg-container", a.pg_container] if a.pg_container else []) + (["--again"] if a.again else []) + [str(pdf)]
    with open(d / "run_app.log", "w") as f:
        subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT)
    rj = json.loads((d / "run.json").read_text()) if (d / "run.json").exists() else {}
    err = (d / "error.txt").read_text()[:300] if (d / "error.txt").exists() else ""
    rec = {"pdf": pdf.name, "status": rj.get("status"), "build_s": rj.get("build_s"), "stuck": rj.get("stuck"),
           "publish": rj.get("publish_status"), "v2_checks": rj.get("v2_checks"), "v2_timing": rj.get("v2_timing"),
           "validation": rj.get("validation"), "error": rj.get("error") or err or None}
    if not rj.get("status_ok"):
        tail = d / "app-log-tail.txt"
        say(out, f"PROBLEM {pdf.name}: {'STUCK' if rj.get('stuck') else rj.get('status') or 'no build'} "
                 f"{rec['error'] or ''} | app log: {tail if tail.exists() else d / 'run_app.log'}", rec)
        return
    with browser:
        with open(d / "gallery.log", "w") as f:
            r = subprocess.run([sys.executable, "-I", str(HERE / "gallery.py"), str(d), "--reshoot"], stdout=f, stderr=subprocess.STDOUT)
    if r.returncode or not (d / "checks.json").exists():
        say(out, f"PROBLEM {pdf.name}: built ({rj.get('status')}) but the harness failed: see {d / 'gallery.log'}", rec)
        return
    c = json.loads((d / "checks.json").read_text())
    s = c["summary"]
    rec["harness"] = {k: [s[k]["pass"], s[k]["pass"] + s[k]["fail"]] for k in CHECKS}
    rec["charts_detail"] = s.get("charts_detail")
    rec["cases"] = [[x["id"], x["pass"]] for x in c.get("cases") or []]
    hc = ", ".join(f"{k} {v[0]}/{v[1]}" for k, v in rec["harness"].items() if v[1])
    v2c = ", ".join(f"{k} {v}" for k, v in (rec["v2_checks"] or {}).items())
    st = [x for x in (rj.get("stages") or []) if x[2]]
    say(out, f"DONE {pdf.name}: {rj.get('status')} in {rj.get('build_s')}s (publish {rj.get('publish_status')}) | "
             f"v2 verify fails: {v2c or 'n/a'} | harness: {hc} | gallery: {d / 'gallery.html'}"
             + (f" | stages: {len(st)}" if st else ""), rec)


def compare(out: Path, base: Path) -> None:
    rows = ["# Before (today's code, baseline) / after (this run), pages passing / pages checked", "",
            "| PDF | " + " | ".join(CHECKS) + " | charts whole |", "|---" * (len(CHECKS) + 2) + "|"]
    for d in sorted(p for p in out.iterdir() if (p / "checks.json").exists()):
        b = base / d.name / "checks.json"
        if not b.exists():
            continue
        A, B = json.loads(b.read_text())["summary"], json.loads((d / "checks.json").read_text())["summary"]

        def cell(S, k):
            v = S.get(k)
            return f"{v['pass']}/{v['pass'] + v['fail']}" if v else "-"
        cw = lambda S: f"{S['charts_detail']['whole']}/{S['charts_detail']['ref']}" if "ref" in S.get("charts_detail", {}) else "-"
        rows.append(f"| {d.name} | " + " | ".join(f"{cell(A, k)} → {cell(B, k)}" for k in CHECKS) + f" | {cw(A)} → {cw(B)} |")
    (out / "compare.md").write_text("\n".join(rows) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--pg-container")
    ap.add_argument("--lanes", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--baseline")
    ap.add_argument("--again", action="store_true")
    ap.add_argument("--list", help="a file with one PDF path per line")
    ap.add_argument("pdfs", nargs="*")
    a = ap.parse_args()
    if a.list:
        a.pdfs += [l.strip() for l in Path(a.list).read_text().splitlines() if l.strip()]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    q = queue.Queue()
    for p in a.pdfs:
        q.put(Path(p))

    def lane():
        while True:
            try:
                p = q.get_nowait()
            except queue.Empty:
                return
            try:
                one(a, p, out)
            except Exception as e:  # noqa: BLE001
                say(out, f"PROBLEM {p.name}: harness error {e}")
    ts = [threading.Thread(target=lane) for _ in range(max(1, min(a.lanes, 2)))]
    for t in ts:
        t.start()
        time.sleep(5)
    for t in ts:
        t.join()
    subprocess.run([sys.executable, "-I", str(HERE / "gallery.py"), "--index", str(out)])
    if a.baseline:
        compare(out, Path(a.baseline))
    say(out, f"ALL DONE: {out / 'index.html'}")


if __name__ == "__main__":
    main()

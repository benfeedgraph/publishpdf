"""Regressions of one build against earlier ones: every page/check pair that passed before and
fails now, with the reason, grouped by the part of v2 that owns it.

    python3 -I qa/v2/regress.py <run-dir>/<pdf> --prev <prev-run>/<pdf> [--baseline <baseline>/<pdf>] [--log <regressions.md>]

Prints one block per owner and appends the same to --log.
Owners: read (labels: title, order, hidden text), assemble (placement, sections, table joins,
crop areas), render (looks, cuts, overlaps, readable chart numbers, crawl), integration (build,
app, speed).
"""
import argparse
import json
import time
from pathlib import Path

CHECKS = ["present", "title", "order", "misplaced", "missing", "doubled", "charts", "diagrams", "tables", "crawl", "visual"]
OWNER = {"title": "read", "order": "read", "present": "assemble", "misplaced": "assemble", "missing": "assemble",
         "doubled": "assemble", "tables": "assemble", "crawl": "render", "visual": "render"}


def figure_owner(item: dict) -> str:
    """A chart/diagram that lost its area (split, partial, missing, inside a bigger picture) is a
    cut / crop question (cuts); one whose numbers or words stopped being readable, or show twice,
    is the page's drawing (render)."""
    return "cuts" if not item["a"]["pass"] else "render"


def load(d: Path | None):
    if d is None or not (d / "checks.json").exists():
        return None
    return json.loads((d / "checks.json").read_text())


def regressions(now: dict, before: dict, label: str) -> list[tuple[str, str]]:
    out = []
    for n, r in now["pages"].items():
        b = before["pages"].get(n)
        if not b:
            continue
        for k in CHECKS:
            if k not in r or k not in b:
                continue
            was = b[k].get("pass") and not b[k].get("na")
            if not (was and not r[k].get("pass") and not r[k].get("na")):
                continue
            if k in ("charts", "diagrams"):
                bad = [it for it in r[k].get("items") or [] if not it["pass"]]
                for it in bad or [{"a": {"pass": False}, "why": r[k].get("why", "")}]:
                    out.append((figure_owner(it), f"p{n} {k} ({label}): {it.get('kind', '')} {it.get('why', '')}".strip()))
            else:
                why = r[k].get("why") or ""
                if k == "order":
                    why = f"{r[k].get('score')} in order (was {b[k].get('score')}); out of order: " + " / ".join(x[:40] for x in r[k].get("out_of_order", [])[:3])
                out.append((OWNER[k], f"p{n} {k} ({label}): {why}"[:300]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--prev")
    ap.add_argument("--baseline")
    ap.add_argument("--log")
    ap.add_argument("--commit", help="the app code the build ran on (shown in the block's title)")
    a = ap.parse_args()
    d = Path(a.run)
    now = load(d)
    if now is None:
        return
    found = []
    # items judged by design or a harness false alarm: "<pdf stem>|p<N>|<check>  # why", one per
    # line, in accepted.txt next to regressions.md
    acc = set()
    acc_file = Path(a.log).parent / "accepted.txt" if a.log else None
    if acc_file and acc_file.exists():
        for line in acc_file.read_text().splitlines():
            key = line.split("#")[0].strip()
            if key:
                acc.add(key)
    stem = Path(now["pdf"]).stem
    prev = load(Path(a.prev)) if a.prev else None
    if prev:
        found += regressions(now, prev, "vs previous v2 run")
        rn, rp = json.loads((d / "run.json").read_text()), json.loads((Path(a.prev) / "run.json").read_text())
        if rn.get("build_s") and rp.get("build_s") and rn["build_s"] > 1.5 * rp["build_s"] + 30:
            found.append(("integration", f"build {rn['build_s']} s (was {rp['build_s']} s)"))
        if rp.get("publish_status") == 200 and rn.get("publish_status") != 200:
            found.append(("integration", f"publish {rn.get('publish_status')} (was 200): {rn.get('publish_detail')}"))
    base = load(Path(a.baseline)) if a.baseline else None
    if base:
        seen = {t for _, t in found}
        for o, t in regressions(now, base, "vs baseline"):
            if t.replace("vs baseline", "vs previous v2 run") not in seen:
                found.append((o, t))
    def accepted(t):
        m = t.split(" ", 2)
        return len(m) >= 2 and f"{stem}|{m[0]}|{m[1]}" in acc
    skipped = [t for _, t in found if accepted(t)]
    found = [(o, t) for o, t in found if not accepted(t)]
    by = {}
    for o, t in found:
        by.setdefault(o, []).append(t)
    lines = [f"## {now['pdf']} — {d.parent.name}" + (f" on {a.commit}" if a.commit else "") + f" ({time.strftime('%H:%M')})", ""]
    if not found:
        lines.append("No regressions.")
    if skipped:
        lines.append(f"(accepted, not listed: {len(skipped)})")
    for o in ("read", "assemble", "cuts", "render", "integration"):
        if o in by:
            lines.append(f"**{o}** ({len(by[o])}):")
            lines += [f"- {t}" for t in by[o]]
    text = "\n".join(lines) + "\n\n"
    if a.log:
        with open(a.log, "a") as f:
            f.write(text)
    print(text)
    print("COUNTS " + json.dumps({o: len(v) for o, v in by.items()}))


if __name__ == "__main__":
    main()

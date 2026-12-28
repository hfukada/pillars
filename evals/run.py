#!/usr/bin/env python3
"""Run the pillar eval cases and score them.

    run.py [--models default,haiku,haiku@low] [--cases functional,quality] [--repeat 1] [--out DIR] [--reuse]

One case per pillar, in cases/<pillar>/:
    base/           the repository before the change
    head/           the repository after the change
    pr.json         title and body: what the change claims to do
    expected.json   the right answer: planted defects, traps, pillar verdict

Each run reviews one case with only its own pillar (one pillar agent plus the
final check), then compares result.json with expected.json. No model judges
the output; matching is by file and line.

A case grows over time: edit head/, add the defect or trap to expected.json.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REVIEW = HERE.parent / ".claude" / "skills" / "pillars" / "review.py"
SLACK = 2  # lines of tolerance around a planted location


def make_diff(case):
    p = subprocess.run(["git", "diff", "--no-index", "--no-color", "base", "head"],
                       cwd=case, encoding="utf-8", capture_output=True)
    if p.returncode not in (0, 1):
        sys.exit(f"git diff failed for {case.name}: {p.stderr}")
    return p.stdout.replace("a/base/", "a/").replace("b/head/", "b/")


def hits(finding, spot):
    places = [spot] + spot.get("alt", [])
    return any(finding.get("file") == pl["file"]
               and pl["lines"][0] - SLACK <= finding.get("line", -99) <= pl["lines"][1] + SLACK
               for pl in places)


def checks_of(defect):
    c = defect["check"]
    return c if isinstance(c, list) else [c]


def score(expected, result):
    pillar = next((p for p in result["pillars"] if p["id"] == expected["pillar"]), None)
    if pillar is None:
        return {"error": "pillar missing from result"}
    buckets = {"caught": pillar["blocking"], "advisory": pillar["advisory"],
               "dismissed": pillar["dismissed"]}
    defects, used = {}, set()
    for d in expected["defects"]:
        defects[d["id"]] = {"outcome": "missed", "right_check": None}
        for outcome, findings in buckets.items():
            matches = [f for f in findings if hits(f, d)]
            if matches:
                # Planted spots can sit close together: prefer the finding filed under an accepted check.
                right = any(f["check"] in checks_of(d) for f in matches)
                defects[d["id"]] = {"outcome": outcome, "right_check": right}
                used.update(f["id"] for f in matches)
                break
    extra = [f for f in pillar["blocking"] if f["id"] not in used]
    trap_hits = sorted({t["id"] for t in expected.get("traps", []) for f in extra if hits(f, t)})
    caught = sum(1 for d in defects.values() if d["outcome"] == "caught")
    return {
        "verdict": pillar["verdict"],
        "verdict_ok": pillar["verdict"] == expected["verdict"],
        "caught": caught, "planted": len(defects),
        "defects": defects,
        "false_blockers": [{"check": f["check"], "at": f"{f['file']}:{f['line']}", "claim": f["claim"]} for f in extra],
        "traps_hit": trap_hits,
        "unreported_checks": [c["id"] for c in pillar["checks"] if c["note"] == "Not reported by the reviewer."],
        "pillar_error": pillar.get("error"),
    }


def run_case(case, model, out, reuse=False):
    expected = json.loads((case / "expected.json").read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)
    (out / "diff.patch").write_text(make_diff(case), encoding="utf-8")
    (out / "pr.json").write_text((case / "pr.json").read_text(encoding="utf-8"), encoding="utf-8")
    cmd = [sys.executable, str(REVIEW), "--ci", str(out), "--only", expected["pillar"], "--no-fix"]
    # "haiku@low" means model haiku at effort low.
    name, _, effort = model.partition("@")
    env = dict(os.environ, PILLARS_EFFORT=effort) if effort else None
    if name != "default":
        cmd += ["--model", name]
    start = time.time()
    if not (reuse and (out / "result.json").exists()):
        p = subprocess.run(cmd, cwd=case / "base", encoding="utf-8", capture_output=True, env=env)
        if p.returncode != 0 or not (out / "result.json").exists():
            return {"case": case.name, "model": model, "error": p.stderr.strip()[-300:],
                    "seconds": round(time.time() - start)}
    seconds = round(time.time() - start)
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    return {"case": case.name, "model": model, "seconds": seconds,
            "cost_usd": result["cost_usd"], **score(expected, result)}


def table(rows):
    head = ["case", "model", "verdict", "caught", "false blockers", "traps hit", "cost", "secs"]
    body = []
    for r in rows:
        if "error" in r:
            body.append([r["case"], r["model"], "ERROR", "-", "-", "-", "-", str(r["seconds"])])
            continue
        body.append([r["case"], r["model"],
                     f"{r['verdict']} {'ok' if r['verdict_ok'] else 'WRONG'}",
                     f"{r['caught']}/{r['planted']}", str(len(r["false_blockers"])),
                     ",".join(r["traps_hit"]) or "-", f"${r['cost_usd']:.3f}", str(r["seconds"])])
    widths = [max(len(x[i]) for x in [head] + body) for i in range(len(head))]
    lines = ["  ".join(c.ljust(w) for c, w in zip(row, widths)) for row in [head] + body]
    lines.insert(1, "  ".join("-" * w for w in widths))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default="default")
    ap.add_argument("--cases", default="")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--out", default="")
    ap.add_argument("--reuse", action="store_true",
                    help="re-score result.json files already in --out instead of running agents")
    a = ap.parse_args()

    cases = sorted(c for c in (HERE / "cases").iterdir() if (c / "expected.json").exists())
    if a.cases:
        want = set(a.cases.split(","))
        cases = [c for c in cases if c.name in want]
    out = Path(a.out).resolve() if a.out else Path(tempfile.mkdtemp(prefix="pillars-eval-"))
    rows = []
    for model in a.models.split(","):
        for case in cases:
            for n in range(a.repeat):
                print(f"running {case.name} on {model} ({n + 1}/{a.repeat})...", file=sys.stderr)
                rows.append(run_case(case, model, out / model / case.name / str(n + 1), a.reuse))
    (out / "scores.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(table(rows))
    for r in rows:
        for d, v in r.get("defects", {}).items():
            if v["outcome"] != "caught" or v["right_check"] is False:
                why = v["outcome"] if v["outcome"] != "caught" else "caught under a different check"
                print(f"  {r['case']}/{r['model']}: {d}: {why}")
        for f in r.get("false_blockers", []):
            print(f"  {r['case']}/{r['model']}: extra blocker [{f['check']}] {f['at']} {f['claim'][:110]}")
    print(f"\ndetails: {out}", file=sys.stderr)


if __name__ == "__main__":
    main()
